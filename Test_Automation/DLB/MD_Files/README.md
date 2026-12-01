# DLB Intercharger Monitor

A real-time monitoring and command tool for Exicom DLB (Dynamic Load Balancing) intercharger networks. Decodes 25-byte proprietary serial packets from EV chargers and displays live status across two interfaces:

- **Web Dashboard** — Flask + Socket.IO browser UI (primary interface)
- **GUI Desktop App** — PyQt5 desktop application

---

## Quick Start

### Prerequisites

```bash
pip install flask flask-socketio pyserial openpyxl PyQt5
```

### Run Web Dashboard

```bash
python app.py
```

Browser opens automatically at `http://127.0.0.1:5000`

### Run Desktop GUI

```bash
python dlb_monitor_gui.py
```

### Run CLI Monitor (log file only)

```bash
python dlb_monitor.py                     # parse all logs, then live-tail newest
python dlb_monitor.py path/to/file.txt    # specific file
python dlb_monitor.py --no-live           # parse only, no tail
```

---

## Features

| Feature | Web | GUI |
|---|---|---|
| Live serial port decode | Yes | Yes |
| Log file tail (Docklight `.txt`) | Yes | Yes |
| Per-charger status cards | Yes | Yes |
| Raw hex / ASCII monitor | Yes | Yes |
| Command scheduler (periodic TX) | Yes | Yes |
| TXT / CSV data logging | Yes | Yes |
| Settings dialog | API | Yes |
| Excel address map (`Addressing.xlsx`) | Yes | Yes |

---

## Project Structure

```
DLB/
├── app.py                   # Flask web server (main entry point)
├── dlb_monitor.py           # CLI terminal monitor
├── dlb_monitor_gui.py       # PyQt5 desktop GUI
├── packet_decoder.py        # Packet decode logic (shared)
├── serial_manager.py        # Serial port I/O (background thread)
├── command_scheduler.py     # Named commands + periodic TX
├── logger.py                # TXT/CSV data logger
├── address_loader.py        # Excel → PacketDef loader
├── settings_manager.py      # JSON settings persistence
├── settings_dialog.py       # PyQt5 settings dialog
├── log_viewer.py            # PyQt5 raw log viewer widget
├── send_command_dialog.py   # PyQt5 command panel widget
├── Addressing.xlsx          # Packet field definitions
├── settings.json            # Persisted user settings
├── Logs/                    # Output log files
├── static/                  # CSS + JS for web dashboard
│   ├── css/style.css
│   └── js/app.js
├── templates/               # Jinja2 HTML templates
│   ├── index.html
│   └── cards.html
└── MD_File/                 # Project documentation
```

---

## Data Flow

```
Serial Port / Log File
        │
        ▼
  SerialManager / FileReader
        │  raw bytes
        ▼
  PacketDecoder (extract_from_buffer → decode_packet)
        │  decoded dict
        ▼
  _record() → shared state (_chargers, _pkt_count, …)
        │
        ├──▶  DataLogger  (TXT / CSV file)
        └──▶  SocketIO.emit()  →  Browser cards
```

---

## Dependencies

| Package | Purpose |
|---|---|
| `flask` | Web server |
| `flask-socketio` | WebSocket real-time push |
| `pyserial` | Serial port I/O |
| `openpyxl` | Read `Addressing.xlsx` |
| `PyQt5` | Desktop GUI |

---

## Design

All UI follows the **Exicom Dashboard Design System** — Inter font, teal `#00BFA6` accent, clean cards, Lucide icons. See `Exicom_Dashboard_UI_Design_System.md` for the full spec.
