# DLB Intercharger Monitor

Runs on **Windows 10/11 only** (Python 3.12). On another OS it stops with a message saying so.

Live monitoring and commands for Exicom DLB networks: decodes the 25-byte status packets from a COM port or Docklight logs. The full specification is in [MD_Files/](MD_Files/README.md); this page covers how to run it and where the build differs from that specification.

## Run

Double-click `DLB_Testing_Launch.bat`, or launch it from the Rootline portal (**Test Automation**). The first run creates `.venv`, which needs internet, and the dashboard then opens at `http://127.0.0.1:5000`.

From `.venv\Scripts\python.exe`:

| Command | Opens |
|---|---|
| `app.py` | Web dashboard. Options: `--port`, `--no-browser` |
| `dlb_monitor_gui.py` | Desktop GUI |
| `dlb_monitor.py [file] [--no-live]` | Terminal monitor for log files |

Development server accepted: localhost-only, single user, guarded by local_only. The dashboard runs on Flask-SocketIO's Werkzeug server bound to `127.0.0.1`; `app.py` refuses any other address, and requests from other hosts get 403.

No hardware to hand? Set the COM port to `loop://` in Settings and the mode to Send/Receive. Anything you send comes straight back as received data, so sending a valid frame shows a charger card.

## Where are my files?

In your Rootline data folder: `{dataRoot}\DLB\<YYYY-MM>\<session>\`. Set or change it in the
portal under Settings. **Start logging** (or *Start logging when a port connects*) starts a session;
without a data folder nothing is logged and the page offers **Choose data folder**:

```
DLB\2026-12\DLB_COM5_2026-12-14_09-30-05_UTC+0530\
    DLB_COM5_2026-12-14_09-30-05_UTC+0530.txt   (or .csv; "_<label>" added when a label is set)
    session.json                                start, end, status, port, baud, mode, entries
```

Lines carry ISO 8601 times with the UTC offset (`2026-12-14T09:30:05.123+05:30`); the header's
start time is the same clock read as the folder name. **Stop logging** or **Disconnect** = completed,
the port lost = failed (with the reason), the console window closed or Stop from Rootline = aborted.
A write error shows **LOGGING FAILED** and marks the session failed; writing is retried once a
minute. **Open session folder** opens the current or last one.

**Read log folder** reads Docklight's `.txt` logs from the folder set as *Read log folder* in
Settings (only read, never written). There is no default: an old `log_folder` setting becomes it,
unless it pointed inside the program folder. Our own `.txt` logs can be replayed too: point it at a
session folder. Settings live in `config.json` (an old `settings.json` here is moved there once and
renamed `*.migrated`).

## Test

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

## Differences from MD_Files

| Topic | Specification | This build | Why |
|---|---|---|---|
| Folders | `D:\Automation\DLB\...` | Logs in the Rootline data folder; Docklight logs read from *Read log folder* | Nothing is written in the program folder |
| Transmit | `mode` is only described as the "operating mode" | **Monitoring mode refuses all TX**; use Send/Receive | So a monitor can't disturb a live network by accident |
| Shared state | Globals in `app.py` | `monitor_session.py`, used by web and GUI | The GUI gets the same behaviour without a second copy |
| Log file input | Inside `app.py` | `file_reader.py` | Same reason |
| Timestamps | Docklight's `dd-mm-yyyy hh:mm:ss.mmm` | ISO 8601 with the UTC offset in our logs; both formats are read | Files from different PCs and timezones sort correctly |
| `raw_entry` | One per received chunk | One per frame, plus one per run of non-frame bytes | A frame split across two chunks stays on one line |
| `status_update` | After every packet | At most 4 per second | Packets can arrive hundreds of times a second |
| Bad checksum | Skip 25 bytes | Resume at a header found inside the bad frame | A cut frame doesn't lose the good frame after it |
| Connect | Not specified | Clears cards replayed from a log file; refused the other way round | Old log data must not look live |
| Dependencies | As listed | Adds `simple-websocket` | Flask-SocketIO needs it for real WebSocket transport |

`parity_char` and `flow_control` are stored but have no effect, as pyserial has no parity replacement character and flow control is documented as unused. Docklight files are read only as `.txt`, so CSV logs can't be replayed.

Packet definitions come from `Addressing.xlsx`, with a static fallback if it's missing. Cards, the raw monitor and logs always use the built-in decoder; the workbook only supplies field definitions.

**Bytes 20–21 follow the workbook:** the specification originally said Available Grid Power (raw ÷ 10, kW); the workbook says `Dynamic_Grid_Current`, master only, raw CT/EM current. The field is now `grid_current`, shown unscaled and without a unit, and `MD_Files` was updated to match. This is a judgement call: confirm it against a real capture.

**Still unconfirmed:**
- Bytes 6–7 are read as a plain 16-bit big-endian number. The workbook says "uint32 bytes 2–1", which could mean the value needs multiplying by 256.
- Byte 22 is shown as sent. The workbook calls it "solar direction", so it may not be a simple on/off flag.
- Bytes 20–22 are labelled "master" on every card, because nothing in the packet says which charger is the master.
