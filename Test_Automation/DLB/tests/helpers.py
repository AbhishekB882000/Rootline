"""Frames with correct checksums. The protocol doc's examples aren't valid frames, so they're built."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def frame(addr=1, chg=30, active=3, grid=100, gun=4, actual=250, grid_i=450, good=True, wlc=0, curr=50) -> bytes:
    body = [
        0xAA, 0xBB, 0xCC, addr, chg, active, grid >> 8, grid & 0xFF, 0, gun,
        actual >> 8, actual & 0xFF, 10, 5, wlc, 0, 3, curr, 1, 0, grid_i >> 8, grid_i & 0xFF, 0,
    ]
    cs = sum(body) & 0xFFFF
    if not good:
        cs ^= 0x0101
    return bytes(body + [cs >> 8, cs & 0xFF])


def docklight_line(data: bytes, ts="26-08-2026 12:43:26.123", direction="RX") -> str:
    return f"{ts} [{direction}] - {data.hex(' ').upper()}\n"


class FakeSerial:
    """Stands in for SerialManager, so session tests need no hardware."""

    def __init__(self):
        self.rx_callback = None
        self.error_callback = None
        self.connected = False
        self.port = ""
        self.baud = 0
        self.last_error = ""
        self.sent = []
        self.fail_open = False

    def connect(self, port, baud=115200, databits=8, stopbits="1", parity="None"):
        if self.fail_open:
            self.last_error = "busy"
            return False
        self.connected, self.port, self.baud = True, port, baud
        return True

    def disconnect(self):
        self.connected = False

    def send(self, data):
        if not self.connected:
            return False
        self.sent.append(bytes(data))
        return True

    def stats(self):
        return {"connected": self.connected, "port": self.port, "baud": self.baud,
                "tx_bytes": 0, "rx_bytes": 0, "errors": 0}
