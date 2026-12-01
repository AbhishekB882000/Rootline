"""Turns raw values into display text and range-checks them."""

from __future__ import annotations

import math

# Within this fraction of the range from a limit counts as a warning.
RANGE_MARGIN = 0.05


def fmt_float(value: float) -> str:
    """At most 4 decimal places, with no trailing zeros."""
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def fmt_duration(seconds) -> str:
    total = int(float(seconds))
    hours, rest = divmod(abs(total), 3600)
    minutes, secs = divmod(rest, 60)
    sign = "-" if total < 0 else ""
    return f"{sign}{hours:02d}:{minutes:02d}:{secs:02d} ({total} s)"


def _number(value) -> float | None:
    """The value as a finite number, or None. A bool is not a number here."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def format_value(field: dict, raw) -> tuple[str, bool]:
    """Returns the text to show and whether it came from an enum."""
    enum = field.get("enum")
    if enum:
        number = _number(raw)
        if number is not None and number == int(number):
            # JSON settings files can only hold string keys, so both are accepted.
            label = enum.get(int(number), enum.get(str(int(number))))
            if label is not None:
                return str(label), True
        return f"Unknown ({raw})", True

    if field.get("duration") and _number(raw) is not None:
        return fmt_duration(raw), False

    dtype = field.get("dtype") or "auto"
    if isinstance(raw, bool):
        return "true" if raw else "false", False
    if raw is None:
        return "null", False
    if dtype == "str" or (isinstance(raw, str) and dtype == "auto"):
        # Kept exactly: an ICCID or a version must not be treated as a number.
        return str(raw), False
    number = _number(raw)
    if number is None:
        return str(raw), False
    if dtype == "int":
        return str(int(number)), False
    if isinstance(raw, int) and dtype == "auto":
        return str(raw), False
    return fmt_float(number), False


def check_range(field: dict, raw) -> str:
    """ok, warn (near a limit) or oor (outside). Enums are never range-checked."""
    if field.get("enum"):
        return "ok"
    number = _number(raw)
    low, high = field.get("min"), field.get("max")
    if number is None or (low is None and high is None):
        return "ok"
    if (low is not None and number < low) or (high is not None and number > high):
        return "oor"
    # A single limit such as "at least 0" gives no range to be near the edge of.
    if low is None or high is None:
        return "ok"
    margin = (high - low) * RANGE_MARGIN
    return "warn" if number <= low + margin or number >= high - margin else "ok"
