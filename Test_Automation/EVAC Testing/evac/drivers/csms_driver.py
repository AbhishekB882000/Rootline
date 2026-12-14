"""The 'csms' instrument: the built-in mock OCPP 1.6J CSMS. With a real charger ('builtin') it
listens on the configured port so the charger can reach it over Wi-Fi / Ethernet / LTE; in a dry
run ('sim') it listens on 127.0.0.1 and the simulated charge point connects to it."""
from __future__ import annotations

import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .. import paths
from ..core.errors import EvacError
from ..ocpp.csms import MockCsms
from .base import Driver, register

TUNNEL_HOST = re.compile(r"https://([a-z0-9-]+\.trycloudflare\.com)")


def find_cloudflared() -> str | None:
    """cloudflared on PATH, else tools/cloudflared.exe next to EVAC, else the winget install folder."""
    found = shutil.which("cloudflared")
    if found:
        return found
    for c in (paths.APP_DIR / "tools" / "cloudflared.exe", paths.APP_DIR / "tools" / "cloudflared",
              Path("C:/Program Files (x86)/cloudflared/cloudflared.exe"), Path("C:/Program Files/cloudflared/cloudflared.exe")):
        if c.is_file():
            return str(c)
    return None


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
        self._tunnel: subprocess.Popen[str] | None = None

    def open(self) -> None:
        if self.server is not None:
            return
        s = self.settings
        self.server = MockCsms(self.run.clock, self.run.bus, workdir=self.run.run_dir,
                               host=str(s.get("host") or "0.0.0.0"), port=int(s.get("port") or 9000),
                               http_port=int(s.get("http_port") or 9080), public_host=str(s.get("public_host") or ""))
        self.server.advertised_url = str(s.get("advertised_url") or "")

    def advertise(self, url: str) -> None:
        """Give the charger this URL instead of the LAN one (a tunnel or port forward to this server)."""
        self.settings["advertised_url"] = url
        if self.server is not None:
            self.server.advertised_url = url

    def open_tunnel(self, timeout_s: float = 45.0) -> str:
        """Start a Cloudflare quick tunnel (no account) to the mock CSMS port; returns the public
        wss:// URL. The tunnel closes with the instrument. Its output goes to tunnel.log."""
        if self._tunnel is not None and self._tunnel.poll() is None and self.settings.get("advertised_url"):
            return str(self.settings["advertised_url"])
        exe = find_cloudflared()
        if not exe:
            raise EvacError("cloudflared is not installed: no public address for the mock CSMS",
                            cause="net_mode is 'sim': the charger reaches OCPP over its SIM (the internet), so the mock "
                                  "CSMS on this PC needs a public address. EVAC makes one with a Cloudflare quick "
                                  "tunnel, and cloudflared was not found (PATH, tools/cloudflared.exe).",
                            fix="Install it once: winget install --id Cloudflare.cloudflared (or put cloudflared.exe in "
                                "the EVAC tools folder), then run again. Or set cfg.ocpp_public_url to a ws:// or wss:// "
                                f"address that forwards to this PC's port {self.port}.")
        log_path = Path(self.run.run_dir) / "tunnel.log" if getattr(self.run, "run_dir", None) else None
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        self._tunnel = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}"],
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                        encoding="utf-8", errors="replace", creationflags=flags)
        found: dict[str, str] = {}
        ready = threading.Event()

        def pump() -> None:
            log = open(log_path, "a", encoding="utf-8") if log_path else None
            try:
                assert self._tunnel is not None and self._tunnel.stdout is not None
                for line in self._tunnel.stdout:
                    if log:
                        log.write(line)
                        log.flush()
                    m = TUNNEL_HOST.search(line)
                    if m and "host" not in found:
                        found["host"] = m.group(1)
                    if "host" in found and ("Registered tunnel connection" in line or "connIndex" in line):
                        ready.set()
            finally:
                ready.set()
                if log:
                    log.close()
        threading.Thread(target=pump, daemon=True, name="cloudflared").start()
        ready.wait(timeout_s)
        if "host" not in found:
            self.close_tunnel()
            raise EvacError(f"the Cloudflare tunnel did not start within {timeout_s:g} s",
                            cause="cloudflared could not reach Cloudflare (no internet on this PC, a proxy or firewall "
                                  "blocks it) or it failed to start.",
                            fix="Check tunnel.log in the run folder; check this PC has internet; or set "
                                "cfg.ocpp_public_url to an address that forwards to this PC's port "
                                f"{self.port}.")
        time.sleep(3.0)  # the new hostname needs a moment before it resolves
        url = f"wss://{found['host']}/ocpp"
        self.advertise(url)
        return url

    def close_tunnel(self) -> None:
        if self._tunnel is not None:
            try:
                self._tunnel.terminate()
                self._tunnel.wait(5)
            except Exception:
                try:
                    self._tunnel.kill()
                except Exception:
                    pass  # reviewed: the tunnel process may have exited already
        self._tunnel = None

    @property
    def port(self) -> int:
        return self.server.port if self.server is not None else int(self.settings.get("port") or 9000)

    def close(self) -> None:
        self.close_tunnel()
        if self.server is not None:
            try:
                self.server.close()
            except Exception:
                pass  # reviewed: closing is best effort: the device or handle may already be gone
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
