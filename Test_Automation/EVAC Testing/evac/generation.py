"""``generate:`` rows: one BLE test per command, one OCPP test per configuration key.

Filters and per-command test values are data (``config/ble_generation.json`` and
``config/ocpp_config_keys.json``), not code."""
from __future__ import annotations

import re
from typing import Any

from . import ble_items, paths
from .util import read_json


def _suffix(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")


def ble_commands(mode: str) -> list[dict[str, Any]]:
    """Commands for per_command(read|write), filtered by config/ble_generation.json."""
    reg = ble_items.command_registry()
    rules = (read_json(paths.CONFIG_DIR / "ble_generation.json", {}) or {}).get(mode, {})
    access = set(rules.get("access", ["RO", "RW"] if mode == "read" else ["RW"]))
    ui_states = set(rules.get("ui_state", ["active"]))
    inputs = set(rules.get("set_input", ["float32", "uint32", "uint8_d7"]))
    exclude = {str(x).upper() for x in rules.get("exclude", [])}
    disabled = {str(x).upper() for x in rules.get("disabled_by_default", [])}
    out = []
    for c in reg.commands:
        if c.access_class not in access or c.ui_state not in ui_states:
            continue
        if c.id.upper() in exclude or f"0X{c.code:02X}" in exclude:
            continue
        if mode == "read":
            if not c.get_capable:
                continue
        else:
            if not (c.get and c.set) or c.set_input not in inputs:
                continue
        name = " ".join(str(c.name).split())
        out.append({"key": c.id, "suffix": _suffix(c.id), "label": f"{c.id} {name}",
                    "enabled": c.id.upper() not in disabled and f"0X{c.code:02X}" not in disabled})
    return out


def ocpp_config_keys() -> list[dict[str, Any]]:
    data = read_json(paths.CONFIG_DIR / "ocpp_config_keys.json", {}) or {}
    out = []
    for row in data.get("keys", []):
        key = str(row["key"])
        out.append({"key": key, "suffix": _suffix(key), "label": key, "enabled": row.get("enabled", True),
                    "note": row.get("note", "")})
    return out


def substitute(line: str, placeholder: str, key: str) -> str:
    """Template placeholders -> calls:

    ``'{cmd}.test_value'`` -> ``test_value('0x1D')``      ``'{cmd}.range'`` -> ``cmd_range('0x1D')``
    ``'{cmd}'`` -> ``cmd('0x1D')``     ``'{key}.test_value'`` -> ``cfg_test_value('HeartbeatInterval')``
    ``'{key}.expected_status'`` -> ``cfg_expected_status('...')``   ``'{key}'`` -> ``'HeartbeatInterval'``
    """
    q = key.replace("'", "\\'")
    if placeholder == "cmd":
        line = re.sub(r"'\{cmd\}\.test_value'", f"test_value('{q}')", line)
        line = re.sub(r"'\{cmd\}\.range'", f"cmd_range('{q}')", line)
        line = re.sub(r"'\{cmd\}'", f"cmd('{q}')", line)
        return line.replace("{cmd}", key)
    line = re.sub(r"'\{key\}\.test_value'", f"cfg_test_value('{q}')", line)
    line = re.sub(r"'\{key\}\.expected_status'", f"cfg_expected_status('{q}')", line)
    return line.replace("{key}", key)
