"""Rohde & Schwarz RTB2000 / RTM3000 / RTA4000.

Commands from the RTB2000 user manual (remote control chapter). **Not yet validated on hardware.**
Waveforms are read as ``FORM REAL,32`` (little-endian float32 volts), so the instrument does the
scaling and there are no raw ADC codes. ``CHAN<n>:DATA:HEAD?`` gives
``xstart, xstop, record_length, values_per_sample``.
"""
from __future__ import annotations

from typing import Literal

import numpy as np

from oscilloscope.drivers.errors import InstrumentTimeout, InvalidResponse, UnsupportedFeature
from oscilloscope.drivers.scpi_driver import AUTOSCALE_TIMEOUT_S, ScpiOscilloscopeDriver, channel_index
from oscilloscope.models.measurement import MeasurementResult
from oscilloscope.models.waveform import Waveform


class RohdeSchwarzRtbDriver(ScpiOscilloscopeDriver):
    display_name = "Rohde & Schwarz RTB/RTM/RTA"
    manufacturer_re = r"ROHDE|R&S|R\s?&\s?S"
    model_re = r"^RT[BMA]"
    priority = 10
    assumed_features = frozenset({"live_waveform", "multi_channel", "auto_measurements", "trigger_config",
                                  "screenshot", "waveform_export", "single_trigger", "autoscale"})
    capability_probes = {"waveform_export": "CHAN1:DATA:HEAD?", "trigger_config": "TRIG:A:MODE?"}
    measurement_names = frozenset({"FREQ", "PERIOD", "VPP", "VMAX", "VMIN", "VAVG", "VRMS", "RISE", "FALL"})
    _MAIN = {"FREQ": "FREQ", "PERIOD": "PER", "VPP": "PEAK", "VMAX": "UPE", "VMIN": "LPE", "VAVG": "MEAN",
             "VRMS": "RMS", "RISE": "RTIM", "FALL": "FTIM"}
    _COUPLING = {"DC": "DCL", "AC": "ACL", "GND": "GND"}

    def configure_channel(self, ch: str, enabled: bool, volts_per_div: float, offset: float, coupling: str,
                          probe_atten: float, bw_limit: bool = False) -> None:
        n = channel_index(ch)
        self.write(f"CHAN{n}:STAT {'ON' if enabled else 'OFF'}")
        self.write(f"PROB{n}:SET:ATT:MAN {probe_atten:g}")
        self.write(f"CHAN{n}:SCAL {volts_per_div:g}")
        self.write(f"CHAN{n}:OFFS {offset:g}")
        self.write(f"CHAN{n}:COUP {self._COUPLING[coupling]}")
        self.write(f"CHAN{n}:BAND {'B20' if bw_limit else 'FULL'}")
        self.check(f"{ch} settings")
        self.remember_channel(ch, enabled, volts_per_div, offset, coupling, probe_atten, bw_limit)

    def configure_timebase(self, sec_per_div: float, position: float) -> None:
        self.write(f"TIM:SCAL {sec_per_div:g}")
        self.write(f"TIM:POS {position:g}")
        self.check("timebase")

    def configure_trigger(self, source: str, level: float, slope: Literal["RISE", "FALL"],
                          mode: Literal["AUTO", "NORMAL", "SINGLE"]) -> None:
        n = channel_index(source)
        self.write("TRIG:A:TYPE EDGE")
        self.write(f"TRIG:A:SOUR CH{n}")
        self.write(f"TRIG:A:LEV{n}:VAL {level:g}")
        self.write(f"TRIG:A:EDGE:SLOP {self.slope_word(slope)}")
        self.write(f"TRIG:A:MODE {'AUTO' if mode == 'AUTO' else 'NORM'}")
        self.check("trigger")

    def run(self) -> None:
        self.write("RUN")

    def stop(self) -> None:
        self.write("STOP")

    def single(self, timeout_s: float) -> bool:
        """``SING;*OPC?`` returns 1 once the acquisition has completed."""
        transport = self.transport
        previous = transport.timeout_ms
        transport.timeout_ms = int(timeout_s * 1000) + previous
        try:
            reply = self.query("SING;*OPC?")
        except InstrumentTimeout:
            transport.timeout_ms = previous
            self.write("STOP")
            return False
        finally:
            transport.timeout_ms = previous
        return reply.strip().lstrip("+") == "1"

    def autoscale(self) -> None:
        self.write("AUT")
        self.wait_complete(AUTOSCALE_TIMEOUT_S)

    def acquire_waveform(self, ch: str) -> Waveform:
        n = channel_index(ch)
        self.write("FORM REAL,32")
        self.write("FORM:BORD LSBF")
        self.write(f"CHAN{n}:DATA:POIN DEF")
        head = [p.strip() for p in self.query(f"CHAN{n}:DATA:HEAD?").split(",")]
        try:
            x_start, x_stop, length = float(head[0]), float(head[1]), int(float(head[2]))
        except (IndexError, ValueError):
            raise InvalidResponse(f"Unexpected response to 'CHAN{n}:DATA:HEAD?': '{','.join(head)}'") from None
        volts = np.frombuffer(self.query_block(f"CHAN{n}:DATA?"), dtype="<f4").astype(np.float64)
        if volts.size == 0 or volts.size != length:
            raise InvalidResponse(f"{ch}: expected {length} samples, got {volts.size}")
        dt = (x_stop - x_start) / length
        return self.make_waveform(ch, volts, x_start, dt, None,
                                  {"data_head": {"x_start": x_start, "x_stop": x_stop, "length": length}})

    def read_measurement(self, ch: str, name: str) -> MeasurementResult:
        if name not in self._MAIN:
            raise UnsupportedFeature(f"instrument measurement '{name}'")
        self.write(f"MEAS1:SOUR CH{channel_index(ch)}")
        self.write(f"MEAS1:MAIN {self._MAIN[name]}")
        self.write("MEAS1 ON")
        return self.measurement_value(ch, name, self.query_float("MEAS1:RES:ACT?"))

    def screenshot(self) -> bytes:
        self.write("HCOP:LANG PNG")
        return self.query_block("HCOP:DATA?")
