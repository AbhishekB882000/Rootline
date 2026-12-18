"""Real adapters, checked against FAKE EVAC drivers only (no hardware is touched)."""

from __future__ import annotations

import json
from types import SimpleNamespace as NS

import pytest

from ate.connections import Bench, NoReply, PortError, RealHardwareRefused, settings
from ate.real import adapters as A
from ate.real.evac_shim import EvacRun
from tests.conftest import fast_raw


class FakeIoSim:
    def __init__(self):
        self.relays = 0b001  # 12V

    def read_state(self):
        return NS(ok=True, relays_after=self.relays, message="", error="")

    def voltage_of(self, relays):
        return {0b001: "12V", 0b011: "9V", 0b111: "6V"}.get(relays)

    def set_relay(self, bit, on):
        self.relays = self.relays | (1 << bit) if on else self.relays & ~(1 << bit)
        return NS(ok=True, message="")


class FakeIoDriver:
    def __init__(self):
        self.sim = FakeIoSim()

    def open(self):
        pass

    def close(self):
        pass

    def set_state(self, state):
        self.sim.relays = {"A": 0b001, "B": 0b011, "C": 0b111}[state]


def test_io_card_maps_cp_levels_to_evac_states():
    io = A.IoCardReal(None, {"supply_relay": 0}, driver=FakeIoDriver())
    io.set_cp("9V")
    assert io.read_cp() == "9V" and io.ping() == "9V"
    io.set_cp("6V")
    assert io.read_cp() == "6V"
    io.set_supply(False)
    assert io.read_supply() is False


def test_io_card_unknown_relays_are_no_reply():
    drv = FakeIoDriver()
    drv.sim.relays = 0b100
    with pytest.raises(NoReply):
        A.IoCardReal(None, {}, driver=drv).read_cp()


def test_open_failure_is_an_ate_side_port_error():
    class Broken(FakeIoDriver):
        def open(self):
            raise RuntimeError("COM7 not found")

    with pytest.raises(PortError) as err:
        A.IoCardReal(None, {}, driver=Broken()).open()
    assert err.value.side == "ate"


def test_meter_gives_one_value_per_phase():
    drv = NS(read=lambda q: {"voltage": [230.0, 0.0, 0.0], "current": [16.1, 0, 0]}[q])
    assert A.ExtMeterReal(None, {}, driver=drv).read() == {
        "voltage_v": [230.0, 0.0, 0.0],
        "current_a": [16.1, 0.0, 0.0],
    }


def test_load_adapter():
    state = {"set": 0.0}
    drv = NS(
        setpoint=0.0,
        connected=lambda: True,
        measured=lambda: [9.9],
        set_current=lambda a: state.update(set=a),
        off=lambda: state.update(set=0),
    )
    load = A.LoadReal(None, {}, driver=drv)
    load.set_current(10)
    assert state["set"] == 10 and load.read_current() == 9.9
    drv.measured = lambda: []
    with pytest.raises(NoReply):
        load.read_current()


def test_ble_pads_a_4_byte_get_to_8_bytes_as_evac_does():
    sent = []
    drv = NS(
        exchange=lambda f: sent.append(f) or bytes.fromhex("10acad0000000001"),
        read=lambda item: {"fw_version": "35.32.9.77"}[item],
        action=sent.append,
    )
    ble = A.BleReal(None, {}, driver=drv)
    assert ble.exchange("10acad00") == "10acad0000000001"
    assert sent[0] == bytes.fromhex("10acad0000000000")
    assert ble.read_item("fw_version") == "35.32.9.77"
    ble.action("soft_reset")
    assert sent[-1] == "soft_reset"


def test_dso_reports_none_without_pwm():
    drv = NS(
        pwm_present=lambda: False, measure=lambda ch, kind: 53.2, _q=lambda q: "SIM"
    )
    assert A.DsoReal(None, {}, driver=drv).read_duty() is None
    drv.pwm_present = lambda: True
    assert A.DsoReal(None, {}, driver=drv).read_duty() == 53.2


def test_rms_reset_reads_the_ctrl_conf_result():
    requests = []
    clock = NS(now=lambda: 100.0)
    conf = {"type": "ctrl.conf", "payload": json.dumps({"result": 0})}
    drv = NS(
        run=NS(clock=clock),
        connected=lambda: True,
        request=lambda t, body: requests.append((t, body)),
        wait_packet=lambda t, since, wait: conf,
    )
    reply = A.RmsReal(None, {}, driver=drv).control(2)
    assert reply["result"] == 0 and requests[0][1]["type"] == 2
    drv.wait_packet = lambda t, since, wait: None
    with pytest.raises(NoReply):
        A.RmsReal(None, {}, driver=drv).control(2)


def test_rms_without_serial_and_mac_is_refused_on_the_ate_side():
    subscribed = []
    drv = NS(
        open=lambda: None,
        connected=lambda: False,
        subscribe=lambda s, m: subscribed.append((s, m)),
    )
    rms = A.RmsReal(None, {"serial": "", "mac_address": ""}, driver=drv)
    rms.open()
    with pytest.raises(PortError, match="serial and mac_address"):
        rms.ping()
    assert subscribed == []


def test_cms_adapter_uses_the_csms_transactions():
    server = NS(
        connected=lambda: True,
        transactions={1: {"stop": {}}, 2: {}},
        send=lambda a, p, t: {"status": "Accepted"},
    )
    cms = A.CmsReal(None, {}, driver=NS(server=server))
    assert cms.active_transaction() == 2 and cms.ping() == "connected"
    assert cms.send("Reset", {"type": "Soft"}) == {"status": "Accepted"}


def test_uart_lines_come_from_the_evac_event_channel(tmp_path):
    from ate.connections.journal import Journal

    run = EvacRun(tmp_path, Journal())
    uart = A.UartReal(run, {}, driver=NS(open=lambda: None, close=lambda: None))
    run.publish(
        "uart", {"i": 1, "t": 0.0, "text": "Starting Bootloader Ver: 35.25.1.1"}
    )
    assert uart.read_lines() == ["Starting Bootloader Ver: 35.25.1.1"]
    assert uart.read_lines() == []


def test_real_devices_are_built_from_evac_drivers_without_opening(tmp_path):
    from ate.connections.journal import Journal

    cfg = settings.load()
    devices = A.make_real_devices(cfg.links, EvacRun(tmp_path, Journal()))
    assert set(devices) == {
        "uart",
        "ext_meter",
        "io_card",
        "can_load",
        "ble",
        "dso",
        "rms",
        "cms",
    }  # int_meter and rfid have no script
    assert type(devices["io_card"].drv).__name__ == "IoCardEv"
    devices["ble"].drv.loop.call_soon_threadsafe(devices["ble"].drv.loop.stop)


def test_real_mode_still_needs_an_explicit_request(tmp_path):
    raw = fast_raw()
    raw["mode"] = "real"
    with pytest.raises(RealHardwareRefused):
        Bench(settings.parse(raw), {}, tmp_path)
