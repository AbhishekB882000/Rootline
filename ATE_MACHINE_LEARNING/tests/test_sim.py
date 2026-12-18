"""The simulated charger behaves as the spec describes.

Later layers rely on it.
"""

from __future__ import annotations

import time

import pytest

from ate.connections import NoReply
from ate.sim import SimWorld, make_devices


@pytest.fixture
def sim():
    world = SimWorld()
    world.charger.boot_delay_s = 0.05
    devices = make_devices(world)
    for d in devices.values():
        d.open()
    return world, devices


def test_read_mode_gives_one_of_the_two_valid_replies(sim):
    world, d = sim
    assert d["ble"].exchange("10acad00") == "10acad0000000000"
    world.charger.mode = 1
    assert d["ble"].exchange("10acad00") == "10acad0000000001"


def test_new_mode_takes_effect_only_after_a_reboot(sim):
    world, d = sim
    d["ble"].exchange("10acad0100000001")
    assert d["ble"].exchange("10acad00").endswith("00")
    d["ble"].action("soft_reset")
    with pytest.raises(NoReply):  # booting: no BLE yet
        d["ble"].exchange("10acad00")
    time.sleep(0.2)
    assert d["ble"].exchange("10acad00").endswith("01")
    assert any("bootloader" in line.lower() for line in d["uart"].read_lines())


def test_unknown_frames_and_items_get_no_reply(sim):
    _, d = sim
    with pytest.raises(NoReply):
        d["ble"].exchange("10acff00")
    with pytest.raises(NoReply):
        d["ble"].read_item("not_an_item")


def test_external_meter_sees_mains_even_when_not_charging(sim):
    world, d = sim
    reading = d["ext_meter"].read()
    assert reading["voltage_v"] == [230.0] and not world.charger.charging()


def test_three_phase_meter_reads_every_phase(sim):
    world, d = sim
    world.charger.phases = 3
    assert d["ext_meter"].read()["voltage_v"] == [230.0] * 3


def test_plug_and_charge_starts_at_6v_and_stops_at_9v(sim):
    world, d = sim
    d["can_load"].set_current(16.0)
    d["io_card"].set_cp("9V")
    assert d["dso"].read_duty() == pytest.approx(53.3) and not world.charger.charging()
    d["io_card"].set_cp("6V")
    assert d["ext_meter"].read()["current_a"] == [pytest.approx(16.3)]
    d["io_card"].set_cp("9V")
    assert d["ext_meter"].read()["current_a"] == [pytest.approx(0.3)]


def test_start_stop_mode_needs_a_start_command(sim):
    world, d = sim
    world.charger.mode = 1
    d["io_card"].set_cp("6V")
    assert not world.charger.charging()
    d["ble"].action("start")
    assert world.charger.charging()
    d["ble"].action("stop")
    assert not world.charger.charging()


def test_cms_remote_start_and_stop_use_the_transaction(sim):
    world, d = sim
    world.charger.mode = 1
    d["io_card"].set_cp("6V")
    start = {"idTag": "ATE_TEST", "connectorId": 1}
    assert d["cms"].send("RemoteStartTransaction", start)["status"] == "Accepted"
    tx = d["cms"].active_transaction()
    assert world.charger.charging() and tx == 1
    stop = d["cms"].send("RemoteStopTransaction", {"transactionId": 99})
    assert stop["status"] == "Rejected"
    stop = d["cms"].send("RemoteStopTransaction", {"transactionId": tx})
    assert stop["status"] == "Accepted" and not world.charger.charging()


def test_rms_hard_reset_reboots_and_other_types_are_unsupported(sim):
    world, d = sim
    assert d["rms"].control(5) == {"result": 4}
    assert d["rms"].control(2) == {"result": 0} and world.charger.boots == 1


def test_only_a_regenerative_load_answers_on_can(sim):
    world, d = sim
    world.load_kind = "resistive"
    with pytest.raises(NoReply):
        d["can_load"].ping()


def test_resistive_load_draws_its_rated_current(sim):
    world, d = sim
    world.load_kind = "resistive"
    d["io_card"].set_cp("6V")
    assert d["ext_meter"].read()["current_a"] == [pytest.approx(16.3)]


def test_simulated_identity_is_marked_as_simulation():
    from ate.sim import world

    values = (world.SIM_PART_NUMBER_HEX, world.SIM_SW_VERSION, world.SIM_MAC)
    assert "SIM" in world.SIM_SW_VERSION and "SIM" in world.SIM_MAC
    assert bytes.fromhex(values[0]).startswith(b"SIM")
