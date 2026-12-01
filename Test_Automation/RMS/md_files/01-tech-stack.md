# Tech Stack

## Runtime & Language

| Layer | Technology | Version |
|-------|-----------|---------|
| Language | Python | 3.8+ (3.12 in use) |
| Web framework | Flask | ≥ 3.0 |
| WebSocket | flask-sock | ≥ 0.7 |
| Spreadsheet parsing | openpyxl | ≥ 3.1 |
| PDF generation | reportlab | ≥ 4.0 |
| MQTT CLI tool | MQTTX (external) | any recent |
| File dialogs | tkinter | bundled with Python |

## External CLI Dependency

The app **shells out** to the `mqttx` CLI to subscribe and publish MQTT messages. It does not use a Python MQTT library.

```
npm install -g mqttx
```

MQTTX must be on `PATH` as `mqttx` or `mqttx.cmd`.

## Frontend

| Layer | Technology |
|-------|-----------|
| Framework | Vanilla HTML/CSS/JS (no framework) |
| Fonts | Google Fonts — Inter (body), JetBrains Mono (code) |
| Icons | Inline SVG |
| Transport | WebSocket via `/ws/logs` |

No build step. The entire frontend is a single Jinja2 template at `templates/dashboard.html`.

## Persistence

| Data | Storage |
|------|---------|
| Connection profiles | `profiles.json` |
| Parameter metadata overrides | `settings_config.json` |
| Automation run config | `automation_config.json` |
| Field map (protocol definitions) | `decoder/field_map.py` (code) + optional `RMS_Packet.xlsx` (Excel) |
| Session log files | Plain text files in `logs/` (path chosen by user at runtime) |
| PDF reports | User-chosen path via save-file dialog |

## Operating System

Windows only for full functionality. The following features are Windows-specific:
- tkinter file dialogs (`api_browse_file`, `api_save_file`)
- `subprocess.CREATE_NO_WINDOW` flag
- `SetThreadExecutionState` (Windows API for sleep prevention)
- `powercfg` CLI for standby timeout management

The Flask server itself runs on any OS, but file dialogs and sleep prevention silently no-op on non-Windows.

## Launch

```bat
REM Double-click or run:
RMS_Launch.bat
```

Or directly:
```
python app.py
```

Opens at `http://localhost:5000`.
