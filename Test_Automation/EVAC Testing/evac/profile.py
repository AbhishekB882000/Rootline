"""Named JSON profiles: variant, test selection, limit overrides, cfg values, instrument settings.

A profile only stores what differs from the catalogue: a limit that isn't in ``limits`` uses
the catalogue default; a test that isn't in ``selection`` uses its ``enabled_default``."""
from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

from . import paths
from .catalogue import Catalogue, check_limit_value
from .util import atomic_write_json, read_json

PROFILE_NAME = re.compile(r"^[A-Za-z0-9 _.-]{1,60}$")

#: Instrument settings (the config window's fields) and their defaults.
INSTRUMENT_DEFAULTS: dict[str, dict[str, Any]] = {
    "uart":   {"impl": "serial", "port": "", "baud": 115200},
    "ble":    {"impl": "rootline_bluetooth", "address": "", "name": "", "scan_timeout_s": 10},
    "modbus": {"impl": "pymodbus", "port": "", "baud": 9600, "slave": 1, "parity": "N",
               "map": "selec/EM4M-3P-C-100A.json"},
    "load":   {"impl": "rootline_load_sim", "interface": "ixxat", "channel": 0, "address": 0},
    "scope":  {"impl": "visa_keysight", "resource": "", "cp_channel": 1, "vout_channel": 2, "probe": 10},
    "ev":     {"impl": "rootline_ev_simulator", "port": "", "slave_id": 112, "baud": 9600},   # IO card on RS485 #1: slave 0x70
    "leak":   {"impl": "manual"},
    "io":     {"impl": "manual"},
    "mains":  {"impl": "manual", "off_s": 5},
    "acsrc":  {"impl": "manual"},
    "csms":   {"impl": "builtin", "host": "0.0.0.0", "port": 9000, "http_port": 9080,
               "public_host": "", "security_profile": 0, "tls": False},
    "rms":    {"impl": "rootline_rms", "rms_url": "", "rms_port": 8883, "ca_path": "", "cert_path": "",
               "key_path": "", "mac_address": "", "fota_topic": ""},
    "prog":   {"impl": "stm32cubeprog_cli", "cli_path": "", "port": "SWD", "extra_args": ""},
    "net":    {"impl": "windows_hotspot"},     # this PC's mobile hotspot: SSID / password / band in cfg.hotspot_*
    "manual": {"impl": "ui"},
}

#: Instruments that own a COM port, and the drivers for which they use it. The bench has two
#: separate RS485 buses (two USB-RS485 converters): #1 the IO card, #2 the energy meter.
SERIAL_PORT_USERS: dict[str, tuple[str, set[str]]] = {
    "ev":     ("RS485 #1 (IO card)", {"rootline_ev_simulator"}),
    "modbus": ("RS485 #2 (energy meter)", {"pymodbus"}),
    "uart":   ("UART (serial logs)", {"serial"}),
}


def port_clashes(profile: dict[str, Any]) -> list[str]:
    """One message per COM port set on more than one of the IO card, energy meter and UART."""
    owners: dict[str, list[str]] = {}
    for name, (label, impls) in SERIAL_PORT_USERS.items():
        s = (profile.get("instruments") or {}).get(name) or {}
        port = str(s.get("port") or "").strip().upper()
        if port and s.get("impl") in impls:
            owners.setdefault(port, []).append(label)
    return [f"{port} is set for both {' and '.join(who)}: each needs its own port"
            for port, who in owners.items() if len(who) > 1]


RUN_DEFAULTS: dict[str, Any] = {
    "prompt_timeout_s": 600,       # engineer prompts
    "step_timeout_s": 60,          # default wait inside capture/wait steps
    "cleanup_timeout_s": 60,
    "monitor_interval_s": 1.0,     # CP-13 sampling
    "monitor_settle_s": 3.0,       # CP-13 ignores this long after an EV state change
    "watchdog_interval_s": 0.5,
    "boot_wait_s": 60,             # how long mains.cycle waits for 'Entering Task : Main_App'
    "charging_wait_s": 30,         # session.start: time for the relay to close and current to flow
    "charging_threshold_a": 1.0,   # current above this = charging
    "trip_threshold_a": 0.5,       # current below this = tripped / stopped
}

SIM_DEFAULTS: dict[str, Any] = {
    "time_scale": 1000,
    "time_scale_by_group": {"OCPP": 30, "NET": 100, "BLE": 50, "SEQ": 50},
}


def blank() -> dict[str, Any]:
    return {"name": "default", "variant": "", "mode": "real", "selection": {}, "limits": {}, "cfg": {},
            "instruments": copy.deepcopy(INSTRUMENT_DEFAULTS), "run": dict(RUN_DEFAULTS), "sim": dict(SIM_DEFAULTS),
            "ble_items": {}}


def merged(raw: dict[str, Any] | None) -> dict[str, Any]:
    """A profile with every section present (missing keys filled with defaults)."""
    p = blank()
    raw = raw or {}
    for key in ("name", "variant", "mode", "description"):
        if key in raw:
            p[key] = raw[key]
    for key in ("selection", "limits", "cfg", "ble_items"):
        if isinstance(raw.get(key), dict):
            p[key] = dict(raw[key])
    for name, spec in (raw.get("instruments") or {}).items():
        base = dict(INSTRUMENT_DEFAULTS.get(name, {}))
        if isinstance(spec, dict):
            base.update(spec)
        p["instruments"][name] = base
    if isinstance(raw.get("run"), dict):
        p["run"].update(raw["run"])
    if isinstance(raw.get("sim"), dict):
        p["sim"].update(raw["sim"])
    return p


def list_profiles() -> list[str]:
    """Your saved profiles (%APPDATA%\\Rootline\\EVAC\\profiles) and the shipped ones (read only)."""
    names = {f.stem for f in paths.PROFILES_DIR.glob("*.json")}
    names |= {f.stem for f in paths.user_profiles_dir().glob("*.json")}
    return sorted(names)


def _check_name(name: str) -> None:
    if not PROFILE_NAME.match(name or ""):
        raise ValueError("a profile name may use letters, digits, space, '.', '_' and '-' (max 60)")


def path_for(name: str) -> Path:
    """The file a profile is read from: your saved copy if there is one, else the shipped one."""
    _check_name(name)
    mine = paths.user_profiles_dir() / f"{name}.json"
    return mine if mine.is_file() else paths.PROFILES_DIR / f"{name}.json"


def save_path_for(name: str) -> Path:
    """Where a profile is saved: always the user folder, never the program folder [A1-001]."""
    _check_name(name)
    return paths.user_profiles_dir() / f"{name}.json"


def load_profile(name: str) -> dict[str, Any]:
    data = read_json(path_for(name))
    if not isinstance(data, dict):
        raise FileNotFoundError(f"profile '{name}' not found or not valid JSON")
    p = merged(data)
    p["name"] = name
    return p


def save_profile(name: str, profile: dict[str, Any]) -> Path:
    path = save_path_for(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = merged(profile)
    data["name"] = name
    atomic_write_json(path, data)
    return path


def validate(profile: dict[str, Any], cat: Catalogue) -> list[str]:
    """Problems that stop a run from starting (unknown variant, limit out of range...)."""
    problems: list[str] = []
    if profile.get("variant") not in cat.variants:
        problems.append(f"unknown variant {profile.get('variant')!r}; choose one of {', '.join(cat.variants)}")
    for key, value in (profile.get("limits") or {}).items():
        lim = cat.limits.get(key)
        if lim is None:
            problems.append(f"limits.{key}: not a limit in the catalogue")
            continue
        reason = check_limit_value(lim, value)
        if reason:
            problems.append(f"limits.{key}: {reason}")
    for test_id in (profile.get("selection") or {}):
        if cat.by_id(test_id) is None and not any(t.parent == test_id for t in cat.tests):
            problems.append(f"selection: unknown test {test_id}")
    if profile.get("mode") not in ("real", "sim"):
        problems.append("mode must be 'real' or 'sim'")
    if profile.get("mode") == "real":
        problems.extend(port_clashes(profile))
    return problems


def effective_limits(profile: dict[str, Any], cat: Catalogue) -> dict[str, Any]:
    out = {k: v.default for k, v in cat.limits.items()}
    for k, v in (profile.get("limits") or {}).items():
        if k in out:
            out[k] = v
    return out


def is_selected(profile: dict[str, Any], test: Any) -> bool:
    sel = profile.get("selection") or {}
    if test.id in sel:
        return bool(sel[test.id])
    if test.parent and test.parent in sel:
        return bool(sel[test.parent]) and test.enabled_default
    return bool(test.enabled_default)
