"""Shared fixtures. Everything runs against simulated devices only."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ate.connections import Bench, ConnectionSettings, settings  # noqa: E402
from ate.sim import SimWorld, make_devices  # noqa: E402

# Short limits so failure and timeout paths run in milliseconds.
FAST = {
    "timeout_s": 0.2,
    "health_timeout_s": 0.3,
    "retries": 3,
    "retry_pause_s": 0.01,
    "drops_suspect_charger": 3,
}


def fast_raw(**link_overrides: dict[str, Any]) -> dict[str, Any]:
    raw = json.loads(settings.DEFAULT_FILE.read_text(encoding="utf-8"))
    raw["defaults"] = dict(FAST)
    for body in raw["links"].values():  # per-link values would override the fast ones
        for key in FAST:
            body.pop(key, None)
    raw["safe_state"]["step_timeout_s"] = 0.2
    for name, body in link_overrides.items():
        raw["links"][name].update(body)
    return raw


@pytest.fixture
def cfg() -> ConnectionSettings:
    return settings.parse(fast_raw())


@pytest.fixture
def world() -> SimWorld:
    w = SimWorld()
    w.charger.boot_delay_s = 0.05
    w.heartbeat_s = 0.01
    return w


@pytest.fixture
def devices(world: SimWorld, cfg: ConnectionSettings) -> dict[str, Any]:
    return make_devices(world, list(cfg.links))


@pytest.fixture
def bench(cfg: ConnectionSettings, devices: dict[str, Any], tmp_path: Path) -> Bench:
    b = Bench(cfg, devices, tmp_path / "run")
    b.open_all()
    yield b
    b.close_all()
