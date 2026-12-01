"""Discovery, driver selection for a chosen resource, manual addresses and the VISA transport."""
from __future__ import annotations

import unittest
from unittest import mock

from helpers import ScriptedTransport

from oscilloscope.communication import discovery
from oscilloscope.communication import transport as transport_module
from oscilloscope.communication.transport import VI_ERROR_TMO, VisaTransport
from oscilloscope.drivers.errors import CommunicationError, InstrumentTimeout
from oscilloscope.drivers.manufacturer_adapters import RigolDriver
from oscilloscope.drivers.registry import driver_factory, probe_idn
from oscilloscope.drivers.simulated_driver import SimulatedOscilloscopeDriver
from oscilloscope.utils.validators import normalise_resource

RIGOL = "USB0::0x1AB1::0x04CE::DS1ZA000000000::INSTR"
DEAD = "TCPIP0::10.0.0.99::inst0::INSTR"


def fake_factory(resource: str, timeout_ms: int) -> ScriptedTransport:
    if resource == DEAD:
        raise CommunicationError("VI_ERROR_RSRC_NFOUND")
    if resource.startswith("ASRL"):
        return ScriptedTransport(resource, queries={"*IDN?": InstrumentTimeout("no reply")})
    return ScriptedTransport(resource, queries={"*IDN?": "RIGOL TECHNOLOGIES,DS1104Z,DS1ZA000000000,00.04.04"})


class Discovery(unittest.TestCase):
    def scan(self, resources: list[str], **kwargs) -> discovery.DiscoveryResult:  # type: ignore[no-untyped-def]
        return discovery.discover(list_resources=lambda q: resources, transport_factory=fake_factory,
                                  mdns=lambda: [], **kwargs)

    def test_lists_simulator_first_and_identifies(self) -> None:
        result = self.scan([RIGOL, DEAD, "ASRL1::INSTR"])
        sim, rigol, dead = result.instruments
        self.assertTrue(sim.simulated and sim.connectable and "SIMULATED" in sim.message)
        self.assertEqual((rigol.status, rigol.model, rigol.driver_name), ("OK", "DS1104Z", "Rigol DS/MSO"))
        self.assertEqual(dead.status, "UNRESPONSIVE")
        self.assertFalse(dead.connectable)
        self.assertNotIn("ASRL1::INSTR", [i.resource for i in result.instruments])   # serial is opt-in

    def test_serial_probing_is_opt_in(self) -> None:
        result = self.scan(["ASRL1::INSTR"], probe_serial=True)
        serial = result.instruments[1]
        self.assertEqual((serial.resource, serial.status), ("ASRL1::INSTR", "UNRESPONSIVE"))

    def test_warnings(self) -> None:
        result = self.scan([])
        self.assertTrue(any("No oscilloscopes detected" in w for w in result.warnings))
        self.assertTrue(any("Pico" in w for w in result.warnings))

    def test_mdns_failure_is_reported_not_fatal(self) -> None:
        def broken() -> list[str]:
            raise OSError("no multicast")

        result = discovery.discover(list_resources=lambda q: [RIGOL], transport_factory=fake_factory, mdns=broken)
        self.assertTrue(any("mDNS" in w for w in result.warnings))
        self.assertEqual(len(result.instruments), 2)

    def test_mdns_results_are_identified(self) -> None:
        result = discovery.discover(list_resources=lambda q: [], transport_factory=fake_factory,
                                    mdns=lambda: ["TCPIP0::10.0.0.7::inst0::INSTR"])
        self.assertEqual(result.instruments[1].status, "OK")


class Factory(unittest.TestCase):
    def test_simulator_factory(self) -> None:
        self.assertIsInstance(driver_factory("sim", None)(), SimulatedOscilloscopeDriver)

    def test_adapter_from_discovered_idn(self) -> None:
        drv = driver_factory(RIGOL, "RIGOL TECHNOLOGIES,DS1104Z,X,1", transport_factory=fake_factory)()
        self.assertIsInstance(drv, RigolDriver)

    def test_manual_address_is_probed_once(self) -> None:
        self.assertTrue(probe_idn(RIGOL, fake_factory).startswith("RIGOL"))
        self.assertIsInstance(driver_factory(RIGOL, None, transport_factory=fake_factory)(), RigolDriver)


class Addresses(unittest.TestCase):
    def test_normalise(self) -> None:
        cases = {
            "192.168.1.50": "TCPIP0::192.168.1.50::inst0::INSTR",
            "192.168.1.50:5025": "TCPIP0::192.168.1.50::5025::SOCKET",
            " sim ": "SIM",
            RIGOL: RIGOL,
            "TCPIP0::192.168.1.50::hislip0::INSTR": "TCPIP0::192.168.1.50::hislip0::INSTR",
            "GPIB0::7::INSTR": "GPIB0::7::INSTR",
            "ASRL3::INSTR": "ASRL3::INSTR",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(normalise_resource(text), expected)

    def test_rejects(self) -> None:
        for bad in ("", "   ", "hello", "192.168.1.50:99999", "http://192.168.1.50", "256.1.1.1"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                normalise_resource(bad)


class FakeVisaError(Exception):
    def __init__(self, code: int) -> None:
        super().__init__(f"VISA error {code}")
        self.error_code = code


class FakeInstrument:
    def __init__(self) -> None:
        self.timeout = 0
        self.chunk_size = 0
        self.read_termination = None
        self.write_termination = None
        self.writes: list[str] = []
        self.raw = b"#14abcd\n"
        self.fail: Exception | None = None
        self.closed = False

    def write(self, cmd: str) -> None:
        if self.fail:
            raise self.fail
        self.writes.append(cmd)

    def query(self, cmd: str) -> str:
        if self.fail:
            raise self.fail
        return "RIGOL,DS1104Z,X,1\n"

    def read_raw(self) -> bytes:
        return self.raw

    def close(self) -> None:
        self.closed = True


class VisaTransportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.inst = FakeInstrument()
        rm = mock.Mock()
        rm.open_resource.return_value = self.inst
        patch_acq = mock.patch.object(transport_module.VisaBackend, "acquire", return_value=rm)
        patch_rel = mock.patch.object(transport_module.VisaBackend, "release")
        self.release = patch_rel.start()
        patch_acq.start()
        self.addCleanup(mock.patch.stopall)

    def test_query_block_and_termination(self) -> None:
        t = VisaTransport("TCPIP0::1.2.3.4::5025::SOCKET", 1500)
        self.assertEqual(self.inst.read_termination, "\n")
        self.assertEqual(t.timeout_ms, 1500)
        self.assertEqual(t.query("*IDN?"), "RIGOL,DS1104Z,X,1")
        self.assertEqual(t.query_block(":WAV:DATA?"), b"abcd")
        t.close()
        self.assertTrue(self.inst.closed)
        self.release.assert_called_once()

    def test_errors_are_translated(self) -> None:
        t = VisaTransport(RIGOL, 1000)
        self.inst.fail = FakeVisaError(VI_ERROR_TMO)
        with self.assertRaises(InstrumentTimeout):
            t.query("*IDN?")
        self.inst.fail = FakeVisaError(-1073807298)
        with self.assertRaises(CommunicationError):
            t.write("*CLS")


if __name__ == "__main__":
    unittest.main()
