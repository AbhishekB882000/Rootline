"""SCPI adapters against scripted transcripts (synthetic, from the programmer manuals).

The expected volts/times are computed by hand from each vendor's documented scaling formula, not
by calling the driver code, so the tests check the formulas independently. Passing these tests does
**not** validate an adapter on hardware (docs/DRIVER_DEVELOPMENT.md §5 checklist).
"""
from __future__ import annotations

import struct
import unittest

import numpy as np

from helpers import ScriptedTransport

from oscilloscope.communication.ieee488 import block_header, parse_block, parse_error
from oscilloscope.drivers.errors import AcquisitionError, InvalidResponse, OscilloscopeError, UnsupportedFeature
from oscilloscope.drivers.manufacturer_adapters import (
    KeysightInfiniiVisionDriver,
    RigolDriver,
    RohdeSchwarzRtbDriver,
    SiglentLimitedDriver,
    TektronixTbsDriver,
)
from oscilloscope.drivers.registry import adapter_for
from oscilloscope.drivers.scpi_driver import AUTOSCALE_TIMEOUT_S, GenericScpiDriver, channel_index, interface_of

IDNS = {
    "KEYSIGHT TECHNOLOGIES,DSOX1204G,CN60000000,2.12.2019071000": KeysightInfiniiVisionDriver,
    "AGILENT TECHNOLOGIES,DSO-X 2024A,MY50000000,02.43.2018020635": KeysightInfiniiVisionDriver,
    "RIGOL TECHNOLOGIES,DS1104Z,DS1ZA000000000,00.04.04.SP3": RigolDriver,
    "TEKTRONIX,TBS1052B,C010000,CF:91.1CT FV:v4.12": TektronixTbsDriver,
    "Rohde&Schwarz,RTB2004,1333.1005k04/100000,02.300": RohdeSchwarzRtbDriver,
    "Siglent Technologies,SDS1104X-E,SDSMMEBC000000,8.2.6.1.37R9": SiglentLimitedDriver,
    "KEITHLEY INSTRUMENTS INC.,MODEL 2000,1234567,A20": GenericScpiDriver,
    "TEKTRONIX,MSO44,C000000,CF:91.1CT FV:1.30": GenericScpiDriver,     # MSO4 isn't covered by the TBS adapter
}


def connect(cls, transport: ScriptedTransport):  # type: ignore[no-untyped-def]
    drv = cls(transport_factory=transport.factory())
    drv.connect(transport.resource, 2000)
    return drv


class Blocks(unittest.TestCase):
    def test_definite_block(self) -> None:
        self.assertEqual(parse_block(b"#15hello\n"), b"hello")
        self.assertEqual(parse_block(b"#210" + b"0123456789"), b"0123456789")
        self.assertEqual(parse_block(b"C1:WF DAT2,#14abcd\n"), b"abcd")     # vendor prefix before '#'

    def test_indefinite_block(self) -> None:
        self.assertEqual(parse_block(b"#0abc\n"), b"abc")

    def test_bad_blocks(self) -> None:
        for bad in (b"hello", b"#", b"#x12", b"#2", b"#15abc"):
            with self.subTest(bad=bad), self.assertRaises(InvalidResponse):
                parse_block(bad)

    def test_header_roundtrip(self) -> None:
        payload = bytes(range(200))
        self.assertEqual(parse_block(block_header(len(payload)) + payload + b"\n"), payload)

    def test_error_queue_reply(self) -> None:
        self.assertEqual(parse_error('-113,"Undefined header"'), (-113, "Undefined header"))
        self.assertEqual(parse_error('+0,"No error"'), (0, "No error"))
        with self.assertRaises(InvalidResponse):
            parse_error("garbage")


class Selection(unittest.TestCase):
    def test_adapter_for(self) -> None:
        for idn, expected in IDNS.items():
            with self.subTest(idn=idn):
                self.assertIs(adapter_for(idn), expected)

    def test_helpers(self) -> None:
        self.assertEqual(channel_index("ch2"), 2)
        with self.assertRaises(ValueError):
            channel_index("CHAN1")
        self.assertEqual(interface_of("USB0::0x1AB1::0x04CE::X::INSTR"), "USBTMC")
        self.assertEqual(interface_of("TCPIP0::10.0.0.5::5025::SOCKET"), "LAN")
        self.assertEqual(interface_of("ASRL3::INSTR"), "SERIAL")
        self.assertEqual(interface_of("GPIB0::7::INSTR"), "GPIB")

    def test_channel_count_from_model(self) -> None:
        for model, channels in (("DS1104Z", 4), ("DS1202Z-E", 2), ("TBS1052B", 2), ("RTB2004", 4),
                                ("DSOX1204G", 4), ("WEIRDSCOPE", 4)):
            with self.subTest(model=model):
                self.assertEqual(KeysightInfiniiVisionDriver().channel_count(model), channels)


class Common(unittest.TestCase):
    def test_identify_and_ping(self) -> None:
        t = ScriptedTransport(queries={"*IDN?": "RIGOL TECHNOLOGIES,DS1104Z,DS1ZA000000000,00.04.04.SP3"})
        drv = connect(RigolDriver, t)
        self.assertEqual(t.written[0], "*CLS")
        info = drv.identify()
        self.assertEqual((info.manufacturer, info.model, info.serial, info.channels, info.interface),
                         ("RIGOL TECHNOLOGIES", "DS1104Z", "DS1ZA000000000", 4, "USBTMC"))
        self.assertFalse(info.simulated)
        drv.ping()
        t.queries["*OPC?"] = "0"
        with self.assertRaises(InvalidResponse):
            drv.ping()

    def test_bad_idn(self) -> None:
        drv = connect(RigolDriver, ScriptedTransport(queries={"*IDN?": ""}))
        with self.assertRaises(InvalidResponse):
            drv.identify()

    def test_error_queue_is_drained_and_rejection_raises(self) -> None:
        t = ScriptedTransport(queries={":SYST:ERR?": ['-222,"Data out of range"', '+0,"No error"']})
        drv = connect(KeysightInfiniiVisionDriver, t)
        with self.assertRaises(OscilloscopeError) as ctx:
            drv.configure_timebase(1e-3, 0.0)
        self.assertEqual(ctx.exception.instrument_errors, ['-222,Data out of range'])

    def test_capability_probe_failure_is_explained(self) -> None:
        t = ScriptedTransport(queries={
            "*IDN?": "KEYSIGHT TECHNOLOGIES,DSOX1204G,CN1,2.12",
            ":WAV:PRE?": "0,0,1000,1,1e-6,0,0,0.04,0,128",
            ":TRIG:EDGE:LEV?": "0.0",
            ":MEAS:FREQ? CHAN1": "9.9E37",
            # the measurement probe leaves an error in the queue → auto_measurements removed
            ":SYST:ERR?": ['+0,"No error"', '+0,"No error"', '+0,"No error"', '-113,"Undefined header"',
                           '+0,"No error"'],
        })
        drv = connect(KeysightInfiniiVisionDriver, t)
        drv.identify()
        caps = drv.detect_capabilities()
        self.assertTrue(caps.waveform_export and caps.trigger_config and caps.live_waveform)
        self.assertFalse(caps.auto_measurements)
        self.assertIn("Undefined header", caps.notes["auto_measurements"])
        self.assertIn("not yet validated", caps.notes["_validation"])

    def test_no_value_measurement_is_invalid(self) -> None:
        t = ScriptedTransport(queries={":MEAS:FREQ? CHAN1": "9.9E+37", ":MEAS:VPP? CHAN2": "+2.4E+01"})
        drv = connect(KeysightInfiniiVisionDriver, t)
        self.assertFalse(drv.read_measurement("CH1", "FREQ").is_valid)
        vpp = drv.read_measurement("CH2", "VPP")
        self.assertTrue(vpp.is_valid)
        self.assertEqual((vpp.value, vpp.unit, vpp.source.value), (24.0, "V", "INSTRUMENT"))
        with self.assertRaises(UnsupportedFeature):
            drv.read_measurement("CH1", "TELEPATHY")


class Keysight(unittest.TestCase):
    def test_configure_channel_commands(self) -> None:
        t = ScriptedTransport()
        drv = connect(KeysightInfiniiVisionDriver, t)
        drv.configure_channel("CH1", True, 5.0, -1.5, "DC", 10.0, True)
        self.assertEqual(t.written[1:], [":CHAN1:DISP 1", ":CHAN1:PROB 10", ":CHAN1:SCAL 5", ":CHAN1:OFFS -1.5",
                                         ":CHAN1:COUP DC", ":CHAN1:BWL 1"])
        with self.assertRaises(UnsupportedFeature):
            drv.configure_channel("CH1", True, 5.0, 0.0, "GND", 10.0)

    def test_acquire_scales_with_infiniivision_formula(self) -> None:
        codes = bytes([0, 128, 255])
        t = ScriptedTransport(queries={"*IDN?": "KEYSIGHT TECHNOLOGIES,DSOX1204G,CN1,2.12",
                                       ":WAV:PRE?": "+0,+0,+3,+1,+1.0E-06,-1.0E-03,+0,+4.0E-02,+1.0E+00,+128", ":CHAN1:DISP?": "1",
                                       ":CHAN2:DISP?": "0"},
                              blocks={":WAV:DATA?": codes})
        drv = connect(KeysightInfiniiVisionDriver, t)
        w = drv.acquire_waveform("CH1")
        # V = (code - yref) * yinc + yorig, computed by hand:
        np.testing.assert_allclose(w.samples, [(0 - 128) * 0.04 + 1, 1.0, (255 - 128) * 0.04 + 1])
        self.assertAlmostEqual(w.t0, -1e-3)
        self.assertAlmostEqual(w.dt, 1e-6)
        np.testing.assert_array_equal(w.raw, [0, 128, 255])
        self.assertEqual(w.origin, "HARDWARE")
        self.assertIn("wav_pre", w.preamble)
        self.assertIn(":WAV:SOUR CHAN1", t.written)
        with self.assertRaisesRegex(AcquisitionError, "CH2 is switched off"):
            drv.acquire_waveform("CH2")

    def test_front_panel(self) -> None:
        """Replies as the DSOX1204A gave them (2026-12-03); CH2-CH4 off."""
        q = {"*IDN?": "KEYSIGHT TECHNOLOGIES,DSOX1204A,CN64016121,02.12.2021071625", ":TIM:SCAL?": "+200.0E-06",
             ":TIM:POS?": "+0.0E+00", ":TRIG:EDGE:SOUR?": "CHAN1", ":TRIG:EDGE:LEV?": "-3.0500E+00", ":TRIG:EDGE:SLOP?": "POS",
             ":TRIG:SWE?": "AUTO"}
        for n in range(1, 5):
            q |= {f":CHAN{n}:DISP?": str(int(n == 1)), f":CHAN{n}:SCAL?": "+5.00E+00", f":CHAN{n}:OFFS?": "-12.8500E+00",
                  f":CHAN{n}:PROB?": "+10.000000E+00", f":CHAN{n}:COUP?": "DC", f":CHAN{n}:BWL?": "0"}
        panel = connect(KeysightInfiniiVisionDriver, ScriptedTransport(queries=q)).read_front_panel()
        self.assertEqual([ch for ch, s in panel.channels.items() if s.enabled], ["CH1"])
        self.assertEqual((panel.channels["CH1"].volts_per_div, panel.channels["CH1"].offset), (5.0, -12.85))
        self.assertEqual((panel.trigger_source, panel.trigger_level, panel.trigger_slope, panel.trigger_mode),
                         ("CH1", -3.05, "RISE", "AUTO"))

    def test_auto_mode_forces_the_trigger_on_a_dc_level(self) -> None:
        t = ScriptedTransport(queries={":TER?": "+0", ":TRIG:SWE?": "AUTO", ":TIM:RANG?": "+2.0E-03",
                                       ":OPER:COND?": ["+40", "+40", "+0"]})
        drv = connect(KeysightInfiniiVisionDriver, t)
        drv._sleep = lambda s: None
        self.assertTrue(drv.single(1.0))
        self.assertEqual(t.written[-2:], [":SING", ":TRIG:FORC"])

    def test_single_waits_for_trigger_event(self) -> None:
        t = ScriptedTransport(queries={":TER?": ["+0", "+0", "+0", "+1"], ":TRIG:SWE?": "NORM"})
        drv = connect(KeysightInfiniiVisionDriver, t)
        drv._sleep = lambda s: None
        self.assertTrue(drv.single(1.0))
        t.queries[":TER?"] = "+0"
        self.assertFalse(drv.single(0.05))
        self.assertEqual(t.written[-1], ":STOP")


class Rigol(unittest.TestCase):
    def test_acquire_scales_with_rigol_formula(self) -> None:
        t = ScriptedTransport(queries={"*IDN?": "RIGOL TECHNOLOGIES,DS1104Z,DS1ZA0,00.04",
                                       ":WAV:PRE?": "0,0,4,1,2.000000e-06,-6.000000e-03,0,4.000000e-02,0,127"},
                              blocks={":WAV:DATA?": bytes([27, 127, 202, 227])})
        drv = connect(RigolDriver, t)
        w = drv.acquire_waveform("CH2")
        # V = (code - yorigin - yreference) * yincrement
        np.testing.assert_allclose(w.samples, [-4.0, 0.0, 3.0, 4.0])
        self.assertAlmostEqual(w.t0, -6e-3)
        self.assertEqual(t.written[1:4], [":WAV:SOUR CHAN2", ":WAV:MODE NORM", ":WAV:FORM BYTE"])

    def test_trigger_and_single(self) -> None:
        t = ScriptedTransport(queries={":TRIG:STAT?": ["WAIT", "TD", "STOP"]})
        drv = connect(RigolDriver, t)
        drv._sleep = lambda s: None
        drv.configure_trigger("CH1", 0.0, "FALL", "NORMAL")
        self.assertIn(":TRIG:EDG:SLOP NEG", t.written)
        self.assertIn(":TRIG:SWE NORM", t.written)
        self.assertTrue(drv.single(1.0))


class Tektronix(unittest.TestCase):
    def test_acquire_signed_codes_with_wfmpre(self) -> None:
        t = ScriptedTransport(queries={"*IDN?": "TEKTRONIX,TBS1052B,C010000,CF:91.1CT FV:v4.12",
                                       "WFMPRE:YMULT?": "4.0E-1", "WFMPRE:YOFF?": "-2.5E1", "WFMPRE:YZERO?": "0.0",
                                       "WFMPRE:XINCR?": "4.0E-6", "WFMPRE:XZERO?": "-5.0E-3",
                                       "WFMPRE:PT_OFF?": "0"},
                              blocks={"CURV?": struct.pack("4b", -100, -25, 0, 100)})
        drv = connect(TektronixTbsDriver, t)
        w = drv.acquire_waveform("CH1")
        # V = (code - YOFF) * YMULT + YZERO
        np.testing.assert_allclose(w.samples, [(-100 + 25) * 0.4, 0.0, 25 * 0.4, 125 * 0.4])
        self.assertAlmostEqual(w.t0, -5e-3)
        self.assertEqual(w.raw.dtype, np.int8)

    def test_offset_becomes_position_and_errors_via_esr(self) -> None:
        t = ScriptedTransport(queries={"*ESR?": ["32", "0"], "EVMSG?": '113,"Undefined header"'})
        drv = connect(TektronixTbsDriver, t)
        with self.assertRaises(OscilloscopeError) as ctx:
            drv.configure_channel("CH1", True, 2.0, 1.0, "DC", 10.0)
        self.assertIn("CH1:POS -0.5", t.written)
        self.assertIn("*ESR? = 32", ctx.exception.instrument_errors)


class RohdeSchwarz(unittest.TestCase):
    def test_real32_data(self) -> None:
        values = [-12.0, -11.5, 8.75, 9.0]
        t = ScriptedTransport(queries={"*IDN?": "Rohde&Schwarz,RTB2004,1333.1005k04/100000,02.300",
                                       "CHAN1:DATA:HEAD?": "-2.0E-3,2.0E-3,4,1"},
                              blocks={"CHAN1:DATA?": struct.pack("<4f", *values)})
        drv = connect(RohdeSchwarzRtbDriver, t)
        w = drv.acquire_waveform("CH1")
        np.testing.assert_allclose(w.samples, values)
        self.assertAlmostEqual(w.dt, 1e-3)
        self.assertAlmostEqual(w.t0, -2e-3)
        self.assertIsNone(w.raw)

    def test_length_mismatch_is_an_error(self) -> None:
        t = ScriptedTransport(queries={"*IDN?": "Rohde&Schwarz,RTB2004,1,02.300", "CHAN1:DATA:HEAD?": "0,1,8,1"},
                              blocks={"CHAN1:DATA?": struct.pack("<2f", 1.0, 2.0)})
        drv = connect(RohdeSchwarzRtbDriver, t)
        with self.assertRaises(InvalidResponse):
            drv.acquire_waveform("CH1")

    def test_coupling_names(self) -> None:
        t = ScriptedTransport()
        drv = connect(RohdeSchwarzRtbDriver, t)
        drv.configure_channel("CH2", True, 1.0, 0.0, "AC", 1.0)
        self.assertIn("CHAN2:COUP ACL", t.written)
        self.assertIn("PROB2:SET:ATT:MAN 1", t.written)


class Autoscale(unittest.TestCase):
    """Autoscale takes seconds: its *OPC? waits up to AUTOSCALE_TIMEOUT_S, everything else keeps 2 s.
    On 2026-12-07 the DSOX1204A answered after the 2 s time-out every time (late reply, -410 / -420)."""

    class Timed(ScriptedTransport):
        def __init__(self, **kw) -> None:  # type: ignore[no-untyped-def]
            super().__init__(**kw)
            self.opc_timeouts: list[int] = []

        def query(self, command: str) -> str:
            if command == "*OPC?":
                self.opc_timeouts.append(self.timeout_ms)
            return super().query(command)

    def test_each_vendor_waits_long_enough_then_restores(self) -> None:
        for cls, command in ((KeysightInfiniiVisionDriver, ":AUT"), (RigolDriver, ":AUT"),
                             (RohdeSchwarzRtbDriver, "AUT"), (TektronixTbsDriver, "AUTOS EXEC")):
            with self.subTest(cls.__name__):
                t = self.Timed()
                drv = connect(cls, t)
                drv.autoscale()
                self.assertEqual(t.written[-1], command)
                self.assertEqual(t.opc_timeouts, [int(AUTOSCALE_TIMEOUT_S * 1000)])
                self.assertEqual(t.timeout_ms, 2000)

    def test_normal_time_out_comes_back_after_a_failure(self) -> None:
        from oscilloscope.drivers.errors import InstrumentTimeout

        t = self.Timed(queries={"*OPC?": InstrumentTimeout("no reply")})
        drv = connect(KeysightInfiniiVisionDriver, t)
        with self.assertRaises(InstrumentTimeout):
            drv.autoscale()
        self.assertEqual(t.timeout_ms, 2000)


class GenericAndLimited(unittest.TestCase):
    def test_generic_mode_reports_instead_of_guessing(self) -> None:
        t = ScriptedTransport(queries={"*IDN?": "KEITHLEY INSTRUMENTS INC.,MODEL 2000,1,A20"})
        drv = connect(GenericScpiDriver, t)
        drv.identify()
        caps = drv.detect_capabilities()
        self.assertFalse(any(caps.supports(f) for f in caps.FEATURES))
        self.assertIn("generic mode", caps.reason("live_waveform"))
        for call in (lambda: drv.run(), lambda: drv.single(1.0), lambda: drv.acquire_waveform("CH1"),
                     lambda: drv.configure_timebase(1e-3, 0)):
            with self.assertRaises(UnsupportedFeature):
                call()
        self.assertEqual(drv.read_errors(), [])            # *ESR? path, no SYST:ERR? assumed

    def test_siglent_is_recognised_but_limited(self) -> None:
        caps = SiglentLimitedDriver().detect_capabilities()
        self.assertIn("WAVEDESC", caps.reason("waveform_export"))


if __name__ == "__main__":
    unittest.main()
