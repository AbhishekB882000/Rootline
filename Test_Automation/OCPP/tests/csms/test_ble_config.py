"""Configure the charger over BLE, with a fake charger: no Bluetooth, no hardware."""

import pytest

from csms import ble_config
from csms.ble_config import BleError, ChargerBle, target
from csms.server import CsmsServer
from csms.state import Store
from csms.web import create_app

ADDRESS = "AA:BB:CC:DD:EE:01"


class FakeCharger:
    """Stands in for EVAC's BleakBle: items in a dict."""

    def __init__(self, run, settings):
        self.run = run
        self.settings = settings
        self.items = {
            "serial_no": "SN123",
            "ocpp_cpid": "CP-OLD",
            "ocpp_server": "ws://old.example",
            "ocpp_port": 9000,
            "ocpp_path": "ocpp",
            "ocpp_status": 2,
        }
        self.is_open = False
        self.actions = []
        self.ignore = set()  # items whose writes the charger "loses"
        FakeCharger.last = self

    def open(self):
        self.is_open = True

    def connected(self):
        return self.is_open

    def close(self):
        self.is_open = False

    def read(self, item):
        return self.items[item]

    def write(self, item, value):
        if item not in self.ignore:
            self.items[item] = value

    def action(self, item):
        self.actions.append(item)


def scanner(timeout_s):
    return [{"address": ADDRESS, "name": "SPIN-CHARGER", "rssi": -50}]


@pytest.fixture
def ble():
    events = []
    return ChargerBle(FakeCharger, scanner, lambda *e: events.append(e)), events


def test_target_checks_what_it_writes():
    assert target("wss", "abc.trycloudflare.com", 443, "CP001") == {
        "ocpp_server": "wss://abc.trycloudflare.com",
        "ocpp_port": 443,
        "ocpp_path": "ocpp",
        "ocpp_cpid": "CP001",
    }
    assert "ocpp_cpid" not in target("ws", "192.168.1.20", "9091", "")
    for bad in (
        ("http", "host", 80, None),
        ("ws", "bad host", 80, None),
        ("ws", "host", 5, None),
        ("ws", "host", "x", None),
        ("ws", "host", 80, "has space"),
        ("ws", "host", 80, "a/b"),
        ("ws", "host", 80, "X" * 33),
    ):
        with pytest.raises(BleError):
            target(*bad)


def test_connect_reads_the_charger_settings(ble):
    charger_ble, events = ble
    result = charger_ble.connect(ADDRESS, "SPIN-CHARGER")
    assert result["connected"]
    values = {row["item"]: row["value"] for row in result["settings"]}
    assert values["ocpp_cpid"] == "CP-OLD"
    assert values["ocpp_port"] == "9000"
    assert values["ocpp_status"] == "connected over SIM or Ethernet"
    assert FakeCharger.last.settings["address"] == ADDRESS
    assert any("Connected to SPIN-CHARGER" in e[1] for e in events)


def test_a_bad_address_is_refused(ble):
    with pytest.raises(BleError):
        ble[0].connect("not an address")


def test_configure_writes_reads_back_and_restarts(ble):
    charger_ble, _ = ble
    charger_ble.connect(ADDRESS)
    charger = FakeCharger.last
    result = charger_ble.configure(
        target("wss", "abc.trycloudflare.com", 443, "CP001"), restart=True
    )
    assert result["ok"] and result["restarted"]
    assert [row["ok"] for row in result["rows"]] == [True] * 4
    assert charger.items["ocpp_server"] == "wss://abc.trycloudflare.com"
    assert charger.items["ocpp_cpid"] == "CP001"
    assert charger.actions == ["soft_reset"]
    assert not charger_ble.status()["connected"]  # it reboots: the link is closed


def test_a_value_the_charger_did_not_keep_is_reported_and_no_restart(ble):
    charger_ble, _ = ble
    charger_ble.connect(ADDRESS)
    FakeCharger.last.ignore.add("ocpp_port")
    result = charger_ble.configure(
        target("ws", "192.168.1.20", 9091, None), restart=True
    )
    assert not result["ok"] and not result["restarted"]
    port = next(row for row in result["rows"] if row["item"] == "ocpp_port")
    assert not port["ok"] and port["read_back"] == "9000"
    assert FakeCharger.last.actions == []


def test_configure_needs_a_connection(ble):
    with pytest.raises(BleError):
        ble[0].configure(target("ws", "host", 9091, None))


def test_one_step_at_a_time(ble):
    charger_ble, _ = ble
    with charger_ble._take():
        with pytest.raises(BleError, match="Busy"):
            charger_ble.scan()


def test_the_driver_frames_stay_out_of_the_network_log():
    events = []
    run = ble_config._Run(lambda *e: events.append(e))
    run.publish("ble", {"dir": "tx", "hex": "10 AC 64 00"})
    run.publish("ble", {"dir": "link", "text": "lost"})
    assert events == [("BLE", "Charger BLE: lost", "problem")]


def test_the_screen_configures_and_allows_the_charger(tmp_path):
    store = Store(tmp_path / "state")
    server = CsmsServer(store, host="127.0.0.1", port=0)
    charger_ble = ChargerBle(FakeCharger, scanner)
    web = create_app(store, server, charger_ble=charger_ble).test_client()

    assert (
        web.post("/api/ble/scan", json={}).get_json()["devices"][0]["address"]
        == ADDRESS
    )
    assert web.post("/api/ble/connect", json={"address": ADDRESS}).get_json()[
        "connected"
    ]
    result = web.post(
        "/api/ble/configure",
        json={
            "scheme": "ws",
            "host": "192.168.1.20",
            "port": 9091,
            "charger_id": "CP001",
        },
    ).get_json()
    assert result["ok"] and not result["restarted"]
    assert result["allowed"] == "CP001"
    assert store.setting("allowed_ids") == ["CP001"]

    bad = web.post(
        "/api/ble/configure", json={"scheme": "ws", "host": "", "port": 1}
    ).get_json()
    assert not bad["ok"] and bad["error"]
    assert web.post("/api/ble/disconnect", json={}).get_json()["ok"]
    assert not web.get("/api/ble").get_json()["connected"]
