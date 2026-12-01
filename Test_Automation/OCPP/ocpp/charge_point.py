"""The ChargePoint base class and its key conversion helpers. See
md_files/05-components.md."""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
import time
import types
import typing
import uuid
from dataclasses import Field, fields, is_dataclass
from typing import Any, Optional
from urllib.parse import urlparse

from ocpp.exceptions import NotImplementedError, NotSupportedError, OCPPError
from ocpp.messages import Call, MessageType, unpack, validate_payload
from ocpp.routing import create_route_map

LOGGER = logging.getLogger("ocpp")

# Words OCPP doesn't write as plain camelCase, applied to whole words only, so `socket`
# stays
# `socket` and a field that merely contains "url" isn't touched.
_SPECIAL_WORDS = {
    "soc": "SoC",
    "url": "URL",
    "csms": "CSMS",
    "v2x": "V2X",
    "v2g": "V2G",
    # OCPP 2.1
    "dc": "DC",
    "der": "DER",
    "pf": "PF",
    "l2": "_L2",
    "l3": "_L3",
}
# Keys the spec spells differently from the words above.
_CAMEL_KEYS = {
    "ocpp_csms_url": "ocppCsmsUrl",
    "receipt_url": "receiptUrl",
    "soc_limit_reached": "SOCLimitReached",
    # OCPP 2.1
    # 2.1 uses both priceScheduleId and priceScheduleID, so one needs its own Python
    # name.
    "price_schedule_i_d": "priceScheduleID",
    "tax_rule_id": "taxRuleID",
    "prioritized_emaids": "prioritizedEMAIDs",
}
_SNAKE_KEYS = {
    "ocppCSMSURL": "ocpp_csms_url",
    **{camel: snake for snake, camel in _CAMEL_KEYS.items()},
}
_ACRONYM = re.compile(r"V2X|V2G|SoC")


def extract_charge_point_id(path: Optional[str]) -> Optional[str]:
    """The last segment of a WebSocket URL path: "/ocpp/CP001?token=abc" -> "CP001"."""
    if not path:
        return None
    segments = [s.strip() for s in urlparse(path).path.split("/")]
    segments = [s for s in segments if s]
    return segments[-1] if segments else None


def _snake_key(key: str) -> str:
    if key in _SNAKE_KEYS:
        return _SNAKE_KEYS[key]
    # An acronym is one word: maxV2XPower -> max_v2x_power, targetSoC -> target_soc.
    key = _ACRONYM.sub(lambda m: f"_{m.group().lower()}_", key)
    key = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", key)
    key = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key).lower()
    return re.sub(r"_+", "_", key).strip("_")


def _camel_key(key: str) -> str:
    if key in _CAMEL_KEYS:
        return _CAMEL_KEYS[key]
    words = [w for w in key.split("_") if w]
    if not words:
        return key
    # The first word stays lower case even when it is an acronym: soc, v2xBaseline.
    rest = [_SPECIAL_WORDS.get(w, w[:1].upper() + w[1:]) for w in words[1:]]
    return "".join([words[0], *rest])


def camel_to_snake_case(data):
    """Recursively convert dict keys from camelCase to snake_case."""
    if isinstance(data, dict):
        return {_snake_key(k): camel_to_snake_case(v) for k, v in data.items()}
    if isinstance(data, list):
        return [camel_to_snake_case(item) for item in data]
    return data


def snake_to_camel_case(data):
    """Recursively convert dict keys from snake_case to camelCase."""
    if isinstance(data, dict):
        return {_camel_key(k): snake_to_camel_case(v) for k, v in data.items()}
    if isinstance(data, list):
        return [snake_to_camel_case(item) for item in data]
    return data


def _is_dataclass_instance(input: Any) -> bool:
    return is_dataclass(input) and not isinstance(input, type)


def _is_optional_field(field: Field) -> bool:
    """True if the field's annotation allows None."""
    origin = typing.get_origin(field.type)
    if origin is typing.Union or origin is types.UnionType:
        return type(None) in typing.get_args(field.type)
    return False


def serialize_as_dict(dataclass) -> dict:
    """A dataclass as a dict, including dataclasses nested in lists and dicts."""

    def convert(value):
        if _is_dataclass_instance(value):
            return {f.name: convert(getattr(value, f.name)) for f in fields(value)}
        if isinstance(value, (list, tuple)):
            return [convert(item) for item in value]
        if isinstance(value, dict):
            return {k: convert(v) for k, v in value.items()}
        return value

    return convert(dataclass)


def remove_nones(data):
    """Recursively drop None values, so unset optional fields stay off the wire."""
    if isinstance(data, dict):
        return {k: remove_nones(v) for k, v in data.items() if v is not None}
    if isinstance(data, list):
        return [remove_nones(v) for v in data if v is not None]
    return data


def _raise_key_error(action: str, version: str) -> None:
    """Raise the error for an action with no handler: unhandled, or unknown."""
    # Imported here because each version package imports this module first.
    from ocpp.experimental.v21.enums import Action as v21_Action
    from ocpp.v16.enums import Action as v16_Action
    from ocpp.v201.enums import Action as v201_Action

    enums = {
        "1.6": v16_Action,
        "2.0": v201_Action,
        "2.0.1": v201_Action,
        "2.1": v21_Action,
    }
    enum = enums.get(version)
    known = enum is not None and any(action == member.value for member in enum)
    if known:
        raise NotImplementedError(
            details={"cause": f"No handler for {action} registered."}
        )
    raise NotSupportedError(
        details={"cause": f"{action} not supported by OCPP{version}."}
    )


class ChargePoint:
    """Base of both ends of an OCPP connection.

    Subclass a version's wrapper, e.g. ocpp.v16.

    Messages are handled one at a time, so a handler must not await self.call(): the
    response
    could never be read. Send follow-up calls from an async @after hook instead.
    """

    _call: types.ModuleType
    _call_result: types.ModuleType
    _ocpp_version: str

    def __init__(self, id, connection, response_timeout=30, logger=LOGGER):
        self.id = id
        self._response_timeout = response_timeout
        self._connection = connection
        self.route_map = create_route_map(self)
        self._call_lock = asyncio.Lock()
        self._response_queue: asyncio.Queue = asyncio.Queue()
        self._unique_id_generator = uuid.uuid4
        self.logger = logger
        # asyncio only keeps weak references to tasks, so running after-hooks are held
        # here.
        self._after_tasks: set[asyncio.Future] = set()

    async def start(self) -> None:
        """Read and handle messages until the connection fails. Run it as a task."""
        while True:
            message = await self._connection.recv()
            self.logger.debug("%s: receive message %s", self.id, message)
            await self.route_message(message)

    async def route_message(self, raw_msg) -> None:
        try:
            msg = unpack(raw_msg)
        except OCPPError as e:
            self.logger.exception(
                "Unable to parse message: '%s', it doesn't seem to be valid OCPP: %s",
                raw_msg,
                e,
            )
            return

        if msg.message_type_id == MessageType.Call:
            try:
                await self._handle_call(msg)
            except Exception as e:
                self.logger.exception("Error while handling request '%s'", msg)
                await self._send(msg.create_call_error(e).to_json())
        elif msg.message_type_id in (MessageType.CallResult, MessageType.CallError):
            self._response_queue.put_nowait(msg)

    async def _handle_call(self, msg: Call) -> None:
        handlers = self.route_map.get(msg.action)
        if not handlers or "_on_action" not in handlers:
            _raise_key_error(msg.action, self._ocpp_version)

        skip_validation = handlers.get("_skip_schema_validation", False)
        if not skip_validation:
            await validate_payload(msg, self._ocpp_version)

        snake_case_payload = camel_to_snake_case(msg.payload)
        response = handlers["_on_action"](
            **self._handler_args(handlers["_on_action"], snake_case_payload, msg)
        )
        if inspect.isawaitable(response):
            response = await response

        response_payload = remove_nones(serialize_as_dict(response))
        result = msg.create_call_result(snake_to_camel_case(response_payload))
        if not skip_validation:
            await validate_payload(result, self._ocpp_version)
        await self._send(result.to_json())

        hook = handlers.get("_after_action")
        if hook:
            kwargs = self._handler_args(hook, snake_case_payload, msg)
            if handlers.get("_inject_response"):
                kwargs["call_response"] = response_payload
            self._run_after(hook, kwargs, msg)

    @staticmethod
    def _handler_args(handler, payload: dict, msg: Call) -> dict:
        if "call_unique_id" in inspect.signature(handler).parameters:
            return {**payload, "call_unique_id": msg.unique_id}
        return dict(payload)

    def _run_after(self, hook, kwargs: dict, msg: Call) -> None:
        """The response has gone out, so a failing hook is logged and not sent as an
        error."""
        try:
            outcome = hook(**kwargs)
        except Exception:
            self.logger.exception("Error in after-hook for request '%s'", msg)
            return
        if inspect.isawaitable(outcome):
            task = asyncio.ensure_future(outcome)
            self._after_tasks.add(task)
            task.add_done_callback(lambda t: self._after_done(t, msg))

    def _after_done(self, task: asyncio.Future, msg: Call) -> None:
        self._after_tasks.discard(task)
        if not task.cancelled() and task.exception():
            self.logger.error(
                "Error in after-hook for request '%s'", msg, exc_info=task.exception()
            )

    async def call(
        self, payload, suppress=True, unique_id=None, skip_schema_validation=False
    ):
        """Send a request and wait for its response dataclass.

        A CALLERROR response gives None, or raises its exception when suppress=False.
        """
        camel_case_payload = snake_to_camel_case(
            remove_nones(serialize_as_dict(payload))
        )
        unique_id = (
            unique_id if unique_id is not None else str(self._unique_id_generator())
        )
        action = type(payload).__name__
        call = Call(unique_id=unique_id, action=action, payload=camel_case_payload)

        if not skip_schema_validation:
            await validate_payload(call, self._ocpp_version)

        # OCPP allows one outstanding CALL per connection.
        async with self._call_lock:
            await self._send(call.to_json())
            try:
                response = await self._get_specific_response(
                    call.unique_id, self._response_timeout
                )
            except asyncio.TimeoutError as e:
                raise asyncio.TimeoutError(
                    f"Waited {self._response_timeout}s for response on "
                    f"{call.to_json()}."
                ) from e

        if response.message_type_id == MessageType.CallError:
            self.logger.warning("Received a CALLError: %s'", response)
            if suppress:
                return None
            raise response.to_exception()

        response.action = call.action
        if not skip_schema_validation:
            await validate_payload(response, self._ocpp_version)

        snake_case_payload = camel_to_snake_case(response.payload)
        return getattr(self._call_result, action)(**snake_case_payload)

    async def _get_specific_response(self, unique_id, timeout):
        """Wait for the response with this id, discarding any that don't match."""
        wait_until = time.monotonic() + timeout
        while True:
            timeout_left = wait_until - time.monotonic()
            if timeout_left <= 0:
                raise asyncio.TimeoutError
            response = await asyncio.wait_for(self._response_queue.get(), timeout_left)
            if response.unique_id == unique_id:
                return response
            self.logger.error("Ignoring response with unknown unique id: %s", response)

    async def _send(self, message: str) -> None:
        self.logger.debug("%s: send message %s", self.id, message)
        await self._connection.send(message)
