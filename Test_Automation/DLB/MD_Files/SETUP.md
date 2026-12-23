# Setup & Installation

## Requirements

- **Python 3.10+** (3.12 recommended — matches existing `__pycache__`)
- **Windows** (serial port names are `COMx`; log paths use Windows paths)

---

## Install Dependencies

### Minimal (Web Dashboard only)

```bash
pip install flask flask-socketio pyserial
```

### Full (Web + Desktop GUI + Excel support)

```bash
pip install flask flask-socketio pyserial openpyxl PyQt5
```

### Optional packages

| Package | Required for |
|---|---|
| `openpyxl` | Reading `Addressing.xlsx` field definitions |
| `PyQt5` | Desktop GUI (`dlb_monitor_gui.py`, `settings_dialog.py`) |

If `pyserial` is missing, serial port features are disabled but file-mode still works.  
If `openpyxl` is missing, the static fallback packet definition is used automatically.

---

## First Run

### Web Dashboard

```bash
cd "<Rootline folder>\Test_Automation\DLB"
python app.py
```

- Browser opens at `http://127.0.0.1:5000` after ~1.4 s
- If log files exist in `Logs/`, the file-reader starts automatically
- Connect a COM port via the Settings panel in the browser

### Desktop GUI

```bash
python dlb_monitor_gui.py
```

### CLI Monitor

```bash
python dlb_monitor.py
```

---

## Directory Layout (after first run)

```
DLB/
├── settings.json          # created on first settings save
└── Logs/
    ├── dlb_log_20260826_124326.txt    # auto-named log files
    └── dlb_log_20260826_150000.csv
```

---

## COM Port Configuration

1. Open `http://127.0.0.1:5000`
2. Click **Settings** (gear icon)
3. Select COM Port, Baud Rate (default 115200), and other serial parameters
4. Click **Connect**

Default serial settings match Exicom DLB hardware:

| Parameter | Default |
|---|---|
| Baud rate | 115200 |
| Data bits | 8 |
| Stop bits | 1 |
| Parity | None |

---

## Log Folder

Default log folder: the session folder `{dataRoot}\DLB\<YYYY-MM>\<session>\` in the Rootline data folder (README: "Where are my files?").

To change: Settings → Log Settings → Log Folder → Browse.

The setting is persisted in `settings.json`.

---

## `Addressing.xlsx`

Place `Addressing.xlsx` in the tool folder (`Test_Automation\DLB\`). The file defines packet fields per sheet — each sheet becomes a `PacketDef`.

Expected columns (no strict header row required):

| Column | Content |
|---|---|
| A | Byte offset (e.g., `3`, `6-7`, `10–11`) |
| B | Field name (e.g., `Charging Power (uint8)`) |
| C | Description / notes |

If the file is absent or cannot be parsed, the static fallback definition is used silently.

---

## DLB_Testing_Launch.bat

The included `.bat` file can be double-clicked to launch the web dashboard directly:

```bat
python app.py
```

Adjust the path if Python is not on the system `PATH`.

---

## Updating

No migration steps are needed between versions. `settings.json` is backward-compatible — unknown keys are ignored and missing keys fall back to defaults.
