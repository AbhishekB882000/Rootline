"""Tektronix TBS1000 / TBS2000 family.

Commands from the TBS1000 programmer manual (``WFMPre`` / ``CURVe`` / ``ACQuire:STOPAfter``).
**Not yet validated on hardware.** MSO/DPO 4/5/6 series use ``WFMOutpre`` and other channel commands;
they fall back to generic mode until an adapter for them is added and validated.

Scaling: ``V = (code − YOFf) · YMUlt + YZEro``; ``t = XZEro + (i − PT_Off) · XINcr``; signed 8-bit
codes (``RIBinary`` width 1). The TBS uses a vertical *position* in divisions, so the requested
offset (volts) is converted: ``position = −offset / (V/div)``.
"""
from __future__ import annotations

from typing import Literal

import numpy as np

from oscilloscope.drivers.errors import InvalidResponse, UnsupportedFeature
from oscilloscope.drivers.scpi_driver import AUTOSCALE_TIMEOUT_S, ScpiOscilloscopeDriver, channel_index
from oscilloscope.models.measurement import MeasurementResult
from oscilloscope.models.waveform import Waveform


class TektronixTbsDriver(ScpiOscilloscopeDriver):
    display_name = "Tektronix TBS"
    manufacturer_re = r"TEKTRONIX"
    model_re = r"^TBS\s?[12]\d{3}"
    priority = 10
    error_query = None                       # TBS: *ESR? + EVMsg? instead of SYST:ERR?
    assumed_features = frozenset({"live_waveform", "multi_channel", "auto_measurements", "trigger_config",
                                  "waveform_export", "single_trigger", "autoscale"})
    capability_probes = {"waveform_export": "WFMPRE:YMULT?", "trigger_config": "TRIG:MAIN:LEVEL?"}
    unsupported_notes = {"screenshot": "Screen capture commands differ by TBS model; not implemented"}
    measurement_names = frozenset({"FREQ", "PERIOD", "VPP", "VMAX", "VMIN", "VAVG", "VRMS", "RISE", "FALL",
                                   "PWIDTH", "NWIDTH"})
    _TYPES = {"FREQ": "FREQ", "PERIOD": "PERI", "VPP": "PK2", "VMAX": "MAXI", "VMIN": "MINI", "VAVG": "MEAN",
              "VRMS": "CRMS", "RISE": "RIS", "FALL": "FALL", "PWIDTH": "PWI", "NWIDTH": "NWI"}

    def read_errors(self) -> list[str]:
        esr = int(self.query_float("*ESR?"))
        if not esr & 0b0011_1100:
            return []
        return [f"*ESR? = {esr}", self.query("EVMSG?")]

    def configure_channel(self, ch: str, enabled: bool, volts_per_div: float, offset: float, coupling: str,
                          probe_atten: float, bw_limit: bool = False) -> None:
        n = channel_index(ch)
        self.write(f"SEL:CH{n} {'ON' if enabled else 'OFF'}")
        self.write(f"CH{n}:PRO {probe_atten:g}")
        self.write(f"CH{n}:SCA {volts_per_div:g}")
        self.write(f"CH{n}:POS {-offset / volts_per_div:g}")
        self.write(f"CH{n}:COUP {coupling}")
        self.write(f"CH{n}:BAN {'ON' if bw_limit else 'OFF'}")
        self.check(f"{ch} settings")
        self.remember_channel(ch, enabled, volts_per_div, offset, coupling, probe_atten, bw_limit)

    def configure_timebase(self, sec_per_div: float, position: float) -> None:
        self.write(f"HOR:MAI:SCA {sec_per_div:g}")
        self.write(f"HOR:MAI:POS {position:g}")
        self.check("timebase")

    def configure_trigger(self, source: str, level: float, slope: Literal["RISE", "FALL"],
                          mode: Literal["AUTO", "NORMAL", "SINGLE"]) -> None:
        self.write("TRIG:MAI:TYP EDGE")
        self.write(f"TRIG:MAI:EDGE:SOU CH{channel_index(source)}")
        self.write(f"TRIG:MAI:LEV {level:g}")
        self.write(f"TRIG:MAI:EDGE:SLO {self.slope_word(slope, 'RIS', 'FALL')}")
        self.write(f"TRIG:MAI:MOD {'AUTO' if mode == 'AUTO' else 'NORM'}")
        self.check("trigger")

    def run(self) -> None:
        self.write("ACQ:STOPA RUNST")
        self.write("ACQ:STATE RUN")

    def stop(self) -> None:
        self.write("ACQ:STATE STOP")

    def single(self, timeout_s: float) -> bool:
        self.write("ACQ:STOPA SEQ")
        self.write("ACQ:STATE RUN")
        self._sleep(0.05)
        if self.wait_until(lambda: self.query("ACQ:STATE?").strip() == "0", timeout_s):
            return True
        self.write("ACQ:STATE STOP")
        return False

    def autoscale(self) -> None:
        self.write("AUTOS EXEC")
        self.wait_complete(AUTOSCALE_TIMEOUT_S)

    def acquire_waveform(self, ch: str) -> Waveform:
        n = channel_index(ch)
        self.write(f"DAT:SOU CH{n}")
        self.write("DAT:ENC RIB")
        self.write("DAT:WID 1")
        self.write("DAT:STAR 1")
        self.write("DAT:STOP 2500")
        pre = {key: self.query_float(f"WFMPRE:{key}?") for key in ("YMULT", "YOFF", "YZERO", "XINCR", "XZERO", "PT_OFF")}
        codes = np.frombuffer(self.query_block("CURV?"), dtype=np.int8)
        if codes.size == 0:
            raise InvalidResponse(f"{ch}: the instrument returned no samples")
        volts = (codes.astype(np.float64) - pre["YOFF"]) * pre["YMULT"] + pre["YZERO"]
        t0 = pre["XZERO"] + (0 - pre["PT_OFF"]) * pre["XINCR"]
        return self.make_waveform(ch, volts, t0, pre["XINCR"], codes.copy(), {"wfmpre": pre})

    def read_measurement(self, ch: str, name: str) -> MeasurementResult:
        if name not in self._TYPES:
            raise UnsupportedFeature(f"instrument measurement '{name}'")
        self.write(f"MEASU:IMM:SOU CH{channel_index(ch)}")
        self.write(f"MEASU:IMM:TYP {self._TYPES[name]}")
        return self.measurement_value(ch, name, self.query_float("MEASU:IMM:VAL?"))
