# Settings Reference

Settings are stored in `settings.json` in the project root and managed by `settings_manager.py`.

---

## Full Schema

```json
{
  "mode":              "monitoring",
  "port":              "COM1",
  "baud":              115200,
  "databits":          8,
  "stopbits":          "1",
  "parity":            "None",
  "parity_char":       "?",
  "flow_control":      "None",
  "log_folder":        "D:\\Automation\\DLB\\Logs",
  "log_filename":      "dlb_log",
  "log_format":        "TXT",
  "auto_connect":      false,
  "auto_log":          false,
  "commands":          [],
  "splitter_sizes":    [700, 400],
  "log_panel_visible": true,
  "cmd_panel_visible": true,
  "window_w":          1400,
  "window_h":          860
}
```

---

## Field Descriptions

### Communication

| Key | Type | Default | Options | Description |
|---|---|---|---|---|
| `mode` | string | `"monitoring"` | `"monitoring"`, `"send_receive"` | Operating mode |
| `port` | string | `"COM1"` | Any COM port | Serial port device name |
| `baud` | int | `115200` | `9600`–`921600` | Baud rate |
| `databits` | int | `8` | `5`, `6`, `7`, `8` | Data bits per frame |
| `stopbits` | string | `"1"` | `"1"`, `"1.5"`, `"2"` | Stop bits |
| `parity` | string | `"None"` | `"None"`, `"Even"`, `"Odd"`, `"Mark"`, `"Space"` | Parity mode |
| `parity_char` | string | `"?"` | Any single char | Replacement char for parity errors |
| `flow_control` | string | `"None"` | `"None"` | Flow control (currently unused) |

### Logging

| Key | Type | Default | Description |
|---|---|---|---|
| `log_folder` | string | `"…\Logs"` | Absolute path to log output directory |
| `log_filename` | string | `"dlb_log"` | Base name for log files (timestamp appended automatically) |
| `log_format` | string | `"TXT"` | `"TXT"` or `"CSV"` |
| `auto_connect` | bool | `false` | Auto-connect to the last port on startup |
| `auto_log` | bool | `false` | Auto-start logging when a port connects |

### Commands

| Key | Type | Default | Description |
|---|---|---|---|
| `commands` | array | `[]` | Persisted list of `Command` objects (see `MODULES.md`) |

Each command object:

```json
{
  "id":           "a1b2c3d4",
  "name":         "Poll All",
  "fmt":          "HEX",
  "data":         "AA BB CC FF",
  "interval":     2.0,
  "use_checksum": false
}
```

### GUI-only (desktop app)

| Key | Type | Default | Description |
|---|---|---|---|
| `splitter_sizes` | array | `[700, 400]` | Pixel widths of the main splitter panes |
| `log_panel_visible` | bool | `true` | Whether the raw log panel is shown |
| `cmd_panel_visible` | bool | `true` | Whether the command panel is shown |
| `window_w` | int | `1400` | Main window width in pixels |
| `window_h` | int | `860` | Main window height in pixels |

---

## Accessing Settings via API

Read all settings:

```
GET /api/settings
```

Update specific keys:

```
POST /api/settings
Content-Type: application/json

{ "baud": 9600, "auto_log": true }
```

Changes are immediately persisted to `settings.json`.

---

## Accessing Settings in Python

```python
from settings_manager import SettingsManager

s = SettingsManager().load()

port = s.get("port", "COM1")
s.set("baud", 9600)
s.save()
```
