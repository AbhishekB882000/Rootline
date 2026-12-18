"""Skills layer against simulated devices: every skill, failure and timeout paths."""

from __future__ import annotations

import copy
import threading
import time

import pytest

from ate.connections import Cancelled, LinkError, NotConfirmed
from ate.connections.link import LOST
from ate.skills import Skills, SkillUnavailable, settings
from ate.skills.charger import ascii_of_reply


@pytest.fixture
def skill_cfg():
    raw = settings.load()
    raw["meter"]["poll_s"] = 0.01
    raw["uart"]["poll_s"] = 0.01
    return raw


@pytest.fixture
def skills(bench, skill_cfg):
    return Skills(bench, skill_cfg)


def charging(skills, world, mode=0):
    world.charger.mode = mode
    for level in ("12V", "9V", "6V"):
        skills.io.set_cp(level)


# ---- BLE: identification and mode --------------------------------------------------
def test_identification_reads(skills):
    assert skills.ble.read_sw_version().value == "35.32.0.0-SIM"
    assert skills.ble.read_mac().value == "SIM:00:00:00:00:01"
    assert skills.ble.read_gun_state().value == "AVAILABLE"


def test_part_number_is_decoded_from_hex_to_ascii(skills):
    obs = skills.ble.read_part_number()
    assert obs.value == "SIM1" and "10ac4d0053494d31" in obs.note


def test_part_number_joins_several_frames_and_drops_padding():
    two = "10ac4d00" + b"AB-1".hex() + "10ac4d00" + b"23\0\0".hex()
    assert ascii_of_reply(two) == "AB-123"


@pytest.mark.parametrize("reply", ["not hex", "10ac4d0000000000", ""])
def test_unreadable_part_number_is_none_never_guessed(
    skills, world, monkeypatch, reply
):
    monkeypatch.setattr(world.charger, "ble", lambda frame: reply)
    obs = skills.ble.read_part_number()
    assert obs.value is None and "not readable" in obs.note


def test_read_mode_gives_0_or_1(skills, world):
    assert skills.ble.read_mode().value == 0
    world.charger.mode = 1
    assert skills.ble.read_mode().value == 1


def test_any_other_mode_reply_is_mode_unknown_never_guessed(skills, world, monkeypatch):
    monkeypatch.setattr(world.charger, "ble", lambda frame: "10acad0000000007")
    obs = skills.ble.read_mode()
    assert obs.value is None and "mode unknown" in obs.note


def test_no_reply_to_read_mode_is_a_link_failure(skills, devices, bench):
    devices["ble"].fail_next("no_reply", 4)
    with pytest.raises(LinkError):
        skills.ble.read_mode()
    assert bench.link("ble").state == LOST


def test_set_mode_is_not_judged_and_applies_after_reset(skills, world):
    sent = skills.ble.set_mode(1)
    assert sent.accepted is None and "after a reboot" in sent.note
    assert skills.ble.read_mode().value == 0
    skills.ble.reset()
    time.sleep(0.2)
    assert skills.ble.read_mode().value == 1


def test_set_mode_with_a_lost_reply_is_not_sent_again(skills, devices, bench):
    devices["ble"].fail_next("lost_reply")
    with pytest.raises(NotConfirmed):
        skills.ble.set_mode(1)
    assert devices["ble"].calls.count("frame 10acad0100000001") == 1
    assert bench.link("ble").usable  # one lost reply does not lose the link


# ---- start / stop / reset ---------------------------------------------------------
def test_ble_start_and_stop_in_start_stop_mode(skills, world):
    charging(skills, world, mode=1)
    assert not world.charger.charging()
    assert skills.ble.start().accepted is True
    assert world.charger.charging()
    assert skills.ble.stop().accepted is True
    assert not world.charger.charging()


@pytest.mark.parametrize("action", ["start", "stop", "reset"])
def test_ble_command_with_lost_reply_is_never_resent(skills, devices, action):
    item = {"start": "start", "stop": "stop", "reset": "soft_reset"}[action]
    devices["ble"].fail_next("lost_reply")
    with pytest.raises(NotConfirmed):
        getattr(skills.ble, action)()
    assert devices["ble"].calls.count(f"action {item}") == 1


def test_ble_command_to_a_hung_charger_ends_within_its_time_limit(skills, devices):
    devices["ble"].go_silent()
    started = time.monotonic()
    with pytest.raises(NotConfirmed):
        skills.ble.start()
    assert time.monotonic() - started < 1.0
    devices["ble"].speak()


def test_cms_start_and_stop(skills, world, devices):
    charging(skills, world, mode=1)
    start = skills.cms.start()
    assert start.accepted and world.charger.charging()
    assert start.reply == {"status": "Accepted"}
    assert skills.cms.stop().accepted and not world.charger.charging()


def test_cms_stop_without_a_transaction_sends_nothing(skills, devices):
    sent = skills.cms.stop()
    assert sent.accepted is False and "no active transaction" in sent.note
    assert "RemoteStopTransaction" not in devices["cms"].calls


def test_cms_rejected_is_recorded_not_hidden(skills, devices, monkeypatch):
    monkeypatch.setattr(devices["cms"], "send", lambda a, p: {"status": "Rejected"})
    sent = skills.cms.start()
    assert sent.accepted is False and sent.reply == {"status": "Rejected"}


def test_cms_reset_reboots_and_the_csms_link_drops_while_booting(skills, world):
    assert skills.cms.reset().accepted
    assert not world.charger.booted
    with pytest.raises(NotConfirmed):  # not connected while booting
        skills.cms.start()


def test_rms_reset(skills, world, skill_cfg, bench):
    assert skills.rms.reset().accepted and world.charger.boots == 1
    time.sleep(0.2)
    other = copy.deepcopy(skill_cfg)
    other["rms"]["reset_ctrl_type"] = 5
    sent = Skills(bench, other).rms.reset()
    assert sent.accepted is False and sent.reply == {"result": 4}


def test_planned_skills_are_unavailable(skills):
    with pytest.raises(SkillUnavailable, match="card fixture"):
        skills.rfid.start()
    with pytest.raises(SkillUnavailable, match="mains"):
        skills.mains.power_cut()


# ---- IO card --------------------------------------------------------------------
def test_set_cp_is_confirmed_by_reading_it_back(skills, devices):
    devices["io_card"].fail_next("lost_reply")
    assert skills.io.set_cp("9V").accepted
    assert devices["io_card"].calls.count("set CP 9V") == 1
    obs = skills.io.read_cp()
    assert obs.value == "9V" and "not proof of charging" in obs.note


def test_supply_on_off(skills, devices):
    skills.io.set_supply(False)
    assert devices["io_card"].supply_on is False
    skills.io.set_supply(True)
    assert devices["io_card"].supply_on is True


# ---- meters ---------------------------------------------------------------------
def test_standby_current_is_measured_before_start(skills):
    obs = skills.meter.measure_standby()
    assert obs.value == pytest.approx(0.3) and "mean of 5" in obs.note


def test_wait_for_current_records_time_and_value(skills, world):
    skills.load.set_current(16.0)
    charging(skills, world)
    since = skills.meter.now()
    watch = skills.meter.wait_current_at_least(15.0, since, limit_s=1.0)
    assert watch.met and watch.value_met == pytest.approx(16.3)
    assert watch.seconds is not None and watch.seconds < 1.0
    assert watch.samples


def test_wait_for_current_gives_up_at_the_limit(skills):
    since = skills.meter.now()
    started = time.monotonic()
    watch = skills.meter.wait_current_at_least(15.0, since, limit_s=0.2)
    assert not watch.met and watch.seconds is None
    assert len(watch.samples) >= 2
    assert time.monotonic() - started < 1.0


def test_wait_for_current_to_stop(skills, world):
    skills.load.set_current(16.0)
    charging(skills, world)
    skills.io.set_cp("9V")
    watch = skills.meter.wait_current_at_most(0.8, skills.meter.now(), limit_s=1.0)
    assert watch.met


def test_meter_lost_during_a_watch_is_a_link_failure(skills, devices):
    devices["ext_meter"].unplug()
    with pytest.raises(LinkError):
        skills.meter.wait_current_at_least(1.0, skills.meter.now(), limit_s=1.0)


def test_cancel_stops_a_watch(skills, bench):
    threading.Timer(0.05, bench.cancel).start()
    with pytest.raises(Cancelled):
        skills.meter.wait_current_at_least(99.0, skills.meter.now(), limit_s=5.0)


def test_three_phase_current_is_the_highest_phase(skills, world):
    world.charger.phases = 3
    skills.load.set_current(16.0)
    charging(skills, world)
    assert skills.meter.input_current().value == pytest.approx(16.3)


def test_internal_meter_is_marked_placeholder(skills):
    assert skills.int_meter.read().note == "SIM placeholder"


# ---- load ---------------------------------------------------------------------
def test_regenerative_load_is_present_only_when_it_answers_on_can(skills, world):
    assert skills.load.present().value is True
    world.load_kind = "resistive"
    assert skills.load.present().value is False


def test_load_set_current_and_off(skills, world):
    skills.load.set_current(10.0)
    assert world.load_set_a == 10.0
    skills.load.off()
    assert world.load_set_a == 0.0


# ---- DSO ----------------------------------------------------------------------
def test_duty_and_no_pwm(skills, world):
    obs = skills.dso.read_duty()
    assert obs.value is None and obs.note == "no PWM"
    skills.io.set_cp("9V")
    assert skills.dso.read_duty().value == pytest.approx(53.3)


def test_wait_pwm(skills):
    skills.io.set_cp("9V")
    assert skills.dso.wait_pwm(skills.dso.now(), limit_s=0.5).met


# ---- UART ---------------------------------------------------------------------
def test_boot_line_after_reset(skills):
    since = skills.uart.mark()
    skills.ble.reset()
    watch = skills.uart.wait_for_boot(since, limit_s=1.0)
    assert watch.met and "bootloader" in watch.value_met.lower()


def test_an_old_boot_line_is_not_taken_as_new(skills, world):
    world.charger.reset()  # boot line from before
    time.sleep(0.1)
    since = skills.uart.mark()
    watch = skills.uart.wait_for_boot(since, limit_s=0.15)
    assert not watch.met


# ---- methods --------------------------------------------------------------------
def test_methods_listed_and_usable(skills, devices, bench):
    assert [m.name for m in skills.methods.listed("start")] == ["ble", "cms", "rfid"]
    assert [m.name for m in skills.methods.usable("start")] == ["ble", "cms"]
    assert [m.name for m in skills.methods.usable("reset")] == ["ble", "cms", "rms"]
    devices["cms"].unplug()
    bench.link("cms").health_check()
    assert [m.name for m in skills.methods.usable("reset")] == ["ble", "rms"]


def test_run_a_method(skills, world):
    charging(skills, world, mode=1)
    sent = skills.methods.run("start", "cms")
    assert sent.method == "cms" and world.charger.charging()


@pytest.mark.parametrize(
    "action,name", [("start", "rfid"), ("power_cut", "mains"), ("start", "phone")]
)
def test_planned_or_unknown_methods_cannot_run(skills, action, name):
    with pytest.raises(SkillUnavailable):
        skills.methods.run(action, name)


def test_enabling_a_planned_method_needs_only_settings_and_its_skill(bench, skill_cfg):
    skill_cfg["methods"]["start"]["rfid"] = {"enabled": True, "link": "rfid"}
    skills = Skills(bench, skill_cfg)
    with pytest.raises(SkillUnavailable, match="card fixture"):  # the skill is planned
        skills.methods.run("start", "rfid")


# ---- settings -------------------------------------------------------------------
def test_an_invented_ble_item_is_refused(skill_cfg):
    skill_cfg["ble"]["items"]["start"] = "start_now_please"
    with pytest.raises(ValueError, match="not in ble_items.json"):
        settings.check_ble_items(skill_cfg)


def test_observations_are_journaled_with_time_and_value(skills, bench):
    skills.ble.read_sw_version()
    event = bench.journal.events("observation", "ble")[-1]
    assert event["what"] == "sw_version" and event["value"] == "35.32.0.0-SIM"
    assert event["t"] >= 0
