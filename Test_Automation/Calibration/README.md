# Calibration

Runs on **Windows 10/11 only** (Python 3.12). On another OS it stops with a message saying so.

Calibrates an EV charger's voltage, current and active power measurements against a reference
energy meter. The PC talks to the charger over **BLE** and to the meter over **RS485 / Modbus RTU**
(USB-RS485 converter). Launch it from Rootline (**Test Automation → Calibration**) or with
`Calibration.bat`.

It follows the manual procedure in `Calibration.txt` (new gain = old gain × meter / charger
reading), and repeats it until every parameter is within the accuracy you choose.

> **Status:** tested against a simulated charger and a simulated meter only (see Tests). Nothing
> here has been run against a real charger yet. Run **Check only** on a real charger first, then a
> calibration, and compare the result with the meter.

## Setup

- **Charger:** powered, with mains on the phases to calibrate. For current and power, a load must draw
  current through the charger and through the meter's current inputs.
- **Meter:** wired as the reference on the same phases (Energy Meter tool's register maps).
- **Folders:** Calibration needs `Test_Automation\Bluetooth` and `Test_Automation\Energy Meter` next
  to it. It uses their packages instead of its own copies.
- **One BLE connection:** the charger accepts a single connection, so close the Bluetooth ATE first.

## Use

1. **Charger (BLE):** Scan, choose the charger, Connect.
2. **Energy meter (RS485):** choose the model, the converter's COM port and its settings, Connect.
   A meter with an unverified register map needs **Allow unverified map**. Check its readings against
   the meter's display before you trust them.
3. **Settings:**
   - **Phases:** Auto reads the charger's NUMBER_OF_PHASE (0x56).
   - **Accuracy type:** ±0.5 / 1 / 1.5 / 2 % or Custom.
   - **Calibrate:** which of voltage, current and active power to calibrate.
   - The limits below.
4. **Start calibration**, or **Check only** to measure and compare without writing anything.

The table shows the meter value, the charger value, the difference, the error %, the target, the
writes per parameter, the **original gain** (read at the start), the **new gain** (in bold when the run
wrote one; "no change" when the parameter already passed) and the status for each of the 9 parameters.
On a single-phase charger, Y and B show **N/A**. The Log and History tabs sit below the table: drag the
splitter handles to give either more room.

**Pause** waits between requests, never between a write and its read-back. **Stop** ends the run
after the frame in flight. **Factory defaults** writes the charger's default gains (see below). **Restore originals** writes back the gains read at the start of the
session selected in **History**, or of the current session. Each restored gain is read back too.

## What happens

1. **Identify:**
   - Phase count from 0x56 (D7: 0 single, 1 three). A different choice in Settings wins, with a warning.
   - Serial (0x4B) and firmware version (0x52).
   - The run refuses to start when the meter lacks a reference for a selected parameter.
2. **Original gains:** GET of each selected gain, saved to the session file before anything is written.
3. **Measure:** for each sample (Averaging), the meter is read, then the charger's 9 readings over BLE,
   then the meter again. The two meter readings are averaged, so the reference covers the same period.
   - If the samples spread more than the stability tolerance, it measures again, then stops.
   - If the meter has no current valid value (stale, invalid, RS485 lost), the run stops.
4. **Compare:** error % = |charger − meter| / |meter| × 100.
   - A meter value below the minimum (default 50 V, 0.5 A, 50 W) makes the parameter **NOT VALID**
     instead of dividing by a near-zero value. Apply voltage or a load.
5. **Correct:** only failing parameters, voltages first, then currents, then active power. The
   charger's power reading can depend on its voltage and current.
   - Each parameter's next gain is worked out as below, written with SET, and read back with GET.
   - A rejected write or a read-back that differs stops the run at once.
6. **Settle and measure again**, then repeat. Parameters that pass are not written again.
7. **Final verification:** an independent measurement, and a read-back of every gain.
   - Overall **PASS** only when every selected, applicable parameter is within the accuracy in that
     final measurement.
   - Otherwise **FAIL**, with each failing parameter and why.

## Calibration commands (config/charger_map.json)

| Parameter | Charger reading | Gain (High: GET 0x00 / SET 0x01) | Meter value |
|---|---|---|---|
| Voltage R / Y / B | 0x0A / 0x0B / 0x0C (…_VOLT_WITH_CAL) | 0x04 / 0x06 / 0x08 (R/Y/B_PHASE_GAIN) | voltage_r / _y / _b |
| Current R / Y / B | 0x14 / 0xA7 / 0xA9 (CURRENT_WITH_CAL_…) | 0x12 / 0x9F / 0xA1 (R/Y/B_CURRENT_GAIN) | current_r / _y / _b |
| Active power R / Y / B | 0xB0 / 0xB2 / 0xB4 (ACTIVE_POWER_WITH_CAL_…) | 0xB6 / 0xB8 / 0xBA (R/Y/B_POWER_GAIN) | active_power_r / _y / _b (kW × 1000) |

- **Where they come from:** command codes and sub-indices come from the BLE command registry. The map
  is checked against it at start-up, so a typo can't send a wrong frame.
- **What you confirmed on 2026-11-23** (the sheet doesn't say):
  - Only the **High** gain is used. The Low sub-indices 0x10 / 0x02 are never sent.
  - A gain is an **unsigned 32-bit integer**, D4 first.
  - A SET applies at once and is kept over a power cycle.
  - Readings are big-endian floats, with power in **W**.
- **Factory default gains** (given on 2026-11-23, `default` in the map):

  | Gain | Default | | Gain | Default |
  |---|---|---|---|---|
  | R / Y / B voltage (0x04 / 0x06 / 0x08) | 0x250B41B3 / 0x2518CB47 / 0x2514C9B2 | | NE voltage (0xA5) | 0x249CA204 |
  | R / Y / B current (0x12 / 0x9F / 0xA1) | 0x0B7951EC / 0x0B8FF54F / 0x0B8BCE2F | | Ext CT (0xA3) | 0x00053000 |
  | R / Y / B power (0xB6 / 0xB8 / 0xBA) | 0x1B720086 / 0x1B87A3D3 / 0x1B7EEDF9 | | | |

  They are used four ways:
  - When the original gains are read, the log shows how far each one is from its default, with a warning
    beyond **Max from default**.
  - No write may take a gain further than that from its default.
  - **Factory defaults** writes them back for the applicable phases, each read back. The current gains are
    saved in the session first, so **Restore originals** can undo it.
  - The NE voltage and Ext CT gains are not calibrated. They are only read at the start of a run, compared
    with their defaults, and listed in the report.
- **Single-phase meter:** with a single-phase charger, Active Power R may use the meter's total active
  power when the meter has no per-phase value.
- **Other chargers or parameters:** add them in `config/charger_map.json`. The engine doesn't change.

## The correction

```
factor   = meter / charger                 (Calibration.txt: DMM / debug)
step     = 1 + (factor − 1) × damping      (damping 1, halved after an overshoot or a worse error)
step     = limited to 1 ± max step per write (default 10 %)
new gain = round(old gain × step)          (1 .. 0xFFFFFFFF)
```

The gain is not written when:
- the change from the original gain would be more than the max total change (default 25 %);
- the charger reads 0;
- the charger and the meter have opposite signs (for example a reversed CT).

**Convergence:**
- Every write is counted per parameter, and every correction round for the whole charger.
- A parameter whose error gets worse twice in a row, or that isn't within the accuracy after the
  maximum number of writes, gets no more corrections. The run then ends with FAIL for it.
- Rounds stop at the maximum number of iterations.
- Nothing loops forever, and nothing is written on unstable or invalid readings.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| Accuracy type | ±1 % | PASS limit for every parameter |
| Max iterations | 10 rounds | correction rounds for the whole charger |
| Max per parameter | 6 writes | |
| Averaging | 3 samples | readings averaged per measurement |
| Sample interval | 1 s | |
| Settle after write | 3 s | wait before measuring again |
| Stability | 1 % | largest spread of the samples |
| Max step per write | 10 % | |
| Max total change | 25 % | from the original gain |
| Max from default | 30 % | no gain is ever written further than this from the factory default |
| Min. voltage / current / active power | 50 V / 0.5 A / 50 W | below this the parameter is NOT VALID |

## Where are my files?

In your Rootline data folder: `{dataRoot}\CAL\<YYYY-MM>\<session>\`. Set or change it in the
portal under Settings. Each job (calibration, accuracy check, restore, factory defaults) is one
session; it starts when the job starts (the first time, the app asks you to choose the data folder;
without one nothing starts):

```
CAL\2026-12\CAL_AA-BB-CC-DD-EE-FF_2026-12-14_09-30-05_UTC+0530\
    CAL_AA-..._UTC+0530.json   the calibration record, written after every change
    CAL_AA-..._UTC+0530.csv    the report (calibration and check), written when the run ends
    CAL_AA-..._UTC+0530.pdf
    session.json              start, end, status, mode, job, charger serial
```

The device part is the charger's Bluetooth address (`SIM` in simulation mode); the serial the run
reads is added to `session.json` as `chargerSerial`. The record holds:

- the original gains and every write (old gain, new gain, factor, the error before it);
- the readings, the settings, the result and the log.
- It's what **Restore originals** uses, even after a crash.

The session is `completed` when the job ends with PASS, FAIL or RESTORED (the verdict is in the
record and the summary), `failed` on ERROR or if the record can't be saved (**LOGGING FAILED** in
the window), and `aborted` when stopped or when the window is closed during a run. A run left
`running` by a crash is marked `aborted` the next time History is loaded.

**History** → Export writes the report again into the session's folder (`<stem>_2.csv`, ...).
**Open session folder** opens the selected one. Records from before Rootline 1.0
(`sessions\calibration_*.json` next to the program) are still listed and can still be restored;
their reports go to `{dataRoot}\CAL\legacy\`. An old `calibration_settings.json` is moved to
`config.json` on the first start (renamed `*.migrated`).

Simulated sessions are marked **SIMULATION** everywhere and can't be restored to a real charger.

## Simulation mode

Tick **Simulation mode** before connecting.
- **Charger:** a simulated charger answers the same frames. Its gains start 0.8–5.2 % off, and its
  readings follow its gains.
- **Meter:** the SIM port is the Energy Meter tool's simulated meter, built from the chosen register
  map with the same true values.
- **Faults:** unstable, reject_write, readback_mismatch, disconnect, no_effect (never converges) and
  no_load (zero current).

Nothing reaches real hardware in this mode.

## Tests

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests
```

36 tests, all against the simulated charger and meter, which starts at the factory default gains.
They are not hardware tests.

| Area | What is covered |
|---|---|
| Formula and map | The formula against Calibration.txt; the limits; settings validation; the map against the registry; the formats |
| Calibration | Three-phase (all 9 parameters); single-phase (R only, with the 1-phase meter fallback); accuracies 0.2 / 0.5 / 1 / 1.5 / 2 %; untouched passing parameters; voltage only; noisy readings; Check only; phase override |
| Failures | No load (NOT VALID); unstable readings; rejected write; read-back mismatch; BLE link drop; meter lost; never converging; the total limit; meter without a needed value; Stop; Pause; Restore |
| Factory defaults | The default values; the limit from the default; Factory defaults on three- and single-phase chargers; NE and Ext CT read but never written; an original gain far from its default is flagged |
| Records and window | Session file, CSV, PDF and history; the reference meter adapter; the window end to end (connect, calibrate to ±0.5 %, reports, restore) |

## Layout

```
Calibration.bat, calibration_app.py   launcher and entry point
calibration/
  paths.py          folders; puts ../Bluetooth and ../Energy Meter on the import path
  config/charger_map.json   commands, sub-indices, formats, meter values, minimums
  mapping.py        loads and checks the map against the BLE command registry
  engine.py         identify, measure, compare, correct, converge, verify (a CommandService job)
  reference.py      the reference meter (Energy Meter's MeterService and register maps)
  simulation.py     the simulated charger and the matching meter values
  session.py        session record (in the Rootline session folder), history, CSV and PDF reports
  ui/window.py      the window
tests/
```

Reused, not copied:
- **BLE link:** the Bluetooth tool's `BleController` and `ServiceBridge`.
- **Command handling:** the registry and codec.
- **Request handling:** `CommandService` (one request at a time, timeouts, link-drop detection).
- **Meter:** the Energy Meter tool's register maps, `MeterService` and `SimulatedMeter`.

## Still to confirm on hardware

- A first real run: the gain format (integer) and the persistence you confirmed. Check the gains still
  read the same after a power cycle.
- That the charger's readings respond to its High gain as `reading ∝ gain`.
  - If a gain behaves differently, the run reports it as not converging. It does not keep writing.
- The power unit (W) of 0xB0 / 0xB2 / 0xB4.
  - A W/kW mix-up shows as a ~99.9 % error, which the 25 % total limit refuses to correct.
