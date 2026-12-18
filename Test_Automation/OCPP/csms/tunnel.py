"""A public address for charge points that can't reach this PC, such as one on a SIM.

A charger on a mobile network reaches the internet, not the PC's private address
(192.168.x.x), so it can't connect to ``ws://<this PC>:9091``. This module asks a public
relay for a port and forwards every connection made to ``<relay>:<port>`` to the CSMS on
this PC. The charger then uses ``ws://bore.pub:<port>/<ChargePointId>``.

It speaks the protocol of bore (https://github.com/ekzhang/bore, MIT licence) to the
free public relay ``bore.pub``, so nothing has to be installed and no account is needed:

- control connection to ``<relay>:7835``; every message is JSON followed by a zero byte;
- client ``{"Hello": port}`` (0 = any), relay ``{"Hello": port}`` or
  ``{"Error": "..."}``;
- the relay sends ``"Heartbeat"`` about twice a second, and ``{"Connection": id}`` when
  someone connects to the public port;
- for each one the client opens a new connection to ``<relay>:7835``, sends
  ``{"Accept": id}`` and from then on passes bytes both ways.

The relay passes the bytes through without reading them: the charger keeps using plain
``ws://``. It can't see the charger's own IP address, so connections that arrive through
it come from this PC (127.0.0.1); ``is_tunneled`` tells them apart.

When bore.pub can't be reached (its DNS failed for everyone on 2026-12-16) and a
``fallback`` is given, a Cloudflare quick tunnel (rootline_common.quick_tunnel, needs
cloudflared) is opened instead: ``wss://<random>.trycloudflare.com/<ChargePointId>``. It
stays on Cloudflare until stopped, so the charger's address does not change under it.
Connections through it come from 127.0.0.1 with the charger's address in
``Cf-Connecting-Ip``; ``cloudflare_client`` tells them apart.

What happens goes to ``on_event(where, text, level)`` for the network log: "Relay" for
the control connection, "Public" for each connection through it (numbered #1, #2, ...).

Runs its own event loop in a thread. ``start``, ``stop``, ``status`` and ``self_test``
are safe to call from any thread.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import socket
import ssl
import threading
import time
from datetime import timezone

from rootline_common import timeutil

LOGGER = logging.getLogger("csms.tunnel")

DEFAULT_RELAY = "bore.pub"
CONTROL_PORT = 7835
MAX_FRAME = 256  # the relay never sends a longer message
CONNECT_TIMEOUT_S = 10.0
SILENCE_TIMEOUT_S = 15.0  # no heartbeat for this long: the relay or the network is gone
RETRY_DELAYS_S = (2, 5, 10, 30)
MAX_CONNECTIONS = 32  # through the public address at once
CHUNK = 65_536
IDLE_REPORT_S = 60.0  # say so when nothing has arrived for this long
SELF_TEST_PATH = "/network-check"
_UNPRINTABLE = re.compile(r"[^\x20-\x7e]")


class RelayRefused(Exception):
    """The relay answered with an error (e.g. the port asked for is taken)."""


def _utc_now() -> str:
    return (
        timeutil.now()
        .astimezone(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


async def _send(writer: asyncio.StreamWriter, message: object) -> None:
    writer.write(json.dumps(message).encode("utf-8") + b"\0")
    await writer.drain()


async def _receive(reader: asyncio.StreamReader) -> object:
    """One message. ConnectionError at the end of the stream, ValueError on junk."""
    try:
        frame = await reader.readuntil(b"\0")
    except asyncio.IncompleteReadError as error:
        raise ConnectionError("The relay closed the connection") from error
    except asyncio.LimitOverrunError as error:
        raise ValueError("The relay sent a message that is too long") from error
    return json.loads(frame[:-1].decode("utf-8"))


async def _pipe(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    stats: dict,
    name: str,
    on_first=None,
) -> None:
    """Copy until the end of the stream, then pass the end on (half close).

    Counts bytes in ``stats[name]`` and records which side ended first in
    ``stats["first_end"]``. ``on_first(data)`` sees the first chunk.
    """
    try:
        while True:
            data = await reader.read(CHUNK)
            if not data:
                break
            if on_first is not None and not stats[name]:
                on_first(data)
            stats[name] += len(data)
            writer.write(data)
            await writer.drain()
        if writer.can_write_eof():
            writer.write_eof()
    except (ConnectionError, OSError):
        pass
    finally:
        stats.setdefault("first_end", name)


def _close(writer: asyncio.StreamWriter | None) -> None:
    if writer is not None:
        try:
            writer.close()
        except (ConnectionError, OSError, RuntimeError):
            pass


def describe(error: BaseException) -> str:
    """Plain words for a network error, for the screen."""
    if isinstance(error, RelayRefused):
        return f"The relay refused: {error}"
    if isinstance(error, (asyncio.TimeoutError, TimeoutError)):
        return "The relay did not answer in time"
    if isinstance(error, ConnectionRefusedError):
        return "The relay refused the connection"
    if isinstance(error, socket.gaierror) or (
        isinstance(error, OSError)
        and getattr(error, "errno", None) in (11001, 11002, -2, -3)
    ):
        return (
            "Can't look up the relay's address in DNS: the relay's name is not "
            "answering, "
            "or this PC is offline"
        )
    return str(error) or type(error).__name__


def first_bytes_problem(data: bytes) -> str | None:
    """What's wrong with the first bytes a client sent, or None for an HTTP request."""
    if data.startswith(b"\x16\x03"):
        return (
            "started a TLS handshake: the charger is using wss://. This address only "
            "takes ws://, so set the charger to ws://"
        )
    if data[:4] == b"GET ":
        return None
    shown = _UNPRINTABLE.sub(".", data[:40].decode("latin-1"))
    return (
        f"is not a WebSocket request (it starts {shown!r}). Probably a scanner on the "
        "internet, not the charger"
    )


def _size(count: int) -> str:
    return f"{count} B" if count < 10_000 else f"{count / 1000:.1f} kB"


class PublicTunnel:
    def __init__(
        self,
        local_port: int,
        relay: str = DEFAULT_RELAY,
        control_port: int = CONTROL_PORT,
        on_port=None,
        retry_delays=RETRY_DELAYS_S,
        silence_timeout: float = SILENCE_TIMEOUT_S,
        on_event=None,
        idle_report: float = IDLE_REPORT_S,
        fallback=None,
    ):
        """``on_port(port)`` is called, in the tunnel's thread, when a port is given.

        ``on_event(where, text, level)`` gets every line for the network log.
        ``fallback()``: a new QuickTunnel for when the relay can't be reached, or None.
        """
        self._fallback = fallback
        self._quick = None  # the QuickTunnel while it is used
        # Kept running after "Close public address" (everything through it is refused,
        # see closed_cloudflare) so reopening gives the same, already published address:
        # a new Cloudflare name took 4-5 min to be published (bench 2026-12-16).
        self._parked = None
        self._park_on_stop = False
        self.local_port = local_port
        self.relay = relay
        self.control_port = control_port
        self._on_port = on_port
        self._on_event = on_event
        self._retry_delays = tuple(retry_delays)
        self._silence_timeout = silence_timeout
        self._idle_report = idle_report
        self._lock = threading.Lock()
        self._status = self._blank_status()
        # Our side of each connection to the CSMS -> its number (#1, #2, ...)
        self._local_ends: dict[int, int] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._task: asyncio.Task | None = None

    @staticmethod
    def _blank_status() -> dict:
        return {
            "state": "off",  # off / starting / on / retrying
            "port": None,
            "error": None,
            "note": None,
            "since": None,
            "connections": 0,
            "total_connections": 0,
            "last_arrival": None,
            "via": "relay",  # relay (bore.pub, ws://) or cloudflare (wss://)
            "scheme": "ws",
            "public_host": None,
            # False while Cloudflare hasn't published the address in DNS yet: a charger
            # that looks it up then remembers "not found" for minutes
            "dns_ready": True,
        }

    # Called from any thread

    def start(self, port: int = 0) -> None:
        """Ask the relay for ``port`` (0 = any). Does nothing if already running."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._status = {**self._blank_status(), "state": "starting"}
            self._park_on_stop = False
            self._loop = asyncio.new_event_loop()
            self._thread = threading.Thread(
                target=self._run_loop, args=(port,), daemon=True, name="public-address"
            )
            self._thread.start()

    def stop(self, keep_address: bool = False) -> None:
        """Close the public address. ``keep_address``: keep a Cloudflare tunnel running
        (refusing everything) so the next start gives the same address; otherwise, as
        when the CSMS closes, everything stops."""
        with self._lock:
            loop, thread = self._loop, self._thread
            self._park_on_stop = keep_address
        if loop is not None and thread is not None and thread.is_alive():
            loop.call_soon_threadsafe(self._cancel)
            thread.join(timeout=10)
            self._event("Relay", "Public address stopped")
        with self._lock:
            self._status = self._blank_status()
            self._thread = None
            self._loop = None
            parked = None if keep_address else self._parked
            if parked is not None:
                self._parked = None
        if parked is not None:
            parked.stop()

    def status(self) -> dict:
        with self._lock:
            return {**self._status, "host": self._status["public_host"] or self.relay}

    def public_name(self) -> str:
        """Where the public address is, for messages: the relay, or Cloudflare."""
        return "Cloudflare" if self._status_value("via") == "cloudflare" else self.relay

    def cloudflare_client(self, peer, headers) -> str | None:
        """The charger's address for a connection through the Cloudflare tunnel
        (from 127.0.0.1, with Cf-Connecting-Ip), else None."""
        with self._lock:
            via = self._status["via"]
        if via != "cloudflare" or not peer or peer[0] not in ("127.0.0.1", "::1"):
            return None
        try:
            ip = headers.get("Cf-Connecting-Ip")
        except AttributeError:
            return None
        return str(ip).strip() if ip else None

    def closed_cloudflare(self, peer, headers) -> bool:
        """True for a request that came through Cloudflare (127.0.0.1 with
        Cf-Connecting-Ip) while the public address isn't open: it must be refused."""
        if not peer or peer[0] not in ("127.0.0.1", "::1"):
            return False
        try:
            through = bool(headers.get("Cf-Connecting-Ip"))
        except AttributeError:
            return False
        if not through:
            return False
        with self._lock:
            open_now = (
                self._status["via"] == "cloudflare" and self._status["state"] == "on"
            )
        return not open_now

    def is_tunneled(self, remote_port: int) -> bool:
        """True when the CSMS connection from 127.0.0.1:``remote_port`` is relayed."""
        return self.connection_number(remote_port) is not None

    def connection_number(self, remote_port: int) -> int | None:
        """The #number of a relayed connection, as the network log shows it."""
        with self._lock:
            return self._local_ends.get(remote_port)

    def self_test(self, timeout: float = CONNECT_TIMEOUT_S) -> dict:
        """Connect to the public address from this PC, as a charger would.

        A plain HTTP request (not a WebSocket one) goes out through the relay and back
        to the CSMS, which answers 426, so no charge point is created. Returns
        ``{"ok": bool, "text": str}``.
        """
        with self._lock:
            loop, port, state = self._loop, self._status["port"], self._status["state"]
        if loop is None or state != "on" or not port:
            return {"ok": False, "text": "The public address isn't open"}
        future = asyncio.run_coroutine_threadsafe(self._self_test(port, timeout), loop)
        try:
            return future.result(timeout * 2 + 5)
        except Exception as error:  # noqa: BLE001 - the loop stopped meanwhile
            return {"ok": False, "text": f"Test failed: {describe(error)}"}

    # The tunnel's own thread

    def _event(self, where: str, text: str, level: str = "info") -> None:
        if self._on_event is None:
            return
        try:
            self._on_event(where, text, level)
        except Exception:  # the log must never break the tunnel
            LOGGER.exception("Could not record a network event")

    def _set(self, **values) -> None:
        with self._lock:
            self._status.update(values)

    def _cancel(self) -> None:
        if self._task is not None:
            self._task.cancel()

    def _run_loop(self, port: int) -> None:
        loop = self._loop
        assert loop is not None
        asyncio.set_event_loop(loop)
        try:
            self._task = loop.create_task(self._run(port))
            loop.run_until_complete(self._task)
        except asyncio.CancelledError:
            pass
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(
                    asyncio.gather(*pending, return_exceptions=True)
                )
            loop.close()

    async def _run(self, wanted: int) -> None:
        attempt = 0
        on_cloudflare = False
        while True:
            try:
                if on_cloudflare:
                    await self._cloudflare_session()
                    error: BaseException = ConnectionError(
                        "The Cloudflare tunnel stopped"
                    )
                else:
                    await self._session(wanted)
                    error = ConnectionError("The relay closed the connection")
            except RelayRefused as refused:
                if wanted and "port" in str(refused).lower():
                    note = (
                        f"Port {wanted} was not free on the relay, so it gave a "
                        "new one. Update the charger's port."
                    )
                    self._set(note=note)
                    self._event("Relay", note, "problem")
                    wanted = 0
                    continue
                error = refused
            except (OSError, ValueError, asyncio.TimeoutError) as failure:
                error = failure
            except Exception as failure:  # noqa: BLE001 - QuickTunnelError and the like
                error = failure
            if self._status_value("state") == "on":
                attempt = 0  # it was working: start the delays again
            unreachable = isinstance(
                error, (OSError, asyncio.TimeoutError)
            ) and not isinstance(error, RelayRefused)
            if (
                not on_cloudflare
                and self._fallback is not None
                and unreachable
                and (isinstance(error, socket.gaierror) or attempt >= 1)
            ):
                self._event(
                    "Relay",
                    f"{describe(error)}. Opening a Cloudflare quick tunnel instead",
                    "problem",
                )
                on_cloudflare = True
                continue
            delay = self._retry_delays[min(attempt, len(self._retry_delays) - 1)]
            attempt += 1
            self._set(
                state="retrying", error=f"{describe(error)}. Retrying in {delay} s"
            )
            self._event(
                "Relay",
                f"{describe(error)}. Chargers can't connect through it until it's "
                f"back. Retrying in {delay} s",
                "problem",
            )
            LOGGER.warning("Public address: %s", describe(error))
            if not on_cloudflare:
                wanted = self._status_value("port") or wanted  # keep the charger's port
            await asyncio.sleep(delay)

    def _status_value(self, name: str):
        with self._lock:
            return self._status[name]

    async def _session(self, wanted: int) -> None:
        self._event(
            "Relay", f"Connecting to the relay {self.relay}:{self.control_port}"
        )
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self.relay, self.control_port, limit=MAX_FRAME * 4),
            CONNECT_TIMEOUT_S,
        )
        connections: set[asyncio.Task] = set()
        try:
            peer = writer.get_extra_info("peername") or ("?", self.control_port)
            asked = f"port {wanted}" if wanted else "any free port"
            self._event(
                "Relay",
                f"Connected to the relay at {peer[0]}:{peer[1]}, asking for {asked}",
            )
            await _send(writer, {"Hello": wanted})
            reply = await asyncio.wait_for(_receive(reader), CONNECT_TIMEOUT_S)
            port = self._granted_port(reply)
            note = self._status_value("note") if wanted == 0 else None
            self._set(state="on", port=port, error=None, note=note, since=_utc_now())
            self._event(
                "Relay",
                f"Open: the relay gave port {port}. Chargers connect to "
                f"ws://{self.relay}:{port}/<ChargePointId>",
                "ok",
            )
            if self._on_port is not None:
                self._on_port(port)
            quiet_since = time.monotonic()
            while True:
                message = await asyncio.wait_for(
                    _receive(reader), self._silence_timeout
                )
                if isinstance(message, dict) and "Connection" in message:
                    quiet_since = time.monotonic()
                    task = asyncio.ensure_future(
                        self._forward(message["Connection"], port)
                    )
                    connections.add(task)
                    task.add_done_callback(connections.discard)
                elif isinstance(message, dict) and "Error" in message:
                    raise RelayRefused(str(message["Error"]))
                # "Heartbeat" (and anything new) just shows the relay is alive.
                if time.monotonic() - quiet_since >= self._idle_report:
                    quiet_since = time.monotonic()
                    self._event(
                        "Relay",
                        f"Still open on {self.relay}:{port} and the relay is "
                        "answering, "
                        "but nothing has connected to it for "
                        f"{self._idle_report:.0f} s",
                    )
        finally:
            _close(writer)

    @staticmethod
    def _granted_port(reply: object) -> int:
        if isinstance(reply, dict) and "Hello" in reply:
            port = reply["Hello"]
            if isinstance(port, int) and 0 < port < 65536:
                return port
        if isinstance(reply, dict) and "Error" in reply:
            raise RelayRefused(str(reply["Error"]))
        if isinstance(reply, dict) and "Challenge" in reply:
            raise RelayRefused("this relay needs a secret")
        raise ValueError(f"Unexpected answer from the relay: {str(reply)[:80]}")

    async def _forward(self, connection_id, public_port: int) -> None:
        """One charger connection: relay <-> CSMS on this PC."""
        with self._lock:
            self._status["total_connections"] += 1
            number = self._status["total_connections"]
            self._status["last_arrival"] = _utc_now()
            busy = self._status["connections"] >= MAX_CONNECTIONS
            if not busy:
                self._status["connections"] += 1
        label = f"#{number}"
        if busy:
            self._event(
                "Public",
                f"{label} ignored: already {MAX_CONNECTIONS} connections open",
                "problem",
            )
            return
        self._event(
            "Public", f"{label} A connection arrived at {self.relay}:{public_port}"
        )
        remote_writer = local_writer = None
        local_end = None
        stats: dict = {"charger": 0, "csms": 0}
        opened = time.monotonic()
        step = "connecting back to the relay to take it"
        try:
            remote_reader, remote_writer = await asyncio.wait_for(
                asyncio.open_connection(self.relay, self.control_port),
                CONNECT_TIMEOUT_S,
            )
            await _send(remote_writer, {"Accept": connection_id})
            step = f"passing it to the CSMS on port {self.local_port}"
            local_reader, local_writer = await asyncio.wait_for(
                asyncio.open_connection("127.0.0.1", self.local_port), CONNECT_TIMEOUT_S
            )
            local_end = local_writer.get_extra_info("sockname")[1]
            with self._lock:
                self._local_ends[local_end] = number

            def check_first(data: bytes) -> None:
                problem = first_bytes_problem(data)
                if problem:
                    self._event("Public", f"{label} {problem}", "problem")

            await asyncio.gather(
                _pipe(remote_reader, local_writer, stats, "charger", check_first),
                _pipe(local_reader, remote_writer, stats, "csms"),
            )
        except (OSError, asyncio.TimeoutError) as error:
            self._event(
                "Public", f"{label} failed while {step}: {describe(error)}", "problem"
            )
            LOGGER.warning("Public address: a connection failed: %s", describe(error))
            stats["failed"] = True
        finally:
            _close(local_writer)
            _close(remote_writer)
            with self._lock:
                self._status["connections"] -= 1
                if local_end is not None:
                    self._local_ends.pop(local_end, None)
        if not stats.get("failed"):
            self._closed_event(label, stats, time.monotonic() - opened)

    def _closed_event(self, label: str, stats: dict, seconds: float) -> None:
        if not stats["charger"]:
            self._event(
                "Public",
                f"{label} closed after {seconds:.1f} s without the other end sending "
                "anything",
                "problem",
            )
            return
        who = {"charger": "the charger's side", "csms": "the CSMS"}.get(
            stats.get("first_end"), "?"
        )
        self._event(
            "Public",
            f"{label} closed after {seconds:.1f} s, ended first by {who}. "
            f"{_size(stats['charger'])} from the charger, {_size(stats['csms'])} to it",
        )

    async def _cloudflare_session(self) -> None:
        """Run a Cloudflare quick tunnel until it ends (or the task is cancelled)."""
        with self._lock:
            parked, self._parked = self._parked, None
        reused = parked is not None and parked.alive() and bool(parked.host)
        if parked is not None and not reused:
            await asyncio.to_thread(parked.stop)
        quick = parked if reused else self._fallback()
        self._quick = quick
        self._set(state="starting", error=None, via="cloudflare", scheme="wss")
        try:
            if reused:
                host = quick.host
                self._event("Relay", f"Reopened with the same address, {host}")
            else:
                # A short wait; the screen then holds the address back until dns_ready.
                host = await asyncio.to_thread(
                    quick.start, self.local_port, dns_wait_s=10.0
                )
            ready = bool(getattr(quick, "dns_ready", True))
            note = (
                f"{self.relay} can't be reached, so this address goes through a "
                "Cloudflare "
                "quick tunnel (wss://). It is new each time the public address opens."
            )
            self._set(
                state="on",
                port=443,
                public_host=host,
                error=None,
                note=note,
                since=_utc_now(),
                dns_ready=ready,
            )
            address = f"wss://{host}/<ChargePointId>"
            if ready:
                self._event(
                    "Relay",
                    f"Open through Cloudflare. Chargers connect to {address}",
                    "ok",
                )
            else:
                self._event(
                    "Relay",
                    f"Open through Cloudflare as {address}, but public DNS doesn't "
                    "know the name yet (this can take a few minutes). Don't give it to "
                    "the charger until this log says it is ready",
                )
            while quick.alive():
                await asyncio.sleep(1.0)
                if not ready and getattr(quick, "dns_ready", True):
                    ready = True
                    self._set(dns_ready=True)
                    self._event(
                        "Relay",
                        f"Ready: public DNS now knows {host}. Chargers connect to "
                        f"{address}",
                        "ok",
                    )
        finally:
            self._quick = None
            if self._park_on_stop and quick.alive():
                with self._lock:
                    self._parked = quick  # refused meanwhile: closed_cloudflare
            else:
                await asyncio.to_thread(quick.stop)

    async def _self_test(self, port: int, timeout: float) -> dict:
        if self._status_value("via") == "cloudflare":
            return await asyncio.to_thread(self._self_test_https, timeout)
        target = f"{self.relay}:{port}"
        self._event("Relay", f"Self-test: connecting to {target} from this PC")
        started = time.monotonic()
        writer = None
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self.relay, port), timeout
            )
            writer.write(
                f"GET {SELF_TEST_PATH} HTTP/1.1\r\nHost: {target}\r\n"
                "User-Agent: csms-self-test\r\nConnection: close\r\n\r\n".encode()
            )
            await writer.drain()
            line = await asyncio.wait_for(reader.readline(), timeout)
        except (OSError, asyncio.TimeoutError) as error:
            text = (
                f"Self-test failed: couldn't connect to {target} ({describe(error)})"
                if writer is None
                else f"Self-test failed: {target} took the connection but nothing came "
                f"back ({describe(error)}). The relay isn't passing traffic to this PC"
            )
            self._event("Relay", text, "problem")
            return {"ok": False, "text": text}
        finally:
            _close(writer)
        milliseconds = round((time.monotonic() - started) * 1000)
        answer = _UNPRINTABLE.sub("", line.decode("latin-1")).strip()
        if not answer.startswith("HTTP/"):
            text = f"Self-test failed: unexpected answer {answer[:60]!r}"
            self._event("Relay", text, "problem")
            return {"ok": False, "text": text}
        text = (
            f"Self-test passed in {milliseconds} ms: a request to {target} reached "
            f"this CSMS and its answer ({answer[9:] or answer}) came back. The public "
            "address works. If the charger still can't connect and no connection "
            "shows up here, its traffic isn't reaching bore.pub: check its network, "
            "APN and settings"
        )
        self._event("Relay", text, "ok")
        return {"ok": True, "text": text}

    def _self_test_https(self, timeout: float) -> dict:
        """Self-test through the Cloudflare tunnel: a plain HTTPS request must come back
        with the CSMS's own answer (426, it wants a WebSocket), not Cloudflare's error.

        If this PC's own DNS can't find the new name (Windows remembers "not found" for
        up to 15 min), the address public DNS gives is used, with the same TLS name.
        """
        host = self._status_value("public_host")
        url = f"https://{host}{SELF_TEST_PATH}"
        self._event("Relay", f"Self-test: requesting {url} from this PC")
        started = time.monotonic()
        how = ""
        try:
            code = _https_status(host, host, timeout)
        except socket.gaierror:
            from rootline_common.quick_tunnel import public_addresses

            addresses = public_addresses(host) or []
            if not addresses:
                text = (
                    f"Self-test failed: public DNS doesn't know {host} yet. Cloudflare "
                    "can take a few minutes to publish it: wait, then test again"
                )
                self._event("Relay", text, "problem")
                return {"ok": False, "text": text}
            how = (
                f" (this PC's own DNS still remembers {host} as not found, so the test "
                f"used {addresses[0]}, the address public DNS gives)"
            )
            try:
                code = _https_status(addresses[0], host, timeout)
            except OSError as error:
                return self._self_test_failed(url, error)
        except OSError as error:
            return self._self_test_failed(url, error)
        milliseconds = round((time.monotonic() - started) * 1000)
        if code != 426:
            text = (
                f"Self-test failed: {url} answered {code}, not this CSMS's 426. "
                "Cloudflare is up but isn't passing requests to this PC"
            )
            self._event("Relay", text, "problem")
            return {"ok": False, "text": text}
        text = (
            f"Self-test passed in {milliseconds} ms{how}: a request to {host} reached "
            "this CSMS and its answer came back. The public address works. If the "
            "charger still can't connect, check its network, APN and that it uses wss://"
        )
        self._event("Relay", text, "ok")
        return {"ok": True, "text": text}

    def _self_test_failed(self, url: str, error: BaseException) -> dict:
        text = f"Self-test failed: couldn't reach {url} ({describe(error)})"
        self._event("Relay", text, "problem")
        return {"ok": False, "text": text}


def _https_status(address: str, host: str, timeout: float) -> int:
    """GET SELF_TEST_PATH over HTTPS from ``address``, checking the certificate for
    ``host``; returns the status code. socket.gaierror when ``address`` can't be found.
    """
    context = ssl.create_default_context()
    with socket.create_connection((address, 443), timeout=timeout) as raw:
        with context.wrap_socket(raw, server_hostname=host) as tls:
            tls.sendall(
                f"GET {SELF_TEST_PATH} HTTP/1.1\r\nHost: {host}\r\n"
                "User-Agent: csms-self-test\r\nConnection: close\r\n\r\n".encode()
            )
            line = tls.makefile("rb").readline(200).decode("latin-1")
    parts = line.split()
    if len(parts) < 2 or not parts[0].startswith("HTTP/") or not parts[1].isdigit():
        raise OSError(f"unexpected answer {line.strip()[:60]!r}")
    return int(parts[1])
