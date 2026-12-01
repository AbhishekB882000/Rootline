# Business Logic

## 1. Session Lifecycle

### Start

1. Validate all 8 required fields (non-empty string check).
2. Normalize MAC: uppercase, strip `:`, `-`, `.` → 12-char hex string.
3. Derive `client_id = SERIAL|MAC`.
4. Create log directory if it doesn't exist.
5. Store session config in `_session_config`.
6. Spawn `mqttx sub` subprocess with TLS client certificates.
7. Set `_session_wanted = True`.
8. Activate Windows sleep prevention (two-layer: `SetThreadExecutionState` + `powercfg`).
9. Start daemon thread to stream stdout → WebSocket broadcast.

### Stop

1. Set `_session_wanted = False` — prevents reconnect watchdog from restarting.
2. Restore Windows power settings.
3. SIGTERM the MQTTX process; wait 5s; SIGKILL if still running.
4. Clear `_session_config`.
5. Broadcast `stopped` event.

### Auto-Reconnect (Watchdog)

When the MQTTX process exits unexpectedly (non-zero code, or zero if session is wanted):
1. Broadcast `reconnecting` message with countdown.
2. Wait `_RECONNECT_DELAY` (8 seconds).
3. If `_session_wanted` is still True, spawn a new MQTTX subscriber.
4. Broadcast `reconnected` message.
5. If spawn fails, broadcast error and clear `_process`.

If `_session_wanted` is False (user clicked Stop), do **not** restart.

---

## 2. MQTTX Command Construction

**Subscribe command (Windows):**
```
mqttx sub -l mqtts -h <rms_url> -p <rms_port>
  -t "rms/ser/ac/<CLIENT_ID>/#"
  -t "rms/dev/ac/<CLIENT_ID>/#"
  --ca "<ca_path>" --cert "<cert_path>" --key "<key_path>"
  --file-write "<log_file_path>"
```

**Publish command (Windows):**
```
mqttx pub -l mqtts -h <rms_url> -p <rms_port>
  -t "<topic>" -m "<payload>"
  --ca "<ca_path>" --cert "<cert_path>" --key "<key_path>"
```

On Windows: uses `shell=True` with `CREATE_NO_WINDOW` flag. Paths with spaces are double-quoted.

On non-Windows: uses list form without shell.

---

## 3. Field Map Loading (Startup)

On server startup, `_field_map` is built by merging two sources:

1. **Excel file** (`RMS_Packet.xlsx`): searched in `./` then `../`. Reads three sheets:
   - `Status(Param)`: key from col 10, name from col 3, unit from col 11
   - `System_info`: key from col 14, name from col 4, unit from col 15
   - `Settings`: key from col 14, name from col 6, unit from col 15
   - Keys must match pattern `^\d+\.\d+` (e.g. `51.1.1`)

2. **Protocol code** (`decoder/field_map.py`): `FIELD_MAP` dict — these entries **override** Excel entries for the same key.

If Excel is absent, only protocol entries are used.

---

## 4. Packet Decoding

### Flattening

Nested JSON is recursively flattened to dot-notation:
```json
{"51": {"1": {"1": 230}}}  →  {"51.1.1": 230}
{"51.1": {"51.1.1": 230}}  →  {"51.1.1": 230}  (Style B — child key embeds parent prefix)
```

Arrays are indexed: `{"0": val}` → `"prefix.0"`.

### Sorting

Keys are sorted numerically per segment: `51.1.10` sorts after `51.1.9`.

### Section Assignment

Priority: depth-4 prefix → depth-3 → depth-2 (checked in `FINE_SECTIONS`, then `SECTION_NAMES`).

### Value Formatting

1. **Enum**: if field has `enum` dict, look up `int(raw_value)` → label string.
2. **Duration**: keys `51.4.2.7.6` and `51.4.3.7.6` (session time) → `HH:MM:SS (N s)` format.
3. **Numeric**: strip trailing zeros to 4 decimal places. Integer values shown without decimal.
4. **String**: shown as-is (preserves ICCID, MAC, timestamps).

### Range Check

- `ok`: within range (or no range defined)
- `warn`: within 5% margin of range boundary
- `oor`: outside min/max range
- Enums are never range-checked.

### Envelope Metadata

These keys are extracted separately into `meta` rather than decoded as fields:
`timestamp`, `time`, `SN`, `MAC`, `proto_ver`, `product_type`, `req_max_keys`, `set_max_keys`

### Cross-Checks

If topic serial ≠ payload `SN`, or topic MAC ≠ payload `MAC` → warning added.

---

## 5. Parameter Validation (`decoder/validators.py`)

Applied after decode to produce a list of issues:

| Check | Condition | Severity |
|-------|-----------|---------|
| Timestamp format | ISO 8601 (`^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}`) | warn |
| SIM ICCID format | 18-20 digit string | warn |
| IMEI format | 15 digit string | warn |
| MAC address format | 12 hex chars (with or without `:`, `-`) | warn |
| Phase voltages | L1/L2/L3 outside 180–280 V | warn |
| Connector fault | Status code `5` = FAULT | error |
| Out-of-range fields | Any field with `status == "oor"` | warn (summary) |

---

## 6. Config Change Workflow

When editing settings in the decoder panel:

1. User loads a `cfg.conf` packet into the Settings tab.
2. User edits values in the edit table — modified rows marked amber.
3. User clicks **Send Changes**.
4. Frontend publishes `set.req` message with changed key/value pairs.
5. Progress bar shows: `cfg.req → cfg.conf → set.req → set.conf`
6. Frontend waits for `set.conf` response from charger.
7. On receipt, progress bar completes. On timeout, progress step shows error.

---

## 7. Automation — Connection Verification

State machine steps:

| Step | Action | Success Condition | Timeout |
|------|--------|-------------------|---------|
| 1. Wait Online | Monitor for `auth.req` from device | `auth.req` or `boot.req` received | `online_timeout_sec` (default 65s) |
| 2. Send Reboot | Publish `ctrl.req` with reboot command | Message published | immediate |
| 3. Wait CTRL.CONF | Monitor for `ctrl.conf` | `ctrl.conf` received | `ctrl_conf_timeout_sec` (default 30s) |
| 4. Wait AUTH | Monitor for `auth.req` | `auth.req` received | `auth_timeout_sec` (default 180s) |
| 5. Wait SYSINFO | Monitor for `sysinfo.conf` | `sysinfo.conf` received | `sysinfo_timeout_sec` (default 180s) |
| 6. Wait SETTINGS | Monitor for `cfg.conf` | `cfg.conf` received | `settings_timeout_sec` (default 180s) |
| 7. Collect STATUS | Monitor for `status` packets | N packets with correct intervals | `status_timeout_sec` per packet |

**PASS criteria:**
All of: online ✓ + rebootSent ✓ + auth ✓ + sysinfo ✓ + settings ✓ + fiveStatus ✓

**Status Interval Check:**
Interval between consecutive status packets must be within `±tolerance_pct%` of `expected_sec`.

**Multi-run:** If `test_run_count > 1`, the full sequence repeats. Each run is recorded separately.

**Offline Dialog:** If charger doesn't come online within timeout, shows countdown dialog. User can extend the wait or abort.

---

## 8. Automation — Firmware Brownout

Validates that the charger correctly installs each firmware in sequence across N cycles.

**Sequence rotation:** If the charger's current firmware version matches one of the firmware list entries, the sequence is rotated to start from the next entry (avoids flashing the already-installed version first).

**Per-cycle flow:**
1. For each firmware URL in the (rotated) list:
   a. Send OTA update request.
   b. Wait for `fw.ok` confirmation.
   c. Wait for charger to come back online (AUTH/BOOT received).
   d. Read firmware version from `sysinfo.conf` (field `53.1.2`).
   e. Compare actual version to expected version.
   f. Record PASS / FAIL / retry.
2. If any step fails up to N retries, record FAIL for that entry.
3. Continue to next firmware URL.

**Overall result:** PASS if all verifications pass; FAIL if any fail; STOPPED if user cancels.

---

## 9. Remote Commands — MQTT Payloads

All commands are published to `rms/ser/ac/<CLIENT_ID>/<msg_type>`.

| Command | Topic suffix | Payload example |
|---------|-------------|-----------------|
| Remote Start | `ctrl.req` | `{"cmd":"start","connector":1}` |
| Remote Stop | `ctrl.req` | `{"cmd":"stop","transactionId":"..."}` |
| Unlock Connector | `ctrl.req` | `{"cmd":"unlock","connector":1}` |
| Soft Reset | `ctrl.req` | `{"cmd":"reset","type":"soft"}` |
| Hard Reset | `ctrl.req` | `{"cmd":"reset","type":"hard"}` |
| Availability Change | `ctrl.req` | `{"cmd":"availability","connector":1,"type":"Operative"}` |
| Trigger Status | `trig.stat` | `{}` |
| Trigger SysInfo | `sysinfo.req` | `{}` |
| Request Settings | `cfg.req` | `{}` |
| Factory Reset | `set.req` | `{"52.1.1.1":1}` |

Note: Open question — exact payload schemas are inferred from naming conventions; official protocol spec payload formats are not available in source files.

---

## 10. Sleep Prevention (Windows only)

**Layer 1 — `SetThreadExecutionState`:**
- Prevents Windows idle sleep and display-off while session is active
- Flags: `ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED`
- Restored on session stop or process exit

**Layer 2 — `powercfg`:**
- Saves current `STANDBYIDLE` (AC+DC) and `LIDACTION` (AC+DC) values
- Sets both to `0x00000000` (never sleep / do nothing on lid close)
- Restores on session stop (fallback: 30 min AC standby, 5 min DC)
- Ensures the machine stays awake during overnight automation runs even when lid is closed

---

## 11. PDF Report Generation

**Automation Report sections:**
1. Cover page — charger identity, overall PASS/FAIL verdict badge
2. Test Summary — 8-row check table with PASS/FAIL cells
3. Automation Timeline — timestamp, state, event, elapsed time
4. MQTT Packet Log — direction, topic, payload (truncated to 200 chars)
5. Decoded Packets — AUTH / SYSINFO / SETTINGS / first STATUS
6. Status Interval Analysis — per-interval pass/fail, statistics table
7. Failure Summary — only if any failures
8. Final Verdict — large PASS/FAIL text, reason

**Firmware Brownout Report sections:**
1. Cover / Automation Summary — statistics cards, meta table
2. Firmware Sequence — URL list with exec order
3. Firmware Verification History — per-verification table
4. Complete Event Timeline
5. Final Verdict — execution summary table

**Brand colors in PDF:** `#00BFA6` (teal), `#4ADE80` (green), `#059669` (success), `#DC2626` (error)

---

## 12. User Roles and Permissions

There is no authentication or user management. All users who can reach `http://localhost:5000` have full access to all features.

This is an engineering desktop tool, not a multi-user web application.
