"""The custom I/O relay card, over Modbus RTU: the calls that ``main.py`` (the console tool) makes, as functions.

Every register, function code and default below is taken from ``main.py``; nothing is added:

=================  ===========  ==========================================================
Relay register     0x0000       holding register, 16 relay bits. FC 03 read, FC 06 write.
Status register    0x0001       input register, FC 04. ``main.py`` reads it for 'read' and
                                as its keep-alive (every 2 s).
Coils              0..15        FC 01 read, FC 05 write (``main.py``: 'rc' and 'c <bit> <0|1>').
Serial             9600 8N1     time-out 1 s, slave ID 0x70 (the console tool's defaults).
=================  ===========  ==========================================================

One lock guards the card, so only one request is on the RS-485 line at a time (``main.py``'s
``modbus_lock``). Any failure raises :class:`RelayCardError` with the reason; a request never
"succeeds" without the card's answer.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

LOGGER = logging.getLogger(__name__)

RELAY_REGISTER = 0x0000
STATUS_REGISTER = 0x0001
RELAY_COUNT = 16
ALL_RELAYS = (1 << RELAY_COUNT) - 1
KEEPALIVE_S = 2.0                         # main.py's keepalive() interval


class RelayCardError(Exception):
    """The card could not be reached, or it answered with an error."""


class NotConnected(RelayCardError):
    pass


@dataclass(frozen=True)
class CardSettings:
    port: str
    slave_id: int = 0x70
    baudrate: int = 9600
    timeout_s: float = 1.0

    def __post_init__(self) -> None:
        if not self.port.strip():
            raise ValueError("Choose a COM port")
        if not 1 <= self.slave_id <= 247:
            raise ValueError(f"Slave ID must be 1 to 247 (0x01 to 0xF7), not {self.slave_id}")
        if self.baudrate <= 0:
            raise ValueError(f"Baud rate must be positive, not {self.baudrate}")

    @property
    def label(self) -> str:
        return f"{self.port}, slave 0x{self.slave_id:02X}, {self.baudrate} baud"


def normalise_port(text: str) -> str:
    """'5' -> 'COM5', as main.py does."""
    port = text.strip()
    return f"COM{port}" if port.isdigit() else port


class ModbusClient(Protocol):
    def connect(self) -> bool: ...
    def close(self) -> None: ...
    def read_holding_registers(self, address: int, *, count: int, device_id: int) -> Any: ...
    def read_input_registers(self, address: int, *, count: int, device_id: int) -> Any: ...
    def read_coils(self, address: int, *, count: int, device_id: int) -> Any: ...
    def write_register(self, address: int, value: int, *, device_id: int) -> Any: ...
    def write_coil(self, address: int, value: bool, *, device_id: int) -> Any: ...


def serial_client(settings: CardSettings) -> ModbusClient:
    """The client main.py builds: ModbusSerialClient, 8 data bits, no parity, 1 stop bit."""
    from pymodbus.client import ModbusSerialClient

    return ModbusSerialClient(port=settings.port, baudrate=settings.baudrate, bytesize=8, parity="N", stopbits=1,
                              timeout=settings.timeout_s)


def available_ports() -> list[tuple[str, str]]:
    """(port, description) of the serial ports Windows offers now. Never raises."""
    try:
        from serial.tools import list_ports

        return sorted(((p.device, p.description or p.device) for p in list_ports.comports()),
                      key=lambda p: (len(p[0]), p[0]))
    except Exception as exc:                                  # noqa: BLE001 - a listing problem must not stop the tool
        LOGGER.warning("Could not list the serial ports: %s", exc)
        return []


def bits_text(mask: int) -> str:
    """0x0005 -> '0x0005 (relays 0, 2 on)'."""
    on = [str(bit) for bit in range(RELAY_COUNT) if mask >> bit & 1]
    return f"0x{mask:04X} (" + (f"relay{'s' if len(on) > 1 else ''} {', '.join(on)} on" if on else "all off") + ")"


class RelayCard:
    """One relay card on one COM port. Thread-safe; each call is one Modbus request."""

    def __init__(self, settings: CardSettings,
                 client_factory: Callable[[CardSettings], ModbusClient] = serial_client) -> None:
        self.settings = settings
        self._factory = client_factory
        self._client: ModbusClient | None = None
        self._lock = threading.RLock()

    @property
    def is_open(self) -> bool:
        return self._client is not None

    def open(self) -> None:
        """Open the COM port (main.py: client.connect()). The card itself is not asked anything."""
        with self._lock:
            if self._client is not None:
                return
            try:
                client = self._factory(self.settings)
                opened = client.connect()
            except Exception as exc:                          # noqa: BLE001 - reported with the reason
                raise RelayCardError(f"Could not open {self.settings.port}: {exc}") from exc
            if not opened:
                raise RelayCardError(f"Could not open {self.settings.port}. Is the USB-RS485 adapter plugged in, "
                                     "and is the port free (no other program, such as main.py, using it)?")
            self._client = client
            LOGGER.info("Opened %s", self.settings.label)

    def close(self) -> None:
        with self._lock:
            client, self._client = self._client, None
            if client is not None:
                try:
                    client.close()
                finally:
                    LOGGER.info("Closed %s", self.settings.port)

    # ---- requests -----------------------------------------------------------------------

    def _request(self, what: str, call: Callable[[ModbusClient], Any]) -> Any:
        with self._lock:
            if self._client is None:
                raise NotConnected("Not connected. Connect to the relay card first.")
            try:
                response = call(self._client)
            except Exception as exc:                          # noqa: BLE001 - pymodbus raises several types
                raise RelayCardError(f"{what}: no valid answer from the card ({exc})") from exc
            if response is None or response.isError():
                raise RelayCardError(f"{what}: the card answered with an error ({response}). "
                                     f"Check the wiring, slave ID 0x{self.settings.slave_id:02X} "
                                     f"and {self.settings.baudrate} baud.")
            return response

    def read_relays(self) -> int:
        """The relay register 0x0000 (FC 03), as main.py reads it at start-up."""
        r = self._request("Read relays (FC 03, 0x0000)", lambda c: c.read_holding_registers(
            RELAY_REGISTER, count=1, device_id=self.settings.slave_id))
        return int(r.registers[0]) & 0xFFFF

    def write_relays(self, mask: int) -> None:
        """Write all 16 relay bits at once to register 0x0000 (FC 06), as main.py's '<bit> <0|1>' does."""
        if not 0 <= mask <= ALL_RELAYS:
            raise ValueError(f"Relay mask out of range: {mask}")
        self._request(f"Write relays 0x{mask:04X} (FC 06, 0x0000)", lambda c: c.write_register(
            RELAY_REGISTER, mask, device_id=self.settings.slave_id))

    def read_status(self) -> int:
        """Input register 0x0001 (FC 04): main.py's 'read' command and its keep-alive."""
        r = self._request("Read status (FC 04, 0x0001)", lambda c: c.read_input_registers(
            STATUS_REGISTER, count=1, device_id=self.settings.slave_id))
        return int(r.registers[0]) & 0xFFFF

    def read_coils(self) -> int:
        """Coils 0..15 (FC 01) as a 16-bit mask: main.py's 'rc' command."""
        r = self._request("Read coils (FC 01, 0..15)", lambda c: c.read_coils(
            0, count=RELAY_COUNT, device_id=self.settings.slave_id))
        bits = list(r.bits)
        return sum(1 << i for i in range(RELAY_COUNT) if i < len(bits) and bits[i])

    def write_coil(self, bit: int, on: bool) -> None:
        """One coil (FC 05): main.py's 'c <bit> <0|1>' command."""
        _check_bit(bit)
        self._request(f"Write coil {bit} = {int(on)} (FC 05)", lambda c: c.write_coil(
            bit, bool(on), device_id=self.settings.slave_id))


def _check_bit(bit: int) -> None:
    if not 0 <= bit < RELAY_COUNT:
        raise ValueError(f"Relay bit must be 0 to {RELAY_COUNT - 1}, not {bit}")
