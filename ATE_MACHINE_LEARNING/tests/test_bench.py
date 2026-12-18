"""Bench: health of every link (TC01 basis), loss rules and the safe state."""

from __future__ import annotations

import json
import time

import pytest

from ate.connections import Bench, Cancelled, LinkError, RealHardwareRefused, settings
from tests.conftest import fast_raw


def drive_to_charging(bench, devices, amps=16.0):
    """Plug and charge (mode 0): CP 12V -> 9V -> 6V, load set after charging starts."""
    io = devices["io_card"]
    for level in ("12V", "9V", "6V"):
        bench.link("io_card").command(
            f"CP {level}",
            lambda lv=level: io.set_cp(lv),
            confirm=lambda lv=level: io.read_cp() == lv,
        )
    load = devices["can_load"]
    bench.link("can_load").command(
        "set current",
        lambda: load.set_current(amps),
        confirm=lambda: load.read_set_current() == amps,
    )


def test_every_enabled_link_is_healthy_in_simulation(bench, cfg):
    results = bench.health_all()
    enabled = {n for n, ls in cfg.links.items() if ls.enabled}
    assert {n for n, h in results.items() if h.ok} == enabled
    assert not results["rfid"].ok  # planned: kept disabled


def test_real_hardware_is_refused_without_an_explicit_request(devices, tmp_path):
    raw = fast_raw()
    raw["mode"] = "real"
    with pytest.raises(RealHardwareRefused):
        Bench(settings.parse(raw), devices, tmp_path)


def test_bad_loss_action_in_settings_is_refused():
    with pytest.raises(ValueError, match="on_loss"):
        settings.parse(fast_raw(ble={"on_loss": "keep_going"}))


@pytest.mark.parametrize("name", ["io_card", "ext_meter"])
def test_losing_io_card_or_meter_ends_the_run_in_safe_state(
    bench, devices, world, name
):
    drive_to_charging(bench, devices)
    devices[name].fail_next("no_reply", 10)
    with pytest.raises(LinkError):
        bench.link(name).read("read", devices[name].ping)
    decision = bench.on_link_lost(name, drawing_current=True)
    assert decision.result == "ATE_ERROR" and decision.ends_run
    assert bench.run_result == "ATE_ERROR"
    assert world.load_set_a == 0.0
    steps = {r.step: r.ok for r in bench.safe_state_results}
    assert steps["load_current_zero"] and steps["save_logs"]
    if name == "ext_meter":  # the IO card still works
        assert world.charger.cp == "12V" and not world.charger.charging()


def test_can_lost_while_drawing_current_stops_charging_first(bench, devices, world):
    drive_to_charging(bench, devices)
    assert world.charger.charging()
    devices["can_load"].unplug()
    with pytest.raises(LinkError):
        bench.link("can_load").read("status", devices["can_load"].ping)
    decision = bench.on_link_lost("can_load", drawing_current=True)
    assert (
        decision.action == "stop_charging_then_safe" and decision.result == "ATE_ERROR"
    )
    kinds = [e["kind"] for e in bench.journal.events()]
    first_stop = next(
        i
        for i, e in enumerate(bench.journal.events())
        if e.get("step") == "stop_charging_now"
    )
    assert first_stop < kinds.index("safe_state_start")
    assert world.charger.cp == "12V" and not world.charger.charging()
    load_step = next(
        r for r in bench.safe_state_results if r.step == "load_current_zero"
    )
    assert not load_step.ok  # CAN is gone, the step is still tried


def test_can_lost_with_no_current_continues_not_verified(bench, devices):
    devices["can_load"].unplug()
    bench.link("can_load").health_check()
    decision = bench.on_link_lost("can_load", drawing_current=False)
    assert decision.result == "NOT_VERIFIED" and not decision.ends_run
    assert bench.run_result == ""


@pytest.mark.parametrize(
    "name,result",
    [
        ("ble", "NOT_TESTED"),
        ("cms", "NOT_TESTED"),
        ("rms", "NOT_TESTED"),
        ("uart", "NOT_VERIFIED"),
        ("dso", "NOT_VERIFIED"),
    ],
)
def test_charger_side_and_proof_links_do_not_end_the_run(bench, devices, name, result):
    devices[name].unplug()
    bench.link(name).health_check()
    decision = bench.on_link_lost(name)
    assert decision.result == result and not decision.ends_run
    assert not bench.safe_state_results  # no safe state for these
    assert name in decision.message and "ATE side" in decision.message


def test_loss_message_says_when_the_side_is_unknown(bench, devices):
    devices["ble"].fail_next("no_reply", 1)
    devices["ble"].fail_next("garbled", 3)
    bench.link("ble").health_check()
    decision = bench.on_link_lost("ble")
    assert "unknown which side" in decision.message


def test_every_safe_state_step_runs_even_if_one_before_fails(bench, devices, world):
    drive_to_charging(bench, devices)
    devices["can_load"].go_silent()  # step 1 will time out
    results = bench.safe_state("test")
    assert [r.step for r in results] == [
        "load_current_zero",
        "stop_charging",
        "cp_idle",
        "save_logs",
    ]
    assert [r.ok for r in results] == [False, True, True, True]
    assert world.charger.cp == "12V"
    devices["can_load"].speak()


def test_safe_state_is_bounded_in_time_when_the_io_card_hangs(bench, devices):
    devices["io_card"].go_silent()
    started = time.monotonic()
    results = bench.safe_state("io card hung")
    assert time.monotonic() - started < 3.0
    assert [r.ok for r in results] == [True, False, False, True]  # logs are still saved
    devices["io_card"].speak()


def test_safe_state_ignores_an_operator_cancel(bench, devices, world):
    drive_to_charging(bench, devices)
    bench.cancel()
    results = bench.safe_state("cancelled")
    assert all(r.ok for r in results)
    assert world.charger.cp == "12V" and world.load_set_a == 0.0


@pytest.mark.parametrize(
    "exc", [RuntimeError("bug"), Cancelled("operator"), KeyboardInterrupt()]
)
def test_every_exit_path_ends_in_safe_state(cfg, devices, world, tmp_path, exc):
    with pytest.raises(type(exc)):
        with Bench(cfg, devices, tmp_path) as bench:
            drive_to_charging(bench, devices)
            assert world.charger.charging()
            raise exc
    assert world.charger.cp == "12V" and world.load_set_a == 0.0
    assert not world.charger.charging()
    saved = [
        json.loads(line)
        for line in (tmp_path / "connections.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    start = next(e for e in saved if e["kind"] == "safe_state_start")
    assert type(exc).__name__ in start["reason"]
    assert saved[-1]["kind"] == "close"


def test_normal_end_also_runs_safe_state(cfg, devices, world, tmp_path):
    with Bench(cfg, devices, tmp_path) as bench:
        drive_to_charging(bench, devices)
    assert world.charger.cp == "12V" and not world.charger.charging()
