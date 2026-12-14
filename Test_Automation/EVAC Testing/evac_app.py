"""EVAC Testing - entry point.

    python evac_app.py                     web UI on http://127.0.0.1:5300 (opens the browser)
    python evac_app.py --port 5301 --no-browser
    python evac_app.py --run PROFILE [--tests ID ...]   headless run of a saved profile
    python evac_app.py --validate          check the catalogue and exit
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import socket
import sys
import threading
import webbrowser
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR))


def setup_logging() -> None:
    (APP_DIR / "logs").mkdir(exist_ok=True)
    fh = logging.handlers.RotatingFileHandler(APP_DIR / "logs" / "evac.log", maxBytes=2_000_000, backupCount=3,
                                              encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.StreamHandler(), fh])
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    logging.getLogger("websockets").setLevel(logging.WARNING)
    logging.getLogger("asyncio").setLevel(logging.CRITICAL)


def headless(profile_name: str, tests: list[str] | None) -> int:
    from evac import catalogue
    from evac.core.runner import Runner
    from evac.profile import load_profile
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
    print(f"{runner.run_dir}: {counts}")
    return 0


def port_taken(port: int) -> bool:
    """True when something already answers on 127.0.0.1:port. On Windows a second server can bind the
    same port without an error, and the browser may then keep talking to the old copy (old code)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main() -> int:
    ap = argparse.ArgumentParser(description="EVAC Testing")
    ap.add_argument("--port", type=int, default=5300)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--run", metavar="PROFILE")
    ap.add_argument("--tests", nargs="*")
    ap.add_argument("--validate", action="store_true")
    args = ap.parse_args()
    setup_logging()
    if args.validate:
        from evac import catalogue
        cat = catalogue.load()
        for i in cat.issues:
            print(i)
        print(f"{len(cat.entries)} entries, {len(cat.tests)} runnable rows, {cat.error_count} errors")
        return 1 if cat.error_count else 0
    if args.run:
        return headless(args.run, args.tests)
    if port_taken(args.port):
        print(f"EVAC Testing is already running on http://127.0.0.1:{args.port}/ (another window, or an older copy).\n"
              "Close that EVAC Testing window first, then start this one again, so the page runs the current code.\n"
              f"(Or start this copy on another port: EVAC_Testing.bat --port {args.port + 1})")
        return 1
    from evac.web.app import create_app
    app = create_app()
    url = f"http://127.0.0.1:{args.port}/"
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    logging.getLogger("evac").info("EVAC Testing on %s", url)
    app.run(host="127.0.0.1", port=args.port, threaded=True, use_reloader=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
