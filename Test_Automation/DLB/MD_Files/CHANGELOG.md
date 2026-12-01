# Changelog

## Current (November 2026)

### Web Dashboard (`app.py`)

- Flask + Socket.IO web server with real-time charger cards
- REST API for connect / disconnect / log / clear / commands
- WebSocket events: `status_update`, `packet_update`, `raw_entry`, `clear_all`, `error`
- File-reader mode: historical parse + live tail of Docklight `.txt` logs
- Auto-starts file-reader on launch if log files exist
- Browser auto-opens at `http://127.0.0.1:5000`

### Packet Decode

- 25-byte DLB packet format (header `AA BB CC`)
- Checksum validation: `sum(bytes[0:23]) & 0xFFFF`
- `GUN_STATE` enum: IDLE / CONNECTED / WAIT_START / STARTING / CHARGING / FINISHING / ERROR
- `WLC_MODE` enum: PARALLEL / PRIORITY / SEQUENTIAL
- Buffer carry across chunk boundaries for partial packets

### Serial Manager

- Background thread (`serial-io`) for RX + TX
- TX via `queue.Queue` — non-blocking send from any thread
- `rx_callback(bytes, timestamp)` per received chunk
- `error_callback(str)` on serial errors
- `list_ports()` helper

### Command Scheduler

- Named commands with HEX / ASCII format
- Optional DLB checksum append (`use_checksum`)
- Send-once and periodic (chained `threading.Timer`)
- Persisted to `settings.json`

### Data Logger

- TXT and CSV output formats
- Queue-based background writer thread
- Auto-named files with `_YYYYMMDD_HHMMSS` suffix
- Thread-safe: `log_raw()` is non-blocking

### Address Loader

- `Addressing.xlsx` → `PacketDef` / `FieldDef` objects
- Static fallback when `openpyxl` is absent or file is missing
- Field extraction with dtype, scale, and unit support

### Desktop GUI (`dlb_monitor_gui.py`)

- PyQt5 main window with Exicom design system styling
- Charger cards (same fields as web)
- Raw log viewer dockable panel
- Command panel (add / edit / delete / send / schedule)
- Settings dialog (serial port + logging)

### CLI Monitor (`dlb_monitor.py`)

- Standalone terminal monitor (no module imports)
- Box-drawing character UI
- Historical parse → live tail
- `--no-live` flag for batch processing

### Settings

- JSON-backed persistence (`settings.json`)
- Defaults for all keys
- REST-accessible (`GET/POST /api/settings`)

---

## Design System

Exicom Dashboard UI Design System v2.0 (June 2026)

- Inter font, teal `#00BFA6` accent
- KPI cards with left teal border
- Pill badges, progress rings, skeleton loaders
- Responsive breakpoints: 1440 / 1024 / 768 / mobile
- Full Tailwind config + CSS variables quick-start
