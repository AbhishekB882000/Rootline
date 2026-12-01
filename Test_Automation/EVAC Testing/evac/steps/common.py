"""Helpers shared by step and judge modules (no registrations here)."""
from __future__ import annotations

import math
import re
from typing import Any, Iterable

from ..core.errors import NotMeasured
from ..core.model import JudgeResult
from ..expr import Arg, Symbol, looks_like_var
from ..util import as_number, coerce, fmt


def J(passed: bool | None, measured: Any = None, limit: str = "", detail: str = "") -> JudgeResult:
    return JudgeResult(src="", passed=passed, measured=measured, limit=limit, detail=detail)


def val(ctx: Any, arg: Arg, **bind: Any) -> Any:
    """Evaluate an argument; an unbound lowercase name means a value that was never measured."""
    v = arg.value(ctx, **bind)
    if looks_like_var(v):
        raise NotMeasured(f"'{v}' was never measured")
    return v


def num(ctx: Any, arg: Arg | Any, **bind: Any) -> float:
    v = val(ctx, arg, **bind) if isinstance(arg, Arg) else arg
    try:
        return as_number(v)
    except TypeError:
        raise NotMeasured(f"{arg.src if isinstance(arg, Arg) else fmt(arg)} = {fmt(v)} is not a number") from None


def flatten(value: Any) -> list[float]:
    """Numbers inside a value: scalar, list, nested lists (per-phase samples) or dict values."""
    out: list[float] = []

    def walk(v: Any) -> None:
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)
        elif v is None:
            return
        else:
            try:
                out.append(as_number(v))
            except TypeError:
                pass
    walk(value)
    return out


def norm(v: Any) -> Any:
    if isinstance(v, Symbol):
        return str(v)
    if isinstance(v, str):
        return coerce(v.strip())
    if isinstance(v, dict):
        return {str(k).upper() if str(k).lower().startswith("0x") else str(k): norm(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [norm(x) for x in v]
    return v


def deep_eq(a: Any, b: Any) -> bool:
    a, b = norm(a), norm(b)
    if isinstance(a, bool) or isinstance(b, bool):
        if isinstance(a, str):
            a = a.lower() in ("true", "yes", "1")
        if isinstance(b, str):
            b = b.lower() in ("true", "yes", "1")
        return bool(a) == bool(b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(float(a), float(b), rel_tol=1e-6, abs_tol=1e-9)
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(deep_eq(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(deep_eq(x, y) for x, y in zip(a, b))
    if isinstance(a, list) and len(a) == 1:
        return deep_eq(a[0], b)
    if isinstance(a, str) and isinstance(b, str):
        if a.lower().startswith("0x") and b.lower().startswith("0x"):
            try:
                return int(a, 16) == int(b, 16)
            except ValueError:
                pass
        return a == b
    return a == b


def as_list(v: Any) -> list[Any]:
    if v is None:
        return []
    if isinstance(v, (list, tuple)):
        return list(v)
    if isinstance(v, dict):
        return list(v.values())
    return [v]


def as_dict(v: Any, name: str = "value") -> dict[Any, Any]:
    if isinstance(v, dict):
        return v
    if isinstance(v, (list, tuple)):
        return {i: x for i, x in enumerate(v)}
    raise NotMeasured(f"{name} is not a set of values: {fmt(v)}")


def loopvar(ctx: Any, arg: Arg) -> str | None:
    name = arg.ident
    return ctx.meta["loopvar"].get(name) if name else None


def regex(text: str) -> re.Pattern[str]:
    try:
        return re.compile(text)
    except re.error as exc:
        raise NotMeasured(f"bad pattern {text!r}: {exc}") from None


def items_of(values: Iterable[Any]) -> list[Any]:
    return list(values)
