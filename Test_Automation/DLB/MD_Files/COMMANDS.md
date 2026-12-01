# Command Scheduler

The `CommandScheduler` manages a list of named serial commands. Commands can be sent once or on a repeating interval.

---

## Command Object

```python
@dataclass
class Command:
    name:         str           # display name
    fmt:          str           # "HEX" or "ASCII"
    data:         str           # "AA BB CC 01" or plain ASCII text
    interval:     float         # seconds between sends (0 = one-shot only)
    use_checksum: bool          # append DLB 2-byte checksum to payload
    id:           str           # auto-generated 8-char UUID prefix
```

### `fmt` values

| Value | Interpretation |
|---|---|
| `"HEX"` | `data` is a space-separated hex string, e.g. `"AA BB CC 01 00"` |
| `"ASCII"` | `data` is plain text, encoded as `ascii` with `replace` error handling |

### `use_checksum`

When `True`, `to_bytes()` appends a 2-byte big-endian checksum:

```python
cs = sum(payload) & 0xFFFF
payload += bytes([cs >> 8, cs & 0xFF])
```

This matches the DLB packet checksum format (bytes 23–24 of a 25-byte frame).

---

## CommandScheduler API

```python
scheduler = CommandScheduler(
    send_fn=serial.send,               # callable(bytes) -> bool
    sent_callback=on_sent              # optional: called after each TX
)
```

| Method | Description |
|---|---|
| `add(cmd)` | Add a command; returns its `id` |
| `remove(cmd_id)` | Delete a command and cancel any active timer |
| `update(cmd)` | Replace a command; if it was running periodically, restart it |
| `send_once(cmd_id)` | Transmit immediately, regardless of interval |
| `start_periodic(cmd_id)` | Start repeating TX at `cmd.interval` seconds |
| `stop_periodic(cmd_id)` | Cancel the timer; command stays in the list |
| `stop_all()` | Cancel all active timers |
| `is_periodic(cmd_id)` | `True` if currently running periodically |
| `to_list()` | Serialize all commands to a list of dicts (for `settings.json`) |
| `from_list(data)` | Restore commands from a saved list |

---

## Adding a Command (via REST)

```http
POST /api/commands
Content-Type: application/json

{
  "name":         "DLB Poll",
  "fmt":          "HEX",
  "data":         "AA BB CC FF 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00",
  "interval":     1.0,
  "use_checksum": false
}
```

Then start it:

```http
POST /api/commands/a1b2c3d4/start
```

---

## Periodic Timer Internals

Periodic commands use chained `threading.Timer`:

```
start_periodic(id)
  └─ _schedule(id, interval)
        └─ Timer(interval, _fire)
              └─ _fire():
                    send_once(id)
                    if still in _timers:
                        Timer(interval, _fire)  ← reschedule
```

Calling `stop_periodic()` removes the id from `_timers`, causing `_fire` to not reschedule after the current tick completes.

---

## Sent Callback

The `sent_callback` receives `(name: str, payload: bytes)` after each successful TX:

```python
def on_cmd_sent(name: str, payload: bytes):
    tx_count += 1
    ts = datetime.now().strftime(...)
    data_logger.log_raw(ts, "TX", payload, name, {})
    socketio.emit("raw_entry", {...})
```

---

## Checksum Example

For a 23-byte payload `AA BB CC 01 1E 03 00 64 00 04 00 FA 0A 05 00 00 03 00 12 00 00 64 00`:

```python
cs = sum([0xAA, 0xBB, 0xCC, 0x01, 0x1E, ...]) & 0xFFFF
# e.g., cs = 0x0A3C
payload += bytes([0x0A, 0x3C])
# Final 25-byte frame: AA BB CC 01 1E 03 00 64 00 04 00 FA 0A 05 00 00 03 00 12 00 00 64 00 0A 3C
```
