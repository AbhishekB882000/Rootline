"""EVAC Testing - entry point.

    python evac_app.py                     web UI on http://127.0.0.1:5300 (opens the browser)
    python evac_app.py --port 5301 --no-browser
    python evac_app.py --run PROFILE [--tests ID ...]   headless run of a saved profile
    python evac_app.py --validate          check the catalogue and exit
"""
from __future__ import annotations

import argparse
import logging
import socket
import sys
import threading
import webbrowser
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR))


def setup_logging() -> None:
    """The Rootline app log, %LOCALAPPDATA%\\Rootline\\Logs\\EVAC.log, and the console [B3-003]."""
    from rootline_common import applog
    try:
        applog.setup("EVAC")
    except OSError as exc:
        logging.basicConfig(level=logging.INFO)
        logging.getLogger("evac").error("file logging disabled: %s", exc)
    from rootline_common import ui as rl_ui
    from rootline_common import platform as rl_platform
    rl_platform.require_windows("EVAC Testing")  # Windows 10/11 only: a clear message elsewhere [B1-003]
    rl_ui.check_config()  # invalid config.json: message, exit 4 [B6-001]
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    logging.getLogger("websockets").setLevel(logging.WARNING)
    logging.getLogger("asyncio").setLevel(logging.CRITICAL)


def headless(profile_name: str, tests: list[str] | None) -> int:
    from rootline_common import ui
    from evac import catalogue
    from evac.core.runner import Runner
    from evac.profile import load_profile
    ui.require_data_root_console()   # no data folder: says how to set it, exit code 3
    cat = catalogue.load()
    runner = Runner(cat, load_profile(profile_name))
    try:
        runner.run(tests or None)
    finally:
        runner.shutdown()
    latest = runner.store.latest()
    counts: dict[str, int] = {}
    for r in latest.values():
        counts[r.verdict.value] = counts.get(r.verdict.value, 0) + 1
    print(f"{runner.run_dir}: {counts}")  # noqa: T201 - headless run: the result on the console is the output
    return 0


def port_taken(port: int) -> bool:
    """True when something already answers on 127.0.0.1:port. On Windows a second server can bind the
    same port without an error, and the browser may then keep talking to the old copy (old code)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


DEFAULT_PORT = 5300


def main() -> int:
    ap = argparse.ArgumentParser(description="EVAC Testing")
    ap.add_argument("--port", type=int, default=None,
                    help=f"web port (default: ports.evac in config.json, else {DEFAULT_PORT})")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--run", metavar="PROFILE")
    ap.add_argument("--tests", nargs="*")
    ap.add_argument("--validate", action="store_true")
    args = ap.parse_args()
    setup_logging()
    from evac import paths
    paths.move_out_of_install_folder()
    if args.validate:
        from evac import catalogue
        cat = catalogue.load()
        for i in cat.issues:
            print(i)  # noqa: T201 - --validate: the issue list is the output
        print(f"{len(cat.entries)} entries, {len(cat.tests)} runnable rows, {cat.error_count} errors")  # noqa: T201 - --validate output
        return 1 if cat.error_count else 0
    if args.run:
        return headless(args.run, args.tests)
    from rootline_common import config as rl_config
    args.port = rl_config.web_port("evac", args.port, DEFAULT_PORT)  # --port, config.json, default [AUDIT B2]
    if port_taken(args.port):
        logging.getLogger("evac").error(f"EVAC Testing is already running on http://127.0.0.1:{args.port}/ (another window, or an older copy).\n"
              "Close that EVAC Testing window first, then start this one again, so the page runs the current code.\n"
              f"(Or start this copy on another port: EVAC_Testing.bat --port {args.port + 1})")
        return 1
    from rootline_common import lifecycle, runinfo
    from evac.web.app import create_app
    app = None

    def on_exit() -> None:
        """Once: Stop in Rootline, Ctrl+C or closing the console. A run in progress ends 'aborted'."""
        try:
            st = app.config["STATE"] if app is not None else None
            if st is not None and st.runner is not None:
                st.runner.abort_session("EVAC closed")
        finally:
            from evac.drivers.csms_driver import close_all_tunnels
            close_all_tunnels("EVAC closed")  # no Cloudflare tunnel outlives EVAC [B5-003]
            runinfo.unregister("EVAC")

    exit_once = lifecycle.install_shutdown(on_exit)
    app = create_app(on_exit=exit_once)
    url = f"http://127.0.0.1:{args.port}/"
    runinfo.register("EVAC", url=url, shutdown_url=f"{url}api/shutdown")
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    logging.getLogger("evac").info("EVAC Testing on %s", url)
    app.run(host="127.0.0.1", port=args.port, threaded=True, use_reloader=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
