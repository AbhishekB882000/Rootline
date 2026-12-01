# REST API & WebSocket Reference

Base URL: `http://127.0.0.1:5000`

---

## REST Endpoints

### Connection

#### `POST /api/connect`

Open a serial port and start the receive thread.

**Request body (JSON):**
```json
{
  "port":     "COM3",
  "baud":     115200,
  "databits": 8,
  "stopbits": "1",
  "parity":   "None"
}
```

**Response:**
```json
{ "ok": true, "message": "" }
{ "ok": false, "message": "Failed to open COM3" }
```

---

#### `POST /api/disconnect`

Close the active serial port.

**Response:**
```json
{ "ok": true }
```

---

### Settings

#### `GET /api/settings`

Return current persisted settings.

**Response:**
```json
{
  "mode": "monitoring",
  "port": "COM3",
  "baud": 115200,
  "databits": 8,
  "stopbits": "1",
  "parity": "None",
  "parity_char": "?",
  "log_folder": "D:\\Automation\\DLB\\Logs",
  "log_filename": "dlb_log",
  "log_format": "TXT",
  "auto_connect": false,
  "auto_log": false
}
```

---

#### `POST /api/settings`

Save settings to `settings.json`.

**Request body:** Any subset of the settings keys above.

**Response:**
```json
{ "ok": true }
```

---

### Ports

#### `GET /api/ports`

List available COM ports.

**Response:**
```json
["COM1", "COM3", "COM7"]
```

---

### Logging

#### `POST /api/log/start`

Begin writing data to a log file (folder/filename/format from settings).

**Response:**
```json
{ "ok": true, "filename": "dlb_log_20260826_124500.txt" }
```

---

#### `POST /api/log/stop`

Stop and close the current log file.

**Response:**
```json
{ "ok": true }
```

---

#### `POST /api/log/open`

Open the log folder in Windows Explorer.

**Response:**
```json
{ "ok": true }
```

---

### Data

#### `POST /api/clear`

Reset all charger state, packet counters, and the byte buffer.

**Response:**
```json
{ "ok": true }
```

---

#### `POST /api/watch_dir`

Start the file-reader thread pointed at the newest `.txt` file in the `Logs/` directory.

**Response:**
```json
{ "ok": true, "file": "dlb_log_26082026_1_20260826_124326.txt" }
{ "ok": false, "error": "No .txt files in D:\\Automation\\DLB\\Logs" }
```

---

### Commands

#### `GET /api/commands`

List all configured commands.

**Response:**
```json
[
  {
    "id": "a1b2c3d4",
    "name": "Poll All",
    "fmt": "HEX",
    "data": "AA BB CC FF",
    "interval": 2.0,
    "use_checksum": false
  }
]
```

---

#### `POST /api/commands`

Add a new command.

**Request body:**
```json
{
  "name": "Poll All",
  "fmt": "HEX",
  "data": "AA BB CC FF",
  "interval": 2.0,
  "use_checksum": false
}
```

**Response:** The created command object (with generated `id`).

---

#### `PUT /api/commands/<id>`

Update an existing command by ID.

**Request body:** Any command fields to change.

**Response:** Updated command object.

---

#### `DELETE /api/commands/<id>`

Remove a command permanently.

**Response:**
```json
{ "ok": true }
```

---

#### `POST /api/commands/<id>/send`

Send a command once immediately.

**Response:**
```json
{ "ok": true }
{ "ok": false, "error": "Not connected" }
```

---

#### `POST /api/commands/<id>/start`

Start periodic transmission of a command (uses its `interval` setting).

**Response:**
```json
{ "ok": true }
```

---

#### `POST /api/commands/<id>/stop`

Stop periodic transmission of a command.

**Response:**
```json
{ "ok": true }
```

---

## WebSocket Events

Connect to the SocketIO server at `ws://127.0.0.1:5000`.

### Client → Server

| Event | Payload | Description |
|---|---|---|
| `connect` | — | Subscribe to real-time updates; server sends full current state |
| `request_status` | — | Request a fresh `status_update` emit |

---

### Server → Client

#### `status_update`

Fired after any state change (connect, disconnect, packet, log start/stop).

```json
{
  "mode":       "LIVE (serial:COM3)",
  "source":     "COM3",
  "total_pkts": 1402,
  "total_errs": 3,
  "tx_count":   12,
  "rx_bytes":   35050,
  "connected":  true,
  "port":       "COM3",
  "baud":       115200,
  "logging":    true,
  "log_file":   "dlb_log_20260826_124500.txt",
  "addr_loader": "Excel (Addressing.xlsx)",
  "chargers":   [1, 2, 3],
  "first_ts":   "26-08-2026 12:43:00.000",
  "latest_ts":  "26-08-2026 12:44:05.123",
  "noise":      0
}
```

---

#### `packet_update`

Fired whenever a valid packet is received. One event per charger address.

```json
{
  "addr":          1,
  "ts":            "26-08-2026 12:44:05.123",
  "pkt_count":     500,
  "valid":         498,
  "errs":          2,
  "chg_pwr":       30,
  "actual_pwr":    25.0,
  "gun":           4,
  "gun_name":      "CHARGING",
  "wlc_prio":      0,
  "prio_name":     "PARALLEL",
  "grid_max":      100,
  "grid_current":  450,
  "solar":         0,
  "active_cnt":    3,
  "comm_cnt":      3,
  "prio_active":   0,
  "net_id":        1,
  "prev_curr":     50,
  "pwr_off":       10,
  "safe_off":      5,
  "cfg_chg":       0,
  "prio_chg":      0,
  "cs_ok":         true
}
```

---

#### `raw_entry`

Fired for every received byte chunk (regardless of valid packet).

```json
{
  "ts":          "26-08-2026 12:44:05.123",
  "direction":   "RX",
  "hex":         "AA BB CC 01 1E 03 ...",
  "ascii":       ".....",
  "packet_name": "DLB Status Packet",
  "decoded":     "addr=1  chg=30kW  act=25.0kW  gun=CHARGING  grid_i=450  cs=OK"
}
```

For TX commands:

```json
{
  "ts":          "26-08-2026 12:44:06.000",
  "direction":   "TX",
  "hex":         "AA BB CC FF 00 00",
  "ascii":       "",
  "packet_name": "Poll All",
  "decoded":     ""
}
```

---

#### `clear_all`

Fired when `/api/clear` is called. No payload. Browser should wipe all displayed cards.

---

#### `error`

Fired when a serial port error occurs.

```json
{ "message": "RX error: device disconnected" }
```
