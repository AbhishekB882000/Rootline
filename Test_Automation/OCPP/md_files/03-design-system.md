# Design System

This is a headless Python library with no UI. This file documents the
**logging convention**, **error naming convention**, and **message format
conventions** that serve as the library's "design system".

---

## Logging

### Logger Name

```python
LOGGER = logging.getLogger("ocpp")
```

All messages use the logger named `"ocpp"`. Applications can configure
it via standard `logging` setup.

### Log Levels Used

| Level | When |
|-------|------|
| `DEBUG` | Sending and receiving every raw WebSocket frame |
| `INFO` | Connection established (in examples) |
| `WARNING` | Received a CallError response |
| `ERROR` | Unparseable message, missing subprotocol, bad path |
| `EXCEPTION` (ERROR+traceback) | Unhandled error inside `_handle_call` |

### Log Message Patterns

```python
self.logger.debug("%s: receive message %s", self.id, message)
self.logger.debug("%s: send message %s", self.id, message)
self.logger.warning("Received a CALLError: %s'", response)
self.logger.exception("Error while handling request '%s'", msg)
self.logger.exception(
    "Unable to parse message: '%s', it doesn't seem "
    "to be valid OCPP: %s", raw_msg, e
)
```

---

## Error / Exception Naming

All OCPP-level errors inherit from `OCPPError` and carry a `.code` string
matching the OCPP specification's `errorCode` enum values.

| Class | `.code` string | Default description |
|-------|----------------|---------------------|
| `NotImplementedError` | `"NotImplemented"` | `"Request Action is recognized but not supported by the receiver"` |
| `NotSupportedError` | `"NotSupported"` | `"Requested Action is not known by receiver"` |
| `InternalError` | `"InternalError"` | `"An internal error occurred and the receiver was not able to process the requested Action successfully"` |
| `ProtocolError` | `"ProtocolError"` | `"Payload for Action is incomplete"` |
| `SecurityError` | `"SecurityError"` | `"During the processing of Action a security issue occurred preventing receiver from completing the Action successfully"` |
| `FormatViolationError` | `"FormatViolation"` | `"Payload for Action is syntactically incorrect or structure for Action"` |
| `FormationViolationError` | `"FormationViolation"` | same as above (OCPP 1.6 typo variant) |
| `PropertyConstraintViolationError` | `"PropertyConstraintViolation"` | `"Payload is syntactically correct but at least one field contains an invalid value"` |
| `OccurenceConstraintViolationError` | `"OccurenceConstraintViolation"` | (OCPP 1.6 / 2.0.1 typo variant) |
| `OccurrenceConstraintViolationError` | `"OccurrenceConstraintViolation"` | (OCPP 2.1 correct spelling) |
| `TypeConstraintViolationError` | `"TypeConstraintViolation"` | `"Payload for Action is syntactically correct but at least one of the fields violates data type constraints"` |
| `GenericError` | `"GenericError"` | `"Any other error not all other OCPP defined errors"` |

Two non-OCPP exceptions are also defined:

| Class | Inherits | Purpose |
|-------|----------|---------|
| `ValidationError` | `Exception` | Internal validation failure (not sent on wire) |
| `UnknownCallErrorCodeError` | `Exception` | Received CallError with unrecognised `errorCode` |

---

## OCPP Message Wire Format

Messages are JSON arrays (lists). No whitespace between elements (compact JSON).

### CALL (type 2)
```json
[2, "<UniqueId>", "<Action>", {<Payload>}]
```

### CALLRESULT (type 3)
```json
[3, "<UniqueId>", {<Payload>}]
```

### CALLERROR (type 4)
```json
[4, "<UniqueId>", "<errorCode>", "<errorDescription>", {<errorDetails>}]
```

### Key Naming Convention

| In Python (library) | On wire (JSON) |
|---------------------|----------------|
| `snake_case` | `camelCase` |
| `ocpp_csms_url` | `ocppCsmsUrl` |
| `receipt_url` | `receiptUrl` |
| `csms` | `CSMS` |
| `_url` suffix | `URL` suffix |
| `soc` | `SoC` |
| `soc_limit_reached` | `SOCLimitReached` |
| `_v2x` | `V2X` |
| `_v2g` | `V2G` |

All other `snake_case` → `camelCase` conversion is standard (split on `_`,
capitalise first letter of each subsequent word).

---

## WebSocket Subprotocol Identifiers

| OCPP Version | WebSocket subprotocol string |
|--------------|------------------------------|
| 1.6 | `ocpp1.6` |
| 2.0.1 | `ocpp2.0.1` |
| 2.1 | `ocpp2.1` |

---

## Decimal Precision

The library uses a custom `_DecimalEncoder` for `json.dumps`. It encodes
`decimal.Decimal` values as floats with 1 decimal place (`"%.1f" % value`).

This is required for three OCPP 1.6 actions whose schemas define
`multipleOf: 0.1` for float fields:
- `SetChargingProfile`
- `RemoteStartTransaction`
- `GetCompositeSchedule` (response)
