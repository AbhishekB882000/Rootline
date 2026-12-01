"""Protocol-level sanity checks on a decoded packet."""

from __future__ import annotations

import re

from decoder.enums import CONNECTOR_FAULT_CODE

_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
_ICCID = re.compile(r"^\d{18,20}$")
_IMEI = re.compile(r"^\d{15}$")
_MAC = re.compile(r"^[0-9A-Fa-f]{2}([:-]?[0-9A-Fa-f]{2}){5}$")
_PHASE_VOLTAGE_KEYS = ("51.1.1", "51.1.2", "51.1.3")
_CONNECTOR_STATUS_KEYS = ("51.4.2.3.1", "51.4.3.3.1")
VOLTAGE_MIN, VOLTAGE_MAX = 180, 280


def _issue(severity: str, key: str, message: str) -> dict:
    return {"severity": severity, "key": key, "message": message}


def _number(value) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _check_field(field: dict) -> dict | None:
    name, key, value = field["name"], field["key"], field["value"]
    text = str(value)
    if "iccid" in name.lower() and not _ICCID.match(text):
        return _issue("warn", key, f"{name}: {text!r} is not 18-20 digits")
    if "imei" in name.lower() and not _IMEI.match(text):
        return _issue("warn", key, f"{name}: {text!r} is not 15 digits")
    if re.search(r"\bmac\b", name, re.I) and not _MAC.match(text):
        return _issue("warn", key, f"{name}: {text!r} is not a MAC address")
    number = _number(value)
    if key in _PHASE_VOLTAGE_KEYS and number is not None:
        if not VOLTAGE_MIN <= number <= VOLTAGE_MAX:
            limits = f"{VOLTAGE_MIN}-{VOLTAGE_MAX} V"
            return _issue("warn", key, f"{name}: {text} V is outside {limits}")
    if key in _CONNECTOR_STATUS_KEYS and number == CONNECTOR_FAULT_CODE:
        return _issue("error", key, f"{name}: connector reports FAULT")
    return None


def run_validations(fields: list[dict], meta: dict) -> list[dict]:
    issues = []
    for key in ("timestamp", "time"):
        value = meta.get(key)
        if value is not None and not _TIMESTAMP.match(str(value)):
            issues.append(_issue("warn", key, f"{key}: {value!r} is not ISO 8601"))
    if meta.get("MAC") and not _MAC.match(str(meta["MAC"])):
        issues.append(_issue("warn", "MAC", f"MAC: {meta['MAC']!r} is not valid"))

    for field in fields:
        issue = _check_field(field)
        if issue:
            issues.append(issue)

    outside = [field["key"] for field in fields if field["status"] == "oor"]
    if outside:
        issues.append(
            _issue(
                "warn",
                "",
                f"{len(outside)} field(s) out of range: {', '.join(outside[:10])}",
            )
        )
    return issues
