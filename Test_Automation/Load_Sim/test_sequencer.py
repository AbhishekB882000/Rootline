"""AC charger test for Load_Sim: step / random sequences on the module, with a CSV data log.

SMR commands only, LOAD mode (operator, 2026-11-13). A DC source feeds the module's DC
side; the module inverts it onto the AC bus (grid present) that feeds the charger's AC
input. A point (V, I) becomes the module's cut-off voltage and sink current. Start: load
mode, first point, ON; OFF at the end, on Stop or on any alarm.

A sequence:

  step     V and I walk from min to max by their step sizes together (a step of 0
           holds that value at its min); the run has as many points as the longer
           of the two walks.
  random   N points per loop, each V and I drawn uniformly from its range
           (0.1 resolution), new draws every loop.

Each point is held for `dwell_s`; samples are written every `sample_s` to
<log folder>/tests/ac_<YYYYmmdd_HHMMSS>_NNN.csv (parts of 500,000 rows, flushed every
row). The whole plan repeats `loops` times, or until Stop with `repeat`.

A fault switches the module OFF and holds the test, which goes on with the same point once the
cause is gone (recovery.py). After a restart of the app it goes on with the first point that was
not completed.
"""
from __future__ import annotations

import logging
import random
import threading
import time
import traceback
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Tuple

from rootline_common import timeutil

import can_hold
import logfile
import recovery as R
import smr_can as SMR
from datafiles import RotatingCsv, unique_stem

log = logging.getLogger(__name__)

DEFAULTS: Dict[str, Any] = {
    "v_min": 300.0, "v_max": 400.0, "v_step": 50.0,
    "i_min": 5.0, "i_max": 20.0, "i_step": 5.0,
    "pattern": "step",            # "step" | "random"
    "random_points": 5,           # points per loop when random
    "dwell_s": 30.0, "loops": 1, "sample_s": 1.0,
    "repeat": False,              # True: loop until Stop, whatever `loops` says
}


def _steps(lo: float, hi: float, step: float) -> List[float]:
    if step <= 0:
        return [lo]
    n = int((hi - lo) / step + 1e-9) + 1
    out = [round(lo + k * step, 3) for k in range(n)]
    if out[-1] < hi - 1e-9:
        out.append(hi)            # always reach max
    return out


def plan(cfg: Dict[str, Any], rng: Optional[random.Random] = None) -> List[Tuple[float, float]]:
    """The (V, I) points of ONE loop."""
    if cfg["pattern"] == "random":
        rng = rng or random.Random()
        return [(round(rng.uniform(cfg["v_min"], cfg["v_max"]), 1),
                 round(rng.uniform(cfg["i_min"], cfg["i_max"]), 1))
                for _ in range(int(cfg["random_points"]))]
    vs = _steps(cfg["v_min"], cfg["v_max"], cfg["v_step"])
    is_ = _steps(cfg["i_min"], cfg["i_max"], cfg["i_step"])
    n = max(len(vs), len(is_))
    return [(vs[min(k, len(vs) - 1)], is_[min(k, len(is_) - 1)]) for k in range(n)]


def check_shape(cfg: Dict[str, Any]) -> str:
    """Range / step / timing sanity, before any hardware limits."""
    if cfg["pattern"] not in ("step", "random"):
        return "Pattern must be 'step' or 'random'."
    for a, b, name in (("v_min", "v_max", "Voltage"), ("i_min", "i_max", "Current")):
        if cfg[a] < 0 or cfg[b] < 0:
            return f"{name} range can't be negative."
        if cfg[a] > cfg[b]:
            return f"{name}: min must not be above max."
    if cfg["v_min"] <= 0:
        return "Voltage min must be above 0."
    if cfg["pattern"] == "step" and (cfg["v_step"] < 0 or cfg["i_step"] < 0):
        return "Steps can't be negative (0 = hold at min)."
    if cfg["pattern"] == "random" and not 1 <= int(cfg["random_points"]) <= 1000:
        return "Random points per loop must be 1-1000."
    if cfg["dwell_s"] < 1:
        return "Hold time per point must be at least 1 s."
    if not 1 <= int(cfg["loops"]) <= 10000:
        return "Loops must be 1-10000."
    if not 0.2 <= cfg["sample_s"] <= cfg["dwell_s"]:
        return "Sample interval must be 0.2 s up to the hold time."
    if cfg["pattern"] == "step" and len(plan(cfg)) > 1000:
        return "That's more than 1000 points per loop; use bigger steps."
    return ""


class TestRun(R.HeldRun):
    """One running (or finished) AC test. The app keeps the last one for the screen."""

    kind = "ac"
    session_kind = "test"

    def __init__(self, cfg: Dict[str, Any], sim: Any, restore: Optional[Dict[str, Any]] = None) -> None:
        self.cfg, self.sim = {**DEFAULTS, **cfg}, sim
        self.state = "starting"        # starting / running / can_lost / recovering / done / stopped / aborted
        self._init_recovery(restore)
        saved = restore or {}
        self._next_loop, self._next_step = int(saved.get("loop", 1)), int(saved.get("step", 1))
        self._points: List[Tuple[float, float]] = [(p[0], p[1]) for p in saved.get("points") or []]   # this loop's
        self._committed: Dict[str, Any] = {}
        self.message = ""
        self.loop, self.step = (self._next_loop, self._next_step) if restore else (0, 0)
        self.points_per_loop = len(plan(cfg)) if cfg["pattern"] == "step" else int(cfg["random_points"])
        self.set_v = self.set_a = None
        self.t0 = time.monotonic() - float(saved.get("elapsed_s", 0.0))
        self.samples = int(saved.get("samples", 0))
        self.csv_error = ""
        self.recent: Deque[Dict[str, Any]] = deque(maxlen=12)
        self.csv_path = ""
        self.pdf_path = self.pdf_error = ""
        self._csv: Optional[RotatingCsv] = None
        self._started = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="test-ac", daemon=True)

    # -- control ------------------------------------------------------------
    def start(self) -> None:
        # In the Rootline session folder; a resumed run goes on in its own folder (its session is
        # reopened), or, if that folder is gone, in the current session.
        saved = (self.restore or {}).get("csv")
        here = self.sim.session_folder()
        stem = saved["stem"] if saved else unique_stem(here, "ac_test")
        try:
            self._csv = RotatingCsv(saved["folder"] if saved else here, stem, self._header(), resume=saved)
        except OSError:
            if not saved:
                raise
            self._csv = RotatingCsv(here, stem, self._header(), resume=saved)    # its folder is gone
        self.csv_path = self._csv.path
        self._commit()
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=10)

    # -- the run ------------------------------------------------------------
    def _run(self) -> None:
        rng = random.Random()
        try:
            self._record(f"{'resumed' if self.restore is not None else 'started'}: {self.cfg['pattern']}, "
                         f"{self.points_per_loop} point(s), loops: {self._loops_text()}, {self.cfg['dwell_s']:g} s each")
            if self.restore is not None and not self._hold(R.Fault(R.COMMUNICATION, "restart", "Going on after a restart.")):
                return
            self.state = "running"
            while self.cfg["repeat"] or self._next_loop <= int(self.cfg["loops"]):
                self.loop = self._next_loop
                if not self._points:
                    self._points = plan(self.cfg, rng)
                    self._commit()
                while self._next_step <= len(self._points):
                    self.step = self._next_step
                    if not self._hold_point(*self._points[self.step - 1]):
                        self._finish("stopped", self._stopped_text())
                        return
                    self._next_step += 1              # this point is done: a restart never repeats it
                    self._commit()
                self._points, self._next_loop, self._next_step = [], self._next_loop + 1, 1
                self._commit()
            self._finish("done", f"Finished: {self.loop} loop(s), {self.samples} samples.")
        except Exception as exc:                      # a bug outside a point: the app starts the run again
            self._finish("aborted", f"test error: {type(exc).__name__}: {exc}")
            self.sim.events.write(self.session_kind, self.where(), "Unexpected exception", traceback.format_exc())
        finally:
            # Switch off FIRST, then say the test is over: the screen must never show
            # "Finished" while the module is still on.
            self.outcome = self._safe_off()
            self._back_to_load()
            self._csv.close()
            self._publish_end()
            self._note(f"Data: {self.csv_path}")
            self._write_pdf()

    def _hold_point(self, v: float, a: float) -> bool:
        """Hold one point for its full time; after a fault, recover and hold it in full again.
        False = stopped by the operator."""
        while not self._stop.is_set():
            try:
                self._apply(v, a)
                end = time.monotonic() + self.cfg["dwell_s"]
                while time.monotonic() < end:
                    if self._stop.wait(min(self.cfg["sample_s"], max(0.0, end - time.monotonic()))):
                        return False
                    fault = self._health()
                    if fault is None or not can_hold.down(self.sim.bus):      # no rows while CAN is down
                        self._log_sample()
                    if fault is not None:
                        raise fault
                    self._check_load_on(self.set_a)
                return True
            except Exception as exc:
                if self._stop.is_set() or not self._hold(R.classify(exc, can_hold.down(self.sim.bus))):
                    return False
                self._started = False                 # mode, this point, ON again, as at the start
                self._record(f"resuming: the point is held for its full {self.cfg['dwell_s']:g} s again.")
        return False

    def _log_sample(self) -> None:
        """A full or unplugged disk must not end the test."""
        row = self._sample()
        try:
            self._csv.write(row)                      # a write error is counted there (and marks the session failed)
            self.csv_path = self._csv.path            # changes when a new part starts
            failing = self._csv.failing
            error = self._csv.last_error
        except OSError as exc:                        # a write error RotatingCsv did not catch: counted here
            logfile.write_failed("AC test CSV", exc)
            failing, error = True, str(exc)
        except ValueError as exc:                     # a value the csv module can't write
            failing, error = True, str(exc)
        if failing:
            if not self.csv_error:
                self._record(f"LOGGING FAILED: the CSV cannot be written ({error}); the test goes on and keeps trying.")
            self.csv_error = error
        else:
            self.csv_error = ""

    # -- after a restart of the app -------------------------------------------
    def _commit(self) -> None:
        """The next point to do (every point before it is complete)."""
        self._committed = {"loop": self._next_loop, "step": self._next_step, "points": [list(p) for p in self._points]}

    def progress(self) -> Dict[str, Any]:
        return {**super().progress(), **self._committed, "samples": self.samples,
                "elapsed_s": time.monotonic() - self.t0, "csv": self._csv.state() if self._csv else None}

    def where(self) -> str:
        return f"loop {self.loop}/{self._loops_text()}, point {self.step}/{self.points_per_loop}"

    def _loops_text(self) -> str:
        return "until stopped" if self.cfg["repeat"] else str(self.cfg["loops"])

    def _write_pdf(self) -> None:
        """The session PDF next to the CSV (pdf_report). A failure is logged, never raised."""
        try:
            import pdf_report
            self.pdf_path, self.pdf_error = pdf_report.ac_test_report(self)
        except Exception as exc:
            self.pdf_path, self.pdf_error = "", f"PDF summary failed: {exc}"
        self._note(f"PDF summary: {self.pdf_path}" if self.pdf_path else self.pdf_error)

    def _note(self, text: str) -> None:
        try:
            self.sim.bus._note("AC test: " + text, "SYS")
        except Exception:
            log.debug("the note is for the screen log only", exc_info=True)  # reviewed

    # -- applying a point ---------------------------------------------------
    def _apply(self, v: float, a: float) -> None:
        self.set_v, self.set_a = v, a
        s = self.sim.bus
        if not self._started:                        # mode first, while still OFF
            s.set_mode(SMR.MODE_INVERTER)
        s.set_cutoff(v)
        s.set_current(a)
        if not self._started:                        # then ON, once
            s.power(True)
            self._started = True
        self._note(f"loop {self.loop}/{self._loops_text()}, point {self.step}/{self.points_per_loop}: "
                   f"{v:g} V / {a:g} A")

    def _back_to_load(self) -> None:
        """After OFF: forget the set-points, so a later manual Power ON needs a fresh Apply."""
        s = self.sim.bus
        if not s.connected:
            return
        try:
            s.set_mode(SMR.MODE_INVERTER)
        except Exception:
            log.debug("inverter mode at cleanup: the module is already OFF", exc_info=True)  # reviewed
        s.commanded_mode = None
        s.setpoints = {}

    def _health(self) -> Optional[R.RunFault]:
        """Why the module must go OFF now, or None."""
        snap = self.sim.bus.snapshot()
        bad = [f["label"] for f in snap["flags"] if f["sev"] == "critical"]
        if not snap["connected"]:
            return R.RunFault("The CAN channel was closed (Disconnect pressed?).", R.COMMUNICATION, "can")
        if not snap["answering"]:
            return R.RunFault("The module stopped answering.", R.COMMUNICATION, "can")
        if bad:
            return R.RunFault(f"Module alarm: {', '.join(bad)}.", R.alarm_category(bad), "alarm")
        return None

    # -- logging ------------------------------------------------------------
    @staticmethod
    def _header() -> List[str]:
        return ["time", "elapsed_s", "loop", "point", "set_v", "set_a",
                "dc_v", "dc_a", "ac_w", "on", "alarms"]

    def _sample(self) -> List[Any]:
        now = time.monotonic()
        self.samples += 1
        snap = self.sim.bus.snapshot()
        v = snap["values"]
        row: List[Any] = [timeutil.now().strftime("%H:%M:%S"), round(now - self.t0, 1), self.loop, self.step,
                          self.set_v, self.set_a, v.get("dc_v", ""), v.get("dc_a", ""), v.get("ac_w", ""),
                          int(bool(snap["commanded_on"])), "; ".join(f["label"] for f in snap["flags"])]
        dc_v = v.get("dc_v") if isinstance(v.get("dc_v"), float) else 0.0
        dc_a = abs(v.get("dc_a") or 0.0)
        self.recent.append({"t": time.strftime("%H:%M:%S"), "loop": self.loop, "point": self.step,  # display-only
                            "set_v": self.set_v, "set_a": self.set_a, "meas_v": round(dc_v, 1),
                            "meas_a": round(dc_a, 2), "power_w": round(dc_v * dc_a, 1),
                            "extra": f"AC out {abs(v.get('ac_w') or 0.0) / 1000:.2f} kW"})
        return row

    # -- state --------------------------------------------------------------
    def snapshot(self) -> Dict[str, Any]:
        loops = int(self.cfg["loops"])
        total = 0 if self.cfg["repeat"] else loops * self.points_per_loop
        done_pts = 0 if self.loop == 0 else (self.loop - 1) * self.points_per_loop + self.step
        if self.state == "done":
            done_pts = total
        return {"kind": self.kind, "state": self.state, "active": self.active, "message": self.message,
                "loop": self.loop, "loops": loops, "repeat": self.cfg["repeat"], "point": self.step, "points": self.points_per_loop,
                "progress": round(100 * done_pts / total) if total else 0,
                "set_v": self.set_v, "set_a": self.set_a,
                "elapsed_s": round(time.monotonic() - self.t0), "samples": self.samples,
                "csv": self.csv_path, "pdf": self.pdf_path, "pdf_error": self.pdf_error, "csv_parts": len(self._csv.paths) if self._csv else 0,
                "csv_low_disk": bool(self._csv and self._csv.low_disk),
                "recent": list(self.recent)[::-1], "cfg": self.cfg, "recovery": self.recovery.snapshot(),
                "csv_error": self.csv_error, "outcome": self.outcome}
