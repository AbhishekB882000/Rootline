"""Test_Automation/tools.json is valid and matches the launchers on disk (P1 Task 1.3)."""
from __future__ import annotations

import json
from pathlib import Path

import jsonschema

ROOT = Path(__file__).resolve().parents[3]
TA = ROOT / "Test_Automation"
MANIFEST = json.loads((TA / "tools.json").read_text(encoding="utf-8"))
#: .bat files that are helpers or demos, not tool launchers.
NOT_TOOLS = {"OCPP/OCPP_Demo.bat", "Oscilloscope/Install_USB_Driver.bat", "Load_Sim/ble_policy_check.bat"}


def test_manifest_matches_schema():
    schema = json.loads((ROOT / "shared" / "tools.schema.json").read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(MANIFEST)


def test_ids_and_codes_unique():
    tools = MANIFEST["tools"]
    assert len({t["id"] for t in tools}) == len(tools)
    assert len({t["code"] for t in tools}) == len(tools)
    assert len(tools) == 12


def test_every_launcher_exists_and_stays_inside():
    for t in MANIFEST["tools"]:
        p = (TA / t["folder"] / t["launcher"]).resolve()
        assert p.is_file(), p
        assert p.is_relative_to(TA.resolve())
        assert (TA / t["docs"]).is_file(), t["docs"]


def test_every_tool_launcher_on_disk_is_in_the_manifest():
    listed = {f"{t['folder']}/{t['launcher']}" for t in MANIFEST["tools"]}
    on_disk = {f"{p.parent.name}/{p.name}" for p in TA.glob("*/*.bat") if p.parent.name != "_common"}
    assert on_disk - NOT_TOOLS == listed


def test_web_tools_name_a_configured_port():
    from rootline_common import config
    for t in MANIFEST["tools"]:
        if t["kind"] == "web":
            assert t["webPort"] in config.DEFAULT_PORTS
        else:
            assert t["webPort"] is None
