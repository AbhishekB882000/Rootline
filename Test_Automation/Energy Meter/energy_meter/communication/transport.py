"""Serial ports: listing them, and the RS485 transport over a USB-RS485 converter (pyserial).

The engine only needs write / read-until-deadline / reset_input / close, so the simulated
meter (simulator/simulated_meter.py) plugs in the same way.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

try:
    import serial
    from serial.tools import list_ports
    SERIAL_ERROR = ""
except ImportError as _exc:                      # reported in the window; the simulator still works
    serial = None
    list_ports = None
    SERIAL_ERROR = f"pyserial is not installed ({_exc}). Run Energy_Meter.bat to set up the environment."

SIMULATOR_PORT = "SIM"                           # the simulated meter, listed with the COM ports


@dataclass(frozen=True)
class PortInfo:
    device: str
    description: str


def available_ports() -> list[PortInfo]:
    ports: list[PortInfo] = []
    if list_ports is not None:
        for p in sorted(list_ports.comports(), key=lambda p: p.device):
            ports.append(PortInfo(p.device, p.description or p.device))
    ports.append(PortInfo(SIMULATOR_PORT, "Simulated meter (no hardware)"))
    return ports


def friendly_open_error(port: str, exc: Exception) -> str:
    text = str(exc)
    low = text.lower()
    if "access is denied" in low or "permissionerror" in low or "busy" in low:
        return f"{port} is in use by another program (close it, or the other Rootline tool using it)."
    if "filenotfound" in low or "cannot find the file" in low or "does not exist" in low:
        return f"{port} does not exist. Is the USB-RS485 converter plugged in? Press Refresh."
    return f"Could not open {port}: {text}"


class SerialTransport:
    def __init__(self, port: str, baudrate: int, databits: int, parity: str, stopbits: int) -> None:
        if serial is None:
            raise OSError(SERIAL_ERROR)
        self.port = port
        self.char_time = 11.0 / baudrate             # 1 start + 8 data + parity / stop, roughly
        self._serial = serial.Serial(
            port=port, baudrate=baudrate, bytesize=databits,
            parity={"N": serial.PARITY_NONE, "E": serial.PARITY_EVEN, "O": serial.PARITY_ODD}[parity],
            stopbits=serial.STOPBITS_TWO if stopbits == 2 else serial.STOPBITS_ONE, timeout=0.02)

    def write(self, data: bytes) -> None:
        # Modbus RTU: at least 3.5 character times of silence between frames
        time.sleep(max(0.002, 3.5 * self.char_time))
        self._serial.write(data)
        self._serial.flush()

    def read(self, size: int, deadline: float) -> bytes:
        out = bytearray()
        while len(out) < size and time.monotonic() < deadline:
            chunk = self._serial.read(size - len(out))
            if chunk:
                out += chunk
        return bytes(out)

    def reset_input(self) -> None:
        self._serial.reset_input_buffer()

    def close(self) -> None:
        try:
            self._serial.close()
        except Exception:                            # noqa: BLE001 - the port may already be gone
            pass  # reviewed: closing is best effort: the device or handle may already be gone
