# EV Simulator

Runs on **Windows 10/11 only** (Python 3.12). On another OS it stops with a message saying so.

Sets the EV simulator's Control Pilot to **12 V, 9 V or 6 V** through the custom I/O relay card.
It is a window around the same Modbus calls as `main.py`, the original console tool. `main.py` is
kept unchanged next to it.

Start it with `EV_Simulator.bat`, or with **Launch** on the portal's Test Automation page. The first
start creates `.venv` and needs internet. The Bluetooth folder must be next to this one, because
the window uses its look.

## How it talks to the card

All of this comes from `main.py`:

| What | Modbus | Used for |
|---|---|---|
| Relay register `0x0000` | FC 03 read, FC 06 write | 16 relay bits. Voltages and "Register" single relays are switched here |
| Status register `0x0001` | FC 04 read | Keep-alive every 2 s, as `main.py` does. Shown raw; its meaning isn't documented |
| Coils 0 to 15 | FC 01 read, FC 05 write | "Coil" single relays, `main.py`'s `rc` and `c <bit> <0|1>` |
| Serial port | 9600 baud, 8N1, 1 s time-out | Slave ID `0x70`. All three are editable in the window |

## Voltage map (set it up once)

`main.py` doesn't say which relays give which voltage. That depends on the wiring. The shipped
map is `ev_simulator/config/voltage_map.json` (the bench wiring, read-only). When you edit it from
the window (**Voltage map**), this PC's copy is saved to `%APPDATA%\Rootline\EVSIM\voltage_map.json`
and is used from then on; the program folder is never written. **The 12 / 9 / 6 V buttons stay disabled until their relays are set.**

1. Connect. Probe the CP against PE with the Oscilloscope tool or a meter.
2. Under **Relays, one by one**, switch relays until the CP shows 12 V, then 9 V, then 6 V. At
   each level open **Voltage map**, press **Use current relays** on that row, then **Save**.
3. When all three are measured, tick **Verified**, write how they were measured, and save. The
   header shows MAP VERIFIED from then on. If the relays of a verified map are changed later, it
   goes back to NOT VERIFIED.
4. Optional: under **If a switch fails**, choose a voltage to return to after a failed switch.
   The default is to leave the relays as they are and report them. Choose a voltage only if you
   know which state is safe for your set-up.

The simulator's relays are every bit that is on in at least one voltage. A switch changes only
those bits and keeps the card's other relays as they are.

## What a result means

- **OK**: the card accepted the write, *and* reading register `0x0000` back gives the expected
  relays.
- **FAILED**: the card didn't answer, answered with an error, or read back different relays. The
  window then shows the relays it read, or "Unknown" if it couldn't read them.

OK confirms the relays, **not the CP voltage**. Only a measurement shows the voltage.

Behaviour you can rely on:
- Nothing is switched when the tool starts or connects.
- Only one operation runs at a time, and the controls are disabled while it runs.
- **Disconnect** and closing the window leave the relays as they are, as `main.py` does when it
  quits.

## Manual test cases

**Software check (S)**: what the window and the read-back can prove.
**Hardware check (H)**: measure the CP against PE with the Oscilloscope tool or a meter. The
"Expected" column is the nominal value; take the tolerance from the Oscilloscope tool's CP tests.

| TC | Action | Expected (S) | Expected (H) |
|---|---|---|---|
| TC01 | Choose the port and Connect | Port OPEN, Card ANSWERING, Initialized YES, relays shown. No write in the log | CP unchanged |
| TC02 | Press 12 V | Log: `12V Set voltage OK`, read-back matches, big label "12 V" | CP +12 V |
| TC03 | Press 9 V | Same, for 9 V | CP +9 V (state B) |
| TC04 | Press 6 V | Same, for 6 V | CP +6 V (state C) |
| TC05 | 12 V, then 9 V | Two OK lines; only the simulator's relays change | 12 V to 9 V |
| TC06 | 9 V, then 6 V | As TC05 | 9 V to 6 V |
| TC07 | 6 V, then 12 V | As TC05 | 6 V to 12 V |
| TC08 | Disconnect | Pill "Not connected", port CLOSED, buttons disabled | Relays stay as they were |
| TC09 | While connected, unplug the USB-RS485 adapter (or switch the card off), then press 9 V | FAILED in red, with the reason. Relays "Unknown", Card NOT ANSWERING; the keep-alive reports it within about 6 s even without a click | No change |
| TC10 | Click 9 V / 6 V / 12 V quickly, several times | Each click while a switch runs is ignored, so the log never shows overlapping operations. Every finished switch is OK | Each level is clean on the scope |

## For automated tests later

`ev_simulator.controller.EvSimulator` has no GUI. Each operation returns an `OperationResult`
(ok, message, error, relays before and after, time) and never raises for a hardware problem. A
second operation started from another thread meanwhile is refused with `busy`. A future sequence
can look like this:

```python
card = RelayCard(CardSettings("COM5"))
sim = EvSimulator(card, voltage_map.load(paths.VOLTAGE_MAP_FILE))
sim.connect()
for voltage, hold_s in (("12V", 5), ("9V", 5), ("6V", 5)):
    result = sim.set_voltage(voltage)
    record(result)                 # e.g. CSV / session
    if not result.ok:
        break
    time.sleep(hold_s)
sim.disconnect()
```

## Files

| File | Holds |
|---|---|
| `main.py` | Original console tool, unchanged |
| `ev_simulator_app.py` | Entry point: logging, theme, window |
| `ev_simulator/relay_card.py` | `main.py`'s Modbus requests as functions, with one lock |
| `ev_simulator/voltage_map.py` | Which relays give 12 / 9 / 6 V: load, check, save |
| `ev_simulator/controller.py` | Operations with read-back, one at a time, no GUI |
| `ev_simulator/ui/window.py` | Window and Voltage map dialog. Modbus runs on a worker thread |
| `ev_simulator/config/voltage_map.json` | The shipped voltage map (in git, read-only) |
| `%APPDATA%\Rootline\EVSIM\voltage_map.json` | This PC's edited voltage map, if any |
| `%APPDATA%\Rootline\config.json` (`tools.EVSIM`) | This PC's last port, slave ID and baud |
| `%LOCALAPPDATA%\Rootline\Logs\EVSIM.log` | The app log (rotating) |
| `tests/` | unittest with a fake card: `.venv\Scripts\python -m unittest discover -s tests -t tests` |

## Where are my files?

In your Rootline data folder: `{dataRoot}\EVSIM\<YYYY-MM>\<session>\`. Set or change it in the
portal under Settings. **Connect** starts a session (the first time, the app asks you to choose the
data folder; without one it doesn't connect), **Disconnect** ends it:

```
EVSIM\2026-12\EVSIM_NA_2026-12-14_09-30-05_UTC+0530\
    EVSIM_NA_2026-12-14_09-30-05_UTC+0530.log   every operation, as in the window, ISO 8601 times
    session.json                                start, end, status, port, slave ID, baud rate
```

The session is `completed` on Disconnect, `failed` if the card wasn't answering or the connect
failed, and `aborted` if the window is closed while connected. If the log can't be written, the
window shows **LOGGING FAILED** and the session is marked failed. An old `ev_simulator_settings.json`
next to the program is moved to `config.json` on the first start (renamed `*.migrated`).
