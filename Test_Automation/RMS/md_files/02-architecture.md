# Architecture

## Folder Structure

```
exicom-rms-logger/
├── app.py                          # Flask server — all routes, session state, WebSocket
├── requirements.txt                # pip deps: flask, flask-sock, openpyxl, reportlab
├── profiles.json                   # Saved connection profiles (runtime-generated)
├── settings_config.json            # Per-parameter metadata overrides (runtime-generated)
├── automation_config.json          # Automation timeouts / counts (runtime-generated)
├── RMS_Launch.bat                  # Windows launcher (opens browser, starts server)
├── launch.bat                      # Alternate launcher
│
├── templates/
│   └── dashboard.html              # Entire frontend (single-page, ~4000 lines)
│
├── decoder/                        # Protocol decoder package
│   ├── __init__.py
│   ├── enums.py                    # All enum lookup tables
│   ├── field_map.py                # Master field definitions (FIELD_MAP, SECTION_NAMES, …)
│   ├── packet_decoder.py           # flatten_obj(), decode_packet()
│   ├── protocol.py                 # Topic regex, MESSAGE_TYPES, parse_topic()
│   ├── validators.py               # run_validations() — range checks, format checks
│   └── value_formatter.py          # format_value(), fmt_duration(), fmt_float()
│
├── automation/
│   ├── __init__.py
│   └── report_generator.py         # generate_automation_report() + generate_firmware_brownout_report()
│
├── logs/                           # Runtime log files (plain text, written by MQTTX CLI)
├── cert/                           # Bundled TLS certificates (UAT env)
├── example_certs/                  # Example cert files for Dev/UAT/Prod environments
└── Packets_Ref/                    # Reference raw MQTT packet captures + decoded examples
```

## Module Responsibilities

| Module | Responsibility |
|--------|---------------|
| `app.py` | HTTP routes, WebSocket hub, subprocess lifecycle, field-map loader |
| `decoder/field_map.py` | Master parameter registry: 51.x (Status), 52.x (Settings), 53.x (SysInfo) |
| `decoder/enums.py` | Integer → string enum tables for all parameter values |
| `decoder/protocol.py` | Topic parser, MESSAGE_TYPES registry |
| `decoder/packet_decoder.py` | JSON payload → flat key/value → decoded field records |
| `decoder/value_formatter.py` | Number formatting, enum lookup, range checking |
| `decoder/validators.py` | Protocol-level sanity checks (voltage range, MAC format, ICCID, etc.) |
| `automation/report_generator.py` | PDF report layout using reportlab |
| `templates/dashboard.html` | Entire SPA frontend |

## Data Flow

```mermaid
sequenceDiagram
    participant User as Browser (User)
    participant Flask as Flask (app.py)
    participant MQTTX as MQTTX CLI (subprocess)
    participant Broker as RMS MQTT Broker (Azure)
    participant WS as WebSocket /ws/logs

    User->>Flask: POST /api/start (connection params)
    Flask->>MQTTX: spawn subprocess: mqttx sub ...
    MQTTX->>Broker: MQTTS connect + subscribe
    Broker-->>MQTTX: MQTT packets (live telemetry)
    MQTTX-->>Flask: stdout lines (streamed)
    Flask->>WS: broadcast JSON { type, line, ts }
    WS-->>User: real-time log lines
    User->>Flask: GET /api/field-map
    Flask-->>User: field definitions (decoder data)
    User->>User: client-side JS decodes packets using field map
    User->>Flask: POST /api/mqtt/publish (topic + payload)
    Flask->>MQTTX: spawn one-shot: mqttx pub ...
    MQTTX->>Broker: publish message
    User->>Flask: POST /api/automation/generate-report
    Flask->>Flask: open save-file dialog (tkinter)
    Flask->>Flask: generate PDF (reportlab)
    Flask-->>User: { ok, path }
```

## State Management

All state lives in the Flask process globals:

| Variable | Type | Purpose |
|----------|------|---------|
| `_process` | `subprocess.Popen \| None` | Active MQTTX subscriber process |
| `_session_start` | `datetime \| None` | When current session started |
| `_session_config` | `dict` | Active session connection params |
| `_session_wanted` | `bool` | Prevents watchdog restart when Stop is clicked |
| `_clients` | `list[queue.Queue]` | One queue per WebSocket client |
| `_field_map` | `dict` | Merged Excel + protocol field definitions |

The frontend holds its own state entirely in JavaScript module-level variables inside `dashboard.html`.

## Thread Model

- Main Flask thread: serves HTTP requests
- One daemon thread per WebSocket client: blocks on `queue.get()`
- One daemon thread: streams MQTTX stdout → broadcasts to all queues; auto-restarts on MQTTX exit if `_session_wanted` is True
- File dialog calls run on dedicated threads (tkinter must not be called from the Flask request thread on Windows)

## WebSocket Message Types

All messages are JSON objects with a `type` field:

| `type` | Direction | Payload fields |
|--------|-----------|---------------|
| `log` | server→client | `line`, `ts` |
| `error` | server→client | `line`, `ts` |
| `started` | server→client | `pid`, `cmd`, `ts` |
| `stopped` | server→client | `code` |
| `reconnecting` | server→client | `msg`, `ts` |
| `reconnected` | server→client | `msg`, `ts` |
| `published` | server→client | `topic`, `ts` |
| `ping` | server→client | _(keepalive, no data)_ |
