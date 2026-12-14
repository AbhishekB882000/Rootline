"""The EVAC Testing web app.

Every route is wrapped: an exception becomes a JSON error (HTTP 500) and is logged; the app keeps
running. One run at a time; its events reach the browser over Server-Sent Events (/api/stream)."""
from __future__ import annotations

import functools
import json
import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from flask import Flask, Response, abort, jsonify, request, send_from_directory

from .. import __version__, catalogue as catalogue_mod, netmode, paths
from ..core import registry
from ..core.errors import EvacError
from ..core.events import EventBus
from ..core.model import Verdict
from ..core.results import list_runs
from ..profile import (INSTRUMENT_DEFAULTS, RUN_DEFAULTS, blank, effective_limits, is_selected, list_profiles,
                       load_profile, merged, save_profile, validate)
from ..util import json_default, read_json

log = logging.getLogger(__name__)
STATIC = Path(__file__).resolve().parent / "static"
#: The only Host names this app answers to (copied from RMS/OCPP/DLB; Phase 1 moves all four
#: copies into rootline_common.web.local_only).
LOCAL_HOSTS = {"127.0.0.1", "localhost"}


class AppState:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.bus = EventBus()
        self.catalogue = catalogue_mod.load()
        self.runner: Any = None
        self.thread: threading.Thread | None = None

    def reload_catalogue(self) -> None:
        with self.lock:
            self.catalogue = catalogue_mod.load()

    @property
    def busy(self) -> bool:
        return self.thread is not None and self.thread.is_alive()


def create_app() -> Flask:
    app = Flask(__name__, static_folder=None)
    app.json.sort_keys = False                      # type: ignore[attr-defined]
    st = AppState()
    app.config["STATE"] = st

    @app.before_request
    def local_only() -> Any:
        """This API drives real chargers, so it answers only pages served from here [A2-003/B5-004]:
        the Host must be this PC (blocks DNS rebinding), any Origin must match it (blocks other
        websites), and a POST must be JSON (blocks plain HTML form posts, which skip CORS)."""
        if urlsplit(f"//{request.host}").hostname not in LOCAL_HOSTS:
            return jsonify({"ok": False, "error": "Forbidden"}), 403
        origin = request.headers.get("Origin")
        if origin and urlsplit(origin).netloc != request.host:
            return jsonify({"ok": False, "error": "Forbidden"}), 403
        if request.method == "POST" and not request.is_json:
            return jsonify({"ok": False, "error": "Expected application/json"}), 415
        return None

    def guarded(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        def wrapper(*a: Any, **kw: Any) -> Any:
            try:
                return fn(*a, **kw)
            except EvacError as exc:               # known problem: it already says why and how to fix it
                log.warning("route %s: %s", request.path, exc)
                return jsonify({"ok": False, "error": f"{type(exc).__name__}: {exc}",
                                "cause": exc.cause, "fix": exc.fix}), 500
            except Exception:                      # the UI must never take the app down
                incident = uuid.uuid4().hex[:8]    # the trace goes to the log only, never to the browser [B5-005]
                log.exception("route %s failed (incident %s)", request.path, incident)
                return jsonify({"ok": False, "error": "Unexpected error", "incident": incident,
                                "fix": f"Send the EVAC log with incident {incident} to the Rootline owner."}), 500
        return wrapper

    def body() -> dict[str, Any]:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

    # ------------------------------------------------------------------ static
    @app.get("/")
    def index() -> Any:
        return send_from_directory(STATIC, "index.html")

    @app.get("/static/<path:name>")
    def static_file(name: str) -> Any:
        return send_from_directory(STATIC, name)

    # ------------------------------------------------------------------ catalogue
    @app.get("/api/catalogue")
    @guarded
    def api_catalogue() -> Any:
        cat = st.catalogue
        tests = [t.summary() for t in cat.entries]
        children = {}
        for t in cat.tests:
            if t.parent:
                children.setdefault(t.parent, []).append({"id": t.id, "name": t.name, "enabled_default": t.enabled_default})
        return jsonify({"version": __version__, "schema_version": cat.schema_version, "spec_version": cat.spec_version,
                        "variants": cat.variants, "groups": cat.groups, "tests": tests, "children": children,
                        "limits": {k: v.to_dict() for k, v in cat.limits.items()},
                        "instruments": cat.instruments, "instrument_defaults": INSTRUMENT_DEFAULTS,
                        "run_defaults": RUN_DEFAULTS, "cfg_keys": cat.cfg_keys(),
                        "issues": [i.to_dict() for i in cat.issues],
                        "vocabulary": registry.vocabulary()})

    @app.post("/api/catalogue/reload")
    @guarded
    def api_reload() -> Any:
        if st.busy:
            return jsonify({"ok": False, "error": "a run is in progress"}), 409
        st.reload_catalogue()
        return jsonify({"ok": True, "errors": st.catalogue.error_count})

    # ------------------------------------------------------------------ profiles
    @app.get("/api/profiles")
    @guarded
    def api_profiles() -> Any:
        return jsonify({"profiles": list_profiles()})

    @app.get("/api/profiles/<name>")
    @guarded
    def api_profile(name: str) -> Any:
        return jsonify(load_profile(name))

    @app.post("/api/profiles/<name>")
    @guarded
    def api_profile_save(name: str) -> Any:
        prof = merged(body())
        problems = validate(prof, st.catalogue)
        hard = [p for p in problems if p.startswith("limits.")]
        if hard:
            return jsonify({"ok": False, "problems": problems}), 400
        path = save_profile(name, prof)
        return jsonify({"ok": True, "path": str(path.relative_to(paths.APP_DIR)), "problems": problems})

    @app.post("/api/profile/check")
    @guarded
    def api_profile_check() -> Any:
        """Problems + per-test applicability (greyed out with the reason) for the edited profile."""
        prof = merged(body())
        cat = st.catalogue
        problems = validate(prof, cat)
        flags = cat.variant_flags(prof.get("variant", "")) if prof.get("variant") in cat.variants else {}
        limits = effective_limits(prof, cat)
        rows = {}
        try:
            mode = netmode.net_mode(prof.get("cfg") or {})
        except Exception:
            mode = "wifi"
        for t in cat.entries + [x for x in cat.tests if x.parent]:
            reason = ""
            missing = [r for r in t.requires_for(mode) if not flags.get(r)]
            if not t.runs_in(mode):
                missing = ["net_mode"]
                reason = (f"skipped: runs on {' / '.join(netmode.LABELS[m] for m in t.network)} only; "
                          f"OCPP network is {netmode.LABELS[mode]}")
            elif missing:
                reason = f"not on {prof.get('variant')}: needs {', '.join(missing)}"
            elif t.errors:
                reason = "catalogue: " + t.errors[0].message
            else:
                need_cfg = [k for k in sorted(t.cfg_keys) if (prof.get("cfg") or {}).get(k) is None]
                need_lim = [k for k in sorted(t.limit_keys) if limits.get(k) is None]
                if need_cfg or need_lim:
                    reason = "fill " + ", ".join([f"cfg.{k}" for k in need_cfg] + [f"limits.{k}" for k in need_lim])
            rows[t.id] = {"applicable": not missing and not t.errors, "reason": reason,
                          "selected": is_selected(prof, t)}
        return jsonify({"problems": problems, "tests": rows, "flags": flags, "net_mode": mode})

    @app.get("/api/ports")
    @guarded
    def api_ports() -> Any:
        """COM ports on this PC (USB-serial for UART, USB-RS485 for the meter) as suggestions."""
        try:
            from serial.tools import list_ports
            ports = [{"device": p.device, "description": p.description or ""} for p in list_ports.comports()]
        except Exception:
            ports = []
        ports.sort(key=lambda p: (len(p["device"]), p["device"]))
        return jsonify({"ports": ports})

    @app.post("/api/discover/<name>")
    @guarded
    def api_discover(name: str) -> Any:
        """The Scan button on an instrument card: what can be picked on this PC."""
        from ..drivers.discover import discover
        return jsonify(discover(name, dict(body().get("settings") or {})))

    @app.post("/api/instrument/test")
    @guarded
    def api_instrument_test() -> Any:
        data = body()
        name = str(data.get("name") or "")
        settings = dict(data.get("settings") or {})
        from ..clock import Clock
        from ..core.context import RunContext
        from ..core.prompts import PromptBroker
        from ..drivers.base import test_instrument
        prof = merged(data.get("profile") or blank())
        clock = Clock(1.0)
        bus = EventBus(clock=clock)
        rc = RunContext(st.catalogue, prof if prof.get("variant") else {**prof, "variant": next(iter(st.catalogue.variants))},
                        clock=clock, bus=bus, prompts=PromptBroker(bus, clock, 30))
        if settings.get("impl") in ("manual", "ui", "sim"):
            return jsonify({"ok": True, "message": f"{name}: {settings.get('impl')} needs no connection"})
        ok, msg = test_instrument(rc, name, settings)
        return jsonify({"ok": ok, "message": msg})

    # ------------------------------------------------------------------ run control
    def start_runner(runner: Any, target: Callable[[], None]) -> None:
        st.runner = runner

        def go() -> None:
            try:
                target()
            except Exception as exc:
                log.exception("run thread")
                st.bus.publish("alert", {"level": "danger", "text": f"run ended with an error: {exc}"})
            finally:
                try:
                    runner.shutdown()
                except Exception:
                    log.exception("shutdown")
        st.thread = threading.Thread(target=go, name="evac-run", daemon=True)
        st.thread.start()

    @app.post("/api/run/start")
    @guarded
    def api_run_start() -> Any:
        if st.busy:
            return jsonify({"ok": False, "error": "a run is already in progress"}), 409
        data = body()
        prof = merged(data.get("profile") or {})
        problems = validate(prof, st.catalogue)
        if problems:
            return jsonify({"ok": False, "problems": problems}), 400
        from ..core.runner import Runner
        runner = Runner(st.catalogue, prof, bus=st.bus)
        ids = data.get("ids") or None
        start_runner(runner, lambda: runner.run(ids))
        return jsonify({"ok": True, "dir": str(runner.run_dir.relative_to(paths.RESULTS_DIR)).replace("\\", "/")})

    @app.post("/api/run/<action>")
    @guarded
    def api_run_action(action: str) -> Any:
        r = st.runner
        if r is None:
            return jsonify({"ok": False, "error": "no run"}), 404
        if action == "pause":
            r.pause()
        elif action == "resume":
            r.resume_run()
        elif action == "stop":
            r.stop()
        else:
            abort(404)
        return jsonify({"ok": True})

    @app.post("/api/retest")
    @guarded
    def api_retest() -> Any:
        if st.busy:
            return jsonify({"ok": False, "error": "a run is in progress"}), 409
        data = body()
        run_dir = data.get("dir")
        from ..core.runner import Runner, resume
        if run_dir:
            runner = resume(_run_path(run_dir), st.catalogue, st.bus)
        elif st.runner is not None:
            runner = Runner(st.catalogue, st.runner.profile, run_dir=st.runner.run_dir, bus=st.bus)
        else:
            return jsonify({"ok": False, "error": "choose a run"}), 400
        mode = str(data.get("mode") or "failed")
        ids = data.get("ids") or []
        start_runner(runner, lambda: runner.retest(mode, ids))
        return jsonify({"ok": True})

    @app.post("/api/runs/resume")
    @guarded
    def api_resume() -> Any:
        if st.busy:
            return jsonify({"ok": False, "error": "a run is in progress"}), 409
        from ..core.runner import resume
        runner = resume(_run_path(body().get("dir", "")), st.catalogue, st.bus)
        plan = runner.store.state.get("plan")
        start_runner(runner, lambda: runner.run(plan, resume=True))
        return jsonify({"ok": True})

    @app.get("/api/run/status")
    @guarded
    def api_status() -> Any:
        r = st.runner
        if r is None:
            return jsonify({"status": "idle", "busy": False})
        latest = r.store.latest()
        counts: dict[str, int] = {}
        for res in latest.values():
            counts[res.verdict.value] = counts.get(res.verdict.value, 0) + 1
        return jsonify({"status": r.status, "busy": st.busy, "current": r.current_id,
                        "paused": r.rc.pause_event.is_set(), "counts": counts,
                        "planned": len(r.store.state.get("plan") or []),
                        "dir": str(r.run_dir.relative_to(paths.RESULTS_DIR)).replace("\\", "/"),
                        "simulated": r.sim, "prompts": r.prompts.pending(), "instruments": r.rc.drivers.status(),
                        "seq": st.bus.last_seq, "watchdog": (r.watchdog.trips if r.watchdog else [])})

    @app.post("/api/prompt/<int:pid>")
    @guarded
    def api_prompt(pid: int) -> Any:
        r = st.runner
        if r is None or not r.prompts.answer(pid, body()):
            return jsonify({"ok": False, "error": "no such prompt"}), 404
        return jsonify({"ok": True})

    @app.get("/api/events")
    @guarded
    def api_events() -> Any:
        since = int(request.args.get("since", 0))
        chans = request.args.get("ch")
        events = st.bus.since(since, limit=int(request.args.get("limit", 2000)), timeout=float(request.args.get("wait", 0)),
                              channels=set(chans.split(",")) if chans else None)
        return Response(json.dumps({"events": events, "last": st.bus.last_seq}, default=json_default),
                        mimetype="application/json")

    @app.get("/api/stream")
    def api_stream() -> Any:
        since = int(request.args.get("since", st.bus.last_seq))

        def gen() -> Any:
            last = since
            while True:
                try:
                    events = st.bus.since(last, limit=500, timeout=15)
                except Exception:
                    events = []
                if events:
                    last = events[-1]["seq"]
                    yield f"data: {json.dumps(events, default=json_default)}\n\n"
                else:
                    yield ": keep-alive\n\n"
        return Response(gen(), mimetype="text/event-stream", headers={"Cache-Control": "no-cache"})

    # ------------------------------------------------------------------ results
    def _run_path(rel: str) -> Path:
        p = (paths.RESULTS_DIR / str(rel)).resolve()
        if paths.RESULTS_DIR.resolve() not in p.parents or not (p / "run_state.json").exists():
            abort(404)
        return p

    @app.get("/api/runs")
    @guarded
    def api_runs() -> Any:
        return jsonify({"runs": list_runs()[:200]})

    @app.get("/api/runs/<path:rel>/results")
    @guarded
    def api_run_results(rel: str) -> Any:
        d = _run_path(rel)
        rows = read_json(d / "results.json", []) or []
        slim = [{k: r.get(k) for k in ("id", "name", "group", "level", "verdict", "reason", "attempt", "retest", "parent",
                                       "trigger", "duration_s", "simulated")} | {
                    "judges": r.get("judges", []), "notes": r.get("notes", [])[:10]} for r in rows]
        files = sorted(f.name for f in d.iterdir() if f.is_file())
        return jsonify({"state": read_json(d / "run_state.json", {}), "results": slim, "files": files})

    @app.get("/files/<path:rel>")
    def run_file(rel: str) -> Any:
        p = (paths.RESULTS_DIR / rel).resolve()
        if paths.RESULTS_DIR.resolve() not in p.parents or not p.is_file():
            abort(404)
        return send_from_directory(p.parent, p.name)

    @app.get("/api/health")
    def health() -> Any:
        return jsonify({"ok": True, "version": __version__, "busy": st.busy})

    return app
