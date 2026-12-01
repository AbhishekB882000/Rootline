"""Modbus RTU frames for reading registers (FC 03 / 04): build, CRC, receive, validate (no I/O policy).

Done here rather than through a Modbus library so that the raw monitor shows the exact request
and response bytes and why a response was rejected (CRC, wrong slave, short frame ...).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Protocol

READ_FUNCTIONS = (3, 4)
MAX_READ_REGISTERS = 125
EXCEPTIONS = {
    1: "illegal function", 2: "illegal data address (register not provided by this meter)",
    3: "illegal data value", 4: "slave device failure", 5: "acknowledge", 6: "slave device busy",
    8: "memory parity error", 10: "gateway path unavailable", 11: "gateway target failed to respond",
}


def crc16(data: bytes) -> int:
    """Modbus CRC-16 (poly 0xA001 reflected, init 0xFFFF). Sent low byte first."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def with_crc(body: bytes) -> bytes:
    crc = crc16(body)
    return body + bytes((crc & 0xFF, crc >> 8))


def crc_ok(frame: bytes) -> bool:
    return len(frame) >= 4 and crc16(frame[:-2]) == (frame[-2] | frame[-1] << 8)


def read_request(slave: int, function: int, address: int, count: int) -> bytes:
    if function not in READ_FUNCTIONS:
        raise ValueError(f"Function code {function} is not a register read (03 / 04).")
    if not 1 <= slave <= 247:
        raise ValueError("Slave ID must be 1 to 247.")
    if not 1 <= count <= MAX_READ_REGISTERS or not 0 <= address <= 0xFFFF or address + count - 1 > 0xFFFF:
        raise ValueError(f"Read of {count} register(s) at 0x{address:04X} is outside the Modbus limits.")
    return with_crc(bytes((slave, function, address >> 8, address & 0xFF, count >> 8, count & 0xFF)))


class Transport(Protocol):
    def write(self, data: bytes) -> None: ...
    def read(self, size: int, deadline: float) -> bytes: ...
    def reset_input(self) -> None: ...
    def close(self) -> None: ...


class ModbusError(Exception):
    """A request got no valid answer. ``kind`` is a short code for counters and the monitor."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass
class Exchange:
    """One request / response, as the raw monitor shows it."""
    time: float
    slave: int
    function: int
    address: int
    count: int
    request: bytes
    response: bytes = b""
    registers: list[int] = field(default_factory=list)
    crc: str = "-"                 # ok / bad / - (no complete frame)
    result: str = ""               # ok / timeout / crc / exception / invalid / port
    message: str = ""
    latency_ms: float | None = None


def transact(port: Transport, slave: int, function: int, address: int, count: int,
             timeout: float) -> Exchange:
    """Send one read and validate the answer. Returns the Exchange; raises nothing for protocol
    problems (they are in ``result``). Port I/O errors (OSError) propagate to the caller."""
    request = read_request(slave, function, address, count)
    ex = Exchange(time.time(), slave, function, address, count, request)
    port.reset_input()                           # drop anything left from an earlier answer
    started = time.perf_counter()
    port.write(request)
    deadline = time.monotonic() + timeout
    head = port.read(3, deadline)
    if len(head) < 3:
        ex.response = head
        ex.result, ex.message = "timeout", ("No response within %g s." % timeout if not head
                                            else f"Incomplete response: {len(head)} byte(s) before the timeout.")
        return ex
    if head[1] & 0x80:                           # exception: code + CRC
        rest = port.read(2, deadline)
        frame = head + rest
        ex.response = frame
        ex.latency_ms = (time.perf_counter() - started) * 1000
        if len(frame) < 5:
            ex.result, ex.message = "invalid", "Incomplete exception response."
            return ex
        ex.crc = "ok" if crc_ok(frame) else "bad"
        if ex.crc == "bad":
            ex.result, ex.message = "crc", "CRC error in the exception response."
            return ex
        code = frame[2]
        ex.result = "exception"
        ex.message = f"Modbus exception {code:02X}h: {EXCEPTIONS.get(code, 'unknown')}."
        return ex
    expected = 2 * count
    rest = port.read(head[2] + 2, deadline) if head[2] == expected else port.read(expected + 2, deadline)
    frame = head + rest
    ex.response = frame
    ex.latency_ms = (time.perf_counter() - started) * 1000
    if len(frame) < 3 + expected + 2:
        ex.result, ex.message = "timeout", f"Incomplete response: {len(frame)} of {5 + expected} bytes."
        return ex
    ex.crc = "ok" if crc_ok(frame) else "bad"
    if ex.crc == "bad":
        ex.result, ex.message = "crc", "CRC error: the response is corrupted (wiring, termination, baud rate?)."
        return ex
    if frame[0] != slave:
        ex.result, ex.message = "invalid", f"Answer from slave {frame[0]}, expected {slave}."
        return ex
    if frame[1] != function:
        ex.result, ex.message = "invalid", f"Answer with function {frame[1]:02X}h, expected {function:02X}h."
        return ex
    if frame[2] != expected:
        ex.result, ex.message = "invalid", f"Byte count {frame[2]}, expected {expected} for {count} register(s)."
        return ex
    data = frame[3:3 + expected]
    ex.registers = [data[i] << 8 | data[i + 1] for i in range(0, expected, 2)]
    ex.result = "ok"
    return ex
