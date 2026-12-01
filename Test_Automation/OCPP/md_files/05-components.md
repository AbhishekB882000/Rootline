# Components

This file documents every reusable class, decorator, and helper function
in the `ocpp` package.

---

## `ocpp.charge_point` module

### `class ChargePoint`

**File:** `ocpp/charge_point.py:243`

Base class for all charge-point and central-system implementations.
Users subclass the version-specific wrapper (e.g. `ocpp.v16.ChargePoint`).

#### Constructor

```python
ChargePoint(
    id: str,
    connection: Any,
    response_timeout: int = 30,
    logger: logging.Logger = LOGGER,
)
```

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `id` | `str` | required | Unique identifier for this charge point |
| `connection` | object | required | Any object with async `.send(str)` and `.recv()` → `str` |
| `response_timeout` | `int` | `30` | Seconds to wait for a CALLRESULT before raising `asyncio.TimeoutError` |
| `logger` | `logging.Logger` | `logging.getLogger("ocpp")` | Logger instance |

#### Instance Attributes (set in `__init__`)

| Attribute | Type | Description |
|-----------|------|-------------|
| `id` | `str` | Charge point identifier |
| `_response_timeout` | `int` | Call timeout in seconds |
| `_connection` | object | WebSocket connection handle |
| `route_map` | `dict` | Populated by `create_route_map(self)` |
| `_call_lock` | `asyncio.Lock` | Prevents concurrent outbound CALLs |
| `_response_queue` | `asyncio.Queue` | Passes inbound responses to `call()` |
| `_unique_id_generator` | callable | `uuid.uuid4` by default |
| `logger` | `logging.Logger` | Logger |

#### Class Attributes (must be set by subclasses)

| Attribute | Type | Description |
|-----------|------|-------------|
| `_call` | module | Version-specific `call` module (e.g. `ocpp.v16.call`) |
| `_call_result` | module | Version-specific `call_result` module |
| `_ocpp_version` | `str` | `"1.6"`, `"2.0.1"`, or `"2.1"` |

#### Methods

**`async start() → None`**
- Enters an infinite loop calling `self._connection.recv()`.
- Routes each received message to `route_message()`.
- Should be run as an asyncio task.

**`async route_message(raw_msg: str) → None`**
- Unpacks raw JSON string into `Call`, `CallResult`, or `CallError`.
- If `Call`: calls `_handle_call(msg)`.
- If `CallResult`/`CallError`: enqueues to `_response_queue`.
- If unpacking fails: logs exception and returns (does **not** raise).

**`async _handle_call(msg: Call) → Any`**
- Validates the incoming `Call` payload against JSON Schema.
- Converts payload keys to `snake_case`.
- Looks up `_on_action` handler in `route_map`.
- Calls handler, serialises response, validates it, sends it.
- Optionally runs `_after_action` handler.
- Raises `NotImplementedError` if action is known but no handler registered.
- Raises `NotSupportedError` if action is not known by this OCPP version.

**`async call(payload, suppress=True, unique_id=None, skip_schema_validation=False) → dataclass | None`**
- Sends a CALL message and waits for the response.
- Converts payload to camelCase, wraps in `Call`, validates, sends.
- Waits up to `_response_timeout` seconds.
- If `suppress=True` and response is a `CallError`, returns `None`.
- If `suppress=False` and response is a `CallError`, raises the exception.
- Returns a response dataclass from `_call_result`.

**`async _get_specific_response(unique_id: str, timeout: float) → CallResult | CallError`**
- Dequeues responses until one with matching `unique_id` is found.
- Raises `asyncio.TimeoutError` if timeout expires.

**`async _send(message: str) → None`**
- Calls `self._connection.send(message)`.

---

### Helper Functions in `ocpp.charge_point`

**`extract_charge_point_id(path: Optional[str]) → Optional[str]`**

Extracts charge point ID from a WebSocket URL path.

```
"/CP001"           → "CP001"
"/ocpp/CP001"      → "CP001"
"/"                → None
""                 → None
```

Uses `urlparse` to strip query strings/fragments, then takes the last
non-empty path segment.

---

**`camel_to_snake_case(data: dict | list | Any) → dict | list | Any`**

Recursively converts all dict keys from camelCase to snake_case.

Special cases handled (to maintain OCPP spec compliance):
- `ocppCSMSURL` → `ocpp_csms_url`
- `V2X` → `_v2x`
- `V2G` → `_v2g`

---

**`snake_to_camel_case(data: dict | list | Any) → dict | list | Any`**

Recursively converts all dict keys from snake_case to camelCase.

Special cases handled:
- `soc` → `SoC`
- `_v2x` → `V2X`
- `ocpp_csms_url` → `ocppCsmsUrl`
- `receipt_url` → `receiptUrl`
- `csms` → `CSMS`
- `_url` suffix → `URL` suffix
- `soc_limit_reached` → `SOCLimitReached`
- `_v2g` → `V2G`
- `_SoCket` → `Socket` (prevents SoC mis-substitution in "socket")

---

**`serialize_as_dict(dataclass) → dict`**

Recursively serialises a dataclass to a dict using `dataclasses.asdict`,
then re-processes nested dataclass instances to preserve their structure
correctly (fixing a limitation of `asdict` with collections).

---

**`remove_nones(data: list | dict) → list | dict`**

Recursively removes all keys with `None` values from dicts, and all
`None` items from lists.

---

**`_is_dataclass_instance(input: Any) → bool`**

Returns `True` if `input` is a dataclass **instance** (not the class itself).

---

**`_is_optional_field(field: Field) → bool`**

Returns `True` if a dataclass field's type annotation allows `None`
(i.e. `Optional[X]` or `Union[None, X]`).

---

**`_raise_key_error(action: str, version: str) → None`**

Checks whether a missing action handler is because the action is
recognised-but-unimplemented vs completely unknown by the OCPP version,
and raises `NotImplementedError` or `NotSupportedError` accordingly.

---

## `ocpp.messages` module

### `class MessageType`

Constants for OCPP message type IDs.

| Constant | Value | Meaning |
|----------|-------|---------|
| `MessageType.Call` | `2` | Request |
| `MessageType.CallResult` | `3` | Success response |
| `MessageType.CallError` | `4` | Error response |

---

### `class Call`

**`message_type_id = 2`**

Represents an outbound or inbound OCPP request.

```python
Call(unique_id: str, action: str, payload: dict | dataclass)
```

| Attribute | Type | Description |
|-----------|------|-------------|
| `unique_id` | `str` | UUID string correlating request/response |
| `action` | `str` | OCPP action name (e.g. `"BootNotification"`) |
| `payload` | `dict` | Message payload (dataclass is auto-converted to dict) |

**Methods:**
- `to_json() → str` — compact JSON string (no spaces after separators)
- `create_call_result(payload: dict) → CallResult`
- `create_call_error(exception: Exception) → CallError`

---

### `class CallResult`

**`message_type_id = 3`**

```python
CallResult(unique_id: str, payload: dict, action: str | None = None)
```

**Methods:**
- `to_json() → str`

---

### `class CallError`

**`message_type_id = 4`**

```python
CallError(unique_id: str, error_code: str, error_description: str, error_details: dict | None = None)
```

**Methods:**
- `to_json() → str`
- `to_exception() → OCPPError` — converts to the matching exception class

---

### `class _DecimalEncoder(json.JSONEncoder)`

Custom encoder that serialises `decimal.Decimal` as `float` with 1
decimal place (`"%.1f" % value`).

---

### Module-level Functions

**`unpack(msg: str | bytes) → Call | CallResult | CallError`**

Parses a raw JSON OCPP message. Raises:
- `FormatViolationError` — not valid JSON
- `ProtocolError` — not a list, or missing elements
- `PropertyConstraintViolationError` — unknown `MessageTypeId`

**`pack(msg) → str`**

Calls `msg.to_json()`. Complement to `unpack`.

**`get_validator(message_type_id, action, ocpp_version, parse_float=float) → Draft4Validator`**

Loads and caches a `Draft4Validator` from the appropriate JSON Schema
file on disk. Schema files live at:
```
ocpp/v{version_nodots}/schemas/{action}[Request|Response].json
```
Results are cached in the module-level `_validators` dict.

**`async validate_payload(message, ocpp_version) → None`**

Runs `_validate_payload` either in an executor (if `ASYNC_VALIDATION=True`,
the default) or synchronously.

**`_validate_payload(message, ocpp_version) → None`**

Validates a `Call` or `CallResult` payload against its JSON Schema.

Maps `jsonschema.ValidationError` to specific `OCPPError` subclasses:

| jsonschema validator | Raised exception |
|----------------------|-----------------|
| `"type"` | `TypeConstraintViolationError` |
| `"additionalProperties"` | `FormatViolationError` |
| `"required"` | `ProtocolError` |
| `"maxLength"` | `TypeConstraintViolationError` |
| anything else | `FormatViolationError` |

---

### Module-level Variable

**`ASYNC_VALIDATION: bool = True`**

When `True`, schema validation runs in a thread pool executor to avoid
blocking the asyncio event loop. Set to `False` to disable threading.
When `False`, threads are not used and validation is synchronous.

---

## `ocpp.routing` module

### `@on(action, *, skip_schema_validation=False)`

Decorator to register an `@on` handler for an OCPP action.

```python
@on(Action.boot_notification)
async def on_boot_notification(self, charge_point_vendor, charge_point_model, **kwargs):
    ...
    return call_result.BootNotification(...)
```

- `action`: An `Action` enum member or its string value.
- `skip_schema_validation=True`: Disables JSON Schema validation for this
  action's request AND response.
- Sets `func._on_action = action` and `func._skip_schema_validation`.
- Adds the function name to the module-level `routables` list.

---

### `@after(action, inject_response=False)`

Decorator to register a post-processing hook that runs **after** the
response has been sent to the client.

```python
@after(Action.boot_notification)
def after_boot_notification(self, **kwargs):
    pass
```

When `inject_response=True`, the response dict is passed as `call_response`:

```python
@after(Action.boot_notification, inject_response=True)
def after_boot_notification(self, call_response, **kwargs):
    # call_response is the serialised response dict
    pass
```

- The after-hook runs as a fire-and-forget `asyncio` task when the handler
  is a coroutine, to avoid blocking the inbound message loop.

---

### `create_route_map(obj) → dict`

Iterates over all attribute names in the module-level `routables` list,
inspects the object for decorated handlers, and builds:

```python
{
    "BootNotification": {
        "_on_action": <bound method>,
        "_after_action": <bound method>,   # if present
        "_skip_schema_validation": False,
    },
    ...
}
```

---

## `ocpp.exceptions` module

See [03-design-system.md](03-design-system.md) for the full exception hierarchy.

---

## Version-Specific `ChargePoint` Subclasses

### `ocpp.v16.ChargePoint`

```python
class ChargePoint(cp):
    _call = call           # ocpp.v16.call
    _call_result = call_result  # ocpp.v16.call_result
    _ocpp_version = "1.6"
```

### `ocpp.v201.ChargePoint`

```python
class ChargePoint(cp):
    _call = call
    _call_result = call_result
    _ocpp_version = "2.0.1"
```

### `ocpp.experimental.v21.ChargePoint` (experimental)

```python
class ChargePoint(cp):
    _call = call
    _call_result = call_result
    _ocpp_version = "2.1"
```
