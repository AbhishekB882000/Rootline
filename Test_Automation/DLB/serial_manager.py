"""Serial port I/O on one background thread. pyserial is optional: without it, file mode still works."""
from __future__ import annotations

import queue
import threading
from typing import Callable, List, Optional

from rootline_common import timeutil

try:
    import serial
    from serial.tools import list_ports as _list_ports
except ImportError:
    serial = None
    _list_ports = None

_STOPBITS = {"1": 1, "1.5": 1.5, "2": 2}
_PARITY = {"None": "N", "Even": "E", "Odd": "O", "Mark": "M", "Space": "S"}


def timestamp() -> str:
    """ISO 8601 with milliseconds and the UTC offset, e.g. 2026-12-14T09:30:05.123+05:30 [A3-005]."""
    return timeutil.iso(timeutil.now())


def list_ports() -> List[str]:
    if _list_ports is None:
        return []
    return sorted(
        (p.device for p in _list_ports.comports()),
        key=lambda name: (len(name), name),
    )


class SerialManager:
    def __init__(
        self,
        rx_callback: Optional[Callable[[bytes, str], None]] = None,
        error_callback: Optional[Callable[[str], None]] = None,
    ):
        self.rx_callback = rx_callback
        self.error_callback = error_callback
        self.last_error = ""
        self.port = ""
        self.baud = 0
        self._serial = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._tx: queue.Queue = queue.Queue()
        self._tx_bytes = 0
        self._rx_bytes = 0
        self._errors = 0

    @property
    def connected(self) -> bool:
        return self._serial is not None and self._thread is not None and self._thread.is_alive()

    def connect(self, port, baud=115200, databits=8, stopbits="1", parity="None") -> bool:
        self.disconnect()
        self.last_error = ""
        if serial is None:
            self.last_error = "pyserial not installed"
            return False
        try:
            # serial_for_url opens COMx as usual, and also loop:// for trying the app with no hardware.
            self._serial = serial.serial_for_url(
                port,
                baudrate=int(baud),
                bytesize=int(databits),
                stopbits=_STOPBITS[str(stopbits)],
                parity=_PARITY[parity],
                timeout=0.05,
                write_timeout=1,
            )
        except (serial.SerialException, ValueError, KeyError, OSError) as exc:
            self._serial = None
            self.last_error = str(exc)
            return False
        self.port, self.baud = port, int(baud)
        self._tx = queue.Queue()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="serial-io", daemon=True)
        self._thread.start()
        return True

    def disconnect(self) -> None:
        thread = self._thread
        self._stop.set()
        if thread and thread is not threading.current_thread():
            thread.join(timeout=2)
        self._thread = None
        self._close()

    def send(self, data: bytes) -> bool:
        if not self.connected:
            return False
        self._tx.put(bytes(data))
        return True

    def stats(self) -> dict:
        return {
            "connected": self.connected,
            "port": self.port,
            "baud": self.baud,
            "tx_bytes": self._tx_bytes,
            "rx_bytes": self._rx_bytes,
            "errors": self._errors,
        }

    def _close(self) -> None:
        port, self._serial = self._serial, None
        if port is not None:
            try:
                port.close()
            except (OSError, serial.SerialException):
                pass

    def _run(self) -> None:
        port = self._serial
        try:
            while not self._stop.is_set():
                while not self._tx.empty():
                    data = self._tx.get_nowait()
                    port.write(data)
                    self._tx_bytes += len(data)
                # Reading at least one byte waits up to the timeout, so this loop doesn't spin.
                chunk = port.read(max(1, port.in_waiting))
                if chunk:
                    self._rx_bytes += len(chunk)
                    if self.rx_callback:
                        self.rx_callback(chunk, timestamp())
        except (OSError, serial.SerialException, TypeError, AttributeError) as exc:
            # pyserial raises TypeError / AttributeError when the handle goes away under it.
            if self._stop.is_set():
                return
            self._errors += 1
            self.last_error = str(exc)
            self._close()
            if self.error_callback:
                self.error_callback(f"RX error: {exc}")
