"""Exicom RMS Logger: the web server. Routes: md_files/07-api.md."""

from __future__ import annotations

import argparse
import json
import logging
import os
import queue
import re
import socket
import sys
import threading
import urllib.request
import webbrowser
from pathlib import Path

from flask import Flask, jsonify, render_template, request
from flask_sock import Sock
from rootline_common import migrate, naming
from rootline_common import paths as rl_paths
from rootline_common import platform as rl_platform
from rootline_common import ui as rl_ui
from rootline_common import web as rl_web
from rootline_common.errors import DataRootNotSet, DataRootUnavailable

import dialogs
from automation.runner import AutomationManager
from config_store import CODE, MAX_PROFILE_NAME, ConfigStore, migrate_old
from decoder import field_map as protocol
from decoder.field_map_loader import build_field_map
from decoder.packet_decoder import decode_packet
from decoder.protocol import MESSAGE_TYPES
from mqtt_session import Hub, MqttSession, SessionError
from power import SleepGuard

HOST = "127.0.0.1"
# md_files say 5000, but the DLB Monitor already uses it and both may run together.
DEFAULT_PORT = 5200
PING_SEC = 20
APP_DIR = Path(__file__).resolve().parent
OLD_CERTS_DIR = (
    APP_DIR / "example_certs" / "RMS_Certs"
)  # before Rootline 1.0: copied to certs_dir()
OLD_POWER_FILE = APP_DIR / "power_restore.json"  # before Rootline 1.0
POWER_FILE_NAME = "rms_powerplan.json"  # in run_dir() [B4-001]
POWER_RESTORED = (
    "Restored your Windows power plan from the last run that did not close cleanly."
)
LOGGER = logging.getLogger("rms")


def _safe_pdf_name(name, fallback: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(str(name or fallback)).name)
    cleaned = cleaned.strip(". ") or fallback
    return cleaned if cleaned.lower().endswith(".pdf") else f"{cleaned}.pdf"


def create_app(
    root: Path = APP_DIR,
    guard=None,
    command: list[str] | None = None,
    reconnect_delay: float | None = None,
    settings_dir: Path | None = None,
    notice: str = "",
) -> Flask:
    """``root``: where the field-map workbook is looked for. ``settings_dir`` None:
    saved settings in config.json tools.RMS; a folder: JSON files there (tests).
    ``notice``: shown once in /api/status (e.g. the power plan was restored)."""
    app = Flask(
        __name__,
        template_folder=str(APP_DIR / "templates"),
        static_folder=str(APP_DIR / "static"),
    )
    sock = Sock(app)
    root = Path(root)
    store = ConfigStore(settings_dir)
    notices = [notice] if notice else []
    hub = Hub()
    fields, workbook = build_field_map(root)

    def field_map_for_report() -> dict:
        return {
            key: {
                name: field.get(name)
                for name in ("name", "unit", "enum", "dtype", "duration")
            }
            for key, field in fields.items()
        }

    def decode(topic: str, payload) -> dict:
        return decode_packet(topic, payload, fields, store.settings_config())

    automation: AutomationManager

    def on_packet(topic: str, payload: str) -> dict:
        automation.on_packet(topic, payload)
        return decode(topic, payload)

    extra = {} if reconnect_delay is None else {"reconnect_delay": reconnect_delay}
    session = MqttSession(hub, on_packet, guard, command, **extra)
    automation = AutomationManager(lambda: session, hub, field_map_for_report)
    app.extensions["rms"] = {"session": session, "automation": automation, "hub": hub}

    def body() -> dict:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

    @app.errorhandler(SessionError)
    def session_error(error: SessionError):
        if error.code:
            return (
                jsonify(error=error.code, message=str(error), fix=error.fix),
                error.status,
            )
        return jsonify(error=str(error)), error.status

    @app.errorhandler(dialogs.DialogError)
    def dialog_error(error: dialogs.DialogError):
        return jsonify(error=str(error)), 500

    @app.errorhandler(Exception)
    def unexpected(error):
        from werkzeug.exceptions import HTTPException

        if isinstance(error, HTTPException):
            return error
        return rl_web.error_response(error, LOGGER)

    # This API commands real chargers, so it answers only its own pages (Host, Origin,
    # JSON-only POSTs).
    rl_web.local_only(app)

    def session_folder() -> Path | None:
        """The running or last session folder."""
        return session.session_folder()

    @app.get("/")
    def index():
        return render_template("dashboard.html")

    @sock.route("/ws/logs")
    def ws_logs(ws):
        client = hub.add()
        try:
            while True:
                try:
                    message = client.get(timeout=PING_SEC)
                except queue.Empty:
                    message = {"type": "ping"}
                ws.send(json.dumps(message))
        finally:
            hub.remove(client)

    # Session

    @app.get("/api/status")
    def status():
        result = session.status()
        if notices:
            result["notice"] = notices.pop()
        return jsonify(result)

    @app.post("/api/session/open-folder")
    def open_session_folder():
        folder = session_folder()
        if folder is None:
            return jsonify(error="No session yet: start one first"), 404
        try:
            rl_platform.open_folder(folder)
        except OSError as error:
            return jsonify(error=f"Could not open {folder}: {error}"), 500
        return jsonify(ok=True, path=str(folder))

    @app.post("/api/data-root/pick")
    def data_root_pick():
        """The page's "Choose data folder": a folder dialog on this PC, checked like
        the portal does."""
        try:
            chosen = rl_ui.require_data_root()
        except DataRootNotSet:
            return jsonify(error="No data folder chosen"), 400
        except DataRootUnavailable as error:
            return jsonify(error=str(error)), 400
        return jsonify(ok=True, data_root=str(chosen))

    @app.post("/api/shutdown")
    def shutdown_route():
        """Stop from the Rootline agent: end the run as 'aborted', restore the power
        plan, exit."""
        automation.stop_all()
        session.shutdown("stopped from Rootline")
        threading.Timer(0.3, os._exit, args=(0,)).start()
        return jsonify(ok=True)

    @app.post("/api/start")
    def start():
        return jsonify(ok=True, pid=session.start(body()))

    @app.post("/api/stop")
    def stop():
        automation.stop_all()
        session.stop()
        return jsonify(ok=True)

    @app.get("/api/session-config")
    def session_config():
        return jsonify(session.config() or {"active": False})

    @app.post("/api/mqtt/publish")
    def publish():
        data = body()
        session.publish(str(data.get("topic") or ""), data.get("payload", ""))
        return jsonify(ok=True)

    # File dialogs

    @app.post("/api/browse-file")
    def browse_file():
        data = body()
        return jsonify(
            path=dialogs.browse_file(
                data.get("title", "Select file"),
                data.get("filetypes"),
                data.get("initial_dir"),
            )
        )

    @app.post("/api/save-file")
    def save_file():
        data = body()
        return jsonify(
            path=dialogs.save_file(
                data.get("title", "Save file"),
                data.get("default_name", ""),
                data.get("initial_dir"),
                data.get("filetypes"),
            )
        )

    # Protocol data

    @app.get("/api/field-map")
    def field_map():
        return jsonify(
            fields=fields,
            alarm1_bits=protocol.ALARM1_BITS,
            alarm2_bits=protocol.ALARM2_BITS,
            message_types=MESSAGE_TYPES,
            section_names=protocol.SECTION_NAMES,
            fine_sections=protocol.FINE_SECTIONS,
            section_order=protocol.SECTION_ORDER,
            workbook=workbook.name if workbook else None,
        )

    @app.post("/api/decode")
    def decode_route():
        data = body()
        return jsonify(decode(str(data.get("topic") or ""), data.get("payload", "")))

    # Saved settings

    @app.get("/api/profiles")
    def profiles():
        return jsonify(store.profiles())

    @app.post("/api/profiles")
    def save_profile():
        data = body()
        name = str(data.get("name") or "").strip()
        if not name:
            return jsonify(error="Profile name required"), 400
        if len(name) > MAX_PROFILE_NAME:
            return jsonify(error=f"Keep the name to {MAX_PROFILE_NAME} characters"), 400
        store.save_profile(name, data)
        return jsonify(ok=True)

    @app.delete("/api/profiles/<path:name>")
    def delete_profile(name):
        store.delete_profile(name)
        return jsonify(ok=True)

    @app.get("/api/settings-config")
    def get_settings_config():
        return jsonify(store.settings_config())

    @app.post("/api/settings-config")
    def post_settings_config():
        try:
            bad = store.save_settings_config(request.get_json(silent=True))
        except OSError as error:
            return jsonify(error=str(error)), 500
        if bad:
            return jsonify(error=f"Invalid: {', '.join(bad[:10])}"), 400
        return jsonify(ok=True)

    @app.get("/api/automation-config")
    def get_automation_config():
        return jsonify(store.automation_config())

    @app.post("/api/automation-config")
    def post_automation_config():
        try:
            bad = store.save_automation_config(request.get_json(silent=True))
        except OSError as error:
            return jsonify(error=str(error)), 500
        if bad:
            return jsonify(error=f"Invalid: {', '.join(bad)}"), 400
        return jsonify(ok=True)

    # Connection verification

    @app.post("/api/automation/start")
    def automation_start():
        automation.start_verification(store.automation_config())
        return jsonify(ok=True)

    @app.post("/api/automation/cancel")
    def automation_cancel():
        if automation.verification:
            automation.verification.cancel()
        return jsonify(ok=True)

    @app.post("/api/automation/respond")
    def automation_respond():
        choice = body().get("choice")
        if choice not in ("wait", "abort") or not automation.verification:
            return jsonify(error="Nothing is waiting for an answer"), 400
        return jsonify(ok=automation.verification.respond(choice))

    @app.get("/api/automation/state")
    def automation_state():
        running = automation.verification
        return jsonify(running.snapshot() if running else None)

    @app.get("/api/automation/report/<int:index>")
    def automation_report_data(index):
        found = (
            automation.verification.report(index) if automation.verification else None
        )
        if found is None:
            return jsonify(error="No such report"), 404
        return jsonify(found)

    # Firmware brownout

    @app.post("/api/firmware-brownout/start")
    def brownout_start():
        data = body()
        firmware = []
        for item in data.get("firmware_list") or []:
            url = str((item or {}).get("url") or "").strip()
            version = str((item or {}).get("expectedVersion") or "").strip()
            if not url or not version:
                return jsonify(error="Each firmware needs a URL and a version"), 400
            firmware.append({"url": url, "expectedVersion": version})
        if not firmware:
            return jsonify(error="Add at least one firmware URL"), 400
        if len({item["expectedVersion"] for item in firmware}) != len(firmware):
            return jsonify(error="Each firmware needs a different version"), 400
        cycles = data.get("cycle_count")
        if not isinstance(cycles, int) or isinstance(cycles, bool) or cycles < 1:
            return jsonify(error="Cycle count must be 1 or more"), 400
        if "fw_retries" in data:
            bad = store.save_automation_config({"fw_retries": data["fw_retries"]})
            if bad:
                return jsonify(error=f"Invalid: {', '.join(bad)}"), 400
        plan = {"firmware_list": firmware, "cycle_count": cycles}
        automation.start_brownout(store.automation_config(), plan)
        return jsonify(ok=True)

    @app.post("/api/firmware-brownout/stop")
    def brownout_stop():
        if automation.brownout:
            automation.brownout.cancel()
        return jsonify(ok=True)

    @app.get("/api/firmware-brownout/state")
    def brownout_state():
        running = automation.brownout
        return jsonify(running.snapshot() if running else None)

    # Reports

    def write_report(generate, data, path) -> object:
        try:
            generate(data, path)
        except OSError as error:
            return jsonify(error=f"Could not write the report: {error}"), 500
        except Exception as error:
            LOGGER.exception("Report failed")
            return jsonify(error=str(error)), 500
        return jsonify(ok=True, path=str(path))

    @app.post("/api/automation/generate-report")
    def automation_report():
        from automation.report_generator import generate_automation_report

        data = body()
        name = _safe_pdf_name(
            data.get("default_filename"), "Automation_Test_Report.pdf"
        )
        folder = session_folder()
        path = dialogs.save_file(
            "Save Automation Report",
            name,
            data.get("pdf_default_dir") or (str(folder) if folder else None),
            [["PDF", "*.pdf"]],
        )
        if not path:
            return jsonify(cancelled=True)
        report = data.get("report_data") or {}
        return write_report(generate_automation_report, report, path)

    @app.post("/api/firmware-brownout/generate-report")
    def brownout_report():
        from automation.report_generator import generate_firmware_brownout_report

        data = body()
        name = _safe_pdf_name(
            data.get("default_filename"), "Firmware_Brownout_Report.pdf"
        )
        folder = session_folder()
        if data.get("auto_save"):
            # into the run's session folder, never over an existing file [A3-006]
            if folder is None:
                return jsonify(error="No session folder: start a session first"), 409
            path = str(naming.unique(folder / name))
        else:
            path = dialogs.save_file(
                "Save Firmware Brownout Report",
                name,
                data.get("pdf_default_dir") or (str(folder) if folder else None),
                [["PDF", "*.pdf"]],
            )
            if not path:
                return jsonify(cancelled=True)
        report = data.get("report_data") or {}
        return write_report(generate_firmware_brownout_report, report, path)

    return app


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        return probe.connect_ex((HOST, port)) != 0


def _already_running(port: int) -> bool:
    """True when the app on that port is this tool, not something else."""
    try:
        with urllib.request.urlopen(
            f"http://{HOST}:{port}/api/session-config", timeout=2
        ) as response:
            return isinstance(json.load(response), dict)
    except (OSError, ValueError):
        return False


def _log_to_file() -> None:
    from rootline_common import applog

    try:
        applog.setup(CODE)  # %LOCALAPPDATA%\\Rootline\\Logs\\RMS.log
    except OSError as error:
        logging.basicConfig(level=logging.WARNING)
        LOGGER.error("File logging disabled: %s", error)
    from rootline_common import ui as rl_ui
    from rootline_common import platform as rl_platform
    rl_platform.require_windows("Exicom RMS Logger")  # [B1-003]
    rl_ui.check_config()  # invalid config.json: message, exit 4 [B6-001]


def move_out_of_install_folder() -> None:
    """Once: certificates in example_certs\\RMS_Certs\\<env> are COPIED to
    certs_dir()\\<env> (the originals stay; the log asks the user to delete them),
    then the saved settings move
    to config.json with their certificate paths pointing at the copies."""
    remap = {}
    if OLD_CERTS_DIR.is_dir():
        for env in sorted(p for p in OLD_CERTS_DIR.iterdir() if p.is_dir()):
            try:
                dest = migrate.migrate_certs(CODE, env, env.name)
            except OSError as error:
                LOGGER.error("Certificates in %s not copied: %s", env, error)
                continue
            if dest is not None:
                remap[env] = dest
        if remap:
            LOGGER.warning(
                "RMS certificates were copied to %s. Delete the originals in %s: "
                "certificates must not stay in the program folder.",
                rl_paths.certs_dir(),
                OLD_CERTS_DIR,
            )
    migrate_old(APP_DIR, remap)


def restore_power_plan() -> str:
    """Put back a power plan saved by a run that did not close cleanly (this run_dir(),
    the user folder, or the old file next to the program). Returns the notice for the
    user, or ''.
    """
    candidates = [
        rl_paths.run_dir() / POWER_FILE_NAME,
        rl_paths.user_config_dir() / "run" / POWER_FILE_NAME,
        OLD_POWER_FILE,
    ]
    restored = False
    for path in dict.fromkeys(candidates):
        if path.is_file() and SleepGuard(path).restore():
            restored = True
    if restored:
        LOGGER.warning(POWER_RESTORED)
        return POWER_RESTORED
    return ""


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Exicom RMS Logger")
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help=f"web port (default: ports.rms in config.json, else {DEFAULT_PORT})",
    )
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument(
        "--keep-power-settings",
        action="store_true",
        help="Don't change the Windows power plan during a session",
    )
    args = parser.parse_args(argv)
    from rootline_common import config as rl_config
    # --port, then config.json, then the default [AUDIT B2]
    args.port = rl_config.web_port("rms", args.port, DEFAULT_PORT)
    url = f"http://{HOST}:{args.port}"

    if not _port_free(args.port):
        if _already_running(args.port):
            LOGGER.warning("Already running at %s", url)
            if not args.no_browser:
                webbrowser.open(url)
            return 0
        LOGGER.error("Port %s is used by another program. Use --port.", args.port)
        return 1

    _log_to_file()
    move_out_of_install_folder()
    notice = restore_power_plan()  # the last run died mid-session: power plan put back
    guard = None
    if not args.keep_power_settings:
        guard = SleepGuard(rl_paths.run_dir() / POWER_FILE_NAME)
    app = create_app(guard=guard, notice=notice)

    from rootline_common import lifecycle, runinfo

    def on_exit() -> None:
        try:
            app.extensions["rms"]["automation"].stop_all()
            app.extensions["rms"]["session"].shutdown()
        finally:
            runinfo.unregister(CODE)

    lifecycle.install_shutdown(on_exit)
    runinfo.register(CODE, url=url, shutdown_url=f"{url}/api/shutdown")
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    LOGGER.info("Exicom RMS Logger: %s", url)
    LOGGER.info("Close this window to stop.")
    app.run(host=HOST, port=args.port, debug=False, threaded=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
