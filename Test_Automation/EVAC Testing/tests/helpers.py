"""Shared test helpers: a judge/step context without hardware, and a tiny synthetic catalogue."""
from __future__ import annotations

import sys
import tempfile
import textwrap
from pathlib import Path
from typing import Any

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))

from evac import catalogue  # noqa: E402
from evac import paths  # noqa: E402

#: The engine tests (steps, judges, drivers, dry runs) use the full catalogue as it was before the live one
#: was emptied for new test cases on 2026-12-10, so they keep covering every step and judge.
LIVE_CATALOGUE = paths.CATALOGUE_FILE
paths.CATALOGUE_FILE = APP / "catalogue" / "archive" / "test_catalogue_full_2026-12-10.yaml"
from evac.clock import Clock  # noqa: E402
from evac.core.context import RunContext, TestContext  # noqa: E402
from evac.core.events import EventBus  # noqa: E402
from evac.core.model import TestResult  # noqa: E402
from evac.core.prompts import PromptBroker  # noqa: E402
from evac.profile import merged  # noqa: E402


def judge_ctx(vars: dict[str, Any] | None = None, cfg: dict[str, Any] | None = None) -> TestContext:
    cat = catalogue.load()
    prof = merged({"variant": "SPIN_AIR_LC", "cfg": cfg or {}})
    clock = Clock(1.0)
    bus = EventBus(clock=clock)
    rc = RunContext(cat, prof, clock=clock, bus=bus, prompts=PromptBroker(bus, clock, 5))
    test = cat.by_id("PWR-01")
    ctx = TestContext(rc, test, TestResult(test.id, test.name, test.group, test.level))
    ctx.vars.update(vars or {})
    return ctx


def write_catalogue(text: str) -> Path:
    d = Path(tempfile.mkdtemp(prefix="evac_cat_"))
    p = d / "cat.yaml"
    p.write_text(textwrap.dedent(text), encoding="utf-8")
    return p
