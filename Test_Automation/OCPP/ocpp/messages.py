"""OCPP-J framing and schema validation. See md_files/05-components.md."""

from __future__ import annotations

import asyncio
import decimal
import json
import re
from dataclasses import asdict, is_dataclass
from functools import partial
from pathlib import Path

from jsonschema import Draft4Validator
from jsonschema.exceptions import ValidationError as SchemaValidationError

from ocpp.exceptions import (
    FormationViolationError,
    FormatViolationError,
    NotImplementedError,
    OCPPError,
    PropertyConstraintViolationError,
    ProtocolError,
    TypeConstraintViolationError,
    UnknownCallErrorCodeError,
    ValidationError,
)

# Schema validation runs in a thread so it can't block the event loop. False =
# synchronous.
ASYNC_VALIDATION = True

_validators: dict[str, Draft4Validator] = {}
_SCHEMA_ROOT = Path(__file__).resolve().parent
_SCHEMA_DIRS = {
    "1.6": "v16/schemas",
    "2.0.1": "v201/schemas",
    "2.1": "experimental/v21/schemas",
}
_ACTION_NAME = re.compile(r"^[A-Za-z0-9]+$")

# These 1.6 messages use multipleOf: 0.1, which binary floats can't satisfy reliably.
_DECIMAL_CALLS = {"SetChargingProfile", "RemoteStartTransaction"}
_DECIMAL_RESULTS = {"GetCompositeSchedule"}


class MessageType:
    Call = 2
    CallResult = 3
    CallError = 4


class _DecimalEncoder(json.JSONEncoder):
    """Encodes Decimal as a float with one decimal place."""

    def default(self, obj):
        if isinstance(obj, decimal.Decimal):
            return float("%.1f" % obj)
        return super().default(obj)


def _dumps(data) -> str:
    return json.dumps(data, separators=(",", ":"), cls=_DecimalEncoder)


class Call:
    message_type_id = MessageType.Call

    def __init__(self, unique_id, action, payload):
        self.unique_id = unique_id
        self.action = action
        self.payload = asdict(payload) if is_dataclass(payload) else payload

    def to_json(self) -> str:
        return _dumps([self.message_type_id, self.unique_id, self.action, self.payload])

    def create_call_result(self, payload) -> "CallResult":
        return CallResult(self.unique_id, payload, self.action)

    def create_call_error(self, exception) -> "CallError":
        """Details of an unexpected exception stay here; the sender gets a generic
        error."""
        if isinstance(exception, OCPPError):
            return CallError(
                self.unique_id,
                exception.code,
                exception.description,
                exception.details,
            )
        return CallError(
            self.unique_id,
            "InternalError",
            "An unexpected error occurred.",
            {},
        )

    def __repr__(self):
        return (
            f"<Call - unique_id={self.unique_id}, action={self.action}, "
            f"payload={self.payload}>"
        )


class CallResult:
    message_type_id = MessageType.CallResult

    def __init__(self, unique_id, payload, action=None):
        self.unique_id = unique_id
        self.payload = payload
        # Not on the wire: the responder knows it, and call() fills it in for
        # validation.
        self.action = action

    def to_json(self) -> str:
        return _dumps([self.message_type_id, self.unique_id, self.payload])

    def __repr__(self):
        return (
            f"<CallResult - unique_id={self.unique_id}, action={self.action}, "
            f"payload={self.payload}>"
        )


class CallError:
    message_type_id = MessageType.CallError

    def __init__(self, unique_id, error_code, error_description, error_details=None):
        self.unique_id = unique_id
        self.error_code = error_code
        self.error_description = error_description
        self.error_details = error_details

    def to_json(self) -> str:
        return _dumps(
            [
                self.message_type_id,
                self.unique_id,
                self.error_code,
                self.error_description,
                self.error_details if self.error_details is not None else {},
            ]
        )

    def to_exception(self) -> OCPPError:
        for error in _all_subclasses(OCPPError):
            if error.code == self.error_code:
                return error(self.error_description, self.error_details)
        raise UnknownCallErrorCodeError(
            f"Error code '{self.error_code}' is not defined by the OCPP specification"
        )

    def __repr__(self):
        return (
            f"<CallError - unique_id={self.unique_id}, "
            f"error_code={self.error_code}, "
            f"error_description={self.error_description}, "
            f"error_details={self.error_details}>"
        )


def _all_subclasses(cls):
    for sub in cls.__subclasses__():
        yield sub
        yield from _all_subclasses(sub)


def unpack(msg) -> Call | CallResult | CallError:
    """Parse a raw JSON OCPP message."""
    try:
        parsed = json.loads(msg)
    except (ValueError, TypeError) as exc:
        raise FormatViolationError(
            details={"cause": "Message is not valid JSON", "ocpp_message": str(msg)}
        ) from exc

    if not isinstance(parsed, list):
        raise ProtocolError(
            details={
                "cause": "OCPP message hasn't the correct form.",
                "ocpp_message": parsed,
            }
        )
    if not parsed:
        raise ProtocolError(details={"cause": "Message does not contain MessageTypeId"})

    for cls in (Call, CallResult, CallError):
        if parsed[0] == cls.message_type_id:
            try:
                return cls(*parsed[1:])
            except TypeError as exc:
                raise ProtocolError(
                    details={"cause": "Message is missing elements."}
                ) from exc

    raise PropertyConstraintViolationError(
        details={"cause": f"MessageTypeId '{parsed[0]}' isn't valid"}
    )


def pack(msg) -> str:
    return msg.to_json()


def get_validator(message_type_id, action, ocpp_version, parse_float=float):
    """Load and cache the Draft4Validator for one message.

    Raises OSError or ValueError when there is no usable schema; _validate_payload maps
    those.
    """
    if not _ACTION_NAME.match(str(action)) or ocpp_version not in _SCHEMA_DIRS:
        raise OSError(f"No schema for {action} in OCPP {ocpp_version}")

    schema_name = str(action)
    if message_type_id == MessageType.CallResult:
        schema_name += "Response"
    elif message_type_id == MessageType.Call and ocpp_version != "1.6":
        schema_name += "Request"

    cache_key = f"{schema_name}_{ocpp_version}"
    if cache_key not in _validators:
        path = _SCHEMA_ROOT / _SCHEMA_DIRS[ocpp_version] / f"{schema_name}.json"
        with open(path, "r", encoding="utf-8-sig") as schema_file:
            schema = json.load(schema_file, parse_float=parse_float)
        _validators[cache_key] = Draft4Validator(schema)
    return _validators[cache_key]


async def validate_payload(message, ocpp_version) -> None:
    if ASYNC_VALIDATION:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(
            None, partial(_validate_payload, message, ocpp_version)
        )
    else:
        _validate_payload(message, ocpp_version)


def _needs_decimal(message, ocpp_version) -> bool:
    if ocpp_version != "1.6":
        return False
    if isinstance(message, Call):
        return message.action in _DECIMAL_CALLS
    return message.action in _DECIMAL_RESULTS


def _validate_payload(message, ocpp_version) -> None:
    if not isinstance(message, (Call, CallResult)):
        raise ValidationError(
            "Payload validation of '%s' messages is not supported."
            % type(message).__name__
        )

    payload = message.payload
    parse_float = float
    if _needs_decimal(message, ocpp_version):
        # A checked copy: the payload itself keeps the numbers it was given.
        parse_float = decimal.Decimal
        payload = json.loads(_dumps(payload), parse_float=decimal.Decimal)

    try:
        validator = get_validator(
            message.message_type_id, message.action, ocpp_version, parse_float
        )
    except (OSError, ValueError) as exc:
        raise NotImplementedError(
            details={"cause": f"Failed to validate action: {message.action}"}
        ) from exc

    try:
        validator.validate(payload)
    except SchemaValidationError as exc:
        details = {"cause": exc.message}
        if exc.validator in ("type", "maxLength"):
            raise TypeConstraintViolationError(details=details) from exc
        if exc.validator == "required":
            raise ProtocolError(details=details) from exc
        # OCPP 1.6 spells this error code differently from later versions.
        error = (
            FormationViolationError if ocpp_version == "1.6" else FormatViolationError
        )
        raise error(details=details) from exc
