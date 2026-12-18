"""Link rules (spec section 6): health, time limits, retries, no blind resend, side."""

from __future__ import annotations

import threading
import time

import pytest

from ate.connections import (
    ATE,
    CHARGER,
    UNKNOWN,
    BadReply,
    Cancelled,
    LinkTimeout,
    LinkUnavailable,
    NoReply,
    NotConfirmed,
    PortError,
)
from ate.connections.link import HEALTHY, LOST


def test_health_needs_a_real_reply(bench):
    h = bench.link("ble").health_check()
    assert h.ok and h.reply == "10acad0000000000" and h.attempts == 1
    assert bench.link("ble").state == HEALTHY


def test_health_rejects_an_empty_reply(bench, devices):
    devices["dso"].ping = lambda: ""  # port open, but nothing came back
    h = bench.link("dso").health_check()
    assert not h.ok and "not a valid reply" in h.error
    assert h.attempts == 4  # 1 + 3 retries


def test_read_retries_and_records_each_retry(bench, devices):
    devices["ext_meter"].fail_next("no_reply", 2)
    value = bench.link("ext_meter").read("read", devices["ext_meter"].read)
    assert value["voltage_v"] == [230.0]
    retries = bench.journal.events("retry", "ext_meter")
    assert [r["next_attempt"] for r in retries] == [2, 3]


def test_read_gives_up_after_three_retries_and_the_link_is_lost(bench, devices):
    devices["ext_meter"].fail_next("garbled", 10)
    link = bench.link("ext_meter")
    with pytest.raises(BadReply):
        link.read("read", devices["ext_meter"].read)
    assert devices["ext_meter"].calls.count("read") == 4
    assert link.state == LOST
    assert bench.journal.events("link_lost", "ext_meter")
    with pytest.raises(LinkUnavailable):
        link.read("read", devices["ext_meter"].read)


def test_a_hung_device_hits_the_time_limit(bench, devices):
    devices["ble"].go_silent()
    started = time.monotonic()
    with pytest.raises(LinkTimeout) as err:
        bench.link("ble").read("mode", lambda: devices["ble"].exchange("10acad00"))
    elapsed = time.monotonic() - started
    assert elapsed < 4 * 0.2 + 3 * 0.01 + 0.5  # 4 attempts x time limit, never forever
    assert "no answer within 0.2 s" in err.value.message
    devices["ble"].speak()


def test_port_error_points_at_the_ate_side(bench, devices):
    devices["ble"].unplug()
    with pytest.raises(PortError) as err:
        bench.link("ble").read("mode", lambda: devices["ble"].exchange("10acad00"))
    assert err.value.side == ATE


def test_a_silent_or_garbled_charger_link_is_unknown_side(bench, devices):
    devices["ble"].fail_next("no_reply", 1)
    devices["ble"].fail_next("garbled", 1)
    bench.link("ble").read("mode", lambda: devices["ble"].exchange("10acad00"))
    fails = bench.journal.events("fail", "ble")
    assert [f["side"] for f in fails] == [UNKNOWN, UNKNOWN]


def test_a_silent_ate_device_is_ate_side(bench, devices):
    devices["io_card"].fail_next("no_reply", 1)
    bench.link("io_card").read("read CP", devices["io_card"].read_cp)
    assert bench.journal.events("fail", "io_card")[0]["side"] == ATE


def test_repeated_ble_drops_with_a_good_adapter_suspect_the_charger(bench, devices):
    devices["ble"].fail_next("no_reply", 4)
    with pytest.raises(NoReply) as err:
        bench.link("ble").read("mode", lambda: devices["ble"].exchange("10acad00"))
    assert err.value.side == CHARGER
    assert bench.link("ble").drops == 4


def test_command_not_resent_when_state_shows_it_took_effect(bench, devices):
    io = devices["io_card"]
    io.fail_next("lost_reply")
    bench.link("io_card").command(
        "CP 9V", lambda: io.set_cp("9V"), confirm=lambda: io.read_cp() == "9V"
    )
    assert io.calls.count("set CP 9V") == 1
    assert bench.journal.events("command_confirmed", "io_card")


def test_command_resent_only_after_state_shows_it_did_not_take_effect(bench, devices):
    io = devices["io_card"]
    io.fail_next("no_reply")  # lost before it reached the card
    bench.link("io_card").command(
        "CP 9V", lambda: io.set_cp("9V"), confirm=lambda: io.read_cp() == "9V"
    )
    assert io.calls.count("set CP 9V") == 2
    assert bench.journal.events("confirm", "io_card")[0]["took_effect"] is False


def test_command_without_a_state_check_is_never_resent(bench, devices):
    ble = devices["ble"]
    ble.fail_next("no_reply")
    with pytest.raises(NotConfirmed):
        bench.link("ble").command(
            "reset", lambda: ble.exchange("10ac3b0101000000"), confirm=None
        )
    assert ble.calls.count("frame 10ac3b0101000000") == 1


def test_command_not_resent_when_the_state_check_fails(bench, devices):
    io = devices["io_card"]
    io.fail_next("no_reply", 2)  # the command and its state check both fail
    with pytest.raises(NotConfirmed):
        bench.link("io_card").command(
            "CP 6V", lambda: io.set_cp("6V"), confirm=lambda: io.read_cp() == "6V"
        )
    assert io.calls.count("set CP 6V") == 1


def test_cancel_stops_a_wait_at_once(bench, devices):
    devices["dso"].go_silent()
    link = bench.link("dso")
    threading.Timer(0.05, bench.cancel).start()
    started = time.monotonic()
    with pytest.raises(Cancelled):
        link.read("duty", devices["dso"].read_duty, timeout_s=5.0)
    assert time.monotonic() - started < 1.0
    devices["dso"].speak()


def test_planned_link_is_disabled(bench):
    h = bench.link("rfid").health_check()
    assert not h.ok and "planned" in h.error
    with pytest.raises(LinkUnavailable):
        bench.link("rfid").read("status", lambda: "x")


def test_a_lost_link_comes_back_after_replug(bench, devices):
    devices["dso"].unplug()
    assert not bench.link("dso").health_check().ok
    assert bench.link("dso").state == LOST
    devices["dso"].replug()
    assert bench.link("dso").reopen()
    assert bench.link("dso").state == HEALTHY
