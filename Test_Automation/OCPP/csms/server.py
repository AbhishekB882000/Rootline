"""The WebSocket side, where charge points connect. Runs its own loop in a thread."""

from __future__ import annotations

import asyncio
import base64
import binascii
import hmac
import http
import logging
import re
import threading
import time

import websockets
from websockets.exceptions import ConnectionClosed
from websockets.legacy.server import WebSocketServerProtocol
from rootline_common import netsel
from rootline_common import secretstore
from rootline_common.errors import RootlineError

from csms.stations import Station16, Station201
from csms.tracing import TracedConnection
from ocpp.charge_point import extract_charge_point_id

LOGGER = logging.getLogger("csms")

STATION_CLASSES = {"ocpp2.0.1": Station201, "ocpp1.6": Station16}
VERSIONS = {"ocpp2.0.1": "2.0.1", "ocpp1.6": "1.6"}
# A charger that offers no subprotocol is taken as OCPP 1.6, as the older in-house
# CSMS did. Some chargers never send the header, and refusing them helps no one.
ASSUMED_PROTOCOL = "ocpp1.6"
DEFAULT_PORT = 9091  # the port the older in-house CSMS used, so chargers keep it
# Pings keep the connection alive through routers, but a charger that doesn't answer
# them is not dropped: the older CSMS never pinged, and some charger firmware ignores
# pings. A dead link still ends when a ping can't be delivered.
PING_INTERVAL_S = 30
PING_TIMEOUT_S = None
MAX_MESSAGE_SIZE = 1_048_576
MAX_ID_LENGTH = 48  # both OCPP versions limit the charge point identity to this
# The connection is refused above this. Between the two it stays up and is flagged.
HARD_ID_LENGTH = 128
_VALID_ID = re.compile(r"^[\x21-\x7e]+$")
_REASONS = {
    1000: "closed normally",
    1001: "going away",
    1002: "protocol error",
    1006: "lost without a close (network drop or power loss)",
    1009: "message too large",
    1011: "no ping answer or internal error",
}


def _basic_auth(headers) -> tuple[str, bytes] | None:
    """The user name and password, as sent."""
    header = headers.get("Authorization", "")
    if not header.lower().startswith("basic "):
        return None
    try:
        decoded = base64.b64decode(header[6:], validate=True)
        user, _, password = decoded.partition(b":")
        return user.decode("utf-8")[:64], password
    except (binascii.Error, ValueError):
        return "(unreadable)", b""


def station_id_from(path: str, remote: str, public: bool) -> str | None:
    """The charge point's ID: the last part of the URL path, or its address if none."""
    try:
        station_id = extract_charge_point_id(path)
    except ValueError:  # a path urlparse can't read
        station_id = None
    if not station_id and not public and remote != "unknown":
        # No ID in the URL (ws://<PC>:9091): the older CSMS ignored the path, so
        # chargers set up for it still connect, named after their address.
        return f"CP-{remote.replace(':', '-')}"
    return station_id


def public_refusal(station_id: str | None, allowed: list[str]) -> str | None:
    """Why a connection through the public address is refused, or None to accept it."""
    if allowed and station_id not in allowed:
        return (
            f"{station_id!r} is not in the IDs allowed on the public address "
            f"({', '.join(allowed)})"
        )
    return None


PASSWORD_SECRET = (
    "ocpp.basicPassword"  # in %APPDATA%\\Rootline\\secrets.json, never in settings
)


def id_refusal(
    station_id: str | None, allowed: list[str], accept_any: bool
) -> str | None:
    """Why a charger ID is refused at the handshake, or None [B5-003].

    Only the chargers under test may connect: the IDs in Settings > Allowed charger IDs,
    or any ID when "Accept any charger ID (lab use)" is ticked."""
    if accept_any:
        return None
    if not allowed:
        return (
            f"{station_id!r} refused: no charger IDs are allowed yet. Add it under "
            "Settings > Allowed charger IDs, or tick Accept any charger ID (lab use)"
        )
    if station_id not in allowed:
        return (
            f"{station_id!r} is not an allowed charger ID ({', '.join(allowed)}). "
            "Add it under Settings > Allowed charger IDs"
        )
    return None


def password_refusal(
    headers, station_id: str | None, password: str | None
) -> str | None:
    """OCPP security profile 1: HTTP Basic, user = charge point ID. None = accepted."""
    if not password:
        return (
            "Require password is on but no password is set. Set it under Settings, "
            "or turn Require password off"
        )
    sent = _basic_auth(headers)
    if sent is None:
        return "No password sent (OCPP security profile 1 is required)"
    user, given = sent
    if user != station_id:
        return f"Basic auth user {user!r} is not the charge point ID {station_id!r}"
    if not hmac.compare_digest(given, password.encode("utf-8")):
        return "Wrong password"
    return None


_LOOPBACK = ("127.0.0.1", "::1", "::ffff:127.0.0.1")
_UNPRINTABLE = re.compile(r"[^\x20-\x7e]")
OPEN_TIMEOUT_S = 10  # the websockets default: time allowed for the HTTP request


def _clip(value, limit=100) -> str:
    """A header value from the network, made safe and short for the log."""
    text = _UNPRINTABLE.sub(".", str(value))
    return text if len(text) <= limit else text[:limit] + "..."


def describe_request(headers) -> str:
    """The parts of an HTTP request that matter for a WebSocket connection."""
    parts = []
    upgrade = headers.get("Upgrade")
    if not upgrade or upgrade.lower() != "websocket":
        parts.append(
            "no WebSocket upgrade (a browser, a scanner or a plain HTTP call?)"
        )
    offered = headers.get("Sec-WebSocket-Protocol")
    parts.append(
        f"subprotocols {_clip(offered)}" if offered else "no subprotocol offered"
    )
    if headers.get("Authorization"):
        parts.append("with an Authorization header")
    for name in ("Host", "User-Agent"):
        if headers.get(name):
            parts.append(f"{name} {_clip(headers[name])}")
    return ", ".join(parts)


class LoggedProtocol(WebSocketServerProtocol):
    """Puts the TCP and HTTP side of each connection in the network log.

    That side is invisible in the OCPP messages: a charger that never gets as far as
    a WebSocket leaves no trace anywhere else.
    """

    def __init__(self, csms: "CsmsServer", *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._csms = csms
        self._opened = time.monotonic()
        self._peer: tuple | None = None
        self._label: tuple[str, str] | None = None
        self._stage = "connected"  # connected -> requested -> answered, or failed

    def _where_who(self) -> tuple[str, str]:
        if self._label is None:
            self._label = self._csms.label(self._peer)
        return self._label

    def _log(self, text: str, level: str = "info") -> None:
        where, who = self._where_who()
        self._csms.net(where, f"{who} {text}", level)

    def connection_made(self, transport) -> None:
        super().connection_made(transport)
        self._peer = transport.get_extra_info("peername")
        # Relayed ones are announced by the tunnel, and resolved when they speak.
        if self._peer and self._peer[0] not in _LOOPBACK:
            self._log("opened a TCP connection")

    async def read_http_request(self):
        try:
            path, headers = await super().read_http_request()
        except Exception as error:
            self._stage = "failed"
            if isinstance(error.__cause__, EOFError):
                self._log("closed the connection without sending a request", "problem")
            else:
                self._log(
                    "sent something that isn't an HTTP request. A charger set to "
                    "wss:// does this: this CSMS only takes ws://",
                    "problem",
                )
            raise
        self._stage = "requested"
        tunnel = self._csms.tunnel
        ip = tunnel.cloudflare_client(self._peer, headers) if tunnel else None
        if ip:  # through the Cloudflare tunnel: public, and the charger's own address
            self._label = ("Public", f"{ip} via Cloudflare")
        self._log(f"asked for {_clip(path, 200)!r}: {describe_request(headers)}")
        return path, headers

    async def process_request(self, path, request_headers):
        where, _ = self._where_who()
        remote = self._peer[0] if self._peer else "unknown"
        public = where == "Public"
        tunnel = self._csms.tunnel
        if tunnel is not None and tunnel.closed_cloudflare(self._peer, request_headers):
            self._log(
                "came through Cloudflare while the public address is closed: refused"
            )
            return http.HTTPStatus.NOT_FOUND, [], b"The public address is closed\n"
        station_id = station_id_from(path, remote, public)
        if station_id in self._csms.blocked:
            text = b"An OCA test is keeping this charger offline\n"
            return http.HTTPStatus.SERVICE_UNAVAILABLE, [], text
        # The charger ID and password are checked here, before the WebSocket opens, so a
        # refused charger gets nothing and nothing is written to a session [B5-003].
        refused = self._csms.handshake_refusal(station_id, request_headers)
        if refused:
            status, reason = refused
            who = (
                f"the public address ({self._csms.tunnel.public_name()})"
                if public and self._csms.tunnel
                else remote
            )
            self._csms.refuse(where, station_id, who, path, reason)
            headers = (
                [("WWW-Authenticate", 'Basic realm="OCPP"')] if status == 401 else []
            )
            text = b"Unknown charge point ID\n" if status == 404 else b"Unauthorized\n"
            return http.HTTPStatus(status), headers, text
        return await super().process_request(path, request_headers)

    def write_http_response(self, status, headers, body=None) -> None:
        # Logged before the answer goes out: once the charger has its 101 it may send
        # at once, and the CSMS must be ready for it by then.
        self._stage = "answered"
        if status.value == 101:
            chosen = headers.get("Sec-WebSocket-Protocol")
            offered = getattr(self, "request_headers", {}).get("Sec-WebSocket-Protocol")
            if chosen:
                self._log(f"got 101: WebSocket open with subprotocol {chosen}", "ok")
            elif not offered:
                self._log(
                    "got 101: WebSocket open. No subprotocol offered, "
                    f"so it is taken as {ASSUMED_PROTOCOL}",
                    "ok",
                )
            else:
                self._log(
                    "got 101 but none of its subprotocols is supported, "
                    "so the CSMS will close it",
                    "problem",
                )
        else:
            reason = ""
            if body:
                lines = body.decode("utf-8", "replace").strip().splitlines()
                reason = f": {_clip(lines[0], 200)}" if lines else ""
            level = "info" if status.value == 503 else "problem"
            self._log(f"got {status.value} {status.phrase}{reason}", level)
        super().write_http_response(status, headers, body)

    def connection_lost(self, exc) -> None:
        super().connection_lost(exc)
        if self._stage != "connected":
            return  # already explained
        seconds = time.monotonic() - self._opened
        if seconds >= OPEN_TIMEOUT_S - 0.5:
            self._log(
                f"sent no HTTP request within {OPEN_TIMEOUT_S} s, "
                "so the CSMS closed it",
                "problem",
            )
        elif self._peer and self._peer[0] not in _LOOPBACK:
            self._log(
                f"closed after {seconds:.1f} s without sending a request", "problem"
            )


def _close_reason(error: ConnectionClosed) -> str:
    frame = error.rcvd or error.sent
    code = frame.code if frame else 1006
    meaning = _REASONS.get(code, "")
    text = frame.reason if frame and frame.reason else meaning
    return f"code {code}, {text}" if text else f"code {code}"


class CsmsServer:
    def __init__(self, store, host=None, port=DEFAULT_PORT, tunnel=None):
        """``host``: None = the bench adapter from the CSMS network settings, plus
        127.0.0.1 for the public address relay (netsel.csms_bind) [B5-003]. Tests pass
        127.0.0.1. ``tunnel``: the PublicTunnel, if any (its connections are told
        apart)."""
        self.store = store
        self.host = host
        # What it listens on now, and why chargers on the bench network can't reach it
        # (no adapter chosen, or that adapter is down), shown on the screen.
        self.listening: list[str] = []
        self.bind_problem: str | None = None
        self._rebind: asyncio.Event | None = None
        self.port = port
        self.tunnel = tunnel
        self._loop = asyncio.new_event_loop()
        self._live: dict[str, Station16 | Station201] = {}
        self._closing: set[asyncio.Task] = set()
        # For the OCA tests: chargers kept offline, and who to tell of a connection.
        self.blocked: set[str] = set()
        self.on_connect_hook = None
        self._stop: asyncio.Event | None = None
        self._ready = threading.Event()
        self._startup_error: OSError | None = None
        self._thread = threading.Thread(target=self._run, daemon=True, name="csms")

    def start(self) -> None:
        """Returns once the port is open. Raises OSError if it can't be opened."""
        self._thread.start()
        self._ready.wait()
        if self._startup_error:
            raise self._startup_error

    def stop(self) -> None:
        if self._stop is not None and self._thread.is_alive():
            self._loop.call_soon_threadsafe(self._stop.set)
            self._thread.join(timeout=15)

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        return self._loop

    def live_station(self, station_id: str):
        return self._live.get(station_id)

    async def block(self, station_id: str) -> None:
        """Cut a charger off, and refuse it until unblock()."""
        self.blocked.add(station_id)
        station = self._live.get(station_id)
        if station is not None:
            await station._connection.close(1001, "Offline test")
            for _ in range(100):
                if self._live.get(station_id) is not station:
                    break
                await asyncio.sleep(0.05)

    def unblock(self, station_id: str) -> None:
        self.blocked.discard(station_id)

    # Who may connect, and where it listens [B5-003]

    def handshake_refusal(self, station_id, headers) -> tuple[int, str] | None:
        """(HTTP status, reason) when the charger must be refused before the WebSocket
        opens, else None. A missing or malformed ID is left to _refusal, which says
        why."""
        if not station_id:
            return None
        reason = id_refusal(
            station_id,
            self.store.setting("allowed_ids"),
            self.store.setting("accept_any_id"),
        )
        if reason:
            return 404, reason
        if self.store.setting("require_password"):
            try:
                password = secretstore.get(PASSWORD_SECRET)
            except RootlineError as error:
                return 401, str(error)
            reason = password_refusal(headers, station_id, password)
            if reason:
                return 401, reason
        return None

    def refuse(self, where, station_id, remote, path, reason) -> None:
        LOGGER.warning("refused charger id %s from %s: %s", station_id, remote, reason)
        self.store.refused(remote, path[:200], reason)
        self.net(
            where, f"refused charger id {station_id} from {remote}: {reason}", "problem"
        )

    def _hosts(self) -> list[str]:
        """Where to listen; sets bind_problem when the bench network can't be used."""
        self.bind_problem = None
        if self.host is not None:
            return [self.host]
        try:
            return netsel.bind_hosts(netsel.csms_bind())
        except RootlineError as error:
            # Still opened on this PC, so the screen, the public address and a simulator
            # work; the screen says why chargers on the bench network can't connect.
            self.bind_problem = str(error)
            return [netsel.LOOPBACK]

    @property
    def all_networks(self) -> bool:
        return netsel.ALL_NETWORKS in self.listening

    def listen_line(self) -> str:
        accept_any = self.store.setting("accept_any_id")
        return netsel.listen_line(
            self.listening,
            self.port,
            allow_list=None if accept_any else self.store.setting("allowed_ids"),
            auth="basic" if self.store.setting("require_password") else "none",
        )

    def announce(self) -> None:
        """The listening line, in the CSMS log and the network log."""
        line = self.listen_line()
        LOGGER.info(line)
        self.net("Local", line, "ok")
        if self.all_networks:
            LOGGER.warning(netsel.ALL_NETWORKS_WARNING)
            self.net("Local", netsel.ALL_NETWORKS_WARNING, "problem")
        if self.bind_problem:
            self.net(
                "Local",
                f"Chargers on the bench network can't connect: {self.bind_problem}",
                "problem",
            )

    def rebind(self) -> None:
        """Listen again with the current network settings. Open connections are closed;
        chargers reconnect by themselves."""
        if self._rebind is not None and self._thread.is_alive():
            self._loop.call_soon_threadsafe(self._rebind.set)

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._serve())
        finally:
            self._loop.close()

    async def _listen(self, hosts: list[str]):
        if self.port == 0 and len(hosts) > 1:  # one port for every address
            probe = await websockets.serve(  # reviewed-bind: netsel.csms_bind
                lambda ws: None, hosts[0], 0
            )
            self.port = probe.sockets[0].getsockname()[1]
            probe.close()
            await probe.wait_closed()
        return await websockets.serve(  # reviewed-bind: netsel.csms_bind
            self._on_connect,
            hosts if len(hosts) > 1 else hosts[0],
            self.port,
            subprotocols=list(STATION_CLASSES),
            max_size=MAX_MESSAGE_SIZE,
            ping_interval=PING_INTERVAL_S,
            ping_timeout=PING_TIMEOUT_S,
            open_timeout=OPEN_TIMEOUT_S,
            create_protocol=lambda *args, **kwargs: LoggedProtocol(
                self, *args, **kwargs
            ),
        )

    async def _serve(self) -> None:
        self._stop = asyncio.Event()
        self._rebind = asyncio.Event()
        first = True
        while True:
            hosts = self._hosts()
            try:
                server = await self._listen(hosts)
            except OSError as error:
                if first:
                    self._startup_error = error
                    self._ready.set()
                    return
                # A new adapter that can't be used: back to this PC only, and say why.
                self.bind_problem = f"Can't listen on {', '.join(hosts)}: {error}"
                hosts = [netsel.LOOPBACK]
                server = await self._listen(hosts)
            self.listening = hosts
            self.port = server.sockets[0].getsockname()[1]
            self.announce()
            if first:
                self._ready.set()
                first = False
            stop = asyncio.ensure_future(self._stop.wait())
            rebind = asyncio.ensure_future(self._rebind.wait())
            await asyncio.wait({stop, rebind}, return_when=asyncio.FIRST_COMPLETED)
            for waiter in (stop, rebind):
                waiter.cancel()
            self._rebind.clear()
            server.close()
            await server.wait_closed()
            if self._stop.is_set():
                return

    def net(self, where: str, text: str, level: str = "info") -> None:
        """A line for the network log. It must never break a connection."""
        try:
            self.store.net_event(where, text, level)
        except Exception:
            LOGGER.exception("Could not record a network event")

    def label(self, peer) -> tuple[str, str]:
        """(where, who) for the network log: ("Public", "#3") or ("Local", "ip:port")"""
        if not peer:
            return "Local", "Unknown peer"
        if self.tunnel is not None and peer[0] in _LOOPBACK:
            number = self.tunnel.connection_number(peer[1])
            if number is not None:
                return "Public", f"#{number}"
        return "Local", f"{peer[0]}:{peer[1]}"

    async def _on_connect(self, websocket) -> None:
        remote = websocket.remote_address[0] if websocket.remote_address else "unknown"
        where, who = self.label(websocket.remote_address)
        public = where == "Public"
        if public:
            # The relay doesn't pass on the charger's own address.
            remote = f"the public address ({self.tunnel.relay})"
        elif self.tunnel is not None:
            # Via Cloudflare: from 127.0.0.1, the charger's address in a header
            ip = self.tunnel.cloudflare_client(
                websocket.remote_address, getattr(websocket, "request_headers", None)
            )
            if ip:
                public, where, who = True, "Public", ip
                remote = f"{ip} via the Cloudflare tunnel"
        path = websocket.path
        station_id = station_id_from(path, remote, public)
        named_by_address = bool(station_id) and station_id != station_id_from(
            path, "unknown", public
        )
        protocol = self._protocol(websocket)

        reason = self._refusal(websocket, station_id, protocol) or (
            public_refusal(station_id, self.store.setting("public_ids"))
            if public
            else None
        )
        if reason:
            self.store.refused(remote, path[:200], reason)
            self.net(where, f"{who} refused by the CSMS: {reason}", "problem")
            await websocket.close(1002, "Refused")
            return

        previous = self._live.get(station_id)
        connection = TracedConnection(websocket, station_id, self.store)
        station = STATION_CLASSES[protocol](station_id, connection, self.store)
        self._live[station_id] = station
        if previous is not None:
            self.store.add_note(
                station_id, "A new connection with this ID replaced the open one"
            )
            self._close_later(previous._connection)
        basic = _basic_auth(websocket.request_headers)
        # Only the user name is kept. A password has no place on screen or in a log.
        self.store.connected(
            station_id, VERSIONS[protocol], remote, basic[0] if basic else None
        )
        if self.on_connect_hook is not None:
            self.on_connect_hook(station_id, basic)
        self.net(
            "OCPP", f"{station_id} connected ({who}, OCPP {VERSIONS[protocol]})", "ok"
        )
        if named_by_address:
            self.store.add_note(
                station_id,
                f"No charge point ID in the URL path {path[:100]!r}, so it is named "
                "after its address. Add the ID to the end of the URL on the charger",
                problem=True,
            )
        if not websocket.subprotocol:
            self.store.add_note(
                station_id,
                f"The charger offered no subprotocol, so it is taken as "
                f"{ASSUMED_PROTOCOL}",
            )
        if len(station_id) > MAX_ID_LENGTH:
            self.store.add_note(
                station_id,
                f"Charge point ID is longer than the {MAX_ID_LENGTH} characters "
                "OCPP allows",
                problem=True,
            )
        await self._run_station(station_id, station)

    @staticmethod
    def _protocol(websocket) -> str | None:
        """The agreed subprotocol, the assumed one if none was offered, else None."""
        if websocket.subprotocol:
            return websocket.subprotocol
        if not websocket.request_headers.get("Sec-WebSocket-Protocol"):
            return ASSUMED_PROTOCOL
        return None

    def _refusal(self, websocket, station_id, protocol) -> str | None:
        if protocol is None:
            offered = websocket.request_headers.get("Sec-WebSocket-Protocol")
            return (
                f"Unsupported subprotocol {offered!r} (expected ocpp1.6 or ocpp2.0.1)"
            )
        if not station_id:
            return f"No charge point ID in the URL path {websocket.path[:100]!r}"
        if len(station_id) > HARD_ID_LENGTH or not _VALID_ID.match(station_id):
            return (
                f"Charge point ID must be 1-{HARD_ID_LENGTH} visible ASCII characters"
            )
        if "\\" in station_id:
            return "Charge point ID has a backslash"
        if not self.store.can_accept(station_id):
            return "Too many charge points. Remove some from the list"
        # Every connection is recorded in the Rootline data folder: without one, the
        # charger is refused with the reason, rather than run with no evidence [D6].
        not_recordable = self.store.recording_problem()
        if not_recordable:
            return f"Not recorded, so not accepted: {not_recordable}"
        return None

    def _close_later(self, connection) -> None:
        task = asyncio.ensure_future(connection.close(1000, "Replaced"))
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)

    async def _run_station(self, station_id, station) -> None:
        try:
            await station.start()
        except ConnectionClosed as error:
            reason = _close_reason(error)
        except Exception:
            LOGGER.exception("Connection to %s failed", station_id)
            reason = "CSMS error. See the CSMS log (OCPP.log, Open logs)"
        else:
            reason = "closed"
        self.net(
            "OCPP",
            f"{station_id} disconnected: {reason}",
            "info" if reason.startswith(("code 1000", "closed")) else "problem",
        )
        # A replaced connection ending must not mark its replacement as gone.
        if self._live.get(station_id) is station:
            del self._live[station_id]
            self.store.disconnected(station_id, reason)

    def send_command(self, station_id, action, payload, validate=True) -> dict:
        """Called from the web threads. Blocks until the charge point has answered."""
        future = asyncio.run_coroutine_threadsafe(
            self._send_command(station_id, action, payload, validate), self._loop
        )
        return future.result()

    async def _send_command(self, station_id, action, payload, validate) -> dict:
        station = self._live.get(station_id)
        if station is None:
            return {"outcome": "not_sent", "error": f"{station_id} is not connected"}
        try:
            return await station.send_command(action, payload, validate)
        except ConnectionClosed:
            return {"outcome": "not_sent", "error": "The connection closed"}
