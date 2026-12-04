"""USB scopes on Windows without a VISA library.

Keysight IO Libraries and NI-VISA consist of a Windows driver for USB test instruments and a large VISA
library on top. When only the driver works (a company policy that blocks registry tools breaks the
library's installation), the tool talks to the driver itself: ordinary reads and writes on the device,
carrying the USBTMC messages that VISA would build.

* :class:`UsbtmcTransport`: the USBTMC bulk messages (USB488 ``DEV_DEP_MSG_OUT`` / ``REQUEST_DEV_DEP_MSG_IN``),
  independent of Windows, tested with a fake port.
* :class:`WindowsUsbtmcPort`: one open device of the driver's class, with time-outs.
"""
from __future__ import annotations

import ctypes
import logging
import re
import struct
import sys
import time
from typing import Protocol

from oscilloscope.communication.ieee488 import parse_block
from oscilloscope.communication.usb_presence import _Guid
from oscilloscope.drivers.errors import CommunicationError, InstrumentTimeout, InvalidResponse

LOGGER = logging.getLogger(__name__)

HEADER = 12
MSG_OUT, REQUEST_IN = 1, 2
MAX_TRANSFER = 1 << 20            # bytes asked for per request; longer replies take several
LATE_REPLY_S = 0.3                # after a time-out: how long to look for the late reply before the next command


class Port(Protocol):
    def write(self, data: bytes, timeout_s: float) -> None: ...

    def read(self, size: int, timeout_s: float) -> bytes: ...

    def close(self) -> None: ...


class UsbtmcTransport:
    """A :class:`~oscilloscope.communication.transport.Transport` over a USBTMC port."""

    def __init__(self, resource: str, timeout_ms: int, port: Port | None = None) -> None:
        self.resource = resource
        self.timeout_ms = timeout_ms
        self._port: Port = port if port is not None else WindowsUsbtmcPort(path_of(resource))
        self._tag = 0
        self._late = False                 # the last reply timed out and may still arrive
        self._open_tag: int | None = None  # ... or its request is still open: the device answers it with the next reply

    # ---- messages -------------------------------------------------------------------------

    def _header(self, msg_id: int, size: int, attributes: int) -> bytes:
        self._tag = self._tag % 255 + 1                            # 1..255, never 0
        return struct.pack("<BBBxIB3x", msg_id, self._tag, self._tag ^ 0xFF, size, attributes)

    def _send(self, payload: bytes) -> None:
        if self._late:
            self._drop_late_reply()
        message = self._header(MSG_OUT, len(payload), 1) + payload        # 1 = end of message
        self._port.write(message + bytes(-len(message) % 4), self.timeout_ms / 1000)

    def _receive(self) -> bytes:
        out = bytearray()
        deadline = time.monotonic() + self.timeout_ms / 1000
        while True:
            if self._open_tag is None:
                self._port.write(self._header(REQUEST_IN, MAX_TRANSFER, 0), self.timeout_ms / 1000)
                self._open_tag = self._tag
            payload, last = self._receive_transfer(self._open_tag, deadline)
            self._open_tag = None
            out += payload
            if last:
                return bytes(out)
            if not payload:
                raise InvalidResponse("The instrument sent an empty USBTMC transfer")
            deadline = time.monotonic() + self.timeout_ms / 1000   # it is still sending: per transfer, as VISA does

    def _receive_transfer(self, tag: int, deadline: float) -> tuple[bytes, bool]:
        data = bytearray()
        size = None
        last = False
        while size is None or len(data) < HEADER + size:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._late = True
                raise InstrumentTimeout("no reply")
            try:
                data += self._port.read(HEADER + MAX_TRANSFER, remaining)
            except InstrumentTimeout:
                self._late = True
                raise
            if size is None and len(data) >= HEADER:
                msg_id, got_tag, inverse, size, attributes = struct.unpack("<BBBxIB3x", data[:HEADER])
                if msg_id != REQUEST_IN or got_tag ^ inverse != 0xFF:
                    raise InvalidResponse(f"Not a USBTMC reply: {bytes(data[:HEADER]).hex(' ')}")
                if got_tag != tag:                                 # the late reply to an earlier request
                    LOGGER.warning("%s: dropped a late reply (%d bytes)", self.resource, size)
                    data.clear()
                    size = None
                    continue
                last = bool(attributes & 1)
        return bytes(data[HEADER:HEADER + size]), last

    def _drop_late_reply(self) -> None:
        self._late = False
        try:
            stale = self._port.read(HEADER + MAX_TRANSFER, LATE_REPLY_S)
            self._open_tag = None                                  # answered after all
            LOGGER.warning("%s: dropped a late reply (%d bytes)", self.resource, len(stale))
        except CommunicationError:
            pass                                                   # nothing came: the usual case

    # ---- Transport ------------------------------------------------------------------------

    def _run(self, command: str, reply: bool) -> bytes:
        try:
            self._send(command.encode("ascii") + b"\n")
            return self._receive() if reply else b""
        except InstrumentTimeout as exc:
            raise InstrumentTimeout(f"Instrument did not respond to '{command}' in time") from exc
        except (CommunicationError, OSError) as exc:
            raise CommunicationError(f"'{command}' failed: {exc}") from exc

    def write(self, command: str) -> None:
        self._run(command, reply=False)

    def query(self, command: str) -> str:
        return self._run(command, reply=True).decode("latin-1").strip()

    def query_block(self, command: str) -> bytes:
        return parse_block(self._run(command, reply=True))

    def close(self) -> None:
        self._port.close()


# ---- the Windows driver ----------------------------------------------------------------------

#: Device class of the USB test instrument driver (ausbtmc.sys, from Keysight / IVI Foundation)
_USBTMC_GUID = _Guid(0xA9FDBB24, 0x128A, 0x11D5, (ctypes.c_ubyte * 8)(0x99, 0x61, 0x00, 0x10, 0x83, 0x35, 0xE3, 0x61))
_PATH = re.compile(r"usb#vid_([0-9a-f]{4})&pid_([0-9a-f]{4})[^#]*#([^#]+)#", re.IGNORECASE)
_WAIT_TIMEOUT, _ERROR_IO_PENDING = 0x102, 997


def _paths() -> dict[str, str]:
    """VISA-style resource name -> device path, for the instruments the driver offers now."""
    if sys.platform != "win32":
        return {}
    cm = ctypes.WinDLL("cfgmgr32")
    size = ctypes.c_ulong()
    if cm.CM_Get_Device_Interface_List_SizeW(ctypes.byref(size), ctypes.byref(_USBTMC_GUID), None, 0) or size.value <= 1:
        return {}
    buffer = ctypes.create_unicode_buffer(size.value)
    if cm.CM_Get_Device_Interface_ListW(ctypes.byref(_USBTMC_GUID), None, buffer, size, 0):
        return {}
    found = {}
    for path in filter(None, buffer[:].split("\0")):
        match = _PATH.search(path)
        if match:
            vid, pid, serial = (part.upper() for part in match.groups())
            found[f"USB0::0x{vid}::0x{pid}::{serial}::INSTR"] = path
    return found


def list_usbtmc() -> list[str]:
    """Resource names of the USB instruments the Windows driver offers. Never raises."""
    try:
        return sorted(_paths())
    except (OSError, AttributeError) as exc:
        LOGGER.warning("Could not list the USB instruments: %s", exc)
        return []


def path_of(resource: str) -> str:
    path = _paths().get(resource.strip().upper().replace("::0X", "::0x"))
    if path is None:
        raise CommunicationError(f"{resource} is not connected (unplugged, switched off, or without a USB driver)")
    return path


class _Overlapped(ctypes.Structure):
    _fields_ = [("internal", ctypes.c_void_p), ("internal_high", ctypes.c_void_p), ("offset", ctypes.c_uint32),
                ("offset_high", ctypes.c_uint32), ("event", ctypes.c_void_p)]


class WindowsUsbtmcPort:
    """One USBTMC device: each write is one bulk-OUT transfer, each read one bulk-IN transfer."""

    def __init__(self, path: str) -> None:
        k = self._k = ctypes.WinDLL("kernel32", use_last_error=True)
        handle, dword, pointer = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p
        k.CreateFileW.restype = k.CreateEventW.restype = handle
        k.CreateFileW.argtypes = [ctypes.c_wchar_p, dword, dword, pointer, dword, dword, handle]
        k.CreateEventW.argtypes = [pointer, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p]
        k.ReadFile.argtypes = k.WriteFile.argtypes = [handle, pointer, dword, pointer, pointer]
        k.WaitForSingleObject.argtypes = [handle, dword]
        k.GetOverlappedResult.argtypes = [handle, pointer, pointer, ctypes.c_int]
        k.CancelIoEx.argtypes = [handle, pointer]
        k.CloseHandle.argtypes = [handle]
        self._event = None
        # read + write, shared, existing, overlapped (so that a silent instrument can't block us)
        self._handle = k.CreateFileW(path, 0xC0000000, 3, None, 3, 0x40000000, None)
        if self._handle in (None, ctypes.c_void_p(-1).value):
            self._handle = None
            raise CommunicationError(f"The USB instrument could not be opened: {ctypes.WinError(ctypes.get_last_error())}. "
                                     "Is another program using it?")
        self._event = k.CreateEventW(None, True, False, None)

    def _transfer(self, function: object, buffer: ctypes.Array, size: int, timeout_s: float) -> int:
        if self._handle is None:
            raise CommunicationError("The USB connection is closed")
        k, overlapped, done = self._k, _Overlapped(event=self._event), ctypes.c_uint32()
        if not function(self._handle, buffer, size, None, ctypes.byref(overlapped)):     # type: ignore[operator]
            error = ctypes.get_last_error()
            if error != _ERROR_IO_PENDING:
                raise CommunicationError(f"USB transfer failed: {ctypes.WinError(error)}")
        timed_out = k.WaitForSingleObject(self._event, max(1, int(timeout_s * 1000))) == _WAIT_TIMEOUT
        if timed_out:
            k.CancelIoEx(self._handle, ctypes.byref(overlapped))
        # Always wait for the end: until then Windows may still write into `buffer`.
        if not k.GetOverlappedResult(self._handle, ctypes.byref(overlapped), ctypes.byref(done), True):
            error = ctypes.get_last_error()
            if timed_out:
                raise InstrumentTimeout("no reply over USB")
            raise CommunicationError(f"USB transfer failed: {ctypes.WinError(error)}")
        return done.value

    def write(self, data: bytes, timeout_s: float) -> None:
        sent = self._transfer(self._k.WriteFile, ctypes.create_string_buffer(data, len(data)), len(data), timeout_s)
        if sent != len(data):
            raise CommunicationError(f"USB write: {sent} of {len(data)} bytes sent")

    def read(self, size: int, timeout_s: float) -> bytes:
        size = -(-size // 512) * 512                       # whole USB packets
        buffer = ctypes.create_string_buffer(size)
        count = self._transfer(self._k.ReadFile, buffer, size, timeout_s)
        return ctypes.string_at(buffer, count)             # only now: before the transfer it is all zeros

    def close(self) -> None:
        for name in ("_handle", "_event"):
            handle = getattr(self, name)
            setattr(self, name, None)
            if handle:
                self._k.CloseHandle(handle)
