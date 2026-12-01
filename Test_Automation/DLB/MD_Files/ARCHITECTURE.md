# Architecture

## Overview

The project provides three entry points sharing the same core decode pipeline:

```
┌─────────────────────────────────────────────────────────────┐
│                        Entry Points                          │
│  app.py (Web)   │  dlb_monitor_gui.py (GUI)  │  dlb_monitor.py (CLI) │
└────────┬────────┴────────────┬───────────────┴────────────┬──┘
         │                     │                             │
         └──────────┬──────────┘                             │
                    │ shared                                 │ standalone
         ┌──────────▼──────────────────────────────┐        │
         │            Core Modules                   │        │
         │  packet_decoder.py  serial_manager.py    │        │
         │  address_loader.py  command_scheduler.py │        │
         │  logger.py          settings_manager.py  │        │
         └──────────────────────────────────────────┘
```

---

## Module Dependency Graph

```
app.py
  ├── settings_manager.py
  ├── address_loader.py
  │     └── openpyxl (optional)
  ├── serial_manager.py
  │     └── pyserial (optional)
  ├── logger.py
  ├── packet_decoder.py
  │     └── address_loader.py
  └── command_scheduler.py

dlb_monitor_gui.py
  ├── settings_manager.py
  ├── settings_dialog.py
  │     └── settings_manager.py
  ├── address_loader.py
  ├── serial_manager.py
  ├── logger.py
  ├── packet_decoder.py
  ├── command_scheduler.py
  ├── log_viewer.py
  └── send_command_dialog.py

dlb_monitor.py          ← no external module imports (standalone)
```

---

## Threading Model

### Web Server (`app.py`)

| Thread | Name | Purpose |
|---|---|---|
| Main | `main` | Flask + SocketIO event loop |
| Background | `file-reader` | Tails log file, feeds `_feed_bytes()` |
| Background | `serial-io` | `SerialManager._run()` — RX/TX loop |
| Background | `data-logger` | `DataLogger._writer_loop()` — queue drain |
| Background | `timer-*` | One per periodic `Command` |

All shared state (`_chargers`, `_pkt_count`, etc.) is protected by `_state_lock` (`threading.Lock`).

### Desktop GUI (`dlb_monitor_gui.py`)

Uses Qt signals/slots for thread-to-UI communication. `SerialManager` emits data from its background thread; the GUI receives it via `pyqtSignal`.

---

## Shared State (`app.py`)

| Variable | Type | Description |
|---|---|---|
| `_chargers` | `dict[int, dict]` | Latest decoded packet per charger address |
| `_last_ts` | `dict[int, str]` | Last packet timestamp per address |
| `_pkt_count` | `dict[int, int]` | Total packets seen per address |
| `_valid_count` | `dict[int, int]` | Checksum-OK packets per address |
| `_err_count` | `dict[int, int]` | Checksum-fail packets per address |
| `_total_pkts` | `int` | Grand total decoded packets |
| `_buf` | `list[int]` | Carry buffer for incomplete packets |
| `_mode` | `str` | Current operation mode string |
| `_tx_count` | `int` | Commands sent count |
| `_rx_bytes` | `int` | Total bytes received |

---

## Web Architecture

```
Browser
  │  HTTP GET /           → index.html (dashboard)
  │  HTTP GET /cards      → cards.html (charger grid)
  │  HTTP REST /api/*     → JSON control endpoints
  │  WebSocket (SocketIO) → real-time events
  │
Flask (app.py)
  │
  ├── /api/connect     POST  open serial port
  ├── /api/disconnect  POST  close serial port
  ├── /api/log/start   POST  start data logger
  ├── /api/log/stop    POST  stop data logger
  ├── /api/clear       POST  reset all state
  ├── /api/commands    GET/POST  list / add commands
  ├── /api/commands/<id>  PUT/DELETE/send/start/stop
  ├── /api/watch_dir   POST  start file-reader thread
  ├── /api/ports       GET   list available COM ports
  └── /api/settings    GET/POST  read / write settings
```

---

## Packet Pipeline

```
Raw bytes arrive
      │
      ▼
_feed_bytes(data: bytes, ts: str)
      │
      ├── extend _buf
      ├── _extract(_buf)  ─→  scan for 0xAA 0xBB 0xCC header
      │       │
      │       └── _decode_packet(raw[25])
      │               ├── validate header + length
      │               ├── compute checksum
      │               └── return decoded dict
      │
      ├── _record(ts, p)  →  update shared state
      ├── DataLogger.log_raw()
      └── socketio.emit("packet_update", card_payload)
                        emit("raw_entry",    hex/ascii)
                        emit("status_update", stats)
```
