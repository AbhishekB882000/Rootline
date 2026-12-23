# Troubleshooting

## Serial Port Issues

### "Failed to open COMx"

- Another application (Docklight, PuTTY, Device Manager) holds the port
- Wrong port selected — use `GET /api/ports` or the Scan button to list available ports
- Port was unplugged — replug and scan again
- Verify: `pyserial` installed (`pip install pyserial`)

### "pyserial not installed"

```bash
pip install pyserial
```

Appears in the browser as an `error` WebSocket event.

### Port opens but no data

- Verify baud rate matches hardware (DLB default: **115200**)
- Check physical cable and connector
- Confirm TX/RX lines are not swapped
- Try monitoring with Docklight first to verify raw data arrives

---

## Packet Decode Issues

### No charger cards appear

- All received packets may have checksum errors (`noise` count > 0 in status)
- Cards only show after at least one **valid** (checksum-OK) packet per address
- Check `total_pkts` vs `total_errs` in `status_update`

### Checksum errors on all packets

- Baud rate mismatch — try other common rates (9600, 57600, 921600)
- Stop bits or parity mismatch — DLB default is 8N1
- Cable interference — check shielding, reduce cable length

### Correct data in raw log but `cs_ok = false`

The checksum formula is `sum(bytes[0:23]) & 0xFFFF`. If the device firmware uses a different algorithm, `packet_decoder.py:decode_packet()` needs updating.

---

## Web Dashboard Issues

### Browser does not open automatically

Open manually: `http://127.0.0.1:5000`

The auto-open uses `webbrowser.open()` which may fail in some environments.

### "No .txt files found"

The file-reader mode (`/api/watch_dir`) requires at least one `.txt` file in the *Read log folder*. Connect via serial port instead, or copy a Docklight log file to that folder.

### Socket.IO connection refused

- Ensure `app.py` is running
- Check port 5000 is not blocked by a firewall
- Verify no other process uses port 5000 (`netstat -ano | findstr :5000`)

---

## Logging Issues

### Log file not created

- Check the `log_folder` setting — the directory must be writable
- Check `data_logger.error_count` — write errors are counted silently
- The session folder `{dataRoot}\DLB\<YYYY-MM>\<session>\` is created automatically

### Log entries missing

- Verify `data_logger.is_logging` is `True` (shown in header status)
- The logger queues writes — entries appear after the queue drains, not instantly

---

## `Addressing.xlsx` Issues

### `source` shows "static fallback"

- `openpyxl` not installed: `pip install openpyxl`
- `Addressing.xlsx` not in project root
- Excel file cannot be parsed (corrupted or protected)

Check `addr_loader.status` from the `status_update` event for the error message.

### Field names show as generic names

The Excel parser strips type hints from field names: `Charging Power (uint8)` → `Charging Power`. This is expected. The original name is preserved in `FieldDef.description`.

---

## GUI (PyQt5) Issues

### `ModuleNotFoundError: No module named 'PyQt5'`

```bash
pip install PyQt5
```

### GUI window is blank / not rendering

Ensure you are running on Windows with a display. PyQt5 requires a display session and does not support headless operation.

---

## General

### `settings.json` is corrupted

Delete `settings.json` — it will be recreated with defaults on next startup.

### `__pycache__` warnings on Python version mismatch

Delete the `__pycache__` directory and re-run. Python regenerates it automatically.

```powershell
Remove-Item -Recurse -Force "<Rootline folder>\Test_Automation\DLB\__pycache__"
```
