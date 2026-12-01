"""Start the test CSMS: python -m csms"""

from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from csms.server import CsmsServer
from csms.state import Store
from csms.tunnel import PublicTunnel
from csms.web import create_app

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "csms_data"
LOG_DIR = ROOT / "logs"
UI_HOST = "127.0.0.1"
DEFAULT_UI_PORT = 5100


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        return probe.connect_ex((UI_HOST, port)) != 0


def _already_running(port: int) -> bool:
    """True when the app on that port is this CSMS, not something else."""
    try:
        with urllib.request.urlopen(
            f"http://{UI_HOST}:{port}/api/overview", timeout=2
        ) as response:
            return "stations" in json.load(response)
    except (OSError, ValueError):
        return False


def _log_to_file() -> None:
    """Library and server errors go to a file: the screen shows the messages."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        LOG_DIR / "csms.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(message)s"))
    handler.setLevel(logging.WARNING)
    logging.basicConfig(level=logging.WARNING, handlers=[handler], force=True)
    logging.getLogger("werkzeug").setLevel(logging.ERROR)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="OCPP test CSMS")
    parser.add_argument("--ws-port", type=int, help="Port charge points connect to")
    parser.add_argument("--ui-port", type=int, default=DEFAULT_UI_PORT)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument(
        "--public",
        action="store_true",
        help="Open the public address (via bore.pub) for chargers on a SIM",
    )
    args = parser.parse_args(argv)
    url = f"http://{UI_HOST}:{args.ui_port}"

    if not _port_free(args.ui_port):
        if _already_running(args.ui_port):
            print(f"Already running at {url}")
            if not args.no_browser:
                webbrowser.open(url)
            return 0
        print(f"Port {args.ui_port} is used by another program. Use --ui-port.")
        return 1

    _log_to_file()
    store = Store(DATA_DIR, LOG_DIR)
    server = CsmsServer(store, port=args.ws_port or store.setting("ws_port"))
    try:
        server.start()
    except OSError as error:
        print(f"Can't listen for charge points on port {server.port}: {error}")
        print("Another CSMS may be running. Use --ws-port to choose another port.")
        return 1

    # Public address for chargers that can't reach this PC (on a SIM). Started from the
    # screen; if it was on when the CSMS last closed, it is reopened on the same port.
    tunnel = PublicTunnel(
        server.port,
        on_port=lambda port: store.update_settings({"public_port": port}),
        on_event=store.net_event,
    )
    server.tunnel = tunnel
    if args.public or store.setting("public_enabled"):
        store.update_settings({"public_enabled": True})
        tunnel.start(store.setting("public_port"))
        _print_public(tunnel)

    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    print(f"Screen: {url}")
    print(f"Charge points connect to: ws://<this PC>:{server.port}/<ChargePointId>")
    print("Close this window to stop the CSMS.")
    try:
        create_app(store, server, LOG_DIR).run(host=UI_HOST, port=args.ui_port)
    finally:
        tunnel.stop()
        server.stop()
    return 0


def _print_public(tunnel: PublicTunnel) -> None:
    """Wait briefly for the relay, so the console shows the address to enter."""
    for _ in range(50):
        status = tunnel.status()
        if status["state"] != "starting":
            break
        time.sleep(0.2)
    if status["state"] == "on":
        print(
            f"Public address (charger on a SIM): ws://{status['host']}:{status['port']}"
            "/<ChargePointId>"
        )
    else:
        print(f"Public address not open yet: {status['error'] or 'still trying'}")


if __name__ == "__main__":
    sys.exit(main())
