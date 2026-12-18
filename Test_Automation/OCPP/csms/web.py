"""The operator's screen: a Flask app that only answers on this PC."""

from __future__ import annotations

import logging
import os
import socket
import threading
from pathlib import Path
from typing import Callable

from flask import Flask, jsonify, render_template, request
from rootline_common import netsel
from rootline_common import platform as rl_platform
from rootline_common import secretstore
from rootline_common import ui as rl_ui
from rootline_common import web as rl_web
from rootline_common.errors import DataRootNotSet, DataRootUnavailable, RootlineError
from werkzeug.exceptions import HTTPException

from csms import files, state
from csms.ble_config import BleError, ChargerBle, target
from csms.catalog import COMMANDS, request_schema
from csms.oca import report
from csms.oca.cases import TEST_CASES
from csms.oca.engine import Runner
from csms.oca.settings import NUMBERS, RATE_UNITS, TEXTS, OcaSettings
from csms.server import PASSWORD_SECRET, VERSIONS

APP_DIR = Path(__file__).resolve().parent
LOGGER = logging.getLogger("csms")


def lan_addresses() -> list[str]:
    """This PC's addresses, for the URL to enter on the charger."""
    addresses: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addresses.add(info[4][0])
    except OSError:
        pass  # reviewed: no local addresses: only 127.0.0.1 is shown
    # 127.x is this PC only; 169.254.x is an adapter with no network (no DHCP answer).
    return sorted(a for a in addresses if not a.startswith(("127.", "169.254.")))


def charger_addresses(server) -> list[str]:
    """The addresses a charger can use: the bench adapter it listens on, or every LAN
    address when it listens on all networks."""
    if server.all_networks:
        return lan_addresses()
    return [a for a in server.listening if not a.startswith("127.")]


def create_app(
    store, server, on_exit: Callable[[], None] | None = None, charger_ble=None
) -> Flask:
    """``on_exit``: run by POST /api/shutdown (the Rootline agent's Stop) before the
    process ends. ``charger_ble``: a ble_config.ChargerBle (one is made if None)."""
    app = Flask(
        __name__,
        template_folder=str(APP_DIR / "templates"),
        static_folder=str(APP_DIR / "static"),
    )
    port_setting_at_start = store.setting("ws_port")
    oca_settings = OcaSettings()
    oca = Runner(store, server, oca_settings, TEST_CASES, store.state_dir / "oca")
    # This API drives real chargers, so it answers only pages served from here, and
    # takes JSON posts only [A2-003, B5-004].
    rl_web.local_only(app)

    @app.errorhandler(Exception)
    def unexpected(error):
        if isinstance(error, HTTPException):
            return error
        return rl_web.error_response(error, LOGGER)

    def body() -> dict:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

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
                    "addresses": charger_addresses(server),
                    "all_networks": server.all_networks,
                    "bind_problem": server.bind_problem,
                    "allowed_ids": store.setting("allowed_ids"),
                    "accept_any_id": store.setting("accept_any_id"),
                    "require_password": store.setting("require_password"),
                    "protocols": list(VERSIONS),
                    "restart_needed": store.setting("ws_port") != port_setting_at_start,
                },
                "public": public_status(),
                "oca": oca.brief(),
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
                    error="Each ID must be 1-48 visible characters, at most 20 IDs",
                ),
                400,
            )
        if on:
            tunnel.start(store.setting("public_port"))
        else:
            tunnel.stop(keep_address=True)  # reopening gives the same address
        return jsonify(ok=True, public=public_status())

    @app.post("/api/public/test")
    def test_public():
        """Connect to the public address from this PC, through the relay and back."""
        tunnel = server.tunnel
        if tunnel is None:
            return jsonify(ok=False, text="Not available in this CSMS")
        return jsonify(tunnel.self_test())

    # Configure the charger over BLE (csms/ble_config.py)
    if charger_ble is None:
        charger_ble = ChargerBle(on_event=store.net_event)

    def ble_call(action):
        try:
            return jsonify({"ok": True, **action()})  # configure sets its own "ok"
        except BleError as error:
            return jsonify(ok=False, error=str(error), **charger_ble.status())

    @app.get("/api/ble")
    def ble_status():
        return jsonify(ok=True, **charger_ble.status())

    @app.post("/api/ble/scan")
    def ble_scan():
        return ble_call(lambda: {"devices": charger_ble.scan()})

    @app.post("/api/ble/connect")
    def ble_connect():
        data = body()
        return ble_call(
            lambda: charger_ble.connect(
                str(data.get("address") or ""), data.get("name")
            )
        )

    @app.post("/api/ble/read")
    def ble_read():
        return ble_call(charger_ble.read)

    @app.post("/api/ble/configure")
    def ble_configure():
        """{"scheme": "ws"|"wss", "host", "port", "charger_id", "restart": bool}"""
        data = body()

        def run() -> dict:
            values = target(
                str(data.get("scheme") or ""),
                str(data.get("host") or ""),
                data.get("port"),
                data.get("charger_id"),
            )
            result = charger_ble.configure(values, restart=data.get("restart") is True)
            result["allowed"] = allow_configured(values.get("ocpp_cpid"), result["ok"])
            return result

        return ble_call(run)

    def allow_configured(charger_id: str | None, ok: bool) -> str | None:
        """The charger was just pointed here by hand: let its ID in, as EVAC does."""
        if not ok or not charger_id:
            return None
        changes = {}
        allowed = list(store.setting("allowed_ids"))
        if not store.setting("accept_any_id") and charger_id not in allowed:
            changes["allowed_ids"] = [*allowed, charger_id]
        public_ids = list(store.setting("public_ids"))
        if public_ids and charger_id not in public_ids:
            changes["public_ids"] = [*public_ids, charger_id]
        if not changes or store.update_settings(changes):
            return None
        server.announce()
        return charger_id

    @app.post("/api/ble/disconnect")
    def ble_disconnect():
        return ble_call(lambda: charger_ble.disconnect() or {})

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
        if oca.running(station_id):
            return jsonify(
                outcome="not_sent",
                error="An OCA test is running on this charger. Stop it first",
            )
        payload = data.get("payload", {})
        if not isinstance(payload, dict):
            return jsonify(outcome="not_sent", error="The payload must be an object")
        return jsonify(
            server.send_command(
                station_id, action, payload, data.get("validate") is not False
            )
        )

    # OCA tests (csms/oca)

    def oca_station(station_id):
        found = store.station(station_id)
        return found if found and found["version"] == "1.6" else None

    def oca_features(station_id, found):
        return oca_settings.features(station_id, found["config"])

    @app.get("/api/oca/<station_id>")
    def oca_setup(station_id):
        """The cases, what applies to this charger, and the test values."""
        found = oca_station(station_id)
        if found is None:
            return jsonify(ok=False, error="For connected OCPP 1.6 chargers only"), 404
        return jsonify(
            cases=oca.catalogue(station_id),
            features=oca_features(station_id, found),
            values=oca_settings.values(),
            has_password=bool(oca_settings.password),
            limits={
                "numbers": {name: spec[1:] for name, spec in NUMBERS.items()},
                "texts": {name: spec[1] for name, spec in TEXTS.items()},
                "rate_units": RATE_UNITS,
            },
        )

    @app.get("/api/oca/<station_id>/state")
    def oca_state(station_id):
        found = store.station(station_id) or {}
        return jsonify({**oca.state(station_id), "last_tag": found.get("last_tag")})

    @app.post("/api/oca/<station_id>/features")
    def oca_set_features(station_id):
        if oca_station(station_id) is None or not oca_settings.set_features(
            station_id, body()
        ):
            return jsonify(ok=False, error="Not a valid choice"), 400
        return jsonify(ok=True)

    @app.post("/api/oca/values")
    def oca_set_values():
        bad = oca_settings.update(body())
        if bad:
            return jsonify(ok=False, error="Invalid", bad=bad), 400
        return jsonify(ok=True)

    @app.post("/api/oca/<station_id>/start")
    def oca_start(station_id):
        cases = body().get("cases")
        if not isinstance(cases, list) or not all(isinstance(c, str) for c in cases):
            return jsonify(ok=False, error="Choose at least one test"), 400
        error = oca.start(station_id, cases)
        return jsonify(ok=error is None, error=error)

    @app.post("/api/oca/stop")
    def oca_stop():
        oca.stop()
        return jsonify(ok=True)

    @app.post("/api/oca/answer")
    def oca_answer():
        data = body()
        return jsonify(ok=oca.answer(data.get("id"), data.get("answer")))

    @app.get("/api/oca/<station_id>/result/<case_id>")
    def oca_result(station_id, case_id):
        found = oca.results(station_id).get(case_id)
        if found is None:
            return jsonify(ok=False, error="Not run yet"), 404
        return jsonify(found)

    @app.post("/api/oca/<station_id>/clear")
    def oca_clear(station_id):
        if oca.running(station_id):
            return jsonify(ok=False, error="A test is running")
        oca.clear(station_id)
        return jsonify(ok=True)

    @app.get("/api/oca/<station_id>/report")
    def oca_report(station_id):
        found = oca_station(station_id)
        if found is None:
            return jsonify(ok=False, error="Charge point not found"), 404
        page = report.build(
            found,
            oca.catalogue(station_id),
            oca.results(station_id),
            oca_features(station_id, found),
            oca_settings.values(),
        )
        headers = {
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"
        }
        return page, 200, headers

    @app.get("/api/catalog/<version>")
    def catalog(version):
        return jsonify(list(COMMANDS.get(version, ())))

    @app.get("/api/schema/<version>/<action>")
    def schema(version, action):
        found = request_schema(version, action)
        if found is None:
            return jsonify(ok=False, error="Unknown command"), 404
        return jsonify(found)

    def network_choice() -> dict:
        """The bench adapter choice (config.json, shared with EVAC) and the adapters."""
        try:
            chosen = netsel.network_settings()
            problem = None
        except RootlineError as error:
            chosen, problem = (
                {"csmsAdapterIp": None, "allowAllInterfaces": False},
                str(error),
            )
        return {
            "adapter_ip": chosen["csmsAdapterIp"],
            "allow_all": chosen["allowAllInterfaces"],
            "adapters": [
                {**a, "label": netsel.describe(a)} for a in netsel.list_adapters()
            ],
            "problem": problem,
        }

    @app.get("/api/settings")
    def get_settings():
        try:
            has_password = secretstore.has(PASSWORD_SECRET)
        except RootlineError:
            has_password = False
        return jsonify(
            {
                "values": store.settings(),
                "has_password": has_password,
                "network": network_choice(),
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
        values = body()
        # The password goes to secrets.json; it is never in the settings file or a log.
        password = values.pop("password", None)
        if password is not None and not isinstance(password, str):
            return jsonify(ok=False, error="Invalid: password"), 400
        if values.get("require_password") and not password:
            try:
                has_password = secretstore.has(PASSWORD_SECRET)
            except RootlineError as error:
                return jsonify(ok=False, error=str(error)), 400
            if not has_password:
                return (
                    jsonify(ok=False, error="Enter a password to require one"),
                    400,
                )
        bad = store.update_settings(values)
        if bad:
            return jsonify(ok=False, error=f"Invalid: {', '.join(bad)}"), 400
        if password:
            secretstore.put(PASSWORD_SECRET, password)
        if {"allowed_ids", "accept_any_id", "require_password"} & set(
            values
        ) or password:
            server.announce()
        return jsonify(ok=True)

    @app.post("/api/network-settings")
    def post_network():
        """{"adapter_ip": "192.168.1.20" | null, "allow_all": bool}: where chargers
        connect. Saved in config.json and applied at once (chargers reconnect)."""
        data = body()
        adapter_ip, allow_all = data.get("adapter_ip"), data.get("allow_all")
        if not isinstance(allow_all, bool) or not (
            adapter_ip is None or isinstance(adapter_ip, str)
        ):
            return (
                jsonify(
                    ok=False, error="adapter_ip must be text, allow_all true or false"
                ),
                400,
            )
        known = {a["ip"] for a in netsel.list_adapters()}
        if adapter_ip and adapter_ip not in known:
            return (
                jsonify(ok=False, error=f"{adapter_ip} is not an adapter of this PC"),
                400,
            )
        netsel.save_network(adapter_ip, allow_all)
        server.rebind()
        return jsonify(ok=True, network=network_choice())

    @app.post("/api/logs/open")
    def open_logs():
        """{"station": id}: that charger's session folder (open, or its last one).
        Without a station: the CSMS's folder in the Rootline data folder."""
        station_id = body().get("station")
        folder = store.session_folder(station_id) if station_id else None
        if folder is None:
            data_folder = store.data_folder()
            if data_folder is None:
                error = DataRootNotSet()
                return (
                    jsonify(
                        ok=False,
                        error=str(error),
                        code="data_root_not_set",
                        fix=error.fix,
                    ),
                    412,
                )
            folder = Path(data_folder) / files.CODE
            if not folder.is_dir():
                return jsonify(
                    ok=False, error="No charger has connected yet: nothing saved yet"
                )
        try:
            rl_platform.open_folder(folder)
        except OSError as error:
            return jsonify(ok=False, error=f"Could not open {folder}: {error}")
        return jsonify(ok=True, path=str(folder))

    @app.post("/api/data-root/pick")
    def data_root_pick():
        """The screen's "Choose data folder": a folder dialog on this PC, checked like
        the portal does."""
        try:
            chosen = rl_ui.require_data_root()
        except DataRootNotSet:
            return jsonify(ok=False, error="No data folder chosen"), 400
        except DataRootUnavailable as error:
            return jsonify(ok=False, error=str(error)), 400
        except RootlineError as error:
            return jsonify(ok=False, error=str(error)), 400
        return jsonify(ok=True, data_root=str(chosen))

    @app.post("/api/shutdown")
    def shutdown_route():
        """Stop from the Rootline agent: open sessions end as 'aborted', then exit."""
        store.shutdown("stopped from Rootline")
        if on_exit is not None:
            on_exit()
        threading.Timer(0.3, os._exit, args=(0,)).start()
        return jsonify(ok=True)

    return app
