"""Keysight (Agilent) InfiniiVision: DSO-X / MSO-X / EDUX families.

Commands from the InfiniiVision programmer's guides. **Not yet validated on hardware.**
Scaling (InfiniiVision ``:WAVeform:PREamble``): ``V = (code − yref) · yinc + yorig``,
``t = (i − xref) · xinc + xorig``.
"""
from __future__ import annotations

from typing import Literal

import numpy as np

from oscilloscope.drivers.errors import InvalidResponse, UnsupportedFeature
from oscilloscope.drivers.scpi_driver import ScpiOscilloscopeDriver, channel_index
from oscilloscope.models.measurement import MeasurementResult
from oscilloscope.models.waveform import Waveform

PREAMBLE_FIELDS = ("format", "type", "points", "count", "xincrement", "xorigin", "xreference", "yincrement",
                   "yorigin", "yreference")


def parse_preamble(reply: str) -> dict[str, float]:
    """The 10-field ``:WAV:PRE?`` reply shared by InfiniiVision and Rigol."""
    parts = [p.strip() for p in reply.split(",")]
    if len(parts) < 10:
        raise InvalidResponse(f"Unexpected response to ':WAV:PRE?': '{reply}'")
    try:
        return {name: float(value) for name, value in zip(PREAMBLE_FIELDS, parts[:10])}
    except ValueError:
        raise InvalidResponse(f"Unexpected response to ':WAV:PRE?': '{reply}'") from None


class KeysightInfiniiVisionDriver(ScpiOscilloscopeDriver):
    display_name = "Keysight InfiniiVision"
    manufacturer_re = r"KEYSIGHT|AGILENT"
    model_re = r"^(DSO|MSO|EDU)[- ]?X"
    priority = 10
    assumed_features = frozenset({"live_waveform", "multi_channel", "auto_measurements", "trigger_config",
                                  "screenshot", "waveform_export", "single_trigger", "autoscale"})
    capability_probes = {"waveform_export": ":WAV:PRE?", "trigger_config": ":TRIG:EDGE:LEV?",
                         "auto_measurements": ":MEAS:FREQ? CHAN1"}
    unsupported_notes = {"coupling_gnd": "GND coupling is not available on InfiniiVision"}
    measurement_names = frozenset({"FREQ", "PERIOD", "VPP", "VMAX", "VMIN", "VAVG", "VRMS", "DUTY", "RISE", "FALL",
                                   "PWIDTH", "NWIDTH"})
    _MEAS = {"FREQ": ":MEAS:FREQ? {s}", "PERIOD": ":MEAS:PER? {s}", "VPP": ":MEAS:VPP? {s}", "VMAX": ":MEAS:VMAX? {s}",
             "VMIN": ":MEAS:VMIN? {s}", "VAVG": ":MEAS:VAV? DISP,{s}", "VRMS": ":MEAS:VRMS? DISP,DC,{s}",
             "DUTY": ":MEAS:DUTY? {s}", "RISE": ":MEAS:RIS? {s}", "FALL": ":MEAS:FALL? {s}",
             "PWIDTH": ":MEAS:PWID? {s}", "NWIDTH": ":MEAS:NWID? {s}"}

    def configure_channel(self, ch: str, enabled: bool, volts_per_div: float, offset: float, coupling: str,
                          probe_atten: float, bw_limit: bool = False) -> None:
        if coupling == "GND":
            raise UnsupportedFeature("GND coupling", self.unsupported_notes["coupling_gnd"])
        n = channel_index(ch)
        self.write(f":CHAN{n}:DISP {int(enabled)}")
        self.write(f":CHAN{n}:PROB {probe_atten:g}")
        self.write(f":CHAN{n}:SCAL {volts_per_div:g}")
        self.write(f":CHAN{n}:OFFS {offset:g}")
        self.write(f":CHAN{n}:COUP {coupling}")
        self.write(f":CHAN{n}:BWL {int(bw_limit)}")
        self.check(f"{ch} settings")
        self.remember_channel(ch, enabled, volts_per_div, offset, coupling, probe_atten, bw_limit)

    def configure_timebase(self, sec_per_div: float, position: float) -> None:
        self.write(f":TIM:SCAL {sec_per_div:g}")
        self.write(f":TIM:POS {position:g}")
        self.check("timebase")

    def configure_trigger(self, source: str, level: float, slope: Literal["RISE", "FALL"],
                          mode: Literal["AUTO", "NORMAL", "SINGLE"]) -> None:
        self.write(":TRIG:MODE EDGE")
        self.write(f":TRIG:EDGE:SOUR CHAN{channel_index(source)}")
        self.write(f":TRIG:EDGE:LEV {level:g}")
        self.write(f":TRIG:EDGE:SLOP {self.slope_word(slope)}")
        self.write(f":TRIG:SWE {'AUTO' if mode == 'AUTO' else 'NORM'}")
        self.check("trigger")

    def run(self) -> None:
        self.write(":RUN")

    def stop(self) -> None:
        self.write(":STOP")

    def single(self, timeout_s: float) -> bool:
        self.query(":TER?")                         # reading the trigger event register clears it
        self.write(":SING")
        if self.wait_until(lambda: self.query(":TER?").strip().lstrip("+") == "1", timeout_s):
            self.query("*OPC?")                     # acquisition complete before data is read
            return True
        self.write(":STOP")
        return False

    def autoscale(self) -> None:
        self.write(":AUT")
        self.query("*OPC?")

    def acquire_waveform(self, ch: str) -> Waveform:
        n = channel_index(ch)
        self.write(f":WAV:SOUR CHAN{n}")
        self.write(":WAV:FORM BYTE")
        self.write(":WAV:UNS 1")
        self.write(":WAV:POIN:MODE NORM")
        pre = parse_preamble(self.query(":WAV:PRE?"))
        codes = np.frombuffer(self.query_block(":WAV:DATA?"), dtype=np.uint8)
        if codes.size == 0:
            raise InvalidResponse(f"{ch}: the instrument returned no samples")
        volts = (codes.astype(np.float64) - pre["yreference"]) * pre["yincrement"] + pre["yorigin"]
        t0 = (0 - pre["xreference"]) * pre["xincrement"] + pre["xorigin"]
        return self.make_waveform(ch, volts, t0, pre["xincrement"], codes.copy(), {"wav_pre": pre})

    def read_measurement(self, ch: str, name: str) -> MeasurementResult:
        if name not in self._MEAS:
            raise UnsupportedFeature(f"instrument measurement '{name}'")
        return self.measurement_value(ch, name, self.query_float(self._MEAS[name].format(s=f"CHAN{channel_index(ch)}")))

    def screenshot(self) -> bytes:
        return self.query_block(":DISP:DATA? PNG,COL")

    def get_settings(self) -> dict[str, str]:
        return {"setup": self.query_block(":SYST:SET?").hex()}
