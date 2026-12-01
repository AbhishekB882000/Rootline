"""HMI tests: RFID acceptance and hold-off. On the bench the outcome is confirmed by the engineer;
in a dry run it comes from the simulated charger's event log."""
from __future__ import annotations

from typing import Any

from evac.core.registry import judge
from evac.steps.common import J


def _events(ctx: Any, kind: str) -> list[Any]:
    w = ctx.world
    if w is None:
        return []
    return [v for t, k, v in w.history if t >= ctx.started and k == kind]


def _confirm(ctx: Any, question: str) -> bool:
    return bool(ctx.drv("manual").confirm("hmi", question))


def _uart_seen(ctx: Any, pattern: str) -> bool | None:
    """Firmware D-72: a tap prints 'RFID :  Auth OK=...' or 'RFID :  REJECTED: ...'. None = no UART."""
    if not ctx.has("uart"):
        return None
    p = ctx.drv("uart").parser
    rx = p.patterns.get(pattern)
    if rx is None:
        return None
    return p.search(rx, ctx.meta.get("test_mark", 0)) is not None


@judge("valid_started")
def valid_started(ctx: Any) -> Any:
    if ctx.world is not None:
        ok = bool(_events(ctx, "rfid_start"))
    else:
        seen = _uart_seen(ctx, "rfid_auth_ok")
        ok = seen if seen is not None else _confirm(ctx, "Did the charger accept the VALID card (LED / buzzer / session start)?")
    return J(ok, "accepted" if ok else "not accepted", "valid card accepted")


@judge("invalid_refused")
def invalid_refused(ctx: Any) -> Any:
    if ctx.world is not None:
        valid = str(ctx.run.cfg.get("rfid_valid_uid", "")).upper()
        refused = [u for u in _events(ctx, "rfid_refused") if str(u).upper() != valid]
        started_invalid = [u for u in _events(ctx, "rfid_start") if str(u).upper() != valid]
        ok = bool(refused) and not started_invalid
    else:
        seen = _uart_seen(ctx, "rfid_rejected")
        ok = seen if seen is not None else _confirm(ctx, "Did the charger refuse the INVALID card?")
    return J(ok, "refused" if ok else "accepted", "invalid card refused")


@judge("single_start")
def single_start(ctx: Any) -> Any:
    if ctx.world is not None:
        n = len(_events(ctx, "rfid_start"))
        return J(n == 1, n, "one start from two quick taps")
    ok = _confirm(ctx, "Did the two quick taps give only ONE start / stop?")
    return J(ok, "one" if ok else "more than one", "one start from two quick taps")
