"""Load_Sim and the Rootline data folder, no hardware (a fake module on a python-can virtual bus).

    py rootline_session_test.py

Checks [A1-001, A1-002, A3-001, A3-002, A3-004, B3-001, B3-002, B4-001]:
  * Connect starts a session {dataRoot}\\LOAD-SIM\\<YYYY-MM>\\<stem>\\; the bus log, events, AC
    test and recording CSVs / PDFs are all in it; Disconnect ends it 'completed' with its runs;
  * Start recording without a connection is a session of its own; closing the app aborts one;
  * no data folder: nothing starts, nothing is written;
  * a write error is counted, shown in status() and fails the session;
  * the 3 GB cap deletes only this session's oldest bus log parts, listed in rotatedOut[];
  * old per-PC settings and the resume checkpoint move out of the program folder;
  * nothing is ever written in the program folder.
Runs with its own Rootline config and data folder in %TEMP%.
"""
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import load_sim as L            # noqa: E402
import logfile                  # noqa: E402
from rootline_common import config as RC  # noqa: E402
from rootline_common import testing as RT  # noqa: E402
from rootline_common.session import Session  # noqa: E402
from sim_fakes import FakeBle, FakeModule  # noqa: E402

FAILED = []
TMP = Path(tempfile.mkdtemp(prefix="load_sim_rootline_test_"))
_RL = RT.temp_rootline(TMP)
CFG_DIR, DATA_ROOT = _RL.__enter__()
L.STATE_DIR = TMP / "state"
L.OLD_SETTINGS_FILE = TMP / "old" / "load_sim_settings.json"
L.OLD_SESSION_FILE = TMP / "old" / "load_sim_session.json"
AC = {"v_min": 200, "v_max": 250, "v_step": 50, "i_min": 5, "i_max": 10, "i_step": 5,
      "pattern": "step", "dwell_s": 1, "loops": 1, "sample_s": 0.5}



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


def wait(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return bool(cond())


def doc(folder):
    return json.loads((Path(folder) / "session.json").read_text(encoding="utf-8"))


def sessions():
    return RT.sessions(DATA_ROOT, L.CODE)


def app(channel):
    module = FakeModule(channel)
    module.start()
    sim = L.LoadSim(ble_factory=lambda on_state=None: FakeBle())
    return module, sim


def connected(sim, channel):
    ok, msg = sim.connect("virtual", channel, "00")
    assert ok, msg
    assert wait(lambda: sim.bus.snapshot()["answering"] and isinstance(sim.bus.values.get("max_a"), float), 10)
    assert wait(lambda: isinstance(sim.bus.values.get("dc_v"), float))


def lifecycle():
    print("=== Connect ... Disconnect is one session ===", flush=True)
    channel = f"rl_{time.time_ns()}"
    module, sim = app(channel)
    try:
        sim.events.write("app", "", "Load_Sim started.")                # before any session: held
        check(sim.rl is None and sessions() == [], "no session while the app is only open (D6)")
        connected(sim, channel)
        folder = sim.rl.dir
        check(folder.parent.parent == DATA_ROOT / L.CODE and folder.name.startswith("LOAD-SIM_SMR00-virtual"),
              f"session folder {folder.parent.name}\\{folder.name}")
        check(doc(folder)["status"] == "running" and doc(folder)["meta"] == {"started_by": "connect"}, "session.json running")
        ok, msg = sim.test_start(AC)
        check(ok, f"AC test: {msg}")
        check(wait(lambda: not sim.test.active and not sim.test._thread.is_alive(), 30), "AC test done, PDF written")
        ok, msg = sim.rec_start(0.2)
        check(ok and sim.rl.dir == folder, f"recording in the same session: {msg}")
        time.sleep(1.0)
        sim.rec_stop()
        names = sorted(p.name for p in folder.iterdir())
        for name in ("bus_001.log", "events.log", "ac_test_001.csv", "ac_test_summary.pdf", "recording_001.csv",
                     "recording_summary.pdf", "session.json"):
            check(name in names, f"{name} in the session folder")
        bus = (folder / "bus_001.log").read_text(encoding="utf-8").splitlines()
        check(bool(bus) and bus[0][4] == "-" and bus[0][10] == "T" and bus[0][23] in "+-",
              f"bus log lines start with ISO time and offset: {bus[0][:29]}")
        check("Load_Sim started." in (folder / "events.log").read_text(encoding="utf-8"),
              "an event from before the session is at the top of its events.log")
        ok, msg = sim.disconnect()
        check(wait(lambda: sim.rl is None, 5), f"Disconnect, idle: the session ends ({msg})")
        d = doc(folder)
        check(d["status"] == "completed" and [r["kind"] for r in d["summary"]["runs"]] == ["test"]
              and d["summary"]["runs"][0]["csv"] == "ac_test_001.csv", f"completed, runs listed: {d['summary']['runs']}")
        check(sim.last_session_dir == folder, "Open session folder still finds the last one")

        connected(sim, channel)
        second = sim.rl.dir
        check(second != folder and len(sessions()) == 2, "the next Connect is a new session")
        sim.stop_all()
        check(doc(second)["status"] == "aborted" and doc(second)["summary"]["reason"] == "Load_Sim closed",
              "closing the app aborts the open session (B4-001)")
    finally:
        sim.stop_all()
        module.stop = True


def recording_alone():
    print("=== Start recording without a connection ===", flush=True)
    module, sim = app(f"rl_{time.time_ns()}")
    try:
        before = len(sessions())
        ok, msg = sim.rec_start(0.2)
        check(ok and sim.rl is not None and sim.rl.dir.name.startswith("LOAD-SIM_NA_"), f"a session of its own: {msg}")
        folder = sim.rl.dir
        check(sim.recorder.started == doc(folder)["start"], "the recording starts at the session's start time (A3-004)")
        time.sleep(0.6)
        sim.rec_stop()
        ended = wait(lambda: sim.rl is None, 5)
        check(ended and doc(folder)["status"] == "completed" and len(sessions()) == before + 1,
              f"Stop recording: idle, completed (ended={ended}, status={doc(folder)['status']}, "
              f"sessions {before} -> {len(sessions())})")
    finally:
        sim.stop_all()
        module.stop = True


def no_data_root():
    print("=== no data folder: nothing starts, nothing is written ===", flush=True)
    channel = f"rl_{time.time_ns()}"
    module, sim = app(channel)
    empty = TMP / "no root"
    old = os.environ[RT.CONFIG_ENV]
    os.environ[RT.CONFIG_ENV] = str(empty / "appdata Rootline")
    try:
        before = RT.snapshot(TMP)
        ok, msg = sim.connect("virtual", channel, "00")
        check(not ok and "data folder is not set" in msg and not sim.bus.connected, f"Connect refused: {msg}")
        ok, msg = sim.rec_start(0.5)
        check(not ok and sim.recorder is None and sim.rl is None, f"Start recording refused: {msg}")
        check(RT.snapshot(TMP) == before, "no file written anywhere")
        check(not sim.pick_data_root()[0], "Choose data folder without a dialog answer: nothing changes")
        sim.ask_folder = lambda: str(TMP / "picked root")
        ok, msg = sim.pick_data_root()
        check(ok and RC.load()["dataRoot"] == str(TMP / "picked root"), f"Choose data folder: {msg}")
    finally:
        os.environ[RT.CONFIG_ENV] = old
        sim.stop_all()
        module.stop = True


class Broken:
    """A file whose writes fail like a full or unplugged drive."""
    name = "broken"

    def write(self, _text):
        raise OSError(28, "No space left on device")

    def close(self):
        pass


def write_errors():
    print("=== a write error is counted, shown and fails the session (B3-001) ===", flush=True)
    channel = f"rl_{time.time_ns()}"
    module, sim = app(channel)
    try:
        connected(sim, channel)
        folder = sim.rl.dir
        check(wait(lambda: "bus" in logfile._open, 3), "the bus log is open")
        with logfile._lock:
            logfile._open["bus"]["f"] = Broken()
        check(wait(lambda: logfile.status()["write_errors"] > 0, 3), "the failed write is counted")
        st = sim.snapshot(0, False)["logs"]
        check(st["last_error"] == "bus log: No space left on device" and st["since"] and st["failing"] == ["bus log"],
              f"status() for the LOGGING FAILED banner: {st['last_error']}, since {st['since']}")
        check(doc(folder).get("failure", "").startswith("log write error"), "session.json records the failure at once")
        time.sleep(0.5)
        n = logfile.status()["write_errors"]
        check(n > 1, f"lines lost until the reopen are counted too ({n})")
        sim.disconnect()
        check(wait(lambda: sim.rl is None, 5) and doc(folder)["status"] == "failed"
              and doc(folder)["summary"]["writeErrors"] >= n, "the session ends failed, with its error count")
    finally:
        sim.stop_all()
        module.stop = True


def size_cap():
    print("=== the size cap is per session (B3-002) ===", flush=True)
    other = Session.start(L.CODE, "other")
    (other.dir / "bus_001.log").write_bytes(b"x" * 80)
    other.finish("completed")
    s = Session.start(L.CODE, "capped")
    old_cap = logfile.TOTAL_CAP_BYTES
    try:
        logfile.open_session(s)
        for i, name in enumerate(("bus_001.log", "raw_COM7_001.log", "bus_002.log")):
            p = s.dir / name
            p.write_bytes(b"x" * 60)
            os.utime(p, (1_700_000_000 + i * 10, 1_700_000_000 + i * 10))
        (s.dir / "ac_test_001.csv").write_bytes(b"y" * 500)
        logfile.TOTAL_CAP_BYTES = 100
        logfile._next_housekeep = 0.0
        with logfile._lock:
            logfile._housekeep()
        left = sorted(p.name for p in s.dir.iterdir())
        check(left == ["ac_test_001.csv", "bus_002.log", "session.json"], f"oldest parts of this session deleted: {left}")
        check(doc(s.dir)["notes"]["rotatedOut"] == ["bus_001.log", "raw_COM7_001.log"], "each deletion in session.json rotatedOut[]")
        check((other.dir / "bus_001.log").is_file(), "another session's files are never touched")
        check(logfile.status()["rotated_out"] == 2, "status() counts them")
    finally:
        logfile.TOTAL_CAP_BYTES = old_cap
        logfile.close_session()
        s.finish("completed")


def migration():
    print("=== old per-PC files move out of the program folder (A1-001) ===", flush=True)
    old = L.OLD_SETTINGS_FILE
    old.parent.mkdir(parents=True, exist_ok=True)
    # an old setting that pointed into the program folder: only compared below, never written to
    old_log_dir = str(HERE / "logs")  # legacy-read-only
    old.write_text(json.dumps({"bus": {"interface": "pcan", "channel": "PCAN_USBBUS1", "addr": "05"},
                               "paths": {"log_dir": old_log_dir}, "recorder": {"interval_s": 2.5}}), encoding="utf-8")
    L.OLD_SESSION_FILE.write_text("{}", encoding="utf-8")
    L.move_out_of_install_folder()
    saved = L.load_settings()
    check(saved["bus"]["interface"] == "pcan" and saved["recorder"]["interval_s"] == 2.5, "settings now in config.json")
    check("paths" not in RC.tool_settings(L.CODE) and "paths" not in saved, "the old log folder setting is dropped")
    check(not old.exists() and old.with_name(old.name + ".migrated").is_file(), "old settings renamed *.migrated")
    check((L.STATE_DIR / "load_sim_session.json").is_file() and not L.OLD_SESSION_FILE.exists(),
          "the resume checkpoint moved to %APPDATA%\\Rootline\\LOAD-SIM")
    L.save_settings("recorder", interval_s=0.5)
    check(RC.tool_settings(L.CODE)["recorder"] == {"interval_s": 0.5}, "saving goes to config.json tools.LOAD-SIM")


def main():
    install_before = RT.snapshot(HERE)
    for part in (migration, lifecycle, recording_alone, no_data_root, write_errors, size_cap):
        try:
            part()
        except Exception as exc:          # one broken part must not hide the others
            import traceback
            traceback.print_exc()
            check(False, f"{part.__name__}: {type(exc).__name__}: {exc}")
    after = RT.snapshot(HERE)
    changed = sorted(set(install_before.items()) ^ set(after.items()))
    check(not changed, f"nothing written in the program folder{': ' + str(changed[:5]) if changed else ''}")
    _RL.__exit__(None, None, None)
    shutil.rmtree(TMP, ignore_errors=True)
    print("\nALL PASSED" if not FAILED else f"\n{len(FAILED)} FAILED:\n  " + "\n  ".join(FAILED), flush=True)
    os._exit(0 if not FAILED else 1)       # daemon threads must not hold the exit


if __name__ == "__main__":
    main()
