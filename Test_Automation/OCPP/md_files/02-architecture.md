# Architecture

## Folder Structure

```
ocpp-master/
├── pyproject.toml              # build & dependency config
├── poetry.lock                 # pinned dependency tree
├── Makefile                    # dev convenience targets
├── README.rst                  # project description
├── CHANGELOG.md                # version history
├── LICENSE                     # MIT
├── SECURITY.md                 # vulnerability reporting policy
├── CONTRIBUTING.md             # contribution guide
├── CODE_OF_CONDUCT.md          # community conduct policy
├── MANIFEST.in                 # files included in sdist
├── .flake8                     # linter config
├── .readthedocs.yaml           # ReadTheDocs build config
│
├── ocpp/                       # ← the installable Python package
│   ├── __init__.py             # empty (package marker)
│   ├── py.typed                # PEP 561 marker (typed package)
│   ├── charge_point.py         # ChargePoint base class + helpers
│   ├── messages.py             # Call/CallResult/CallError + validation
│   ├── routing.py              # @on / @after decorators + route_map
│   ├── exceptions.py           # OCPPError hierarchy
│   │
│   ├── v16/                    # OCPP 1.6 specifics
│   │   ├── __init__.py         # exports ChargePoint(cp) subclass
│   │   ├── call.py             # request dataclasses (CS→CP and CP→CS)
│   │   ├── call_result.py      # response dataclasses
│   │   ├── datatypes.py        # shared complex types
│   │   ├── enums.py            # all OCPP 1.6 enums
│   │   └── schemas/            # JSON Schema Draft-4 files (*.json)
│   │
│   ├── v201/                   # OCPP 2.0.1 specifics
│   │   ├── __init__.py         # exports ChargePoint(cp) subclass
│   │   ├── call.py
│   │   ├── call_result.py
│   │   ├── datatypes.py
│   │   ├── enums.py
│   │   └── schemas/
│   │
│   └── experimental/
│       └── v21/
│           ├── README.rst      # marks module as experimental
│           ├── call.py
│           ├── call_result.py
│           ├── datatypes.py
│           ├── enums.py
│           └── schemas/
│
├── examples/
│   ├── v16/
│   │   ├── central_system.py   # WebSocket server (CSMS role)
│   │   └── charge_point.py     # WebSocket client (CP role)
│   ├── v201/
│   │   ├── central_system.py
│   │   └── charge_point.py
│   └── v21/
│       ├── central_system.py
│       └── charge_point.py
│
├── tests/
│   ├── conftest.py             # shared fixtures (mock connection)
│   ├── test_charge_point.py    # core CP logic tests
│   ├── test_charge_point_connection.py
│   ├── test_exceptions.py
│   ├── test_messages.py
│   ├── test_routing.py
│   ├── v16/
│   │   ├── conftest.py
│   │   ├── test_v16_charge_point.py
│   │   ├── test_v16_charging_profiles.py
│   │   └── test_v16_enums.py
│   └── v201/
│       ├── conftest.py
│       ├── test_v201_charge_point.py
│       ├── test_v201_data_types.py
│       └── test_v201_enums.py
│
├── docs/
│   ├── source/                 # Sphinx documentation source
│   ├── v16/                    # OCA-published OCPP 1.6 PDFs
│   └── v201/                   # OCA-published OCPP 2.0.1 PDFs
│
└── scripts/                    # maintenance scripts
```

## Data Flow

### Inbound Message (Charge Point → Central System)

```
WebSocket frame (raw JSON string)
        │
        ▼
  ChargePoint.start()          ← asyncio loop, calls recv() on connection
        │
        ▼
  ChargePoint.route_message()  ← dispatch based on MessageTypeId
        │
        ├─ MessageType.Call (2) ──► ChargePoint._handle_call(msg)
        │                               │
        │                    validate_payload(msg, ocpp_version)   [JSON Schema]
        │                               │
        │                    camel_to_snake_case(msg.payload)
        │                               │
        │                    route_map[msg.action]["_on_action"](**snake_payload)
        │                               │
        │                    serialize_as_dict(response) → remove_nones() → snake_to_camel_case()
        │                               │
        │                    validate_payload(response, ocpp_version)
        │                               │
        │                    _send(response.to_json())
        │                               │
        │                    route_map[msg.action]["_after_action"](**snake_payload)  [optional]
        │
        └─ MessageType.CallResult (3) or CallError (4)
                ──► _response_queue.put_nowait(msg)  ← unblocks waiting call()
```

### Outbound Message (Central System → Charge Point)

```
Application code calls:
  await cp.call(call.BootNotification(...))
        │
        ▼
  serialize_as_dict(payload) → remove_nones() → snake_to_camel_case()
        │
        ▼
  Call(unique_id, action, camel_payload)
        │
        ▼
  validate_payload(call, ocpp_version)     [JSON Schema]
        │
        ▼
  async with _call_lock:
      _send(call.to_json())
      response = await _get_specific_response(unique_id, timeout)
        │
        ▼
  validate_payload(response, ocpp_version)
        │
        ▼
  camel_to_snake_case(response.payload)
        │
        ▼
  _call_result.<ActionName>(**snake_payload)   ← typed response dataclass
```

## Module Dependency Diagram

```mermaid
graph TD
    APP["Application / User Code"]
    CP["ocpp.charge_point\nChargePoint"]
    MSG["ocpp.messages\nCall / CallResult / CallError\nvalidate_payload / unpack"]
    ROUTE["ocpp.routing\n@on / @after / create_route_map"]
    EXC["ocpp.exceptions\nOCPPError hierarchy"]
    V16["ocpp.v16\n__init__ / call / call_result\nenums / datatypes / schemas"]
    V201["ocpp.v201\n__init__ / call / call_result\nenums / datatypes / schemas"]
    V21["ocpp.experimental.v21\n(same structure as v201)"]
    JS["jsonschema\nDraft4Validator"]

    APP -->|subclass| V16
    APP -->|subclass| V201
    V16 --> CP
    V201 --> CP
    CP --> MSG
    CP --> ROUTE
    CP --> EXC
    MSG --> JS
    MSG --> EXC
```

## State Management

This is a **stateless library** — it holds no persistent state between connections.

The only in-flight state per `ChargePoint` instance is:

| Attribute | Type | Purpose |
|-----------|------|---------|
| `id` | `str` | Charge point identifier |
| `_connection` | connection object | WebSocket handle |
| `route_map` | `dict` | `action → {_on_action, _after_action, _skip_schema_validation}` |
| `_call_lock` | `asyncio.Lock` | Enforces one outbound CALL at a time |
| `_response_queue` | `asyncio.Queue` | Passes CallResult/CallError back to `call()` |
| `_unique_id_generator` | callable | UUID generator (injectable for testing) |
| `_response_timeout` | `int` | Seconds before TimeoutError |
| `logger` | `logging.Logger` | Logger instance |

## How Versions Are Wired

Each OCPP version exposes a thin `ChargePoint` subclass in its `__init__.py`:

```python
# ocpp/v16/__init__.py
from ocpp.charge_point import ChargePoint as cp
from ocpp.v16 import call, call_result

class ChargePoint(cp):
    _call = call
    _call_result = call_result
    _ocpp_version = "1.6"
```

`_ocpp_version` is used to select the correct JSON Schema directory.
`_call` / `_call_result` are used to look up the correct response dataclass by name.
