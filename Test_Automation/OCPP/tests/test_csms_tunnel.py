"""The public address (csms/tunnel.py) against a fake bore relay on this PC.

Nothing here reaches the internet: the relay is a small asyncio server that speaks the
same protocol as bore.pub.
"""

import asyncio
import json
import uuid

import pytest
import websockets
from websockets.exceptions import ConnectionClosed

from csms.server import CsmsServer, describe_request, public_refusal
from csms.state import Store
from csms.tunnel import PublicTunnel, first_bytes_problem

LOCALHOST = "127.0.0.1"


async def _send(writer, message):
    writer.write(json.dumps(message).encode() + b"\0")
    await writer.drain()


async def _receive(reader):
    return json.loads((await reader.readuntil(b"\0"))[:-1])


async def _pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
        writer.write_eof()
    except (ConnectionError, OSError):
        pass


class FakeRelay:
    """Enough of a bore server: Hello, Heartbeat, Connection and Accept."""

    def __init__(self, taken_ports=()):
        self.taken_ports = set(taken_ports)
        self.requested = []  # every port asked for in a Hello
        self.heartbeats = True
        self._waiting = {}  # connection id -> (reader, writer) of the public side
        self._controls = []
        self._listeners = []
        self._tasks = set()
        self.server = None

    @property
    def port(self):
        return self.server.sockets[0].getsockname()[1]

    async def start(self):
        self.server = await asyncio.start_server(self._on_control, LOCALHOST, 0)

    async def close(self):
        self.drop_controls()
        for listener in self._listeners:
            listener.close()
        self.server.close()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def drop_controls(self):
        for writer in self._controls:
            writer.close()
        self._controls.clear()

    async def _on_control(self, reader, writer):
        task = asyncio.current_task()
        self._tasks.add(task)
        try:
            await self._handle(reader, writer)
        except (ConnectionError, OSError, asyncio.IncompleteReadError):
            pass
        finally:
            self._tasks.discard(task)

    async def _handle(self, reader, writer):
        message = await _receive(reader)
        if "Accept" in message:
            public_reader, public_writer = self._waiting.pop(message["Accept"])
            await asyncio.gather(
                _pipe(reader, public_writer), _pipe(public_reader, writer)
            )
            return
        wanted = message["Hello"]
        self.requested.append(wanted)
        if wanted in self.taken_ports:
            await _send(writer, {"Error": "port already in use"})
            writer.close()
            return

        async def on_public(public_reader, public_writer):
            connection_id = str(uuid.uuid4())
            self._waiting[connection_id] = (public_reader, public_writer)
            await _send(writer, {"Connection": connection_id})

        listener = await asyncio.start_server(on_public, LOCALHOST, wanted)
        self._listeners.append(listener)
        await _send(writer, {"Hello": listener.sockets[0].getsockname()[1]})
        self._controls.append(writer)
        try:
            while not writer.is_closing():
                if self.heartbeats:
                    await _send(writer, "Heartbeat")
                await asyncio.sleep(0.05)
        except (ConnectionError, OSError):
            pass
        finally:
            listener.close()


@pytest.fixture
async def relay():
    fake = FakeRelay()
    await fake.start()
    yield fake
    await fake.close()


@pytest.fixture
async def echo():
    """Stands in for the CSMS: answers 'echo:<data>' and records who connected."""
    peers = []

    async def on_connect(reader, writer):
        peers.append(writer.get_extra_info("peername")[1])
        data = await reader.read(1024)
        writer.write(b"echo:" + data)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(on_connect, LOCALHOST, 0)
    server.peers = peers
    yield server
    server.close()


def _tunnel(local_port, relay, **kwargs):
    kwargs.setdefault("retry_delays", (0.1,))
    return PublicTunnel(local_port, relay=LOCALHOST, control_port=relay.port, **kwargs)


async def _wait_for(check, timeout=5.0):
    for _ in range(int(timeout / 0.02)):
        if check():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("timed out")


async def test_a_connection_to_the_public_port_reaches_the_csms(relay, echo):
    given = []
    tunnel = _tunnel(echo.sockets[0].getsockname()[1], relay, on_port=given.append)
    tunnel.start()
    try:
        await _wait_for(lambda: tunnel.status()["state"] == "on")
        port = tunnel.status()["port"]
        assert given == [port]

        reader, writer = await asyncio.open_connection(LOCALHOST, port)
        writer.write(b"ping")
        assert await asyncio.wait_for(reader.read(1024), 5) == b"echo:ping"
        assert tunnel.is_tunneled(echo.peers[0])
        writer.close()

        await _wait_for(lambda: tunnel.status()["connections"] == 0)
        assert tunnel.status()["total_connections"] == 1
        assert not tunnel.is_tunneled(echo.peers[0])
    finally:
        tunnel.stop()
    assert tunnel.status()["state"] == "off"


async def test_a_taken_port_gives_a_new_one_with_a_note(relay, echo):
    relay.taken_ports.add(41234)
    tunnel = _tunnel(echo.sockets[0].getsockname()[1], relay)
    tunnel.start(41234)
    try:
        await _wait_for(lambda: tunnel.status()["state"] == "on")
        status = tunnel.status()
        assert status["port"] != 41234
        assert "41234" in status["note"]
        assert relay.requested == [41234, 0]
    finally:
        tunnel.stop()


async def test_it_reconnects_and_asks_for_the_same_port(relay, echo):
    tunnel = _tunnel(echo.sockets[0].getsockname()[1], relay)
    tunnel.start()
    try:
        await _wait_for(lambda: tunnel.status()["state"] == "on")
        port = tunnel.status()["port"]
        relay.drop_controls()
        await _wait_for(lambda: len(relay.requested) == 2)
        assert relay.requested == [0, port]
        await _wait_for(lambda: tunnel.status()["state"] == "on")
        assert tunnel.status()["port"] == port
    finally:
        tunnel.stop()


async def test_a_silent_relay_counts_as_gone(relay, echo):
    tunnel = _tunnel(echo.sockets[0].getsockname()[1], relay, silence_timeout=0.3)
    tunnel.start()
    try:
        await _wait_for(lambda: tunnel.status()["state"] == "on")
        relay.heartbeats = False
        await _wait_for(lambda: len(relay.requested) == 2)
    finally:
        tunnel.stop()


async def test_no_relay_is_reported_and_retried(echo):
    tunnel = PublicTunnel(
        echo.sockets[0].getsockname()[1],
        relay=LOCALHOST,
        control_port=1,  # nothing listens there
        retry_delays=(0.1,),
    )
    tunnel.start()
    try:
        await _wait_for(lambda: tunnel.status()["state"] == "retrying")
        assert "Retrying" in tunnel.status()["error"]
    finally:
        tunnel.stop()


def test_public_refusal():
    assert public_refusal("CP001", []) is None
    assert public_refusal("CP001", ["CP001", "CP002"]) is None
    assert "CP009" in public_refusal("CP009", ["CP001"])
    assert public_refusal(None, ["CP001"]) is not None


def test_public_settings_are_checked(tmp_path):
    store = Store(tmp_path / "state")
    assert store.setting("public_enabled") is False
    assert store.update_settings({"public_port": 0}) == []
    assert store.update_settings({"public_port": 41234}) == []
    assert store.update_settings({"public_port": 80}) == ["public_port"]
    assert store.update_settings({"public_ids": ["CP001"]}) == []
    assert store.update_settings({"public_ids": ["has space"]}) == ["public_ids"]
    assert store.update_settings({"public_ids": "CP001"}) == ["public_ids"]
    assert store.update_settings({"public_enabled": "yes"}) == ["public_enabled"]
    assert Store(tmp_path / "state").setting("public_port") == 41234


async def test_a_charger_through_the_public_address(relay, tmp_path):
    """The whole path: charger -> relay -> tunnel -> CSMS, with the ID check."""
    store = Store(tmp_path / "state")
    store.update_settings({"public_ids": ["CP001"], "accept_any_id": True})
    server = CsmsServer(store, host=LOCALHOST, port=0)
    server.start()
    tunnel = _tunnel(server.port, relay)
    server.tunnel = tunnel
    tunnel.start()
    try:
        await _wait_for(lambda: tunnel.status()["state"] == "on")
        public = f"ws://{LOCALHOST}:{tunnel.status()['port']}"

        async with websockets.connect(f"{public}/CP001", subprotocols=["ocpp1.6"]):
            await _wait_for(lambda: (store.station("CP001") or {}).get("connected"))
            assert "public address" in store.station("CP001")["remote"]

        async with websockets.connect(
            f"{public}/CP999", subprotocols=["ocpp1.6"]
        ) as refused:
            with pytest.raises(ConnectionClosed):
                await asyncio.wait_for(refused.recv(), 5)
        reasons = [r["reason"] for r in store.overview()["refused"]]
        assert any("CP999" in reason for reason in reasons)

        # On this PC's own network the list doesn't apply.
        async with websockets.connect(
            f"ws://{LOCALHOST}:{server.port}/CP999", subprotocols=["ocpp1.6"]
        ):
            await _wait_for(lambda: (store.station("CP999") or {}).get("connected"))
    finally:
        tunnel.stop()
        server.stop()


# Network log


def _texts(store, level=None):
    return [
        f"{e['where']}: {e['text']}"
        for e in store.net_events()
        if level is None or e["level"] == level
    ]


def _any(texts, *parts):
    return any(all(part in text for part in parts) for text in texts)


def test_first_bytes_are_classified():
    assert first_bytes_problem(b"GET /CP001 HTTP/1.1\r\n") is None
    assert "wss://" in first_bytes_problem(b"\x16\x03\x01\x02\x00\x01")
    assert "scanner" in first_bytes_problem(b"SSH-2.0-OpenSSH\r\n")


def test_describe_request_keeps_secrets_out():
    headers = {
        "Upgrade": "websocket",
        "Sec-WebSocket-Protocol": "ocpp1.6",
        "Authorization": "Basic Q1AwMDE6c2VjcmV0",
        "Host": "bore.pub:51509",
    }
    text = describe_request(headers)
    assert "subprotocols ocpp1.6" in text and "Host bore.pub:51509" in text
    assert "Authorization header" in text and "Q1Aw" not in text
    assert "no WebSocket upgrade" in describe_request({})
    assert "no subprotocol offered" in describe_request({"Upgrade": "websocket"})


def test_network_events_are_kept_and_written(tmp_path, caplog):
    caplog.set_level("INFO", logger="csms.network")
    store = Store(tmp_path / "state")
    store.net_event("Relay", "Open", "ok")
    store.net_event("Public", "#1 failed", "problem")
    store.net_event("Local", "odd level", "loud")
    events = store.net_events()
    assert [e["level"] for e in events] == ["ok", "problem", "info"]
    assert [e["text"] for e in store.net_events(since=events[1]["seq"])] == [
        "odd level"
    ]
    store.clear_net_events()
    assert store.net_events() == []
    # No charger is connected, so no session: the CSMS log has every event.
    logged = [(r.levelname, r.getMessage()) for r in caplog.records]
    assert ("WARNING", "Public #1 failed") in logged
    assert ("INFO", "Relay Open") in logged


async def _csms_with_tunnel(relay, tmp_path, **kwargs):
    store = Store(tmp_path / "state")
    store.update_settings({"public_ids": ["CP001"], "accept_any_id": True})
    server = CsmsServer(store, host=LOCALHOST, port=0)
    server.start()
    tunnel = _tunnel(server.port, relay, on_event=store.net_event, **kwargs)
    server.tunnel = tunnel
    tunnel.start()
    await _wait_for(lambda: tunnel.status()["state"] == "on")
    return store, server, tunnel


async def test_the_log_follows_a_charger_through_the_public_address(relay, tmp_path):
    store, server, tunnel = await _csms_with_tunnel(relay, tmp_path)
    try:
        port = tunnel.status()["port"]
        assert _any(_texts(store, "ok"), "Relay:", f"gave port {port}")
        async with websockets.connect(
            f"ws://{LOCALHOST}:{port}/CP001", subprotocols=["ocpp1.6"]
        ):
            await _wait_for(lambda: _any(_texts(store), "CP001 connected"))
        await _wait_for(lambda: _any(_texts(store), "#1 closed after"))
        # The relay and the CSMS log the close on their own threads: either comes first.
        await _wait_for(lambda: _any(_texts(store), "OCPP: CP001 disconnected"))
        texts = _texts(store)
        assert _any(texts, "Public: #1 A connection arrived")
        assert _any(texts, "Public: #1 asked for '/CP001'", "subprotocols ocpp1.6")
        assert _any(texts, "Public: #1 got 101", "ocpp1.6")
        assert _any(texts, "OCPP: CP001 connected (#1, OCPP 1.6)")
        assert _any(texts, "OCPP: CP001 disconnected")

        # A charger set to wss:// sends a TLS handshake instead of HTTP.
        reader, writer = await asyncio.open_connection(LOCALHOST, port)
        writer.write(b"\x16\x03\x01\x00\x05hello")
        await writer.drain()
        await _wait_for(lambda: _any(_texts(store, "problem"), "#2", "wss://"))
        writer.close()

        # An ID that isn't allowed is refused, and the log says why.
        async with websockets.connect(
            f"ws://{LOCALHOST}:{port}/CP999", subprotocols=["ocpp1.6"]
        ) as refused:
            with pytest.raises(ConnectionClosed):
                await asyncio.wait_for(refused.recv(), 5)
        assert _any(_texts(store, "problem"), "#3 refused by the CSMS", "CP999")
    finally:
        tunnel.stop()
        server.stop()
    assert _any(_texts(store), "Public address stopped")


async def test_the_self_test_goes_out_and_back(relay, tmp_path):
    store, server, tunnel = await _csms_with_tunnel(relay, tmp_path)
    try:
        result = await asyncio.to_thread(tunnel.self_test, 5)
        assert result["ok"], result
        assert "426" in result["text"]
        await _wait_for(lambda: _any(_texts(store), "got 426"))
        texts = _texts(store)
        assert _any(texts, "Self-test passed")
        assert _any(texts, "asked for '/network-check'", "no WebSocket upgrade")
        assert store.overview()["stations"] == []  # no charge point was created
    finally:
        tunnel.stop()
        server.stop()
    assert not (await asyncio.to_thread(tunnel.self_test))["ok"]


async def test_a_quiet_public_address_says_so(relay, tmp_path):
    store, server, tunnel = await _csms_with_tunnel(relay, tmp_path, idle_report=0.2)
    try:
        await _wait_for(lambda: _any(_texts(store), "nothing has connected"))
    finally:
        tunnel.stop()
        server.stop()


async def test_local_connections_are_logged(tmp_path):
    store = Store(tmp_path / "state")
    store.update_settings({"accept_any_id": True})
    server = CsmsServer(store, host=LOCALHOST, port=0)
    server.start()
    try:
        assert _any(_texts(store, "ok"), "CSMS listening on ws://")
        # Not HTTP at all
        reader, writer = await asyncio.open_connection(LOCALHOST, server.port)
        writer.write(b"\x16\x03\x01\x00\x05hello\r\n\r\n")
        await writer.drain()
        await asyncio.wait_for(reader.read(), 15)
        writer.close()
        await _wait_for(lambda: _any(_texts(store, "problem"), "isn't an HTTP request"))
        # A WebSocket without a subprotocol: taken as OCPP 1.6, like the older CSMS
        async with websockets.connect(f"ws://{LOCALHOST}:{server.port}/CP001") as ws:
            await ws.send(json.dumps([2, "1", "Heartbeat", {}]))
            assert json.loads(await asyncio.wait_for(ws.recv(), 5))[0] == 3
        texts = _texts(store)
        assert _any(texts, "Local: 127.0.0.1:", "no subprotocol offered")
        assert _any(texts, "got 101: WebSocket open. No subprotocol offered")
        # One the CSMS doesn't speak is still refused
        with pytest.raises(ConnectionClosed):
            async with websockets.connect(
                f"ws://{LOCALHOST}:{server.port}/CP002", subprotocols=["ocpp1.5"]
            ) as ws:
                await asyncio.wait_for(ws.recv(), 5)
        texts = _texts(store)
        assert _any(texts, "got 101 but none of its subprotocols is supported")
        assert _any(texts, "refused by the CSMS", "Unsupported subprotocol")
    finally:
        server.stop()


class FakeQuickTunnel:
    """Stands in for rootline_common.quick_tunnel.QuickTunnel: no cloudflared."""

    def __init__(self):
        self.started_on = None
        self.running = False

    dns_ready = True

    def start(self, port, dns_wait_s=None):
        self.started_on = port
        self.running = True
        self.host = "sample-words.trycloudflare.com"
        return self.host

    def alive(self):
        return self.running

    def stop(self):
        self.running = False


async def test_an_unreachable_relay_falls_back_to_cloudflare(echo):
    quick = FakeQuickTunnel()
    events = []
    local_port = echo.sockets[0].getsockname()[1]
    tunnel = PublicTunnel(
        local_port,
        relay=LOCALHOST,
        control_port=1,  # nothing listens there
        retry_delays=(0.05,),
        fallback=lambda: quick,
        on_event=lambda where, text, level: events.append(text),
    )
    tunnel.start()
    try:
        await _wait_for(lambda: tunnel.status()["state"] == "on")
        status = tunnel.status()
        assert status["via"] == "cloudflare"
        assert status["scheme"] == "wss"
        assert status["host"] == "sample-words.trycloudflare.com"
        assert status["port"] == 443
        assert quick.started_on == local_port
        assert any("Cloudflare quick tunnel instead" in text for text in events)
    finally:
        tunnel.stop()
    assert not quick.running
    assert tunnel.status()["via"] == "relay"


async def test_a_dns_failure_falls_back_at_once(echo, monkeypatch):
    import socket

    async def no_dns(*args, **kwargs):
        raise socket.gaierror(11002, "getaddrinfo failed")

    monkeypatch.setattr(asyncio, "open_connection", no_dns)
    quick = FakeQuickTunnel()
    tunnel = PublicTunnel(
        echo.sockets[0].getsockname()[1],
        relay="bore.invalid",
        retry_delays=(5,),  # a retry would time the test out: it must not wait
        fallback=lambda: quick,
    )
    tunnel.start()
    try:
        await _wait_for(lambda: tunnel.status()["state"] == "on", timeout=3)
        assert tunnel.status()["via"] == "cloudflare"
    finally:
        tunnel.stop()


def test_dns_errors_are_described_in_plain_words():
    import socket

    from csms.tunnel import describe

    assert "DNS" in describe(socket.gaierror(11002, "getaddrinfo failed"))
    assert "Errno" not in describe(socket.gaierror(11002, "getaddrinfo failed"))


def test_the_charger_address_comes_from_cloudflare_only_through_its_tunnel():
    tunnel = PublicTunnel(9091)
    headers = {"Cf-Connecting-Ip": "203.0.113.7"}
    assert (
        tunnel.cloudflare_client(("127.0.0.1", 50000), headers) is None
    )  # not on Cloudflare
    tunnel._set(via="cloudflare")
    assert tunnel.cloudflare_client(("127.0.0.1", 50000), headers) == "203.0.113.7"
    # a charger on the LAN can't claim to be public by sending the header itself
    assert tunnel.cloudflare_client(("192.168.1.20", 50000), headers) is None
    assert tunnel.cloudflare_client(("127.0.0.1", 50000), {}) is None


async def test_the_cloudflare_address_waits_for_public_dns(echo):
    quick = FakeQuickTunnel()
    quick.dns_ready = False
    events = []
    tunnel = PublicTunnel(
        echo.sockets[0].getsockname()[1],
        relay=LOCALHOST,
        control_port=1,
        retry_delays=(0.05,),
        fallback=lambda: quick,
        on_event=lambda where, text, level: events.append(text),
    )
    tunnel.start()
    try:
        await _wait_for(lambda: tunnel.status()["state"] == "on")
        assert tunnel.status()["dns_ready"] is False
        assert any("doesn't know the name yet" in text for text in events)
        quick.dns_ready = True
        await _wait_for(lambda: tunnel.status()["dns_ready"], timeout=3)
        assert any(text.startswith("Ready: public DNS now knows") for text in events)
    finally:
        tunnel.stop()


def test_the_https_self_test_goes_around_a_stale_dns_cache(monkeypatch):
    import socket

    from csms import tunnel as tunnel_module
    from rootline_common import quick_tunnel

    asked = []

    def https_status(address, host, timeout):
        asked.append(address)
        if address == host:
            raise socket.gaierror(11001, "getaddrinfo failed")
        return 426

    monkeypatch.setattr(tunnel_module, "_https_status", https_status)
    monkeypatch.setattr(quick_tunnel, "public_addresses", lambda host: ["104.16.0.1"])
    tunnel = PublicTunnel(9091)
    tunnel._set(via="cloudflare", public_host="a-b-c.trycloudflare.com")
    result = tunnel._self_test_https(5)
    assert result["ok"], result
    assert asked == ["a-b-c.trycloudflare.com", "104.16.0.1"]
    assert "104.16.0.1" in result["text"]

    monkeypatch.setattr(quick_tunnel, "public_addresses", lambda host: [])
    result = tunnel._self_test_https(5)
    assert not result["ok"] and "doesn't know" in result["text"]


async def test_closing_keeps_the_cloudflare_address_for_the_next_open(echo):
    made = []

    def fallback():
        made.append(FakeQuickTunnel())
        return made[-1]

    tunnel = PublicTunnel(
        echo.sockets[0].getsockname()[1],
        relay=LOCALHOST,
        control_port=1,
        retry_delays=(0.05,),
        fallback=fallback,
    )
    through = {"Cf-Connecting-Ip": "203.0.113.7"}
    tunnel.start()
    try:
        await _wait_for(lambda: tunnel.status()["state"] == "on")
        assert not tunnel.closed_cloudflare(("127.0.0.1", 50000), through)
        tunnel.stop(keep_address=True)
        assert made[0].running  # kept, so the address stays published
        assert tunnel.closed_cloudflare(("127.0.0.1", 50000), through)
        assert not tunnel.closed_cloudflare(("127.0.0.1", 50000), {})  # local, fine
        assert not tunnel.closed_cloudflare(("192.168.1.20", 50000), through)

        tunnel.start()
        await _wait_for(lambda: tunnel.status()["state"] == "on")
        assert len(made) == 1  # the same tunnel, the same address
        assert tunnel.status()["host"] == "sample-words.trycloudflare.com"
    finally:
        tunnel.stop()
    assert not made[0].running  # a full stop ends it


async def test_a_dead_kept_tunnel_is_replaced(echo):
    made = []

    def fallback():
        made.append(FakeQuickTunnel())
        return made[-1]

    tunnel = PublicTunnel(
        echo.sockets[0].getsockname()[1],
        relay=LOCALHOST,
        control_port=1,
        retry_delays=(0.05,),
        fallback=fallback,
    )
    tunnel.start()
    try:
        await _wait_for(lambda: tunnel.status()["state"] == "on")
        tunnel.stop(keep_address=True)
        made[0].running = False  # cloudflared ended meanwhile
        tunnel.start()
        await _wait_for(lambda: tunnel.status()["state"] == "on")
        assert len(made) == 2
    finally:
        tunnel.stop()


async def test_a_charger_through_a_closed_cloudflare_tunnel_is_refused(tmp_path):
    from websockets.exceptions import InvalidStatusCode

    store = Store(tmp_path / "state")
    store.update_settings({"accept_any_id": True})
    server = CsmsServer(store, host=LOCALHOST, port=0)
    server.tunnel = PublicTunnel(server.port)  # closed: nothing may come through it
    server.start()
    try:
        with pytest.raises(InvalidStatusCode) as refused:
            async with websockets.connect(
                f"ws://{LOCALHOST}:{server.port}/ocpp/CP001",
                subprotocols=["ocpp1.6"],
                extra_headers={"Cf-Connecting-Ip": "203.0.113.7"},
            ):
                pass
        assert refused.value.status_code == 404
        assert _any(_texts(store), "while the public address is closed")
        # Without the header it's an ordinary local charger
        async with websockets.connect(
            f"ws://{LOCALHOST}:{server.port}/ocpp/CP001", subprotocols=["ocpp1.6"]
        ) as ws:
            await ws.send(json.dumps([2, "1", "Heartbeat", {}]))
            assert json.loads(await asyncio.wait_for(ws.recv(), 5))[0] == 3
    finally:
        server.stop()
