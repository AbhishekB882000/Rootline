"""Brain (layer 3): whole runs of TC01-TC13 against the simulated station."""

from __future__ import annotations

import json
import threading

import pytest

from ate.brain import Database, run_ate
from ate.brain.chooser import Chooser
from ate.brain.identify import identify
from ate.brain.results import TestResult, overall
from ate.connections import Bench, Cancelled
from ate.sim import SimWorld, make_devices
from ate.sim.world import SIM_PART_NUMBER
from ate.skills import Skills
from ate.skills import settings as skill_settings

SIM_PN = SIM_PART_NUMBER  # the part number as the BLE read decodes it (ASCII)


def fast_limits(**over):
    limits = json.loads((skill_settings.ROOT / "settings" / "limits.json").read_text())
    limits.update(
        {
            "start_limit_s": 0.3,
            "no_start_watch_s": 0.3,
            "stop_limit_s": 0.3,
            "boot_line_limit_s": 0.6,
            "reply_after_boot_s": 1.5,
            "pwm_wait_s": 0.3,
            "cp_step_s": 0.0,
        }
    )
    limits.update(over)
    return limits


def fast_skills():
    cfg = skill_settings.load()
    cfg["meter"].update({"poll_s": 0.01, "standby_samples": 2})
    cfg["uart"]["poll_s"] = 0.01
    return cfg


@pytest.fixture
def sim_db():
    db = Database(":memory:")
    db.add_part_number(SIM_PN, "7.4", "Spin LC", simulated=True, note="SIM entry")
    return db


@pytest.fixture
def make_world():
    def make(mode=0, load="regen", faults=(), **charger):
        world = SimWorld(load_kind=load)
        world.heartbeat_s = 0.01
        world.charger.boot_delay_s = 0.05
        world.charger.mode = mode
        world.charger.faults = set(faults)
        for k, v in charger.items():
            setattr(world.charger, k, v)
        return world

    return make


def do_run(cfg, world, tmp_path, db, limits=None, seed=7, before=None):
    devices = make_devices(world, list(cfg.links))
    if before:
        before(devices)
    holder = {}
    with Bench(cfg, devices, tmp_path) as bench:
        holder["run"] = run_ate(
            bench, Skills(bench, fast_skills()), db, limits or fast_limits(), seed=seed
        )
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    return holder["run"], report, devices


def by_key(report):
    return {r["key"]: r for r in report["results"]}


def result(report, key):
    return by_key(report)[key]["result"]


# ---- whole runs ----------------------------------------------------------------
@pytest.mark.parametrize("arrival", [0, 1])
def test_a_good_charger_passes_in_either_arrival_mode(
    cfg, make_world, tmp_path, sim_db, arrival
):
    world = make_world(mode=arrival)
    run, report, _ = do_run(cfg, world, tmp_path, sim_db)
    failed = {
        k: (r["result"], r["notes"])
        for k, r in by_key(report).items()
        if r["required"] and r["result"] != "PASS"
    }
    assert failed == {} and report["overall"] == "PASS"
    assert result(report, "TC05 (mode 0)") == "PASS"
    assert result(report, "TC07 (mode 1)") == "PASS"
    assert world.charger.mode == arrival  # TC13 restored the delivery mode
    assert world.charger.cp == "12V" and world.load_set_a == 0.0  # safe state
    assert (
        report["simulated"]
        and "SIMULATED database entry" in by_key(report)["TC02"]["notes"]
    )


def test_every_check_keeps_its_time_and_value(cfg, make_world, tmp_path, sim_db):
    _, report, _ = do_run(cfg, make_world(), tmp_path, sim_db)
    tc05 = by_key(report)["TC05 (mode 0)"]
    current = next(c for c in tc05["checks"] if c["what"] == "input current")
    assert current["t"] is not None and current["value"] > 30
    assert "after the later of" in current["note"]


def test_mode_0_stop_command_test_is_skipped_and_not_required(
    cfg, make_world, tmp_path, sim_db
):
    _, report, _ = do_run(cfg, make_world(mode=0), tmp_path, sim_db)
    tc08 = by_key(report)["TC08"]
    assert tc08["result"] == "NOT_TESTED" and tc08["required"] is False


def test_switch_off_time_is_never_claimed(cfg, make_world, tmp_path, sim_db):
    _, report, _ = do_run(cfg, make_world(), tmp_path, sim_db)
    for key in ("TC09", "TC10"):
        assert "stopped, switch-off time not verified" in by_key(report)[key]["notes"]


def test_without_a_load_current_proof_is_not_verified(
    cfg, make_world, tmp_path, sim_db
):
    _, report, _ = do_run(cfg, make_world(load="none"), tmp_path, sim_db)
    assert result(report, "TC05 (mode 0)") == "NOT_VERIFIED"
    assert (
        "start accepted, output not verified"
        in by_key(report)["TC05 (mode 0)"]["notes"]
    )
    assert result(report, "TC09") == "NOT_VERIFIED"
    assert result(report, "TC06 (mode 1)") == "NOT_VERIFIED"
    assert report["overall"] == "NOT PASS" and report["counts"]["NOT_VERIFIED"] >= 4


def test_resistive_load_from_the_station_setting(cfg, make_world, tmp_path, sim_db):
    limits = fast_limits(
        station={
            "resistive_load_fitted": True,
            "resistive_load_rated_a": 16.0,
            "regen_test_current_a": None,
        }
    )
    _, report, _ = do_run(cfg, make_world(load="resistive"), tmp_path, sim_db, limits)
    assert report["load"]["kind"] == "resistive"
    assert result(report, "TC05 (mode 0)") == "PASS"


def test_resistive_load_with_no_current_fails_with_relay_advice(
    cfg, make_world, tmp_path, sim_db
):
    limits = fast_limits(
        station={
            "resistive_load_fitted": True,
            "resistive_load_rated_a": 16.0,
            "regen_test_current_a": None,
        }
    )
    world = make_world(load="resistive", faults={"relay_open"})
    _, report, _ = do_run(cfg, world, tmp_path, sim_db, limits)
    tc05 = by_key(report)["TC05 (mode 0)"]
    assert tc05["result"] == "FAIL"
    assert "check charger relay and load wiring" in tc05["notes"]
    assert any("Charger relay or load wiring" in c for c in tc05["causes"])


# ---- identification ------------------------------------------------------------------
def test_unknown_part_number_stops_the_run_and_never_guesses(cfg, make_world, tmp_path):
    run, report, _ = do_run(cfg, make_world(), tmp_path, Database(":memory:"))
    assert result(report, "TC02") == "NOT_TESTED"
    assert "unknown part number" in report["stopped"]
    assert all(
        r["result"] == "NOT_TESTED"
        for k, r in by_key(report).items()
        if k not in ("TC01", "TC02")
    )
    assert report["overall"] == "NOT PASS"


def test_part_number_and_version_mismatch_is_possible_wrong_firmware(
    cfg, make_world, tmp_path
):
    db = Database(":memory:")
    db.add_part_number(SIM_PN, "22", "Spin GD", simulated=True)
    _, report, _ = do_run(cfg, make_world(), tmp_path, db)
    assert result(report, "TC02") == "FAIL"
    assert "possible wrong firmware" in report["stopped"]


def test_identify_rules(sim_db):
    limits = fast_limits()
    ok = identify(SIM_PN, "35.32.9.77", "AA", sim_db, limits)
    assert ok.problem == "" and ok.max_current_a == 32 and ok.expected_duty_pct == 53.33
    assert (
        "unknown software version"
        in identify(SIM_PN, "99.1.0.0", "AA", sim_db, limits).problem
    )
    assert identify(SIM_PN, "35.32.9.77", "AA", sim_db, limits).known_unit is True


# ---- judging failures ----------------------------------------------------------------
def test_mode_unknown_stops_mode_tests(cfg, make_world, tmp_path, sim_db, monkeypatch):
    world = make_world()
    real = world.charger.ble
    monkeypatch.setattr(
        world.charger,
        "ble",
        lambda f: "10acad0000000009" if f.startswith("10acad00") else real(f),
    )
    _, report, _ = do_run(cfg, world, tmp_path, sim_db)
    assert result(report, "TC03") == "FAIL" and "mode unknown" in report["stopped"]


def test_pwm_not_matching_the_rating_fails_with_cause(
    cfg, make_world, tmp_path, sim_db
):
    _, report, _ = do_run(cfg, make_world(duty_pct=40.0), tmp_path, sim_db)
    tc04 = by_key(report)["TC04"]
    assert tc04["result"] == "FAIL"
    assert any("Wrong database entry" in c for c in tc04["causes"])


def test_charging_without_a_start_command_fails_tc06(cfg, make_world, tmp_path, sim_db):
    world = make_world(mode=1, faults={"unauthorised_start"})
    _, report, _ = do_run(cfg, world, tmp_path, sim_db)
    tc06 = by_key(report)["TC06 (mode 1)"]
    assert tc06["result"] == "FAIL"
    assert "charging started without a start command" in tc06["notes"]


def test_stuck_relay_stops_the_run_in_safe_state_with_a_warning(
    cfg, make_world, tmp_path, sim_db
):
    world = make_world(faults={"relay_stuck"})
    _, report, _ = do_run(cfg, world, tmp_path, sim_db)
    assert result(report, "TC09") == "FAIL"
    assert any("stuck relay" in w for w in report["warnings"])
    assert "Possible stuck relay" in report["stopped"]
    assert result(report, "TC10") == "NOT_TESTED"
    steps = {e["step"]: e["ok"] for e in report["safe_state"]}
    assert steps["cp_idle"] and steps["load_current_zero"]


def test_mode_not_saved_after_reset(cfg, make_world, tmp_path, sim_db):
    _, report, _ = do_run(cfg, make_world(faults={"no_mode_save"}), tmp_path, sim_db)
    assert result(report, "TC11") == "PASS"
    assert result(report, "TC12") == "FAIL"
    assert "reset worked, setting was not saved" in by_key(report)["TC12"]["notes"]
    assert "the mode did not change in TC12" in by_key(report)["TC06 (mode 1)"]["notes"]


def test_no_boot_line_fails_tc11_with_cause(cfg, make_world, tmp_path, sim_db):
    _, report, _ = do_run(cfg, make_world(faults={"no_boot_line"}), tmp_path, sim_db)
    tc11 = by_key(report)["TC11"]
    assert tc11["result"] == "FAIL"
    assert any("Reset not carried out, or UART problem" in c for c in tc11["causes"])


def test_ble_start_failing_is_diagnosed_without_changing_the_result(
    cfg, make_world, tmp_path, sim_db
):
    sim_db.count_use("start", "cms")  # BLE is now the least used: TC07 picks it
    world = make_world(mode=1, faults={"ble_start_ignored"})
    _, report, _ = do_run(cfg, world, tmp_path, sim_db)
    tc07 = by_key(report)["TC07 (mode 1)"]
    assert tc07["result"] == "FAIL"
    assert any("start by cms worked" in n for n in tc07["notes"])
    assert any("BLE side, not the power side" in c for c in tc07["causes"])


def test_tc13_resets_by_a_different_method_than_tc12(cfg, make_world, tmp_path, sim_db):
    _, report, _ = do_run(cfg, make_world(), tmp_path, sim_db)
    resets = [c for c in report["method_choices"] if c["action"] == "reset"]
    assert resets[-1]["picked"] != resets[0]["picked"]
    assert resets[0]["picked"] not in resets[-1]["usable"]


# ---- links lost during a run ---------------------------------------------------------
def test_dso_lost_makes_pwm_not_verified_and_the_run_continues(
    cfg, make_world, tmp_path, sim_db
):
    _, report, _ = do_run(
        cfg, make_world(), tmp_path, sim_db, before=lambda d: d["dso"].unplug()
    )
    assert result(report, "TC01") == "ATE_ERROR"
    assert result(report, "TC04") == "NOT_VERIFIED"
    assert result(report, "TC05 (mode 0)") == "PASS"
    assert report["finished"]


def test_ble_lost_from_the_start_means_no_identification(
    cfg, make_world, tmp_path, sim_db
):
    _, report, _ = do_run(
        cfg, make_world(), tmp_path, sim_db, before=lambda d: d["ble"].unplug()
    )
    assert result(report, "TC02") == "NOT_TESTED"
    assert "identification incomplete" in report["stopped"]


def test_io_card_lost_mid_run_is_ate_error_in_safe_state(
    cfg, make_world, tmp_path, sim_db, monkeypatch
):
    world = make_world()
    calls = {"n": 0}

    def before(devices):
        original = devices["io_card"].set_cp

        def flaky(level):
            calls["n"] += 1
            if calls["n"] > 12:
                devices["io_card"].unplug()
            return original(level)

        devices["io_card"].set_cp = flaky

    run, report, _ = do_run(cfg, world, tmp_path, sim_db, before=before)
    assert report["run_result"] == "ATE_ERROR"
    assert report["overall"] == "NOT PASS" and report["stopped"]
    decision = next(d for d in report["link_decisions"] if d["link"] == "io_card")
    assert decision["result"] == "ATE_ERROR" and decision["side"] == "ate"
    assert "RUN ENDED AS ATE_ERROR" in (tmp_path / "report.txt").read_text()


def test_can_lost_while_charging_stops_charging_first(
    cfg, make_world, tmp_path, sim_db
):
    world = make_world()

    def before(devices):
        original = devices["can_load"].set_current

        def drop_after_set(amps):
            original(amps)
            if amps > 0:
                devices["can_load"].unplug()

        devices["can_load"].set_current = drop_after_set
        original_read = devices["can_load"].read_set_current
        devices["can_load"].read_set_current = original_read

    _, report, _ = do_run(cfg, world, tmp_path, sim_db, before=before)
    decision = next(d for d in report["link_decisions"] if d["link"] == "can_load")
    assert decision["action"] == "stop_charging_then_safe"
    assert world.charger.cp == "12V"


def test_cancel_ends_in_safe_state_with_a_saved_report(
    cfg, make_world, tmp_path, sim_db
):
    world = make_world()
    devices = make_devices(world, list(cfg.links))
    with pytest.raises(Cancelled):
        with Bench(cfg, devices, tmp_path) as bench:
            threading.Timer(0.3, bench.cancel).start()
            run_ate(
                bench,
                Skills(bench, fast_skills()),
                sim_db,
                fast_limits(no_start_watch_s=5.0, start_limit_s=5.0),
                seed=1,
            )
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert report["overall"] == "NOT PASS" and not report["finished"]
    assert any(r["result"] == "NOT_TESTED" for r in report["results"])
    assert world.charger.cp == "12V" and world.load_set_a == 0.0


# ---- methods, results, database ------------------------------------------------------
def test_same_seed_same_choices(cfg, make_world, tmp_path, sim_db):
    a = do_run(cfg, make_world(), tmp_path / "a", Database(":memory:"), seed=42)
    b = do_run(cfg, make_world(), tmp_path / "b", Database(":memory:"), seed=42)
    for db_run in (a, b):
        assert db_run[1]["seed"] == 42
    pick = [[c["picked"] for c in r[1]["method_choices"]] for r in (a, b)]
    assert pick[0] == pick[1]


def test_chooser_keeps_the_least_used_and_records_everything(bench, sim_db):
    skills = Skills(bench, fast_skills())
    sim_db.count_use("reset", "ble")
    sim_db.count_use("reset", "cms")
    choice = Chooser(skills.methods, sim_db, seed=3).choose("reset", "test")
    assert choice.least_used == ["rms"] and choice.picked == "rms"
    assert choice.counts == {"ble": 1, "cms": 1, "rms": 0} and choice.seed == 3


def test_no_usable_method_gives_none(bench, sim_db, devices):
    for name in ("ble", "cms"):
        devices[name].unplug()
        bench.link(name).health_check()
    skills = Skills(bench, fast_skills())
    assert Chooser(skills.methods, sim_db, 1).choose("start", "test").picked is None


def test_overall_is_pass_only_when_every_required_test_passes():
    good = [TestResult("TC01").set("PASS"), TestResult("x", required=False)]
    assert overall(good)[0] == "PASS"
    bad = good + [TestResult("TC02").set("NOT_VERIFIED")]
    verdict, counts = overall(bad)
    assert verdict == "NOT PASS" and counts["NOT_VERIFIED"] == 1


def test_run_is_stored_in_the_database(cfg, make_world, tmp_path, sim_db):
    run, report, _ = do_run(cfg, make_world(), tmp_path, sim_db)
    row = sim_db.conn.execute(
        "SELECT overall, mac, report_path FROM runs WHERE id = ?", (run.run_id,)
    ).fetchone()
    assert row[0] == "PASS" and row[1] == "SIM:00:00:00:00:01"
    n = sim_db.conn.execute(
        "SELECT COUNT(*) FROM results WHERE run_id = ?", (run.run_id,)
    ).fetchone()[0]
    assert n == len(report["results"])
    assert (
        (tmp_path / "report.txt")
        .read_text(encoding="utf-8")
        .startswith("EV charger ATE report  [SIMULATION]")
    )


def test_electrical_safety_tests_are_listed_not_tested(
    cfg, make_world, tmp_path, sim_db
):
    _, report, _ = do_run(cfg, make_world(), tmp_path, sim_db)
    for name in ("earth leakage", "overcurrent", "earth continuity"):
        r = by_key(report)[name]
        assert r["result"] == "NOT_TESTED" and r["required"] is False
