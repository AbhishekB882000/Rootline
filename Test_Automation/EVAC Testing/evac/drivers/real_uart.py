"""UART log over a USB-serial adapter (pyserial), 115200 8N1, read-only.

A reader thread feeds the tolerant parser. If the port drops (cable pulled, charger power-cycled
with a USB-powered adapter), the thread reopens it every second; ``link_ok()`` reports False
while it is down so the watchdog and the runner's link retries can act."""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

from ..core.errors import InstrumentUnavailable
from ..uart_parser import UartParser
from .base import Driver, register

log = logging.getLogger(__name__)


@register("uart", "serial")
class SerialUart(Driver):
    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        super().__init__(run, settings)
        self.parser = UartParser(run.clock, on_line=lambda ln: run.publish("uart", {"i": ln.idx, "t": ln.t, "text": ln.text}))
        self._ser: Any = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._ok = False

    def _open_port(self) -> None:
        try:
            import serial  # type: ignore[import-not-found]
        except ImportError:
            raise InstrumentUnavailable("pyserial is not installed") from None
        port = str(self.settings.get("port") or "").strip()
        if not port:
            raise InstrumentUnavailable("uart: no COM port set in the profile")
        self._ser = serial.Serial(port, int(self.settings.get("baud") or 115200), bytesize=8, parity="N",
                                  stopbits=1, timeout=0.1)
        self._ok = True

    def open(self) -> None:
        self._open_port()
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="uart-reader", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        last_data = time.monotonic()
        while not self._stop.is_set():
            ser = self._ser
            if ser is None:
                try:
                    self._open_port()
                    self.run.publish("uart", {"event": "reconnected"})
                except Exception:
                    self._ok = False
                    time.sleep(1.0)
                continue
            try:
                data = ser.read(4096)
                if data:
                    self.parser.feed(data)
                    last_data = time.monotonic()
                elif self.parser._partial and time.monotonic() - last_data > 0.5:
                    self.parser.flush()
            except Exception as exc:          # SerialException, OSError
                log.warning("uart read failed: %s", exc)
                self._ok = False
                try:
                    ser.close()
                except Exception:
                    log.debug("closing is best effort: the device or handle may already be gone", exc_info=True)  # reviewed
                self._ser = None
                self.run.publish("uart", {"event": "lost", "error": str(exc)})

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                log.debug("closing is best effort: the device or handle may already be gone", exc_info=True)  # reviewed
        self._ser = None
        self._ok = False

    def connected(self) -> bool:
        return self._ok and self._ser is not None

    def link_ok(self) -> bool:
        return self.connected()

    @property
    def last_rx(self) -> float:
        return self.parser.last_rx

    def describe(self) -> str:
        return f"uart: {self.settings.get('port')} @ {self.settings.get('baud', 115200)}"
