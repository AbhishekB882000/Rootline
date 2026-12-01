"""Generate enums, datatypes, call and call_result modules from the JSON schemas.

The schemas are the source of truth for field names, types and which fields are
required, so the
modules can't drift from what validation enforces. Re-run after changing a schema:

    python scripts/generate_types.py
    black ocpp

ocpp/v16/datatypes.py is written by hand, as OCPP 1.6 schemas have no shared type
definitions.
"""

from __future__ import annotations

import json
import keyword
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ocpp.charge_point import _snake_key  # noqa: E402

HEADER = (
    '"""Generated from the JSON schemas by scripts/generate_types.py. Do not edit."""\n'
)

# OCPP 1.6 enums are written inline in each schema; these are the names the library
# documents.
# Keyed by values where that is unique, else by "schema.property".
V16_ENUMS_BY_VALUE = {
    (
        "Accepted",
        "Blocked",
        "Expired",
        "Invalid",
        "ConcurrentTx",
    ): "AuthorizationStatus",
    ("Accepted", "Pending", "Rejected"): "RegistrationStatus",
    ("Inoperative", "Operative"): "AvailabilityType",
    ("Accepted", "Rejected", "Scheduled"): "AvailabilityStatus",
    ("Accepted", "Rejected", "RebootRequired", "NotSupported"): "ConfigurationStatus",
    (
        "ChargePointMaxProfile",
        "TxDefaultProfile",
        "TxProfile",
    ): "ChargingProfilePurposeType",
    ("Accepted", "Unknown"): "ClearChargingProfileStatus",
    (
        "Accepted",
        "Rejected",
        "UnknownMessageId",
        "UnknownVendorId",
    ): "DataTransferStatus",
    ("SHA256", "SHA384", "SHA512"): "HashAlgorithm",
    ("Accepted", "Failed", "NotFound"): "DeleteCertificateStatus",
    ("Idle", "Uploaded", "UploadFailed", "Uploading"): "DiagnosticsStatus",
    ("Accepted", "Rejected", "NotImplemented"): "TriggerMessageStatus",
    ("A", "W"): "ChargingRateUnitType",
    ("CentralSystemRootCertificate", "ManufacturerRootCertificate"): "CertificateUse",
    ("Accepted", "NotFound"): "GetInstalledCertificateStatus",
    ("DiagnosticsLog", "SecurityLog"): "Log",
    ("Accepted", "Rejected", "AcceptedCanceled"): "LogStatus",
    ("Accepted", "Failed", "Rejected"): "CertificateStatus",
    ("Raw", "SignedData"): "ValueFormat",
    ("Cable", "EV", "Inlet", "Outlet", "Body"): "Location",
    ("Absolute", "Recurring", "Relative"): "ChargingProfileKindType",
    ("Daily", "Weekly"): "RecurrencyKind",
    ("Accepted", "Faulted", "Occupied", "Rejected", "Unavailable"): "ReservationStatus",
    ("Hard", "Soft"): "ResetType",
    ("Differential", "Full"): "UpdateType",
    ("Accepted", "Failed", "NotSupported", "VersionMismatch"): "UpdateStatus",
    ("Accepted", "Rejected", "NotSupported"): "ChargingProfileStatus",
    ("Unlocked", "UnlockFailed", "NotSupported"): "UnlockStatus",
}
V16_ENUMS_BY_PROPERTY = {
    "context": "ReadingContext",
    "measurand": "Measurand",
    "phase": "Phase",
    "unit": "UnitOfMeasure",
    "errorCode": "ChargePointErrorCode",
    "reason": "Reason",
    "requestedMessage": "MessageTrigger",
}
V16_ENUMS_BY_SCHEMA = {
    "CancelReservationResponse": "CancelReservationStatus",
    "CertificateSignedResponse": "CertificateSignedStatus",
    "ClearCacheResponse": "ClearCacheStatus",
    "GetCompositeScheduleResponse": "GetCompositeScheduleStatus",
    "RemoteStartTransactionResponse": "RemoteStartStopStatus",
    "RemoteStopTransactionResponse": "RemoteStartStopStatus",
    "ResetResponse": "ResetStatus",
    "SignCertificateResponse": "GenericStatus",
    "DiagnosticsStatusNotification": "DiagnosticsStatus",
    "FirmwareStatusNotification": "FirmwareStatus",
    "SignedFirmwareStatusNotification": "FirmwareStatus",
    "StatusNotification": "ChargePointStatus",
    "LogStatusNotification": "UploadLogStatus",
    "SignedUpdateFirmwareResponse": "UpdateFirmwareStatus",
}
V16_DEFINITION_ENUMS = {
    "MessageTriggerEnumType": "MessageTrigger",
    "TriggerMessageStatusEnumType": "TriggerMessageStatus",
    "HashAlgorithmEnumType": "HashAlgorithm",
    "CertificateUseEnumType": "CertificateUse",
    "LogEnumType": "Log",
    "UploadLogStatusEnumType": "UploadLogStatus",
    "FirmwareStatusEnumType": "FirmwareStatus",
    "InstallCertificateStatusEnumType": "CertificateStatus",
}
# OCPP 1.6 objects and the hand-written datatype each one is.
V16_OBJECTS = {
    "idTagInfo": "IdTagInfo",
    "csChargingProfiles": "ChargingProfile",
    "chargingProfile": "ChargingProfile",
    "chargingSchedule": "ChargingSchedule",
    "certificateHashData": "CertificateHashData",
    "firmware": "Firmware",
    "log": "LogParameters",
}
V16_LISTS = {
    "meterValue": "MeterValue",
    "transactionData": "MeterValue",
    "configurationKey": "KeyValue",
    "localAuthorizationList": "AuthorizationData",
    "certificateHashData": "CertificateHashData",
}

# Unit names read better whole than split on their capitals.
MEMBER_NAMES = {
    "kWh": "kwh",
    "kW": "kw",
    "kVA": "kva",
    "kvarh": "kvarh",
    "kvar": "kvar",
}
RESERVED_MEMBERS = {"mro", "name", "value"}


def member_name(value: str) -> str:
    if value in MEMBER_NAMES:
        return MEMBER_NAMES[value]
    name = re.sub(r"[^0-9A-Za-z]+", "_", value)
    name = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower()
    name = re.sub(r"_+", "_", name).strip("_")
    if name[:1].isdigit():
        name = f"_{name}"
    if keyword.iskeyword(name) or name in RESERVED_MEMBERS:
        name += "_"
    return name


def write_enum(lines: list[str], name: str, values) -> None:
    lines.append(f"class {name}(StrEnum):")
    used: set[str] = set()
    for value in values:
        member = member_name(value)
        while member in used:
            member += "_"
        used.add(member)
        lines.append(f"    {member} = {value!r}")
    lines.append("")
    lines.append("")


def load_schemas(folder: Path) -> dict[str, dict]:
    return {
        f.stem: json.loads(f.read_text(encoding="utf-8-sig"))
        for f in sorted(folder.glob("*.json"))
    }


def write_module(path: Path, parts: list[str]) -> None:
    path.write_text("\n".join(parts).rstrip() + "\n", encoding="utf-8", newline="\n")


# ---- OCPP 1.6
# ---------------------------------------------------------------------------------


def v16_enum_name(schema: str, prop: str, values: tuple, ref: str | None) -> str:
    if ref:
        if ref in V16_DEFINITION_ENUMS:
            return V16_DEFINITION_ENUMS[ref]
        return ref.removesuffix("EnumType")
    if prop in V16_ENUMS_BY_PROPERTY:
        return V16_ENUMS_BY_PROPERTY[prop]
    if prop == "status" and schema in V16_ENUMS_BY_SCHEMA:
        return V16_ENUMS_BY_SCHEMA[schema]
    if values in V16_ENUMS_BY_VALUE:
        return V16_ENUMS_BY_VALUE[values]
    raise SystemExit(f"Name this 1.6 enum: {schema}.{prop} {values}")


def v16_field_type(
    schema_name: str, prop: str, node: dict, schema: dict, enums: dict
) -> str:
    if "$ref" in node:
        ref = node["$ref"].rsplit("/", 1)[-1]
        target = schema["definitions"][ref]
        if "enum" in target:
            name = v16_enum_name(schema_name, prop, tuple(target["enum"]), ref)
            enums[name].extend(target["enum"])
            return f"enums.{name}"
        collect_v16_enums(schema_name, target, schema, enums)
        return f"datatypes.{V16_OBJECTS[prop]}" if prop in V16_OBJECTS else "Dict"
    if "enum" in node:
        name = v16_enum_name(schema_name, prop, tuple(node["enum"]), None)
        enums[name].extend(node["enum"])
        return f"enums.{name}"
    kind = node.get("type")
    if kind == "array":
        collect_v16_enums(schema_name, node.get("items", {}), schema, enums)
        if prop in V16_LISTS:
            return f"List[datatypes.{V16_LISTS[prop]}]"
        item_type = node.get("items", {}).get("type")
        item = {"string": "str", "integer": "int"}.get(item_type)
        return f"List[{item or 'Any'}]"
    if kind == "object":
        collect_v16_enums(schema_name, node, schema, enums)
        return f"datatypes.{V16_OBJECTS[prop]}" if prop in V16_OBJECTS else "Dict"
    return {"string": "str", "integer": "int", "number": "float", "boolean": "bool"}[
        kind
    ]


def collect_v16_enums(schema_name: str, node: dict, schema: dict, enums: dict) -> None:
    """Enums inside nested objects, which are plain dicts on the dataclasses."""
    for prop, child in node.get("properties", {}).items():
        v16_field_type(schema_name, prop, child, schema, enums)
    if "items" in node:
        collect_v16_enums(schema_name, node["items"], schema, enums)


def dataclass_lines(name: str, schema: dict, type_of) -> list[str]:
    properties = schema.get("properties", {})
    # Sorted so the order doesn't depend on how a schema file happens to list its
    # fields.
    required = sorted(p for p in properties if p in schema.get("required", []))
    optional = sorted(p for p in properties if p not in required)
    lines = ["@dataclass", f"class {name}:"]
    for prop in required:
        lines.append(f"    {_snake_key(prop)}: {type_of(prop, properties[prop])}")
    for prop in optional:
        lines.append(
            f"    {_snake_key(prop)}: "
            f"Optional[{type_of(prop, properties[prop])}] = None"
        )
    if not properties:
        lines.append("    pass")
    lines += ["", ""]
    return lines


def generate_v16(folder: Path) -> None:
    schemas = load_schemas(folder / "schemas")
    enums: dict[str, list] = defaultdict(list)
    imports = [
        "from dataclasses import dataclass",
        "from typing import Any, Dict, List, Optional  # noqa: F401",
        "",
        "from ocpp.v16 import datatypes, enums  # noqa: F401",
        "",
        "",
    ]
    call_lines = [HEADER, *imports]
    result_lines = [HEADER, *imports]
    for stem, schema in schemas.items():
        is_result = stem.endswith("Response")
        action = stem.removesuffix("Response")

        def type_of(prop, node, stem=stem, schema=schema):
            return v16_field_type(stem, prop, node, schema, enums)

        (result_lines if is_result else call_lines).extend(
            dataclass_lines(action, schema, type_of)
        )

    actions = sorted(s for s in schemas if not s.endswith("Response"))
    enum_lines = [HEADER, "from enum import StrEnum", "", ""]
    write_enum(enum_lines, "Action", actions)
    for name in sorted(enums):
        write_enum(enum_lines, name, list(dict.fromkeys(enums[name])))
    write_module(folder / "enums.py", enum_lines)
    write_module(folder / "call.py", call_lines)
    write_module(folder / "call_result.py", result_lines)


# ---- OCPP 2.0.1 and 2.1
# -----------------------------------------------------------------------


def merge_definitions(schemas: dict[str, dict]) -> tuple[dict, dict]:
    """The same definition appears in many schemas, sometimes in part. Merge them."""
    enums: dict[str, list] = defaultdict(list)
    types: dict[str, dict] = {}
    for schema in schemas.values():
        for name, node in schema.get("definitions", {}).items():
            if "enum" in node:
                enums[name].extend(node["enum"])
                continue
            merged = types.setdefault(
                name, {"properties": {}, "required": set(node.get("required", []))}
            )
            merged["properties"].update(node.get("properties", {}))
            merged["required"] &= set(node.get("required", []))
    return enums, types


def modern_type(node: dict, enums: dict, types: dict, quoted: bool = False) -> str:
    if "$ref" in node:
        ref = node["$ref"].rsplit("/", 1)[-1]
        if ref in enums:
            return f"enums.{ref}"
        return f'"{ref}"' if quoted else f"datatypes.{ref}"
    kind = node.get("type")
    if kind == "array":
        return f"List[{modern_type(node.get('items', {}), enums, types, quoted)}]"
    return {
        "string": "str",
        "integer": "int",
        "number": "float",
        "boolean": "bool",
        "object": "Dict[str, Any]",
    }.get(kind, "Any")


def type_references(definition: dict) -> set[str]:
    return set(
        re.findall(r'"#/definitions/(\w+)"', json.dumps(definition["properties"]))
    )


def ordered_types(types: dict) -> list[str]:
    """Referenced types first, as annotations are evaluated at class definition."""
    done: list[str] = []
    visiting: set[str] = set()

    def visit(name: str) -> None:
        if name in done or name in visiting or name not in types:
            return
        visiting.add(name)
        for ref in sorted(type_references(types[name])):
            visit(ref)
        visiting.discard(name)
        done.append(name)

    for name in sorted(types):
        visit(name)
    return done


def generate_modern(folder: Path, version_module: str) -> None:
    schemas = load_schemas(folder / "schemas")
    enums, types = merge_definitions(schemas)

    enum_lines = [HEADER, "from enum import StrEnum", "", ""]
    actions = sorted(
        s.removesuffix("Request") for s in schemas if not s.endswith("Response")
    )
    write_enum(enum_lines, "Action", actions)
    for name in sorted(enums):
        write_enum(enum_lines, name, list(dict.fromkeys(enums[name])))
    write_module(folder / "enums.py", enum_lines)

    data_lines = [
        HEADER,
        "from dataclasses import dataclass",
        "from typing import Any, Dict, List, Optional  # noqa: F401",
        "",
        f"from {version_module} import enums  # noqa: F401",
        "",
        "",
    ]
    for name in ordered_types(types):
        definition = types[name]
        schema_like = {
            "properties": definition["properties"],
            "required": sorted(definition["required"]),
        }
        data_lines.extend(
            dataclass_lines(
                name,
                schema_like,
                lambda _prop, node: modern_type(node, enums, types, quoted=True),
            )
        )
    write_module(folder / "datatypes.py", data_lines)

    imports = [
        "from dataclasses import dataclass",
        "from typing import Any, Dict, List, Optional  # noqa: F401",
        "",
        f"from {version_module} import datatypes, enums  # noqa: F401",
        "",
        "",
    ]
    call_lines = [HEADER, *imports]
    result_lines = [HEADER, *imports]
    for stem, schema in schemas.items():
        is_result = stem.endswith("Response")
        action = stem.removesuffix("Response").removesuffix("Request")
        (result_lines if is_result else call_lines).extend(
            dataclass_lines(action, schema, lambda _p, n: modern_type(n, enums, types))
        )
    write_module(folder / "call.py", call_lines)
    write_module(folder / "call_result.py", result_lines)


if __name__ == "__main__":
    generate_v16(ROOT / "ocpp" / "v16")
    generate_modern(ROOT / "ocpp" / "v201", "ocpp.v201")
    generate_modern(ROOT / "ocpp" / "experimental" / "v21", "ocpp.experimental.v21")
    print("Generated OCPP 1.6, 2.0.1 and 2.1 modules.")
