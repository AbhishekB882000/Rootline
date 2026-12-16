"""Mock OCPP 1.6J Central System for the OCPP tests.

* ws:// and wss:// (security profile 0, 1 = Basic auth, 2 = TLS + Basic auth), on one port
* every feature profile: replies to all CP->CSMS messages; ``send()`` makes any CSMS->CP call
* scriptable replies: ``script('BootNotification', [{'status':'Pending','interval':20}, ...])``
* fault injection: ``send_raw()`` (malformed frames), ``drop_socket()``, ``go_offline()``
* an HTTP server for firmware downloads (``/files/<name>``) and diagnostics uploads (``/u/<per-run token>/<name>``)
* network safety [B5-003]: ``host="adapter"`` listens on the bench adapter chosen in the CSMS settings
  (``netsel.csms_bind``) plus 127.0.0.1; ``allowed_ids`` refuses any other charge point ID at the
  handshake; ``tunnel_token`` (Cloudflare tunnel runs) accepts only ``/<token>/ocpp/<id>``

It runs its own asyncio loop in a background thread; the public methods are thread-safe and
block with timeouts measured on the run clock. Every frame goes to the event bus ('ocpp')
and to ``messages`` for the judges."""
from __future__ import annotations

import asyncio
import base64
import collections
import datetime as dt
import http.server
import itertools
import json
import logging
import secrets
import socket
import ssl
import threading
import urllib.parse
import uuid
from http import HTTPStatus
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from ..core.errors import LinkError
from ..util import safe_name
from . import certs

log = logging.getLogger(__name__)

CALL, CALLRESULT, CALLERROR = 2, 3, 4


def iso(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


#: Largest diagnostics/firmware upload accepted from a charger [B5-002].
MAX_UPLOAD_BYTES = 64 * 1024 * 1024
_CHUNK = 1024 * 1024


def upload_name(request_path: str, token: str) -> str | None:
    """The safe file name for an upload to ``/u/<token>/<name>``, or None if the path is not
    under this run's token. The name is URL-decoded, ``\\`` is treated as ``/``, only the last
    part is kept and it is cleaned with ``safe_name``: ``..\\..\\x.bat`` and ``C:\\Users\\..\\pwn.txt``
    both end up as a plain name inside the uploads folder."""
    path = urllib.parse.unquote(urllib.parse.urlsplit(request_path).path)
    prefix = f"/u/{token}/"
    if not token or not path.startswith(prefix):
        return None
    raw = path[len(prefix):].replace("\\", "/")
    base = PurePosixPath(raw).name if raw.strip("/") else ""
    return safe_name(base) if base.strip("._") else "diagnostics.bin"


def save_upload(upload_dir: Path, name: str, stream: Any, length: int) -> Path:
    """Write exactly ``length`` bytes from ``stream`` to a NEW file in ``upload_dir`` (``name``,
    ``name_2``, ...; never overwrites), in 1 MiB chunks. Raises ValueError if the name would
    leave ``upload_dir``."""
    root = Path(upload_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    stem, suffix = Path(name).stem, Path(name).suffix
    n = 1
    while True:
        target = (root / (name if n == 1 else f"{stem}_{n}{suffix}")).resolve()
        if target.parent != root:
            raise ValueError(f"upload name escapes the uploads folder: {name!r}")
        try:
            f = open(target, "xb")
        except FileExistsError:
            n += 1
            continue
        break
    left = length
    try:
        with f:
            while left > 0:
                chunk = stream.read(min(_CHUNK, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
    except OSError:
        target.unlink(missing_ok=True)
        raise
    return target


def charge_point_id(request_path: str) -> str:
    """The charge point ID: the last segment of the WebSocket path (``/ocpp/<id>``)."""
    return urllib.parse.unquote(urllib.parse.urlsplit(request_path).path).rstrip("/").split("/")[-1]


def handshake_refusal(request_path: str, allowed_ids: set[str] | None, tunnel_token: str = "") -> str | None:
    """Why a WebSocket handshake is refused (answered 404, nothing recorded), or None [B5-003].

    ``tunnel_token``: only ``/<token>/ocpp/<id>`` is accepted (the public URL given to the charger
    carries it, so a tunnel URL without it is refused). ``allowed_ids``: None = not checked (code
    that drives MockCsms directly); an empty set refuses every ID."""
    path = urllib.parse.urlsplit(request_path).path
    if tunnel_token and not path.startswith(f"/{tunnel_token}/"):
        return "the path does not carry this run's tunnel token"
    cp_id = charge_point_id(request_path)
    if allowed_ids is None:
        return None
    if not allowed_ids:
        return (f"{cp_id!r}: no charger ID is known for this run yet. Set cfg.dut_serial or "
                "cfg.ocpp_cpid, or read the charger's identity first (net.identify)")
    if cp_id not in allowed_ids:
        return f"{cp_id!r} is not the charger under test ({', '.join(sorted(allowed_ids))})"
    return None


def local_ip() -> str:
    """This PC's LAN address (a UDP 'connect' sends nothing)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


class MockCsms:
    def __init__(self, clock: Any, bus: Any = None, workdir: Path | None = None, host: str = "127.0.0.1",
                 port: int = 9000, http_port: int = 9080, public_host: str = "") -> None:
        self.clock = clock
        self.bus = bus
        # The run folder: charger uploads go to {run}\\uploads. None (no run): uploads are refused.
        self.workdir = Path(workdir) if workdir else None
        # "adapter": resolved by netsel.csms_bind when the server starts (the bench adapter chosen
        # in the settings, e.g. this PC's hotspot), so it is never 0.0.0.0 unless the user allows it.
        self.host = host
        self.net_mode = ""            # "sim": the charger arrives through the tunnel on 127.0.0.1
        self.bound: list[str] = []    # the addresses actually listened on
        # The charger(s) under test; None = not checked (code that drives MockCsms directly).
        self.allowed_ids: set[str] | None = None
        # Tunnel runs: the random path segment the public URL carries; memory only, never saved.
        self.tunnel_token = ""
        self.port = int(port)
        self.http_port = int(http_port)
        self.public_host = public_host or ("127.0.0.1" if host in ("127.0.0.1", "localhost") else local_ip())
        self.scheme = "ws"
        # the URL given to the charger when it reaches this server from outside the LAN (TC_02
        # net_mode sim: a tunnel or port forward); empty = scheme://public_host:port/ocpp
        self.advertised_url = ""
        self.profile = 0
        self.password = ""
        self.cert_kind = "test_ca"
        self.cert_paths: dict[str, Path] = {}
        self.messages: list[dict[str, Any]] = []
        self._seq = itertools.count(1)
        self._cond = threading.Condition()
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, name="csms-loop", daemon=True)
        self._thread.start()
        self._server: Any = None
        self._conn: Any = None
        self.cp_id = ""
        self._pending: dict[str, asyncio.Future[Any]] = {}
        self.scripts: dict[str, collections.deque[Any]] = {}
        self.sticky: dict[str, Any] = {}
        self.offline_until: float | None = None
        self.offline = False
        self.connects: list[float] = []
        self.disconnects: list[float] = []
        self.auth_failures: list[float] = []
        self.refused: list[float] = []
        #: the last handshake refused by handshake_refusal: {cp, from, reason, t} (what the run reports)
        self.last_refusal: dict[str, Any] | None = None
        self.files: dict[str, Path] = {}
        self.uploads: list[dict[str, Any]] = []
        # Uploads are accepted only under /u/<token>/ [B5-002]; new per CSMS (per run).
        self.upload_token = secrets.token_urlsafe(16)
        self.tx_ids = itertools.count(1001)
        self.transactions: dict[int, dict[str, Any]] = {}
        self.heartbeat_interval = 30
        self.on_call: Callable[[dict[str, Any]], None] | None = None
        self._http: http.server.ThreadingHTTPServer | None = None
        self.running = False

    # ------------------------------------------------------------------ loop plumbing
    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def _call(self, coro: Any, timeout: float = 15.0) -> Any:
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout)

    def _publish(self, msg: dict[str, Any]) -> None:
        if self.bus is not None:
            self.bus.publish("ocpp", msg)

    def _record(self, direction: str, frame: Any, raw: str, action: str = "") -> dict[str, Any]:
        msg: dict[str, Any] = {"seq": next(self._seq), "t": self.clock.now(), "wall": self.clock.wall(),
                               "dir": direction, "raw": raw, "type": None, "uid": None, "action": action,
                               "payload": None}
        if isinstance(frame, list) and frame:
            msg["type"] = frame[0]
            msg["uid"] = frame[1] if len(frame) > 1 else None
            if frame[0] == CALL and len(frame) >= 4:
                msg["action"], msg["payload"] = frame[2], frame[3]
            elif frame[0] == CALLRESULT and len(frame) >= 3:
                msg["payload"] = frame[2]
            elif frame[0] == CALLERROR and len(frame) >= 4:
                msg["payload"] = {"errorCode": frame[2], "errorDescription": frame[3]}
        with self._cond:
            self.messages.append(msg)
            if len(self.messages) > 100000:
                del self.messages[:20000]
            self._cond.notify_all()
        self._publish({k: msg[k] for k in ("seq", "t", "dir", "type", "action", "payload", "raw")})
        return msg

    # ------------------------------------------------------------------ server lifecycle
    @property
    def url(self) -> str:
        if self.advertised_url:
            return self.advertised_url
        return f"{self.scheme}://{self.public_host}:{self.port}/ocpp"

    def http_url(self, name: str) -> str:
        return f"http://{self.public_host}:{self.http_port}/files/{name}"

    @property
    def upload_url(self) -> str:
        return f"http://{self.public_host}:{self.http_port}/u/{self.upload_token}/"

    @property
    def connected(self) -> bool:
        return self._conn is not None

    def start(self, scheme: str = "ws", profile: int = 0, password: str = "", cert: str = "test_ca") -> str:
        self.stop_server()
        self.scheme = "wss" if str(scheme).lower() == "wss" or int(profile) >= 2 else "ws"
        self.profile = int(profile)
        self.password = str(password or "")
        self.cert_kind = cert or "test_ca"
        ctx = None
        if self.scheme == "wss":
            self.cert_paths = certs.ensure(self.cert_kind, self.public_host)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(str(self.cert_paths["cert"]), str(self.cert_paths["key"]))
        self.bound = self.bind_hosts()
        self._call(self._start(ctx))
        self._start_http()
        self.running = True
        log.info(self.listen_line())
        self._publish({"event": "listening", "text": self.listen_line()})
        return self.url

    def allow(self, *ids: Any) -> None:
        """Add the charger under test's ID(s) (serial, charge point ID) to the allow-list."""
        found = {str(i).strip() for i in ids if i is not None and str(i).strip()}
        if found:
            self.allowed_ids = (self.allowed_ids or set()) | found

    def bind_hosts(self) -> list[str]:
        """The addresses to listen on; ``adapter`` goes through netsel.csms_bind [B5-003].
        Raises rootline_common's ConfigError (with the fix) when no bench adapter is usable."""
        if self.host != "adapter":
            return [self.host]
        from rootline_common import netsel
        return netsel.bind_hosts(netsel.csms_bind(self.net_mode or None, preferred_ip=self.public_host))

    async def _start(self, ctx: ssl.SSLContext | None) -> None:
        from websockets.asyncio.server import serve
        self._server = await serve(self._handler, self.bound, self.port, ssl=ctx, subprotocols=["ocpp1.6"],  # reviewed-bind: netsel.csms_bind
                                   process_request=self._process_request, ping_interval=None,
                                   max_size=2 ** 22)

    def listen_line(self) -> str:
        """``CSMS listening on ws://<addr>:<port> (http uploads <addr>:<port>); allow-list=[..]; auth=..``"""
        from rootline_common import netsel
        hosts = self.bound or [self.host]
        return netsel.listen_line(hosts, self.port, http=(hosts[-1], self.http_port),
                                  allow_list=None if self.allowed_ids is None else sorted(self.allowed_ids),
                                  auth="basic" if self.profile >= 1 and self.password else "none")

    def stop_server(self) -> None:
        if self._server is None:
            return
        try:
            self._call(self._stop(), timeout=10)
        except Exception:
            log.exception("stopping the CSMS server")
        self._server = None
        self.running = False

    async def _stop(self) -> None:
        if self._conn is not None:
            try:
                self._conn.transport.abort()
            except Exception:
                log.debug("closing is best effort: the device or handle may already be gone", exc_info=True)  # reviewed
        self._server.close()
        try:
            await asyncio.wait_for(self._server.wait_closed(), 5)
        except asyncio.TimeoutError:
            pass

    def close(self) -> None:
        self.stop_server()
        if self._http is not None:
            try:
                self._http.shutdown()
                self._http.server_close()
            except Exception:
                log.debug("closing is best effort: the device or handle may already be gone", exc_info=True)  # reviewed
            self._http = None
        try:
            self._loop.call_soon_threadsafe(self._loop.stop)
        except RuntimeError:
            pass

    def restart(self, scheme: str | None = None, profile: int | None = None, password: str | None = None,
                cert: str | None = None) -> str:
        return self.start(scheme or self.scheme, self.profile if profile is None else profile,
                          self.password if password is None else password, cert or self.cert_kind)

    def ca_pem(self, kind: str = "test_ca") -> bytes:
        return certs.ensure(kind, self.public_host)["ca"].read_bytes()

    # ------------------------------------------------------------------ connection handling
    def _process_request(self, connection: Any, request: Any) -> Any:
        if self.offline:
            self.refused.append(self.clock.now())
            return connection.respond(HTTPStatus.SERVICE_UNAVAILABLE, "CSMS offline (test)\n")
        cp_id = charge_point_id(request.path)
        refused = handshake_refusal(request.path, self.allowed_ids, self.tunnel_token)
        if refused:
            remote = (connection.remote_address or ("?",))[0]
            log.warning("refused charger id %s from %s: %s", cp_id, remote, refused)
            self.refused.append(self.clock.now())
            self.last_refusal = {"cp": cp_id, "from": remote, "reason": refused, "t": self.clock.now()}
            self._publish({"event": "refused", **self.last_refusal})
            return connection.respond(HTTPStatus.NOT_FOUND, "Not found\n")
        if self.profile >= 1 and self.password:
            header = request.headers.get("Authorization", "")
            ok = False
            if header.startswith("Basic "):
                try:
                    user, _, pw = base64.b64decode(header[6:]).decode("utf-8", "replace").partition(":")
                    # Firmware D-65: an AuthorizationKey of 32-40 hex characters is sent as its bytes
                    accepted = {self.password}
                    try:
                        if len(self.password) in range(32, 41) and len(self.password) % 2 == 0:
                            accepted.add(bytes.fromhex(self.password).decode("utf-8", "replace"))
                    except ValueError:
                        pass
                    ok = pw in accepted and user == cp_id
                except Exception:
                    ok = False
            if not ok:
                self.auth_failures.append(self.clock.now())
                self._publish({"event": "auth_failed", "cp": cp_id, "t": self.clock.now()})
                return connection.respond(HTTPStatus.UNAUTHORIZED, "Unauthorized\n")
        return None

    async def _handler(self, connection: Any) -> None:
        if self._conn is not None:          # one charger at a time: the newest wins
            try:
                self._conn.transport.abort()
            except Exception:
                log.debug("replacing the old connection: it may already be gone", exc_info=True)  # reviewed
        self._conn = connection
        self.cp_id = charge_point_id(connection.request.path)
        t = self.clock.now()
        self.connects.append(t)
        self._publish({"event": "connected", "cp": self.cp_id, "t": t, "scheme": self.scheme})
        try:
            async for raw in connection:
                await self._on_frame(connection, raw if isinstance(raw, str) else raw.decode("utf-8", "replace"))
        except Exception as exc:          # ConnectionClosed and anything else
            log.debug("CSMS connection ended: %s", exc)
        finally:
            if self._conn is connection:
                self._conn = None
            self.disconnects.append(self.clock.now())
            self._publish({"event": "disconnected", "cp": self.cp_id, "t": self.clock.now()})
            for fut in list(self._pending.values()):
                if not fut.done():
                    fut.set_exception(LinkError("charger disconnected"))
            self._pending.clear()

    async def _send_text(self, connection: Any, text: str) -> None:
        await connection.send(text)

    async def _on_frame(self, connection: Any, raw: str) -> None:
        try:
            frame = json.loads(raw)
        except ValueError:
            self._record("in", None, raw)
            return
        if not isinstance(frame, list) or len(frame) < 3 or frame[0] not in (CALL, CALLRESULT, CALLERROR):
            self._record("in", frame, raw)
            return
        kind, uid = frame[0], str(frame[1])
        if kind == CALL:
            action = str(frame[2]) if len(frame) > 2 else ""
            payload = frame[3] if len(frame) > 3 and isinstance(frame[3], dict) else {}
            msg = self._record("in", frame, raw, action)
            reply_payload, error = self._reply_for(action, payload)
            if error:
                out = [CALLERROR, uid, error[0], error[1], {}]
            else:
                out = [CALLRESULT, uid, reply_payload]
                if action == "StartTransaction":
                    msg["result"] = reply_payload
            text = json.dumps(out)
            self._record("out", out, text, action)
            await self._send_text(connection, text)
            if self.on_call is not None:
                try:
                    self.on_call(msg)
                except Exception:
                    log.exception("on_call hook")
            return
        pending_action = ""
        fut = self._pending.pop(uid, None)
        msg = self._record("in", frame, raw)
        if fut is not None:
            pending_action = getattr(fut, "action", "")
            msg["action"] = pending_action
            if not fut.done():
                fut.set_result(msg)

    # ------------------------------------------------------------------ replies to the charger
    def script(self, action: str, responses: Any) -> None:
        """A list = one reply each (then the default again); anything else = the reply from now on."""
        if isinstance(responses, list):
            self.scripts[action] = collections.deque(responses)
        else:
            self.sticky[action] = responses
            self.scripts.pop(action, None)

    def clear_scripts(self) -> None:
        self.scripts.clear()
        self.sticky.clear()

    def _scripted(self, action: str) -> Any:
        q = self.scripts.get(action)
        if q:
            return q.popleft()
        return self.sticky.get(action)

    @staticmethod
    def _status_of(item: Any, default: str = "Accepted") -> tuple[str, dict[str, Any]]:
        if item is None:
            return default, {}
        if isinstance(item, dict):
            extra = {k: v for k, v in item.items() if k != "status"}
            return str(item.get("status", default)), extra
        return str(item), {}

    def _reply_for(self, action: str, payload: dict[str, Any]) -> tuple[dict[str, Any], tuple[str, str] | None]:
        now = iso(self.clock.wall())
        item = self._scripted(action)
        if action == "BootNotification":
            status, extra = self._status_of(item)
            return {"status": status, "currentTime": now,
                    "interval": int(extra.get("interval", self.heartbeat_interval))}, None
        if action == "Heartbeat":
            return {"currentTime": now}, None
        if action == "Authorize":
            status, _ = self._status_of(item)
            return {"idTagInfo": {"status": status}}, None
        if action == "StartTransaction":
            status, _ = self._status_of(item)
            tx = next(self.tx_ids)
            self.transactions[tx] = {"start": payload, "t": self.clock.now()}
            return {"transactionId": tx, "idTagInfo": {"status": status}}, None
        if action == "StopTransaction":
            tx = payload.get("transactionId")
            if isinstance(tx, int) and tx in self.transactions:
                self.transactions[tx]["stop"] = payload
            return {"idTagInfo": {"status": "Accepted"}}, None
        if action == "DataTransfer":
            status, _ = self._status_of(item)
            return {"status": status}, None
        if action in ("StatusNotification", "MeterValues", "DiagnosticsStatusNotification",
                      "FirmwareStatusNotification"):
            return {}, None
        return {}, ("NotImplemented", f"{action} is not handled by the mock CSMS")

    # ------------------------------------------------------------------ calls to the charger
    def send(self, action: str, payload: dict[str, Any], timeout_s: float = 30.0) -> dict[str, Any]:
        """A CSMS->CP call. Returns the CallResult payload, or {'_callerror': code, ...}."""
        conn = self._conn
        if conn is None:
            raise LinkError("the charger is not connected to the mock CSMS")
        uid = str(uuid.uuid4())
        frame = [CALL, uid, action, payload]
        text = json.dumps(frame)

        async def go() -> Any:
            fut = self._loop.create_future()
            fut.action = action          # type: ignore[attr-defined]
            self._pending[uid] = fut
            self._record("out", frame, text, action)
            await self._send_text(conn, text)
            return await fut

        try:
            msg = self._call(go(), timeout=self.clock.real(timeout_s) + 2.0)
        except TimeoutError:
            self._pending.pop(uid, None)
            raise LinkError(f"no reply to {action} within {timeout_s:g} s") from None
        except LinkError:
            raise
        except Exception as exc:
            raise LinkError(f"{action}: {exc}") from None
        if msg.get("type") == CALLERROR:
            p = msg.get("payload") or {}
            return {"_callerror": p.get("errorCode"), "description": p.get("errorDescription")}
        result = msg.get("payload") or {}
        if action == "ChangeConfiguration" and payload.get("key") == "HeartbeatInterval" \
                and result.get("status") == "Accepted":
            try:                                   # a consistent CSMS boots the charger with the same interval
                self.heartbeat_interval = max(1, int(float(payload.get("value"))))
            except (TypeError, ValueError):
                pass
        return result

    def send_raw(self, text: str, wait_s: float = 10.0) -> dict[str, Any] | None:
        """A raw (possibly malformed) frame. Returns the charger's reply message, if any."""
        conn = self._conn
        if conn is None:
            raise LinkError("the charger is not connected to the mock CSMS")
        start = self.last_seq()
        self._record("out", None, text, "raw")
        self._call(self._send_text(conn, text), timeout=10)
        return self.wait(lambda m: m["dir"] == "in" and m["type"] in (CALLRESULT, CALLERROR), wait_s, since=start)

    # ------------------------------------------------------------------ fault injection
    def drop_socket(self) -> None:
        conn = self._conn
        if conn is None:
            return
        self._loop.call_soon_threadsafe(conn.transport.abort)

    def go_offline(self, seconds: float | None = None) -> None:
        self.offline = True
        self.offline_until = None if seconds is None else self.clock.now() + float(seconds)
        self.drop_socket()
        self._publish({"event": "offline", "t": self.clock.now(), "seconds": seconds})

    def go_online(self) -> None:
        self.offline = False
        self.offline_until = None
        self._publish({"event": "online", "t": self.clock.now()})

    def tick(self) -> None:
        if self.offline and self.offline_until is not None and self.clock.now() >= self.offline_until:
            self.go_online()

    # ------------------------------------------------------------------ queries
    def last_seq(self) -> int:
        with self._cond:
            return self.messages[-1]["seq"] if self.messages else 0

    def wait(self, predicate: Callable[[dict[str, Any]], bool], timeout_s: float, since: int = 0,
             stop: threading.Event | None = None) -> dict[str, Any] | None:
        end = self.clock.now() + timeout_s
        while True:
            self.tick()
            with self._cond:
                for m in self.messages:
                    if m["seq"] > since and predicate(m):
                        return m
                left = end - self.clock.now()
                if left <= 0 or (stop is not None and stop.is_set()):
                    return None
                self._cond.wait(min(max(self.clock.real(left), 0.0005), 0.05))

    def calls(self, action: str | None = None, since: int = 0, direction: str = "in") -> list[dict[str, Any]]:
        with self._cond:
            return [m for m in self.messages if m["seq"] > since and m["dir"] == direction and m["type"] == CALL
                    and (action is None or m["action"] == action)]

    def wait_connected(self, timeout_s: float, after: float | None = None, stop: threading.Event | None = None) -> float | None:
        """Virtual time of the first connection after ``after`` (default: now)."""
        after = self.clock.now() if after is None else after
        end = self.clock.now() + timeout_s
        while self.clock.now() < end:
            self.tick()
            for t in list(self.connects):
                if t >= after:
                    return t
            if stop is not None and stop.is_set():
                return None
            self.clock.sleep(0.5)
        return None

    # ------------------------------------------------------------------ HTTP: firmware + diagnostics
    def serve_file(self, path: Path) -> str:
        name = Path(path).name
        self.files[name] = Path(path)
        self._start_http()
        return self.http_url(name)

    def _start_http(self) -> None:
        if self._http is not None:
            return
        csms = self
        upload_dir = self.workdir / "uploads" if self.workdir is not None else None

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:     # quiet
                log.debug("http: " + fmt, *args)

            def do_GET(self) -> None:          # noqa: N802
                name = self.path.split("/files/", 1)[-1]
                p = csms.files.get(name)
                if p is None or not p.exists():
                    self.send_error(404)
                    return
                data = p.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                csms._publish({"event": "http_get", "file": name, "bytes": len(data)})

            def _upload(self) -> None:
                # Only /u/<per-run token>/<name> is accepted: the token is in the URL this CSMS
                # gives the charger (upload_url), so other hosts on the LAN can't write here [B5-002].
                name = upload_name(self.path, csms.upload_token)
                if name is None:
                    self.send_error(404)
                    return
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = -1
                if length <= 0 or length > MAX_UPLOAD_BYTES:
                    self.send_error(413)
                    return
                if upload_dir is None:
                    log.error("CSMS upload %s refused: no run folder (uploads are kept only in a run)", name)
                    self.send_error(503)
                    return
                try:
                    target = save_upload(upload_dir, name, self.rfile, length)
                except ValueError:
                    self.send_error(400)
                    return
                except OSError as exc:
                    log.error("CSMS upload %s: %s", name, exc)
                    self.send_error(500)
                    return
                csms.uploads.append({"name": target.name, "bytes": length, "t": csms.clock.now(), "path": str(target)})
                csms._publish({"event": "http_upload", "file": target.name, "bytes": length})
                self.send_response(200)
                self.end_headers()

            do_PUT = _upload                   # noqa: N815
            do_POST = _upload                  # noqa: N815

        # Same address as the WebSocket server: the bench adapter, never 0.0.0.0 unless the
        # user allowed all networks [B5-003]. ("adapter" with loopback first: the adapter is last.)
        host = (self.bound or self.bind_hosts())[-1]
        try:
            self._http = http.server.ThreadingHTTPServer((host, self.http_port), Handler)  # reviewed-bind: netsel.csms_bind
        except OSError as exc:
            log.error("CSMS HTTP server: %s", exc)
            return
        threading.Thread(target=self._http.serve_forever, name="csms-http", daemon=True).start()
