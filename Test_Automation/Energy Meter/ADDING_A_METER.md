# Adding an energy meter model

Adding a meter is a configuration change only. You add one JSON file; the Modbus engine,
the decoder and the window stay as they are.

## 1. Get the manufacturer's register document

Use the manufacturer's own Modbus / communication protocol document for the exact model
(and variant: maps can differ between variants, e.g. Selec MFM384-C-CU vs MFM384-C-CU-MID).
Note its title, revision and where you got it. Do not copy addresses from forums or
third-party data-logger pages.

From it you need, for every value you want:

- the register address as sent in the frame (often called the "physical" or "hex" address;
  `30001` / `300001` style numbers are the Modicon notation: input register 1 = address `0x0000`);
- the number of registers and the data format (INT16, INT32, UINT32, Float, Double ...);
- the scaling (e.g. "Volt*10" means the register holds volts x 10: `scaling_factor` 0.1);
- the unit;
- the word order of multi-register values (e.g. "LSW first", "LSB on the lower address");
- which function code reads it (03 holding / 04 input), and any limit on registers per request;
- the factory serial settings (baud rate, parity, stop bits, address).

## 2. Create the file

`energy_meter/config/manufacturers/<manufacturer_folder>/<MODEL>.json`, for example
`energy_meter/config/manufacturers/schneider/PM2120.json`. Copy an existing file as a start.

```json
{
  "manufacturer": "Carlo Gavazzi",
  "model": "EM540",
  "protocol": "Modbus RTU",
  "description": "One line shown under the model selector.",
  "verification": {
    "status": "verified",
    "source": "Document title, revision, date, and the tables used",
    "urls": ["where the document came from"],
    "date_checked": "2026-11-22",
    "notes": "Anything inferred, and anything not yet checked on a real meter"
  },
  "default_communication": {
    "baudrate": 9600, "slave_id": 1, "databits": 8, "parity": "N", "stopbits": 1,
    "timeout": 1.0, "polling_interval_ms": 1000
  },
  "limits": {
    "supported_function_codes": [3, 4],
    "max_registers_per_read": 20,
    "max_gap_registers": 4
  },
  "invalid_markers": { "overflow_msw": "0x7FFF" },
  "registers": [
    {
      "parameter": "voltage_r",
      "display_name": "V L1-N",
      "function_code": 4,
      "address": "0x0000",
      "register_count": 2,
      "register_type": "input",
      "data_type": "int32",
      "byte_order": "big",
      "word_order": "little",
      "scaling_factor": 0.1,
      "unit": "V",
      "enabled": true,
      "available": true,
      "polling_group": "instant",
      "read_priority": 1
    }
  ]
}
```

### Field reference

| Field | Meaning |
|---|---|
| `verification.status` | `verified` only when every register was taken from the manufacturer's document. Anything else (`unverified`) can only be connected with **Allow unverified map (hardware check)** ticked, and is flagged UNVERIFIED MAP while connected. |
| `default_communication` | Factory settings; they load when the model is selected. Baud 300-115200, parity `N`/`E`/`O`, stop bits 1/2, data bits 7/8, timeout 0.05-10 s, polling 100-60000 ms. |
| `limits.supported_function_codes` | Read functions the meter supports (3 and/or 4). |
| `limits.max_registers_per_read` | Largest read the meter accepts (Modbus maximum 125). |
| `limits.max_gap_registers` | How many unlisted registers a merged read may span. Use 0 unless the document says every address in the range is readable. |
| `limits.request_pause_ms` | Optional, 0 to 1000, default 0. The silence the meter needs between its answer and the next request. Set it when some groups of readings show "No response" while others are valid (the EM340 needs it). |
| `invalid_markers` | Optional. `overflow_msw`: a 32-bit value whose most significant word equals this is shown invalid (overflow). `overflow_value`: the same for a whole 32-bit value. |
| `parameter` | One of the standard identifiers in `energy_meter/parameters.py` (e.g. `voltage_r`, `current_n`, `active_power`, `energy_active_import`). Each may appear once. |
| `display_name` | The meter's own name for the value (shown as the source of the reading). |
| `function_code` / `register_type` | 3 = `holding`, 4 = `input`. |
| `address` | Register address in the frame, decimal or `"0x..."`. |
| `register_count` / `data_type` | `uint16`/`int16` = 1, `uint32`/`int32`/`float32` = 2, `float64` = 4. |
| `byte_order` | Bytes inside one register: `big` (Modbus standard, MSB first) or `little`. |
| `word_order` | Registers of one value: `big` = most significant register at the lower address; `little` = least significant first. |
| `scaling_factor` | Multiplies the raw value (e.g. 0.1 for "x10"). Must be non-zero. |
| `unit` | The unit after scaling. It is converted to the parameter's standard unit: V, mV, kV / A, mA / W, kW, MW / var, VAr, kvar, kVAr / VA, kVA / Wh, kWh, MWh / varh, kvarh, kVArh / Hz / `""` for power factor. |
| `enabled` | `false` skips the register. |
| `available` | `false` = the document says this model doesn't provide it (shown as Unsupported, never read). |
| `polling_group` | Registers are only merged into one read within the same group. |
| `read_priority` | Lower numbers are read first in each cycle. |
| `unit_confirmed` | Optional, default `true`. Set `false` when the document doesn't print the unit and you had to assume one: the window shows the reading as "unit not confirmed" until someone checks it against the meter's display. |
| `note` | Optional remark kept in the file for the next person (not shown in the window). |

A value the standard list doesn't have yet? Add it to `PARAMETERS` in `energy_meter/parameters.py`
(identifier, name, category, standard unit). The window shows it automatically.

## 3. Check it

1. In the Energy Meter window press **Reload configs** (or restart). The model appears under its
   manufacturer. If the file has a problem, the model is shown as "config error" with the reason.
2. Run the tests: `.venv\Scripts\python.exe -m unittest discover -s tests`. They validate every
   file, and the simulated meter is built from your file, so the whole read path is exercised.
   Add a spot check for your model to `tests/test_configs.py` (address, type, word order of one
   or two registers, copied from the document).
3. Connect to the real meter and compare a few readings with the meter's display. Then note in
   `verification.notes` that it was checked on hardware, with the date.
