"""Fail-safe tests, no hardware: a fake module on a virtual CAN bus and a fake charger.

    py recovery_test.py              every scenario (about 6 minutes)
    py recovery_test.py --soak 30    then 30 minutes of random faults

The crash / power-cut scenarios run the app's own code in a second Python process, which is
killed while the load is ON; this process then starts the app again from the session file.
Each app folder (Rig) has its own Rootline config and data folder in %TEMP%: the real
%APPDATA%\\Rootline and the program folder are never touched.
"""
import csv
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import load_sim as L            # noqa: E402
from rootline_common import config as RC  # noqa: E402
from rootline_common import paths as RP   # noqa: E402
import recovery as R            # noqa: E402
import session_store            # noqa: E402
import sim_fakes as F           # noqa: E402
import smr_can as S             # noqa: E402

FAILED = []
_BASE = Path(tempfile.mkdtemp(prefix="load_sim_recovery_base_"))
os.environ[RP.CONFIG_DIR_ENV] = str(_BASE / "appdata Rootline")      # until a Rig sets its own
L.OLD_SETTINGS_FILE = _BASE / "old" / "load_sim_settings.json"
L.OLD_SESSION_FILE = _BASE / "old" / "load_sim_session.json"
VEHICLE = "HYUNDAI_CRETA_ELECTRIC_STANDARD_11KW"
FAST = {"retry_min_s": 1, "retry_max_s": 5, "hw_stable_s": 5, "hw_max_per_hour": 2, "can_reopen_s": 5,
        "checkpoint_s": 1, "resume_delay_s": 1}
EV = {**L.DEFAULTS["auto"], "phases": "three", "vehicle_id": VEHICLE, "time_factor": 60, "rampup_time_s": 2}
AC = {"v_min": 200, "v_max": 200, "v_step": 0, "i_min": 4, "i_max": 8, "i_step": 1, "dwell_s": 1.5, "loops": 2, "sample_s": 0.25}
BIT = {label: where for where, (label, _sev) in S.STATUS_BITS.items()}



def _ci_error(text):
    """On GitHub Actions, also report a failure as an annotation (readable without the job log)."""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        msg = str(text).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::error title={os.path.basename(__file__)}::{msg}", flush=True)


def _ci_excepthook(kind, value, tb, _default=sys.excepthook):
    import traceback
    where = traceback.extract_tb(tb)[-1] if tb else None
    _ci_error(f"crashed: {kind.__name__}: {value}" + (f" at line {where.lineno} ({where.name})" if where else ""))
    _default(kind, value, tb)


sys.excepthook = _ci_excepthook

def check(cond, text):
    print(("   PASS  " if cond else "   FAIL  ") + text, flush=True)
    if not cond:
        FAILED.append(text)
        _ci_error(f"FAIL {text}")
    return cond


def until(cond, timeout):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return bool(cond())


class Rig:
    """One app folder, fake module and fake charger. start_app() can be called again (a restart)."""

    def __init__(self, folder=None, **policy):
        self.tmp = Path(folder or tempfile.mkdtemp(prefix="load_sim_recovery_"))
        self.channel = f"rec_{time.time_ns()}"
        self.module = F.FakeModule(self.channel)
        self.module.self_off_s = 2.0
        self.module.start()
        self.ble = F.FakeBle()
        F.charger_follows(self.module, self.ble, 3)
        self.sim = None
        # this app folder's own Rootline config, data folder and resume checkpoint (a restart in the
        # same folder, also in the --child process, finds them again)
        os.environ[RP.CONFIG_DIR_ENV] = str(self.tmp / "appdata Rootline")
        (self.tmp / "appdata Rootline").mkdir(exist_ok=True)
        L.STATE_DIR = self.tmp
        self.data = self.tmp / "data"
        if not RC.load().get("dataRoot"):
            RC.set_data_root(self.data, actor="recovery_test")
        if "recovery" not in RC.tool_settings(L.CODE):
            L.save_settings("recovery", **{**FAST, **policy})

    def start_app(self, connect=True):
        self.sim = L.LoadSim(ble_factory=lambda on_state=None: self.ble)
        if connect:
            ok, msg = self.sim.connect("virtual", self.channel, "00")
            assert ok, msg
            assert until(lambda: self.sim.bus.snapshot()["answering"] and isinstance(self.sim.bus.values.get("max_a"), float)
                         and isinstance(self.sim.bus.values.get("dc_v"), float), 10)
        return self.sim

    def start(self, kind, raw):
        ok, msg = {"ev": self.sim.ev_start, "auto": self.sim.auto_start, "test": self.sim.test_start}[kind](dict(raw))
        assert ok, msg
        assert self.drives(15), "the run did not switch the module ON"
        return self.sim._run()

    def drives(self, timeout):
        """The run drives the module again: running, ON, a current above 0."""
        return until(lambda: self.sim._run() is not None and self.sim._run().state == "running"
                     and self.module.on and self.module.ilim > 0, timeout)

    def off(self, timeout=6):
        return until(lambda: not self.module.on, timeout)

    def events(self):
        return "".join(p.read_text(encoding="utf-8") for p in sorted((self.data / L.CODE).glob("*/*/events.log")))

    def sessions(self):
        return sorted(p.parent for p in (self.data / L.CODE).glob("*/*/session.json"))

    def close(self):
        if self.sim is not None:
            self.sim.stop_all()
        self.module.stop = True


def scenario(title):
    print(f"=== {title} ===", flush=True)


# -- 1-5: faults while running --------------------------------------------------
def link_faults():
    scenario("BLE: the charger loses power, then comes back (EV simulator)")
    rig = Rig()
    try:
        rig.start_app()
        run = rig.start("ev", EV)
        time.sleep(2)
        rig.ble.power_cut()
        check(until(lambda: run.state == "recovering", 5) and rig.off(), f"held, module OFF: {run.recovery.fault.text}")
        soc, n = run.soc, rig.ble.connects
        time.sleep(8)
        check(run.active and run.soc == soc and not rig.module.on, f"8 s without the charger: still held, SOC frozen at {soc:.2f} %")
        tried = rig.ble.connects - n
        check(2 <= tried <= 6, f"controlled retries: {tried} connection attempts in 8 s")
        rig.ble.reachable = True
        check(rig.drives(12), f"charger back: reconnected and resumed by itself at {run.soc:.2f} %")
        check(until(lambda: run.soc > soc, 10), "SOC goes on from there")

        scenario("BLE: slow replies make the rated current stale (what ended the run on 2 Dec)")
        real = rig.ble.read_float
        rig.ble.read_float = lambda definition, **kw: (time.sleep(4.2 if definition.header == "10AC14" else 0) or real(definition, **kw))
        check(until(lambda: run.state == "recovering" and "stale" in run.recovery.fault.text, 12), f"held: {run.recovery.fault.text}")
        rig.ble.read_float = real
        check(rig.drives(15), "readings fresh again: resumed by itself")

        scenario("a software exception inside the cycle")
        target, run._target = run._target, lambda *a: 1 / 0
        check(until(lambda: run.state == "recovering", 5) and rig.off(), f"held: {run.recovery.fault.text}")
        run._target = target
        check(rig.drives(15), "resumed by itself")
        check("ZeroDivisionError" in rig.events() and "Traceback" in rig.events(), "exception with its traceback in the event log")

        scenario("the DC source goes away and comes back")
        rig.module.dc_v = 0.0
        check(until(lambda: run.state == "recovering", 8) and rig.off(), f"held: {run.recovery.fault.text}")
        rig.module.dc_v = 300.0
        check(rig.drives(15), "supply back: resumed by itself")

        scenario("the module switches itself off, unnoticed on CAN (found by the soak test)")
        rig.module.on = False
        check(until(lambda: run.state == "recovering", 16) and "draws nothing" in run.recovery.fault.text, f"held: {run.recovery.fault.text}")
        check(rig.drives(25), "switched ON again by itself")

        scenario("manual STOP: while running, and what it leaves behind")
        ok, msg = rig.sim.ev_stop()
        check(run.state == "stopped" and not rig.module.on, f"{msg}")
        saved = rig.sim.store.read()
        check(saved["status"] == "stopped" and abs(saved["progress"]["soc"] - run.soc) < 0.5, f"saved at {saved['progress']['soc']:.2f} %")
        run._thread.join(30)
        ok, msg = rig.sim.session_resume()
        check(ok and rig.drives(15) and rig.sim.ev is not run and rig.sim.ev.soc >= saved["progress"]["soc"],
              f"resumed later by hand at {rig.sim.ev.soc:.2f} %")
        rig.ble.power_cut()
        until(lambda: rig.sim.ev.state == "recovering", 6)
        t0 = time.monotonic()
        rig.sim.ev_stop()
        check(rig.sim.ev.state == "stopped" and time.monotonic() - t0 < 6, f"STOP while recovering works ({time.monotonic() - t0:.1f} s)")
    finally:
        rig.close()


def can_faults():
    scenario("CAN: module silent, the adapter is reopened (AC test)")
    rig = Rig()
    try:
        rig.start_app()
        run = rig.start("test", {**AC, "dwell_s": 4, "repeat": True})
        before = rig.sim.bus._reconn.reconnects
        rig.module.unplug()
        check(until(lambda: run.state == "can_lost", 8), f"held: {run.recovery.fault.text}")
        check(until(lambda: rig.sim.bus._reconn.reconnects > before, 12), "still silent: the adapter was closed and reopened")
        rig.module.plug()
        check(rig.drives(15), "module back: the point is applied again, ON")

        scenario("CAN: the channel cannot be opened for a while, the receive thread hits an unexpected error")
        rig.sim.bus.close()                              # the adapter is gone, nobody pressed Disconnect
        check(until(lambda: run.state == "can_lost", 6), "channel closed: held")
        check(rig.drives(20), "channel reopened by itself, resumed")
        bus = rig.sim.bus
        real, bus._log = bus._log, lambda *a: 1 / 0
        time.sleep(1)
        bus._log = real
        check(until(lambda: bus.connected and time.monotonic() - bus.last_rx < 0.5, 5) and rig.drives(15),
              "the receive and poll threads survive an exception (they used to die for good)")

        scenario("the CSV cannot be written")
        real_write, run._csv.write = run._csv.write, lambda row: (_ for _ in ()).throw(OSError("disk removed"))
        time.sleep(1.5)
        check(run.state == "running" and "disk removed" in run.csv_error, f"the test goes on ({run.csv_error})")
        run._csv.write = real_write
        check(until(lambda: not run.csv_error, 5), "logging again")
    finally:
        rig.close()


# -- alarms ---------------------------------------------------------------------
def alarms():
    scenario("every module alarm is classified")
    critical = [lbl for lbl, sev in [*S.STATUS_BITS.values(), *S.INV_BITS.values()] if sev == "critical"]
    check(set(critical) == set(R.ALARM_CATEGORY), f"{len(critical)} alarms that stop a run all have a category")
    check(R.alarm_category(["something new"]) == R.CRITICAL, "an unknown alarm counts as critical")
    check(R.alarm_category(["AC grid fail", "DC short circuit"]) == R.CRITICAL, "several alarms: the most serious one counts")

    rig = Rig()
    try:
        rig.start_app()
        run = rig.start("auto", {**L.DEFAULTS["auto"], "phases": "three"})
        scenario("recoverable alarm: mains under-voltage")
        rig.module.alarm = BIT["AC input under-voltage"]
        check(until(lambda: run.state == "recovering", 5) and rig.off(), f"held: {run.recovery.fault.category}, {run.recovery.fault.text}")
        time.sleep(4)
        check(run.state == "recovering" and not rig.module.on, "never ON while the alarm is there")
        rig.module.alarm = None
        check(rig.drives(12), "alarm gone: resumed by itself")

        scenario("hardware alarm: over-temperature, 3 times (limit 2 an hour)")
        for n in (1, 2):
            rig.module.alarm = BIT["Over-temperature"]
            until(lambda: run.state == "recovering", 5)
            rig.off()
            rig.module.alarm = None
            t0 = time.monotonic()
            check(rig.drives(25) and time.monotonic() - t0 >= 4.5, f"no. {n}: resumed after the alarm stayed away ({time.monotonic() - t0:.0f} s)")
        rig.module.alarm = BIT["Over-temperature"]
        check(until(lambda: run.recovery.snapshot()["latched"], 8), f"no. 3: latched ({run.recovery.fault.text})")
        ok, msg = rig.sim.run_resume("auto")
        check(not ok and "Over-temperature" in msg, f"acknowledging is refused while the alarm is there: {msg}")
        rig.module.alarm = None
        time.sleep(8)
        check(run.recovery.snapshot()["latched"] and not rig.module.on, "alarm gone: stays latched without the operator")
        ok, msg = rig.sim.run_resume("auto")
        check(ok and rig.drives(10), "acknowledged by the operator: resumed")

        scenario("critical alarm, also across a restart of the app")
        rig.module.alarm = BIT["DC short circuit"]
        check(until(lambda: run.recovery.snapshot()["latched"], 5) and rig.off(), f"latched at once: {run.recovery.fault.text}")
        # the latch is set in memory just before on_latch writes it: wait for the file
        check(until(lambda: rig.sim.store.read()["status"] == "latched", 5), "the latch is on disk")
        rig.module.alarm = None
        rig.sim.stop_all()
        check(rig.sim.store.read()["status"] == "latched", "closing the app keeps the latch")
        rig.start_app()
        rig.sim.recover_on_start()
        time.sleep(5)
        check(rig.sim._run() is None and not rig.module.on, "after the restart: NOT resumed by itself")
        ok, msg = rig.sim.session_resume()
        check(ok and rig.drives(15), "acknowledged by the operator: resumed")

        scenario("critical alarm while already held, and OFF not confirmed")
        run = rig.sim.auto
        rig.ble.power_cut()
        until(lambda: run.state == "recovering", 5)
        rig.module.alarm = BIT["DC over-voltage"]
        check(until(lambda: run.recovery.snapshot()["latched"], 5), "a BLE hold becomes latched when a critical alarm appears")
        rig.module.alarm, rig.ble.reachable = None, True
        until(lambda: run.ready()[0], 5)
        rig.sim.run_resume("auto")
        check(rig.drives(15), "acknowledged: resumed")
        rig.module.confirm_off = False
        rig.ble.power_cut()
        check(until(lambda: run.recovery.snapshot()["latched"], 30) and "did not confirm OFF" in run.recovery.fault.text,
              f"latched: {run.recovery.fault.text}")
        log = rig.events()
        check(all(word in log for word in ("FAULT (recoverable, alarm)", "FAULT (hardware, alarm)", "LATCHED (critical)",
                                           "Acknowledged by the operator", "Recovered after")), "all of it is in the event log")
    finally:
        rig.close()


# -- crash, power cut, restart ---------------------------------------------------
def child(kind, folder):
    """Runs in its own process until it is killed: the app with a run, and a fake module."""
    rig = Rig(folder)
    rig.start_app()
    rig.start(kind, EV if kind == "ev" else {**AC, "pattern": "random", "random_points": 6, "loops": 3})
    print("running", flush=True)
    time.sleep(600)


def killed(kind, seconds):
    """Start child(), kill it without warning after `seconds` of running. The app folder."""
    folder = tempfile.mkdtemp(prefix="load_sim_crash_")
    p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--child", kind, folder], stdout=subprocess.PIPE, text=True)
    line = p.stdout.readline()
    assert "running" in line, line
    time.sleep(seconds)
    p.kill()                                             # TerminateProcess: no clean-up, like a power cut
    p.wait()
    return Path(folder)


def restarts():
    scenario("the process is killed mid-run and started again (EV simulator)")
    folder = killed("ev", 6)
    saved = session_store.SessionStore(folder / session_store.FILE_NAME).read()
    check(saved["status"] == "running" and saved["progress"]["soc"] > 0, f"session file: {saved['where']}")
    csv_path = Path(saved["progress"]["csv_path"])
    rows_before = len(csv_path.read_text(encoding="utf-8").splitlines())
    with open(csv_path, "ab") as f:
        f.write(b"2026-12-03T10:0")                      # the power cut a line short
    store = folder / session_store.FILE_NAME
    good = store.read_bytes()
    shutil.copy(store, str(store) + ".bak")
    store.write_bytes(good[: len(good) // 2])            # ... and tore the newest checkpoint
    rig = Rig(folder)
    saved["can"][1] = rig.channel                        # the new process has a new virtual bus
    session_store.SessionStore(Path(str(store) + ".bak")).write(saved)
    rig.ble.power_cut()                                  # the charger is still booting
    try:
        rig.start_app(connect=False)
        rig.sim.recover_on_start()
        snap = rig.sim.session_snapshot()
        check(snap["pending"] and "was cut off" in snap["pending_why"], f"the torn file is skipped for its backup; countdown: {snap['pending_why']}")
        check(until(lambda: rig.sim.ev is not None and rig.sim.ev.state == "recovering", 6), "it starts held, module OFF")
        time.sleep(4)
        check(not rig.module.on, "not ON before the charger answers")
        rig.ble.reachable = True
        check(rig.drives(20), "CAN opened, BLE connected, module ON: all by itself")
        ev = rig.sim.ev
        check(ev.soc >= saved["progress"]["soc"] and ev.elapsed_real_s >= saved["progress"]["elapsed_real_s"],
              f"goes on at {ev.soc:.2f} % (saved {saved['progress']['soc']:.2f} %)")
        on = next(i for i, (reg, v) in enumerate(rig.module.writes) if reg == (0x11, 0x10) and v == S.ON)
        check(any(reg == (0x11, 0x10) and v == S.OFF for reg, v in rig.module.writes[:on]), "module confirmed OFF before it was armed again")
        time.sleep(2)
        rig.sim.ev_stop()
        ev._thread.join(30)
        with open(csv_path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        soc = [float(r["soc_pct"]) for r in rows if r["soc_pct"]]
        check(len(rows) > rows_before and Path(ev.csv_path) == csv_path, f"same CSV continued ({rows_before} -> {len(rows)} lines)")
        doc = json.loads((csv_path.parent / "session.json").read_text(encoding="utf-8"))
        check(rig.sim.last_session_dir == csv_path.parent and rig.sessions() == [csv_path.parent]
              and doc["reopened"][0]["was"] == "running",
              "the killed run's own Rootline session is reopened: bus log, events and CSV in one folder")
        check(max(b - a for a, b in zip(soc, soc[1:])) < 2 and min(b - a for a, b in zip(soc, soc[1:])) > -2, "SOC is continuous across the crash")
        check("1 x restart" in Path(ev.summary_path).read_text(encoding="utf-8") and bool(ev.pdf_path), "summary and PDF cover the whole session")
    finally:
        rig.close()

    scenario("the process is killed mid-run and started again (AC test, random points)")
    folder = killed("test", 5)
    store = session_store.SessionStore(folder / session_store.FILE_NAME)
    saved = store.read()
    step, points = saved["progress"]["step"], saved["progress"]["points"]
    check(step > 1, f"session file: next is loop {saved['progress']['loop']}, point {step} of {len(points)}")
    rig = Rig(folder)
    saved["can"][1] = rig.channel
    store.write(saved)
    try:
        rig.start_app(connect=False)
        rig.sim.recover_on_start()
        check(rig.drives(15), "resumed by itself")
        check(until(lambda: rig.sim.test is not None and not rig.sim.test.active, 60) and rig.sim.test.state == "done",
              f"ran to its end: {rig.sim.test.message}")
        rig.sim.test._thread.join(30)
        rows = []
        for part in rig.sim.test._csv.paths:
            with open(part, newline="", encoding="utf-8") as f:
                rows += list(csv.DictReader(f))
        runs = [(int(r["loop"]), int(r["point"])) for r in rows]
        order = [p for i, p in enumerate(runs) if i == 0 or runs[i - 1] != p]
        check(order == sorted(set(order)) and len(set(order)) == 18, f"all 18 points, in order, none repeated after it was complete ({len(rig.sim.test._csv.paths)} CSV parts)")
        first = [float(r["set_a"]) for r in rows if (int(r["loop"]), int(r["point"])) == (saved["progress"]["loop"], len(points))]
        check(first and first[0] == points[-1][1], "the random points drawn before the crash are kept")
        check(rig.sim.store.read()["status"] == "finished", "finished: nothing is resumed next time")
    finally:
        rig.close()

    scenario("Windows restarts or the window is closed; then an old session, and a cancelled one")
    rig = Rig()
    try:
        rig.start_app()
        run = rig.start("ev", EV)
        time.sleep(2)
        rig.sim.stop_all()
        check(not rig.module.on and rig.sim.store.read()["status"] == "interrupted", f"closing: module OFF, '{run.message}'")
        soc = rig.sim.store.read()["progress"]["soc"]
        check(subprocess.call([sys.executable, os.path.join(HERE, "session_store.py"), "--pending"]) in (0, 1), "session_store.py --pending runs")
        rig.start_app(connect=False)
        rig.sim.recover_on_start()
        check(rig.drives(15) and rig.sim.ev.soc >= soc, f"next start: resumed at {rig.sim.ev.soc:.2f} %")
        rig.sim.stop_all()
        saved = rig.sim.store.read()
        rig.start_app(connect=False)
        rig.sim.recover_on_start()
        ok, msg = rig.sim.session_discard()
        time.sleep(3)
        check(ok and rig.sim._run() is None and not rig.module.on, f"Don't resume during the countdown: {msg}")
        rig.sim.stop_all()
        saved["saved_at"] = time.time() - 80 * 3600
        rig.sim.store.write(saved)
        rig.start_app(connect=False)
        rig.sim.recover_on_start()
        time.sleep(3)
        check(rig.sim._run() is None and not rig.module.on, "cut off 80 h ago (limit 72 h): waits for the operator")
    finally:
        rig.close()


# -- running on and on -------------------------------------------------------------
def repeats():
    scenario("repeat until stopped: full battery -> next session, until Stop")
    rig = Rig()
    try:
        rig.start_app()
        rig.start("ev", {**EV, "time_factor": 600, "start_soc": 97, "repeat": True, "rampup_time_s": 1})
        first = rig.sim.ev
        check(until(lambda: rig.sim.ev is not first, 90) and first.state == "complete", f"session 1 {first.state}, session {rig.sim.ev.session_no} started")
        second = rig.sim.ev
        check(rig.drives(20) and second.session_no == 2 and second.soc < 99 and second.csv_path != first.csv_path,
              f"session 2 charges from {second.ev.profile.start_soc:g} % with its own CSV")
        check(bool(first.pdf_path), "session 1 has its PDF")
        rig.sim.ev_stop()
        time.sleep(3)
        check(rig.sim.ev is second and rig.sim._run() is None and not rig.module.on, "Stop ends it for good")
        third = rig.start("test", {**AC, "dwell_s": 1, "sample_s": 0.5, "i_max": 5, "loops": 1, "repeat": True})
        check(until(lambda: third.loop >= 3, 15), "AC test with repeat: goes past its loop count")
        rig.sim.power(False)
        check(third.state == "stopped" and not rig.module.on, "Power OFF ends it")
    finally:
        rig.close()


def soak(minutes, seed=None):
    seed = seed if seed is not None else int(time.time())
    scenario(f"soak: random recoverable faults for {minutes:g} min (seed {seed})")
    rnd = random.Random(seed)
    rig = Rig(hw_max_per_hour=60, resume_delay_s=0)
    count, worst = 0, 0.0
    try:
        rig.start_app()
        rig.start("ev", {**EV, "time_factor": 600, "repeat": True})
        end, sessions, threads = time.monotonic() + minutes * 60, set(), None
        while time.monotonic() < end:
            time.sleep(rnd.uniform(0.5, 4))
            what = rnd.choice(("ble", "ble_silent", "can", "adapter", "alarm", "supply", "app"))
            if what == "ble":
                rig.ble.power_cut()
            elif what == "ble_silent":
                rig.ble.fail = "10AC86"
            elif what == "can":
                rig.module.unplug()
            elif what == "adapter":
                rig.sim.bus.close()
            elif what == "alarm":
                rig.module.alarm = BIT[rnd.choice(("AC input under-voltage", "Over-temperature", "CAN communication lost"))]
            elif what == "supply":
                rig.module.dc_v = 0.0
            else:
                rig.sim.stop_all()
                rig.start_app(connect=False)
                rig.sim.recover_on_start()
            time.sleep(rnd.uniform(0.5, 6))
            rig.ble.reachable, rig.ble.fail, rig.module.alarm, rig.module.dc_v = True, None, None, 300.0
            rig.module.plug()
            t0 = time.monotonic()
            if not check_quiet(rig.drives(60), f"fault {count + 1} ({what}): not driving again after 60 s: {rig.sim.session_snapshot()} "
                                               f"{rig.sim._run() and rig.sim._run().recovery.snapshot()}"):
                break
            worst, count = max(worst, time.monotonic() - t0), count + 1
            sessions.add(rig.sim.ev.session_no)
            threads = threads or threading.active_count()
        check(count > 0 and not any("not driving" in f for f in FAILED),
              f"{count} faults, every one recovered without the operator (slowest {worst:.0f} s), {len(sessions)} session(s)")
        check(threading.active_count() <= threads + 8, f"no thread leak ({threads} -> {threading.active_count()})")
    finally:
        rig.close()


def check_quiet(cond, text):
    return bool(cond) or check(False, text)


def main():
    if "--child" in sys.argv:
        i = sys.argv.index("--child")
        return child(sys.argv[i + 1], sys.argv[i + 2])
    for part in (link_faults, can_faults, alarms, restarts, repeats):
        if len(sys.argv) > 1 and sys.argv[1] in ("link_faults", "can_faults", "alarms", "restarts", "repeats") and part.__name__ != sys.argv[1]:
            continue
        part()
    if "--soak" in sys.argv:
        soak(float(sys.argv[sys.argv.index("--soak") + 1]))
    print("\nALL PASSED" if not FAILED else f"\n{len(FAILED)} FAILED:\n  " + "\n  ".join(FAILED), flush=True)
    os._exit(0 if not FAILED else 1)                     # daemon threads must not hold the exit


if __name__ == "__main__":
    main()
