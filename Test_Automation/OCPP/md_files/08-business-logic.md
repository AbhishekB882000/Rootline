# Business Logic

This file documents the core rules, validation pipelines, routing logic,
message lifecycle, and edge-case handling in the `ocpp` library.

---

## 1. Message Lifecycle

### Inbound CALL (receiving a request)

1. Raw WebSocket frame arrives at `ChargePoint.start()`.
2. `route_message(raw_msg)` calls `unpack(raw_msg)`.
   - If JSON parsing fails → `FormatViolationError` is caught, logged, message discarded.
3. Message type checked:
   - `MessageType.Call (2)` → `_handle_call(msg)`.
   - `MessageType.CallResult (3)` or `MessageType.CallError (4)` → put on `_response_queue`.
4. In `_handle_call(msg)`:
   a. Look up `msg.action` in `route_map`. If not found → `_raise_key_error()`.
   b. If `_skip_schema_validation` is `False` → `await validate_payload(msg, ocpp_version)`.
   c. Convert payload keys: `camel_to_snake_case(msg.payload)`.
   d. Call `handler(**snake_payload)` (or with `call_unique_id=msg.unique_id` if handler signature requests it).
   e. `serialize_as_dict(response)` → `remove_nones()` → `snake_to_camel_case()`.
   f. If `_skip_schema_validation` is `False` → `await validate_payload(response, ocpp_version)`.
   g. Send `response.to_json()` via `_send()`.
   h. If `_after_action` handler exists → call it (as fire-and-forget asyncio task if async).

### Outbound CALL (sending a request)

1. Application calls `await cp.call(payload)`.
2. `serialize_as_dict(payload)` → `remove_nones()` → `snake_to_camel_case()`.
3. Generate `unique_id` (UUID4 by default, overrideable via `_unique_id_generator`).
4. Create `Call(unique_id, action_name, camel_payload)`.
   - `action_name` = `payload.__class__.__name__` (e.g. `"BootNotification"`).
5. If `skip_schema_validation` is `False` → `await validate_payload(call, ocpp_version)`.
6. Acquire `_call_lock` (prevents concurrent outbound calls, per OCPP spec).
7. `_send(call.to_json())`.
8. `await _get_specific_response(unique_id, response_timeout)`.
   - Dequeues from `_response_queue` until a message with matching `unique_id` is found.
   - Discards (logs error) messages with non-matching IDs.
   - Raises `asyncio.TimeoutError` if timeout expires.
9. If response is `CallError`:
   - `suppress=True` (default): log warning, return `None`.
   - `suppress=False`: call `response.to_exception()` and raise it.
10. If `skip_schema_validation` is `False` → validate response.
11. `camel_to_snake_case(response.payload)` → instantiate `_call_result.<ActionName>(**snake_payload)`.

---

## 2. Schema Validation Rules

- Schema files are loaded from disk on first use and cached in `ocpp.messages._validators`.
- Schema selection:
  - CALL request (1.6): `{Action}.json`
  - CALL request (2.0.1 / 2.1): `{Action}Request.json`
  - CALLRESULT: `{Action}Response.json`
- Version-specific path: `ocpp/v{version_nodots}/schemas/`
- Files use JSON Schema Draft-4.
- Float precision workaround:
  - Three 1.6 actions (`SetChargingProfile`, `RemoteStartTransaction` requests;
    `GetCompositeSchedule` response) parse floats as `decimal.Decimal` to avoid
    IEEE 754 precision issues with `multipleOf: 0.1` constraints.

### Validation Error Mapping

| JSON Schema error | Exception raised |
|------------------|-----------------|
| `type` | `TypeConstraintViolationError` |
| `additionalProperties` | `FormatViolationError` |
| `required` | `ProtocolError` |
| `maxLength` | `TypeConstraintViolationError` |
| other | `FormatViolationError` |
| Schema file not found / JSON decode error | `NotImplementedError` |

---

## 3. Routing

### Route Map Construction

At `ChargePoint.__init__()`, `create_route_map(self)` iterates through all
method names in the `routables` list (populated when `@on`/`@after` decorators
are applied at class definition time).

The resulting dict structure:
```python
{
    "BootNotification": {
        "_on_action": <bound method on_boot_notification>,
        "_after_action": <bound method after_boot_notification>,  # optional
        "_skip_schema_validation": False,
    }
}
```

**Important:** `routables` is a **module-level list** in `ocpp.routing`. This
means all handlers across all subclasses accumulate in the same list.
`create_route_map` handles this correctly by looking up the attribute on `obj`
at call time, so each instance only picks up its own methods.

### Handler Signature Rules

- `@on` handler: receives `**snake_case_payload` as keyword arguments.
- Optionally receives `call_unique_id=msg.unique_id` if `call_unique_id`
  appears in the function signature.
- Must return a response dataclass from `call_result`.
- May be `async` or synchronous.

- `@after` handler: receives same `**snake_case_payload` as keyword arguments.
- Optionally receives `call_unique_id=msg.unique_id`.
- Optionally receives `call_response=response_payload` if decorated with `inject_response=True`.
- Return value is ignored.
- If `async`, run as `asyncio.ensure_future(response)` to avoid blocking.

---

## 4. camelCase ↔ snake_case Conversion

The conversion is **recursive** (processes nested dicts and lists).

### camel → snake (inbound payloads)

Standard regex-based conversion with special cases:

| Wire key | Python key |
|----------|-----------|
| `ocppCSMSURL` | `ocpp_csms_url` |
| any `V2X` | `_v2x` |
| any `V2G` | `_v2g` |
| all others | standard camelCase → snake_case |

### snake → camel (outbound payloads)

Standard join-and-capitalise with special cases (applied in order):

1. `soc` → `SoC`
2. `_v2x` → `V2X`
3. `ocpp_csms_url` → `ocppCsmsUrl`
4. `receipt_url` → `receiptUrl`
5. `csms` → `CSMS`
6. `_url` → `URL`
7. `soc_limit_reached` → `SOCLimitReached`
8. `_v2g` → `V2G`
9. `_SoCket` → `Socket` (prevents SoC substitution in "socket")

---

## 5. `None` Stripping

After serialising a dataclass response, `remove_nones()` is called to remove
all `None` values recursively. This ensures optional fields that were not set
are omitted from the wire payload.

The function handles:
- `dict`: removes keys where value is `None`
- `list`: removes items that are `None`
- scalar values: returned as-is

---

## 6. Action Resolution

When an inbound CALL arrives with an action that is not in the `route_map`,
`_raise_key_error(action, version)` determines the correct error:

- If the action is a valid `Action` enum value for this version but has no
  registered handler: `NotImplementedError` (`"No handler for {action} registered."`)
- If the action is not in the `Action` enum at all for this version:
  `NotSupportedError` (`"{action} not supported by OCPP{version}."`)

For OCPP 2.0.1 and 2.1, the library uses the v201 `Action` enum for both versions.

---

## 7. Concurrent Call Protection

Only **one outbound CALL** may be in-flight at a time. This is enforced by
`async with self._call_lock`. This is in compliance with the OCPP specification
which requires the charge point to wait for a response before sending the next
request.

---

## 8. Timeout Handling

`ChargePoint.call()` raises `asyncio.TimeoutError` with a descriptive message
if no response arrives within `response_timeout` seconds (default 30):

```
"Waited 30s for response on [2,"abc","BootNotification",{...}]."
```

---

## 9. Async Validation

`ASYNC_VALIDATION = True` (default) runs schema validation in a thread pool
executor via `asyncio.get_event_loop().run_in_executor(None, ...)`. This
prevents the asyncio event loop from blocking during JSON Schema validation.

Setting `ocpp.messages.ASYNC_VALIDATION = False` makes validation synchronous
and disables threading. This is useful in environments where threading is
undesirable.

---

## 10. Charge Point ID Extraction

`extract_charge_point_id(path)` parses the WebSocket connection URL path and
returns the last path segment as the charge point ID.

Rules:
- Strips query strings and fragments via `urlparse`.
- Takes the last non-empty segment after splitting on `/`.
- Strips leading/trailing whitespace from the segment.
- Returns `None` if path is empty, None, just `/`, or the last segment is blank.

Example paths:
- `/CP001` → `"CP001"`
- `/ocpp/CP001` → `"CP001"`
- `/` → `None`
- `/ocpp/CP001?token=abc` → `"CP001"`

---

## 11. User Roles

This library implements **no authentication or authorisation**. The OCPP
protocol itself defines id-tag authorisation (via `Authorize` action) but
the library only provides the message types — the application is responsible
for implementing the authorisation logic in `@on` handlers.

WebSocket security (TLS, HTTP headers, subprotocol enforcement) must be
implemented at the transport layer by the application using the library.
The example code demonstrates subprotocol enforcement:

```python
if not websocket.subprotocol:
    return await websocket.close()
```

---

## 12. OCPP 2.0.1 `custom_data` Field

Every OCPP 2.0.1 request and response dataclass includes an optional
`custom_data: Optional[Dict[str, Any]] = None` field. This is a vendor
extension mechanism defined by the OCPP 2.0.1 specification. The library
includes this field in all 2.0.1 dataclasses but does not process it specially.

---

## 13. `inject_response` on `@after`

When `@after(action, inject_response=True)` is used, the response that was
sent back to the charge point is available in the handler as `call_response`.
This is a dict of the serialised (snake_case) response payload, matching
what was actually transmitted.

This avoids needing a shared state variable between `@on` and `@after` handlers.
