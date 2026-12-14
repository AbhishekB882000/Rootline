# Energy Meter

Runs on **Windows 10/11 only** (Python 3.12). On another OS it stops with a message saying so.

Reads an energy meter over **RS485 / Modbus RTU** through a USB-RS485 converter, and shows the
readings live. It is launched from Rootline (**Test Automation → Energy Meter (Modbus RTU)**) or
with `Energy_Meter.bat`. It is meant to become the reference measurement for the EVAC charger
calibration jig, so the communication, decoding and data layers work without the window.

## Supported meters

Register maps are JSON files in `energy_meter/config/manufacturers/`. A map can be connected
only if it was taken from the manufacturer's document (`verification.status: verified`).

| Model | Status | Source |
|---|---|---|
| Carlo Gavazzi EM112 (1-phase) | Verified | EM100 / ET100 Series Communication Protocol, Version 2 Rev. 14, Table 2.4-1 (EM112 = ID codes 104 / 102) |
| Carlo Gavazzi EM340 | Verified | EM300 / ET300 Series Communication Protocol, Version 2 Rev. 13, Table 2.4-1 (EM340 = ID code 341) |
| Carlo Gavazzi EM530 (CT, AV5) | Verified | EM530-EM540 Modbus Communication Protocol, V1.9 (2024-10-30), Table 4.1; V1.3 from Carlo Gavazzi lists the same addresses |
| Carlo Gavazzi EM540 | Verified | Same document and map as the EM530 |
| Selec EM2M-1P-C-100A (1-phase) | Verified, **power units not confirmed** | OP INST EM2M-1P-C-100A, OP639-V03, page 2 ("Float (Swapped)"). The list prints no units: power is assumed kW / kVAr / kVA and shown as "unit not confirmed" |
| Selec EM4M-3P-C-100A | **Unverified** (can be checked) | Addresses from the MID variant's manual OP3170-V01, which doesn't state the float register order. On 2026-11-23 the register order check on a real meter found high register first (26 of 26 readings in range, 50.10 Hz) and the map was changed to that. Compare with the display, then mark it verified |
| Selec MFM384-C-CU-MID | Verified | OP INST MFM384-C-CU-MID, OP800-V01, page 5 register list (float, LSB register first) |
| Selec MFM384-C-CU | **Unverified** (can be checked) | OP2042-V01 lists the addresses, but not the word order of the floats |
| Selec MFM383A | **Unverified** (no registers) | No official Selec register list found |
| Selec MFM376 | **Unverified** (no registers) | Selec's manual (OP506-V03) is listed but the download couldn't be read |

**Checking an unverified map on a real meter.** Tick **Allow unverified map (hardware check)** and
connect. The header shows **UNVERIFIED MAP**. Compare voltage, current and power with the meter's
display. If they agree, set `"status": "verified"` in the model's JSON file and note in
`verification.notes` what you checked and when.

**Readings that look like garbage** (e.g. 1e-40 or 4e9 instead of 230) mean the two registers of
each value are the other way round. Several Selec manuals (EM4M, MFM384-C-CU) don't state the
order. While connected, press **Check now** in **Register order check**. It decodes the words the
meter last sent in all four byte / word orders, and only one of them gives a frequency of 40–70 Hz,
voltages of 20–1000 V and power factors within ±1. It sends nothing extra. **Use this order**
writes that order into the model's JSON file, keeping the old file as `<model>.json.bak`, notes
the evidence in `verification.notes`, and reconnects. The map stays unverified: compare the
readings with the display, then set `"status": "verified"`. If no order gives a sensible frequency,
the check says so: then the addresses or the function code are wrong, not only the order.

**Readings marked "unit not confirmed"** (the unit shows with a `?`) come from registers whose
unit the manual doesn't print. Compare one with the display (e.g. 2.3 on the meter against 2.3
here means kW is right; 2300 means W). Then set `"unit"` correctly and remove
`"unit_confirmed": false` from that register.

Points to know:

- The MFM384 family has variant-specific maps: the C-CU-MID and C-CU manuals differ (e.g. Max
  demand registers, kWh registers). Only the C-CU-MID map is verified.
- The Selec manual gives `3xxxx` addresses but no function code: function code 04 (input
  registers) is inferred from that, and the units follow the parameter names (kW1, Total kWh ...).
- Gavazzi: INT32 values are LSW first; the request tables allow 20 registers per read; the
  EM340 has no neutral current (only the ET series and EM330 provide `An`).
- No map has been checked against a physical meter yet. See `verification.notes` in each file.

To add a model, see [ADDING_A_METER.md](ADDING_A_METER.md).

## Use

1. Choose the manufacturer and model. Its documented communication defaults load (all current
   models: 9600 baud, 8 data bits, no parity, 1 stop bit, slave ID 1).
2. Choose the converter's COM port (**Refresh** looks again), adjust the settings if the meter was
   configured differently, and **Connect**. Settings can only be changed while disconnected and
   are checked before connecting.
3. **Live Data ▾** chooses which readings are shown. It only changes the display: every parameter
   keeps being read. Select all / Deselect all are at the top. The choice is remembered per model.
4. Each reading shows its validity:

   | Validity | Meaning |
   |---|---|
   | Valid | Read in the last few cycles while communication is up |
   | Stale | The last good value, shown greyed: too old, or communication is down. Not a current reading |
   | Invalid | The last read failed (Modbus exception, overflow, bad value); no value is shown |
   | Unsupported | The model doesn't provide it |
   | No data | Not read yet |

   Nothing is ever shown as 0 when it wasn't read.
5. **Diagnostics** shows the connection, counters, success rate, latency, cycle time and the last
   error. **Export measurements** saves the current readings (the standard data structure) as
   `measurements.json` in the session folder.
6. **Raw Modbus monitor** lists every request and response in hex, with function code, address,
   register values, CRC check and result. Errors only, Pause view, Clear. The monitor shows the
   last exchanges only; every exchange is already in the session CSV (see below). **Open session
   folder** opens it.

**SIM port:** a simulated meter inside this program, for trying the tool without hardware. It is
marked SIMULATED METER in the header. Its fault menu (no answer, CRC error, short frame, wrong
slave, Modbus exception, unplugged) shows how each error is handled. A slave ID different from the
model default makes the simulated meter stay silent, like a wrong ID on a real bus.

## Where are my files?

In your Rootline data folder: `{dataRoot}\EMETER\<YYYY-MM>\<session>\`. Set or change it in the
portal under Settings. **Connect** starts a session (without a data folder the window offers
**Choose data folder** and doesn't connect), **Disconnect** ends it:

```
EMETER\2026-12\EMETER_COM5-A1_2026-12-14_09-30-05_UTC+0530\
    EMETER_COM5-A1_2026-12-14_09-30-05_UTC+0530.csv   every Modbus exchange, written as it happens
    measurements.json                                  Export measurements (measurements_2.json, ...)
    session.json                                       start, end, status, model, port, slave ID, counters
```

The device part is `<COM port>-A<slave ID>` (`SIM-A1` for the simulated meter). The session is
`completed` on Disconnect, `failed` if the port couldn't be opened, and `aborted` if the window is
closed while connected. Settings the program refuses before opening the port (an unusable map, no
COM port) don't create a session. If the CSV can't be written, the window shows **LOGGING FAILED**
and the session is marked failed. An old `energy_meter_settings.json` next to the program is moved
to `config.json` on the first start (renamed `*.migrated`).

The meter maps in `config/manufacturers/` are shipped files. **Apply** in the register order check
rewrites the model's map (keeping a `.bak`): it is a change to the map, not test data.

## Errors and recovery

| Problem | What you see |
|---|---|
| Wrong COM port, converter unplugged before connecting | "COMx does not exist. Is the USB-RS485 converter plugged in?" |
| Port used by another program | "COMx is in use by another program" |
| Meter off, wrong slave ID, baud rate or parity | Timeouts or CRC errors in the monitor; after 2 failed cycles "Communication error"; values turn stale |
| CRC error, short frame, answer from another slave, wrong byte count | Rejected; shown in the monitor with the reason |
| One lost or damaged answer while the meter is otherwise answering | That request is sent once more; both attempts are in the monitor and the counters. If the second fails too, its readings turn invalid |
| Some groups of readings valid, others "No response" | The meter may need a pause between requests: `limits.request_pause_ms` in its JSON (set for the EM340) |
| Register the meter refuses (exception 02) | That read is split into single-register reads, so the other values keep working |
| Converter unplugged while polling | "Reconnecting…"; the port is reopened after 1, 2, 5, 10, 30 s (then every 30 s) |

Recovery is controlled. After 5 cycles without any valid answer, or when the port vanishes, the
port is closed and reopened on that schedule. After 10 failed attempts polling stops ("Stopped":
check the wiring and settings, then Connect). Polling resumes on its own after a successful
reconnect.

## Architecture

```
Energy_Meter.bat            launcher (creates .venv on first run)
energy_meter_app.py         entry point
energy_meter/
  parameters.py             standard parameter identifiers, categories and units
  config/loader.py          loads + validates the JSON maps (never starts on an invalid map)
  config/manufacturers/     one JSON per model
  communication/
    modbus_rtu.py           FC 03/04 request, CRC-16, response validation (raw bytes kept)
    transport.py            COM port listing, pyserial RS485 transport
    planner.py              groups registers into as few reads as the meter allows
  decoders/register_decoder.py   uint16/int16/uint32/int32/float32/float64, byte + word order, scaling, units
  services/
    meter_service.py        the polling thread, recovery, validity
    measurement.py          the standard data structure (Measurement, MeterSnapshot)
  diagnostics/communication_logger.py   counters + raw monitor + the session CSV rows
  diagnostics/register_order.py         register order check (which byte / word order fits the replies)
  simulator/simulated_meter.py          simulated Modbus RTU meter (tests and the SIM port)
  app.py                    window back end (pywebview bridge, settings)
  ui/index.html             the window
tests/                      unittest suites
```

- Modbus framing is done in `modbus_rtu.py` on top of pyserial rather than with a Modbus library,
  so the monitor shows the exact bytes and the reason a response was rejected.
- One thread owns the port, so requests never overlap. The window polls the state every 0.5 s and
  never blocks communication.
- No meter-specific address, type, scaling or byte order exists outside the JSON files.

### For the calibration jig

```python
from energy_meter.config import loader
from energy_meter.services.meter_service import MeterService

cfg = next(c for c in loader.load_all() if c.key == "carlo_gavazzi/EM540")
meter = MeterService(cfg, cfg.communication, "COM5")
meter.start()
snap = meter.snapshot()
v_r = snap.value("voltage_r")        # None unless it is a current, valid reading
data = snap.grouped()                # per-phase V and I, powers, PF, Hz, energy, comm status, freshness
meter.stop()
```

Every `Measurement` has the parameter identifier, name, value, unit, timestamp, validity, and the
source manufacturer and model.

## Tests

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests
```

- **Pure tests:** CRC and framing, response validation, the decoder (every type, byte and word
  order, scaling, units, overflow markers), the planner, and config validation (all shipped files,
  plus every kind of invalid file).
- **Simulated tests** (`test_service_simulated.py`) run the real engine against the simulated
  meter. They cover each verified model's decoded values, continuous polling without overlap, the
  standard data structure, and the faults above. They also cover recovery after an unplug, giving
  up, a wrong COM port, settings validation, switching models, and Live Data changes during
  polling.
- These are not hardware tests: they prove the engine against meters built from the same JSON
  files. A meter's map is proven only by connecting the real meter.
