# API Reference

All endpoints are on `http://localhost:5000`. No authentication.  
All request/response bodies are `application/json`.

---

## GET `/`

Returns the dashboard HTML page.

**Response:** `200 text/html` — renders `templates/dashboard.html`

---

## WebSocket `GET /ws/logs`

Persistent WebSocket connection. Server pushes JSON messages as MQTT log data arrives.

See `06-data-models.md` section 11 for message schemas.

**Keepalive:** Server sends `{"type":"ping"}` every 20 seconds of inactivity.

---

## GET `/api/status`

Returns current session status.

**Response `200`:**
```json
{
  "active": true,
  "pid": 12345,
  "uptime": "00:05:32"
}
```

| Field | Type | Notes |
|-------|------|-------|
| `active` | boolean | True if MQTTX subprocess is running |
| `pid` | integer \| null | Process ID, null when inactive |
| `uptime` | string | `"HH:MM:SS"` when active, `""` when inactive |

---

## POST `/api/start`

Starts an MQTTX subscriber session.

**Request body:**
```json
{
  "rms_url": "charger-iot.spinrms.com",
  "rms_port": 8883,
  "mac_address": "B42F03987C79",
  "serial_number": "DSPINAIRNAND001",
  "ca_path": "C:/path/to/rootca.pem",
  "cert_path": "C:/path/to/client.crt",
  "key_path": "C:/path/to/client.key",
  "log_file_path": "C:/path/to/log.txt"
}
```

All fields are required. Non-empty string validation is applied.

**Derived internally:** `client_id = SERIAL|MAC` (MAC uppercased, colons/dashes stripped)

**Subscribed topics:**
```
rms/ser/ac/<CLIENT_ID>/#
rms/dev/ac/<CLIENT_ID>/#
```

**Response `200`:**
```json
{ "ok": true, "pid": 12345 }
```

**Response `400`:**
```json
{ "error": "Session already active" }
{ "error": "Missing fields: rms_url, ca_path" }
```

**Response `500`:**
```json
{ "error": "mqttx not found. Install it: npm install -g mqttx" }
{ "error": "<exception message>" }
```

**Side effects:**
- Starts MQTTX subprocess
- Activates Windows sleep prevention (`SetThreadExecutionState` + `powercfg`)
- Broadcasts `{"type":"started", ...}` over WebSocket

---

## POST `/api/stop`

Stops the active session.

**Request body:** _(empty)_

**Response `200`:**
```json
{ "ok": true }
```

**Response `400`:**
```json
{ "error": "No active session" }
```

**Side effects:**
- Sets `_session_wanted = False` (prevents reconnect)
- Terminates MQTTX process (SIGTERM → wait 5s → SIGKILL)
- Restores Windows power settings
- Broadcasts `{"type":"stopped","code":0}` over WebSocket

---

## POST `/api/browse-file`

Opens a native Windows file-open dialog. Blocks until user selects or cancels (up to 120 s).

**Request body:**
```json
{
  "title": "Select CA Certificate",
  "filetypes": [["Text/Certificate files", "*.txt;*.pem;*.crt"], ["All", "*.*"]],
  "initial_dir": "C:/Users/username/Downloads"
}
```

**Response `200`:**
```json
{ "path": "C:/Users/username/Downloads/rootca.pem" }
{ "path": "" }
```

Empty string if user cancels.

---

## POST `/api/save-file`

Opens a native Windows save-as dialog.

**Request body:**
```json
{
  "title": "Save Log File",
  "default_name": "charger_log_20261103_142231.txt",
  "initial_dir": "C:/Users/username/Documents"
}
```

**Response `200`:**
```json
{ "path": "C:/Users/username/Documents/charger_log_20261103_142231.txt" }
{ "path": "" }
```

---

## GET `/api/field-map`

Returns all protocol field definitions, enum tables, section metadata.

**Response `200`:**
```json
{
  "fields": {
    "51.1.1": {
      "name": "L1 Phase Voltage",
      "unit": "V",
      "dtype": "auto",
      "enum": null,
      "min": 180.0,
      "max": 280.0,
      "confidence": "confirmed"
    }
  },
  "alarm1_bits": [[0, 0, "Mains Fail"], [0, 1, "Mains Low"]],
  "alarm2_bits": [[0, 0, "Mains R-Ph Fail"]],
  "message_types": {
    "status": { "label": "Live Charger Status", "category": "status", "dir": "dev", "color": "#4ADE80" }
  },
  "section_names": { "51.1": "System Status Parameters" },
  "fine_sections": { "51.4.2": "Connector 1 Data" },
  "section_order": { "System Status Parameters": 10 }
}
```

`alarm1_bits` and `alarm2_bits` format: `[byte_index, bit_index, "Alarm Name"]`

---

## GET `/api/profiles`

Returns all saved connection profiles.

**Response `200`:**
```json
{
  "ProfileName": {
    "rms_url": "charger-iot.spinrms.com",
    "rms_port": 8883,
    "mac_address": "B42F03987C79",
    "serial_number": "DSPINAIRNAND001",
    "ca_path": "C:/path/rootca.pem",
    "cert_path": "C:/path/client.crt",
    "key_path": "C:/path/client.key"
  }
}
```

---

## POST `/api/profiles`

Save a connection profile.

**Request body:**
```json
{
  "name": "My Charger Profile",
  "rms_url": "charger-iot.spinrms.com",
  "rms_port": 8883,
  "mac_address": "B42F03987C79",
  "serial_number": "DSPINAIRNAND001",
  "ca_path": "C:/path/rootca.pem",
  "cert_path": "C:/path/client.crt",
  "key_path": "C:/path/client.key"
}
```

**Response `200`:**
```json
{ "ok": true }
```

**Response `400`:**
```json
{ "error": "Profile name required" }
```

---

## DELETE `/api/profiles/<name>`

Delete a saved profile by name.

**Path param:** `name` — URL-encoded profile name

**Response `200`:**
```json
{ "ok": true }
```

---

## GET `/api/settings-config`

Returns per-parameter metadata overrides.

**Response `200`:** JSON object keyed by dot-notation parameter key (see `06-data-models.md` section 3).

---

## POST `/api/settings-config`

Save per-parameter metadata overrides.

**Request body:** Same format as GET response.

**Response `200`:**
```json
{ "ok": true }
```

**Response `500`:**
```json
{ "error": "..." }
```

---

## GET `/api/session-config`

Returns the active session's connection params (for use by frontend to construct publish topics).

**Response `200` (active):**
```json
{
  "client_id": "DSPINAIRNAND001|B42F03987C79",
  "serial": "DSPINAIRNAND001",
  "mac": "B42F03987C79",
  "charger_type": "ac",
  "rms_url": "charger-iot.spinrms.com",
  "rms_port": 8883,
  "ca_path": "C:/path/rootca.pem",
  "cert_path": "C:/path/client.crt",
  "key_path": "C:/path/client.key",
  "log_file_path": "C:/path/log.txt"
}
```

**Response `200` (inactive):**
```json
{ "active": false }
```

---

## POST `/api/mqtt/publish`

Publish a single MQTT message via a one-shot `mqttx pub` subprocess.

**Request body:**
```json
{
  "topic": "rms/ser/ac/DSPINAIRNAND001|B42F03987C79/ctrl.req",
  "payload": "{\"cmd\":\"reboot\"}"
}
```

Requires an active session (uses stored cert paths from `_session_config`).

**Response `200`:**
```json
{ "ok": true }
```

**Response `400`:**
```json
{ "error": "No active session — start a session first" }
{ "error": "topic required" }
```

**Response `500`:**
```json
{ "error": "mqttx pub failed" }
```

**Response `504`:**
```json
{ "error": "Publish timeout (10 s)" }
```

**Side effects:** Broadcasts `{"type":"published","topic":"...","ts":"..."}` over WebSocket.

---

## GET `/api/automation-config`

Returns current automation configuration (merged defaults + saved file).

**Response `200`:** See `06-data-models.md` section 2.

---

## POST `/api/automation-config`

Save automation configuration.

**Request body:** Same format as GET response.

**Response `200`:**
```json
{ "ok": true }
```

---

## POST `/api/automation/generate-report`

Opens save-file dialog and generates an Automation Validation PDF report.

**Request body:**
```json
{
  "default_filename": "Automation_Test_Report_Run1.pdf",
  "pdf_default_dir": "C:/Users/username/Downloads",
  "report_data": { /* Automation Report Data — see 06-data-models.md section 9 */ }
}
```

**Response `200` (generated):**
```json
{ "ok": true, "path": "C:/Users/username/Downloads/report.pdf" }
```

**Response `200` (cancelled):**
```json
{ "cancelled": true }
```

**Response `500`:**
```json
{ "error": "reportlab not installed: ... Run: pip install reportlab>=4.0" }
{ "error": "..." }
```

---

## POST `/api/firmware-brownout/generate-report`

Generates a Firmware Brownout PDF report.

**Request body:**
```json
{
  "default_filename": "Firmware_Brownout_Report.pdf",
  "auto_save": false,
  "report_data": { /* Firmware Brownout Report Data — see 06-data-models.md section 10 */ }
}
```

If `auto_save` is `true`, saves directly to `~/Downloads/` without a dialog.

**Response `200` (generated):**
```json
{ "ok": true, "path": "C:/Users/username/Downloads/Firmware_Brownout_Report.pdf" }
```

**Response `200` (cancelled):**
```json
{ "cancelled": true }
```

**Response `500`:**
```json
{ "error": "reportlab not installed: ..." }
```
