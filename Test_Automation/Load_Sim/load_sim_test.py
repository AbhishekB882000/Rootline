"""Load_Sim test with no hardware: a fake BEG1K075G on a python-can virtual bus (it confirms
set commands like the real module) and a fake charger BLE link.

    py load_sim_test.py

Checks the BLE decoding (the Bluetooth ATE's own command definitions), the AC -> DC
calculation, the AC charger test, the automatic load (cycle timing, confirmed current, ON only
after the first confirmed current, OFF on Stop) and its safety stops (BLE timeout, zero DC
voltage, unconfirmed current: module OFF, run held, resumed), the latched trips, the manual lock-outs, and that rectifier mode is never sent.
Writes its sessions, settings and checkpoints to %TEMP% (its own Rootline config and data
folder): never to the real %APPDATA%\\Rootline or the program folder.
"""
import csv
import json
import os
import shutil
import struct
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import can                      # noqa: E402, F401 - fail at once when python-can is missing
import smr_can as S             # noqa: E402
import auto_load as AL          # noqa: E402
import ble_link                 # noqa: E402
import load_sim as L            # noqa: E402

from rootline_common import testing as RT  # noqa: E402

TMP = tempfile.mkdtemp(prefix="load_sim_test_")
_RL = RT.temp_rootline(TMP)                     # private config.json + data root, for the whole run
CFG_DIR, DATA_ROOT = _RL.__enter__()
L.STATE_DIR = L.Path(TMP) / "state"
L.OLD_SETTINGS_FILE = L.Path(TMP) / "old" / "load_sim_settings.json"
L.OLD_SESSION_FILE = L.Path(TMP) / "old" / "load_sim_session.json"
FAILED = []


from sim_fakes import FakeBle, FakeModule  # noqa: E402,F401  (shared with the EV Simulator dry run)


class ScriptedClient:
    """Stands in for the bleak client: for the n-th write, sends the scripted notification
    chunks after their delays (on the link's own loop, like real notifications)."""

    def __init__(self, link, script):
        self.link, self.script, self.writes, self.is_connected = link, script, [], True
        self.in_flight, self.max_in_flight = 0, 0

    async def write_gatt_char(self, _char, frame, response=None):
        import asyncio
        self.writes.append(bytes(frame))
        chunks = self.script[len(self.writes) - 1] if len(self.writes) <= len(self.script) else []
        loop = asyncio.get_running_loop()
        for delay, chunk in chunks:
            loop.call_later(delay, self.link._on_notify, None, bytearray(chunk))


class _Tx:
    properties = ["write"]


def ble_request_tests():
    defs = ble_link.load_definitions()
    r_volts = defs["10AC0A"]
    reply = bytes.fromhex("10AC0A00437B1E77")          # the bench's reply: 251.12 V
    value = struct.unpack(">f", reply[4:])[0]
    cases = [
        ("reply split, 0.3 s gap (was dropped)", [[(0.2, reply[:5]), (0.5, reply[5:])]], 1, 0),
        ("reply near the 1 s limit", [[(0.9, reply)]], 1, 0),
        ("no reply, then a reply to the retry", [[], [(0.1, reply)]], 2, 1),
        ("stray reply to another command first", [[(0.05, bytes.fromhex("10AC4F0042000000")), (0.3, reply)]], 1, 0),
        ("reply as hex text in two parts", [[(0.1, b"10AC0A0043"), (0.4, b"7B1E77")]], 1, 0),
    ]
    for name, script, writes, retries in cases:
        link = ble_link.BleLink()
        try:
            client = ScriptedClient(link, script)
            link._client, link._tx = client, _Tx()
            seen = []
            got = link.read_float(r_volts, on_retry=lambda attempt, error: seen.append(attempt))
            check(abs(got - value) < 1e-3 and len(client.writes) == writes and len(seen) == retries,
                  f"BLE {name}: {got:.2f} V, {len(client.writes)} send(s), {len(seen)} retry")
        except Exception as exc:
            check(False, f"BLE {name}: {exc}")
        finally:
            link._client = None
            link.close()
    link = ble_link.BleLink()
    try:
        client = ScriptedClient(link, [])
        link._client, link._tx = client, _Tx()
        t0 = time.monotonic()
        try:
            link.read_float(r_volts)
            check(False, "BLE never answers: fails after 2 retries")
        except ble_link.BleNoReply as exc:
            check(len(client.writes) == 3 and "2 retries" in str(exc),
                  f"BLE never answers: {len(client.writes)} sends in {time.monotonic() - t0:.1f} s, then '{exc}'")
    finally:
        link._client = None
        link.close()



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
    print(("   PASS  " if cond else "   FAIL  ") + text)
    if not cond:
        FAILED.append(text)
        _ci_error(f"FAIL {text}")


def wait(cond, timeout=6.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end and not cond():
        time.sleep(0.05)
    return cond()


def session(channel, ac_factor=1.0, **module_kw):
    """`ac_factor`: the charger's AC current relative to the module's power (1.1 = 10 % losses)."""
    module = FakeModule(channel, **module_kw); module.start()
    ble = FakeBle()
    # the charger's input current follows what the module really sinks: P_DC = V_DC x I_DC,
    # I_AC = P / (V_AC x PF), shared by the phases in use
    ble.values["10AC14"] = lambda: ac_factor * module.sink_a() * module.dc_v / (242.313 * 0.99)
    sim = L.LoadSim(ble_factory=lambda on_state=None: ble)
    ok, msg = sim.connect("virtual", channel, "00")
    assert ok, msg
    assert wait(lambda: sim.bus.snapshot()["answering"] and isinstance(sim.bus.values.get("max_a"), float), 10)
    assert wait(lambda: isinstance(sim.bus.values.get("dc_v"), float))
    return module, ble, sim


AUTO = {"phases": "single", "interval_ms": 500, "power_factor": 0.99, "efficiency_pct": 100,
        "aux_power_w": 0, "current_limit_a": 73, "cutoff_v": 200, "trip_pct": 10}


def main():
    print("=== BLE decoding and the calculation ===")
    defs = ble_link.load_definitions()
    check(defs["10AC4F"].frame("get") == bytes.fromhex("10AC4F00"), "rated-current GET is 10 AC 4F 00")
    check(ble_link.decode_float(defs["10AC4F"], bytes.fromhex("10AC4F0042000000")) == 32.0, "42 00 00 00 -> 32.0 A")
    check(defs["rated"].header == "10AC86" and defs["rated"].frame("get") == bytes.fromhex("10AC8600"),
          "dynamic rated current: GET 10 AC 86 00 (default)")
    check(defs["rated"].name.startswith("Dynamic"), "10AC86 uses its library definition")
    check(ble_link.decode_float(defs["rated"], bytes.fromhex("10AC860041D00000")) == 26.0, "41 D0 00 00 -> 26.0 A")
    blocked = ble_link.describe_error(ImportError("DLL load failed while importing _winrt: An Application Control "
                                                  "policy has blocked this file."), "BLE scan")
    check("ble_policy_check.bat" in blocked and "_winrt" in blocked,
          "a Windows Application Control block of _winrt is explained (cause + ble_policy_check.bat)")
    check(ble_link.describe_error(OSError("Bluetooth device is turned off"), "BLE scan")
          == "BLE scan failed: Bluetooth device is turned off", "other BLE scan errors are shown unchanged")
    tiny = ble_link.decode_float(defs["rated"], bytes.fromhex("10AC860000000002"))
    try:
        AL._checked("Rated current", AL.Reading(tiny, 0), *AL.RATED_CURRENT_RANGE, "A", 0, 5)
        check(False, "an implausible rated current is refused")
    except AL.MeasurementError as exc:
        check(True, f"an implausible rated current (00 00 00 02) is refused: {exc}")
    check(ble_link.rated_choice("10AC85") == "10AC86" and ble_link.rated_choice("10ac4f") == "10AC4F",
          "a saved 10AC85 choice falls back to 10AC86")
    check(abs(ble_link.decode_float(defs["10AC0A"], bytes.fromhex("10AC0A0043725021")) - 242.313) < 1e-3,
          "43 72 50 21 -> 242.313 V")
    r = AL.calculate(AL.AutoSettings("single"), AL.Reading(32.0, 0), [AL.Reading(242.313, 0)], AL.Reading(300.0, 0), 0.1)
    check(r.setpoint_a == 25.58, f"242.313 V x 32 A x 0.99 / 300 V = {r.dc_current_a:.4f} A -> set 25.58 A (10 mA steps)")
    try:
        AL.calculate(AL.AutoSettings("single"), AL.Reading(32.0, 0), [AL.Reading(242.313, 0)], AL.Reading(0.0, 0), 0.1)
        check(False, "zero DC voltage refused")
    except AL.MeasurementError:
        check(True, "zero DC voltage refused")

    print("=== BLE requests: late / split replies and retries (the real request code) ===")
    ble_request_tests()

    print("=== AC test ===")
    module, ble, sim = session("ls_test_ac")
    try:
        ok, msg = sim.test_start({"v_min": 200, "v_max": 250, "v_step": 50, "i_min": 5, "i_max": 10, "i_step": 5,
                                  "pattern": "step", "dwell_s": 1, "loops": 1, "sample_s": 0.5})
        check(ok, f"start: {msg}")
        check(wait(lambda: module.on), "module switched ON by the test")
        ok2, msg2 = sim.apply(200, 5)
        check(not ok2, f"manual Apply refused while the test runs: {msg2}")
        check(wait(lambda: not sim.test.active, 10) and sim.test.state == "done", f"test finished: {sim.test.message}")
        check(wait(lambda: not module.on), "module OFF at the end")
        with open(sim.test.csv_path, newline="", encoding="utf-8") as f:
            rows = list(csv.reader(f))
        check(len(rows) >= 3 and rows[0][:6] == ["time", "elapsed_s", "loop", "point", "set_v", "set_a"],
              f"CSV written ({len(rows) - 1} samples)")
        check(10.0 in module.currents(), "test point current 10 A reached the module")
        check(wait(lambda: bool(sim.test.pdf_path or sim.test.pdf_error), 20), "AC test PDF attempted")
        pdf = sim.test.pdf_path
        check(bool(pdf) and open(pdf, "rb").read(5) == b"%PDF-" and pdf.endswith("_summary.pdf"),
              f"AC test PDF summary next to the CSV: {os.path.basename(pdf) or sim.test.pdf_error}")
        ok, msg = sim.rec_start(0.2)
        check(ok, f"recording: {msg}")
        time.sleep(1.5)
        ok, msg = sim.rec_stop()
        pdf = sim.recorder.pdf_path
        check(bool(pdf) and open(pdf, "rb").read(5) == b"%PDF-",
              f"recording PDF summary next to the CSV: {os.path.basename(pdf) or sim.recorder.pdf_error}")
    finally:
        sim.stop_all(); module.stop = True

    print("=== automatic load: running ===")
    module, ble, sim = session("ls_test_auto")
    try:
        ok, msg = sim.auto_start({**AUTO, "phases": ""})
        check(not ok and "single-phase or three-phase" in msg, f"configuration must be chosen: {msg}")
        sim.ble = None
        ok, msg = sim.auto_start(AUTO)
        check(not ok and "BLE" in msg, f"BLE must be connected: {msg}")
        sim.ble = ble
        ok, msg = sim.auto_start({**AUTO, "cutoff_v": 350})
        check(not ok and "below" in msg, f"cut-off at/above the DC voltage refused: {msg}")
        ok, msg = sim.auto_start(AUTO)
        check(ok, f"start: {msg}")
        check(wait(lambda: 25.58 in module.currents()), "module got 25.58 A (32 A AC at 242.313 V, 300 V DC)")
        check(wait(lambda: module.on), "module ON after the first confirmed current")
        first_on = next(i for i, (reg, v) in enumerate(module.writes) if reg == (0x11, 0x10) and v == 0xA0)
        first_i = next(i for i, (reg, v) in enumerate(module.writes) if reg == (0x11, 0x02))
        check(first_i < first_on, "current set before ON (load mode, cut-off, current, then ON)")
        check(wait(lambda: sim.auto.cycles >= 6, 8), f"cycles run ({sim.auto.cycles})")
        periods = []
        start = sim.auto.cycles
        while sim.auto.cycles < start + 5:
            p = sim.auto.last.get("period_ms")
            if p and (not periods or periods[-1][0] != sim.auto.cycles):
                periods.append((sim.auto.cycles, p))
            time.sleep(0.05)
        values = [p for _, p in periods]
        check(values and all(450 <= p <= 600 for p in values), f"cycle period ~500 ms: {values}")
        check(ble.max_active == 1, "BLE requests never overlap")
        check(sim.auto.last.get("confirmed_a") == 25.58, "set-point confirmed by the module (25.58 A)")
        ok, msg = sim.apply(200, 5)
        check(not ok, f"manual Apply refused while the automatic load runs: {msg}")
        ble.values["10AC86"] = 16.0
        check(wait(lambda: 12.79 in module.currents(), 3), "rated current 16 A -> current follows (12.79 A)")
        ok, msg = sim.auto_stop()
        check(ok and "OFF confirmed" in msg, f"Stop: {msg}")
        check(not module.on, "module OFF")
        sent = len(module.currents())
        time.sleep(1.2)
        check(len(module.currents()) == sent, "no currents sent after Stop")
        ok, msg = sim.power(True)
        check(not ok and "Apply" in msg, f"manual ON needs a fresh Apply: {msg}")
    finally:
        sim.stop_all(); module.stop = True

    print("=== automatic load: safety stops ===")
    module, ble, sim = session("ls_test_dc0_start", dc_v=0.0)
    try:
        ok, msg = sim.auto_start({**AUTO, "cutoff_v": 1})
        check(not ok and not module.writes, f"0 V on the DC side: refused at start, nothing sent ({msg})")
    finally:
        sim.stop_all(); module.stop = True
    # (name, channel, module options, BLE failure, DC voltage dropped to 0 V while running, reason)
    cases = [("BLE timeout", "ls_test_ble", {}, "10AC86", False, "No reply"),
             ("DC voltage drops to 0 V", "ls_test_dc0", {}, None, True, "DC voltage"),
             ("unconfirmed current", "ls_test_nack", {"confirm_current": False}, None, False, "did not confirm")]
    for name, channel, kw, fail, drop_dc, reason in cases:
        module, ble, sim = session(channel, **kw)
        try:
            ble.fail = fail
            ok, msg = sim.auto_start(AUTO)
            check(ok, f"{name}: started ({msg})")
            if drop_dc:
                wait(lambda: module.on)
                module.dc_v = 0.0
            check(wait(lambda: sim.auto.state == "recovering" and sim.auto.recovery.holding, 8) and sim.auto.active,
                  f"{name}: held, not ended")
            check(reason in sim.auto.recovery.fault.text, f"{name}: reason '{sim.auto.recovery.fault.text}'")
            check("OFF confirmed" in sim.auto.outcome and not module.on, f"{name}: {sim.auto.outcome}")
            ble.fail, module.dc_v, module.confirm_current = None, 300.0, True
            check(wait(lambda: sim.auto.state == "running" and module.on and module.ilim == 25580, 25),
                  f"{name}: cause gone, resumed by itself at {module.ilim / 1000:g} A")
        finally:
            sim.stop_all(); module.stop = True

    print("=== current checks ===")
    module, ble, sim = session("ls_test_ac_ok")
    try:
        sim.auto_start(AUTO)
        check(wait(lambda: module.on) and wait(lambda: sim.auto.cycles >= 8, 8), "nominal: running")
        last = sim.auto.last
        check(abs(last["ac_max_a"] - 32.0) < 0.02 and last["rated_cmd"] == "10AC86",
              f"nominal: AC current {last['ac_max_a']:.3f} A = rated 32 A from {last['rated_cmd']}")
        ble.values["10AC86"] = 26.0                      # the charger heats up and derates
        check(wait(lambda: 20.79 in module.currents(), 3),
              "dynamic rated current 32 -> 26 A: DC current follows to 20.79 A (242.313 V x 26 A x 0.99 / 300 V)")
        time.sleep(3)
        check(sim.auto.active, "derating: no trip while the load follows it")
    finally:
        sim.stop_all(); module.stop = True

    module, ble, sim = session("ls_test_ac_5pct", ac_factor=1.05)    # the charger draws 5 % more
    try:
        sim.auto_start(AUTO)
        check(wait(lambda: sim.auto.cycles >= 12, 10), "AC 5 % above rated: running")
        last = sim.auto.last
        check(sim.auto.active and last["setpoint_a"] == 25.58,
              f"not cut back, not tripped: set-point stays {last['setpoint_a']} A with AC {last['ac_max_a']:.2f} A")
    finally:
        sim.stop_all(); module.stop = True

    for name, channel, kw, set_ac, reason in (
            ("AC current stuck above rated", "ls_test_ac_trip", {}, 40.0, "AC current"),
            ("module sinks more than set", "ls_test_dc_trip", {"dc_factor": 1.3}, 32.0, "Measured DC current")):
        module, ble, sim = session(channel, **kw)
        try:
            ble.values["10AC14"] = lambda value=set_ac, m=module: value if m.on else 0.0
            sim.auto_start(AUTO)
            check(wait(lambda: sim.auto.recovery.snapshot()["latched"], 10), f"{name}: latched")
            why = sim.auto.recovery.fault.text
            check(reason in why and "3 cycles" in why, f"{name}: '{why}'")
            time.sleep(6)
            check(sim.auto.recovery.snapshot()["latched"] and not module.on, f"{name}: never resumes by itself")
            check("OFF confirmed" in sim.auto.outcome and not module.on, f"{name}: {sim.auto.outcome}")
        finally:
            sim.stop_all(); module.stop = True

    print("=== alarm history, set parameters and readings ===")
    module, ble, sim = session("ls_test_alarms")
    try:
        check(sim.bus.snapshot()["alarms"] == [], "no alarms at first (info flags such as 'DC side off' are not alarms)")
        sim.auto_start(AUTO)
        wait(lambda: module.on and (sim.bus.values.get("dc_a") or 0) != 0)
        module.dc_v = 250.0
        check(wait(lambda: sim.bus.values.get("dc_v") == 250.0), "DC voltage sagged to 250 V")
        module.alarm = (6, 2)                            # Module protection
        check(wait(lambda: len(sim.bus.snapshot()["alarms"]) == 1), "the alarm is listed once")
        row = sim.bus.snapshot()["alarms"][0]
        check(row["label"] == "Module protection" and row["sev"] == "critical" and row["cleared"] == "", f"active: {row}")
        check(row["min_dc_v"] == 250.0 and row["max_dc_a"] >= 25.0, "with the lowest DC V and highest DC A before it")
        time.sleep(2)
        check(len(sim.bus.snapshot()["alarms"]) == 1, "still one row while it stays active")
        module.alarm = None
        check(wait(lambda: sim.bus.snapshot()["alarms"][0]["cleared"] != ""), "cleared when the module stops reporting it")
        module.alarm = (6, 2)
        check(wait(lambda: len(sim.bus.snapshot()["alarms"]) == 2), "the same alarm again is a new row")
        snap = json.loads(json.dumps(sim.snapshot(0, False), default=str))
        check(snap["session"]["raw"]["current_limit_a"] == AUTO["current_limit_a"], "the run's settings are in the page state")
        reads = {r["key"]: r for r in snap["bus"]["readings"]}
        check(set(reads) == {v[0] for v in S.READS.values()} - {"status", "inv_status"} and reads["dc_v"]["value"] == 250.0,
              f"every module reading is in the page state ({len(reads)})")
        sim.auto_stop(); sim.disconnect()
        check(sim.bus.snapshot()["alarms"][-1]["cleared"] == "disconnected", "Disconnect closes an active alarm, the history stays")
    finally:
        sim.stop_all(); module.stop = True

    print("=== Power OFF ends the automatic load ===")
    module, ble, sim = session("ls_test_off")
    try:
        sim.auto_start(AUTO)
        wait(lambda: module.on)
        ok, msg = sim.power(False)
        check(ok and not sim.auto.active and not module.on, f"Power OFF: {msg}")
        check(not any(reg == (0x21, 0x10) and v == S.MODE_RECTIFIER for reg, v in module.writes),
              "rectifier mode (A0) never sent")
    finally:
        sim.stop_all(); module.stop = True

    shutil.rmtree(TMP, ignore_errors=True)
    print("\nALL PASSED" if not FAILED else f"\n{len(FAILED)} FAILED")
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(main())
