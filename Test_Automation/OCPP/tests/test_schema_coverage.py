"""Checks every message, field and enum against the schema files, so nothing is missed
by hand."""

import dataclasses
import json
import re
from pathlib import Path

import pytest

import ocpp
from ocpp.charge_point import camel_to_snake_case, snake_to_camel_case
from ocpp.experimental import v21
from ocpp.messages import Call, CallResult, _validate_payload
from ocpp.v16 import call as call16
from ocpp.v16 import call_result as result16
from ocpp.v16 import datatypes as data16
from ocpp.v16 import enums as enums16
from ocpp.v201 import call as call201
from ocpp.v201 import call_result as result201
from ocpp.v201 import datatypes as data201
from ocpp.v201 import enums as enums201

PACKAGE = Path(ocpp.__file__).parent
VERSIONS = {
    "1.6": ("v16", call16, result16, enums16, ""),
    "2.0.1": ("v201", call201, result201, enums201, "Request"),
    "2.1": ("experimental/v21", v21.call, v21.call_result, v21.enums, "Request"),
}
# 2.1's one-way message: no response, and no Request suffix on its schema file.
ONE_WAY = {"NotifyPeriodicEventStream"}


def schemas(folder):
    return {
        f.stem: json.loads(f.read_text(encoding="utf-8-sig"))
        for f in sorted((PACKAGE / folder / "schemas").glob("*.json"))
    }


def all_keys(node, out):
    if isinstance(node, dict):
        out.update(node.get("properties", {}))
        for value in node.values():
            all_keys(value, out)
    elif isinstance(node, list):
        for value in node:
            all_keys(value, out)
    return out


def enum_lists(node, out):
    if isinstance(node, dict):
        if "enum" in node:
            out.append(node["enum"])
        for value in node.values():
            enum_lists(value, out)
    elif isinstance(node, list):
        for value in node:
            enum_lists(value, out)
    return out


@pytest.mark.parametrize("version", VERSIONS)
def test_every_schema_key_survives_the_round_trip(version):
    keys = set()
    for schema in schemas(VERSIONS[version][0]).values():
        all_keys(schema, keys)
    assert len(keys) > 50
    payload = {key: 1 for key in keys}
    assert snake_to_camel_case(camel_to_snake_case(payload)) == payload
    assert len(camel_to_snake_case(payload)) == len(keys), "two keys map to one name"


@pytest.mark.parametrize("version", VERSIONS)
def test_every_schema_is_a_dataclass_with_the_right_fields(version):
    folder, call_mod, result_mod, _, suffix = VERSIONS[version]
    checked = 0
    for stem, schema in schemas(folder).items():
        is_response = stem.endswith("Response")
        action = stem.removesuffix("Response").removesuffix(suffix or "\0")
        cls = getattr(result_mod if is_response else call_mod, action)
        by_name = {f.name: f for f in dataclasses.fields(cls)}
        expected = set(camel_to_snake_case(dict.fromkeys(schema.get("properties", {}))))
        assert set(by_name) == expected, stem
        required = set(camel_to_snake_case(dict.fromkeys(schema.get("required", []))))
        for name, field in by_name.items():
            has_default = field.default is not dataclasses.MISSING
            assert has_default == (name not in required), f"{stem}.{name}"
        checked += 1
    assert checked > 70


@pytest.mark.parametrize("version", VERSIONS)
def test_every_action_is_in_the_enum(version):
    folder, _, _, enums, suffix = VERSIONS[version]
    actions = {
        s.removesuffix(suffix or "\0")
        for s in schemas(folder)
        if not s.endswith("Response")
    }
    assert {a.value for a in enums.Action} == actions


@pytest.mark.parametrize("version", VERSIONS)
def test_every_enum_value_exists_in_a_python_enum(version):
    folder, _, _, enums, _ = VERSIONS[version]
    declared = {
        member.value
        for obj in vars(enums).values()
        if isinstance(obj, type)
        and issubclass(obj, enums.StrEnum)
        and obj is not enums.StrEnum
        for member in obj
    }
    for schema in schemas(folder).values():
        for values in enum_lists(schema, []):
            assert set(values) <= declared


@pytest.mark.parametrize("version", VERSIONS)
def test_every_schema_loads_and_accepts_a_minimal_message(version):
    folder, _, _, _, suffix = VERSIONS[version]
    for stem, schema in schemas(folder).items():
        if stem in ONE_WAY:
            continue
        is_response = stem.endswith("Response")
        action = stem.removesuffix("Response").removesuffix(suffix or "\0")
        message = minimal(schema, schema)
        msg = (
            CallResult("1", message, action)
            if is_response
            else Call("1", action, message)
        )
        _validate_payload(msg, version)


def minimal(node, root):
    """The smallest valid value for a schema node."""
    if "$ref" in node:
        return minimal(root["definitions"][node["$ref"].rsplit("/", 1)[-1]], root)
    if "enum" in node:
        return node["enum"][0]
    kind = node.get("type")
    if isinstance(kind, list):
        kind = kind[0]
    if kind == "object":
        return {
            k: minimal(node["properties"][k], root) for k in node.get("required", [])
        }
    if kind == "array":
        return [minimal(node["items"], root)] * node.get("minItems", 0)
    if kind == "integer":
        return int(node.get("minimum", 0))
    if kind == "number":
        return node.get("minimum", 0)
    if kind == "boolean":
        return False
    if node.get("format") == "date-time":
        return "2024-01-15T10:00:00Z"
    return "x" * node.get("minLength", 1)


def test_v16_datatypes_match_the_schemas():
    all_schemas = schemas("v16")
    profile = all_schemas["SetChargingProfile"]["properties"]["csChargingProfiles"]
    schedule = profile["properties"]["chargingSchedule"]
    period = schedule["properties"]["chargingSchedulePeriod"]["items"]
    meter = all_schemas["MeterValues"]["properties"]["meterValue"]["items"]
    pairs = {
        data16.ChargingProfile: profile,
        data16.ChargingSchedule: schedule,
        data16.ChargingSchedulePeriod: period,
        data16.MeterValue: meter,
        data16.SampledValue: meter["properties"]["sampledValue"]["items"],
        data16.IdTagInfo: all_schemas["AuthorizeResponse"]["properties"]["idTagInfo"],
        data16.LogParameters: all_schemas["GetLog"]["definitions"]["LogParametersType"],
        data16.AuthorizationData: all_schemas["SendLocalList"]["properties"][
            "localAuthorizationList"
        ]["items"],
        data16.KeyValue: all_schemas["GetConfigurationResponse"]["properties"][
            "configurationKey"
        ]["items"],
        data16.Firmware: all_schemas["SignedUpdateFirmware"]["definitions"][
            "FirmwareType"
        ],
        data16.CertificateHashData: all_schemas["DeleteCertificate"]["definitions"][
            "CertificateHashDataType"
        ],
    }
    for cls, node in pairs.items():
        names = {f.name for f in dataclasses.fields(cls)}
        assert names == set(camel_to_snake_case(dict.fromkeys(node["properties"]))), cls


def test_v201_documented_types_exist():
    # The types md_files/06-data-models.md lists by name.
    for name in (
        "ACChargingParametersType AdditionalInfoType APNType CertificateHashDataType "
        "CertificateHashDataChainType ChargingLimitType DCChargingParametersType "
        "ChargingNeedsType ComponentType EVSEType VariableType IdTokenType "
        "MeterValueType "
        "SampledValueType ChargingStationType NetworkConnectionProfileType "
        "LogParametersType "
        "GetVariableDataType SetVariableResultType"
    ).split():
        assert dataclasses.is_dataclass(getattr(data201, name)), name


def test_v201_every_message_has_custom_data():
    for module in (call201, result201):
        for name, cls in vars(module).items():
            if dataclasses.is_dataclass(cls) and cls.__module__ == module.__name__:
                assert "custom_data" in {f.name for f in dataclasses.fields(cls)}, name


def test_generated_modules_are_marked_as_generated():
    for version in VERSIONS.values():
        text = (PACKAGE / version[0] / "enums.py").read_text(encoding="utf-8")
        assert re.match(r'"""Generated from the JSON schemas', text)
