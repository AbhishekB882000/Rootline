"""Connection settings: time limits, retries, ports and loss actions per link.

All values live in settings/connections.json, never in code (CLAUDE.md).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SETTINGS_DIR = Path(__file__).resolve().parents[2] / "settings"
DEFAULT_FILE = SETTINGS_DIR / "connections.json"

# What to do when a link is lost (spec section 6, "Link lost" table).
ON_LOSS = {
    "abort_ate_error",  # go to safe state, end the run as ATE_ERROR
    # CP 6V -> 9V at once, then safe state (CAN lost while drawing current)
    "stop_charging_then_safe",
    "skip_not_tested",  # tests that need it become NOT_TESTED, run continues
    "continue_not_verified",  # run continues, checks that need it become NOT_VERIFIED
}
OWNERS = {"ate", "charger"}


@dataclass(frozen=True)
class LinkSettings:
    name: str
    bus: str
    owner: str  # "ate": test equipment; "charger": the charger is the far end
    enabled: bool
    planned: bool
    on_loss: str
    on_loss_idle: str  # used instead of on_loss when the load draws no current
    timeout_s: float
    health_timeout_s: float
    retries: int
    retry_pause_s: float
    drops_suspect_charger: int
    port: str
    wraps: str
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SafeStateSettings:
    step_timeout_s: float
    stop_charging_cp: str
    idle_cp: str
    load_link: str
    io_link: str


@dataclass(frozen=True)
class ConnectionSettings:
    mode: str
    links: dict[str, LinkSettings]
    safe_state: SafeStateSettings
    log_dir: str


def load(path: Path = DEFAULT_FILE) -> ConnectionSettings:
    return parse(json.loads(path.read_text(encoding="utf-8")))


def parse(raw: dict[str, Any]) -> ConnectionSettings:
    defaults = raw.get("defaults", {})
    links = {name: _link(name, defaults, body) for name, body in raw["links"].items()}
    safe = raw["safe_state"]
    return ConnectionSettings(
        mode=str(raw.get("mode", "sim")),
        links=links,
        safe_state=SafeStateSettings(
            step_timeout_s=float(safe["step_timeout_s"]),
            stop_charging_cp=str(safe["stop_charging_cp"]),
            idle_cp=str(safe["idle_cp"]),
            load_link=str(safe["load_link"]),
            io_link=str(safe["io_link"]),
        ),
        log_dir=str(raw.get("log_dir", "runs")),
    )


KNOWN_KEYS = {
    "bus",
    "owner",
    "enabled",
    "planned",
    "on_loss",
    "on_loss_idle",
    "timeout_s",
    "health_timeout_s",
    "retries",
    "retry_pause_s",
    "drops_suspect_charger",
    "port",
    "wraps",
}


def _link(name: str, defaults: dict[str, Any], body: dict[str, Any]) -> LinkSettings:
    merged = {**defaults, **body}
    on_loss = str(merged["on_loss"])
    on_loss_idle = str(merged.get("on_loss_idle", on_loss))
    _check(name, "on_loss", on_loss, ON_LOSS)
    _check(name, "on_loss_idle", on_loss_idle, ON_LOSS)
    _check(name, "owner", str(merged["owner"]), OWNERS)
    return LinkSettings(
        name=name,
        bus=str(merged["bus"]),
        owner=str(merged["owner"]),
        enabled=bool(merged.get("enabled", True))
        and not bool(merged.get("planned", False)),
        planned=bool(merged.get("planned", False)),
        on_loss=on_loss,
        on_loss_idle=on_loss_idle,
        timeout_s=float(merged["timeout_s"]),
        health_timeout_s=float(merged["health_timeout_s"]),
        retries=int(merged["retries"]),
        retry_pause_s=float(merged["retry_pause_s"]),
        drops_suspect_charger=int(merged["drops_suspect_charger"]),
        port=str(merged.get("port", "")),
        wraps=str(merged.get("wraps", "")),
        extra={
            k: v
            for k, v in body.items()
            if k not in KNOWN_KEYS and not k.startswith("_")
        },
    )


def _check(name: str, key: str, value: str, allowed: set[str]) -> None:
    if value not in allowed:
        raise ValueError(
            f"settings: link {name!r}: {key} = {value!r}, "
            f"expected one of {sorted(allowed)}"
        )
