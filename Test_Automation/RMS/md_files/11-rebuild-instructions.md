# Rebuild Instructions

These instructions are for rebuilding the Exicom RMS Logger on the same Python/Flask stack (or an equivalent platform). They assume Python 3.10+ and modern Node.js.

---

## Phase 1 — Project Scaffold

1. Create a new project folder: `exicom-rms-logger/`
2. Initialize with:
   ```
   pip install flask>=3.0 flask-sock>=0.7 openpyxl>=3.1 reportlab>=4.0
   ```
3. Create `requirements.txt`:
   ```
   flask>=3.0
   flask-sock>=0.7
   openpyxl>=3.1
   reportlab>=4.0
   ```
4. Create folder structure:
   ```
   exicom-rms-logger/
   ├── app.py
   ├── requirements.txt
   ├── templates/
   │   └── dashboard.html
   ├── decoder/
   │   ├── __init__.py
   │   ├── enums.py
   │   ├── field_map.py
   │   ├── packet_decoder.py
   │   ├── protocol.py
   │   ├── validators.py
   │   └── value_formatter.py
   ├── automation/
   │   ├── __init__.py
   │   └── report_generator.py
   └── logs/
   ```
5. Create `.gitignore`:
   ```
   profiles.json
   settings_config.json
   automation_config.json
   logs/
   __pycache__/
   *.pyc
   ```

---

## Phase 2 — Decoder Package

Rebuild `decoder/` exactly as documented in `06-data-models.md`. Priority order:

1. **`enums.py`** — All enum dicts (see `06-data-models.md` section 8 and `decoder/enums.py`). No changes needed.
2. **`field_map.py`** — `SECTION_NAMES`, `FINE_SECTIONS`, `SECTION_ORDER`, `ALARM1_BITS`, `ALARM2_BITS`, `FIELD_MAP`. No logic, data only. Fix CR-02: ensure `cfg.conf` is not duplicated in `MESSAGE_TYPES`.
3. **`protocol.py`** — `MESSAGE_TYPES`, `parse_topic()`, `TopicInfo` dataclass. No changes needed.
4. **`value_formatter.py`** — Apply fix for CR-10: replace `_DURATION_KEYS` frozenset with a `"duration"` flag in field definitions.
5. **`packet_decoder.py`** — `flatten_obj()`, `decode_field()`, `decode_packet()`. No changes needed.
6. **`validators.py`** — `run_validations()`. No changes needed.

---

## Phase 3 — Flask Backend (`app.py`)

Rebuild `app.py` with these changes from the code review:

### 3.1 Session Start

```python
@app.route('/api/start', methods=['POST'])
def api_start():
    body = request.get_json(force=True) or {}
    # Validate required fields
    required = ['rms_url','rms_port','mac_address','serial_number',
                'ca_path','cert_path','key_path','log_file_path']
    missing = [k for k in required if not str(body.get(k,'')).strip()]
    if missing:
        return jsonify({'error': f'Missing fields: {", ".join(missing)}'}), 400

    # CR-06: Validate port number
    try:
        port = int(body['rms_port'])
        if not 1 <= port <= 65535:
            raise ValueError()
    except ValueError:
        return jsonify({'error': 'rms_port must be an integer 1-65535'}), 400

    # CR-06: Validate MAC format
    mac_raw = str(body['mac_address']).upper().replace(':','').replace('-','').replace('.','')
    if not re.match(r'^[0-9A-F]{12}$', mac_raw):
        return jsonify({'error': 'mac_address must be a 12-hex-character string'}), 400
    ...
```

### 3.2 Subprocess — Fix CR-01

Replace `shell=True` with list form for all platforms:

```python
def _spawn_subscriber() -> subprocess.Popen:
    sc = _session_config
    exe = shutil.which('mqttx') or shutil.which('mqttx.cmd') or 'mqttx'
    cid = sc['client_id']
    cmd = [exe, 'sub', '-l', 'mqtts',
           '-h', sc['rms_url'], '-p', str(sc['rms_port']),
           '-t', f'rms/ser/ac/{cid}/#',
           '-t', f'rms/dev/ac/{cid}/#',
           '--ca', sc['ca_path'],
           '--cert', sc['cert_path'],
           '--key', sc['key_path'],
           '--file-write', sc['log_file_path']]
    kwargs = {'stdout': subprocess.PIPE, 'stderr': subprocess.PIPE}
    if sys.platform == 'win32':
        kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
    return subprocess.Popen(cmd, **kwargs)
```

Apply the same list-form approach to `api_mqtt_publish()`.

### 3.3 Fix CR-07

Remove the duplicate `_field_map: dict = {}` at line 65 of original `app.py`.

### 3.4 Fix CR-04

Replace all bare `except:` with `except Exception:` and add `import logging`.

### 3.5 Fix CR-08 — Publish Rate Limit

```python
_publish_lock = threading.Lock()

@app.route('/api/mqtt/publish', methods=['POST'])
def api_mqtt_publish():
    if not _publish_lock.acquire(blocking=False):
        return jsonify({'error': 'A publish is already in progress'}), 429
    try:
        # ... existing publish logic ...
    finally:
        _publish_lock.release()
```

---

## Phase 4 — Frontend (`templates/dashboard.html`)

The frontend is a single ~4000-line HTML/CSS/JS file. Rebuild it as-is or split into separate static files.

Key sections to rebuild in order:

1. **CSS custom properties** (`:root`) — copy all design tokens from `03-design-system.md` exactly.
2. **HTML structure** — rebuild the layout skeleton (topbar → main → sidebar + log panel + decoder panel → footer) from `04-pages-and-screens.md`.
3. **Setup form** — 9-field form with browse/save-as buttons.
4. **WebSocket client** — connect to `ws://localhost:5000/ws/logs`, handle all 8 message types from `06-data-models.md` section 11.
5. **Log renderer** — JSON syntax highlighter, message type badges, search filter.
6. **Decoder panel** — 6-tab panel with decoder table, sections, confidence badges, alarm grid.
7. **Field map fetch** — on page load, `GET /api/field-map` to populate decoder.
8. **Profile manager** — load/save/delete using `/api/profiles` endpoints.
9. **Config editor** — settings tab edit table with change tracking and MQTT publish.
10. **Settings Config overlay** — full parameter metadata management.
11. **Automation overlay** — 7-step state machine display.
12. **Firmware Brownout overlay** — multi-firmware cycle configuration and log display.
13. **Remote Commands / Admin Actions overlays** — command card grids.

---

## Phase 5 — Report Generator (`automation/report_generator.py`)

Rebuild using reportlab as documented. The brand colors and PDF structure are fully documented in:
- `08-business-logic.md` section 11 (report sections)
- `03-design-system.md` section under "Brand Colors in PDF"
- The original `automation/report_generator.py` source

Key brand colors:
```python
_TEAL    = '#00BFA6'
_GREEN   = '#4ADE80'
_SUCCESS = '#059669'
_ERROR   = '#DC2626'
_WARN    = '#D97706'
_INFO    = '#2563EB'
_PURPLE  = '#7C3AED'
```

---

## Phase 6 — Windows Launcher

Create `RMS_Launch.bat` from `09-integrations-and-config.md` section "Windows Launcher".

---

## Phase 7 — Verification

Run through this checklist before marking the rebuild complete:

- [ ] `python app.py` starts Flask on port 5000
- [ ] Dashboard opens at `http://localhost:5000`
- [ ] All 9 form fields render and validate
- [ ] Browse buttons open native file dialogs
- [ ] Saving a profile persists to `profiles.json` and appears in dropdown
- [ ] Starting a session spawns MQTTX (verify with `ps` / Task Manager)
- [ ] Log lines stream in real time via WebSocket
- [ ] JSON syntax highlighting renders correctly
- [ ] Decoder panel opens on clicking a log line with MQTT payload
- [ ] All 6 decoder tabs work (Status, SysInfo, Settings, Auth, Alarms, Validate)
- [ ] Alarm grid shows correct bit names for Alarm Register 1 and 2
- [ ] Settings Config overlay opens and shows all parameter groups
- [ ] Automation overlay runs through all 7 steps
- [ ] PDF report generates without errors
- [ ] Stop button terminates MQTTX process cleanly
- [ ] Session restart triggers reconnect watchdog

---

## Platform-Specific Notes (if rebuilding on a non-Flask platform)

**File dialogs:** Replace `tkinter` dialogs with `<input type="file" accept=".pem,.crt,.txt,.key">` browser inputs. For the log file save-as, use a text input for the path.

**MQTTX subprocess:** On server platforms without a local filesystem, the MQTTX subprocess approach will not work. Replace with a Python MQTT library such as `paho-mqtt` or `aiomqtt` to connect directly.

**Windows sleep prevention:** Drop the `_set_sleep_prevention` function. Not applicable to web/cloud platforms.

**PDF reports:** reportlab works on any Python platform. No changes needed.
