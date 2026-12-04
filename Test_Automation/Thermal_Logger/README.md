# MW100 Thermal Logger

Logs the live channel values of a Yokogawa MW100 data acquisition unit (the values shown on its
**Lite Monitor** page, `http://<ip>/web/mon_lite.shtm`) into an Excel workbook while a test runs.

## Run

Double-click `Thermal_Logger.bat` (or **Launch** on the Test Automation page). The first launch
creates `.venv` and installs `requests` and `openpyxl`.

It asks for:

| Question | Default |
|---|---|
| Logger IP address | `192.168.1.100` |
| Display group (1-18) | `1` (the group selected on the Lite Monitor page) |
| Sampling interval, seconds | `1` |

Press Enter to keep the value in brackets; answers are remembered in `thermal_logger_settings.json`.
Stop with **Ctrl+C**: rows not yet written are saved first.

Command line, no questions: `Thermal_Logger.bat --ip 192.168.1.100 --group 1 --interval 5`
(also `--outdir <folder>`, `--save-every <s>`).

## Output

`logs\thermal_log_YYYY-MM-DD.xlsx`, one workbook per day, one row per sample:

| Timestamp | CH001 phase in (°C) | CH002 phase out (°C) | … | Alarms |
|---|---|---|---|---|

- Column names are the channel tags and units configured on the MW100.
- **Alarms** lists active alarms, e.g. `CH006:H1` (alarm level 1, high), and is shaded.
- Over-range and burnout show as `+Over`, `-Over` or `Error`.
- If the channel set of the group changes, logging continues in a new sheet of the same workbook.

The workbook is saved every 5 s. While it is open in Excel it is locked: new rows are kept in
memory and written once Excel closes the file. To watch mid-run, open a copy.

## How it reads the MW100

It sends the same requests as the Lite Monitor page, read-only:

- `GET /web/mon_lite.shtm`: group list (channels and measurement interval group per display group).
- `POST /gene.cgi?msg=FE11,<first>,<last>&opt=no-ea,tr-lf`: tag, unit and colour per channel.
- `POST /gene.cgi?msg=FF11,<meas group>,001,A300,-1,-1,1,<display group>&opt=no-ea,no-lf,tr-lf`:
  latest values, in the MW100's compressed text format (decoded as in `lt_util.js` / `lt_ff11.js`).

It never sends the Rec/Math start/stop commands.
