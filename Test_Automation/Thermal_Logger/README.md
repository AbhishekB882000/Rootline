# MW100 Thermal Logger

Runs on **Windows 10/11 only** (Python 3.12). On another OS it stops with a message saying so.

Logs the live channel values of a Yokogawa MW100 data acquisition unit (the values shown on its
**Lite Monitor** page, `http://<ip>/web/mon_lite.shtm`) into a CSV file and an Excel workbook while a test runs.

## Run

Double-click `Thermal_Logger.bat` (or **Launch** on the Test Automation page). The first launch
creates `.venv` and installs `requests` and `openpyxl`.

It asks for:

| Question | Default |
|---|---|
| Logger IP address | `192.168.1.100` |
| Display group (1-18) | `1` (the group selected on the Lite Monitor page) |
| Sampling interval, seconds | `1` |

Press Enter to keep the value in brackets; answers are remembered in
`%APPDATA%\Rootline\config.json` (an old `thermal_logger_settings.json` next to the program is moved
there on the first start and renamed `*.migrated`).

Logging needs the Rootline data folder. If none is set, the logger says so and exits (code 3)
before asking anything: set it in the portal under Settings.

Stop with **Ctrl+C**. Command line, no questions: `Thermal_Logger.bat --ip 192.168.1.100 --group 1 --interval 5`.

## Where are my files?

In your Rootline data folder: `{dataRoot}\THERMAL\<YYYY-MM>\<session>\`. Set or change it in the
portal under Settings. One run (from the start of logging until Ctrl+C) is one session:

```
THERMAL\2026-12\THERMAL_MW100-192-168-1-100_2026-12-14_09-30-05_UTC+0530\
    THERMAL_MW100-192-168-1-100_2026-12-14_09-30-05_UTC+0530.csv    every sample, written as it is read
    THERMAL_MW100-192-168-1-100_2026-12-14_09-30-05_UTC+0530.xlsx   built from the CSV when you press Ctrl+C
    session.json                                                    start, end, status, rows, settings
```

| Timestamp | CH001 phase in (°C) | CH002 phase out (°C) | … | Alarms |
|---|---|---|---|---|

- The CSV is written one line at a time, so a crash, a power cut or a closed window loses nothing
  already read. It can be opened in Excel while logging runs.
- The timestamp is ISO 8601 with the PC's UTC offset (`2026-12-14T09:30:05.123+05:30`). The
  workbook shows it without the offset, and names the offset in the column title.
- Column names are the channel tags and units configured on the MW100.
- **Alarms** lists active alarms, e.g. `CH006:H1` (alarm level 1, high), and is shaded in the workbook.
- Over-range and burnout show as `+Over`, `-Over` or `Error`.
- A run past midnight stays in one file.
- Ctrl+C builds the workbook and records the session as `aborted` with the reason "stopped with
  Ctrl+C". Closing the console window, logging off or shutting down keeps the CSV and records
  `aborted` without building the workbook (Windows allows ~5 s).
- If the CSV can't be written (drive full or removed), the console shows `LOGGING FAILED: <reason>`,
  the session is marked failed, and the logger retries once a minute.

## How it reads the MW100

It sends the same requests as the Lite Monitor page, read-only:

- `GET /web/mon_lite.shtm`: group list (channels and measurement interval group per display group).
- `POST /gene.cgi?msg=FE11,<first>,<last>&opt=no-ea,tr-lf`: tag, unit and colour per channel.
- `POST /gene.cgi?msg=FF11,<meas group>,001,A300,-1,-1,1,<display group>&opt=no-ea,no-lf,tr-lf`:
  latest values, in the MW100's compressed text format (decoded as in `lt_util.js` / `lt_ff11.js`).

It never sends the Rec/Math start/stop commands.
