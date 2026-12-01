# Rebuild Instructions

This file provides an ordered, step-by-step plan for rebuilding the `ocpp`
library on a generic Python platform (Replit, local environment, or any
Python 3.11+ runtime). Follow the steps in sequence.

---

## Prerequisites

- Python 3.11 or later
- `pip` or `poetry`
- Git (optional, for version control)

---

## Step 1 — Create the Project

```bash
mkdir ocpp
cd ocpp
```

If using Poetry:
```bash
poetry new ocpp --name ocpp
```

If using pip + `pyproject.toml`:
Create `pyproject.toml` manually (see Step 2).

---

## Step 2 — Set Up `pyproject.toml`

Create `pyproject.toml`:

```toml
[tool.poetry]
name = "ocpp"
version = "1.0.0"
description = "Python library implementing the JSON version of the Open Charge Point Protocol (OCPP)."
license = "MIT"
readme = "README.md"

[tool.poetry.dependencies]
python = "^3.11"
jsonschema = "^4.23.0"

[tool.poetry.group.dev.dependencies]
pytest = "^8.3.5"
pytest-asyncio = "^0.26.0"
pytest-cov = "^6.1.1"
websockets = "^13.0"

[build-system]
requires = ["poetry-core>=2.0.0,<3.0.0"]
build-backend = "poetry.core.masonry.api"
```

Install:
```bash
poetry install
```

---

## Step 3 — Create Package Structure

```
ocpp/
├── __init__.py          (empty)
├── py.typed             (empty PEP 561 marker)
├── charge_point.py
├── messages.py
├── routing.py
├── exceptions.py
├── v16/
│   ├── __init__.py
│   ├── call.py
│   ├── call_result.py
│   ├── datatypes.py
│   ├── enums.py
│   └── schemas/         (JSON schema files)
└── v201/
    ├── __init__.py
    ├── call.py
    ├── call_result.py
    ├── datatypes.py
    ├── enums.py
    └── schemas/         (JSON schema files)
```

---

## Step 4 — Implement `ocpp/exceptions.py`

Implement all exception classes exactly as specified in
[03-design-system.md](03-design-system.md).

The hierarchy:
```python
class OCPPError(Exception):
    default_description = ""
    def __init__(self, description=None, details=None): ...

class NotImplementedError(OCPPError):
    code = "NotImplemented"
    default_description = "..."

# ... (all subclasses listed in 03-design-system.md)

class ValidationError(Exception): pass
class UnknownCallErrorCodeError(Exception): pass
```

**Fix from code review:** None needed here.

---

## Step 5 — Implement `ocpp/messages.py`

Implement in this order:

1. `MessageType` class with constants `Call=2`, `CallResult=3`, `CallError=4`.
2. `_DecimalEncoder(json.JSONEncoder)` — encode `decimal.Decimal` as `"%.1f"`.
   **Fix:** Remove the `obj.to_json()` fallback; let `TypeError` propagate.
3. `Call` dataclass (message_type_id=2) with `to_json()`, `create_call_result()`,
   `create_call_error()`.
4. `CallResult` dataclass (message_type_id=3) with `to_json()`.
5. `CallError` dataclass (message_type_id=4) with `to_json()`, `to_exception()`.
6. `unpack(msg)` — parse raw JSON into the correct class.
7. `pack(msg)` — call `msg.to_json()`.
8. `get_validator(message_type_id, action, ocpp_version, parse_float=float)` —
   load and cache `Draft4Validator`.
9. `ASYNC_VALIDATION = True` module variable.
10. `validate_payload(message, ocpp_version)` — async wrapper.
11. `_validate_payload(message, ocpp_version)` — synchronous implementation.

Schema path logic:
```python
schemas_dir = "v" + ocpp_version.replace(".", "")
schema_name = action
if message_type_id == MessageType.CallResult:
    schema_name += "Response"
elif message_type_id == MessageType.Call:
    if ocpp_version in ["2.0", "2.0.1", "2.1"]:
        schema_name += "Request"
```

---

## Step 6 — Implement `ocpp/routing.py`

1. Create a per-class handler registry (fix for code review issue #1).
   Instead of a global `routables` list, use a class decorator or
   metaclass to track decorated methods per class:

   ```python
   # Recommended approach: use class-level attribute
   def on(action, *, skip_schema_validation=False):
       def decorator(func):
           func._on_action = action
           func._skip_schema_validation = skip_schema_validation
           return func
       return decorator

   def after(action, inject_response=False):
       def decorator(func):
           func._after_action = action
           func._inject_response = inject_response
           return func
       return decorator

   def create_route_map(obj):
       routes = {}
       for name in dir(type(obj)):
           attr = getattr(obj, name, None)
           if attr is None:
               continue
           if hasattr(attr, '_on_action'):
               action = attr._on_action
               if action not in routes:
                   routes[action] = {}
               routes[action]['_on_action'] = attr
               routes[action]['_skip_schema_validation'] = \
                   getattr(attr, '_skip_schema_validation', False)
           if hasattr(attr, '_after_action'):
               action = attr._after_action
               if action not in routes:
                   routes[action] = {}
               routes[action]['_after_action'] = attr
               routes[action]['_inject_response'] = \
                   getattr(attr, '_inject_response', False)
       return routes
   ```

---

## Step 7 — Implement `ocpp/charge_point.py`

Implement in this order:

1. `extract_charge_point_id(path)` — URL path → charge point ID.
2. `camel_to_snake_case(data)` — recursive key conversion.
3. `snake_to_camel_case(data)` — recursive key conversion.
   **Fix (code review #2):** Use word-boundary checks, not plain `replace()`.
4. `_is_dataclass_instance(input)`.
5. `_is_optional_field(field)`.
6. `serialize_as_dict(dataclass)`.
7. `remove_nones(data)`.
8. `_raise_key_error(action, version)` — move imports to top of file.
9. `class ChargePoint` — full implementation as documented in
   [05-components.md](05-components.md).
   - **Fix (code review #4):** Make `_get_specific_response` iterative.
   - **Fix (code review #8):** Clean up truncated comment.

---

## Step 8 — Add OCPP 1.6 Schema Files

Copy all `.json` files from `ocpp/v16/schemas/` verbatim. These are the
canonical OCPP 1.6 JSON Schema files. They must be included in the package.

Total schemas to include:
- One `{Action}.json` per request type (no suffix for 1.6 requests)
- One `{Action}Response.json` per response type

Ensure `MANIFEST.in` or `pyproject.toml` includes them:
```toml
[tool.poetry]
packages = [{include = "ocpp"}]
include = ["ocpp/v16/schemas/*.json", "ocpp/v201/schemas/*.json"]
```

---

## Step 9 — Implement OCPP 1.6 Types

**`ocpp/v16/enums.py`**
Implement all `StrEnum` subclasses from [06-data-models.md](06-data-models.md):
`Action`, `AuthorizationStatus`, `AvailabilityStatus`, ..., `ValueFormat`.

**`ocpp/v16/datatypes.py`**
Implement all dataclasses: `IdTagInfo`, `AuthorizationData`,
`ChargingSchedulePeriod`, `ChargingSchedule`, `ChargingProfile`,
`KeyValue`, `SampledValue`, `MeterValue`, `CertificateHashData`,
`Firmware`, `LogParameters`.

**Fix (code review #5):** `SecurityEventNotification.tech_info` in
`ocpp/v16/call.py` must have `= None` default:
```python
tech_info: Optional[str] = None
```

**`ocpp/v16/call.py`**
Implement all request dataclasses from [06-data-models.md](06-data-models.md).

**`ocpp/v16/call_result.py`**
Implement all response dataclasses.

**`ocpp/v16/__init__.py`**
```python
from ocpp.charge_point import ChargePoint as cp
from ocpp.v16 import call, call_result

class ChargePoint(cp):
    _call = call
    _call_result = call_result
    _ocpp_version = "1.6"
```

---

## Step 10 — Add OCPP 2.0.1 Schema Files

Copy all `.json` files from `ocpp/v201/schemas/` verbatim.
Note: 2.0.1 schema filenames include `Request` / `Response` suffixes.

---

## Step 11 — Implement OCPP 2.0.1 Types

Follow the same pattern as Step 9 for `ocpp/v201/`:
- `enums.py` — all `StrEnum` subclasses
- `datatypes.py` — all dataclasses (many more than 1.6)
- `call.py` — all request dataclasses (each with `custom_data: Optional[Dict[str,Any]] = None`)
- `call_result.py` — all response dataclasses
- `__init__.py` — `ChargePoint` subclass with `_ocpp_version = "2.0.1"`

---

## Step 12 — Write Example Programs

Create `examples/v16/central_system.py` and `examples/v16/charge_point.py`
exactly as documented in [04-pages-and-screens.md](04-pages-and-screens.md).

**Fix (code review #10):** Replace `"The Mobility House"` with a generic
vendor name like `"VendorX"`.

**Fix (code review #7):** Add `max_size` to the WebSocket server:
```python
server = await websockets.serve(
    on_connect, "0.0.0.0", 9000,
    subprotocols=["ocpp1.6"],
    max_size=1_048_576,  # 1 MB
)
```

Create `examples/v201/` equivalents.

---

## Step 13 — Write Tests

Create `tests/conftest.py` with a mock `connection` fixture:
```python
from unittest.mock import AsyncMock
import pytest

@pytest.fixture
def connection():
    class Connection:
        pass
    conn = Connection()
    conn.send = AsyncMock()
    return conn
```

Key test files to create:
- `tests/test_messages.py` — `unpack`, `pack`, `validate_payload`, `Call`/`CallResult`/`CallError`
- `tests/test_routing.py` — `@on`, `@after`, `create_route_map`
- `tests/test_charge_point.py` — `camel_to_snake_case`, `snake_to_camel_case`, `remove_nones`, `serialize_as_dict`, handler routing, `call_unique_id`, `inject_response`
- `tests/test_exceptions.py` — exception hierarchy
- `tests/v16/test_v16_charge_point.py` — 1.6-specific handler tests
- `tests/v16/test_v16_charging_profiles.py` — charging profile serialisation
- `tests/v201/test_v201_charge_point.py` — 2.0.1 handler tests
- `tests/v201/test_v201_data_types.py` — datatype serialisation
- Configure `pytest-asyncio` in `pyproject.toml`:
  ```toml
  [tool.pytest.ini_options]
  asyncio_mode = "auto"
  ```

---

## Step 14 — Verify

```bash
pytest --cov=ocpp
```

Run the 1.6 example:
```bash
# Terminal 1
python examples/v16/central_system.py
# Terminal 2
python examples/v16/charge_point.py
```

Expected output in Terminal 1:
```
INFO:root:Server Started listening to new connections...
INFO:root:Charge point CP_1 connected
```

Expected output in Terminal 2:
```
Connected to central system.
```

---

## Step 15 — Package and Distribute

```bash
poetry build
pip install dist/ocpp-*.whl
```

Verify import:
```python
from ocpp.v16 import ChargePoint
from ocpp.v201 import ChargePoint as ChargePoint201
```

---

## Summary of All Fixes Applied During Rebuild

| Code Review # | Issue | Fix Applied |
|---------------|-------|------------|
| 1 | Global `routables` list | Per-class handler registry via `dir()` |
| 2 | Fragile `replace()` substitutions | Word-boundary-aware conversion |
| 3 | Inline imports in `_raise_key_error` | Top-level imports; separate v21 enum |
| 4 | Recursive `_get_specific_response` | Iterative `while True` loop |
| 5 | `tech_info` missing `= None` | Added `= None` default |
| 7 | No message size limit in examples | Added `max_size=1_048_576` |
| 8 | Truncated comment | Removed/rewritten |
| 9 | `_DecimalEncoder` fallback | Removed `to_json()` fallback |
| 10 | Hardcoded vendor name | Replaced with `"VendorX"` |
