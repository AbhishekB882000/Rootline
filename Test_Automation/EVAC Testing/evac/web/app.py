"""The EVAC Testing web app.

Every route is wrapped: an exception becomes a JSON error (HTTP 500) and is logged; the app keeps
running. One run at a time; its events reach the browser over Server-Sent Events (/api/stream)."""
from __future__ import annotations

import functools
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Callable

from flask import Flask, Response, abort, jsonify, request, send_from_directory
from rootline_common import platform as rl_platform
from rootline_common import ui as rl_ui
from rootline_common import web as rl_web
from rootline_common.errors import DataRootNotSet, DataRootUnavailable, RootlineError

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
DATA_ROOT_FIX = DataRootNotSet().fix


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


def create_app(on_exit: Callable[[], None] | None = None) -> Flask:
    """``on_exit``: run by POST /api/shutdown (Stop in the Rootline agent) before the process ends."""
    app = Flask(__name__, static_folder=None)
    app.json.sort_keys = False                      # type: ignore[attr-defined]
    st = AppState()
    app.config["STATE"] = st
    # This API drives real chargers, so it answers only pages served from here, and POSTs must be
    # JSON [A2-003/B5-004].
    rl_web.local_only(app)

    def guarded(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        def wrapper(*a: Any, **kw: Any) -> Any:
            try:
                return fn(*a, **kw)
            except EvacError as exc:               # known problem: it already says why and how to fix it
                log.warning("route %s: %s", request.path, exc)
                return jsonify({"ok": False, "error": f"{type(exc).__name__}: {exc}",
                                "cause": exc.cause, "fix": exc.fix}), 500
            except DataRootNotSet as exc:          # no data folder: nothing was written [A1-002]
                return jsonify({"ok": False, "error": exc.message, "code": "data_root_not_set",
                                "fix": exc.fix}), 412
            except DataRootUnavailable as exc:
                return jsonify({"ok": False, "error": str(exc), "code": "data_root_unavailable",
                                "fix": exc.fix}), 412
            except Exception as exc:               # the UI must never take the app down [B5-005]
                return rl_web.error_response(exc, log)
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
        return jsonify({"ok": True, "path": str(path), "problems": problems})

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
        runner = Runner(st.catalogue, prof, bus=st.bus)   # the run's session: DataRootNotSet -> 412
        ids = data.get("ids") or None
        start_runner(runner, lambda: runner.run(ids))
        return jsonify({"ok": True, "dir": _rel(runner.run_dir), "folder": str(runner.run_dir)})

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
                        "dir": _rel(r.run_dir), "folder": str(r.run_dir),
                        "session": r.session.status if r.session is not None else None,
                        "logging_error": r.raw.last_error if r.raw is not None else None,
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
    def _rel(run_dir: Path) -> str:
        """A run folder as the page names it: <YYYY-MM>/<session> under {dataRoot}\\EVAC."""
        try:
            return str(Path(run_dir).resolve().relative_to(paths.results_root().resolve())).replace("\\", "/")
        except (ValueError, RootlineError):
            return Path(run_dir).name

    def _results_root() -> Path:
        try:
            return paths.results_root().resolve()
        except RootlineError:
            abort(404)

    def _run_path(rel: str) -> Path:
        root = _results_root()
        p = (root / str(rel)).resolve()
        if root not in p.parents or not (p / "run_state.json").exists():
            abort(404)
        return p

    @app.get("/api/runs")
    @guarded
    def api_runs() -> Any:
        running = st.runner.run_dir if st.runner is not None and st.busy else None
        try:
            data_root = str(paths.results_root().parent)
        except RootlineError:
            data_root = None
        return jsonify({"runs": list_runs(running=running)[:200], "data_root": data_root})

    @app.post("/api/run/open-folder")
    @guarded
    def api_open_folder() -> Any:
        """Open a run's folder in Explorer: {"dir": <rel>}, or the current run."""
        rel = body().get("dir")
        if rel:
            folder = _run_path(rel)
        elif st.runner is not None:
            folder = st.runner.run_dir
        else:
            return jsonify({"ok": False, "error": "no run"}), 404
        rl_platform.open_folder(folder)
        return jsonify({"ok": True, "path": str(folder)})

    def network_choice() -> dict[str, Any]:
        """The bench adapter the mock CSMS listens on (config.json, shared with the OCPP tool) [B5-003]."""
        from rootline_common import netsel
        from rootline_common.errors import RootlineError
        try:
            chosen, problem = netsel.network_settings(), None
        except RootlineError as exc:
            chosen, problem = {"csmsAdapterIp": None, "allowAllInterfaces": False}, str(exc)
        return {"adapter_ip": chosen["csmsAdapterIp"], "allow_all": chosen["allowAllInterfaces"], "problem": problem,
                "adapters": [{**a, "label": netsel.describe(a)} for a in netsel.list_adapters()]}

    @app.get("/api/network")
    @guarded
    def api_network() -> Any:
        return jsonify(network_choice())

    @app.post("/api/network")
    @guarded
    def api_network_save() -> Any:
        """{"adapter_ip": "192.168.137.1" | null, "allow_all": bool}: used from the next CSMS start."""
        from rootline_common import netsel
        data = body()
        adapter_ip, allow_all = data.get("adapter_ip"), data.get("allow_all")
        if not isinstance(allow_all, bool) or not (adapter_ip is None or isinstance(adapter_ip, str)):
            return jsonify({"ok": False, "error": "adapter_ip must be text, allow_all true or false"}), 400
        if adapter_ip and adapter_ip not in {a["ip"] for a in netsel.list_adapters()}:
            return jsonify({"ok": False, "error": f"{adapter_ip} is not an adapter of this PC"}), 400
        netsel.save_network(adapter_ip, allow_all)
        return jsonify({"ok": True, **network_choice()})

    @app.post("/api/data-root/pick")
    @guarded
    def api_pick_data_root() -> Any:
        """The page's "Choose data folder": a folder dialog on this PC, checked like the portal does."""
        try:
            chosen = rl_ui.require_data_root()
        except DataRootNotSet:
            return jsonify({"ok": False, "error": "No data folder chosen"}), 400
        except DataRootUnavailable as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        return jsonify({"ok": True, "data_root": str(chosen)})

    @app.post("/api/shutdown")
    def api_shutdown() -> Any:
        """Stop from the Rootline agent: a run in progress ends as 'aborted', then the process exits."""
        if st.runner is not None:
            st.runner.abort_session("stopped from Rootline")
        if on_exit is not None:
            on_exit()
        threading.Timer(0.3, os._exit, args=(0,)).start()
        return jsonify({"ok": True})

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
        root = _results_root()
        p = (root / rel).resolve()
        if root not in p.parents or not p.is_file():
            abort(404)
        return send_from_directory(p.parent, p.name)

    @app.get("/api/health")
    def health() -> Any:
        return jsonify({"ok": True, "version": __version__, "busy": st.busy})

    return app
