# Integrations and Configuration

## External Services

### Exicom RMS MQTT Broker (Azure Event Grid)

- **Protocol:** MQTTS (MQTT over TLS, port 8883)
- **Authentication:** Mutual TLS (client certificate + key)
- **Known hostname:** `charger-iot.spinrms.com` (production)
- **Environments:**
  - Dev: certificates in `example_certs/RMS_Certs/Dev/`
  - UAT 1: certificates in `example_certs/RMS_Certs/UAT_1/`
  - UAT 2: certificates in `example_certs/RMS_Certs/UAT_2/`
  - Production: certificates in `example_certs/RMS_Certs/Prod/`
  - Bundled UAT cert set: `cert/spin-rms-uat-default-v1-100/`

**Certificate files per environment:**
| File | Purpose |
|------|---------|
| `mqtts_rootca_cert.txt` | Root CA certificate (PEM format, `.txt` extension) |
| `mqtts_client_cert.txt` | Client certificate |
| `mqtts_client_key.txt` | Client private key |

Some environments also include `.crt`/`.key`/`.pem` format copies.

### MQTTX CLI

- **Purpose:** Spawned as a subprocess to handle MQTT subscribe and publish
- **Install:** `npm install -g mqttx`
- **Looked up via:** `shutil.which('mqttx')` or `shutil.which('mqttx.cmd')`
- **Timeout (publish):** 10 seconds per `mqttx pub` invocation
- **Subscribe:** Runs indefinitely until stopped, writes to `--file-write` path

### Google Fonts

- **Purpose:** Inter and JetBrains Mono typefaces
- **URL:** `https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap`
- **Impact:** Dashboard requires internet access for fonts on first load (or fonts can be self-hosted)

---

## Environment Variables

No environment variables are required or read. All configuration is passed through the UI.

---

## Configuration Files (on disk)

| File | Auto-created | Description |
|------|-------------|-------------|
| `profiles.json` | Yes, on first save | Saved connection profiles |
| `settings_config.json` | Yes, on first save | Per-parameter metadata overrides |
| `automation_config.json` | Yes, on first save | Automation timeout/count settings |
| `RMS_Packet.xlsx` | No | Optional Excel parameter reference file — must be placed in project root manually |

---

## Flask Configuration

No `.env` file or `config.py`. Flask is started with:
```python
app.run(host='0.0.0.0', port=5000, debug=False, threaded=True)
```

- Binds to all interfaces (0.0.0.0) — accessible from other devices on the same network
- Port: 5000 (hardcoded)
- Debug: off in production
- Threaded: True (required for concurrent WebSocket connections)

---

## Windows Launcher (`RMS_Launch.bat`)

```bat
@echo off
title Exicom RMS Logger
cd /d "%~dp0"

:: Check Python is available
python --version

:: Install dependencies if missing
python -c "import flask, flask_sock"
pip install -r requirements.txt  (if import fails)

:: Open browser after ~4 s
start "" /B cmd /C "ping 127.0.0.1 -n 5 >nul & start http://localhost:5000"

:: Run server in foreground
python app.py
```

---

## Build and Deploy Notes

This is a local-only desktop tool. No containerization, no cloud deployment, no CI/CD.

**For a new machine setup:**
1. Install Python 3.8+ (check "Add Python to PATH")
2. `pip install -r requirements.txt`
3. `npm install -g mqttx`
4. Copy RMS certificates to a local folder
5. Double-click `RMS_Launch.bat` or run `python app.py`
6. Open `http://localhost:5000`

**Python dependencies:**
```
flask>=3.0
flask-sock>=0.7
openpyxl>=3.1
reportlab>=4.0
```

**Optional Excel file:** Place `RMS_Packet.xlsx` in project root to load additional parameter definitions. Not included in the repository.

---

## Open Questions

1. **Remote Command payloads** — exact JSON schemas for `ctrl.req`, `set.req`, OTA commands are inferred from the codebase. The official Exicom RMS MQTT Protocol specification document is not present in the repository.
2. **Firmware update OTA mechanism** — The firmware URL and trigger flow for brownout testing is implemented in frontend JS. The exact `fw.req` payload structure is not documented in source files.
3. **Multi-environment broker URLs** — Only `charger-iot.spinrms.com` (production) is observed in saved profiles. Dev/UAT hostnames are unknown.
4. **`RMS_Packet.xlsx` format** — The Excel field map loader is implemented but the Excel file itself is not committed. Column mapping is hardcoded in `app.py:load_field_map()`.
