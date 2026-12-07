"""Rigol DS1000Z / DS2000 / MSO5000 / DHO families.

Commands from the DS1000Z programming guide. **Not yet validated on hardware.**
Scaling (Rigol ``:WAVeform:PREamble``): ``V = (code − yorigin − yreference) · yincrement``,
``t = (i − xreference) · xincrement + xorigin``. NORMal mode reads the screen record (no paging).
"""
from __future__ import annotations

from typing import Literal

import numpy as np

from oscilloscope.drivers.errors import InvalidResponse, UnsupportedFeature
from oscilloscope.drivers.manufacturer_adapters.keysight import parse_preamble
from oscilloscope.drivers.scpi_driver import AUTOSCALE_TIMEOUT_S, ScpiOscilloscopeDriver, channel_index
from oscilloscope.models.measurement import MeasurementResult
from oscilloscope.models.waveform import Waveform


class RigolDriver(ScpiOscilloscopeDriver):
    display_name = "Rigol DS/MSO"
    manufacturer_re = r"RIGOL"
    model_re = r"^(DS|MSO|DHO)\d"
    priority = 10
    assumed_features = frozenset({"live_waveform", "multi_channel", "auto_measurements", "trigger_config",
                                  "screenshot", "waveform_export", "single_trigger", "autoscale"})
    capability_probes = {"waveform_export": ":WAV:PRE?", "trigger_config": ":TRIG:EDG:LEV?",
                         "auto_measurements": ":MEAS:ITEM? FREQ,CHAN1"}
    measurement_names = frozenset({"FREQ", "PERIOD", "VPP", "VMAX", "VMIN", "VAVG", "VRMS", "DUTY", "RISE", "FALL",
                                   "PWIDTH", "NWIDTH"})
    _ITEMS = {"FREQ": "FREQ", "PERIOD": "PER", "VPP": "VPP", "VMAX": "VMAX", "VMIN": "VMIN", "VAVG": "VAVG",
              "VRMS": "VRMS", "DUTY": "PDUT", "RISE": "RTIM", "FALL": "FTIM", "PWIDTH": "PWID", "NWIDTH": "NWID"}

    def configure_channel(self, ch: str, enabled: bool, volts_per_div: float, offset: float, coupling: str,
                          probe_atten: float, bw_limit: bool = False) -> None:
        n = channel_index(ch)
        self.write(f":CHAN{n}:DISP {int(enabled)}")
        self.write(f":CHAN{n}:PROB {probe_atten:g}")
        self.write(f":CHAN{n}:SCAL {volts_per_div:g}")
        self.write(f":CHAN{n}:OFFS {offset:g}")
        self.write(f":CHAN{n}:COUP {coupling}")
        self.write(f":CHAN{n}:BWL {'20M' if bw_limit else 'OFF'}")
        self.check(f"{ch} settings")
        self.remember_channel(ch, enabled, volts_per_div, offset, coupling, probe_atten, bw_limit)

    def configure_timebase(self, sec_per_div: float, position: float) -> None:
        self.write(f":TIM:MAIN:SCAL {sec_per_div:g}")
        self.write(f":TIM:MAIN:OFFS {position:g}")
        self.check("timebase")

    def configure_trigger(self, source: str, level: float, slope: Literal["RISE", "FALL"],
                          mode: Literal["AUTO", "NORMAL", "SINGLE"]) -> None:
        self.write(":TRIG:MODE EDGE")
        self.write(f":TRIG:EDG:SOUR CHAN{channel_index(source)}")
        self.write(f":TRIG:EDG:LEV {level:g}")
        self.write(f":TRIG:EDG:SLOP {self.slope_word(slope)}")
        self.write(f":TRIG:SWE {'AUTO' if mode == 'AUTO' else 'NORM' if mode == 'NORMAL' else 'SING'}")
        self.check("trigger")

    def run(self) -> None:
        self.write(":RUN")

    def stop(self) -> None:
        self.write(":STOP")

    def single(self, timeout_s: float) -> bool:
        """``:SING`` arms; ``:TRIG:STAT?`` reads STOP once the single acquisition has completed."""
        self.write(":SING")
        self._sleep(0.05)                       # let the state leave STOP before polling
        if self.wait_until(lambda: self.query(":TRIG:STAT?").strip().upper() == "STOP", timeout_s):
            return True
        self.write(":STOP")
        return False

    def autoscale(self) -> None:
        self.write(":AUT")
        self.wait_complete(AUTOSCALE_TIMEOUT_S)

    def acquire_waveform(self, ch: str) -> Waveform:
        n = channel_index(ch)
        self.write(f":WAV:SOUR CHAN{n}")
        self.write(":WAV:MODE NORM")
        self.write(":WAV:FORM BYTE")
        pre = parse_preamble(self.query(":WAV:PRE?"))
        codes = np.frombuffer(self.query_block(":WAV:DATA?"), dtype=np.uint8)
        if codes.size == 0:
            raise InvalidResponse(f"{ch}: the instrument returned no samples")
        volts = (codes.astype(np.float64) - pre["yorigin"] - pre["yreference"]) * pre["yincrement"]
        t0 = (0 - pre["xreference"]) * pre["xincrement"] + pre["xorigin"]
        return self.make_waveform(ch, volts, t0, pre["xincrement"], codes.copy(), {"wav_pre": pre})

    def read_measurement(self, ch: str, name: str) -> MeasurementResult:
        if name not in self._ITEMS:
            raise UnsupportedFeature(f"instrument measurement '{name}'")
        return self.measurement_value(ch, name, self.query_float(f":MEAS:ITEM? {self._ITEMS[name]},CHAN{channel_index(ch)}"))

    def screenshot(self) -> bytes:
        return self.query_block(":DISP:DATA?")
