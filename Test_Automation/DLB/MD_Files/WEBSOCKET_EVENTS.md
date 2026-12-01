# WebSocket Event Reference

The web dashboard communicates with the backend via Socket.IO WebSocket. All events are JSON-encoded.

---

## Connection

The browser auto-connects to `ws://127.0.0.1:5000` on page load. On connect, the server immediately emits:

1. `status_update` — current system state
2. One `packet_update` per charger address that has at least one valid packet

---

## Server → Browser Events

### `status_update`

Sent after: connect, disconnect, packet received, log start/stop, clear.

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

| Field | Description |
|---|---|
| `mode` | Human-readable status string |
| `source` | Port name or log file name |
| `total_pkts` | All decoded packets since last clear |
| `total_errs` | Checksum failures since last clear |
| `tx_count` | Commands transmitted since last clear |
| `rx_bytes` | Raw bytes received since last clear |
| `connected` | Serial port open status |
| `logging` | Data logger active status |
| `chargers` | Sorted list of seen charger addresses |
| `noise` | Chargers with zero valid packets (noise frames) |

---

### `packet_update`

Sent after every valid packet. One event per charger address.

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

### `raw_entry`

Sent for every received byte chunk and every TX command.

```json
{
  "ts":          "26-08-2026 12:44:05.123",
  "direction":   "RX",
  "hex":         "AA BB CC 01 1E 03 00 64 ...",
  "ascii":       "......",
  "packet_name": "DLB Status Packet",
  "decoded":     "addr=1  chg=30kW  act=25.0kW  gun=CHARGING  grid_i=450  cs=OK"
}
```

For raw RX with no matching packet:

```json
{
  "ts":          "...",
  "direction":   "RX",
  "hex":         "FF FF ...",
  "ascii":       "..",
  "packet_name": "",
  "decoded":     ""
}
```

---

### `clear_all`

No payload. Signals the browser to remove all charger cards and reset counters.

---

### `error`

```json
{ "message": "RX error: [Errno 22] Invalid argument" }
```

---

## Browser → Server Events

### `connect` (automatic)

Triggers server to emit full current state.

### `request_status`

Request a fresh `status_update` without sending any data.

```javascript
socket.emit('request_status');
```

---

## JavaScript Usage Example

```javascript
const socket = io();

socket.on('connect', () => {
    console.log('Connected');
});

socket.on('status_update', (data) => {
    document.getElementById('port').textContent = data.port;
    document.getElementById('total-pkts').textContent = data.total_pkts;
});

socket.on('packet_update', (data) => {
    updateChargerCard(data.addr, data);
});

socket.on('raw_entry', (entry) => {
    appendRawLogRow(entry.ts, entry.direction, entry.hex, entry.decoded);
});

socket.on('clear_all', () => {
    clearAllCards();
});

socket.on('error', (e) => {
    showToast('error', e.message);
});
```
