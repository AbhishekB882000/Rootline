"""Payload JSON -> flat keys -> decoded field records."""

from __future__ import annotations

import json

from decoder.field_map import FINE_SECTIONS, SECTION_NAMES, SECTION_ORDER
from decoder.protocol import parse_topic
from decoder.validators import run_validations
from decoder.value_formatter import check_range, format_value

ENVELOPE_KEYS = (
    "timestamp",
    "time",
    "SN",
    "MAC",
    "proto_ver",
    "product_type",
    "req_max_keys",
    "set_max_keys",
)
DEFAULT_SECTION = "Other Parameters"


def flatten_pairs(value, prefix: str = "") -> list[tuple[str, object]]:
    """Every leaf as (dot.key, value), keeping repeats so they can be reported."""
    if isinstance(value, dict):
        children = value.items()
    elif isinstance(value, list):
        children = ((str(index), item) for index, item in enumerate(value))
    else:
        return [(prefix, value)]

    pairs = []
    for key, child in children:
        key = str(key)
        # Style B: {"51.1": {"51.1.1": 230}}, where the child already holds its path.
        if not prefix or key.startswith(f"{prefix}."):
            path = key
        else:
            path = f"{prefix}.{key}"
        pairs.extend(flatten_pairs(child, path))
    return pairs


def flatten_obj(value) -> dict:
    """{"51": {"1": {"1": 230}}} -> {"51.1.1": 230}"""
    return dict(flatten_pairs(value))


def _count_leaves(value) -> int:
    if isinstance(value, dict):
        return sum(_count_leaves(child) for child in value.values())
    if isinstance(value, list):
        return sum(_count_leaves(child) for child in value)
    return 1


def sort_key(key: str) -> tuple:
    """Numeric per segment, so 51.1.10 comes after 51.1.9. Named keys go last."""
    return tuple(
        (0, int(part), "") if part.isdigit() else (1, 0, part)
        for part in key.split(".")
    )


def section_for(key: str) -> str:
    parts = key.split(".")
    for depth in (4, 3, 2):
        prefix = ".".join(parts[:depth])
        if len(parts) >= depth:
            if prefix in FINE_SECTIONS:
                return FINE_SECTIONS[prefix]
            if prefix in SECTION_NAMES:
                return SECTION_NAMES[prefix]
    return SECTION_NAMES.get(parts[0], DEFAULT_SECTION)


def apply_override(field: dict | None, override: dict | None) -> dict:
    """A field definition with the user's Settings Config entry on top."""
    merged = dict(field or {})
    if not override:
        return merged
    if override.get("displayName"):
        merged["name"] = override["displayName"]
    if override.get("unit"):
        merged["unit"] = override["unit"]
    if override.get("dataType"):
        merged["dtype"] = override["dataType"]
    for limit in ("min", "max"):
        if override.get(limit) is not None:
            merged[limit] = override[limit]
    if override.get("readOnly"):
        merged["read_only"] = True
    return merged


def decode_field(key: str, raw, field_map: dict, overrides: dict | None = None) -> dict:
    known = field_map.get(key)
    override = (overrides or {}).get(key)
    field = apply_override(known, override)
    displayed, is_enum = format_value(field, raw)
    named = known is not None or bool(override and override.get("displayName"))
    confidence = field.get("confidence", "unknown")
    if confidence == "unknown" and named:
        confidence = "inferred"
    return {
        "key": key,
        "name": field.get("name") or key,
        "value": raw,
        "displayed": displayed,
        "unit": field.get("unit") or "",
        "is_enum": is_enum,
        "enum": field.get("enum") or None,
        "status": check_range(field, raw),
        "min": field.get("min"),
        "max": field.get("max"),
        "read_only": bool(field.get("read_only")),
        "dtype": field.get("dtype") or "auto",
        "confidence": confidence,
        "section": section_for(key),
    }


def _empty_validation(packet_type: str) -> dict:
    return {
        "packet_type": packet_type,
        "total_raw": 0,
        "flattened": 0,
        "decoded": 0,
        "rendered": 0,
        "mapped": 0,
        "unknown": 0,
        "unknown_keys": [],
        "duplicates": 0,
        "duplicate_keys": [],
        "missing": 0,
        "missing_keys": [],
        "render_errors": 0,
        "lossless": False,
        "fully_mapped": False,
    }


def decode_packet(topic: str, payload, field_map: dict, overrides=None) -> dict:
    """payload is the raw text of the message, or its already-parsed JSON."""
    info = parse_topic(topic)
    packet = {
        "topic": topic,
        "topic_info": info.as_dict(),
        "meta": {},
        "fields": [],
        "sections": {},
        "warnings": [],
        "errors": [],
        "validation": _empty_validation(info.category),
    }
    if isinstance(payload, (str, bytes)):
        try:
            payload = json.loads(payload)
        except ValueError:
            packet["errors"].append("The payload is not valid JSON")
            return packet

    body = payload
    if isinstance(payload, dict):
        packet["meta"] = {k: payload[k] for k in ENVELOPE_KEYS if k in payload}
        body = {k: v for k, v in payload.items() if k not in ENVELOPE_KEYS}
    elif not isinstance(payload, list):
        packet["errors"].append("The payload is not a JSON object")
        return packet

    pairs = flatten_pairs(body)
    seen: dict = {}
    duplicates = []
    for key, value in pairs:
        if key in seen:
            duplicates.append(key)
        seen[key] = value

    records = []
    render_errors = 0
    for key in sorted(seen, key=sort_key):
        try:
            records.append(decode_field(key, seen[key], field_map, overrides))
        except Exception as error:  # noqa: BLE001 - one bad field is reported, the rest decode
            render_errors += 1
            packet["errors"].append(f"{key} could not be decoded: {error}")

    packet["fields"] = records
    groups: dict = {}
    for record in records:
        groups.setdefault(record["section"], []).append(record)
    packet["sections"] = dict(
        sorted(groups.items(), key=lambda item: SECTION_ORDER.get(item[0], 80))
    )

    unknown_keys = [r["key"] for r in records if r["confidence"] == "unknown"]
    rendered = {r["key"] for r in records}
    missing_keys = [key for key in seen if key not in rendered]
    total_raw = _count_leaves(body)
    packet["validation"].update(
        total_raw=total_raw,
        flattened=len(pairs),
        decoded=len(seen),
        rendered=len(records),
        mapped=len(records) - len(unknown_keys),
        unknown=len(unknown_keys),
        unknown_keys=unknown_keys,
        duplicates=len(duplicates),
        duplicate_keys=duplicates,
        missing=len(missing_keys),
        missing_keys=missing_keys,
        render_errors=render_errors,
        lossless=total_raw == len(pairs) and not missing_keys and not render_errors,
        fully_mapped=not unknown_keys,
    )

    if duplicates:
        packet["warnings"].append(f"Repeated keys: {', '.join(duplicates[:10])}")
    _cross_check(info, packet)
    for issue in run_validations(records, packet["meta"]):
        target = "errors" if issue["severity"] == "error" else "warnings"
        packet[target].append(issue["message"])
    return packet


def _cross_check(info, packet: dict) -> None:
    meta = packet["meta"]
    if info.serial and meta.get("SN") and str(meta["SN"]) != info.serial:
        packet["warnings"].append(
            f"Topic serial {info.serial} differs from payload SN {meta['SN']}"
        )
    if info.mac and meta.get("MAC"):
        payload_mac = str(meta["MAC"]).upper().replace(":", "").replace("-", "")
        if payload_mac != info.mac.upper():
            packet["warnings"].append(
                f"Topic MAC {info.mac} differs from payload MAC {meta['MAC']}"
            )
