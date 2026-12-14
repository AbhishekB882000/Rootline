# Serial Debug Dashboard

Runs on **Windows 10/11 only** (Python 3.12). On another OS it stops with a message saying so.

Desktop tool for firmware validation over a USB-to-serial link: connect to a COM port,
log everything with timestamps, and read the firmware's debug output decoded into plain
words as it arrives: boot, gun/pilot state, Wi-Fi/BLE and cellular modems, network, OCPP,
MQTT/RMS, SD card and temperature derating. The Temperature Dashboard (temperatures, current,
RTOS heap, estimator flags) is its own tab and can pop out.

Docklight / Tera Term were the reference for features and layout; nothing is shared with them.

## Run

Double-click `Serial.bat` (creates `.venv` and installs PySide6 on first launch), or:

```powershell
cd Test_Automation\Serial
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

Requirements: Python 3.12, Windows 10/11. Only dependency: PySide6 (its QtSerialPort and
QtCharts modules provide the serial port and the charts). It is also a built-in tool in the
Rootline portal (Test Automation → Testing Tools → Launch).

## Use

1. Plug in the USB-serial adapter. The **COM port** list updates by itself (↻ forces a refresh).
2. Set **Baud rate / Data bits / Parity / Stop bits** (default 115200 8N1) and click **Connect**.
3. The app then asks for an optional **label** (e.g. the board or test name). Logging starts
   only after you confirm; cancel to watch without saving (**Start Logging** later). The log goes
   to the Rootline data folder (see *Where are my files?*); the first time, the app asks you to
   choose that folder. **Stop Logging** closes the file and writes the PDF session report next to
   it; **Clear Log** only clears the on-screen raw log.
4. **Live Decoder** (first tab): every line decoded into a readable message (see below).
   **Temperature Dashboard**: KPI cards, trends (1 min – 1 h window, series toggles), RTOS heap,
   firmware flags, device and PC timestamps, and the raw packet log (newest lines highlighted).
   **Decoded Blocks** lists every decoded block and field, refreshed in place. On every tab,
   **⧉ Pop out** opens it in its own window (e.g. the derating dashboard on a second monitor
   while the decoder runs); **⇲ Dock** or closing that window puts it back.

### Live Decoder

- **Summary cards**: Device (firmware, build, software version, reset cause, modules, MACs,
  SIM), Charging (gun state, pilot state, OCPP status, current, last derate), Connectivity
  (active network, cellular, PPP, Wi-Fi, Ethernet, WebSocket/OCPP server, MQTT/RMS) and
  Health (heap, device clock vs PC, module restarts, SD card files, firmware issues).
- **Categories** with live counts: tick to show, double-click to show only that one.
- **Level**: *Hide trace lines* (default: pings, packet sizes, clock ticks hidden), *All lines*,
  *Events and problems*, *Problems only*. **Search** looks in messages, fields and source lines.
- **Message table**: warnings and errors are tinted. Conversations become one row
  (`AT+QWLMAC → +QWLMAC: … · OK`, `AT+CREG? → +CREG: 0,1 (registered (home))`).
  Routine messages that repeat are counted on one row (`AT+QIDNSCFG? → ERROR ×26`), which moves
  to the bottom each time. Events (state changes, connects, derates, faults) always get their
  own row.
- **Detail panel**: what the message means, notes on firmware issues, every field, and the
  exact source lines.
- **Secrets are masked on screen**: Wi-Fi password, PEM private keys and certificates. The
  `.log` / `.raw` files keep the exact bytes. Don't share them outside the team.

**Light mode / Dark mode** (top right) switches the theme instantly; the choice is remembered.

## Where are my files?

In your Rootline data folder: `{dataRoot}\SERIAL\<YYYY-MM>\<session>\`. Set or change it in the
portal under Settings. Each Start Logging → Stop Logging is one session:

```
SERIAL\2026-12\SERIAL_COM7_2026-12-14_09-30-05_UTC+0530\
    SERIAL_COM7_2026-12-14_09-30-05_UTC+0530_<label>.log          timestamped lines
    SERIAL_COM7_2026-12-14_09-30-05_UTC+0530_<label>.raw          the exact received bytes
    SERIAL_COM7_2026-12-14_09-30-05_UTC+0530_<label>_report.pdf   session report
    session.json                                                  start, end, status, port, counts
```

- Each line starts with the PC time in ISO 8601 with the UTC offset:
  `2026-12-14T09:30:05.123+05:30 [RX] - …`. **Open log…** also replays logs saved before this
  change (Docklight layout `14-12-2026 09:30:05.123 [RX] - …`).
- If the log can't be written (drive full or removed), logging stops with a red
  **LOGGING FAILED** banner and the session is recorded as `failed`.
- Closing the window while logging records the session as `aborted` ("window closed").
- Port settings and the theme are remembered in `%APPDATA%\Rootline\config.json`; the app log
  is `%LOCALAPPDATA%\Rootline\Logs\SERIAL.log`. Nothing is written in the program folder.

If the cable is pulled, the state turns **Device lost**; the port reopens automatically when
the same COM port returns (log file stays open). **Disconnect** stops waiting.

## Log files

`<name>.log` — one line per received line, Docklight layout, PC timestamp of its first byte:

```
02-11-2026 10:53:11.267 [RX] - TRACK_TEMP :  ntc=35.4 Tavg=35.4 ...
02-11-2026 10:53:12.001 [--] - Device lost: COM12 disappeared ...
```

`[--]` lines are session events; `<incomplete>` marks a line cut by a disconnect.
`<name>.raw` — the exact bytes received, unmodified.

`<name>_report.pdf` — written when logging stops (also on app close or a write error), in
the EXICOM validation report layout:

1. **Session Summary**: a written description of the session, a key/value table (result, start,
   end, duration, port, files, device clock) and statistic tiles.
2. **Measurements**: min / average / max with the time each occurred, plus temperature and
   current profile charts.
3. **History**:
   - every TRACK_DERATE event
   - firmware flag changes
   - decoded block counts
4. **Complete Event Timeline**: every time-stamped event, colour-coded. It covers:
   - logging start / stop, connect, link lost, reconnect
   - first data and the first block of each type
   - DERATE / RECOVERY with values
   - flag changes
   - data gaps of 10 s or more
   - malformed blocks and incomplete lines
5. **Final Result** with an execution summary.

No thresholds are defined, so the result describes the capture, not the charger:
- **COMPLETE**: no link loss, gap, malformed block or incomplete line.
- **COMPLETE WITH ISSUES**: lists which of those occurred.
- **NO DATA**: nothing was received.

The timeline is capped at 5000 rows; the .log always has everything.

## Decoding (Step 2)

From the firmware debug output (see `data/sample_debug.log`):

| Block | Format | Decoded as |
|---|---|---|
| `TRACK_TEMP`, `AMBIENT_EST`, `LOCAL_TRACK_EST` (any `NAME : k=v ...` line) | `key=value` pairs, value may carry `(note)` | number + raw text per field |
| `[RTOS HEAP]` + `Total/Used/Free Heap`, `Min Ever Free` lines | `Label : N bytes (K KB)` | bytes |
| `#exicom:[Calendar: ... DATE: dd-mm-yyyy TIME: hh:mm:ss:ms` | device clock | device timestamp |

Firmware tasks print concurrently, so a line can be cut by another block — e.g. `TRACK_TEMP`
ends in `heat`, the `[RTOS HEAP]` block follows, then `=4.5 Ttrk=46.5 Ttrk_f=47.0`. A key=value
continuation arriving within 2 s is joined back to its block.

Newer firmware sends `TRACK_TEMP : ntc=34.93 I_RPH=31.00 Rated=32.0 Ttrk=xx.xx Ttrk_f=84.03`.
Current is read from `I_RPH` (else `I`), `Rated` has its own card and is drawn on the Current
chart, and `xx.xx` is the firmware's "not available" value: shown as **n/a**, no trend point,
not counted as malformed. Fields missing from this layout (e.g. slp) fall back to the
estimator blocks, and the card says "(fallback)". NTC, current and Rated also fall back to
the latest TRACK_DERATE, so they show before the first TRACK_TEMP; those values only update
on each derate event. Ttrk / Ttrk_f come only from TRACK_TEMP.

`TRACK_DERATE : DERATE 30->29 A ntc=51.80 I_RPH=30.02 Rated=30.0 track=97.4 pred=98.2 band=95.0..100.0 I_allowed=29.9`
(and `RECOVERY 29->30 A ...`) is an event. The leading `EVENT from->to unit` is decoded as
`event`, `from`, `to`, `step_unit` (for any block), and a range like `band=95.0..100.0` also
gives `band_min` / `band_max`. **track** and **pred** have KPI cards at the top, updated on
each event. The **Current Derating** card shows the latest event (DERATE
amber, RECOVERY green) with its values and a table of recent events; **Derate Tracking** plots
track and pred against the band; `I_allowed` is drawn on the Current chart. track / pred / band
have no documented unit, so none is shown. Anything that can't be decoded is
counted (malformed / unrecognised) and shown, never fatal.

**I_allowed** (card and chart) is the firmware's own value; the dashboard calculates nothing.
It is read from `TRACK_TEMP.I_allowed`, else the latest `TRACK_DERATE.I_allowed`, and the card
says which one it came from.

`NTC_SLOPE : ntc=45.20 d30=0.400 s5=0.320 s20=0.150 n=40 lead5=1.60 lead20=0.75 Ttrk=78.40`
has its own **NTC Slope** card (every value as sent, with its meaning) and **NTC Slope Trend**
chart: s5, s20 and d30 in °C/min on the left axis, n (0–40 readings) on the right axis so the
slopes aren't flattened. The session report adds them to Measurements with a slope chart. NTC
and Ttrk also fall back to this block; a source sending `xx.xx` gives way to one with a value.

Units shown: °C for temperatures, A for I; `slp` and the 0/1 flags are shown as sent. No
thresholds are defined yet, so values aren't coloured good/bad; cards turn amber when no
packet arrived for 10 s.

## Live decoding (all debug output)

`decode/messages.py` turns every line into a message; `decode/catalog.py` says what each line
means. Per line:

1. Lines decoded as blocks above (TRACK_*, heap, calendar) become one message per block.
2. A line where a second task's output starts midway (`[2,"1200#exicom:[WS-DIAG: …`) is split.
3. Each part is cleaned (`#exicom:[` prefix, `:o)` / `:o(` markers, trailing `...` `!!!` `]`;
   `:o(` makes the message a warning). Then it is matched against, in order:
   - **Conversations**. Wi-Fi/BLE module AT exchanges (`WorldNetworkCommTask Receive` + reply
     lines + `data-length`), cellular modem commands (`Sending modem data` + `+CPIN:` … +
     `Receiving modem data`), certificate dumps, and OCPP frames. A frame cut by another task
     collects the JSON fields from the fragments that follow.
   - **Detail lines**: indented lines join the previous message (`Local IP Addr = …`,
     `selectedVersion = …`, MQTT topic, hex payload decoded to text).
   - **Rules** in `catalog.RULES`: first match wins.
   - Otherwise **Unrecognised**. Pieces of cut lines are marked as fragments (trace level).

Lookups: AT command meanings, IEC 61851 pilot states (A–F, 1/2), FatFs `FRESULT` codes,
STM32H7 reset flags (`RSR`), 3GPP registration status, OCPP-J frame types (2/3/4).

Firmware issues the decoder flags (seen in a real capture):
- **Wi-Fi password printed in clear** in the `AT+QSTAAPINFO="ssid","password"` echo.
- **MQTT client private key printed** at every MQTT connect (`MQTT-CERT: CLIENT-KEY … BEGIN`).
- **OCPP WebSocket on port 80** (`ws://`, not encrypted).
- **Wi-Fi/BLE module restarting on its own** (`RDY` with no `AT+QRST`).
- **Output from different tasks is interleaved**, which cuts lines and OCPP frames.

## Extend

- New message type: add a `rule(...)` to `serial_dbg/decode/catalog.py` (pattern on the
  cleaned line, category, title, optional severity / handler that updates the summary) and a
  test in `tests/test_messages.py`.
- New block of the `NAME : k=v` form: decoded automatically, appears under Decoded Blocks.
- Show a field on the dashboard: add it to `serial_dbg/params.py` (label, block, field, unit).
- A new line format: add a rule in `serial_dbg/decode/blocks.py` and a test in `tests/`.
- Defaults (baud list, refresh rates, history length, stale time): `serial_dbg/config.py`.

## Test

- **Sample log**: click **Sample log** (or **Open log…** for any capture of this app or a
  Docklight ASCII log). It is replayed through the same pipeline as live data.
  `data/sample_session.log` is a cleaned-up boot-to-MQTT session (fake secrets and IDs);
  `data/sample_debug.log` is the original temperature-block reference.
- **Unit tests**: `.venv\Scripts\python.exe -m unittest discover -s tests -t .`
- **Real device**: connect, start logging, and compare the KPI cards / Decoded
  Blocks with the raw packet log.

## Layout

```
main.py                  entry point
serial_dbg/
  config.py              settings
  link.py                COM port discovery, connect/disconnect, unplug + auto-reconnect
  session.py             pipeline: bytes -> capture -> lines -> blocks -> telemetry
  capture.py             .log / .raw writer
  decode/framer.py       byte stream -> lines (partial lines, garbage, overlong lines)
  decode/blocks.py       lines -> decoded blocks (Step 2), cut-line rejoin
  decode/messages.py     lines + blocks -> readable messages (Live Decoder), conversations, repeats, masking
  decode/catalog.py      what each line means: categories, rules, lookup tables, device summary
  decode/replay.py       read saved logs (this app, Docklight, plain text)
  telemetry.py           latest values + trend history
  params.py              what the dashboard shows and where it comes from
  replay_player.py       timed playback of a log
  settings.py            remembers the last port settings and theme
  report/recorder.py     collects the logging session (events, measurements, derates, flags)
  report/pdf.py          renders the session report PDF
  ui/                    main window, side panel, dashboard, charts, decoded view, raw log, theme
data/sample_debug.log    reference log (from the debug screenshot)
data/sample_session.log  sample boot-to-MQTT session for the Live Decoder (fake secrets)
tests/test_decode.py     decoder tests
tests/test_messages.py   Live Decoder tests
tests/test_report.py     session report tests
```
