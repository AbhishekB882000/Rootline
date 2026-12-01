# Entry Points and Example Programs

This is a library, not an application, so there are no "pages" or "screens".
This file documents the **runnable example programs** that ship with the library
and serve as the primary integration reference.

---

## Example: OCPP 1.6 Central System

**File:** `examples/v16/central_system.py`

**Purpose:** A minimal WebSocket server acting as a CSMS that accepts
BootNotification requests from charge points.

**Run:**
```bash
python examples/v16/central_system.py
```

**Listens on:** `0.0.0.0:9000`, subprotocol `ocpp1.6`

**Behaviour:**
1. Starts a `websockets` server on port 9000.
2. For each incoming connection, checks that the client has negotiated the
   `ocpp1.6` subprotocol — closes the connection if not.
3. Extracts the charge point ID from the URL path
   (e.g. `ws://host:9000/CP_1` → `CP_1`).
4. Creates a `ChargePoint("CP_1", websocket)` instance and calls `cp.start()`.
5. Handles `BootNotification` with an `Accepted` response and 10-second
   heartbeat interval.

**Key class:**
```python
class ChargePoint(cp):
    @on(Action.boot_notification)
    def on_boot_notification(
        self,
        charge_point_vendor: str,
        charge_point_model: str,
        **kwargs,
    ):
        return call_result.BootNotification(
            current_time=datetime.now(timezone.utc).isoformat(),
            interval=10,
            status=RegistrationStatus.accepted,
        )
```

**Console output:**
```
INFO:websockets.server:server listening on 0.0.0.0:9000
INFO:root:Server Started listening to new connections...
INFO:root:Protocols Matched: ocpp1.6
INFO:root:Charge point CP_1 connected
```

---

## Example: OCPP 1.6 Charge Point

**File:** `examples/v16/charge_point.py`

**Purpose:** A minimal WebSocket client simulating a charge point that
connects to the CSMS and sends a BootNotification.

**Run:**
```bash
python examples/v16/charge_point.py
```

**Connects to:** `ws://localhost:9000/CP_1`, subprotocol `ocpp1.6`

**Behaviour:**
1. Opens a WebSocket connection to the CSMS.
2. Creates `ChargePoint("CP_1", ws)`.
3. Runs `cp.start()` (listener loop) and `cp.send_boot_notification()` concurrently.
4. Sends `BootNotification(charge_point_model="Optimus", charge_point_vendor="The Mobility House")`.
5. Prints `"Connected to central system."` if response status is `Accepted`.

---

## Example: OCPP 2.0.1 Central System

**File:** `examples/v201/central_system.py`

**Purpose:** CSMS that handles `BootNotification` and `Heartbeat` for OCPP 2.0.1.

**Run:**
```bash
python examples/v201/central_system.py
```

**Listens on:** `0.0.0.0:9000`, subprotocol `ocpp2.0.1`

**Handled actions:**
- `BootNotification` → returns `Accepted`, 10-second interval
- `Heartbeat` → prints `"Got a Heartbeat!"`, returns current UTC time

---

## Example: OCPP 2.0.1 Charge Point

**File:** `examples/v201/charge_point.py`

**Purpose:** Charge point client for OCPP 2.0.1 that boots and sends heartbeats.

**Run:**
```bash
python examples/v201/charge_point.py
```

**Connects to:** `ws://localhost:9000/CP_1`, subprotocol `ocpp2.0.1`

**Behaviour:**
1. Sends `BootNotification(charging_station={"model": "Wallbox XYZ", "vendor_name": "anewone"}, reason="PowerUp")`.
2. If `Accepted`, starts a heartbeat loop with the interval from the response.

---

## Example: OCPP 2.1 Central System

**File:** `examples/v21/central_system.py`

Structure and behaviour identical to the 2.0.1 example, using
`ocpp.experimental.v21` and subprotocol `ocpp2.1`.

---

## Example: OCPP 2.1 Charge Point

**File:** `examples/v21/charge_point.py`

Structure and behaviour identical to the 2.0.1 charge point example,
using `ocpp.experimental.v21`.

---

## Makefile Targets

The `Makefile` provides common developer tasks:

| Target | Command | Purpose |
|--------|---------|---------|
| `install` | `poetry install` | Install all dependencies |
| `test` | `pytest` | Run the full test suite |
| `lint` | `flake8 ocpp tests` | Run linter |
| `format` | `black . && isort .` | Auto-format code |
| `coverage` | `pytest --cov=ocpp` | Run tests with coverage |
| `docs` | `sphinx-build docs/source docs/_build` | Build HTML docs |
