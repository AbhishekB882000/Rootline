"""USBTMC messages over a fake USB port, and the choice between VISA and the Windows driver."""
from __future__ import annotations

import os
import struct
import sys
import tempfile
import unittest
from unittest import mock

import helpers  # noqa: F401  (puts the tool's folder on sys.path)

from oscilloscope.communication import transport as T
from oscilloscope.communication import usbtmc_windows as U
from oscilloscope.drivers.errors import CommunicationError, InstrumentTimeout, InvalidResponse

SCOPE = "USB0::0x2A8D::0x0386::CN64016121::INSTR"
IDN = b"KEYSIGHT TECHNOLOGIES,DSOX1204A,CN64016121,02.12\n"


class FakeScope:
    """The device side of USBTMC: checks every header, answers requests from ``replies``."""

    def __init__(self, replies: dict[bytes, bytes], packet: int = 1 << 30, transfer: int = 1 << 30) -> None:
        self.replies, self.packet, self.transfer = replies, packet, transfer
        self.commands: list[bytes] = []
        self.pending = b""
        self.bulk_in: list[bytes] = []
        self.silent = False
        self.closed = False
        self.open_request: int | None = None

    def write(self, data: bytes, timeout_s: float) -> None:
        msg, tag, inverse, size, attributes = struct.unpack("<BBBxIB3x", data[:12])
        assert tag and tag ^ inverse == 0xFF
        if msg == U.MSG_OUT:
            assert len(data) % 4 == 0 and attributes == 1
            command = data[12:12 + size]
            assert command.endswith(b"\n")
            self.commands.append(command.strip())
            self.pending = self.replies.get(command.strip(), b"")
            if self.open_request is not None and self.pending:        # like the DSOX1204A: the open request gets it
                tag, self.open_request = self.open_request, None
                part, self.pending = self.pending, b""
                self.answer(tag, part, last=True)
            return
        assert msg == U.REQUEST_IN and len(data) == 12
        assert self.open_request is None, "a second request while one is open"
        if self.silent or not self.pending:
            self.open_request = tag
            return
        part, self.pending = self.pending[:min(size, self.transfer)], self.pending[min(size, self.transfer):]
        self.answer(tag, part, last=not self.pending)

    def answer(self, tag: int, part: bytes, last: bool) -> None:
        raw = struct.pack("<BBBxIB3x", U.REQUEST_IN, tag, tag ^ 0xFF, len(part), int(last)) + part
        raw += bytes(-len(raw) % 4)
        self.bulk_in += [raw[i:i + self.packet] for i in range(0, len(raw), self.packet)]

    def read(self, size: int, timeout_s: float) -> bytes:
        if not self.bulk_in:
            raise InstrumentTimeout("no reply over USB")
        return self.bulk_in.pop(0)

    def close(self) -> None:
        self.closed = True


class Messages(unittest.TestCase):
    def test_query_and_write(self) -> None:
        scope = FakeScope({b"*IDN?": IDN})
        t = U.UsbtmcTransport(SCOPE, 1000, port=scope)
        self.assertEqual(t.query("*IDN?"), IDN.decode().strip())
        t.write(":CHAN1:DISP 1")
        self.assertEqual(scope.commands, [b"*IDN?", b":CHAN1:DISP 1"])
        t.close()
        self.assertTrue(scope.closed)

    def test_waveform_in_several_transfers_and_packets(self) -> None:
        payload = bytes(range(256)) * 41 + b"xyz"
        block = f"#8{len(payload):08d}".encode() + payload + b"\n"
        for packet, transfer in ((512, 1 << 30), (1 << 30, 1000), (64, 777), (1 << 30, 1 << 30)):
            with self.subTest(packet=packet, transfer=transfer):
                t = U.UsbtmcTransport(SCOPE, 1000, port=FakeScope({b":WAV:DATA?": block}, packet, transfer))
                self.assertEqual(t.query_block(":WAV:DATA?"), payload)

    def test_tags_run_1_to_255(self) -> None:
        t = U.UsbtmcTransport(SCOPE, 1000, port=FakeScope({b"*OPC?": b"1\n"}))
        self.assertEqual({t.query("*OPC?") for _ in range(300)}, {"1"})

    def test_timeout_then_a_late_reply_is_not_taken_for_the_next_one(self) -> None:
        scope = FakeScope({b"*IDN?": IDN, b"*OPC?": b"1\n"})
        t = U.UsbtmcTransport(SCOPE, 1000, port=scope)
        scope.silent = True
        with self.assertRaisesRegex(InstrumentTimeout, r"\*OPC\?"):
            t.query("*OPC?")
        scope.silent = False
        scope.open_request = None
        scope.answer(t._tag, b"1\n", last=True)                       # arrives after we gave up
        self.assertEqual(t.query("*IDN?"), IDN.decode().strip())
        scope.answer(77, b"stale\n", last=True)                       # ... or even later, during the next query
        self.assertEqual(t.query("*OPC?"), "1")

    def test_reply_after_an_unanswered_question_is_whole(self) -> None:
        scope = FakeScope({b"*IDN?": IDN})
        t = U.UsbtmcTransport(SCOPE, 1000, port=scope)
        with self.assertRaises(InstrumentTimeout):
            t.query(":WAV:PRE?")                                      # no data: the scope never answers
        self.assertEqual(t.query("*IDN?"), IDN.decode().strip())      # it answers the request that is still open
        self.assertEqual(t.query("*IDN?"), IDN.decode().strip())

    def test_garbage_and_unplugging_are_communication_errors(self) -> None:
        scope = FakeScope({})
        scope.bulk_in = [b"\x00" * 16]
        with self.assertRaises(CommunicationError):
            U.UsbtmcTransport(SCOPE, 1000, port=scope).query("*IDN?")
        scope.write = mock.Mock(side_effect=CommunicationError("USB transfer failed: device gone"))   # type: ignore[method-assign]
        with self.assertRaisesRegex(CommunicationError, "device gone"):
            U.UsbtmcTransport(SCOPE, 1000, port=scope).write("*CLS")
        self.assertTrue(issubclass(InvalidResponse, Exception))


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class WindowsPort(unittest.TestCase):
    """The real port class, on a file instead of the driver."""

    def test_reads_what_the_device_sent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "device")
            with open(path, "wb") as f:
                f.write(bytes([2, 1, 254]) + b" reply")
            port = U.WindowsUsbtmcPort(path)
            try:
                self.assertEqual(port.read(512, 1.0), bytes([2, 1, 254]) + b" reply")
                port.write(b"command!", 1.0)
                self.assertTrue(port.read(512, 1.0).startswith(b"command!"))
            finally:
                port.close()
            with self.assertRaises(CommunicationError):
                port.read(512, 1.0)


class Choice(unittest.TestCase):
    """VISA when it works; the Windows driver for USB when it doesn't."""

    def opened(self, resource: str, native: bool) -> str:
        with mock.patch.object(T.VisaBackend, "native", return_value=native), \
                mock.patch.object(T, "VisaTransport", return_value="visa"), \
                mock.patch.object(U, "UsbtmcTransport", return_value="driver"), \
                mock.patch.object(U, "list_usbtmc", return_value=[SCOPE]):
            return str(T.open_transport(resource, 1000))

    def test_choice(self) -> None:
        self.assertEqual(self.opened(SCOPE, native=True), "visa")
        self.assertEqual(self.opened(SCOPE, native=False), "driver")
        self.assertEqual(self.opened("TCPIP0::1.2.3.4::inst0::INSTR", native=False), "visa")
        self.assertEqual(self.opened("USB0::0x1AB1::0x04CE::X::INSTR", native=False), "visa")    # WinUSB device, via pyvisa-py

    def test_device_paths(self) -> None:
        match = U._PATH.search(r"\\?\usb#vid_2a8d&pid_0386#cn64016121#{a9fdbb24-128a-11d5-9961-00108335e361}")
        self.assertEqual(match.groups() if match else None, ("2a8d", "0386", "cn64016121"))
        self.assertIsInstance(U.list_usbtmc(), list)
        with self.assertRaisesRegex(CommunicationError, "not connected"):
            U.path_of("USB0::0x0000::0x0000::NONE::INSTR")


if __name__ == "__main__":
    unittest.main()
