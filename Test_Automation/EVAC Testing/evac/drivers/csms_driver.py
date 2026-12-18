"""The 'csms' instrument: the built-in mock OCPP 1.6J CSMS. With a real charger ('builtin') it
listens on the configured port so the charger can reach it over Wi-Fi / Ethernet / LTE; in a dry
run ('sim') it listens on 127.0.0.1 and the simulated charge point connects to it."""
from __future__ import annotations

import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

# Shared with the OCPP test CSMS: wait until public DNS knows a new tunnel host.
from rootline_common.quick_tunnel import DNS_WAIT_S as TUNNEL_DNS_WAIT_S
from rootline_common.quick_tunnel import DOH_RESOLVERS, resolves_publicly, wait_until_resolvable  # noqa: F401

from .. import netmode, paths
from ..core.errors import EvacError
from ..ocpp.csms import MockCsms
from .base import Driver, register

log = logging.getLogger(__name__)

TUNNEL_HOST = re.compile(r"https://([a-z0-9-]+\.trycloudflare\.com)")


#: config.json key for a cloudflared.exe that is not on PATH or in Program Files [A1-004].
CLOUDFLARED_KEY = "tools.EVAC.cloudflaredPath"
CLOUDFLARED_DOWNLOAD = "https://github.com/cloudflare/cloudflared/releases/latest"

#: Tunnels that are running, so every kind of run end (and EVAC closing) stops them [B5-003].
_OPEN: set["BuiltinCsms"] = set()
_OPEN_LOCK = threading.Lock()


def _configured_cloudflared() -> str:
    try:
        from rootline_common import config
        return str(((config.load().get("tools") or {}).get("EVAC") or {}).get("cloudflaredPath") or "")
    except Exception as exc:  # an invalid config.json was already reported at startup
        log.warning("config.json %s not read: %s", CLOUDFLARED_KEY, exc)
        return ""


def find_cloudflared() -> str | None:
    """cloudflared on PATH, else under %ProgramFiles% / %ProgramFiles(x86)% (from the environment,
    not a fixed drive), else tools/cloudflared.exe next to EVAC, else config.json
    tools.EVAC.cloudflaredPath [A1-004]."""
    found = shutil.which("cloudflared")
    if found:
        return found
    candidates = [Path(os.environ[v]) / "cloudflared" / "cloudflared.exe"
                  for v in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(v)]
    candidates += [paths.APP_DIR / "tools" / "cloudflared.exe", paths.APP_DIR / "tools" / "cloudflared"]
    configured = _configured_cloudflared()
    if configured:
        candidates.append(Path(configured))
    for c in candidates:
        if c.is_file():
            return str(c)
    if configured:
        log.warning("%s is %s, which does not exist", CLOUDFLARED_KEY, configured)
    return None


def close_all_tunnels(why: str = "EVAC closed") -> None:
    """Stop every Cloudflare tunnel this process started (the lifecycle on_exit hook) [B5-003]."""
    with _OPEN_LOCK:
        open_now = list(_OPEN)
    for drv in open_now:
        log.info("closing the Cloudflare tunnel: %s", why)
        drv.close_tunnel()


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
        host = str(s.get("host") or "adapter")
        if host == "0.0.0.0":  # reviewed-bind: an old profile; "Allow all networks" decides now
            host = "adapter"
        self.server = MockCsms(self.run.clock, self.run.bus, workdir=self.run.run_dir,
                               host=host, port=int(s.get("port") or 9000),
                               http_port=int(s.get("http_port") or 9080), public_host=str(s.get("public_host") or ""))
        self.server.advertised_url = str(s.get("advertised_url") or "")
        cfg = getattr(self.run, "cfg", None) or {}
        try:
            self.server.net_mode = netmode.net_mode(cfg)
        except EvacError:
            self.server.net_mode = ""  # the runner reports a bad cfg.net_mode itself
        if str(cfg.get("ocpp_public_url") or "").strip():
            # A port forward arrives on the bench adapter, not through a local tunnel.
            self.server.net_mode = ""
        # Only the charger under test may connect [B5-003]; net.identify and net.configure add
        # the serial and charge point ID read from the charger.
        self.server.allowed_ids = set()
        self.server.allow(cfg.get("dut_serial"), cfg.get("ocpp_cpid"))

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
                                  "tunnel, and cloudflared was not found (PATH, %ProgramFiles%\\cloudflared, "
                                  f"tools\\cloudflared.exe, config.json {CLOUDFLARED_KEY}).",
                            fix="Install it once: winget install --id Cloudflare.cloudflared, or download "
                                f"cloudflared.exe from {CLOUDFLARED_DOWNLOAD} and set its full path in config.json "
                                f"{CLOUDFLARED_KEY}, then run again. Or set cfg.ocpp_public_url to a ws:// or wss:// "
                                f"address that forwards to this PC's port {self.port}.")
        log_path = Path(self.run.run_dir) / "tunnel.log" if getattr(self.run, "run_dir", None) else None
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        self._tunnel = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}"],
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                        encoding="utf-8", errors="replace", creationflags=flags)
        with _OPEN_LOCK:
            _OPEN.add(self)
        found: dict[str, str] = {}
        ready = threading.Event()

        def pump() -> None:
            out = open(log_path, "a", encoding="utf-8") if log_path else None
            try:
                assert self._tunnel is not None and self._tunnel.stdout is not None
                for line in self._tunnel.stdout:
                    if out:
                        out.write(line)
                        out.flush()
                    m = TUNNEL_HOST.search(line)
                    if m and "host" not in found:
                        found["host"] = m.group(1)
                    if "host" in found and ("Registered tunnel connection" in line or "connIndex" in line):
                        ready.set()
            finally:
                ready.set()
                if out:
                    out.close()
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
        # Give the charger the host only once public DNS knows it (see wait_until_resolvable).
        waited = wait_until_resolvable(found["host"])
        if waited is None:
            log.warning("tunnel host %s: not confirmed on public DNS within %g s (or this PC cannot ask); "
                        "giving it to the charger anyway", found["host"], TUNNEL_DNS_WAIT_S)
            time.sleep(3.0)
        else:
            log.info("tunnel host %s resolves on public DNS after %.0f s", found["host"], waited)
        # No secret path segment: the charger firmware ignores the OCPP path setting (0x60) and
        # always dials /ocpp/<charge point ID> (bench 2026-12-16, firmware 35.32.9.77: path stored
        # and read back, still /ocpp/<id> before and after a reboot), so a /<token>/ocpp path got
        # every tunnel run refused. What keeps others out [B5-003]: the host is random, new every
        # run and gone when the run ends, and only the charger under test's IDs are accepted.
        if self.server is not None:
            self.server.tunnel_token = ""
            log.info(self.server.listen_line() + f"; tunnel https://{found['host']}/ocpp")
        session = getattr(self.run, "rl_session", None)
        if session is not None:
            try:
                session.add_note("tunnelHost", found["host"])
            except OSError as exc:
                log.error("session.json: tunnelHost not saved: %s", exc)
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
                    log.debug("the tunnel process may have exited already", exc_info=True)  # reviewed
        self._tunnel = None
        if self.server is not None:
            self.server.tunnel_token = ""
        with _OPEN_LOCK:
            _OPEN.discard(self)

    @property
    def port(self) -> int:
        return self.server.port if self.server is not None else int(self.settings.get("port") or 9000)

    def close(self) -> None:
        self.close_tunnel()
        if self.server is not None:
            try:
                self.server.close()
            except Exception:
                log.debug("closing is best effort: the device or handle may already be gone", exc_info=True)  # reviewed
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
