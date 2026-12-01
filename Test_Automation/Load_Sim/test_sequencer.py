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
row). The whole plan repeats `loops` times.
"""
from __future__ import annotations

import random
import threading
import time
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Tuple

import can_hold
import logfile
import smr_can as SMR
from datafiles import RotatingCsv

DEFAULTS: Dict[str, Any] = {
    "v_min": 300.0, "v_max": 400.0, "v_step": 50.0,
    "i_min": 5.0, "i_max": 20.0, "i_step": 5.0,
    "pattern": "step",            # "step" | "random"
    "random_points": 5,           # points per loop when random
    "dwell_s": 30.0, "loops": 1, "sample_s": 1.0,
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


class TestRun:
    """One running (or finished) AC test. The app keeps the last one for the screen."""

    kind = "ac"

    def __init__(self, cfg: Dict[str, Any], sim: Any) -> None:
        self.cfg, self.sim = cfg, sim
        self.state = "starting"        # starting / running / can_lost / done / stopped / aborted
        self.can = can_hold.CanHold()  # CAN lost mid-test: hold, then resume (can_hold.py)
        self.message = ""
        self.loop = self.step = 0
        self.points_per_loop = len(plan(cfg)) if cfg["pattern"] == "step" else int(cfg["random_points"])
        self.set_v = self.set_a = None
        self.t0 = time.monotonic()
        self.samples = 0
        self.recent: Deque[Dict[str, Any]] = deque(maxlen=12)
        self.csv_path = ""
        self.pdf_path = self.pdf_error = ""
        self._csv: Optional[RotatingCsv] = None
        self._result: Optional[Tuple[str, str]] = None
        self._started = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="test-ac", daemon=True)

    # -- control ------------------------------------------------------------
    def start(self) -> None:
        self._csv = RotatingCsv(logfile.sub("tests"), f"ac_{time.strftime('%Y%m%d_%H%M%S')}", self._header())
        self.csv_path = self._csv.path
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)

    @property
    def active(self) -> bool:
        return self.state in ("starting", "running", "can_lost")

    # -- the run ------------------------------------------------------------
    def _run(self) -> None:
        rng = random.Random()
        try:
            self.state = "running"
            for loop in range(1, int(self.cfg["loops"]) + 1):
                self.loop = loop
                for step, (v, a) in enumerate(plan(self.cfg, rng), 1):
                    if self._stop.is_set():
                        self._finish("stopped", "Stopped by the operator.")
                        return
                    self.step = step
                    self._apply(v, a)
                    end = time.monotonic() + self.cfg["dwell_s"]
                    while time.monotonic() < end:
                        if self._stop.wait(min(self.cfg["sample_s"], max(0.0, end - time.monotonic()))):
                            break
                        why = self._health()
                        if why and can_hold.down(self.sim.bus):
                            if not self._hold_for_can(why):
                                self._finish("stopped", f"Ended by the operator while waiting for CAN ({why})")
                                return
                            self._started = False           # mode, this point, ON again, as at the start
                            self._apply(v, a)
                            end = time.monotonic() + self.cfg["dwell_s"]   # the point gets its full hold again
                            continue
                        self._csv.write(self._sample())
                        self.csv_path = self._csv.path      # changes when a new part starts
                        if why:
                            self._finish("aborted", why)
                            return
                    if self._stop.is_set():                 # Stop during the last point is still a stop
                        self._finish("stopped", "Stopped by the operator.")
                        return
            self._finish("done", f"Finished: {self.loop} loop(s), {self.samples} samples.")
        except Exception as exc:
            self._finish("aborted", f"test error: {exc}")
        finally:
            # Switch off FIRST, then say the test is over: the screen must never show
            # "Finished" while the module is still on.
            self._power(False)
            self._back_to_load()
            time.sleep(0.3)               # the OFF frame goes out on the next 100 ms poll slot
            self._csv.close()
            state, msg = self._result or ("aborted", "test ended without a result")
            self.state, self.message = state, msg
            self._note(f"Test {state}: {msg} Data: {self.csv_path}")
            self._write_pdf()

    def _hold_for_can(self, why: str) -> bool:
        """CAN is down: module OFF (queued), wait (can_hold). True = CAN is back."""
        self.state = "can_lost"
        try:
            if self.sim.bus.connected:
                self.sim.bus.off_now()
        except Exception:
            pass
        ok = self.can.wait(self.sim.bus, self._stop, why, self._note)
        if ok:
            self.state = "running"
            self._note(f"resuming at loop {self.loop}, point {self.step}: the point is held for its full "
                       f"{self.cfg['dwell_s']:g} s again.")
        return ok

    def _write_pdf(self) -> None:
        """The session PDF next to the CSV (pdf_report). A failure is logged, never raised."""
        try:
            import pdf_report
            self.pdf_path, self.pdf_error = pdf_report.ac_test_report(self)
        except Exception as exc:
            self.pdf_path, self.pdf_error = "", f"PDF summary failed: {exc}"
        self._note(f"PDF summary: {self.pdf_path}" if self.pdf_path else self.pdf_error)

    def _finish(self, state: str, msg: str) -> None:
        """Record how the test ended; _run's cleanup publishes it after switching off."""
        if self._result is None:
            self._result = (state, msg)

    def _note(self, text: str) -> None:
        try:
            self.sim.bus._note("AC test: " + text, "SYS")
        except Exception:
            pass

    # -- applying a point ---------------------------------------------------
    def _apply(self, v: float, a: float) -> None:
        self.set_v, self.set_a = v, a
        s = self.sim.bus
        if not self._started:                        # mode first, while still OFF
            s.set_mode(SMR.MODE_INVERTER)
        s.set_cutoff(v)
        s.set_current(a)
        if not self._started:                        # then ON, once
            self._power(True)
            self._started = True
        self._note(f"loop {self.loop}/{self.cfg['loops']}, point {self.step}/{self.points_per_loop}: "
                   f"{v:g} V / {a:g} A")

    def _power(self, on: bool) -> None:
        s = self.sim.bus
        if s.connected:
            try:
                s.power(on)
            except Exception:
                pass

    def _back_to_load(self) -> None:
        """After OFF: forget the set-points, so a later manual Power ON needs a fresh Apply."""
        s = self.sim.bus
        if not s.connected:
            return
        try:
            s.set_mode(SMR.MODE_INVERTER)
        except Exception:
            pass
        s.commanded_mode = None
        s.setpoints = {}

    def _health(self) -> str:
        """Why the test must stop now, or ''."""
        snap = self.sim.bus.snapshot()
        bad = [f["label"] for f in snap["flags"] if f["sev"] == "critical"]
        if not snap["connected"]:
            return "The CAN channel was closed (Disconnect pressed?)."
        if not snap["answering"]:
            return "The module stopped answering."
        if bad:
            return f"Module alarm: {', '.join(bad)}."
        return ""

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
        row: List[Any] = [time.strftime("%H:%M:%S"), round(now - self.t0, 1), self.loop, self.step,
                          self.set_v, self.set_a, v.get("dc_v", ""), v.get("dc_a", ""), v.get("ac_w", ""),
                          int(bool(snap["commanded_on"])), "; ".join(f["label"] for f in snap["flags"])]
        dc_v = v.get("dc_v") if isinstance(v.get("dc_v"), float) else 0.0
        dc_a = abs(v.get("dc_a") or 0.0)
        self.recent.append({"t": time.strftime("%H:%M:%S"), "loop": self.loop, "point": self.step,
                            "set_v": self.set_v, "set_a": self.set_a, "meas_v": round(dc_v, 1),
                            "meas_a": round(dc_a, 2), "power_w": round(dc_v * dc_a, 1),
                            "extra": f"AC out {abs(v.get('ac_w') or 0.0) / 1000:.2f} kW"})
        return row

    # -- state --------------------------------------------------------------
    def snapshot(self) -> Dict[str, Any]:
        loops = int(self.cfg["loops"])
        total = loops * self.points_per_loop
        done_pts = 0 if self.loop == 0 else (self.loop - 1) * self.points_per_loop + self.step
        if self.state == "done":
            done_pts = total
        return {"kind": self.kind, "state": self.state, "active": self.active, "message": self.message,
                "loop": self.loop, "loops": loops, "point": self.step, "points": self.points_per_loop,
                "progress": round(100 * done_pts / total) if total else 0,
                "set_v": self.set_v, "set_a": self.set_a,
                "elapsed_s": round(time.monotonic() - self.t0), "samples": self.samples,
                "csv": self.csv_path, "pdf": self.pdf_path, "pdf_error": self.pdf_error, "csv_parts": len(self._csv.paths) if self._csv else 0,
                "csv_low_disk": bool(self._csv and self._csv.low_disk),
                "recent": list(self.recent)[::-1], "cfg": self.cfg, "can_hold": self.can.snapshot()}
