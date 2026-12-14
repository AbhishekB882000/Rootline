"""Keysight InfiniiVision oscilloscope over VISA (pyvisa; NI-VISA, Keysight IO Libraries or
pyvisa-py). Built from the programmer's guide; not yet run on the bench (docs/OPEN_ITEMS.md).

CP measurements use the scope's own :MEASure functions. ``arm()`` sets a single edge trigger on
the CP channel at the level between the two CP states; ``delta()`` reads the output-voltage
channel's record after the trigger and returns the time from the trigger to the first sample
where the output appears (or disappears)."""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from ..core.errors import InstrumentUnavailable, LinkError, NotSupported
from .base import Driver, register

log = logging.getLogger(__name__)

MEAS = {"mean": ":MEASure:VAVerage? DISPlay,CHANnel{ch}", "top": ":MEASure:VTOP? CHANnel{ch}",
        "base": ":MEASure:VBASe? CHANnel{ch}", "frequency": ":MEASure:FREQuency? CHANnel{ch}",
        "duty": ":MEASure:DUTYcycle? CHANnel{ch}", "rise_10_90": ":MEASure:RISetime? CHANnel{ch}",
        "fall_10_90": ":MEASure:FALLtime? CHANnel{ch}"}
#: trigger name -> (level V, slope)  (CP levels: A 12 V, B 9 V, C 6 V)
TRIGGERS = {"cp_level_6v": (7.5, "NEGative"), "cp_level_9v": (7.5, "POSitive"), "cp_level_12v": (10.5, "POSitive"),
            "epo_input": (2.5, "EITHer")}


@register("scope", "visa_keysight")
class KeysightScope(Driver):
    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        super().__init__(run, settings)
        self.inst: Any = None
        self.cp = int(settings.get("cp_channel") or 1)
        self.vout = int(settings.get("vout_channel") or 2)
        self.epo = int(settings.get("epo_channel") or 3)
        self.armed: dict[str, Any] = {}

    def open(self) -> None:
        try:
            import pyvisa  # type: ignore[import-not-found]
        except ImportError:
            raise InstrumentUnavailable("pyvisa is not installed") from None
        res = str(self.settings.get("resource") or "").strip()
        if not res:
            raise InstrumentUnavailable("scope: no VISA resource set in the profile")
        try:
            rm = pyvisa.ResourceManager()
        except Exception:
            rm = pyvisa.ResourceManager("@py")
        self.inst = rm.open_resource(res, timeout=10000)
        idn = self.inst.query("*IDN?").strip()
        if "KEYSIGHT" not in idn.upper() and "AGILENT" not in idn.upper():
            log.warning("scope is not a Keysight: %s", idn)
        self.idn = idn

    def close(self) -> None:
        if self.inst is not None:
            try:
                self.inst.close()
            except Exception:
                log.debug("closing is best effort: the device or handle may already be gone", exc_info=True)  # reviewed
        self.inst = None

    def connected(self) -> bool:
        return self.inst is not None

    def link_ok(self) -> bool:
        return self.connected()

    def _q(self, cmd: str) -> str:
        try:
            with self.lock:
                return self.inst.query(cmd).strip()
        except Exception as exc:
            raise LinkError(f"scope: {cmd}: {exc}") from None

    def _w(self, cmd: str) -> None:
        try:
            with self.lock:
                self.inst.write(cmd)
        except Exception as exc:
            raise LinkError(f"scope: {cmd}: {exc}") from None

    def measure(self, channel: str, kind: str) -> float:
        spec = MEAS.get(str(kind))
        if spec is None:
            raise NotSupported(f"scope measurement '{kind}'")
        ch = self.cp if str(channel) == "cp" else self.vout
        self._w(":RUN")
        time.sleep(0.3)
        value = float(self._q(spec.format(ch=ch)))
        if value > 9e36:
            raise NotSupported(f"the scope could not measure {kind} (no valid signal)")
        if kind in ("rise_10_90", "fall_10_90"):
            value *= 1e6                       # s -> us
        self.publish("scope", {"ch": channel, "kind": kind, "value": value})
        return value

    def capture(self, folder: Path, name: str) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.png"
        with self.lock:
            data = self.inst.query_binary_values(":DISPlay:DATA? PNG, COLor", datatype="B", container=bytes)
        path.write_bytes(data)
        return path

    # ---- CP snapshots (TC_01 sequence) ----------------------------------------------------
    def setup_cp(self) -> None:
        """CP on screen: DC coupling, probe from the profile, 5 V/div around 0 V, 200 us/div (two PWM
        periods at 1 kHz), edge trigger at 0 V on the CP, AUTO sweep so a DC level is still acquired."""
        ch = self.cp
        vdiv = float(self.settings.get("cp_vdiv") or 5.0)
        tdiv = float(self.settings.get("cp_tdiv_s") or 200e-6)
        probe = float(self.settings.get("probe") or 10)
        for cmd in (f":CHANnel{ch}:DISPlay 1", f":CHANnel{ch}:PROBe {probe:g}", f":CHANnel{ch}:COUPling DC",
                    f":CHANnel{ch}:SCALe {vdiv:g}", f":CHANnel{ch}:OFFSet 0", ":TIMebase:MODE MAIN",
                    ":TIMebase:REFerence CENTer", f":TIMebase:SCALe {tdiv:g}", ":TIMebase:POSition 0",
                    ":TRIGger:MODE EDGE", f":TRIGger:EDGE:SOURce CHANnel{ch}", ":TRIGger:EDGE:LEVel 0",
                    ":TRIGger:EDGE:SLOPe POSitive", ":TRIGger:SWEep AUTO", ":RUN"):
            self._w(cmd)
        self.armed = {}

    def _meas(self, query: str) -> float | None:
        from ..waveform import clean
        try:
            return clean(self._q(query))
        except LinkError:
            raise
        except Exception:
            return None

    def pwm_present(self) -> bool:
        """Live check while the scope runs: the CP swings (Vpp) and has a frequency."""
        from ..waveform import pwm_present
        self._w(":RUN")
        time.sleep(0.3)
        ch = self.cp
        return pwm_present(self._meas(f":MEASure:VPP? CHANnel{ch}"), self._meas(f":MEASure:FREQuency? CHANnel{ch}"))

    def cp_snapshot(self, folder: Path, name: str) -> dict[str, Any]:
        """One acquisition (:DIGitize), the scope's own measurements on it, the record as CSV and
        a screenshot; the scope is left running."""
        from .. import waveform
        ch = self.cp
        old_timeout = getattr(self.inst, "timeout", 10000)
        try:
            with self.lock:
                self.inst.timeout = 20000
                self.inst.write(f":DIGitize CHANnel{ch}")
                self.inst.query("*OPC?")
        except Exception as exc:
            raise LinkError(f"scope: acquisition failed: {exc}") from None
        finally:
            try:
                self.inst.timeout = old_timeout
            except Exception:
                log.debug("restoring the timeout of a link that may be gone", exc_info=True)  # reviewed
        q = {"top": ":MEASure:VTOP? CHANnel{ch}", "base": ":MEASure:VBASe? CHANnel{ch}",
             "vpp": ":MEASure:VPP? CHANnel{ch}", "mean": ":MEASure:VAVerage? DISPlay,CHANnel{ch}",
             "frequency": ":MEASure:FREQuency? CHANnel{ch}", "duty": ":MEASure:DUTYcycle? CHANnel{ch}",
             "rise_us": ":MEASure:RISetime? CHANnel{ch}", "fall_us": ":MEASure:FALLtime? CHANnel{ch}",
             "pwidth_us": ":MEASure:PWIDth? CHANnel{ch}", "nwidth_us": ":MEASure:NWIDth? CHANnel{ch}"}
        values: dict[str, Any] = {k: self._meas(v.format(ch=ch)) for k, v in q.items()}
        for k in ("rise_us", "fall_us", "pwidth_us", "nwidth_us"):
            if values[k] is not None:
                values[k] *= 1e6                       # s -> us
        self._w(f":WAVeform:SOURce CHANnel{ch}")
        self._w(":WAVeform:FORMat BYTE")
        self._w(":WAVeform:UNSigned 1")
        self._w(":WAVeform:POINts:MODE NORMal")
        self._w(f":WAVeform:POINts {int(self.settings.get('cp_points') or 10000)}")
        pre = [float(x) for x in self._q(":WAVeform:PREamble?").split(",")]
        x_inc, x_org, x_ref, y_inc, y_org, y_ref = pre[4], pre[5], pre[6], pre[7], pre[8], pre[9]
        try:
            with self.lock:
                raw = self.inst.query_binary_values(":WAVeform:DATA?", datatype="B", container=bytes)
        except Exception as exc:
            raise LinkError(f"scope: waveform read failed: {exc}") from None
        volts = [(b - y_ref) * y_inc + y_org for b in raw]
        # BYTE format: 1 = clipped low, 255 = clipped high (0 = hole). A CP that runs off the screen
        # gives no Vtop / Vbase / Vpp / edges: almost always the probe setting not matching the probe.
        clip = (raw.count(1) + raw.count(255)) / max(len(raw), 1)
        # and, whatever codes this scope uses, samples beyond the screen (4 divisions either side of 0 V)
        edge = 4.0 * float(self.settings.get("cp_vdiv") or 5.0)
        off_screen = sum(1 for v in volts if abs(v) > edge * 1.05) / max(len(volts), 1)
        values["clipped"] = clip > 0.01 or off_screen > 0.01
        if values["clipped"]:
            values["clip_v"] = (round((1 - y_ref) * y_inc + y_org, 2), round((255 - y_ref) * y_inc + y_org, 2))
        t0 = x_org - x_ref * x_inc
        csv = waveform.write_csv(folder / f"{name}.csv", t0, x_inc, volts,
                                 f"{self.idn}\nCP channel {ch}, {len(volts)} points\nmeasured: {values}")
        png = None
        if self.settings.get("cp_screenshots", True):
            try:
                png = self.capture(folder, name)
            except Exception as exc:                   # a screenshot is supplementary: keep the data
                log.warning("scope screenshot failed: %s", exc)
        self._w(":RUN")
        snap = waveform.snapshot(values, t0=t0, dt=x_inc, volts=volts, csv=csv, png=png)
        self.publish("scope", {"ch": "cp", "kind": "snapshot", "name": name,
                               "value": {k: snap[k] for k, _l, _u in waveform.PARAMS} | {"pwm": snap["pwm"]}})
        return snap

    def arm(self, trigger: str, ch2: str = "") -> None:
        level, slope = TRIGGERS.get(str(trigger), (7.5, "EITHer"))
        src = self.epo if str(trigger) == "epo_input" else self.cp
        self._w(":TRIGger:MODE EDGE")
        self._w(f":TRIGger:EDGE:SOURce CHANnel{src}")
        self._w(f":TRIGger:EDGE:LEVel {level}")
        self._w(f":TRIGger:EDGE:SLOPe {slope}")
        self._w(":TIMebase:REFerence LEFT")
        self._w(":TIMebase:RANGe 5")             # 5 s window: relay close is up to 3 s
        self._w(":SINGle")
        self.armed = {"trigger": trigger, "t": time.monotonic()}

    def delta(self, start: str, end: str) -> float:
        if not self.armed:
            raise NotSupported("scope.delta before scope.arm")
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self._q(":TER?").lstrip("+") == "1":         # trigger event register: 1 = triggered
                break
            time.sleep(0.2)
        time.sleep(5.2)                                     # let the 5 s record finish
        self._w(f":WAVeform:SOURce CHANnel{self.vout}")
        self._w(":WAVeform:FORMat BYTE")
        self._w(":WAVeform:POINts:MODE RAW")
        pre = [float(x) for x in self._q(":WAVeform:PREamble?").split(",")]
        x_inc, x_org, y_inc, y_org, y_ref = pre[4], pre[5], pre[7], pre[8], pre[9]
        with self.lock:
            raw = self.inst.query_binary_values(":WAVeform:DATA?", datatype="B", container=bytes)
        volts = [(b - y_ref) * y_inc + y_org for b in raw]
        peak = max(abs(v) for v in volts) if volts else 0.0
        threshold = 0.3 * peak if peak else 10.0
        present = end == "vout_present"
        for n, v in enumerate(volts):
            t = x_org + n * x_inc
            if t < 0:
                continue
            if (abs(v) >= threshold) == present and (present or n > 0):
                return round(t, 6)
        raise NotSupported(f"{end}: not found in the scope record")
