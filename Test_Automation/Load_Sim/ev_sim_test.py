"""EV Simulator tests, no hardware: the pure profile / limits / SOC functions, the EV_Sim.xlsx
loader, and whole sessions on a python-can virtual bus (fake module + fake charger).

    py ev_sim_test.py          everything (~3 min)
    py ev_sim_test.py --quick  unit tests only (seconds)

Writes its sessions and settings to %TEMP% (its own Rootline config and data folder): never to
the real %APPDATA%\\Rootline or the program folder.
"""
import csv
import os
import re
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ev_data  # noqa: E402
import ev_profile as P  # noqa: E402

from rootline_common import testing as RT  # noqa: E402

FAILED = []
TMP = Path(tempfile.mkdtemp(prefix="ev_sim_test_"))
_RL = RT.temp_rootline(TMP)                     # private config.json + data root, for the whole run
CFG_DIR, DATA_ROOT = _RL.__enter__()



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


def near(a, b, tol=1e-6):
    return abs(a - b) <= tol


# -- the profile ---------------------------------------------------------------
def profile_tests():
    print("=== target_current(): every phase boundary ===")
    I = 20.0
    p = P.ProfileParams()                                   # time ramp 10 s, ramp-down from 99 %
    cases = [
        (0.0, 0.0, 0.0, P.RAMP_UP, "start SOC, t = 0 s: 0 A, ramp-up"),
        (0.5, 5.0, 10.0, P.RAMP_UP, "t = 5 s of a 10 s ramp: half"),
        (1.0, 10.0, I, P.BULK, "t = 10 s: ramp done, bulk"),
        (2.0, 60.0, I, P.BULK, "2 % (time mode ignores the SOC ramp end)"),
        (95.0, 60.0, I, P.BULK, "95 % without taper: still bulk"),
        (98.99, 60.0, I, P.BULK, "just below 99 %: bulk"),
        (99.0, 60.0, I, P.RAMP_DOWN, "99 %: ramp-down starts at I_target"),
        (99.5, 60.0, 10.0, P.RAMP_DOWN, "99.5 %: half"),
        (100.0, 60.0, 0.0, P.COMPLETE, "100 %: 0 A, complete"),
        (99.96, 60.0, 0.0, P.COMPLETE, f"from {P.COMPLETE_SOC} %: complete"),
    ]
    for soc, t, want_a, want_phase, text in cases:
        a, ph = P.target_current(soc, t, I, p)
        check(near(a, want_a, 1e-6) and ph == want_phase, f"{text}: {a:.3f} A {ph}")

    taper = P.ProfileParams(taper=True)
    for soc, want_a, want_phase, text in [
            (94.99, I, P.BULK, "taper on, below 95 %: bulk"),
            (95.0, I, P.TAPER, "taper on, 95 %: taper starts at I_target"),
            (97.5, I * (1 - 0.5 * 0.9), P.TAPER, "97.5 %: halfway to 10 %"),
            (99.0, I * (1 - 0.8 * 0.9), P.TAPER, "99 %: taper replaces the 99 % ramp-down"),
            (99.9, I * (1 - 0.98 * 0.9), P.TAPER, "99.9 %: near 10 % of I_target"),
            (100.0, 0.0, P.COMPLETE, "100 %: complete")]:
        a, ph = P.target_current(soc, 60.0, I, taper)
        check(near(a, want_a, 1e-6) and ph == want_phase, f"{text}: {a:.3f} A {ph}")

    soc_mode = P.ProfileParams(rampup_mode=P.RAMPUP_SOC)
    for soc, want_a, want_phase, text in [
            (0.0, P.IEC_MIN_A, P.RAMP_UP, "SOC ramp, 0 %: first step 6 A (else it never starts)"),
            (1.0, 10.0, P.RAMP_UP, "SOC ramp, 1 % of 0-2 %: half"),
            (2.0, I, P.BULK, "SOC ramp, 2 %: bulk")]:
        a, ph = P.target_current(soc, 0.0, I, soc_mode)
        check(near(a, want_a) and ph == want_phase, f"{text}: {a:.3f} A {ph}")
    a, ph = P.target_current(0.0, 0.0, 4.0, soc_mode)
    check(near(a, 4.0), f"SOC ramp, I_target 4 A < 6 A: first step capped at I_target ({a:g} A)")

    start50 = P.ProfileParams(start_soc=50.0)
    a, ph = P.target_current(50.0, 0.0, I, start50)
    check(near(a, 0.0) and ph == P.RAMP_UP, "start SOC 50 %, time ramp: 0 A at t = 0")
    a, ph = P.target_current(50.0, 10.0, I, start50)
    check(near(a, I) and ph == P.BULK, "start SOC 50 %, t = 10 s: bulk")
    soc50 = P.ProfileParams(start_soc=50.0, rampup_mode=P.RAMPUP_SOC)
    a, ph = P.target_current(50.0, 0.0, I, soc50)
    check(near(a, I) and ph == P.BULK, "start SOC 50 % above the SOC ramp end: no SOC ramp (bulk)")
    soc1 = P.ProfileParams(start_soc=1.0, rampup_mode=P.RAMPUP_SOC)
    a, _ = P.target_current(1.5, 0.0, I, soc1)
    check(near(a, 10.0), f"start SOC 1 %, SOC ramp to 2 %: 1.5 % = half ({a:g} A)")
    a, _ = P.target_current(50.0, 60.0, 0.0, p)
    check(near(a, 0.0), "I_target 0 A (charger offers nothing): 0 A")
    for bad in (dict(start_soc=100), dict(rampup_mode="x"), dict(rampup_time_s=0), dict(taper_end_fraction=2)):
        try:
            P.ProfileParams(**bad).validate()
            check(False, f"invalid {bad} refused")
        except ValueError:
            check(True, f"invalid {bad} refused")


def limit_tests():
    print("=== the current target ===")
    v = P.vehicle_limit(14.3, 14.3, 1)
    a, why = P.i_target(32.0, v)
    check(near(a, 14.3) and why == P.LIMIT_VEHICLE, f"Tata Tiago EV MR 3.3 kW on a 32 A charger: {a} A, {why}")
    v = P.vehicle_limit(15.9, 32.0, 3)
    a, why = P.i_target(10.0, v)
    check(near(a, 10.0) and why == P.LIMIT_CHARGER, f"Creta Electric 11 kW 3-ph on a 10 A charger: {a} A, {why}")
    v = P.vehicle_limit(15.9, 32.0, 1)
    a, why = P.i_target(16.0, v)
    check(near(v, 32.0) and near(a, 16.0) and why == P.LIMIT_CHARGER and P.phases_used(3, 1) == 1,
          f"3-ph OBC (Creta) on a 1-ph 16 A charger: vehicle limit {v} A (Max_A_on_1ph_Charger), {a} A, 1 phase")
    a, why = P.i_target(32.0, 31.9, 20.0)
    check(near(a, 20.0) and why == P.LIMIT_HARDWARE, f"load hardware below both: {a} A, {why}")
    check(P.phases_used(1, 3) == 1 and P.phases_used(3, 3) == 3, "phases used: 1-ph OBC on 3-ph = 1; 3-ph on 3-ph = 3")
    hw = P.hardware_max_ac(73.0, 300.0, [242.313], 0.99, 1.0, 0.0)
    check(near(hw, 73 * 300 / (0.99 * 242.313), 1e-9), f"hardware max AC: 73 A DC at 300 V = {hw:.2f} A at 242.3 V")


def soc_tests():
    print("=== battery: SOC and energy ===")
    soc, kwh = P.soc_step(0.0, 3300.0, 0.92, 3600.0, 19.2)
    check(near(kwh, 3.3) and near(soc, 3.3 * 0.92 / 19.2 * 100),
          f"3.3 kW for 1 h, 92 %, 19.2 kWh: +{soc:.4f} % SOC, {kwh:.3f} kWh")
    check(near(kwh * 0.92 / 19.2 * 100, soc), "energy in x efficiency = SOC change x usable kWh")
    total_soc, total_kwh = 10.0, 0.0
    for _ in range(1000):
        total_soc, k = P.soc_step(total_soc, 7200.0, 0.92, 1.0, 30.0)
        total_kwh += k
    check(near(total_kwh * 0.92 / 30.0 * 100, total_soc - 10.0, 1e-9), "1000 small steps: energy matches the SOC change")
    soc, kwh = P.soc_step(99.0, 7200.0, 0.92, 3600.0, 30.0)
    check(near(soc, 100.0) and near(kwh, 0.30 / 0.92, 1e-9), f"a step past 100 % stops at 100 %, energy cut to fill it ({kwh:.4f} kWh)")
    check(near(P.expected_energy_kwh(19.2, 20.0, 0.92), 19.2 * 0.8 / 0.92), "expected energy: usable x (100 - start) / 100 / efficiency")
    check(P.remaining_sim_s(50.0, 30.0, 0.92, 0.0) is None, "remaining time: none at 0 W")


def verdict_tests():
    print("=== verdict ===")
    t = P.VerdictTracker(P.Tolerances(), rampup_expected_s=9.5)
    for i in range(30):
        t.add(i * 0.5, P.RAMP_UP if i < 21 else P.BULK, min(16.0, i * 0.8), [min(16.0, i * 0.8) - 0.1], 16.0, i >= 25)
    r = t.result(True, 0, 100, 10, 10, 1, 600, 1, 15, 16.0)
    check(r["overall"] == "PASS" and r["checks"]["rampup"]["verdict"] == "PASS", f"good run: {r['overall']}")
    t2 = P.VerdictTracker(P.Tolerances(), rampup_expected_s=9.5)
    for i in range(30):
        t2.add(i * 0.5, P.BULK, 16.0, [14.5], 16.0, True)
    r2 = t2.result(True, 0, 100, 10, 10, 1, 600, 1, 15, 16.0)
    check(r2["checks"]["accuracy"]["verdict"] == "FAIL" and r2["overall"] == "FAIL",
          f"1.5 A low at 16 A (allowed 0.8 A): accuracy {r2['checks']['accuracy']['verdict']}")
    r3 = t.result(False, 0, 40, 4, 10, 1, 600, 1, 15, 16.0)
    check(r3["overall"] == "INCOMPLETE", "stopped early, checks passed: INCOMPLETE")


# -- the spreadsheet -----------------------------------------------------------
def loader_tests():
    print("=== EV_Sim.xlsx loader ===")
    cat = ev_data.load()
    check(not cat.error and len(cat.vehicles) == 78, f"shipped EV_Sim.xlsx: {len(cat.vehicles)} vehicles, error '{cat.error}'")
    tiago = cat.get("TATA_TIAGO_EV_MR_3P3KW")
    check(tiago is not None and tiago.max_a_per_phase == 14.3 and tiago.est_full_charge_h == 6.3 and not tiago.computed,
          "Tiago EV MR 3.3 kW: cached formula values (14.3 A, 6.3 h)")
    check(cat.settings["Nominal_V_per_phase"] == 230 and cat.settings["Taper_End_Fraction"] == 0.1,
          "Settings read by name (230 V, taper end 0.1)")
    mismatched = [v.vehicle_id for v in cat.vehicles if
                  ev_data.formula_max_a_per_phase(v.obc_kw, v.obc_phases, 230) != v.max_a_per_phase
                  or ev_data.formula_max_a_on_1ph(v.obc_kw, v.obc_phases, 230, 32) != v.max_a_on_1ph_charger
                  or ev_data.formula_est_full_h(v.battery_kwh_usable, v.obc_kw, 0.92) != v.est_full_charge_h]
    check(not mismatched, f"the code's formulas give Excel's cached values for all 78 rows {mismatched[:3]}")

    import openpyxl
    path = TMP / "synthetic.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "EV_Sim"
    header = ["Notes", "Vehicle_ID", "Brand", "Model", "OBC_kW", "OBC_Phases", "OBC_Option", "Battery_kWh_Gross",
              "Battery_kWh_Usable", "Max_A_per_phase", "Max_A_on_1ph_Charger", "Est_Full_Charge_h", "Display_Name",
              "Include", "Data_Quality"]                    # columns in another order: found by name
    ws.append(header)
    ws.append(["", "GOOD_1PH", "Acme", "One", 7.4, 1, "Standard", 50, 48, 32.2, 32.2, 7.0, "Acme One", "Y", "Verified"])
    ws.append(["", "NOCACHE_3PH", "Acme", "Three", 11, 3, "Standard", 60, 58, "=E3*1000/(230*F3)", "=E3", "=I3",
               "", "y", "Estimated"])                       # formulas, no cached values (openpyxl never computes)
    ws.append(["", "HIDDEN", "Acme", "Hidden", 7.4, 1, "", 40, 40, 32.2, 32.2, 5.9, "Hidden", "N", ""])
    ws.append(["", "NO_KW", "Acme", "NoKw", None, 1, "", 40, 40, None, None, None, "", "Y", ""])
    ws.append(["", "BAD_PH", "Acme", "BadPh", 11, "three", "", 40, 40, None, None, None, "", "Y", ""])
    ws.append(["", "TEXT_KW", "Acme", "TextKw", "7.2", 1, "", 40, "40", None, None, None, "", "Y", ""])
    ws.append(["", "GOOD_1PH", "Acme", "Dup", 7.4, 1, "", 40, 40, 32.2, 32.2, 5.9, "Dup", "Y", ""])
    s = wb.create_sheet("Settings")
    s.append(["Setting", "Value", "Unit", "Meaning"])
    s.append(["Taper_End_Fraction", 0.2, "", ""])           # rows in another order: read by name
    s.append(["Nominal_V_per_phase", 230, "V", ""])
    s.append(["Charge_Efficiency", 0.9, "", ""])
    s.append(["Max_A_1ph_for_3ph_OBC", 16, "A", ""])
    s.append(["Rampup_End_SOC", "two", "%", ""])            # not numeric: default + warning
    wb.save(path)
    cat = ev_data.load(path)
    ids = [v.vehicle_id for v in cat.vehicles]
    check(ids == ["GOOD_1PH", "NOCACHE_3PH", "TEXT_KW"], f"good rows kept, Include=N / bad / duplicate skipped: {ids}")
    warn = " ".join(cat.warnings)
    check("NO_KW" in warn and "BAD_PH" in warn and "GOOD_1PH (duplicate)" in warn and "HIDDEN" not in warn,
          "one warning lists the skipped IDs (not the Include=N row)")
    n = cat.get("NOCACHE_3PH")
    check(n is not None and n.max_a_per_phase == 15.9 and n.max_a_on_1ph_charger == 16
          and n.est_full_charge_h == ev_data.formula_est_full_h(58, 11, 0.9)
          and n.display_name == "Acme Three (60 kWh) - 11 kW 3-ph OBC" and len(n.computed) == 4,
          f"no formula cache: computed in code ({n.max_a_per_phase if n else '-'} A, "
          f"{n.max_a_on_1ph_charger if n else '-'} A on 1-ph, {n.est_full_charge_h if n else '-'} h)")
    check(cat.settings["Taper_End_Fraction"] == 0.2 and cat.settings["Max_A_1ph_for_3ph_OBC"] == 16
          and cat.settings["Rampup_End_SOC"] == 2.0 and "Rampup_End_SOC" in warn,
          "Settings: read by name; a non-numeric one falls back to its default with a warning")
    missing = ev_data.load(TMP / "nope.xlsx")
    check(missing.error.startswith("Vehicle data file not found") and not missing.vehicles, f"missing file: '{missing.error}'")
    wb2 = openpyxl.Workbook()
    wb2.active.title = "Other"
    wb2.save(TMP / "nosheet.xlsx")
    nosheet = ev_data.load(TMP / "nosheet.xlsx")
    check('no sheet "EV_Sim"' in nosheet.error, f"missing sheet: '{nosheet.error}'")
    check(ev_data.excel_round(14.35, 1) == 14.4 and ev_data.excel_round(0.25, 1) == 0.3, "Excel rounding (half away from zero)")


# -- whole sessions on the virtual bus --------------------------------------------
def _session(vehicle_id, charger, rated, **ev_raw):
    import load_sim as L
    import sim_fakes as F
    L.STATE_DIR = TMP / "state"
    L.OLD_SETTINGS_FILE = TMP / "old" / "load_sim_settings.json"
    L.OLD_SESSION_FILE = TMP / "old" / "load_sim_session.json"
    channel = f"ev_test_{time.time_ns()}"
    module = F.FakeModule(channel)
    module.start()
    ble = F.FakeBle()
    ble.values["10AC86"] = float(rated)
    sim = L.LoadSim(ble_factory=lambda on_state=None: ble)
    vehicle = sim.ev_catalogue.get(vehicle_id)
    F.charger_follows(module, ble, P.phases_used(vehicle.obc_phases, 3 if charger == "three" else 1))
    ok, msg = sim.connect("virtual", channel, "00")
    assert ok, msg
    assert F.wait(lambda: sim.bus.snapshot()["answering"] and isinstance(sim.bus.values.get("max_a"), float)
                  and isinstance(sim.bus.values.get("dc_v"), float), 10)
    raw = {**dict(L.DEFAULTS["auto"]), "phases": charger, "vehicle_id": vehicle_id, **ev_raw}
    ok, msg = sim.ev_start(raw)
    assert ok, msg
    assert sim.rl is not None and sim.ev.folder == sim.rl.dir, "the run writes into the session folder"
    return module, ble, sim, F


def _until(cond, timeout):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


def session_tests():
    print("=== following the charger, pause / resume, stops (virtual bus, 1x) ===")
    module, ble, sim, F = _session("HYUNDAI_CRETA_ELECTRIC_STANDARD_11KW", "three", 32, rampup_time_s=2, time_factor=1)
    e = lambda: sim.ev.snapshot()["ev"]  # noqa: E731
    try:
        check(_until(lambda: e()["phase"] == P.BULK and abs(e()["cmd_a"] - 15.9) < 0.01, 10),
              f"3-ph Creta on a 32 A three-phase charger: bulk at 15.9 A (vehicle-limited), cmd {e()['cmd_a']}")
        check(set(ble.requests) >= {"10ACA7", "10ACA9", "10AC0B", "10AC0C", "10AC67"}, "three phases read, charger state read")
        check(module.on, "module ON")
        ble.values["10AC86"] = 10.0
        t0 = time.monotonic()
        check(_until(lambda: e()["cmd_a"] <= 10.0 + 1e-6 and e()["limiting"] == P.LIMIT_CHARGER, 5),
              f"offer 32 -> 10 A: commanded {e()['cmd_a']} A within {time.monotonic() - t0:.1f} s, {e()['limiting']}")
        ble.values["10AC86"] = 32.0
        t0 = time.monotonic()
        check(_until(lambda: abs(e()["cmd_a"] - 15.9) < 0.01, 5.0),
              f"offer back to 32 A: 15.9 A again within {time.monotonic() - t0:.1f} s (limit 5 s)")
        ble.values["10AC86"] = 3.0
        t0 = time.monotonic()
        check(_until(lambda: e()["charger_paused"] and e()["cmd_a"] == 0.0, 5),
              f"offer 3 A (< 6 A): paused, 0 A after {time.monotonic() - t0:.1f} s; module still ON: {module.on}")
        check(sim.ev.active and module.on, "paused by the charger: session holds, module ON at 0 A")
        ble.values["10AC86"] = 32.0
        check(_until(lambda: not e()["charger_paused"] and abs(e()["cmd_a"] - 15.9) < 0.01, 8),
              "offered 32 A again: resumes (soft start) to 15.9 A")
        import ev_sim
        check(ev_sim.CHARGER_STATES[4] == "CHARGING" and ev_sim.CHARGER_STATES[7] == "EVSE_SUSPENDED"
              and 8 not in ev_sim.CHARGER_STATES and e()["charger_state_text"] == "CHARGING",
              f"10AC67 firmware numbering: 4 = {e()['charger_state_text']}")
        ble.values["10AC67"] = 7
        t0 = time.monotonic()
        check(_until(lambda: e()["charger_paused"] and e()["cmd_a"] == 0.0, 5) and module.on,
              f"10AC67 = 7 EVSE_SUSPENDED: paused, 0 A after {time.monotonic() - t0:.1f} s, module ON")
        ble.values["10AC67"] = 9
        check(_until(lambda: not e()["charger_paused"] and abs(e()["cmd_a"] - 15.9) < 0.01, 8),
              "10AC67 = 9 EV_SUSPENDED (the EV's own 0 A): not a pause, charging resumes")
        for state, name in ((5, "FAULT"), (6, "FINISHING"), (11, "CHARGER_UNAVAILABLE")):
            ble.values["10AC67"] = state
            check(_until(lambda: e()["charger_paused"], 3), f"10AC67 = {state} {name}: pauses")
        ble.values["10AC67"] = 8
        check(_until(lambda: not e()["charger_paused"] and e()["charger_state_text"] == "unknown (8)", 3),
              "10AC67 = 8 (not in the table): logged as unknown, does not pause")
        ble.values["10AC67"] = 4
        check(_until(lambda: abs(e()["cmd_a"] - 15.9) < 0.01, 8), "10AC67 = 4 CHARGING: back to 15.9 A")
        ok, msg = sim.ev_pause()
        t0 = time.monotonic()
        check(_until(lambda: e()["cmd_a"] == 0.0, 5) and module.on,
              f"operator Pause: ramps to 0 A in {time.monotonic() - t0:.1f} s, holds, module ON")
        cmds = [r for r in module.currents()][-8:]
        check(any(0 < c < 15.9 * 0.99 * 720 / 300 for c in cmds), f"Pause ramps down, not an instant cut: DC {cmds}")
        sim.ev_resume()
        check(_until(lambda: abs(e()["cmd_a"] - 15.9) < 0.01, 8), "Resume: back to 15.9 A")
        events = " | ".join(text for _, text in sim.ev.tracker.events)
        check("10 A" in events and "below 6 A" in events and "Paused by the operator" in events, f"events logged: {events[:160]}…")
        n_before = len(module.currents())
        t0 = time.monotonic()
        ok, msg = sim.ev_stop()
        took = time.monotonic() - t0
        tail = module.currents()[n_before:]
        check(1.0 <= took <= 6.0 and not module.on and sim.ev.state == "stopped",
              f"Stop: ramped over {took:.1f} s, then module OFF ({msg})")
        check(len(tail) >= 2 and tail[-1] == 0.0 and all(a >= b for a, b in zip(tail, tail[1:])),
              f"Stop ramp DC set-points fall to 0 A: {tail}")
        v = sim.ev.verdict
        check(v is not None and v["overall"] in ("INCOMPLETE", "FAIL", "PASS"), f"verdict after Stop: {v and v['overall']}")
        name = Path(sim.ev.csv_path).name
        check(re.fullmatch(r"EVSim_HYUNDAI_CRETA_ELECTRIC_STANDARD_11KW_32A(_\d+)?\.csv", name) is not None,  # the session folder has the time
              f"CSV name: {name}")
        with open(sim.ev.csv_path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        check(rows and set(["timestamp", "soc_pct", "phase", "i_cmd_A", "i_meas_R_A", "i_meas_Y_A", "i_meas_B_A",
                            "v_V", "kW", "kWh", "limiting_factor"]) <= set(rows[0]), f"CSV columns, {len(rows)} rows")
        check(Path(sim.ev.summary_path).is_file(), f"summary file: {Path(sim.ev.summary_path).name}")
        pdf = sim.ev.pdf_path
        check(bool(pdf) and Path(pdf).read_bytes()[:5] == b"%PDF-" and Path(pdf).stem == Path(sim.ev.csv_path).stem + "_summary",
              f"PDF summary after Stop: {Path(pdf).name if pdf else sim.ev.pdf_error}")
    finally:
        sim.stop_all()
        module.stop = True

    print("=== Power OFF (hard), lost BLE, 1-ph OBC on a 3-ph charger ===")
    module, ble, sim, F = _session("TATA_TIAGO_EV_MR_3P3KW", "three", 32, rampup_time_s=2, time_factor=1)
    try:
        check(_until(lambda: abs(sim.ev.snapshot()["ev"]["cmd_a"] - 14.3) < 0.01, 10), "1-ph Tiago on a 3-ph charger: 14.3 A")
        check(not ({"10ACA7", "10ACA9"} & set(ble.requests)), "1-ph OBC: only the R phase is read")
        t0 = time.monotonic()
        ok, msg = sim.power(False)
        check(ok and time.monotonic() - t0 < 2.5 and not module.on and sim.ev.state == "stopped",
              f"Power OFF: module OFF at once ({time.monotonic() - t0:.1f} s, no ramp): {msg}")
    finally:
        sim.stop_all()
        module.stop = True
    module, ble, sim, F = _session("TATA_TIAGO_EV_MR_3P3KW", "single", 32, rampup_time_s=2, time_factor=1)
    try:
        check(_until(lambda: module.on, 10), "running")
        ble.fail = "10AC86"
        check(_until(lambda: sim.ev.state == "recovering" and not module.on and "confirmed" in sim.ev.outcome, 10),
              f"BLE lost: held, module OFF at once ({sim.ev.recovery.fault.text} {sim.ev.outcome})")
        sim.ev_stop()
        check(sim.ev.state == "stopped", f"Stop while held: {sim.ev.message}")
        sim.ev._thread.join(30)               # the PDF is written just after the verdict
        check(sim.ev.verdict is not None, "verdict written after a fault")
        check(bool(sim.ev.pdf_path) and Path(sim.ev.pdf_path).is_file(), "PDF summary written after a fault too")
    finally:
        sim.stop_all()
        module.stop = True


def can_loss_tests():
    print("=== CAN lost mid-run: hold, resume, Disconnect/Connect, Resume now, End, Start again ===")
    module, ble, sim, F = _session("HYUNDAI_CRETA_ELECTRIC_STANDARD_11KW", "three", 32, rampup_time_s=2, time_factor=1)
    e = lambda: sim.ev.snapshot()["ev"]  # noqa: E731
    channel = sim.bus.channel
    module.self_off_s = 2.0
    try:
        check(_until(lambda: abs(e()["cmd_a"] - 15.9) < 0.01, 10) and module.on, "EV charging at 15.9 A")
        module.unplug()
        t0 = time.monotonic()
        check(_until(lambda: sim.ev.state == "can_lost", 8) and sim.ev.active,
              f"cable pulled: EV simulator HELD (not ended) after {time.monotonic() - t0:.1f} s")
        soc = e()["soc"]
        time.sleep(2.5)
        check(e()["soc"] == soc and not module.on and sim.ev.state == "can_lost",
              f"while held: SOC frozen at {soc} %, module OFF, still held")
        ok, msg = sim.run_resume("ev")
        check(not ok and "not answering" in msg, f"Resume now while CAN is down is refused: {msg}")
        ok, msg = sim.run_restart("ev")
        check(not ok, f"Start again while CAN is down is refused: {msg}")
        module.plug()
        t0 = time.monotonic()
        check(_until(lambda: sim.ev.state == "running" and module.on and abs(e()["cmd_a"] - 15.9) < 0.01, 15),
              f"cable back: resumed by itself, module ON, soft start back to 15.9 A in {time.monotonic() - t0:.1f} s")
        events = " | ".join(text for _, text in sim.ev.tracker.events)
        check("CAN lost" in events and "CAN back" in events, "CAN lost / back are session events")

        module.unplug()
        check(_until(lambda: sim.ev.state == "can_lost", 8), "pulled again: held")
        ok, msg = sim.disconnect()
        check(ok and sim.ev.state == "can_lost" and "still waiting" in msg,
              f"Disconnect while held keeps the run waiting: {msg}")
        module.plug()
        ok, msg = sim.connect("virtual", channel, "00")
        check(ok and _until(lambda: sim.ev.state == "running" and module.on, 15),
              "Connect again: the held run resumes")

        sim.ev.can.auto_resume = False
        module.unplug()
        check(_until(lambda: sim.ev.state == "can_lost", 8), "pulled a third time: held")
        module.plug()
        check(_until(lambda: sim.ev.snapshot()["recovery"]["holding"]
                     and not sim.ev.snapshot()["recovery"]["waiting_for"], 8), "module answering again (no auto-resume)")
        ok, msg = sim.run_resume("ev")
        check(ok and _until(lambda: sim.ev.state == "running" and module.on, 8), f"Resume now: {msg}")

        module.unplug()
        check(_until(lambda: sim.ev.state == "can_lost", 8), "pulled a fourth time: held")
        ok, msg = sim.run_end("ev")
        sim.ev._thread.join(30)
        check(ok and sim.ev.state == "stopped" and "waiting for CAN" in sim.ev.message,
              f"End while held: {sim.ev.state}: {sim.ev.message}")
        check(bool(sim.ev.pdf_path) and Path(sim.ev.pdf_path).is_file(), "PDF written after End while held")
        text = Path(sim.ev.summary_path).read_text(encoding="utf-8")
        check("lost 4 time(s)" in text, "summary records the CAN losses: "
              + next((ln.strip() for ln in text.splitlines() if ln.startswith("CAN")), "-"))
    finally:
        sim.stop_all()
        module.stop = True

    module, ble, sim, F = _session("HYUNDAI_CRETA_ELECTRIC_STANDARD_11KW", "three", 32, rampup_time_s=2, time_factor=1)
    try:
        check(_until(lambda: module.on, 10), "EV running (Start again)")
        first = sim.ev
        first.can.auto_resume = False
        module.unplug()
        check(_until(lambda: first.state == "can_lost", 8), "held")
        module.plug()
        check(_until(lambda: not first.snapshot()["recovery"]["waiting_for"] and first.snapshot()["recovery"]["holding"], 8),
              "answering again")
        ok, msg = sim.run_restart("ev")
        check(ok and sim.ev is not first and first.state == "stopped" and _until(lambda: sim.ev.state == "running" and module.on, 10),
              f"Start again: old run ended, a new one runs ({msg[:90]}…)")
        check(bool(first.pdf_path) and first.csv_path != sim.ev.csv_path, "the ended run kept its own CSV / PDF")
    finally:
        sim.stop_all()
        module.stop = True

    print("--- automatic load and AC test ---")
    import load_sim as L
    module, ble, sim, F = _session("HYUNDAI_CRETA_ELECTRIC_STANDARD_11KW", "three", 32, rampup_time_s=2, time_factor=1)
    try:
        sim.ev_stop()
        ok, msg = sim.auto_start({**dict(L.DEFAULTS["auto"]), "phases": "three"})
        check(ok and _until(lambda: module.on and sim.auto.state == "running", 10), f"automatic load running: {msg[:60]}")
        module.unplug()
        check(_until(lambda: sim.auto.state == "can_lost", 8) and sim.auto.active, "automatic load: cable pulled -> held")
        module.plug()
        check(_until(lambda: sim.auto.state == "running" and module.on and module.ilim > 0, 15),
              f"automatic load: resumed by itself, module ON at {module.ilim / 1000:g} A")
        sim.auto_stop()
        ok, msg = sim.test_start({"v_min": 200, "v_max": 200, "v_step": 0, "i_min": 5, "i_max": 5, "i_step": 0,
                                  "dwell_s": 60, "loops": 1, "sample_s": 0.5})
        check(ok and _until(lambda: module.on, 5), f"AC test running: {msg[:50]}")
        module.unplug()
        check(_until(lambda: sim.test.state == "can_lost", 10) and sim.test.active, "AC test: cable pulled -> held")
        module.plug()
        check(_until(lambda: sim.test.state == "running" and module.on and module.ilim == 5000, 15),
              "AC test: resumed by itself, point re-applied, module ON")
        sim.test_stop()
        sim.test._thread.join(30)
        check(sim.test.state == "stopped" and bool(sim.test.pdf_path), f"AC test stopped, PDF {Path(sim.test.pdf_path).name}")
    finally:
        sim.stop_all()
        module.stop = True


def dry_runs():
    print("=== dry runs, 0-100 % at 600x ===")
    import ev_sim
    out = {}
    for vid, charger in (("TATA_TIAGO_EV_MR_3P3KW", "single"), ("HYUNDAI_CRETA_ELECTRIC_STANDARD_11KW", "three")):
        snap = ev_sim.dry_run(vid, charger, 32.0, 600, out=str(TMP / "dry"), verbose=False)
        e = snap["ev"]
        v = e["verdict"]
        out[vid] = e
        check(v["overall"] == "PASS" and v["complete"] and e["soc"] >= P.COMPLETE_SOC,
              f"{vid} on a {charger}-phase 32 A charger: {v['overall']}, SOC {e['soc']} %, "
              f"{e['kwh']} kWh in {e['elapsed_real_s']} s real")
        check(bool(e["pdf"]) and Path(e["pdf"]).read_bytes()[:5] == b"%PDF-", f"PDF: {e['pdf'] or e['pdf_error']}")
        print("\n".join("      " + line for line in Path(e["summary"]).read_text(encoding="utf-8").splitlines()[-9:]))
    return out


def main():
    profile_tests()
    limit_tests()
    soc_tests()
    verdict_tests()
    loader_tests()
    if "--quick" not in sys.argv:
        session_tests()
        can_loss_tests()
        dry_runs()
    print("\nALL PASSED" if not FAILED else f"\n{len(FAILED)} FAILED:\n  " + "\n  ".join(FAILED))
    sys.stdout.flush()
    os._exit(0 if not FAILED else 1)          # daemon threads (virtual buses) must not hold the exit


if __name__ == "__main__":
    main()
