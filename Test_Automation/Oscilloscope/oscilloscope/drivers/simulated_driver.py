"""Simulated 4-channel oscilloscope (CLAUDE.md rule 5: everything it produces is SIMULATED).

It behaves like an instrument, not like a plot generator:

* signals are synthesised in volts at the probe tip, then pass through an 8-bit ADC
  (25 codes/div, 10 divisions) using the channel's V/div and offset, so a wrong V/div clips exactly
  like on a real scope; raw codes and a preamble are kept;
* the record is aligned on the configured edge trigger; NORMAL/SINGLE without a crossing doesn't
  trigger, AUTO free-runs (marked ``triggered: False`` in the preamble);
* faults can be injected: one-off errors on any operation, cable unplug/replug, no trigger, and
  entries in the instrument error queue.

Default signals: CH1 = IEC 61851-1 CP, state B with 1 kHz PWM at 25 % (±12 V levels, 1 µs edges);
CH2 = 1 kHz 0–5 V probe-compensation square wave; CH3/CH4 off. The CP levels used here are the
commonly cited nominal values (docs/IEC61851_TEST_SPEC.md §2), used only to *generate* signals.
"""
from __future__ import annotations

import math
import struct
import threading
import time
import zlib
from dataclasses import dataclass, replace
from typing import Any, Literal

import numpy as np

from oscilloscope.drivers.base_driver import BaseOscilloscopeDriver
from oscilloscope.drivers.errors import AcquisitionError, CommunicationError, NotConnected, UnsupportedFeature
from oscilloscope.drivers.scpi_driver import MEASUREMENT_UNITS, channel_index
from oscilloscope.models.instrument import Capabilities, InstrumentInfo
from oscilloscope.models.measurement import MeasurementResult, MeasurementSource, MeasurementStatus
from oscilloscope.models.session import now
from oscilloscope.models.settings import ChannelSettings, TimebaseSettings, TriggerSettings
from oscilloscope.models.waveform import Waveform

SIM_RESOURCE = "SIM"
SIM_IDN = "ROOTLINE,SIM-4CH,SIM00001,0.1.0"
CHANNELS = ("CH1", "CH2", "CH3", "CH4")
CODES_PER_DIV = 25
CODE_CENTER = 128
H_DIVS = 10
CP_LEVELS = {"A": 12.0, "B": 9.0, "C": 6.0, "D": 3.0, "E": 0.0, "F": -12.0}
MAX_RECORD = 1_000_000
SignalKind = Literal["cp", "square", "sine", "dc", "off"]


def nice_125(value: float) -> float:
    """Smallest 1-2-5 step ≥ value (V/div and s/div values a scope offers)."""
    if value <= 0:
        raise ValueError("value must be > 0")
    exp = math.floor(math.log10(value))
    for mantissa in (1, 2, 5, 10):
        step = mantissa * 10 ** exp
        if step >= value * (1 - 1e-9):
            return float(step)
    return float(10 ** (exp + 1))


@dataclass(frozen=True)
class SimSignal:
    """What the simulated probe sees on one channel."""

    kind: SignalKind = "cp"
    frequency_hz: float = 1000.0
    duty_pct: float = 25.0
    # Control Pilot
    cp_state: str = "B"
    pwm: bool = True
    v_high: float | None = None        # overrides the state's positive plateau (e.g. a drifting EVSE)
    v_low: float = -12.0
    rise_s: float = 1e-6
    fall_s: float = 1e-6
    # square / sine / dc
    amplitude: float = 5.0
    level: float = 0.0
    noise_v: float = 0.02

    def __post_init__(self) -> None:
        if self.kind not in ("cp", "square", "sine", "dc", "off"):
            raise ValueError(f"unknown signal kind {self.kind!r}")
        if self.cp_state not in CP_LEVELS:
            raise ValueError(f"CP state must be one of {''.join(CP_LEVELS)}")
        if not 0 < self.duty_pct < 100:
            raise ValueError("duty_pct must be between 0 and 100")
        if self.frequency_hz <= 0 or self.rise_s < 0 or self.fall_s < 0 or self.noise_v < 0:
            raise ValueError("frequency must be > 0; edges and noise must be ≥ 0")

    @property
    def periodic(self) -> bool:
        if self.kind == "cp":
            return self.pwm and self.cp_state not in ("E", "F")
        return self.kind in ("square", "sine")

    def plateau_high(self) -> float:
        return self.v_high if self.v_high is not None else CP_LEVELS[self.cp_state]

    def values(self, t: np.ndarray) -> np.ndarray:
        """Noise-free volts at absolute times ``t`` (a rising edge starts at t = 0)."""
        if self.kind == "off":
            return np.zeros_like(t)
        if self.kind == "dc":
            return np.full_like(t, self.level)
        if self.kind == "sine":
            return self.level + self.amplitude * np.sin(2 * np.pi * self.frequency_hz * t)
        if self.kind == "cp":
            hi = self.plateau_high()
            if not self.periodic:
                return np.full_like(t, hi)
            lo, rise, fall = self.v_low, self.rise_s, self.fall_s
        else:                                   # square
            hi, lo, rise, fall = self.level + self.amplitude, self.level, self.rise_s, self.fall_s
        period = 1.0 / self.frequency_hz
        x = np.mod(t, period)                   # time within the period
        t_high = self.duty_pct / 100.0 * period
        frac = np.select(
            [x < rise, x < t_high, x < t_high + fall],
            [x / rise if rise > 0 else np.ones_like(x), np.ones_like(x),
             1 - (x - t_high) / fall if fall > 0 else np.zeros_like(x)],
            default=0.0)
        return lo + (hi - lo) * frac


class SimulatedOscilloscopeDriver(BaseOscilloscopeDriver):
    """A 4-channel 8-bit scope. ``realtime`` paces acquisitions like a real instrument (for the UI)."""

    display_name = "Simulated Oscilloscope"
    simulated = True
    priority = 100

    def __init__(self, *, seed: int | None = None, record_length: int = 10_000, realtime: bool = False) -> None:
        super().__init__()
        self._rng = np.random.default_rng(seed)
        self._lock = threading.Lock()           # signal/fault changes may come from the UI thread
        self._realtime = realtime
        self.record_length = record_length
        self.signals: dict[str, SimSignal] = {
            "CH1": SimSignal(),
            "CH2": SimSignal(kind="square", amplitude=5.0, duty_pct=50.0, rise_s=2e-6, fall_s=2e-6, noise_v=0.01),
            "CH3": SimSignal(kind="off"),
            "CH4": SimSignal(kind="off"),
        }
        self.channels: dict[str, ChannelSettings] = {
            "CH1": ChannelSettings("CH1", True, 5.0, 0.0, "DC", 10.0),
            "CH2": ChannelSettings("CH2", True, 2.0, -2.5, "DC", 10.0),
            "CH3": ChannelSettings("CH3", False, 1.0, 0.0, "DC", 10.0),
            "CH4": ChannelSettings("CH4", False, 1.0, 0.0, "DC", 10.0),
        }
        self.timebase = TimebaseSettings(sec_per_div=1e-3, position=0.0)   # 10 periods of a 1 kHz CP on screen
        self.trigger = TriggerSettings(source="CH1", level=0.0, slope="RISE", mode="AUTO")
        self.running = False
        self._record: dict[str, tuple[np.ndarray, np.ndarray, dict[str, Any]]] | None = None
        # fault injection
        self._unplugged = False
        self._faults: dict[str, list[Exception]] = {}
        self._instrument_errors: list[str] = []
        self.force_no_trigger = False

    # ---- fault injection (any thread) --------------------------------------------------

    def inject_error(self, operation: str, error: Exception, count: int = 1) -> None:
        """The next ``count`` calls of ``operation`` (method name) raise ``error``."""
        with self._lock:
            self._faults.setdefault(operation, []).extend([error] * count)

    def unplug(self) -> None:
        """Simulate a pulled USB/LAN cable: every call fails until :meth:`replug`."""
        with self._lock:
            self._unplugged = True

    def replug(self) -> None:
        with self._lock:
            self._unplugged = False

    def queue_instrument_error(self, text: str) -> None:
        with self._lock:
            self._instrument_errors.append(text)

    def set_signal(self, ch: str, **changes: Any) -> None:
        """Change what the probe on ``ch`` sees, e.g. ``set_signal("CH1", cp_state="C", duty_pct=16)``."""
        channel_index(ch)
        with self._lock:
            self.signals[ch] = replace(self.signals[ch], **changes)

    def _check(self, operation: str, needs_link: bool = True) -> None:
        with self._lock:
            if self._unplugged:
                raise CommunicationError(f"SIM: cable unplugged (injected) during '{operation}'")
            queue = self._faults.get(operation)
            if queue:
                raise queue.pop(0)
        if needs_link and not self.is_connected:
            raise NotConnected("Simulated oscilloscope is not connected")

    # ---- lifecycle ---------------------------------------------------------------------

    @classmethod
    def matches(cls, idn: str) -> bool:
        return idn.startswith("ROOTLINE,SIM")

    def connect(self, resource: str, timeout_ms: int) -> None:
        if resource.strip().upper() != SIM_RESOURCE:
            raise CommunicationError(f"The simulator only answers on '{SIM_RESOURCE}', not {resource!r}")
        self._check("connect", needs_link=False)
        self._opened(SIM_RESOURCE, timeout_ms)

    def disconnect(self) -> None:
        self._closed()

    def identify(self) -> InstrumentInfo:
        self._check("identify")
        self._info = InstrumentInfo(manufacturer="ROOTLINE", model="SIM-4CH", serial="SIM00001", firmware="0.1.0",
                                    interface="SIM", resource=SIM_RESOURCE, channels=len(CHANNELS),
                                    simulated=True)
        return self._info

    def detect_capabilities(self) -> Capabilities:
        self._check("detect_capabilities")
        return Capabilities(live_waveform=True, multi_channel=True, auto_measurements=True, trigger_config=True,
                            screenshot=True, waveform_export=True, single_trigger=True, autoscale=True,
                            max_record_length=MAX_RECORD, supported_measurements=frozenset(MEASUREMENT_UNITS),
                            notes={"_simulated": "SIMULATED instrument: every waveform is generated, not measured"})

    def ping(self) -> None:
        self._check("ping")

    def read_errors(self) -> list[str]:
        self._check("read_errors")
        with self._lock:
            errors, self._instrument_errors = self._instrument_errors, []
        return errors

    # ---- configuration -----------------------------------------------------------------

    def configure_channel(self, ch: str, enabled: bool, volts_per_div: float, offset: float, coupling: str,
                          probe_atten: float, bw_limit: bool = False) -> None:
        self._check("configure_channel")
        channel_index(ch)
        if ch not in CHANNELS:
            raise UnsupportedFeature(ch, "the simulator has CH1–CH4")
        self.channels[ch] = ChannelSettings(ch, enabled, volts_per_div, offset, coupling,  # type: ignore[arg-type]
                                            probe_atten, bw_limit)

    def configure_timebase(self, sec_per_div: float, position: float) -> None:
        self._check("configure_timebase")
        self.timebase = TimebaseSettings(sec_per_div, position)

    def configure_trigger(self, source: str, level: float, slope: Literal["RISE", "FALL"],
                          mode: Literal["AUTO", "NORMAL", "SINGLE"]) -> None:
        self._check("configure_trigger")
        if source not in CHANNELS:
            raise UnsupportedFeature(f"trigger source {source}", "the simulator triggers on CH1–CH4")
        self.trigger = TriggerSettings(source, level, slope, mode)

    def configure_acquisition(self, mode: str, record_length: int | None, sample_rate: float | None) -> None:
        self._check("configure_acquisition")
        if mode != "NORMAL":
            raise UnsupportedFeature(f"acquisition mode {mode}", "the simulator acquires in NORMAL mode only")
        if sample_rate is not None:
            record_length = int(round(sample_rate * H_DIVS * self.timebase.sec_per_div))
        if record_length is not None:
            if not 100 <= record_length <= MAX_RECORD:
                raise ValueError(f"record length must be 100…{MAX_RECORD}")
            self.record_length = record_length

    # ---- acquisition -------------------------------------------------------------------

    def run(self) -> None:
        self._check("run")
        self.running = True

    def stop(self) -> None:
        self._check("stop")
        self.running = False

    def single(self, timeout_s: float) -> bool:
        self._check("single")
        self.running = False
        if self._realtime:
            time.sleep(min(timeout_s, 0.05))
        triggered = self._capture()
        if not triggered and self.trigger.mode != "AUTO":
            self._record = None
            if self._realtime:
                time.sleep(max(0.0, timeout_s - 0.05))
            return False
        return True

    def autoscale(self) -> None:
        self._check("autoscale")
        for ch in CHANNELS:
            signal = self.signals[ch]
            if signal.kind == "off":
                continue
            t = np.linspace(0, 2 / signal.frequency_hz, 4000)
            v = signal.values(t)
            vmax, vmin = float(v.max()), float(v.min())
            span = max(vmax - vmin, 0.1)
            self.channels[ch] = replace(self.channels[ch], enabled=True, volts_per_div=nice_125(span / 6),
                                        offset=-(vmax + vmin) / 2)
        first = next((self.signals[c] for c in CHANNELS if self.signals[c].periodic), None)
        if first is not None:
            self.timebase = TimebaseSettings(nice_125(5 / first.frequency_hz / H_DIVS), 0.0)
            src = next(c for c in CHANNELS if self.signals[c] is first)
            v = first.values(np.linspace(0, 1 / first.frequency_hz, 2000))
            self.trigger = replace(self.trigger, source=src, level=float((v.max() + v.min()) / 2))

    def acquire_waveform(self, ch: str) -> Waveform:
        self._check("acquire_waveform")
        if ch not in CHANNELS:
            raise UnsupportedFeature(ch, "the simulator has CH1–CH4")
        if not self.channels[ch].enabled:
            raise AcquisitionError(f"{ch} is switched off; enable it before reading its waveform")
        if self._record is None or self.running:
            self._capture()
        assert self._record is not None and self._info is not None
        volts, codes, preamble = self._record[ch]
        return Waveform(channel=ch, t0=preamble["x_origin"], dt=preamble["x_increment"], samples=volts, raw=codes,
                        preamble=dict(preamble), instrument=self._info, settings=self.channels[ch],
                        origin="SIMULATED", acquired_at=now())

    def _trigger_time(self) -> float | None:
        """Time (within one period) where the trigger source crosses the level with the set slope."""
        signal = self.signals[self.trigger.source]
        if self.force_no_trigger or not signal.periodic:
            return None
        period = 1.0 / signal.frequency_hz
        t = np.linspace(0.0, period, 20_001)
        v = signal.values(t) - self.trigger.level
        if self.trigger.slope == "RISE":
            idx = np.flatnonzero((v[:-1] < 0) & (v[1:] >= 0))
        else:
            idx = np.flatnonzero((v[:-1] > 0) & (v[1:] <= 0))
        if idx.size == 0:
            return None
        i = int(idx[0])
        return float(t[i] + (t[i + 1] - t[i]) * (-v[i]) / (v[i + 1] - v[i]))

    def _capture(self) -> bool:
        """Generate every enabled channel for one acquisition; True when it triggered."""
        if self._info is None:
            self.identify()
        n = self.record_length
        window = H_DIVS * self.timebase.sec_per_div
        dt = window / n
        t_rec = self.timebase.position - window / 2 + dt * np.arange(n)
        t_cross = self._trigger_time()
        triggered = t_cross is not None
        shift = t_cross if triggered else float(self._rng.uniform(0, 1.0))
        with self._lock:
            signals = dict(self.signals)
        record: dict[str, tuple[np.ndarray, np.ndarray, dict[str, Any]]] = {}
        for ch in CHANNELS:
            settings = self.channels[ch]
            if not settings.enabled:
                continue
            signal = signals[ch]
            volts_true = signal.values(t_rec + shift)
            if signal.noise_v > 0 and signal.kind != "off":
                volts_true = volts_true + self._rng.normal(0.0, signal.noise_v, n)
            y_inc = settings.volts_per_div / CODES_PER_DIV
            codes = np.clip(np.round((volts_true + settings.offset) / y_inc + CODE_CENTER), 0, 255).astype(np.uint8)
            volts = (codes.astype(np.float64) - CODE_CENTER) * y_inc - settings.offset
            preamble = {"format": "BYTE", "x_increment": dt, "x_origin": float(t_rec[0]), "y_increment": y_inc,
                        "y_reference": CODE_CENTER, "y_origin": -settings.offset, "points": n,
                        "triggered": triggered, "trigger": self.trigger.to_dict(), "simulated": True,
                        "signal": {k: v for k, v in signal.__dict__.items()}}
            record[ch] = (volts, codes, preamble)
        self._record = record
        return triggered

    # ---- extras ------------------------------------------------------------------------

    def read_measurement(self, ch: str, name: str) -> MeasurementResult:
        """The simulated instrument's own measurements: amplitude values from the record, timing values
        from the generator settings (what an ideal instrument would report)."""
        self._check("read_measurement")
        unit = MEASUREMENT_UNITS.get(name)
        if unit is None:
            raise UnsupportedFeature(f"instrument measurement '{name}'")
        wf = self.acquire_waveform(ch)
        signal = self.signals[ch]
        v = wf.samples
        value: float | None
        if name in ("VPP", "VMAX", "VMIN", "VAVG", "VRMS"):
            value = {"VPP": float(np.ptp(v)), "VMAX": float(v.max()), "VMIN": float(v.min()),
                     "VAVG": float(v.mean()), "VRMS": float(np.sqrt(np.mean(v ** 2)))}[name]
        elif not signal.periodic:
            return MeasurementResult.invalid(name, unit, ch, "no periodic signal (SIMULATED)",
                                             MeasurementSource.INSTRUMENT)
        else:
            period = 1.0 / signal.frequency_hz
            on = signal.duty_pct / 100 * period + (signal.fall_s - signal.rise_s) / 2
            value = {"FREQ": signal.frequency_hz, "PERIOD": period, "DUTY": on / period * 100, "PWIDTH": on,
                     "NWIDTH": period - on, "RISE": 0.8 * signal.rise_s, "FALL": 0.8 * signal.fall_s}[name]
        return MeasurementResult(name, value, unit, ch, MeasurementSource.INSTRUMENT, MeasurementStatus.VALID,
                                 "SIMULATED")

    def screenshot(self) -> bytes:
        """A PNG of the current traces (grayscale, 10×8 grid), tagged SIMULATED in its metadata."""
        self._check("screenshot")
        if self._record is None:
            self._capture()
        assert self._record is not None
        width, height = 640, 400
        img = np.zeros((height, width), dtype=np.uint8)
        img[::height // 8, :] = 50
        img[:, ::width // 10] = 50
        for shade, (volts, codes, _pre) in zip((255, 200, 150, 110), self._record.values()):
            xs = np.linspace(0, width - 1, codes.size).astype(int)
            ys = (height - 1 - codes.astype(int) * (height - 1) // 255).clip(0, height - 1)
            img[ys, xs] = shade
        return _png(img, {"Comment": "SIMULATED oscilloscope screenshot"})

    def get_settings(self) -> dict[str, Any]:
        self._check("get_settings")
        return {"simulated": True, "channels": {c: s.to_dict() for c, s in self.channels.items()},
                "timebase": self.timebase.to_dict(), "trigger": self.trigger.to_dict(),
                "record_length": self.record_length}


def _png(gray: np.ndarray, text: dict[str, str]) -> bytes:
    """Minimal 8-bit grayscale PNG encoder (no imaging library needed)."""
    height, width = gray.shape

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + row.tobytes() for row in gray)
    texts = b"".join(chunk(b"tEXt", k.encode("latin-1") + b"\x00" + v.encode("latin-1")) for k, v in text.items())
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)) + texts
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
