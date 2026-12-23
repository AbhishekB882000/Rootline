# Data Logging

The `DataLogger` class (`logger.py`) writes all serial traffic to disk in TXT or CSV format.

---

## Starting a Log Session

Via REST:

```http
POST /api/log/start
```

The logger uses the current settings for folder, base filename, and format. The timestamp is appended automatically so each session gets a unique file.

Via Python:

```python
from logger import DataLogger

logger = DataLogger()
logger.start(
    folder   = r"{dataRoot}\DLB\<YYYY-MM>\<session>",   # the session folder
    filename = "dlb_log",
    fmt      = "TXT"     # or "CSV"
)
```

---

## Stopping

```python
logger.stop()
```

Or via REST: `POST /api/log/stop`

---

## Output File Naming

```
{filename}_{YYYYMMDD_HHMMSS}.{txt|csv}
```

Example: `dlb_log_20260826_124500.txt`

---

## TXT Format

```
# DLB Monitor Log — started 2026-08-26T12:45:00
# Format: Timestamp  [DIR]  HEX_bytes  PacketName  field=value ...

26-08-2026 12:45:01.123  [RX]  AA BB CC 01 1E 03 00 64 00 04 ...  |  DLB Status Packet  |  addr=1  chg_pwr=30  actual_pwr=25.0  gun=CHARGING  ...
26-08-2026 12:45:02.000  [TX]  AA BB CC FF 00 00  |  Poll All
26-08-2026 12:45:02.100  [RX]  AA BB CC 02 0F 03 ...  |  DLB Status Packet  |  addr=2  ...
```

Columns:
1. Timestamp (`DD-MM-YYYY HH:MM:SS.mmm`)
2. Direction (`[RX]` or `[TX]`)
3. HEX bytes (space-separated)
4. Packet name (optional, after `|`)
5. Decoded fields (optional, after second `|`, `key=value` pairs)

---

## CSV Format

```csv
Timestamp,Direction,HEX,Packet Name,Decoded
26-08-2026 12:45:01.123,RX,AA BB CC 01 1E 03 ...,DLB Status Packet,"{""addr"": 1, ""chg_pwr"": 30, ...}"
26-08-2026 12:45:02.000,TX,AA BB CC FF 00 00,Poll All,{}
```

The `Decoded` column is a JSON-encoded dict.

---

## Threading

`DataLogger` uses a `queue.Queue` internally. `log_raw()` is non-blocking — it just enqueues the entry. A background `data-logger` thread drains the queue and writes to disk, so serial decode never waits on I/O.

```python
def log_raw(self, timestamp, direction, raw_bytes, packet_name="", decoded=None):
    if not self.is_logging:
        return
    self._queue.put((timestamp, direction, raw_bytes, packet_name, decoded or {}))
```

---

## Log Folder

Default: the session folder `{dataRoot}\DLB\<YYYY-MM>\<session>\` in the Rootline data folder (README: "Where are my files?").

The folder is created automatically if it does not exist.

Open the folder from the web UI (Log → Open Folder button) or via REST: `POST /api/log/open`.

---

## Docklight Log Files (Input)

The system also reads Docklight-generated `.txt` log files as input. These have the format:

```
DD-MM-YYYY HH:MM:SS.mmm [RX] - AA BB CC ...
```

The file-reader thread (`_file_reader_thread`) processes historical files first, then live-tails the newest. Start it via `POST /api/watch_dir`.

---

## Status Properties

```python
logger.is_logging    # bool — currently writing
logger.entry_count   # int — entries written this session
logger.error_count   # int — write errors
logger.log_filename() # str — current file name only (not full path)
```
