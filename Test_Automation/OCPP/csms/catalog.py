"""The requests a CSMS can send a charge point, and the schemas that describe them."""

from __future__ import annotations

import json
from pathlib import Path

from ocpp.messages import _SCHEMA_DIRS

COMMANDS = {
    "1.6": (
        "CancelReservation",
        "CertificateSigned",
        "ChangeAvailability",
        "ChangeConfiguration",
        "ClearCache",
        "ClearChargingProfile",
        "DataTransfer",
        "DeleteCertificate",
        "ExtendedTriggerMessage",
        "GetCompositeSchedule",
        "GetConfiguration",
        "GetDiagnostics",
        "GetInstalledCertificateIds",
        "GetLocalListVersion",
        "GetLog",
        "InstallCertificate",
        "RemoteStartTransaction",
        "RemoteStopTransaction",
        "ReserveNow",
        "Reset",
        "SendLocalList",
        "SetChargingProfile",
        "SignedUpdateFirmware",
        "TriggerMessage",
        "UnlockConnector",
        "UpdateFirmware",
    ),
    "2.0.1": (
        "CancelReservation",
        "CertificateSigned",
        "ChangeAvailability",
        "ClearCache",
        "ClearChargingProfile",
        "ClearDisplayMessage",
        "ClearVariableMonitoring",
        "CostUpdated",
        "CustomerInformation",
        "DataTransfer",
        "DeleteCertificate",
        "GetBaseReport",
        "GetChargingProfiles",
        "GetCompositeSchedule",
        "GetDisplayMessages",
        "GetInstalledCertificateIds",
        "GetLocalListVersion",
        "GetLog",
        "GetMonitoringReport",
        "GetReport",
        "GetTransactionStatus",
        "GetVariables",
        "InstallCertificate",
        "PublishFirmware",
        "RequestStartTransaction",
        "RequestStopTransaction",
        "ReserveNow",
        "Reset",
        "SendLocalList",
        "SetChargingProfile",
        "SetDisplayMessage",
        "SetMonitoringBase",
        "SetMonitoringLevel",
        "SetNetworkProfile",
        "SetVariableMonitoring",
        "SetVariables",
        "TriggerMessage",
        "UnlockConnector",
        "UnpublishFirmware",
        "UpdateFirmware",
    ),
}
_SCHEMA_ROOT = Path(__file__).resolve().parents[1] / "ocpp"
_MAX_DEPTH = 40  # OCPP schemas don't nest this deep; this only guards a bad file


def request_schema(version: str, action: str) -> dict | None:
    """The schema for a request, with its references expanded, for the command form."""
    if action not in COMMANDS.get(version, ()):
        return None
    name = action if version == "1.6" else f"{action}Request"
    path = _SCHEMA_ROOT / _SCHEMA_DIRS[version] / f"{name}.json"
    schema = json.loads(path.read_text(encoding="utf-8-sig"))
    return _expand(schema, schema.get("definitions", {}), 0)


def _expand(node, definitions: dict, depth: int):
    if depth > _MAX_DEPTH:
        return {}
    if isinstance(node, list):
        return [_expand(item, definitions, depth + 1) for item in node]
    if not isinstance(node, dict):
        return node
    reference = node.get("$ref")
    if reference:
        target = definitions.get(reference.rsplit("/", 1)[-1], {})
        return _expand(target, definitions, depth + 1)
    return {
        key: _expand(value, definitions, depth + 1)
        for key, value in node.items()
        # customData is the vendor extension point on every 2.0.1 object.
        if key not in ("definitions", "$schema", "$id", "comment", "customData")
        # "id" with text is the schema's own name. With a schema it is an OCPP field.
        and not (key == "id" and isinstance(value, str))
    }
