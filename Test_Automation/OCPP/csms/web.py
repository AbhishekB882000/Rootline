"""The operator's screen: a Flask app that only answers on this PC."""

from __future__ import annotations

import os
import socket
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, jsonify, render_template, request

from csms import state
from csms.catalog import COMMANDS, request_schema
from csms.server import VERSIONS

LOCAL_HOSTS = {"127.0.0.1", "localhost"}
APP_DIR = Path(__file__).resolve().parent


def lan_addresses() -> list[str]:
    """This PC's addresses, for the URL to enter on the charger."""
    addresses: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addresses.add(info[4][0])
    except OSError:
        pass
    # 127.x is this PC only; 169.254.x is an adapter with no network (no DHCP answer).
    return sorted(a for a in addresses if not a.startswith(("127.", "169.254.")))


def create_app(store, server, log_dir: Path) -> Flask:
    app = Flask(
        __name__,
        template_folder=str(APP_DIR / "templates"),
        static_folder=str(APP_DIR / "static"),
    )
    port_setting_at_start = store.setting("ws_port")

    def body() -> dict:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

    @app.before_request
    def local_only():
        """This API drives real chargers, so it answers only pages served from here."""
        if urlsplit(f"//{request.host}").hostname not in LOCAL_HOSTS:
            return jsonify(ok=False, error="Forbidden"), 403
        origin = request.headers.get("Origin")
        if origin and urlsplit(origin).netloc != request.host:
            return jsonify(ok=False, error="Forbidden"), 403
        return None

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/overview")
    def overview():
        return jsonify(
            {
                **store.overview(),
                "server": {
                    "port": server.port,
                    "addresses": lan_addresses(),
                    "protocols": list(VERSIONS),
                    "restart_needed": store.setting("ws_port") != port_setting_at_start,
                },
                "public": public_status(),
            }
        )

    def public_status() -> dict | None:
        tunnel = server.tunnel
        if tunnel is None:
            return None
        return {**tunnel.status(), "allowed_ids": store.setting("public_ids")}

    @app.post("/api/public")
    def set_public():
        """Turn the public address on or off: {"on": bool, "ids": ["CP001", ...]}."""
        tunnel = server.tunnel
        if tunnel is None:
            return jsonify(ok=False, error="Not available in this CSMS"), 400
        data = body()
        on = data.get("on")
        if not isinstance(on, bool):
            return jsonify(ok=False, error="'on' must be true or false"), 400
        values: dict = {"public_enabled": on}
        if "ids" in data:
            ids = data["ids"]
            if isinstance(ids, list):
                ids = [i.strip() for i in ids if isinstance(i, str) and i.strip()]
            values["public_ids"] = ids
        bad = store.update_settings(values)
        if bad:
            return (
                jsonify(
                    ok=False,
                    error="Each ID must be 1-48 visible characters, " "at most 20 IDs",
                ),
                400,
            )
        if on:
            tunnel.start(store.setting("public_port"))
        else:
            tunnel.stop()
        return jsonify(ok=True, public=public_status())

    @app.post("/api/public/test")
    def test_public():
        """Connect to the public address from this PC, through the relay and back."""
        tunnel = server.tunnel
        if tunnel is None:
            return jsonify(ok=False, text="Not available in this CSMS")
        return jsonify(tunnel.self_test())

    @app.get("/api/network")
    def network():
        return jsonify(store.net_events(request.args.get("since", 0, type=int)))

    @app.post("/api/network/clear")
    def clear_network():
        store.clear_net_events()
        return jsonify(ok=True)

    @app.get("/api/stations/<station_id>")
    def station(station_id):
        found = store.station(station_id)
        if found is None:
            return jsonify(ok=False, error="Charge point not found"), 404
        return jsonify(found)

    @app.get("/api/stations/<station_id>/frames")
    def frames(station_id):
        since = request.args.get("since", 0, type=int)
        limit = min(request.args.get("limit", 1000, type=int), state.MAX_FRAMES)
        return jsonify(store.frames(station_id, since, limit))

    @app.post("/api/stations/<station_id>/frames/clear")
    def clear_frames(station_id):
        store.clear_frames(station_id)
        return jsonify(ok=True)

    @app.post("/api/stations/<station_id>/forget")
    def forget(station_id):
        if not store.forget(station_id):
            return jsonify(ok=False, error="Only a disconnected one can be removed")
        return jsonify(ok=True)

    @app.post("/api/stations/<station_id>/commands")
    def send_command(station_id):
        data = body()
        known = store.station(station_id)
        version = known["version"] if known else None
        action = data.get("action")
        if action not in COMMANDS.get(version, ()):
            return jsonify(
                outcome="not_sent", error=f"{action} is not a {version} command"
            )
        payload = data.get("payload", {})
        if not isinstance(payload, dict):
            return jsonify(outcome="not_sent", error="The payload must be an object")
        return jsonify(
            server.send_command(
                station_id, action, payload, data.get("validate") is not False
            )
        )

    @app.get("/api/catalog/<version>")
    def catalog(version):
        return jsonify(list(COMMANDS.get(version, ())))

    @app.get("/api/schema/<version>/<action>")
    def schema(version, action):
        found = request_schema(version, action)
        if found is None:
            return jsonify(ok=False, error="Unknown command"), 404
        return jsonify(found)

    @app.get("/api/settings")
    def get_settings():
        return jsonify(
            {
                "values": store.settings(),
                "choices": {
                    "boot_status": state.BOOT_STATUSES,
                    "tag_status": state.TAG_STATUSES,
                    "unknown_tag_status": state.UNKNOWN_TAG_STATUSES,
                    "data_transfer_status": state.DATA_TRANSFER_STATUSES,
                },
            }
        )

    @app.post("/api/settings")
    def post_settings():
        bad = store.update_settings(body())
        if bad:
            return jsonify(ok=False, error=f"Invalid: {', '.join(bad)}"), 400
        return jsonify(ok=True)

    @app.post("/api/logs/open")
    def open_logs():
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            os.startfile(log_dir)  # type: ignore[attr-defined]
        except (AttributeError, OSError) as error:
            return jsonify(ok=False, error=str(error))
        return jsonify(ok=True)

    return app
