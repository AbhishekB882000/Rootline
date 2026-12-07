"""Test plumbing: puts the tool on sys.path, and a fake Modbus client that behaves like the relay card."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ev_simulator import paths  # noqa: E402

paths.add_sibling_tools()


@dataclass
class Reply:
    registers: list[int] = field(default_factory=list)
    bits: list[bool] = field(default_factory=list)
    error: bool = False

    def isError(self) -> bool:            # noqa: N802 - pymodbus name
        return self.error

    def __str__(self) -> str:
        return "ExceptionResponse(fake)" if self.error else "Reply"


class FakeCard:
    """The card behind ModbusClient: register 0x0000 = relays, input 0x0001 = status, coils = relay bits."""

    def __init__(self, relays: int = 0, status: int = 0x1234) -> None:
        self.relays = relays
        self.status = status
        self.slave_id = 0x70
        self.silent = False                  # no answer: pymodbus raises
        self.error = False                   # answers with a Modbus exception
        self.ignore_writes = False           # acknowledges writes but keeps its relays
        self.open_ok = True
        self.opened = False
        self.writes: list[tuple[str, int, int | bool]] = []
        self.requests: list[str] = []

    # ModbusClient
    def connect(self) -> bool:
        self.opened = self.open_ok
        return self.open_ok

    def close(self) -> None:
        self.opened = False

    def _answer(self, what: str, device_id: int, reply: Reply) -> Reply:
        self.requests.append(what)
        if self.silent or device_id != self.slave_id:
            raise ConnectionError("No response received after 3 retries")
        if self.error:
            return Reply(error=True)
        return reply

    def read_holding_registers(self, address: int, *, count: int, device_id: int) -> Reply:
        assert (address, count) == (0x0000, 1)
        return self._answer("FC03", device_id, Reply(registers=[self.relays]))

    def read_input_registers(self, address: int, *, count: int, device_id: int) -> Reply:
        assert (address, count) == (0x0001, 1)
        return self._answer("FC04", device_id, Reply(registers=[self.status]))

    def read_coils(self, address: int, *, count: int, device_id: int) -> Reply:
        assert (address, count) == (0, 16)
        return self._answer("FC01", device_id, Reply(bits=[bool(self.relays >> i & 1) for i in range(16)]))

    def write_register(self, address: int, value: int, *, device_id: int) -> Reply:
        assert address == 0x0000
        reply = self._answer("FC06", device_id, Reply(registers=[value]))
        self.writes.append(("register", address, value))
        if not self.ignore_writes:
            self.relays = value
        return reply

    def write_coil(self, address: int, value: bool, *, device_id: int) -> Reply:
        reply = self._answer("FC05", device_id, Reply())
        self.writes.append(("coil", address, value))
        if not self.ignore_writes:
            self.relays = (self.relays | 1 << address) if value else (self.relays & ~(1 << address))
        return reply


def card_with(fake: FakeCard, port: str = "COM9"):
    from ev_simulator.relay_card import CardSettings, RelayCard

    return RelayCard(CardSettings(port), client_factory=lambda _s: fake)


def sample_map(**kw):
    """12 V: all EV relays off; 9 V: relay 0; 6 V: relays 0 and 1 (an example, not the real wiring)."""
    from ev_simulator.voltage_map import VoltageMap

    return VoltageMap({"12V": frozenset(), "9V": frozenset({0}), "6V": frozenset({0, 1})}, **kw)
