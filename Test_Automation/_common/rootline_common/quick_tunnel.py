"""A Cloudflare quick tunnel: a public ``wss://`` address for a port on this PC, no account.

Used by EVAC (TC_02 with the charger on its SIM) and by the OCPP test CSMS when its own relay
(bore.pub) can't be reached. Needs ``cloudflared`` (``winget install --id Cloudflare.cloudflared``).

Every run gets a new random host ``<words>.trycloudflare.com``; it is gone when the process ends.
A charger that looks the host up before public DNS knows it gets "not found", and its mobile
operator's DNS can keep that answer for minutes (bench 2026-12-16: 3 min of "Host name resolution
failed"), so ``QuickTunnel.start`` waits up to ``dns_wait_s`` for public DNS to resolve the
host, then keeps checking in the background: ``dns_ready`` says when it is safe to hand out.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)

TUNNEL_HOST = re.compile(r"https://([a-z0-9-]+\.trycloudflare\.com)")
#: config.json keys that may name a cloudflared.exe not on PATH or in Program Files
CONFIG_KEYS = (("tools", "EVAC", "cloudflaredPath"), ("tools", "OCPP", "cloudflaredPath"))
DOWNLOAD = "https://github.com/cloudflare/cloudflared/releases/latest"
INSTALL_HINT = "Install it once: winget install --id Cloudflare.cloudflared"

#: Public resolvers asked over HTTPS (JSON API) whether a new tunnel host resolves yet.
DOH_RESOLVERS = (
    "https://cloudflare-dns.com/dns-query?name={host}&type=A",
    "https://dns.google/resolve?name={host}&type=A",
)
#: How long to wait for a new tunnel host to resolve before handing it out.
DNS_WAIT_S = 300.0  # bench 2026-12-16: 3.5 min once, over 90 s again the same day


class QuickTunnelError(Exception):
    """cloudflared is missing, or the tunnel did not start."""


def _configured(cfg: dict | None = None) -> list[str]:
    if cfg is None:
        try:
            from . import config

            cfg = config.load()
        except Exception as exc:  # noqa: BLE001 - an unreadable config.json must not stop the search
            log.warning("config.json not read for cloudflaredPath: %s", exc)
            return []
    found = []
    for path in CONFIG_KEYS:
        node: object = cfg
        for key in path:
            node = node.get(key) if isinstance(node, dict) else None
        if isinstance(node, str) and node.strip():
            found.append(node.strip())
    return found


def find_cloudflared(extra: list[Path] | None = None, cfg: dict | None = None) -> str | None:
    """cloudflared on PATH, else in %ProgramFiles% / %ProgramFiles(x86)%, else ``extra``, else a
    path from config.json (tools.EVAC / tools.OCPP cloudflaredPath)."""
    found = shutil.which("cloudflared")
    if found:
        return found
    candidates = [Path(os.environ[v]) / "cloudflared" / "cloudflared.exe"
                  for v in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(v)]
    candidates += list(extra or [])
    candidates += [Path(p) for p in _configured(cfg)]
    for c in candidates:
        if c.is_file():
            return str(c)
    return None


def _ask(url: str, host: str, timeout_s: float) -> list[str] | None:
    """IPv4 addresses one DNS-over-HTTPS resolver gives for host ([] = not found), or None
    when it can't be reached."""
    req = urllib.request.Request(url.format(host=urllib.parse.quote(host)),
                                 headers={"Accept": "application/dns-json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as res:
            answer = json.load(res)
    except (OSError, ValueError) as exc:
        log.debug("DNS over HTTPS %s: %s", url.split("?")[0], exc)
        return None
    if answer.get("Status") != 0:
        return []
    return [str(a.get("data")) for a in answer.get("Answer") or [] if a.get("type") == 1]


def public_addresses(host: str, timeout_s: float = 5.0) -> list[str] | None:
    """The IPv4 addresses public DNS gives for host, from the first resolver that answers
    ([] = not found yet), or None when none can be reached. Lets this PC reach a new tunnel
    host while its own DNS still remembers "not found" (Windows keeps that up to 15 min)."""
    for url in DOH_RESOLVERS:
        found = _ask(url, host, timeout_s)
        if found is not None:
            return found
    return None


def resolves_publicly(host: str, timeout_s: float = 5.0) -> bool | None:
    """True when every resolver in DOH_RESOLVERS that this PC can reach returns an address for host,
    False when one does not yet, None when it can reach none of them (no internet, a proxy, or a
    certificate Python cannot verify, as with cloudflare-dns.com on one bench PC)."""
    reached = 0
    for url in DOH_RESOLVERS:
        found = _ask(url, host, timeout_s)
        if found is None:
            continue
        reached += 1
        if not found:
            return False
    return True if reached else None


def wait_until_resolvable(host: str, limit_s: float = DNS_WAIT_S, every_s: float = 3.0,
                          check: Callable[[str], bool | None] = resolves_publicly,
                          sleep: Callable[[float], None] = time.sleep,
                          now: Callable[[], float] = time.monotonic,
                          stop: threading.Event | None = None) -> float | None:
    """Seconds until host resolved on public DNS, or None if it did not within limit_s, this PC
    cannot check, or ``stop`` was set."""
    t0 = now()
    while True:
        ok = check(host)
        if ok:
            return now() - t0
        if ok is None or now() - t0 + every_s > limit_s or (stop is not None and stop.is_set()):
            return None
        sleep(every_s)


class QuickTunnel:
    """One cloudflared process forwarding ``https://<host>`` to ``http://127.0.0.1:<port>``."""

    def __init__(self, exe: str | None = None, log_path: Path | None = None,
                 on_line: Callable[[str], None] | None = None) -> None:
        self.exe = exe
        self.log_path = log_path
        self.on_line = on_line
        self.host: str | None = None
        #: True once public DNS resolves the host (or this PC can't ask): safe to hand out
        self.dns_ready = False
        self._proc: subprocess.Popen[str] | None = None
        self._stop = threading.Event()

    def start(self, port: int, timeout_s: float = 45.0, dns_wait_s: float = DNS_WAIT_S) -> str:
        """Start the tunnel; returns its host once it is registered and resolves on public DNS
        (or after dns_wait_s, logged). Raises QuickTunnelError."""
        exe = self.exe or find_cloudflared()
        if not exe:
            raise QuickTunnelError(f"cloudflared is not installed. {INSTALL_HINT}, or download it from {DOWNLOAD}")
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        self._stop.clear()
        self._proc = subprocess.Popen(  # noqa: S603 - a fixed program and arguments, no shell
            [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
            errors="replace", creationflags=flags)
        found: dict[str, str] = {}
        ready = threading.Event()
        proc = self._proc

        def pump() -> None:
            out = open(self.log_path, "a", encoding="utf-8") if self.log_path else None  # noqa: SIM115
            try:
                assert proc.stdout is not None
                for line in proc.stdout:
                    if out:
                        out.write(line)
                        out.flush()
                    if self.on_line:
                        self.on_line(line.rstrip())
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
        if "host" not in found or not self.alive():
            self.stop()
            raise QuickTunnelError(f"the Cloudflare tunnel did not start within {timeout_s:g} s "
                                   "(no internet on this PC, or a proxy or firewall blocks cloudflared)")
        self.host = found["host"]
        self.dns_ready = False
        started = time.monotonic()
        waited = wait_until_resolvable(self.host, limit_s=dns_wait_s, stop=self._stop)
        if waited is not None:
            log.info("tunnel host %s resolves on public DNS after %.0f s", self.host, waited)
            self.dns_ready = True
        elif resolves_publicly(self.host) is None:
            log.warning("tunnel host %s: this PC can't ask public DNS, so it is handed out unchecked",
                        self.host)
            self.dns_ready = True
        elif not self._stop.is_set():
            # Cloudflare can take minutes (bench 2026-12-16: 3.5 min): keep checking, so the
            # caller can hold the address back until it resolves (``dns_ready``).
            log.warning("tunnel host %s: not on public DNS yet after %g s, still checking",
                        self.host, dns_wait_s)
            threading.Thread(target=self._watch_dns, args=(self.host, started), daemon=True,
                             name="cloudflared-dns").start()
        return self.host

    def _watch_dns(self, host: str, started: float, limit_s: float = 900.0) -> None:
        if wait_until_resolvable(host, limit_s=limit_s, every_s=5.0, stop=self._stop) is not None:
            log.info("tunnel host %s resolves on public DNS after %.0f s", host,
                     time.monotonic() - started)
        elif not self._stop.is_set():
            log.warning("tunnel host %s: still not on public DNS after %g s; handed out anyway",
                        host, limit_s)
        if self.host == host and not self._stop.is_set():
            self.dns_ready = True

    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def stop(self) -> None:
        self._stop.set()
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            proc.terminate()
            proc.wait(5)
        except Exception:  # noqa: BLE001 - it may have exited already
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                log.debug("cloudflared may have exited already", exc_info=True)
