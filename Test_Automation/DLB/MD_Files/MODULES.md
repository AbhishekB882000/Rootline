# Module Reference

## `app.py` — Web Server

**Entry point for the web dashboard.**

- Flask application with Flask-SocketIO
- Serves `index.html` and `cards.html`
- Manages all shared decode state (`_chargers`, `_buf`, `_pkt_count`, …)
- Routes: see `API.md`
- Auto-starts file-reader thread on launch if log files exist
- Opens browser automatically at `http://127.0.0.1:5000`

**Key functions:**

| Function | Description |
|---|---|
| `_feed_bytes(data, ts)` | Process raw bytes: extract packets, update state, emit SocketIO events |
| `_feed_line(line)` | Parse a single Docklight log line and call `_feed_bytes` |
| `_record(ts, p)` | Update shared charger state dict from a decoded packet |
| `_p_to_card(addr)` | Build the full card payload dict for the browser from shared state |
| `_make_status()` | Assemble the status dict for `status_update` emit |
| `_file_reader_thread(...)` | Background thread: reads historical files then tails the newest |

---

## `dlb_monitor.py` — CLI Terminal Monitor

**Standalone CLI; no imports from other project modules.**

Reads Docklight `.txt` logs and renders a live terminal UI using box-drawing characters.

**Key classes/functions:**

| Name | Description |
|---|---|
| `MonitorState` | Holds per-charger state (chargers, counts, buffer) |
| `decode_packet(raw)` | Decode 25-byte list → dict |
| `extract_from_buffer(buf)` | Scan buffer for complete packets |
| `parse_rx_line(line)` | Parse one Docklight log line → (ts, raw_bytes) |
| `render_charger_block(...)` | Render one charger as a box-drawing terminal block |
| `render_summary(...)` | Render the session summary box |
| `draw_screen(...)` | `cls` + print all charger blocks + summary |
| `tail_file(path, offset)` | Generator yielding new lines from a live file |
| `main()` | Entry point: historical parse → live tail |

---

## `dlb_monitor_gui.py` — PyQt5 Desktop GUI

**Full-featured desktop application.**

Extends `dlb_monitor.py` logic with a Qt-based UI: charger cards, raw log viewer, command panel, settings dialog.

Uses `SerialManager`, `PacketDecoder`, `CommandScheduler`, `DataLogger`, `AddressLoader`.

Uses Qt signals (`pyqtSignal`) for thread-safe UI updates from the serial background thread.

---

## `packet_decoder.py` — Packet Decode Logic

**Shared decode library.**

```python
# Module-level functions (also used by dlb_monitor.py)
decode_packet(raw: list) -> Optional[dict]
extract_from_buffer(buf: list) -> Tuple[List[dict], list]

# Constants
PKT_LEN = 25
GUN_STATE = {0: "IDLE", 1: "CONNECTED", ...}
WLC_MODE  = {0: "PARALLEL", 1: "PRIORITY", 2: "SEQUENTIAL"}

# Stateful class
class PacketDecoder:
    def feed(self, data: bytes) -> List[Tuple[dict, list, Optional[PacketDef]]]
    def reset(self)
    @staticmethod
    def human_readable(p: dict) -> dict
```

`PacketDecoder.feed()` returns `(decoded_dict, raw_25_bytes, packet_def_or_None)` tuples. `packet_def` is populated from `AddressLoader` if one was passed to the constructor.

---

## `serial_manager.py` — Serial Port I/O

**Thread-safe serial port manager.**

```python
class SerialManager:
    def connect(port, baud, databits, stopbits, parity) -> bool
    def disconnect()
    def send(data: bytes) -> bool       # non-blocking TX queue
    def stats() -> dict                 # connected, port, baud, tx_bytes, rx_bytes, errors
```

- Runs a single background thread (`serial-io`) for both TX and RX
- TX bytes are queued via `queue.Queue`; the thread drains the queue then reads RX
- `rx_callback(bytes, timestamp_str)` is called for every received chunk
- `error_callback(str)` is called on serial errors

**`list_ports() -> List[str]`** — returns sorted list of available COM port device names.

---

## `command_scheduler.py` — Command Scheduler

**Named command list with optional periodic TX.**

```python
@dataclass
class Command:
    name: str
    fmt: str          # "HEX" | "ASCII"
    data: str         # "AA BB CC" or ASCII text
    interval: float   # seconds (0 = send-once only)
    use_checksum: bool
    id: str           # auto UUID[:8]

    def to_bytes() -> bytes
    def to_dict()  -> dict
    @classmethod from_dict(d) -> Command

class CommandScheduler:
    def add(cmd)             -> str        # returns cmd.id
    def remove(cmd_id)
    def update(cmd)
    def send_once(cmd_id)    -> bool
    def start_periodic(cmd_id) -> bool
    def stop_periodic(cmd_id)
    def stop_all()
    def is_periodic(cmd_id)  -> bool
    def to_list()            -> list       # serialize for settings.json
    def from_list(data)                    # restore from settings.json
```

When `use_checksum=True`, `to_bytes()` appends a 2-byte big-endian checksum (`sum(payload) & 0xFFFF`) to the payload before transmission.

Periodic commands use `threading.Timer` chaining — each fire reschedules the next.

---

## `logger.py` — Data Logger

**Thread-safe file writer supporting TXT and CSV formats.**

```python
class DataLogger:
    def start(folder, filename, fmt="TXT") -> bool
    def stop()
    def log_raw(timestamp, direction, raw_bytes, packet_name="", decoded=None)
    def log_filename() -> str
    def open_log_folder()

    is_logging: bool
    entry_count: int
    error_count: int
```

- Entries are queued via `queue.Queue`; a background `data-logger` thread drains and writes
- **TXT format:** `timestamp  [DIR]  HEX_bytes  |  PacketName  |  field=value …`
- **CSV format:** `Timestamp,Direction,HEX,Packet Name,Decoded` (decoded column is JSON)
- File name: `{filename}_{YYYYMMDD_HHMMSS}.{txt|csv}`

---

## `address_loader.py` — Packet Field Definitions

**Loads `Addressing.xlsx` → `PacketDef` objects with `FieldDef` entries.**

```python
class FieldDef:
    name, start, end, dtype, scale, unit, description
    def extract(raw: list) -> Optional[float]
    def format_value(raw: list) -> str

class PacketDef:
    name, header, length, fields
    def matches(raw: list) -> bool
    def decode_all(raw: list) -> dict    # {field_name: formatted_value}

class AddressLoader:
    defs: List[PacketDef]
    source: str                          # "Excel (Addressing.xlsx)" or "static fallback"
    def find(raw: list) -> Optional[PacketDef]
```

If `openpyxl` is not installed or `Addressing.xlsx` is missing, falls back to a hard-coded static definition that mirrors `decode_packet()` exactly.

---

## `settings_manager.py` — Settings Persistence

**JSON-backed settings with defaults.**

```python
class SettingsManager:
    def load() -> SettingsManager     # read settings.json, merge with defaults
    def save()                        # write settings.json
    def get(key, fallback=None)
    def set(key, value)
    def update(d: dict)
```

Default file: `settings.json` in the project root.

Default keys: `mode`, `port`, `baud`, `databits`, `stopbits`, `parity`, `parity_char`, `flow_control`, `log_folder`, `log_filename`, `log_format`, `auto_connect`, `auto_log`, `commands`, `splitter_sizes`, `log_panel_visible`, `cmd_panel_visible`, `window_w`, `window_h`.

---

## `settings_dialog.py` — Settings Dialog (PyQt5)

**Modal dialog for configuring serial port and logging settings.**

```python
class SettingsDialog(QDialog):
    result_settings: dict    # populated on Accept
```

Styled with Exicom Design System tokens. Covers: Communication Mode, Serial Port (port, baud, bits, stop, parity), Log Settings (folder, filename, format, auto flags).

---

## `log_viewer.py` — Raw Log Viewer Widget (PyQt5)

A dockable Qt widget displaying the raw hex/ASCII monitor. Shows timestamped TX/RX entries with direction-colored rows.

---

## `send_command_dialog.py` — Command Panel Widget (PyQt5)

A Qt widget for managing and sending commands. Displays the command list, allows add/edit/delete, and provides send-once / start-periodic / stop-periodic controls.
