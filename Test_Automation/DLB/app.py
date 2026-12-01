"""Flask + Socket.IO web dashboard. Routes and events: MD_Files/API.md, WEBSOCKET_EVENTS.md."""
from __future__ import annotations

import argparse
import atexit
import json
import socket
import sys
import threading
import urllib.request
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, jsonify, render_template, request
from flask_socketio import SocketIO, emit

from monitor_session import MonitorSession
from settings_manager import BAUDS, PARITIES, STOPBITS

HOST = "127.0.0.1"
DEFAULT_PORT = 5000
STATUS_SECONDS = 0.25
LOCAL_HOSTS = {"127.0.0.1", "localhost"}

APP_DIR = Path(__file__).resolve().parent
app = Flask(__name__, template_folder=str(APP_DIR / "templates"), static_folder=str(APP_DIR / "static"))
socketio = SocketIO(app, async_mode="threading")
session = MonitorSession()

session.on_packet = lambda card: socketio.emit("packet_update", card)
session.on_raw = lambda entry: socketio.emit("raw_entry", entry)
session.on_clear = lambda: socketio.emit("clear_all")
session.on_error = lambda message: socketio.emit("error", {"message": message})


def _status_pump() -> None:
    """Packets can arrive hundreds of times a second, so status goes out at a steady rate."""
    while True:
        socketio.sleep(STATUS_SECONDS)
        if session.take_status_dirty():
            socketio.emit("status_update", session.status())


def _body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


@app.before_request
def _local_only():
    """The API opens a port on real hardware, so it answers only pages served from this app."""
    if urlsplit(f"//{request.host}").hostname not in LOCAL_HOSTS:
        return jsonify(ok=False, error="Forbidden"), 403
    origin = request.headers.get("Origin")
    if origin and urlsplit(origin).netloc != request.host:
        return jsonify(ok=False, error="Forbidden"), 403
    return None


@app.get("/")
def index():
    return render_template("index.html", bauds=BAUDS, stopbits=STOPBITS, parities=PARITIES)


@app.get("/cards")
def cards():
    return render_template("cards.html")


@app.post("/api/connect")
def api_connect():
    body = _body()
    ok, message = session.connect(**{k: body[k] for k in ("port", "baud", "databits", "stopbits", "parity") if k in body})
    return jsonify(ok=ok, message=message)


@app.post("/api/disconnect")
def api_disconnect():
    session.disconnect()
    return jsonify(ok=True)


@app.get("/api/settings")
def api_settings_get():
    values = session.settings.all()
    values.pop("commands", None)
    values["log_folder"] = str(session.settings.log_folder())
    return jsonify(values)


@app.post("/api/settings")
def api_settings_post():
    bad = session.update_settings(_body())
    if bad:
        return jsonify(ok=False, error=f"Invalid setting: {', '.join(bad)}"), 400
    return jsonify(ok=True)


@app.get("/api/ports")
def api_ports():
    return jsonify(session.ports())


@app.post("/api/log/start")
def api_log_start():
    ok, detail = session.start_log()
    return jsonify(ok=True, filename=detail) if ok else jsonify(ok=False, error=detail)


@app.post("/api/log/stop")
def api_log_stop():
    session.stop_log()
    return jsonify(ok=True)


@app.post("/api/log/open")
def api_log_open():
    try:
        session.open_log_folder()
    except OSError as exc:
        return jsonify(ok=False, error=str(exc))
    return jsonify(ok=True)


@app.post("/api/clear")
def api_clear():
    session.clear()
    return jsonify(ok=True)


@app.post("/api/watch_dir")
def api_watch_dir():
    ok, detail = session.watch_dir()
    return jsonify(ok=True, file=detail) if ok else jsonify(ok=False, error=detail)


@app.get("/api/commands")
def api_commands():
    return jsonify(session.list_commands())


@app.post("/api/commands")
def api_commands_add():
    try:
        return jsonify(session.command_dict(session.add_command(_body())))
    except ValueError as exc:
        return jsonify(ok=False, error=str(exc)), 400


@app.put("/api/commands/<cmd_id>")
def api_commands_update(cmd_id):
    try:
        cmd = session.update_command(cmd_id, _body())
    except ValueError as exc:
        return jsonify(ok=False, error=str(exc)), 400
    if cmd is None:
        return jsonify(ok=False, error="Command not found"), 404
    return jsonify(session.command_dict(cmd))


@app.delete("/api/commands/<cmd_id>")
def api_commands_delete(cmd_id):
    if not session.remove_command(cmd_id):
        return jsonify(ok=False, error="Command not found"), 404
    return jsonify(ok=True)


def _command_result(ok: bool, error: str):
    return jsonify(ok=True) if ok else jsonify(ok=False, error=error)


@app.post("/api/commands/<cmd_id>/send")
def api_commands_send(cmd_id):
    return _command_result(*session.send_command(cmd_id))


@app.post("/api/commands/<cmd_id>/start")
def api_commands_start(cmd_id):
    return _command_result(*session.start_command(cmd_id))


@app.post("/api/commands/<cmd_id>/stop")
def api_commands_stop(cmd_id):
    session.stop_command(cmd_id)
    return jsonify(ok=True)


@socketio.on("connect")
def ws_connect():
    emit("status_update", session.status())
    for card in session.cards():
        emit("packet_update", card)


@socketio.on("request_status")
def ws_request_status():
    emit("status_update", session.status())


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        return probe.connect_ex((HOST, port)) != 0


def _already_running(port: int) -> bool:
    """True when the app on that port is this dashboard, not something else."""
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port}/api/ports", timeout=2) as response:
            return isinstance(json.load(response), list)
    except (OSError, ValueError):
        return False


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="DLB Intercharger Monitor web dashboard")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    url = f"http://{HOST}:{args.port}"

    if not _port_free(args.port):
        if _already_running(args.port):
            print(f"Already running at {url}")
            if not args.no_browser:
                webbrowser.open(url)
            return 0
        print(f"Port {args.port} is used by another program. Run with --port to choose another.")
        return 1

    atexit.register(session.shutdown)
    session.startup()
    socketio.start_background_task(_status_pump)
    if not args.no_browser:
        threading.Timer(1.4, webbrowser.open, args=(url,)).start()
    print(f"DLB Intercharger Monitor: {url}")
    socketio.run(app, host=HOST, port=args.port, allow_unsafe_werkzeug=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
