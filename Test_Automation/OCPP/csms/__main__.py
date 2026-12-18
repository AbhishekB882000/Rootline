"""Start the test CSMS: python -m csms"""

from __future__ import annotations

import argparse
import json
import logging
import socket
import sys
import threading
import time
import urllib.request
import webbrowser

from csms import files
from csms.server import CsmsServer
from csms.state import DEFAULT_SETTINGS, Store
from csms.tunnel import PublicTunnel
from csms.web import create_app

LOGGER = logging.getLogger("csms")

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
    """Library and server errors, and the network log, go to the Rootline app log
    (%LOCALAPPDATA%\\Rootline\\Logs\\OCPP.log): the screen shows the messages."""
    from rootline_common import applog

    try:
        applog.setup(files.CODE)
    except OSError as error:
        logging.basicConfig(level=logging.WARNING)
        logging.getLogger("csms").error("File logging disabled: %s", error)
    from rootline_common import ui as rl_ui

    from rootline_common import platform as rl_platform

    rl_platform.require_windows("OCPP Test CSMS")  # [B1-003]
    rl_ui.check_config()  # invalid config.json: message, exit 4 [B6-001]
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    logging.getLogger("websockets").setLevel(logging.WARNING)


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
            LOGGER.warning("Already running at %s", url)
            if not args.no_browser:
                webbrowser.open(url)
            return 0
        LOGGER.error("Port %s is used by another program. Use --ui-port.", args.ui_port)
        return 1

    _log_to_file()
    files.move_out_of_install_folder([*DEFAULT_SETTINGS, "next_transaction_id"])
    store = Store()
    server = CsmsServer(store, port=args.ws_port or store.setting("ws_port"))
    try:
        server.start()
    except OSError as error:
        LOGGER.error(
            "Can't listen for charge points on port %s: %s. Another CSMS may be "
            "running. Use --ws-port to choose another port.",
            server.port,
            error,
        )
        return 1

    # Public address for chargers that can't reach this PC (on a SIM). Started from the
    # screen; if it was on when the CSMS last closed, it is reopened on the same port.
    tunnel = PublicTunnel(
        server.port,
        on_port=lambda port: store.update_settings({"public_port": port}),
        on_event=store.net_event,
        # bore.pub unreachable (its DNS failed for everyone on 2026-12-16): use a
        # Cloudflare quick tunnel instead, wss://<random>.trycloudflare.com
        fallback=_quick_tunnel,
    )
    server.tunnel = tunnel
    if args.public or store.setting("public_enabled"):
        store.update_settings({"public_enabled": True})
        tunnel.start(store.setting("public_port"))
        _print_public(tunnel)

    from rootline_common import lifecycle, runinfo

    def on_exit() -> None:
        """Once, from whichever comes first: Stop in Rootline, Ctrl+C, closing the
        console window, or the screen's server ending."""
        try:
            store.shutdown("CSMS closed")
            tunnel.stop()
            server.stop()
        finally:
            runinfo.unregister(files.CODE)

    exit_once = lifecycle.install_shutdown(on_exit)
    runinfo.register(files.CODE, url=url, shutdown_url=f"{url}/api/shutdown")
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    LOGGER.info("Screen: %s", url)
    LOGGER.info(
        "Charge points connect to: ws://<bench adapter>:%s/<ChargePointId>", server.port
    )
    LOGGER.info("Close this window to stop the CSMS.")
    try:
        create_app(store, server, on_exit=exit_once).run(
            host=UI_HOST, port=args.ui_port
        )
    finally:
        exit_once()
    return 0


def _quick_tunnel():
    from rootline_common.quick_tunnel import QuickTunnel

    return QuickTunnel()


def _print_public(tunnel: PublicTunnel) -> None:
    """Wait briefly for the relay, so the console shows the address to enter."""
    for _ in range(50):
        status = tunnel.status()
        if status["state"] != "starting":
            break
        time.sleep(0.2)
    if status["state"] == "on" and status.get("scheme") == "wss":
        LOGGER.info(
            "Public address (charger on a SIM): wss://%s/<ChargePointId>",
            status["host"],
        )
    elif status["state"] == "on":
        LOGGER.info(
            "Public address (charger on a SIM): ws://%s:%s/<ChargePointId>",
            status["host"],
            status["port"],
        )
    else:
        LOGGER.warning(
            "Public address not open yet: %s", status["error"] or "still trying"
        )


if __name__ == "__main__":
    sys.exit(main())
