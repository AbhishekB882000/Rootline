"""The 'csms' instrument: the built-in mock OCPP 1.6J CSMS. With a real charger ('builtin') it
listens on the configured port so the charger can reach it over Wi-Fi / Ethernet / LTE; in a dry
run ('sim') it listens on 127.0.0.1 and the simulated charge point connects to it."""
from __future__ import annotations

import socket
from typing import Any

from ..ocpp.csms import MockCsms
from .base import Driver, register


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@register("csms", "builtin")
class BuiltinCsms(Driver):
    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        super().__init__(run, settings)
        self.server: MockCsms | None = None

    def open(self) -> None:
        if self.server is not None:
            return
        s = self.settings
        self.server = MockCsms(self.run.clock, self.run.bus, workdir=self.run.run_dir,
                               host=str(s.get("host") or "0.0.0.0"), port=int(s.get("port") or 9000),
                               http_port=int(s.get("http_port") or 9080), public_host=str(s.get("public_host") or ""))

    def close(self) -> None:
        if self.server is not None:
            try:
                self.server.close()
            except Exception:
                pass
        self.server = None

    def connected(self) -> bool:
        return self.server is not None and self.server.connected

    def link_ok(self) -> bool:
        return True

    def reconnect(self) -> None:
        """The CSMS is the server: nothing to reconnect; the charger reconnects to it."""

    def describe(self) -> str:
        return f"csms: {self.server.url if self.server else '-'}"


@register("csms", "sim")
class SimCsms(BuiltinCsms):
    simulated = True

    def open(self) -> None:
        if self.server is not None:
            return
        self.server = MockCsms(self.run.clock, self.run.bus, workdir=self.run.run_dir, host="127.0.0.1",
                               port=_free_port(), http_port=_free_port(), public_host="127.0.0.1")
