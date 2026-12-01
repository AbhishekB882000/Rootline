# Data Models

## 1. Connection Profile (`profiles.json`)

Key: profile name (string). Value: connection params object.

```json
{
  "ProfileName": {
    "rms_url": "charger-iot.spinrms.com",
    "rms_port": 8883,
    "mac_address": "B42F03987C79",
    "serial_number": "DSPINAIRNAND001",
    "ca_path": "C:/path/to/mqtts_rootca_cert.txt",
    "cert_path": "C:/path/to/mqtts_client_cert.txt",
    "key_path": "C:/path/to/mqtts_client_key.txt"
  }
}
```

Note: `log_file_path` is intentionally not saved in profiles (chosen fresh each session).

---

## 2. Automation Config (`automation_config.json`)

```json
{
  "online_timeout_sec": 65,
  "ctrl_conf_timeout_sec": 30,
  "auth_timeout_sec": 180,
  "sysinfo_timeout_sec": 180,
  "settings_timeout_sec": 180,
  "status_timeout_sec": 60,
  "status_packet_count": 3,
  "status_interval_expected_sec": 60,
  "status_interval_tolerance_pct": 10,
  "test_run_count": 20,
  "pdf_default_dir": ""
}
```

**Defaults** (used when file is absent):
```json
{
  "online_timeout_sec": 60,
  "ctrl_conf_timeout_sec": 30,
  "auth_timeout_sec": 60,
  "sysinfo_timeout_sec": 60,
  "settings_timeout_sec": 60,
  "status_timeout_sec": 60,
  "status_packet_count": 5,
  "status_interval_expected_sec": 10,
  "status_interval_tolerance_pct": 20,
  "test_run_count": 1,
  "pdf_default_dir": ""
}
```

---

## 3. Settings Config (`settings_config.json`)

Key: dot-notation parameter key. Value: metadata override object.

```json
{
  "51.1.1": {
    "displayName": "",
    "description": "",
    "unit": "V",
    "min": null,
    "max": null,
    "defaultValue": "",
    "dataType": "",
    "category": "",
    "readOnly": false
  }
}
```

**Fields:**
| Field | Type | Purpose |
|-------|------|---------|
| `displayName` | string | Override the auto-detected parameter name |
| `description` | string | Free-text description |
| `unit` | string | Engineering unit override |
| `min` | number \| null | Minimum acceptable value |
| `max` | number \| null | Maximum acceptable value |
| `defaultValue` | string | Default value hint |
| `dataType` | string | `"str"` \| `"float"` \| `"int"` \| `""` (auto) |
| `category` | string | Free-text category tag |
| `readOnly` | boolean | Prevents edit in config editor |

---

## 4. Field Definition (in-memory)

Each entry in `_field_map` (and in `FIELD_MAP`):

```python
{
    "name": "L1 Phase Voltage",
    "unit": "V",
    "dtype": "auto",
    "enum": None,          # or dict {int: str} for enum fields
    "min": 180.0,
    "max": 280.0,
    "confidence": "confirmed"   # "confirmed" | "inferred" | "excel" | "unknown"
}
```

---

## 5. Decoded Field Record (runtime, not persisted)

Produced by `decoder/packet_decoder.py:decode_field()`:

```python
{
    "key": "51.1.1",
    "name": "L1 Phase Voltage",
    "value": 230,
    "displayed": "230",
    "unit": "V",
    "is_enum": False,
    "status": "ok",       # "ok" | "warn" | "oor"
    "min": 180.0,
    "max": 280.0,
    "confidence": "confirmed",
    "section": "System Status Parameters"
}
```

---

## 6. Decoded Packet (runtime, not persisted)

Produced by `decoder/packet_decoder.py:decode_packet()`:

```python
{
    "topic": "rms/dev/ac/SERIAL|MAC/status",
    "topic_info": {
        "source": "dev",
        "charger_type": "ac",
        "serial": "DSPINAIRNAND001",
        "mac": "B42F03987C79",
        "msg_type": "status",
        "direction": "Device → RMS Server",
        "label": "Live Charger Status",
        "category": "status",
        "color": "#4ADE80",
        "known": True
    },
    "meta": {
        "SN": "DSPINAIRNAND001",
        "MAC": "B42F03987C79",
        "timestamp": "2026-11-03T14:22:31Z",
        "proto_ver": 1,
        "product_type": 100
    },
    "fields": [ /* list of Decoded Field Records */ ],
    "sections": {
        "System Status Parameters": [ /* field records */ ],
        "Communication Parameters": [ /* field records */ ]
    },
    "warnings": [],
    "errors": [],
    "validation": {
        "packet_type": "status",
        "total_raw": 45,
        "flattened": 45,
        "decoded": 45,
        "rendered": 45,
        "mapped": 40,
        "unknown": 5,
        "unknown_keys": ["51.1.16", "51.1.17"],
        "duplicates": 0,
        "duplicate_keys": [],
        "missing": 0,
        "missing_keys": [],
        "render_errors": 0,
        "lossless": True,
        "fully_mapped": False
    }
}
```

---

## 7. MQTT Topic Structure

```
rms/<source>/<charger_type>/<serial>|<mac>/<msg_type>

Example:
  rms/dev/ac/DSPINAIRNAND001|B42F03987C79/status
  rms/ser/ac/DSPINAIRNAND001|B42F03987C79/trig.stat
```

| Segment | Values | Meaning |
|---------|--------|---------|
| `source` | `dev` | Device → RMS Server |
| `source` | `ser` | RMS Server → Device |
| `charger_type` | `ac` | AC charger |
| `serial` | string | Charger serial number |
| `mac` | 12-hex string | MAC address (no separators) |
| `msg_type` | see MESSAGE_TYPES | Message type |

**Client ID format:** `SERIAL|MAC` (e.g. `DSPINAIRNAND001|B42F03987C79`)

**Subscribed topics per session:**
```
rms/ser/ac/<CLIENT_ID>/#
rms/dev/ac/<CLIENT_ID>/#
```

---

## 8. MESSAGE_TYPES Registry

Each entry:
```python
{
    "label": "Live Charger Status",
    "category": "status",    # drives decoder tab selection
    "dir": "dev",            # "dev" or "ser"
    "color": "#4ADE80"       # hex color for badge
}
```

**All known message types:**

| msg_type | Label | Category | Dir | Color |
|----------|-------|----------|-----|-------|
| `auth.req` | Authentication Request | auth | dev | `#4C92F2` |
| `auth.ok` | Authentication Accepted | auth | ser | `#4C92F2` |
| `sysinfo.req` | System Info Request | sysinfo | ser | `#CE93D8` |
| `trig.stat` | Status Trigger | status | ser | `#4ADE80` |
| `sysinfo.conf` | System Information | sysinfo | dev | `#CE93D8` |
| `cfg.conf` | Configuration Report | settings | dev | `#F4A623` |
| `status` | Live Charger Status | status | dev | `#4ADE80` |
| `heartbeat` | Heartbeat | health | dev | `#00BFA6` |
| `heartbeat.ok` | Heartbeat Ack | health | ser | `#00BFA6` |
| `boot.req` | Boot Request | auth | dev | `#4C92F2` |
| `boot.ok` | Boot Accepted | auth | ser | `#4C92F2` |
| `config.req` | Configuration Request | settings | dev | `#F4A623` |
| `config.ok` | Configuration Accepted | settings | ser | `#F4A623` |
| `fw.req` | Firmware Update Request | fwupdate | dev | `#E5484D` |
| `fw.ok` | Firmware Update Accepted | fwupdate | ser | `#E5484D` |
| `meter.req` | Meter Data | status | dev | `#4ADE80` |
| `event` | Event Notification | event | dev | `#F4A623` |
| `set.req` | Set Config Request | set_req | ser | `#F97316` |
| `set.conf` | Set Config Response | set_conf | dev | `#F97316` |
| `cfg.req` | Config Read Request | cfg_req | ser | `#F4A623` |
| `ctrl.req` | Remote Control Request | ctrl | ser | `#7C3AED` |
| `ctrl.conf` | Remote Control Confirmation | ctrl | dev | `#7C3AED` |

---

## 9. Automation Report Data (`report_data` in POST body)

```json
{
  "charger_id": "EXICOM-001",
  "serial": "DSPINAIRNAND001",
  "mac": "B42F03987C79",
  "fw_version": "1.2.3",
  "sw_version": "4.5.6",
  "test_date": "2026-11-03",
  "test_time": "14:22:31",
  "run_number": 1,
  "total_runs": 20,
  "rms_version": "1.0",
  "start_ts": "2026-11-03T14:22:31Z",
  "status_packet_count_target": 3,
  "status_interval_expected_sec": 60,
  "status_interval_tolerance_pct": 10,
  "results": {
    "online": true,
    "rebootSent": true,
    "ctrlConf": true,
    "auth": true,
    "sysinfo": true,
    "settings": true,
    "status": true,
    "fiveStatus": true
  },
  "timeline": [
    { "ts": "2026-11-03T14:22:31Z", "state": "WAIT_ONLINE", "event": "Session started", "cls": "" }
  ],
  "mqtt_log": [
    { "ts": "2026-11-03T14:22:35Z", "direction": "Device → RMS Server", "topic": "rms/dev/ac/.../auth.req", "payload": "{...}" }
  ],
  "packets": {
    "auth":     { "ts": "2026-11-03T14:22:35Z", "flat": { "SN": "DSPINAIRNAND001", "MAC": "B42F03987C79" } },
    "sysinfo":  { "ts": "2026-11-03T14:22:36Z", "flat": { "53.1.1": "DSPINAIRNAND001", "53.1.2": "1.2.3" } },
    "settings": { "ts": "2026-11-03T14:22:37Z", "flat": { "52.1.2": 1, "52.2.2.6": 32 } }
  },
  "status_packets": [
    { "ts": "2026-11-03T14:22:38Z", "flat": { "51.1.1": 230, "51.1.5": 16 }, "interval_ms": null },
    { "ts": "2026-11-03T14:23:38Z", "flat": { "51.1.1": 231, "51.1.5": 16 }, "interval_ms": 60000 }
  ],
  "failures": [],
  "field_map": { /* field definitions keyed by dot-notation key */ }
}
```

---

## 10. Firmware Brownout Report Data

```json
{
  "automation_name": "Firmware Brownout",
  "overall_result": "PASS",
  "start_time": "2026-11-03T10:00:00Z",
  "end_time": "2026-11-03T10:45:00Z",
  "duration_sec": 2700,
  "cycle_count": 3,
  "firmware_list": [
    { "url": "https://example.com/firmware_v1.2.bin", "expectedVersion": "1.2.0" },
    { "url": "https://example.com/firmware_v1.3.bin", "expectedVersion": "1.3.0" }
  ],
  "initial_version": "1.1.0",
  "start_fw_idx": 1,
  "history": [
    {
      "cycle": 1,
      "fwIdx": 0,
      "url": "https://example.com/firmware_v1.2.bin",
      "expected": "1.2.0",
      "actual": "1.2.0",
      "result": "PASS",
      "retries": 0,
      "ts": "2026-11-03T10:05:00Z"
    }
  ],
  "events": [
    { "ts": "2026-11-03T10:00:00Z", "type": "linfo", "msg": "Starting firmware brownout test" }
  ]
}
```

**Event `type` values:** `"linfo"` | `"lsuccess"` | `"lwarn"` | `"lerror"`

---

## 11. WebSocket Message Schemas

```json
{ "type": "log",          "line": "...",  "ts": "HH:MM:SS.mmm" }
{ "type": "error",        "line": "...",  "ts": "HH:MM:SS.mmm" }
{ "type": "started",      "pid": 1234,   "cmd": "mqttx sub …", "ts": "HH:MM:SS" }
{ "type": "stopped",      "code": 0 }
{ "type": "reconnecting", "msg": "...",  "ts": "HH:MM:SS" }
{ "type": "reconnected",  "msg": "...",  "ts": "HH:MM:SS" }
{ "type": "published",    "topic": "...", "ts": "HH:MM:SS" }
{ "type": "ping" }
```

---

## 12. Packet Key Namespace (dot-notation)

| Prefix | Packet type | Description |
|--------|------------|-------------|
| `51.*` | Status | Live charger telemetry |
| `52.*` | Settings (cfg.conf) | Configuration parameters |
| `53.*` | SysInfo | System information |
| `SN`, `MAC`, `timestamp`, `time`, `proto_ver`, `product_type`, `req_max_keys`, `set_max_keys` | Envelope | Metadata fields present in most packets |
