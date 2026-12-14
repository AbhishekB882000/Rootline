# EVAC Test Case Suite: guide for writing test cases

This file goes with **`EVAC_Test_Case_Suite.xlsx`** (same folder). It explains why the workbook is
built this way, what each column means, the exact dropdown values, the bench and the chargers being
tested, and the reference values to use. Read it fully before you write any test case.

**Your task (Claude):** write EVAC test cases that fit this workbook exactly, at the level of detail
of the two reference rows **TC_01** and **TC_02** (section 9). Use only the dropdown values listed in
section 5. Never write to an AUTO column. Return the rows in the format of section 10.

---

## 1. Why this workbook exists

EVAC is the test automation for Exicom AC EV chargers. It has a catalogue of test cases. Some are
automated in **EVAC Testing**, a Python tool that drives the bench instruments; others are manual.
This workbook is the single place where every test case is documented: what is tested, why, how it is
executed step by step, what result is expected, and which hardware, software and instruments it
needs.

Goals of the format:

- **One row = one complete test case.** A reader who has never seen the test can run it from the row
  alone. No "as above" and no "same as TC-05" (a dependency goes in Remarks).
- **Little typing.** Most cells are dropdowns or ✓ ticks. Free text is only used where thinking is
  needed (Title, Description, Additional Preconditions, Expected Result, notes, Remarks).
- **Machine-readable.** Fixed dropdown values and ✓ columns let the suite be filtered (all OCPP tests,
  all tests that need the oscilloscope, all Partial-automation tests) and turned into EVAC automation.
- **The same ID as EVAC.** `TC_01` in the workbook is `TC_01_Start_Stop_Session` in the EVAC
  catalogue (`catalogue/test_catalogue.yaml`).

---

## 2. The system under test

### 2.1 Charger variants (from the EVAC catalogue)

| Variant | MCU | Phases | Max A | Gun A | BLE | Wi-Fi | Ethernet | 4G/SIM | RFID | Buzzer | Weld detect | EPO | DLB | OCPP | RMS |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| SPIN_AIR_HC | STM32H7 | 1 / 3 | 32 | 32 | ✓ | ✓ | – | ✓ | ✓ | ✓ | – | – | ✓ | ✓ | ✓ |
| SPIN_AIR_LC | STM32H7 | 1 / 3 | 32 | 32 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| SPIN_AIR_NAND | STM32H7 | 1 / 3 | 32 | 32 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | – | ✓ | ✓ | ✓ |
| SPIN_AIR_GD | GD32 | 1 / 3 | 32 | 32 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | – | ✓ | ✓ | ✓ |
| SPIN_FREE_13A / 16A / 32A | TM4C | 1 | 13 / 16 / 32 | 20 / 20 / 32 | – | – | – | – | – | – | – | – | – | – | – |

When a test applies only to some variants (EPO, weld detection, 3-phase, no BLE on SPIN FREE...), say
so in **Additional Preconditions** or **Remarks**.

### 2.2 Two charger types (column "Applicable Charger Type")

- **Start / Stop:** the session needs a start (BLE 0x3C, RFID card or OCPP RemoteStart). The CP PWM
  appears only after the start and stops after the stop.
- **Plug & Play:** always authorised. The PWM appears by itself when the EV is plugged in (CP 9 V,
  state B) and the session ends when the EV is unplugged (12 V, state A). There is no start or stop
  command. Some session reads may not be answered over BLE (for example a BM70 board with firmware
  35.34.3.3 does not answer 0xA7 or 0xE1).
- **Both:** the test applies to both. If the steps differ, mark the differing steps
  "Start / Stop only:" or "Plug & Play:" (see TC_01).

In EVAC the type is set per bench profile: `cfg.session_mode` = `start_stop` or `plug_and_play`.

### 2.3 Interfaces of the charger

| Interface | What it is | How the bench reaches it |
|---|---|---|
| Control Pilot (CP) | IEC 61851-1 PWM signalling with the EV: states A–F, duty = advertised current | IO card sets the EV side; oscilloscope CH1 measures |
| Power path | Relays, energy meter IC, RCD (6 mA DC / 30 mA AC), NTC temperature | CAN load, energy meter, leakage injector, IO board |
| BLE | Command protocol `10 AC <code> <sub> D0 D1 D2 D3`, Microchip transparent-UART service (`49535343-…`) | PC Bluetooth (EVAC) or the Exicom mobile app |
| Debug UART | Boot log, state and alarm lines, 115200 8N1 | USB-serial lead (COM3 on the bench) |
| OCPP 1.6J | WebSocket to a CSMS (ws / wss; security profiles 0, 1, 2) | EVAC built-in mock CSMS, port 9000 |
| RMS | MQTT over TLS to `charger-iot.spinrms.com:8883`, topics `rms/dev/ac/<serial>|<MAC>/…` | EVAC RMS client, MQTTX |
| Network | Wi-Fi (2.4 GHz), Ethernet, 4G SIM | PC mobile hotspot (Wi-Fi), SIM + Cloudflare tunnel |
| HMI | RFID reader, LED ring, buzzer, LCD (some variants) | RFID cards, visual / operator check |

---

## 3. The bench and EVAC Testing

### 3.1 Instruments (EVAC instrument name → what it is)

| EVAC instrument | Device / connection | Automated today? |
|---|---|---|
| `ev` | **IO card** (custom relay card = EV simulator) on RS485 #1, USB-RS485 COM5, Modbus slave 0x70, 9600 8N1. Sets CP 12 V (A), 9 V (B), 6 V (C) | Yes |
| `scope` | **Keysight DSOX1204A** over USB (VISA). CH1 = CP (to PE), CH2 = output voltage, 1:1 probe | Yes |
| `ble` | PC Bluetooth → charger BLE (BM70 module) | Yes |
| `uart` | USB-serial on the charger debug UART, COM3, 115200 | Yes |
| `modbus` | Energy meter Selec EM4M-3P-C-100A on RS485 #2 | Yes (needs a COM port) |
| `load` | CAN electronic load via IXXAT (Load_Sim) | Yes |
| `csms` | Built-in mock OCPP 1.6J CSMS, port 9000 (Wi-Fi: hotspot address; SIM: Cloudflare tunnel `wss://…trycloudflare.com/ocpp`) | Yes |
| `rms` | RMS MQTT client, broker `charger-iot.spinrms.com:8883`, certificates in `Prod_RMS_Certs` | Yes |
| `net` | Windows mobile hotspot (2.4 GHz) for the charger's Wi-Fi | Yes |
| `prog` | ST-Link (STM32CubeProgrammer CLI) | Yes |
| `leak` | Leakage (RCD) injection | **Manual** (operator prompt) |
| `io` | IO board: PE break, aux short, NTC open / short | **Manual** (board not built yet) |
| `mains` | Mains switch / power cut | **Manual** |
| `acsrc` | Programmable AC source (over / under voltage) | **Manual** (not available yet) |

So a test that needs leakage injection, PE break, NTC faults, a mains cut or an AC source is
**Partial** (or **No**) for automation today. Say which steps are manual, and why, in Remarks.

### 3.2 How EVAC treats results

- **PASS:** every step completed and every judge (limit) passed.
- **FAIL:** a measured value is outside its limit.
- **ERROR:** a step could not be done (instrument not answering, BLE not answering, CP trace clipped).
- **NOT RUN:** a required instrument or config value is missing.
- When there is no agreed limit yet, values are **recorded only** (Pass / Fail Basis = "Recorded only (no limit yet)").

---

## 4. The workbook

### 4.1 Sheets

| Sheet | Purpose |
|---|---|
| **Instructions** | How to fill in a row, colour legend, column guide, and the **next free Test Case ID** (cell B3) |
| **Test Cases** | One row per test case. Row 1 = group bands, row 2 = column headers, data from **row 3** (TC_01 = row 3, TC_02 = row 4). 1000 rows are prepared. |
| **Lists** | The source of every dropdown. Add a value at the bottom of its column and the dropdowns pick it up. |

### 4.2 Columns of "Test Cases"

`IN` = you fill it in. `AUTO` = a formula fills it; **never write to it**.

| Col | Header | Type | How to fill |
|---|---|---|---|
| A | Test Case ID | IN, text | `TC_<NN>`, the next number (TC_03, TC_04 ...). Unique, never reused or renumbered. |
| B | Test Case Title | IN, text | Short and specific: what is tested and under which condition. |
| C | Test Category | IN, dropdown | Section 5.1 |
| D | Priority | IN, dropdown | High / Medium / Low |
| E | Test Type | IN, dropdown | Section 5.3 |
| F | Test Case Description | IN, text | 2–5 sentences: what is tested, how it is stimulated, what is measured, the requirement (IEC clause / firmware decision) and what a failure would mean. |
| G | Applicable Charger Type | IN, dropdown | Both / Start / Stop / Plug & Play |
| H | Charger State at Start | IN, dropdown | Section 5.5 |
| I | Additional Preconditions | IN, text | Only what G and H do not say: settings, connections, firmware version, variant. One per line. |
| J | Preconditions | **AUTO** | "Charger type: …", "Charger state: …" + column I |
| K–V | Step 1 … Step 12 | IN, dropdown or text | One action per step. Pick from the Step Library (5.6) and replace the `<…>` placeholders, or write your own step in the same style. Leave unused steps empty, with no gaps. |
| W | Test Execution Steps | **AUTO** | The steps numbered 1, 2, 3 … |
| X | Expected Result | IN, text | Measurable criteria for each checked step: value ± tolerance with units, states, alarm names, messages, timings. One line per check. |
| Y | Pass / Fail Basis | IN, dropdown | Section 5.7 |
| Z–AI | Hardware ✓ | IN, ✓ or empty | IO card (EV simulator), CAN electronic load, Energy meter (RS485), Leakage injector, IO board (fault injection), Mains switch, AC source, ST-Link programmer, RFID cards, SIM card (data) |
| AJ | Other Hardware / Notes | IN, text | Items not in the list, and ports / settings (e.g. "IO card on COM5, slave 0x70") |
| AK | Required Hardware | **AUTO** | Yes if anything is ticked or written, else No |
| AL | Required Hardware – Details | **AUTO** | Ticked items + notes |
| AM–AT | Software / Tools ✓ | IN, ✓ or empty | EVAC Testing, PC Bluetooth (BLE), Debug UART terminal, Mock OCPP CSMS, RMS / MQTT client, Exicom mobile app, PC Wi-Fi hotspot, Cloudflare tunnel |
| AU | Other Software / Notes | IN, text | Other tools, versions, EVAC test name, settings |
| AV | Required Software/Tools | **AUTO** | Yes / No |
| AW | Required Software/Tools – Details | **AUTO** | Ticked items + notes |
| AX–BD | Test Equipment ✓ | IN, ✓ or empty | Oscilloscope, Power analyser, Multimeter / clamp meter, RCD / leakage tester, Thermal logger, Climatic chamber, Insulation / earth tester |
| BE | Other Equipment / Notes | IN, text | Model and the setting that matters (e.g. "Keysight DSOX1204A, CH1 on CP, 1:1 probe") |
| BF | Required Test Equipment | **AUTO** | Yes / No |
| BG | Required Test Equipment – Details | **AUTO** | Ticked items + notes |
| BH | Location | IN, dropdown | Bench / Climatic chamber / Field site / Production line |
| BI | Supply | IN, dropdown | 1-phase 230 V AC / 3-phase 415 V AC / Variable AC source / Not powered |
| BJ | Network | IN, dropdown | None / Wi-Fi (PC hotspot) / SIM (cellular) / Ethernet / Wi-Fi or SIM |
| BK | Environment Notes | IN, text | Variant, hardware revision, firmware, ambient temperature, anything else |
| BL | Test Environment | **AUTO** | "Location, supply, network: …" + notes |
| BM | Automation Feasibility | IN, dropdown | Yes / No / Partial |
| BN | EVAC Status | IN, dropdown | Implemented / Planned / Not planned |
| BO | Remarks | IN, text | Dependencies on other test cases, manual steps and why, references (IEC clause, firmware D-xx), safety notes |

**Required on every row** (they turn red when empty): Title, Category, Description, Applicable
Charger Type, Charger State, Step 1, Expected Result, Pass / Fail Basis, Location, Supply, Network,
Automation Feasibility, EVAC Status. A duplicate Test Case ID turns dark red.

The tick value is the character **✓** (U+2713) and nothing else. An empty cell means "not needed".

---

## 5. Dropdown values (use them exactly, character for character)

### 5.1 Test Category
CP / Control Pilot · Session start / stop · Protection (RCD / leakage) · Protection (over-current) ·
Protection (over / under voltage) · Earth / PE · Relay / weld detection · Metering / energy ·
Temperature · Power loss / restore · DLB (load management) · RFID / authorisation · BLE · OCPP · RMS ·
Cross-interface (BLE / OCPP / RMS) · Network (Wi-Fi / SIM / Ethernet) · Firmware / FOTA ·
LED / buzzer / HMI · Calibration · Boot / self-test · Other

### 5.2 Priority
High · Medium · Low

High = safety, or a core function whose failure stops charging or billing. Medium = functional
behaviour with a work-around. Low = cosmetic or diagnostic.

### 5.3 Test Type
Functional · Safety · Compliance (IEC 61851 / 62955) · Performance / timing · Communication ·
Endurance / stress · Regression

### 5.4 Applicable Charger Type
Both · Start / Stop · Plug & Play

### 5.5 Charger State at Start
Idle – Available, no alarm · EV connected, not charging (state B) · Charging at rated current ·
Charging at a set current · Fault / alarm active · Powered off · Booting · Firmware update in progress · Any

(The dash in "Idle – Available" is an en dash, –.)

### 5.6 Step Library (column K–V suggestions; replace `<…>`)
- IO card → 12 V (state A, EV unplugged)
- IO card → 9 V (state B, EV connected)
- IO card → 6 V (state C, EV charging)
- IO card → 3 V (state D, ventilation)
- IO card → state E (0 V, short)
- IO card → no diode (diode fault)
- BLE: start session (0x3C)
- BLE: stop session (0x3C)
- BLE: read `<item>`
- BLE: write `<item>` = `<value>`, read it back
- BLE: set charging current to `<A>` A
- Wait `<s>` s
- Wait up to `<s>` s for the PWM to start
- Wait up to `<s>` s for the PWM to stop
- Scope: capture the CP waveform
- Scope: measure `<parameter>` on `<channel>`
- Load: draw `<A>` A
- Load: off
- Energy meter: read V, I, P, E
- Leakage: inject `<mA>` mA `<AC / DC>`
- Leakage: off
- Mains: cut the supply for `<s>` s
- Mains: restore the supply
- AC source: set `<V>` V, `<Hz>` Hz
- Phase: disconnect `<L1 / L2 / L3>`
- PE: open the earth
- Emergency stop: press
- Emergency stop: release
- RFID: tap a `<valid / invalid>` card
- OCPP (mock CSMS): send `<message>`
- OCPP: wait for `<message>` from the charger
- OCPP: take the CSMS offline for `<s>` s
- RMS: send `<request>`
- RMS: wait for a status packet
- UART: wait for the log line '`<text>`'
- UART: record the alarm
- Charger: restart
- Firmware: update to `<file>` via `<BLE / RMS / ST-Link>`
- Visual: check the LED is `<colour / pattern>`
- Operator: confirm `<observation>`

A step may combine a tight sequence that belongs together, as TC_01 does:
"IO card → 6 V (state C, EV charging); wait 2 s; capture". Name BLE items by their code, e.g.
"BLE: read live current (0x14)".

### 5.7 Pass / Fail Basis
Measured value within tolerance · State / message observed · Timing within limit ·
Values agree across interfaces · Recorded only (no limit yet) · Operator judgement

### 5.8 Location / Supply / Network / Automation / EVAC Status
- Location: Bench · Climatic chamber · Field site · Production line
- Supply: 1-phase 230 V AC · 3-phase 415 V AC · Variable AC source · Not powered
- Network: None · Wi-Fi (PC hotspot) · SIM (cellular) · Ethernet · Wi-Fi or SIM
- Automation Feasibility: Yes · No · Partial
- EVAC Status: Implemented · Planned · Not planned

If a value you need is missing, use the closest one and say so in Remarks, or propose a new list
value separately. Never invent a value inside a dropdown cell.

---

## 6. Rules for a good test case

1. **Specific title.** "CP PWM duty matches the set current from 6 to 32 A", not "Check CP".
2. **The description says what, how and why:** the stimulus, what is measured, the requirement
   (IEC clause or firmware decision D-xx) and the consequence of a failure.
3. **One action per step**, with exact values (V, A, mA, s), the interface used (IO card, BLE code,
   OCPP message, RMS request) and where the result is read (scope channel, BLE item, UART line, meter).
4. **Expected results are measurable:** value ± tolerance and unit, state names, alarm names exactly
   as the firmware prints them (section 8), message names, time limits. Never "works correctly",
   "as expected" or "verify operation".
5. **Use the reference values of section 7** for tolerances and limits; cite the source.
6. **Tick everything the test needs:** if a step uses the scope, tick Oscilloscope; BLE → PC Bluetooth
   (BLE); OCPP → Mock OCPP CSMS; RMS → RMS / MQTT client; UART log → Debug UART terminal.
7. **Automation Feasibility follows the instruments** (section 3.1): any manual instrument (leakage,
   IO board, mains, AC source, visual check) makes it Partial; say which steps are manual in Remarks.
8. **Clean up:** the last steps return the charger to a safe state (load off, EV to 12 V, leakage
   off, alarms cleared, settings restored).
9. **Dependencies by ID:** "Needs TC_01 to pass first" in Remarks, never "same as above".
10. **Safety:** hazardous voltage (RCD, hipot, insulation, PE break) needs a safety note in Remarks.
11. **One behaviour per test case.** Split a test that checks unrelated things.
12. **IDs:** continue from the last one in the sheet (Instructions!B3 shows the next free ID).

---

## 7. Reference values (EVAC catalogue limits; use them in Expected Result)

| Item | Value | Source |
|---|---|---|
| CP state A | +12.0 V ± 0.6 V | IEC 61851-1 Tab A.4 |
| CP state B / C / D | +9 / +6 / +3 V ± 1.0 V | IEC 61851-1 Tab A.4 |
| CP negative level | -12.0 V ± 0.6 V | IEC 61851-1 Tab A.4 |
| PWM frequency | 1000 Hz ± 0.5 % | IEC 61851-1 Tab A.5 |
| PWM duty | I / 0.6 for 6–51 A (16 A → 26.7 %, 32 A → 53.3 %), ± 0.5 % absolute | IEC 61851-1 Tab A.8 |
| Duty set-points tested | 6, 10, 13, 16, 20, 25, 32 A | proposed |
| CP rise / fall time | ≤ 2 µs | IEC 61851-1 Tab A.5 |
| Relay close after B→C | ≤ 3 s | IEC 61851-1 Tab A.6 |
| Relay open after C→B | ≤ 100 ms | IEC 61851-1 Tab A.6 |
| PWM update after a set-point change | ≤ 1 s | proposed |
| EV load follows a new set-point | ≤ 5 s | IEC 61851-1 A.2.3 |
| RCD 6 mA DC | trip ≤ 10 s; 60 mA DC ≤ 0.3 s; no trip at 3 mA DC | IEC 62955 |
| RCD 30 mA AC | trip ≤ 300 ms; no trip at 15 mA AC (held 30 s) | IEC 61008 |
| Over-current | trip above set + 2 A (low) / + 10 % (high) within 6.5 s (3 s hold + 3 s relay + polling); no trip held 60 s below | firmware D-09 |
| Over-voltage | trip above 265 V, recover below 255 V (± 2 %) | firmware D-06 |
| Under-voltage | trip below 90 V, recover above 100 V (± 2 %); meter reads < 70 V as 0 | firmware D-07 |
| Temperature derate | at the variant threshold (LC / NAND 3-ph 70 °C, HC 80 °C) after 60 s hold → 16 A | firmware D-01 |
| NTC invalid | 16 A fail-safe within 150 s | firmware D-15 |
| EPO | relays open ≤ 100 ms | proposed |
| Metering | V ± 1 %, I ± 1 % (± 1.5 % at low current), P ± 1 %, energy ± 1 % | IEC 62053-21 Class 1 |
| Metering points | 1.6, 6, 10, 16, 32 A; energy test 1 kWh | proposed |
| DLB meter lost 10 s | set-point 0 A (pause), no 6 A fall-back | firmware D-08 |
| Boot time | ≤ 15 s | proposed |
| BLE | found ≤ 10 s; reply ≤ 2 s; connect success ≥ 90 % | proposed |
| Wi-Fi / Ethernet DHCP / LTE attach | ≤ 30 s / ≤ 15 s / ≤ 120 s | proposed |
| OCPP heartbeat | 30 s ± 2 s (test setting); MeterValues 10 s ± 1 s | test setting |
| Gun PP resistor | 20 A: 680 Ω, 32 A: 220 Ω, ± 3 % | IEC 62196-1 |
| PE continuity / CP continuity | ≤ 0.1 Ω / ≤ 1 Ω | proposed |
| Insulation resistance | ≥ 10 MΩ (≥ 1 MΩ minimum) | IEC 61851-1 (proposed) |
| Dielectric withstand | 1500 V AC, leakage ≤ 5 mA | IEC 61851-1 cl. 12.7, to confirm |
| Touch current | ≤ 3.5 mA | IEC 61851-1 |

"Proposed" means not yet agreed with the product team: still use it, and say "(proposed)".

---

## 8. Charger facts for the steps and results

### 8.1 BLE commands (frame `10 AC <code> <sub> D0 D1 D2 D3`; reply `FF FF FF FF` = rejected)

| Item | Code | Notes |
|---|---|---|
| Start / stop session | 0x3C | start `10 AC 3C 01 01 <password 3 bytes>`, stop `… 01 10 …`; default password 1234567 |
| Serial number | 0x4B | |
| RMS client ID | 0xE1 | `<serial>|<BLE MAC>`, read-only (not on every firmware) |
| Firmware / bootloader version | 0x52 / 0x8A | |
| Rated current (EEPROM / dynamic) | 0x1D / 0x4F | float A |
| Set charging current | 0x86 | 6 … rated A, or 0 |
| Live voltage L1 / L2 / L3 | 0x0A / 0x0B / 0x0C | < 70 V reads 0 |
| Live current L1 / L2 / L3 | 0x14 / 0xA7 / 0xA9 | 0x14 reads < 1 A as 0 |
| Apparent power / active power per phase | 0x84 / 0xB0, 0xB2, 0xB4 | |
| Session energy / lifetime energy / meter IC energy | 0x35 / 0x65 / 0x01 | |
| Charger state / CP state / PWM duty | 0x67 / 0x1C / 0x3E | duty 0.1 % resolution |
| Alarms (64 bits) | 0x39 | returned as the alarm names of 8.2 |
| Alarm enable / self-clearing masks | 0x50 / 0x49 | |
| Session log / alarm log | 0x68 / 0x70 | newest first |
| NTC temperature | 0x47 | |
| Relay operation counter | 0xCD | +2 per session |
| Relay debug on / off / normal | 0x80 | always send "normal" after a relay test |
| Soft reset | 0x3B | |
| Factory reset | 0x53 | value 3 keeps identity; value 2 wipes the serial numbers: **never use it** |
| DLB grid limit | 0x99 | float A |
| OCPP server / port / path / CPID / auth key | 0x64 / 0x5E / 0x60 / 0x62 / 0xD6 | server prefix `wss://` = TLS, `ws://` = plain |
| OCPP link status | 0x73 | 0 none, 1 over Wi-Fi, 2 over GSM / Ethernet |
| Wi-Fi SSID / password | 0x63 / 0x61 | 2.4 GHz only |
| Wi-Fi / GSM status | 0x74 | D6 Wi-Fi, D7 GSM (1 = connected) |
| RMS URL / port / enable / online | 0xDD / 0xDE / 0xE0 / 0xDF | |
| IP mode / address / mask / gateway | 0xC3 / 0xC4 / 0xC5 / 0xC6 | Ethernet |
| Last RFID UID | 0x5F | |

### 8.2 Alarm names (exactly as the firmware prints them on UART and BLE)
MAINS_FAIL, MAINS_LOW, MAINS_HIGH, MAINS_VERY_HIGH, OUTPUT_CURRENT_HIGH, OUTPUT_CURRENT_VERY_HIGH,
EARTH_DETECT, **EARTH_LEAKGE** (spelt this way), PWM_FAULT, EM_COMM_FAULT, RFID_COMM_FAULT,
WIFI_BLE_COMM_FAULT, LCD_BOARD_COMM_FAULT, LED_BOARD_COMM_FAULT, NE_VOLT_HIGH, EMERGENCY_DETECT,
SPD_FAIL, TEMPERATURE_HIGH, MAINS_RPH/YPH/BPH_FAIL / _LOW / _HIGH, OP_CURRENT_R/Y/B_HIGH,
EM_IC_1/2_COMM_FAULT, SD_CARD_FAULT, EXT_EEP_COMM_FAULT, EXT_RS485_COMM_FAULT, WELD_DETECTION_FAULT,
SERVO_LOCK_FAIL, GRID_MAX_CURRENT_REACHED, CHARGER_MIN_CURRENT_REACHED, GSM_COMM_FAULT,
CHARGER_ZERO_CURRENT. Configuration-change events: WIFI_SSID_CHANGE, WIFI_PASSWORD_CHANGE,
WIFI_SERVER_IP_ADDR_CHANGE, WIFI_PORT_PARAM_CHANGE, WIFI_HANDSHAKE_PATH_CHANGE, WIFI_CHARGER_ID_CHANGE,
SYSTEM_PART_SERIAL_NUMBER_CHANGE.

Latched alarms (they stay until a restart): OUTPUT_CURRENT_HIGH, EARTH_DETECT, PWM_FAULT,
TEMPERATURE_HIGH, WELD_DETECTION_FAULT, SD_CARD_FAULT.

### 8.3 Charger states and CP states
- Charger (gun) states: AVAILABLE, GUN_CONNECTED, PREPARING, CHARGING, EVSE_SUSPENDED, FAULT, BOOTING.
- OCPP StatusNotification: Available, Preparing, Charging, SuspendedEV, SuspendedEVSE, Finishing, Faulted.
- CP: A (12 V, unplugged), B (9 V, connected), C (6 V, charging), D (3 V, ventilation), E (0 V, short),
  F (-12 V, fault); "1" = no PWM, "2" = PWM on (for example B2 = 9 V with PWM).

---

## 9. Reference rows (already implemented in EVAC)

Copy this level of detail. AUTO columns are shown in brackets as Excel builds them.

### TC_01: Start / stop charging session on the Control Pilot (CP), waveform captured at every step
- **Category:** CP / Control Pilot · **Priority:** High · **Test Type:** Functional
- **Description:** Verifies that the charger runs a complete charging session correctly on the
  Control Pilot line, from plug-in to unplug, and records the CP waveform at every step (levels, Vpp,
  PWM duty and frequency, rise / fall times). The IO card plays the EV (12 V / 9 V / 6 V). Start / Stop
  chargers: the 1 kHz PWM appears only after the BLE start and stops after the BLE stop (7 captures).
  Plug & Play chargers: the PWM appears by itself at 9 V and stops at unplug (5 captures). The duty
  must advertise the rated current (duty = I / 0.6, IEC 61851-1 Table A.8).
- **Applicable Charger Type:** Both · **Charger State at Start:** Idle – Available, no alarm
- **Additional Preconditions:** BLE password known (default 1234567). / cfg.session_mode in the EVAC
  profile matches the charger (start_stop / plug_and_play). / IO card wired to CP; scope CH1 on CP to PE.
- **Steps:**
  1. BLE: read the rated current (0x4F)
  2. Scope: set up CP (DC, 5 V/div, 200 µs/div, trigger 0 V, auto)
  3. IO card → 12 V (state A, EV unplugged); wait 2 s; scope: capture the CP waveform
  4. IO card → 9 V (state B, EV connected); wait 2 s; scope: capture the CP waveform (Plug & Play: wait up to 10 s for the PWM to start)
  5. Start / Stop only: BLE: start session (0x3C); wait up to 10 s for the PWM to start; capture
  6. IO card → 6 V (state C, EV charging); wait 2 s; capture
  7. Start / Stop only: BLE: stop session (0x3C); wait up to 10 s for the PWM to stop; capture
  8. IO card → 9 V (state B, EV connected); wait 2 s; capture
  9. IO card → 12 V (state A, EV unplugged); wait 2 s (Plug & Play: up to 10 s for the PWM to stop); capture
- **Expected Result:** State A: CP DC +12 V ±0.6 V, no PWM. / State B before start (Start / Stop): DC
  +9 V ±1 V, no PWM. / PWM on: 1 kHz, high +9 V (B) / +6 V (C) ±1 V, low -12 V ±0.6 V, duty = rated A /
  0.6 (16 A → 26.7 %, 32 A → 53.3 %). / Start / Stop: PWM only after the BLE start; after the stop CP
  reads +6 V DC. / Plug & Play: PWM by itself at 9 V, stays at 6 V and back at 9 V, off at 12 V. / PASS
  when every step completes; values are recorded for review (no limits yet).
- **Pass / Fail Basis:** Recorded only (no limit yet)
- **Hardware ✓:** IO card (EV simulator) · **Other:** IO card on RS485 #1: COM5, slave 0x70, 9600 baud
- **Software ✓:** EVAC Testing, PC Bluetooth (BLE), Debug UART terminal · **Other:** EVAC test
  TC_01_Start_Stop_Session; Keysight VISA for the scope
- **Equipment ✓:** Oscilloscope · **Other:** Keysight DSOX1204A, CH1 on CP, 1:1 probe
- **Location / Supply / Network:** Bench / 1-phase 230 V AC / None · **Notes:** Verified on SPIN AIR LC
  (Start / Stop, 32 A) and a BM70 board fw 35.34.3.3 (Plug & Play, 16 A)
- **Automation:** Yes · **EVAC Status:** Implemented
- **Remarks:** EVAC: TC_01_Start_Stop_Session (about 1–2 min). Refs: IEC 61851-1 Tab A.4, A.5, A.8;
  firmware D-12, D-61. TC_02 reuses this sequence. Pass / fail limits on the CP values still to be agreed.

### TC_02: Start / stop session online: BLE, OCPP and RMS report the same data
- **Category:** Cross-interface (BLE / OCPP / RMS) · **Priority:** High · **Test Type:** Communication
- **Description:** Verifies that the charger works on BLE, OCPP (to a CSMS) and RMS (MQTT) at the same
  time and that the three report the same data during a charging session: identity and configuration,
  connector status, CP state, PWM duty, voltage, current, energy, alarms, session start / stop, session
  energy and clocks. EVAC configures the charger over BLE, waits for every link, runs TC_01 unchanged and
  snapshots all three interfaces at each CP capture. A mismatch means a backend or the app shows wrong data.
- **Applicable Charger Type:** Both · **Charger State at Start:** Idle – Available, no alarm
- **Additional Preconditions:** All TC_01 preconditions. / cfg.net_mode: wifi (PC with internet,
  hotspot 2.4 GHz) or sim (data SIM in the charger, cloudflared on the PC). / RMS certificates in
  Prod_RMS_Certs; broker charger-iot.spinrms.com:8883. / Windows Firewall allows Python on port 9000 (wifi).
- **Steps:**
  1. Network: PC hotspot on (wifi) / Cloudflare tunnel to the mock CSMS (sim)
  2. BLE: read serial, RMS client ID (0xE1), firmware, bootloader, rated current
  3. RMS: subscribe to the charger's topics
  4. OCPP (mock CSMS): start on port 9000; BLE: write OCPP server / port / path
  5. BLE: write Wi-Fi SSID / password (wifi), CPID, RMS URL / port, RMS enable; read each back
  6. BLE: install the RMS certificates (key, cert, root CA); wait up to 180 s for the reboot
  7. Wait for the links: Wi-Fi / cellular 120 s, OCPP BootNotification 180 s, RMS packets 240 s
  8. RMS: send sysinfo.req and cfg.req
  9. Run the TC_01 sequence; at each capture also snapshot BLE, OCPP (TriggerMessage) and RMS (trig.stat)
  10. Compare BLE / OCPP / RMS (config/sync_map.json); write sync.json
- **Expected Result:** Every configured value reads back over BLE as written. / Links up: Wi-Fi or
  cellular; OCPP BootNotification Accepted; RMS packets received. / At every capture BLE, OCPP and RMS
  agree on status, CP state, duty, V, I, energy and alarms. / Session start / stop seen on OCPP and RMS;
  session energy agrees. / PASS: communication failures = 0, configuration errors = 0, mismatches = 0,
  missing values = 0.
- **Pass / Fail Basis:** Values agree across interfaces
- **Hardware ✓:** IO card (EV simulator), SIM card (data) · **Other:** SIM only for net_mode sim
- **Software ✓:** EVAC Testing, PC Bluetooth (BLE), Debug UART terminal, Mock OCPP CSMS, RMS / MQTT
  client, PC Wi-Fi hotspot, Cloudflare tunnel · **Other:** EVAC test
  TC_02_Start_Stop_Session_Online_RMS_OCPP; hotspot (wifi) or tunnel (sim)
- **Equipment ✓:** Oscilloscope · **Other:** As TC_01
- **Location / Supply / Network:** Bench / 1-phase 230 V AC / Wi-Fi or SIM · **Notes:** PC with
  internet and Bluetooth. Verified on SPIN AIR LC fw 35.32.9.77 (wifi); OCPP over SIM proven
- **Automation:** Yes · **EVAC Status:** Implemented
- **Remarks:** EVAC: TC_02_Start_Stop_Session_Online_RMS_OCPP (up to 30 min). Depends on TC_01. Do not
  restart after a link error (it reconfigures and reboots the charger again). Refs: firmware D-64, D-83, D-84.

---

## 10. How to return new test cases

Return the new test cases in **one** of these forms (ask the user which, if not told):

**A. Written straight into the workbook** (preferred when you can run Python):
- Open `EVAC_Test_Case_Suite.xlsx` with `openpyxl` (normal load, not `data_only`), sheet `Test Cases`.
- Write each test case into the next empty row from row 5 on, **input columns only**, using the column
  letters of section 4.2. Leave every AUTO column (J, W, AK, AL, AV, AW, BF, BG, BL) as it is: the
  formulas are already there.
- Write ticks as `✓`; leave unticked cells empty. Write multi-line text with `\n`.
- Keep the dropdown values exact (section 5). Do not insert or delete columns; do not touch rows 1–4.
- Save, then reopen in Excel (or recalculate) to check the AUTO columns and that no cell turned red.

**B. As a table the user pastes in:** one Markdown table (or tab-separated text) with exactly these
input columns, in this order:

`Test Case ID | Test Case Title | Test Category | Priority | Test Type | Test Case Description |
Applicable Charger Type | Charger State at Start | Additional Preconditions | Step 1 | … | Step 12 |
Expected Result | Pass / Fail Basis | Hardware ✓ (list the ticked names) | Other Hardware / Notes |
Software ✓ (list) | Other Software / Notes | Equipment ✓ (list) | Other Equipment / Notes | Location |
Supply | Network | Environment Notes | Automation Feasibility | EVAC Status | Remarks`

Before you hand the test cases over, check each one:
- [ ] The ID is the next free `TC_<NN>` and unique
- [ ] Every required cell (section 4.2) is filled
- [ ] Every dropdown value is in section 5, character for character
- [ ] The steps are numbered from Step 1 with no gaps, one action each, with exact values
- [ ] Every check in Expected Result has a value, tolerance and unit, or an exact state / alarm / message name
- [ ] Every instrument used in the steps is ticked
- [ ] Automation Feasibility matches the instruments (manual instrument → Partial, with the reason in Remarks)
- [ ] The last steps return the charger to a safe state
- [ ] Dependencies, references and safety notes are in Remarks

---

## 11. Scope map: test areas from the earlier EVAC catalogue

An earlier EVAC catalogue (archived 2026-12-10) listed these 120 test ideas. Use them as the scope
for the suite. They are ideas, not documented test cases: each still needs a full row in the
format above, a new `TC_<NN>` ID and the matching category.

| Group | Workbook category | Test ideas |
|---|---|---|
| PWR | Boot / self-test, Power loss / restore | Boot banner and versions · Module initialisation · Boot time · Reset cause · Idle state · Power cycle soak · Power loss during charging · Relay switching counter |
| PRG | Firmware / FOTA, Calibration | Flash bootloader and application · Firmware boots after flashing · Write serial number, read MAC · Write calibration constants · Persistence after power cycle · Factory reset keeps identity and calibration · EEPROM write counter |
| CP | CP / Control Pilot | State A / B / C levels · State D (ventilation) · PWM frequency · Duty cycle vs current set-point · Rise and fall time · B→C relay close time · C→B relay open time · Unplug during charge · State E (CP short to PE) · Missing diode · Log state vs physical state |
| GUN | Earth / PE, Other | PP coding resistor · PE continuity charger to gun · CP continuity and isolation · L1/L2/L3/N wiring · Gun rating matches variant |
| PROT | Protection (RCD / leakage), (over-current), (over / under voltage), Temperature, Relay / weld detection, Earth / PE | RCD 6 mA DC trip · RCD high DC · RCD 30 mA AC trip · RCD no-trip · RCD self-test at power-on · RCD recovery policy · Over-current trip · Over-current no-trip · Over-temperature derate · Over-temperature cut-off (latched) · NTC open and short · Relay weld detection · Earth fault / no earth · Over-voltage · Under-voltage · Phase loss · Emergency stop (EPO) · Alarm log entries |
| MTR | Metering / energy, Calibration | Voltage reading · Current reading · Active power · Energy accumulation · Calibration routine · Session energy consistency |
| CHG | Session start / stop, DLB (load management) | Full session 1-phase · Full session 3-phase · Current set-point step response · Start methods · Stop methods · Long-run thermal · DLB grid limit · DLB meter loss · Session log |
| BLE | BLE | Advertising and connect · Every read command · Every write command · Invalid input robustness · Reconnect during charging · Live values match |
| OCPP | OCPP | Connect security profile 0 / 1 / 2 · Boot responses · Heartbeat · StatusNotification sequence · Authorize · Start and Stop Transaction · MeterValues · RemoteStart and RemoteStop · Reset soft and hard · ChangeAvailability · Get and ChangeConfiguration · UnlockConnector · TriggerMessage · DataTransfer · Local auth list · Reservation · Smart charging · Offline behaviour · Reconnect · Firmware update · GetDiagnostics · Malformed frames |
| NET | Network (Wi-Fi / SIM / Ethernet), RMS, Firmware / FOTA | Wi-Fi · Ethernet · 4G modem · Interface failover · RMS connect · FOTA over BLE · FOTA over RMS · Power loss during FOTA |
| HMI | RFID / authorisation, LED / buzzer / HMI | RFID read · RFID hold-off · LED per state · Buzzer |
| HV | Earth / PE (Safety) | Insulation resistance · Dielectric withstand · Earth bond · Touch current |
| PCB | Boot / self-test, Other | Power rails · Flash and boot · CP generator · NTC channel · Relay drive · RCD input · Comms modules detected · Metering IC |

Already documented: **TC_01** (CP session sequence) and **TC_02** (cross-interface BLE / OCPP / RMS).
