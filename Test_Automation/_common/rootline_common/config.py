"""%APPDATA%\\Rootline\\config.json: one file per Windows user, shared by all tools and the agent (D4).

Schema: shared/config.schema.json (bundled here as package data). A missing file is a valid state
("not configured"); it only becomes an error when a session starts [B6-001]."""
from __future__ import annotations

import copy
import json
import logging
import os
import shutil
import threading
import time
from importlib import resources
from pathlib import Path
from typing import Any

import jsonschema

from . import paths
from .errors import ConfigError

log = logging.getLogger("rootline.config")

SCHEMA_VERSION = 1
DEFAULT_MIN_FREE_MB = 1024
# ocppWs and evacCsmsHttp are accepted but not used: the OCPP test CSMS listens for chargers on 9091
# (its own Settings), and EVAC takes its mock CSMS ports from the test profile.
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


# Windows: while one thread replaces config.json, another thread's open (or the replace itself)
# fails with a sharing violation for a moment. Retry for up to ~1 s, as session.py does.
_RETRIES = 50
_RETRY_S = 0.02
# One writer at a time in this process, so concurrent saves never share a temp file or lose an update.
_save_lock = threading.RLock()


def _retry(fn: Any) -> Any:
    for attempt in range(_RETRIES):
        try:
            return fn()
        except PermissionError:
            if attempt == _RETRIES - 1:
                raise
            time.sleep(_RETRY_S)
    return None  # not reached


def load() -> Config:
    """The current config, merged over the defaults. Missing file = defaults (dataRoot None)."""
    p = config_path()
    cfg = default()
    try:
        raw = _retry(lambda: p.read_text(encoding="utf-8-sig"))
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
    """Atomic: write a temp file, keep one config.json.bak, then replace. config.json is never
    missing: the .bak is a copy, so a load() in another thread can't see the defaults instead."""
    validate(cfg)
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with _save_lock:
        tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            if p.exists():
                _retry(lambda: shutil.copyfile(p, p.with_name(p.name + ".bak")))
            _retry(lambda: os.replace(tmp, p))
        finally:
            if tmp.exists():
                tmp.unlink()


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


def web_port(name: str, cli: int | None, default: int) -> int:
    """A web tool's port: ``--port`` when given, else ``ports.<name>`` in config.json, else the tool's
    own default. An unreadable or invalid config.json gives the default: the tool's check_config()
    reports that file with its own message [AUDIT B2]."""
    if cli is not None:
        return cli
    try:
        value = load().get("ports", {}).get(name)
    except ConfigError:
        return default
    return default if value is None else int(value)


def tool_settings(code: str) -> dict[str, Any]:
    return copy.deepcopy(load().get("tools", {}).get(code, {}))


def save_tool_settings(code: str, settings: dict[str, Any]) -> None:
    with _save_lock:  # load-change-save as one step, so another thread's tool settings aren't lost
        cfg = load()
        cfg.setdefault("tools", {})[code] = copy.deepcopy(settings)
        save(cfg)
