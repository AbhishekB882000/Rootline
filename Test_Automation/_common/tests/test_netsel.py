"""netsel (CSMS bind address) and secretstore (P5 5.1, 5.3, 5.6)."""
from __future__ import annotations

import json
import logging

import pytest

from rootline_common import config, netsel, secretstore
from rootline_common.errors import ConfigError

UP = [{"name": "Ethernet 2", "ip": "192.168.10.5", "is_up": True},
      {"name": "Wi-Fi", "ip": "10.0.0.7", "is_up": True},
      {"name": "Ethernet", "ip": "169.254.3.3", "is_up": False}]


def net(**values):
    return {"network": {"csmsBind": "adapter", "csmsAdapterIp": None, "allowAllInterfaces": False, **values}}


def test_sim_mode_is_loopback_whatever_the_config():
    assert netsel.csms_bind("sim", cfg=net(allowAllInterfaces=True), adapters=UP) == "127.0.0.1"


def test_default_is_not_all_networks_and_says_how_to_fix():
    with pytest.raises(ConfigError) as caught:
        netsel.csms_bind(cfg=net(), adapters=UP)
    assert caught.value.field == "network.csmsAdapterIp"
    assert "Choose the bench network adapter in the CSMS settings" in str(caught.value)


def test_the_chosen_adapter_must_be_up():
    assert netsel.csms_bind(cfg=net(csmsAdapterIp="192.168.10.5"), adapters=UP) == "192.168.10.5"
    with pytest.raises(ConfigError, match="not the address of a network adapter that is connected"):
        netsel.csms_bind(cfg=net(csmsAdapterIp="169.254.3.3"), adapters=UP)
    with pytest.raises(ConfigError):
        netsel.csms_bind(cfg=net(csmsAdapterIp="192.168.99.9"), adapters=UP)


def test_a_preferred_address_wins_when_it_is_up():
    # EVAC: the hotspot address the charger is given
    assert netsel.csms_bind(preferred_ip="10.0.0.7", cfg=net(csmsAdapterIp="192.168.10.5"), adapters=UP) == "10.0.0.7"
    assert netsel.csms_bind(preferred_ip="10.9.9.9", cfg=net(csmsAdapterIp="192.168.10.5"), adapters=UP) == "192.168.10.5"


def test_all_networks_only_when_allowed_and_logged(caplog):
    with caplog.at_level(logging.WARNING, "rootline.netsel"):
        assert netsel.csms_bind(cfg=net(allowAllInterfaces=True), adapters=UP) == "0.0.0.0"
    assert "Listening on ALL networks" in caplog.text
    assert netsel.csms_bind(cfg=net(csmsBind="loopback"), adapters=UP) == "127.0.0.1"


def test_bind_hosts_adds_loopback_for_a_tunnel():
    assert netsel.bind_hosts("192.168.10.5") == ["127.0.0.1", "192.168.10.5"]
    assert netsel.bind_hosts("0.0.0.0") == ["0.0.0.0"]
    assert netsel.bind_hosts("127.0.0.1") == ["127.0.0.1"]


def test_save_network_goes_to_config_json(cfg_dir):
    assert config.load()["network"]["allowAllInterfaces"] is False  # the default
    saved = netsel.save_network(" 192.168.10.5 ", False)
    assert saved["csmsAdapterIp"] == "192.168.10.5"
    on_disk = json.loads(config.config_path().read_text(encoding="utf-8"))
    assert on_disk["network"] == {"csmsBind": "adapter", "csmsAdapterIp": "192.168.10.5", "allowAllInterfaces": False}
    assert netsel.csms_bind(adapters=UP) == "192.168.10.5"
    netsel.save_network("", True)
    assert netsel.network_settings()["csmsAdapterIp"] is None


def test_listen_line_has_every_part():
    line = netsel.listen_line(["127.0.0.1", "192.168.10.5"], 9000, http=("192.168.10.5", 9080),
                              allow_list=["CP001"], auth="basic")
    assert line == ("CSMS listening on ws://127.0.0.1:9000, ws://192.168.10.5:9000 (http uploads "
                    "192.168.10.5:9080); allow-list=[CP001]; auth=basic")
    assert "allow-list=[any]" in netsel.listen_line(["0.0.0.0"], 9000)


def test_list_adapters_shape():
    for adapter in netsel.list_adapters():
        assert set(adapter) == {"name", "ip", "is_up"}
        assert not adapter["ip"].startswith("127.")


def test_invalid_port_in_config_names_the_field(cfg_dir):
    config.config_path().write_text(json.dumps({"schemaVersion": 1, "ports": {"dlb": "abc"}}), encoding="utf-8")
    with pytest.raises(ConfigError) as caught:
        config.load()
    assert caught.value.field == "ports.dlb"
    assert "ports.dlb" in str(caught.value)


# ----------------------------------------------------------------------------- secretstore
def test_secrets_are_kept_apart_from_config_and_never_logged(cfg_dir, caplog):
    with caplog.at_level(logging.DEBUG):
        secretstore.put("ocpp.basicPassword", "s3cret-pass")
    assert secretstore.get("ocpp.basicPassword") == "s3cret-pass"
    assert secretstore.secrets_path().parent == cfg_dir
    assert "s3cret-pass" not in caplog.text
    assert not config.config_path().exists() or "s3cret" not in config.config_path().read_text(encoding="utf-8")
    secretstore.put("ocpp.basicPassword", None)
    assert secretstore.get("ocpp.basicPassword") is None
    assert not list(cfg_dir.glob("*.tmp"))


def test_a_damaged_secrets_file_is_a_clear_error(cfg_dir):
    secretstore.secrets_path().write_text("{nope", encoding="utf-8")
    with pytest.raises(ConfigError, match="secrets.json"):
        secretstore.get("x")
