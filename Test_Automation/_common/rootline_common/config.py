"""%APPDATA%\\Rootline\\config.json: one file per Windows user, shared by all tools and the agent (D4).

Schema: shared/config.schema.json (bundled here as package data). A missing file is a valid state
("not configured"); it only becomes an error when a session starts [B6-001]."""
from __future__ import annotations

import copy
import json
import logging
import os
from importlib import resources
from pathlib import Path
from typing import Any

import jsonschema

from . import paths
from .errors import ConfigError

log = logging.getLogger("rootline.config")

SCHEMA_VERSION = 1
DEFAULT_MIN_FREE_MB = 1024
DEFAULT_PORTS: dict[str, int] = {
    "agent": 47800, "portal": 5173,
    "dlb": 5000, "ocpp": 5100, "ocppWs": 9000, "rms": 5200, "evac": 5300, "evacCsmsHttp": 9080,
}
KNOWN_KEYS = {"schemaVersion", "dataRoot", "ports", "certsDir", "minFreeSpaceMB", "tools", "network"}

Config = dict[str, Any]


def config_path() -> Path:
    return paths.user_config_dir() / "config.json"


def schema() -> dict[str, Any]:
    text = resources.files("rootline_common").joinpath("schema/config.schema.json").read_text(encoding="utf-8")
    return json.loads(text)


def default() -> Config:
    return {"schemaVersion": SCHEMA_VERSION, "dataRoot": None, "ports": {}, "certsDir": None,
            "minFreeSpaceMB": DEFAULT_MIN_FREE_MB, "tools": {},
            "network": {"csmsBind": "adapter", "csmsAdapterIp": None, "allowAllInterfaces": False}}


def validate(cfg: Any) -> Config:
    """Raise ConfigError naming the field; warn (don't fail) on unknown top-level keys."""
    if not isinstance(cfg, dict):
        raise ConfigError("(file)", "it is not a JSON object")
    errors = sorted(jsonschema.Draft202012Validator(schema()).iter_errors(cfg), key=lambda e: list(e.path))
    if errors:
        e = errors[0]
        field = ".".join(str(p) for p in e.path) or (e.validator == "required" and str(e.message).split("'")[1]) or "(file)"
        raise ConfigError(field, e.message)
    unknown = set(cfg) - KNOWN_KEYS
    if unknown:
        log.warning("config.json has keys this version doesn't know (ignored): %s", ", ".join(sorted(unknown)))
    return cfg


def load() -> Config:
    """The current config, merged over the defaults. Missing file = defaults (dataRoot None)."""
    p = config_path()
    cfg = default()
    try:
        raw = p.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return cfg
    except OSError as exc:
        raise ConfigError("(file)", f"{p} can't be read ({exc.strerror or exc})") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise ConfigError("(file)", f"{p} is not valid JSON ({exc})",
                          f"Fix it, or restore {p.name}.bak next to it.") from exc
    validate(data)
    for key, value in data.items():
        if isinstance(value, dict) and isinstance(cfg.get(key), dict):
            cfg[key] = {**cfg[key], **value}
        else:
            cfg[key] = value
    return cfg


def save(cfg: Config) -> None:
    """Atomic: write config.json.tmp, keep one config.json.bak, then replace."""
    validate(cfg)
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    if p.exists():
        os.replace(p, p.with_name(p.name + ".bak"))
    os.replace(tmp, p)


def set_data_root(path: os.PathLike[str] | str, actor: str) -> Path:
    """Validate (create, probe, free space, not in the install folder), save, audit."""
    from . import audit
    root, _ = paths.check_data_root(path)
    cfg = load()
    old = cfg.get("dataRoot")
    cfg["dataRoot"] = str(root)
    save(cfg)
    audit.append("data_root_set", actor=actor, old=old, new=str(root))
    log.info("data root set to %s by %s (was %s)", root, actor, old)
    return root


def port(name: str) -> int:
    value = load().get("ports", {}).get(name, DEFAULT_PORTS.get(name))
    if value is None:
        raise ConfigError(f"ports.{name}", "no such port name")
    return int(value)


def tool_settings(code: str) -> dict[str, Any]:
    return copy.deepcopy(load().get("tools", {}).get(code, {}))


def save_tool_settings(code: str, settings: dict[str, Any]) -> None:
    cfg = load()
    cfg.setdefault("tools", {})[code] = copy.deepcopy(settings)
    save(cfg)
