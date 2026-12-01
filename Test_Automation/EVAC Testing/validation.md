# EVAC Testing: firmware team answers

**To:** Validation (EVAC Testing)
**From:** Firmware
**Date:** 2026-11-30
**Answers to:** `DEVELOPER.md` (items D-01 to D-90)

## Read this first

### What these answers cover

| Label | Product / build | Source tree | App version in source |
|---|---|---|---|
| **LC** | Spin Air LC, SD-card build | standalone LC tree | 35.32.9.254 (the last digit changes with every build; take it from the boot log) |
| **NAND** | Spin Air LC + NAND flash (merged tree, NAND build) | merged LC+NAND tree | 35.39.4.13 |
| **LC-SD (merged)** | Same merged tree built for SD card | merged LC+NAND tree | 35.32.9.5. Same behaviour as **LC**, except where noted |
| **HC** | Spin Air HC | HC tree | 35.24.10.4 |

Not covered, because we do not have the code: **Spin Air GD** (GD32 port), **Spin Free 13/16/32 A** (TM4C).
Those items are marked **Other team**.

Every answer comes from reading the firmware source, not from a specification. Where the source cannot settle the
answer, or you asked for text copied from a real log, the item is marked **Bench** (please confirm on a unit).

Tags used below:

- **Code**: answered from the firmware source. You can use it as-is.
- **Code + real log**: the line was also seen in a real UART capture.
- **Bench**: the format is known from code, but the value must be measured or captured on a unit.
- **Other team**: firmware cannot provide this. The owner is named.

### General facts the test tool needs

**1. Debug UART (log + commands)**
- UART7, 115200 baud.
- Every `logger()` line is printed as `<TAG> :  <text>`, that is, a space, a colon and **two** spaces, for example
  `Gun 1 Parameter :  Gun State -> AVAILABLE`.
- Many tags start with `#exicom:[` and have no closing bracket, for example `#exicom:[Module Initialization :  Checking Signatures`.
- Log lines go through a 25-entry queue that never waits. In a burst (for example an alarm plus its 12 follow-up lines) a line can be
  **dropped**. Do not fail a test on one missing log line when a BLE read can confirm the same state.

**2. One command protocol, three ways in**

The same 8-byte command works over all three:

```
10 AC <CMD> <SUB> D0 D1 D2 D3
```

- `<SUB>`: `00` = GET, `01` = SET. Some commands use other values; they are listed per command.
- No CRC. 4-byte numbers are **big-endian** (D0 = most significant byte).
- Floats are IEEE-754 single precision, big-endian.
- The reply is the same 8 bytes with D0..D3 filled in. `FF FF FF FF` in D0..D3 means "rejected / not allowed now".

| Transport | How to send | How the reply comes back |
|---|---|---|
| BLE | Write the 8 bytes to the module (app channel) | Notification, same 8 bytes (longer for string commands) |
| Debug UART | Send exactly 8 bytes `10 AC ...` | Printed as `<request in hex> :  <reply in hex>` |
| OCPP DataTransfer | `messageId:"CC_CONFIG"`, `data:"10AC39000000000000"` (16 hex characters) | `[3,"<id>",{"status":"Accepted","data":"10_AC_39_00_..."}]` |

For automation, the **debug UART** route needs no phone and no server.

**3. States and names the tool should expect** (your guesses in `DEVELOPER.md` mostly do not exist)

| You assumed | Firmware actually prints / returns |
|---|---|
| `IDLE` | `Gun 1 Parameter :  Gun State -> AVAILABLE`. BLE 0x67 returns `1`. OCPP status `Available` |
| `ALARM : <NAME>` | `Alarm SET Name :  <NAME>` |
| `ALARM CLEAR : <NAME>` | `Alarm CLEAR Name :  <NAME>` |
| `NAND File Initialization` | `Nand Falsh File Initialization` **and** `NAND File Initialization` (both appear, see D-35) |

Gun state numbers (BLE 0x67, D3) and UART text `Gun State -> <name>`:

| Value | State |
|---|---|
| 1 | AVAILABLE |
| 2 | GUN_CONNECTED |
| 3 | PREPARING |
| 4 | CHARGING |
| 5 | FAULT |
| 6 | FINISHING |
| 7 | EVSE_SUSPENDED |
| 8 | EV_SUSPENDED |
| 9 | BOOTING |
| 10 | CHARGER_UNAVAILABLE |
| 11 | RESERVE |
| 12 | RFID_REJECT |

**4. Firmware behaviours that will look like a FAIL.** Please read these before judging; they are reported to firmware
as findings.

| # | Behaviour | Affects test |
|---|---|---|
| F1 | **LC / NAND / LC-SD 3-phase:** the B-phase (L3) under-voltage alarm can never trigger. The check is `V_B > V_Lo && V_B < V_Lo`, which is never true. R and Y work. HC is not affected. | PROT-15 |
| F2 | The emergency-stop alarm is **disabled by default** (enable bit 14 = 0). Pressing EPO does nothing until it is enabled with BLE 0x50. | PROT-17 |
| F3 | The bootloaders (SD and NAND) do **not** check a CRC or signature before flashing. Only the BLE update path checks a CRC-32. An FTP, OCPP or RMS image is checked only for **size**. A complete but corrupt `.bin` delivered over FTP will be flashed. | NET-06/07, OCPP-22, PRG-02 |
| F4 | OCPP `Installed` is sent **before** the reboot that flashes the image. `InstallationFailed` is never sent. | OCPP-22 |
| F5 | The BLE 0x70 (alarm log) offset counts from 1 (the newest record is offset 1). BLE 0x68 (session log) counts from 0. | PROT-18, CHG-09 |
| F6 | `OUTPUT_CURRENT_VERY_HIGH` (bit 13) and `MAINS_VERY_HIGH` (bit 16) exist in the table but are **never raised** by any code. | PROT-07, PROT-14 |
| F7 | Spelling in firmware strings is as shown: `EARTH_LEAKGE`, `Nand Falsh`, `HANDSHAKE_RECIEVED`, `RECIEVED_FILE_SIZE`. Match them exactly. | all log matches |
| F8 | The relay switching count is written to EEPROM only when the network task next receives a message. A power cut right after a session can lose the last increments. | PWR-08 |
| F9 | **NAND build:** when the alarm-log file **fails** to open, the line printed is `#exicom:[Nand Falsh File Initialization :  Alarm Log File Initialization Successful` (wrong text), although `SD_CARD_FAULT` is raised. Treat that exact line as a failure. | PWR-02 |

---

## 1. Firmware limits

### D-01 to D-05: temperature (Code)

There are **two different temperature schemes**, and the variant decides which one runs:

| Variant | Scheme |
|---|---|
| LC, NAND, LC-SD, **single-phase** | **Predictive "track temperature"** limit (estimated temperature of the power track, not the NTC reading) |
| LC, NAND, LC-SD, **three-phase** | Raw NTC threshold |
| HC (1-phase and 3-phase) | Raw NTC threshold |

**Raw-NTC scheme (LC/NAND three-phase, HC)**

| # | LC / NAND 3-phase | HC |
|---|---|---|
| D-01 Derating starts | NTC ≥ **70 °C** held for **1 min** (setting 0x91; values outside 40..120 °C fall back to 60 °C) | NTC ≥ **80 °C** held for 1 min (setting 0x91, no range check) |
| D-04 Rule | Current cap jumps to **16 A** (one step, no curve) | same |
| D-03 Recovery | NTC < threshold − **5 °C** (65 °C) held for 1 min → cap removed | NTC < threshold − **15 °C** (65 °C) held for 1 min |
| D-02 Charging stops | Still ≥ threshold for a **further 10 min** while at 16 A. If rated current ≤ 16 A: after the first 1 min. | same |
| After a stop | Alarm `TEMPERATURE_HIGH`, **latched until restart** (no cool-down recovery) | same |
| D-05 Minimum current while hot | 16 A | 16 A |

**Track-temperature scheme (LC / NAND / LC-SD single-phase)**

- Model: `track = NTC + A + K·I² + C·(NTC − 60)`. The C term uses the NTC clamped to 55..69 °C.
- Defaults: A = 8.8, K = 0.0442, C = −0.1525. They can be changed with BLE 0x95.
- Upper limit T_limit (0xE3) and lower limit T_low (0xE4) are set **once from the control-card serial date** (BLE 0x4A) and can then
  be changed over BLE or RMS:

  | Control-card serial date | T_low / T_limit |
  |---|---|
  | before Feb 2026 (serial year/month < x226) | **97 / 102 °C** |
  | Feb 2026 or later, or the serial cannot be read | **90 / 95 °C** |

- Allowed current = `floor( sqrt( (T_limit − NTC − A − C·(NTC−60)) / K ) )`.
- The current only goes **down** when the predicted track at the present current exceeds T_limit. It only goes **up** when the settled
  track is below T_low.
- One change per update interval. The default interval is **60 s** (0x94; clamped to 60..300 s). The first decision of a session is
  immediate.
- **Stop:** allowed current < **16 A** on **two updates in a row** → `TEMPERATURE_HIGH`, latched until restart.
- **NTC invalid** (reading outside −40..150 °C) for **2 min** → fail-safe cap of 16 A. This also applies while idle.

D-04, expected allowed current at rated 32 A with default A/K/C (steady state):

| NTC °C | T_limit 95 (T_low 90) | T_limit 102 (T_low 97) |
|---|---|---|
| ≤ 40 | 32 A (no cap) | 32 A (no cap) |
| 45 | 30 A | 32 A |
| 50 | 28 A | 30 A |
| 55 | 26 A | 29 A |
| 60 | 24 A | 27 A |
| 65 | 22 A | 25 A |
| 70 | 19 A | 23 A |
| 75 | 16 A | 21 A |
| 80 | stop | 18 A |
| 85 | stop | stop |

- Derating begins above NTC ≈ **40.2 °C** (limit 95) or ≈ **47.2 °C** (limit 102).
- The stop zone begins above NTC ≈ **76.3 °C** or ≈ **83.3 °C**.
- D-03 (hysteresis): there is no fixed hysteresis. Current comes back up only when the estimated settled track drops below T_low
  (5 °C below T_limit).
- D-05: **16 A** (below that the charger stops).
- **LC only** (not NAND, not HC): if the current is over the overcurrent limit only because the derate lowered it, the overcurrent
  alarm waits **60 s** for the EV to follow before it can trip.

### D-06 / D-07: over- and under-voltage (Code)

The limits are per phase and stored in EEPROM, so they can be changed with BLE 0x10 / 0x11 / 0x54 / 0x55.
Defaults:

| Item | LC / NAND / LC-SD | LC boards strapped as `UL_1PH_FW` | HC |
|---|---|---|---|
| Over-voltage trip | reading **> 265 V** (integer volts, so 266 V and up) | > 267 V | > 265.0 V |
| Over-voltage recovery | < 255 V (hysteresis 10 V) | < 257 V | < 255 V |
| Under-voltage trip | **20 V < reading < 90 V** | < 167 V | < 90 V |
| Under-voltage recovery | > 100 V | > 177 V | > 100 V |
| Phase "fail" | reading < 20 V, recovers > 30 V | same | same |
| Delay to raise | high/low: **1 s**; fail: **5 s** | same | same |
| Delay to clear | 1 s | same | same |

- The energy meter reports any voltage **below 70 V as 0 V**. So 0–70 V shows up as phase **fail**, not low.
- 1-phase units enable only the R-phase alarms. Y and B are disabled.
- **Action** (these are "Mains" alarms):
  - During a session: charging **pauses** (PWM → 100 %, relays open 3 s later, state EVSE_SUSPENDED) and **resumes by itself** when the
    voltage is back.
  - Idle: FAULT until the voltage is back.
- See **F1**: the L3 under-voltage alarm never triggers on LC / NAND / LC-SD.

### D-08: DLB safe current (Code)

- When the external DLB meter (RS-485, Selec / CG) is silent for **10 s**, the DLB set-point becomes **0 A**.
- Charging pauses (`CHARGER_ZERO_CURRENT`, EVSE_SUSPENDED) until the meter answers again.
- There is no 6 A fall-back. The CT input type is exempt from this rule.
- Same on LC, NAND and HC.

### D-09: overcurrent (Code)

Different from the IEC rule you assumed. The limit is computed from the **present current set-point**
(`Rated_Current`: rated, or lowered by app, DLB, smart charging or temperature derate):

| Set-point | Trip level |
|---|---|
| < 6 A | 16 A |
| 6 – 15.9 A | set-point × **1.3** |
| ≥ 16 A | set-point × **110 %** (`UL_1PH_FW`: 104.17 %). Configurable with 0x17 / 0x4F |

- **Comparison detail:**
  - LC / NAND compare in whole amps: L1 trips at `I ≥ limit`; L2 and L3 trip at `I > limit`. Example: 32 A set-point, limit 35.2 A →
    L1 trips at 35 A, L2 and L3 at 36 A.
  - HC compares floats (`I > 35.2`).
- **Time:** the condition must hold **3 s**. Then the charger goes to state F, and the relays open **3 s** after that.
- The alarm (`OP_CURRENT_R/Y/B_HIGH`, plus `OUTPUT_CURRENT_HIGH`) is **latched until restart**.

### D-10: current at no load (Bench)

- The firmware has no offset value.
- BLE 0x14 (L1 current) reports anything **below 1.0 A as 0.0**.
- 0xA7 / 0xA9 (L2 / L3) report the raw meter value.
- The real offset must be measured.

---

## 2. Fault and alarm codes

**How alarms are reported**

- UART on set: `Alarm SET Name :  <name>`, followed by 12 lines of voltages, currents, temperatures and PWM.
- UART on clear: `Alarm CLEAR Name :  <name>`.
- BLE 0x39:
  - `10 AC 39 00 ..` returns alarm bits 0–31 as a big-endian u32 in D0..D3.
  - `10 AC 39 10 ..` returns bits 32–63.
  - BLE 0x39 shows the **debounced** alarm word.
- OCPP StatusNotification:
  - `errorCode` comes from the highest-priority alarm group.
  - `vendorErrorCode` = the group number (101, 102, ...).
  - `info` = the short name in the table below.
  - With no alarm, `info` = `EthernetConnected` / `WifiConnected` / `GsmConnected, __rssi__:<n>`.

| # | Fault | Alarm (UART name) | BLE 0x39 | Notes |
|---|---|---|---|---|
| D-11 | CP state E (CP shorted to PE) | `PWM_FAULT` | sub 00, bit 6 | State E after ~150 ms. Alarm 1 s later. **Stays until restart**: nothing clears it. OCPP `EVCommunicationError`, info `VehCPFault`. |
| D-12 | Missing EV diode | `PWM_FAULT` | sub 00, bit 6 | Only detected while PWM is oscillating (after start is authorised): negative CP level above −8 V. Before PWM starts (DC +9 V) a missing diode is not seen. |
| D-13 | RCD trip (6 mA DC / 30 mA AC) | `EARTH_LEAKGE` (sic) | sub 00, bit 5 | The RCMU module decides the trip; firmware only sees one feedback pin and **cannot tell AC from DC**. Timing and behaviour in D-26. OCPP `GroundFailure`, info `DCFault`. |
| D-14 | RCD self-test failed at power-on | `EARTH_LEAKGE` | sub 00, bit 5 | Same bit, no separate code. LC: test at boot (feedback must be 1 at 1000 ms and 0 at 1500 ms). On failure one retry with calibration pulses (3.7 s); a second failure keeps the alarm until restart. |
| D-15 | NTC open / short | **none** | – | No NTC alarm exists. LC 1-phase: NTC reading outside −40..150 °C for 2 min → 16 A cap and log `TRACK_DERATE :  NTC invalid for 2 min: fail-safe current cap 16 A`. 3-phase and HC: no check (a shorted NTC reads hot and ends in `TEMPERATURE_HIGH`). |
| D-16 | Relay weld | `WELD_DETECTION_FAULT` | sub 10, bit 20 | Checked ~3 s after the relays open (5 reads 10 ms apart, all must disagree). Latched. OCPP `PowerSwitchFailure`, info `RelayStuck`. Obeys enable bit 52. |
| D-17 | Earth open / no earth | `EARTH_DETECT` | sub 00, bit 4 | N-E voltage > 90 V (`UL_1PH_FW`: 190 V). Latched. Info `EarthOpen`. |
| D-17 | High N-E voltage | `NE_VOLT_HIGH` | sub 00, bit 12 | While charging: N-E > 70 V (latches for that boot). Idle: ≥ 40 V, clears ≤ 30 V. Info `NEHighVolt`. |
| D-18 | Over-temperature stop | `TEMPERATURE_HIGH` | sub 00, bit 17 | Latched. OCPP `HighTemperature`, info `HiTemp`. |
| D-18 | Derating active (not an alarm) | – | sub 00, bit 18 `TRACK_TEMP_DERATE`, bit 19 `TRACK_TEMP_RECOVERY` | LC / NAND **single-phase only, during a session**. Status bits only, never in the alarm log or OCPP. HC: bits 18 and 19 are spare. |
| D-19 | Over-voltage | `MAINS_RPH_HIGH` / `MAINS_YPH_HIGH` / `MAINS_BPH_HIGH`, then `MAINS_HIGH` | sub 10, bits 2 / 5 / 8; sub 00, bit 2 | OCPP `OverVoltage`. |
| D-19 | Under-voltage | `MAINS_RPH_LOW` / `MAINS_YPH_LOW` / `MAINS_BPH_LOW`, then `MAINS_LOW` | sub 10, bits 1 / 4 / 7; sub 00, bit 1 | OCPP `UnderVoltage`. See F1. |
| D-20 | Phase loss | `MAINS_RPH_FAIL` / `MAINS_YPH_FAIL` / `MAINS_BPH_FAIL`, then `MAINS_FAIL` | sub 10, bits 0 / 3 / 6; sub 00, bit 0 | 5 s delay. |
| D-21 | Emergency stop | `EMERGENCY_DETECT` | sub 00, bit 14 | **Disabled by default** (F2). Info `Emergency`. |
| D-22 | Overcurrent | `OP_CURRENT_R_HIGH` / `OP_CURRENT_Y_HIGH` / `OP_CURRENT_B_HIGH`, then `OUTPUT_CURRENT_HIGH` | sub 10, bits 9 / 10 / 11; sub 00, bit 3 | OCPP `OverCurrentFailure`, info `L1OvrCurr` / `L2OvrCurr` / `L3OvrCurr`. |
| – | SD card / NAND failure | `SD_CARD_FAULT` | sub 10, bit 16 | NAND builds reuse this same bit for NAND failure. Info `MediaFail`. |

### D-23: full alarm table (Code)

**Columns**

- **Class:**
  - *Critical*: state F, the session stops, relays open 3 s later.
  - *Mains*: during a session, pause and resume by itself; when idle, FAULT.
  - *Info only*: no action.
- **Latches = Yes**: the alarm stays until restart. It also clears if its bit is set in the "unlatch" mask (BLE 0x49).
- **Enabled by default = No**: the alarm is never raised until enabled with BLE 0x50.
- **Delays**: set and clear delays in ms. They are fixed (0x51 does nothing over BLE).

**Configuration masks (same layout as 0x39)**

- 0x50 = enable mask.
- 0x49 = unlatch mask (1 = auto-clears).
- Sub-commands: `00` / `10` read bits 0–31 / 32–63; `01` / `11` write them.

**Variants:** the table is identical for LC, NAND and LC-SD. HC differences are shown inline. Spare bits 20–24 and 58–63 are omitted.

| Bit | Firmware name | UART text after `Alarm SET Name :  ` | BLE 0x39 | Group / OCPP errorCode | OCPP `info` | Class | Latches? | Enabled by default | Set / clear delay (ms) |
|---|---|---|---|---|---|---|---|---|---|
| 0 | `MAINS_FAIL` | `MAINS_FAIL` | sub 00, bit 0 | 303 / OverVoltage or UnderVoltage | – | Mains | No | Yes | 5000 / 1000 |
| 1 | `MAINS_LOW` | `MAINS_LOW` | sub 00, bit 1 | 303 / UnderVoltage | – | Mains | No | Yes | 1000 / 1000 |
| 2 | `MAINS_HIGH` | `MAINS_HIGH` | sub 00, bit 2 | 303 / OverVoltage | – | Mains | No | Yes | 1000 / 1000 |
| 3 | `OUTPUT_CURRENT_HIGH` | `OUTPUT_CURRENT_HIGH` | sub 00, bit 3 | 302 / OverCurrentFailure | – | Critical | **Yes** | Yes | 3000 / 1000 |
| 4 | `EARTH_DETECT` | `EARTH_DETECT` | sub 00, bit 4 | 301 / GroundFailure | `EarthOpen` | Critical | **Yes** | Yes | 1000 / 1000 |
| 5 | `EARTH_LEAKAGE` | `EARTH_LEAKGE` | sub 00, bit 5 | 103 / GroundFailure | `DCFault` | Mains; becomes Critical + latched on the 2nd trip (D-26). **HC: Critical, latched** | No (HC: Yes) | Yes | 10 / 1000 |
| 6 | `PWM_FAULT` | `PWM_FAULT` | sub 00, bit 6 | 201 / EVCommunicationError | `VehCPFault` | Critical | No, but stays until restart (D-11) | Yes | 1000 / 1000 |
| 7 | `EM_COMM_FAULT` | `EM_COMM_FAULT` | sub 00, bit 7 | 401 / PowerMeterFailure | – | Critical | No | Yes | 1000 / 1000 |
| 8 | `RFID_COMM_FAULT` | `RFID_COMM_FAULT` | sub 00, bit 8 | 403 / ReaderFailure | `RFIDFault` | Critical | No | Yes | 1000 / 1000 |
| 9 | `WIFI_BLE_COMM_FAULT` | `WIFI_BLE_COMM_FAULT` | sub 00, bit 9 | 402 / InternalError | `WifiFault` | Critical | No | **No** | 1000 / 1000 |
| 10 | `LCD_BOARD_COMM_FAULT` | `LCD_BOARD_COMM_FAULT` | sub 00, bit 10 | not reported | – | Critical | Yes | **No** | 1000 / 1000 |
| 11 | `LED_BOARD_COMM_FAULT` | `LED_BOARD_COMM_FAULT` | sub 00, bit 11 | not reported | – | Critical | Yes | **No** | 1000 / 1000 |
| 12 | `NE_VOLT_HIGH` | `NE_VOLT_HIGH` | sub 00, bit 12 | 301 / GroundFailure | `NEHighVolt` | Critical | No (latches if raised while charging) | Yes | 1000 / 1000 |
| 13 | `OUTPUT_CURRENT_VERY_HIGH` | `OUTPUT_CURRENT_VERY_HIGH` | sub 00, bit 13 | 302 / OverCurrentFailure | – | Critical | Yes | Yes | never raised (F6) |
| 14 | `EMERGENCY_DETECT` | `EMERGENCY_DETECT` | sub 00, bit 14 | 101 / InternalError | `Emergency` | Critical | No | **No** (F2) | 1000 / 1000 |
| 15 | `SPD_FAIL` | `SPD_FAIL` | sub 00, bit 15 | not reported | – | Critical | Yes | **No** | 1000 / 1000 |
| 16 | `MAINS_VERY_HIGH` | `MAINS_VERY_HIGH` | sub 00, bit 16 | 303 / OverVoltage | – | Mains | No | Yes | never raised (F6) |
| 17 | `TEMPERATURE_HIGH` | `TEMPERATURE_HIGH` | sub 00, bit 17 | 104 / HighTemperature | `HiTemp` | Critical | No, but stays until restart (D-02) | Yes | 1000 / 1000 |
| 18 | `TRACK_TEMP_DERATE` (HC: spare) | not logged | sub 00, bit 18 | not reported | – | Status only | – | – | live |
| 19 | `TRACK_TEMP_RECOVERY` (HC: spare) | not logged | sub 00, bit 19 | not reported | – | Status only | – | – | live |
| 25–31 | `SYSTEM_PART_SERIAL_NUMBER_CHANGE`, `WIFI_SERVER_IP_ADDR_CHANGE`, `WIFI_SSID_CHANGE`, `WIFI_CHARGER_ID_CHANGE`, `WIFI_PASSWORD_CHANGE`, `WIFI_HANDSHAKE_PATH_CHANGE`, `WIFI_PORT_PARAM_CHANGE` | same | sub 00, bits 25–31 | not reported | – | Info only | No | **No** | 1000 / 1000 |
| 32 | `MAINS_RPH_FAIL` | `MAINS_RPH_FAIL` | sub 10, bit 0 | 303 / UnderVoltage | `L1VoltLow` | Mains | No | Yes | 5000 / 1000 |
| 33 | `MAINS_RPH_LOW` | `MAINS_RPH_LOW` | sub 10, bit 1 | 303 / UnderVoltage | `L1VoltLow` | Mains | No | Yes | 1000 / 1000 |
| 34 | `MAINS_RPH_HIGH` | `MAINS_RPH_HIGH` | sub 10, bit 2 | 303 / OverVoltage | `L1VoltHigh` | Mains | No | Yes | 1000 / 1000 |
| 35 | `MAINS_YPH_FAIL` | `MAINS_YPH_FAIL` | sub 10, bit 3 | 303 / UnderVoltage | `L2VoltLow` | Mains | No | Yes (3-phase only) | 5000 / 1000 |
| 36 | `MAINS_YPH_LOW` | `MAINS_YPH_LOW` | sub 10, bit 4 | 303 / UnderVoltage | `L2VoltLow` | Mains | No | Yes (3-phase only) | 1000 / 1000 |
| 37 | `MAINS_YPH_HIGH` | `MAINS_YPH_HIGH` | sub 10, bit 5 | 303 / OverVoltage | `L2VoltHigh` | Mains | No | Yes (3-phase only) | 1000 / 1000 |
| 38 | `MAINS_BPH_FAIL` | `MAINS_BPH_FAIL` | sub 10, bit 6 | 303 / UnderVoltage | `L3VoltLow` | Mains | No | Yes (3-phase only) | 5000 / 1000 |
| 39 | `MAINS_BPH_LOW` | `MAINS_BPH_LOW` | sub 10, bit 7 | 303 / UnderVoltage | `L3VoltLow` | Mains | No | Yes (3-phase only); never triggers on LC/NAND (F1) | 1000 / 1000 |
| 40 | `MAINS_BPH_HIGH` | `MAINS_BPH_HIGH` | sub 10, bit 8 | 303 / OverVoltage | `L3VoltHigh` | Mains | No | Yes (3-phase only) | 1000 / 1000 |
| 41 | `OP_CURRENT_R_HIGH` | `OP_CURRENT_R_HIGH` | sub 10, bit 9 | 302 / OverCurrentFailure | `L1OvrCurr` | Critical | **Yes** | Yes | 3000 / 1000 |
| 42 | `OP_CURRENT_Y_HIGH` | `OP_CURRENT_Y_HIGH` | sub 10, bit 10 | 302 / OverCurrentFailure | `L2OvrCurr` | Critical | **Yes** | Yes (3-phase only) | 3000 / 1000 |
| 43 | `OP_CURRENT_B_HIGH` | `OP_CURRENT_B_HIGH` | sub 10, bit 11 | 302 / OverCurrentFailure | `L3OvrCurr` | Critical | **Yes** | Yes (3-phase only) | 3000 / 1000 |
| 44 | `EM_IC_1_COMM_FAULT` | `EM_IC_1_COMM_FAULT` | sub 10, bit 12 | 401 / PowerMeterFailure | `EM1Fault` | Critical | **Yes** | Yes | 1000 / 1000 |
| 45 | `EM_IC_2_COMM_FAULT` | `EM_IC_2_COMM_FAULT` | sub 10, bit 13 | 401 / PowerMeterFailure | `EM2Fault` | Critical | **Yes** | Yes (3-phase only) | 1000 / 1000 |
| 46 | `LORA_COMM_FAULT` | `LORA_COMM_FAULT` | sub 10, bit 14 | not reported | – | Info only | Yes | **No** | 1000 / 1000 |
| 47 | `PWM_GUN_2` | `PWM_GUN_2` | sub 10, bit 15 | 202 / EVCommunicationError | `UnexpCP` | Critical | No | **No** | 1000 / 1000 |
| 48 | `SD_CARD_FAULT` | `SD_CARD_FAULT` | sub 10, bit 16 | 101 / InternalError | `MediaFail` | Critical | **Yes** | Yes | 1000 / 1000 |
| 49 | `ENCRYPTION_IC_FAULT` | `ENCRYPTION_IC_FAULT` | sub 10, bit 17 | not reported | – | Critical | Yes | **No** | 1000 / 1000 |
| 50 | `EXT_EEP_COMM_FAULT` | `EXT_EEP_COMM_FAULT` | sub 10, bit 18 | 101 / InternalError | `EEPROMFlt` | Critical | **Yes** | Yes | 1000 / 1000 |
| 51 | `EXT_RS485_COMM_FAULT` | `EXT_RS485_COMM_FAULT` | sub 10, bit 19 | 101 / InternalError | `ExtEMFlt` | Info only | Yes | **No** | 1000 / 1000 |
| 52 | `WELD_DETECTION_FAULT` | `WELD_DETECTION_FAULT` | sub 10, bit 20 | 102 / PowerSwitchFailure | `RelayStuck` | Critical | **Yes** | Yes | 500 / 1000 |
| 53 | `SERVO_LOCK_FAIL` | `SERVO_LOCK_FAIL` | sub 10, bit 21 | not reported | – | Critical | Yes | **No** | 1000 / 1000 |
| 54 | `GRID_MAX_CURRENT_REACHED` | `GRID_MAX_CURRENT_REACHED` | sub 10, bit 22 | not reported | – | Info only | No | Yes | 1000 / 1000 |
| 55 | `CHARGER_MIN_CURRENT_REACHED` | `CHARGER_MIN_CURRENT_REACHED` | sub 10, bit 23 | not reported | – | Info only | No | Yes | 1000 / 1000 |
| 56 | `GSM_COMM_FAULT` | `GSM_COMM_FAULT` | sub 10, bit 24 | 402 / InternalError | `GSMFault` | Info only | No | Yes | 1000 / 1000 |
| 57 | `CHARGER_ZERO_CURRENT` | `CHARGER_ZERO_CURRENT` | sub 10, bit 25 | not reported | – | Info only | No | Yes | 1000 / 1000 |

These are **factory defaults**. A unit that has been configured over BLE or RMS can have different enable and unlatch masks: read 0x50 and
0x49 first.

**OCPP priority when several alarms are active** (highest first):

```
GroundFailure (103, 301) > HighTemperature > OverCurrentFailure > PowerSwitchFailure >
EVCommunicationError > PowerMeterFailure > ReaderFailure > InternalError > Over/UnderVoltage
```

---

## 3. Expected behaviour after an event (Code)

| # | Event | Answer |
|---|---|---|
| D-24 | Mains lost during charging, then restored | **`resumed`**, if the Recovery feature is on (factory default: on) and the EV is still plugged in. LC/NAND keep the MCU alive on a supercap: when mains returns (≥ 90 V for 15 s) the charger **soft-resets**. A longer outage is a normal power-on. After boot the session restarts with the same start source (RFID / BLE / Wi-Fi). Log: `Gun 1 Parameter :  Restoring Charging, started via RFID` (or `Bluetooth` / `WIFI`). HC: no supercap reset; recovery on the next boot is the same. A session started any other way (OCPP remote start, plug-and-charge) is not restored. |
| D-25 | EV requests ventilation (state D) | **`charging`**. State D is treated exactly like state C; there is no ventilation check. |
| D-26 | After an RCD trip, leakage removed | **LC / NAND / LC-SD:** **`resumed`** once, then **`stopped`**. Detection runs **only in CHARGING**. Feedback must stay high for 2000 ms or 400 ms, set by the control-card serial date (2000 ms for Sep 2025 – Mar 2026, 400 ms otherwise). 1st trip in a session: PWM off, relays open 50 ms later, EVSE_SUSPENDED, a **2 min cool-down**, then charging resumes automatically. 2nd trip in the same session (2nd-trip time 500 ms, or 0xD5 setting): alarm becomes Critical + latched, **restart required**, LED red 2 s on / 2 s off. The retry count resets when the session ends. **HC:** **`stopped`**: trips immediately (no time filter) in any state, latched, restart required. |
| D-27 | Phase loss on a 3-phase charge | **`resumed`**: the session pauses (relays open), then continues by itself when the phase returns. It does not continue on the remaining phases. |
| D-28 | EPO pressed, then released | **Disabled by default** (F2). If enabled (BLE 0x50, bit 14): the session **stops** (Critical). The alarm clears 1 s after release; the charger returns to Available/connected and a **new start is needed**. It does not latch. |
| D-29 | DataTransfer, any vendorId | The vendorId is **not checked**. Status depends on `messageId`: `CC_CONFIG` → `Accepted` with data. `Stop_Time` / `Stop_Energy` → `Accepted` if a session is running, else `Rejected`. Anything else → **`Rejected`** with `"data":"Unidentified MessageId"`. The firmware never returns `UnknownMessageId` or `UnknownVendorId`. |
| D-30 | Vendor ID accepted | Any string. In our own messages the firmware sends `Exicom`. |
| D-31 | Network priority | **Ethernet > Wi-Fi > GSM** on LC, NAND and HC. The highest bearer that is up and has an IP wins; failover is automatic. Log on every change: `NetworkArbiter: active bearer <old> -> <new>` with names `none`, `eth0`, `wifi0`, `ppp0(gsm)`. The FC41D Wi-Fi module (AT-socket mode) is not part of this arbiter; see D-74. |
| D-32 | Idle state name | `AVAILABLE` (not `IDLE`). See "Read this first". |

---

## 4. Boot and identity

### D-33: application version (Code + real log)

- Line: `SOFTWARE DETAILS:  :  CURRENT SOFTWARE VERSION: <a>.<b>.<c>.<d>`
- Real example: `SOFTWARE DETAILS:  :  CURRENT SOFTWARE VERSION: 35.32.9.55`
- Same value from BLE 0x52: 4 bytes `a b c d`.
- Format: `35` = hardware, `32` = LC SD / `39` = NAND / `24` = HC, then revision, then build.

| Build | Version in source |
|---|---|
| LC | 35.32.9.254 |
| NAND | 35.39.4.13 |
| LC-SD (merged) | 35.32.9.5 |
| HC | 35.24.10.4 |

The release number for the test profile must come from the release note; the last digit changes every build.

OCPP BootNotification sends `firmwareVersion` as `B:<Wi-Fi/BLE module fw>_M:<a.b.c.d>_EM1:<x.y.z>_EM2:<x.y.z>`.

### D-34: bootloader version (Code + real log)

| Bootloader | Exact line | Version in source |
|---|---|---|
| SD (LC, LC-SD) | `Starting Bootloader Ver: 35.25.1.1` (no dashes) | 35.25.1.1 |
| NAND | `--- Starting Bootloader Ver: 35.42.2.1 ---` | 35.42.2.1 |

- Real NAND log, older build: `--- Starting Bootloader Ver: 35.42.0.1 ---`.
- HC bootloader: **Bench**. Please read it from an HC boot log.

### D-35: boot lines on a healthy boot (Code + real log)

The count is **not fixed**. It depends on Home / Home Pro mode, the external meter, and which certificates exist. Match the lines
below instead of a count. Order on a healthy **LC / LC-SD (SD card)** boot:

```
#exicom:[Module Initialization :  SD Card initialization Successful
#exicom:[SD Card File Initialization :  Debug Log File Initialization Successful
#exicom:[SD Card File Initialization :  Alarm Log File Initialization Successful
#exicom:[SD Card File Initialization :  Alarm Log Counter File Initialization Successful
#exicom:[SD Card File Initialization :  Session Log File Initialization Successful
#exicom:[SD Card File Initialization :  Session Log Counter File Initialization Successful
#exicom:[SD Card File Initialization :  Ocpp Session Log File Initialization Successful
#exicom:[SD Card File Initialization :  Ocpp Session Log Counter File Initialization Successful
#exicom:[SD Card File Initialization :  certificate not available            (or: Certificate loaded in memory)
#exicom:[SD Card File Initialization :  Clone-certificate not available      (or: Clone-Certificate Read in memory)
#exicom:[SD Card File Initialization :  MQTT Root CA ...                     (loaded / not available)
#exicom:[SD Card File Initialization :  MQTT Client Cert ...                  (loaded / not available)
#exicom:[SD Card File Initialization :  Delete APP Files
SOFTWARE DETAILS:  :  CURRENT SOFTWARE VERSION: x.x.x.x
#exicom:[Code Type :  The Charger is in Home Pro Mode                 (or Home Mode)
#exicom:[Module Initialization :  [Initializing (HOME-PRO) features]  (Home Pro only)
#exicom:[Module Initialization :  [Initializing RFID USART]           (Home Pro only)
#exicom:[Module Initialization :  Initializing Modem USART
#exicom:[Module Initialization :  Initializing Default Values
#exicom:[Module Initialization :  Checking Signatures
Module Initialization :  Reading All EEPROM Values
#exicom:[Module Initialization :  Initializing Structures Values
#exicom:[Module Initialization :  Initializing ADC's for PWM read
#exicom:[Module Initialization :  Initializing ADC's for Temperature
#exicom:[Module Initialization :  Initializing BLE module Sequence
#exicom:[Module Initialization :  BLE Module initialization Successful
#exicom:[Module Initialization :  Starting Main APP Task
#exicom:[Module Initialization :  Starting Software Timer
#exicom:[Module Initialization :  Initializing EM1 USART
#exicom:[Module Initialization :  Initializing EM2 USART
#exicom:[Module Initialization :  If required initialize External Energy Meter USART
#exicom:[Module Initialization :  Initializing EXternal Energy Meter USART
```

A failure shows the same tag with `Failed` instead of `Successful`. For example:
`#exicom:[Module Initialization :  SD Card initialization failed` raises `SD_CARD_FAULT`.

**NAND (merged NAND build) differences:** the SD lines are replaced by these. The two tag spellings really are mixed in this build:

```
#exicom:[Module Initialization :  NAND Flash initialization Successful
#exicom:[Nand Falsh File Initialization :  Debug Log File Initialization Successful
#exicom:[NAND File Initialization :  Alarm Log File OK
#exicom:[NAND File Initialization :  Alarm Counter File OK
#exicom:[NAND File Initialization :  Session Log File OK
#exicom:[NAND File Initialization :  Session Counter File OK
#exicom:[NAND File Initialization :  OCPP Session Log File OK
#exicom:[NAND File Initialization :  OCPP Session Counter File OK
#exicom:[NAND File Initialization :  Certificate not available       (or: Certificate loaded in memory)
#exicom:[NAND File Initialization :  Clone-certificate not available
```

The NAND failure lines use `Nand Falsh File Initialization :  ... Failed`. The one exception is the alarm-log failure, see F9. An older NAND build (real log, Apr 2026) printed
`Nand Falsh File Initialization` for every line; match on the text after the tag.

The boot banner before these lines (Code + real log):

```
#exicom:[*******LightSpinAir_v500-(LC_w_o_Ethernet_1PH_FW)*******
#exicom:[Compiled: <date> <time>
EEPROM_WRITE_COUNT: <n>
```

The text in brackets after `LightSpinAir_v500-` is the board-strap type: `LC_w_o_Ethernet_3PH_FW`, `LC_w_o_Ethernet_1PH_FW`,
`LC_3PH_FW`, `LC_1PH_FW`, `LC_w_Ethernet_3PH_FW`, `LC_w_Ethernet_1PH_FW` or `UL_1PH_FW`.

### D-36: reset cause (Code; values Bench)

LC, NAND and HC all print one line:

```
BOOT: reset cause RSR=0x<8 hex digits> <words>
```

`<words>` is any of `POWERON`, `SOFTWARE`, `PIN`, `BROWNOUT`, `IWDG`, `WWDG`, `LOWPOWER`.

- Match on the **words**, not the hex. The hex also contains CPU / domain bits.
- Expected:
  - Normal power-on: `POWERON` (usually together with `PIN` and `BROWNOUT`).
  - Soft reset (0x3B, 0x53, OCPP Reset, FOTA): `SOFTWARE`.
- **No watchdog is enabled** in any of these builds, so `IWDG` / `WWDG` will not appear.
- Please capture the exact hex once per case on a unit.

### D-37: EEPROM_WRITE_COUNT (Code)

- The counter goes up by **1 for every successful EEPROM write**, including the counter's own save.
- It is printed at boot and then every ~10 s as `EEPROM_WRITE_COUNT: <n>`.
- There is no fixed number per boot, session or setting change. During charging, cumulative energy and session data are written
  periodically, so the increase grows with session length.
- Suggested test: check that it **does not jump abnormally** (for example by more than a few hundred per hour while idle), not an exact
  value.

### D-38: relay switching count (Code)

- The count goes up by **1 on every relay close and 1 on every relay open**, so a normal session adds **2**. Recovery paths can add
  more.
- BLE 0xCD returns the stored count (u32, big-endian).
- Saving is lazy (F8). Log: `Relay Switching Count: :  Relay Switching Count: <n>`.

### D-39: BLE name (Code + real log)

- Format: `<characters 4–15 of the system serial number>_<last 4 hex digits of the BLE MAC, upper case>`.
- Example: serial `xxx600000000015`, BLE MAC `…:1c:94` → `600000000015_1C94`.
- The MAC comes from `AT+QBLEADDR?`, not the Wi-Fi MAC.
- The name cannot be set over BLE: 0x5B does nothing.

### D-40, D-41: Spin Free

**Other team**: Spin Free (TM4C) firmware owner.

---

## 5. Programming, calibration and factory reset

### D-42: flash addresses (Code)

- STM32H743 (LC, NAND, HC): bootloader at `0x08000000`, **application at `0x08040000`** (1920 KB).
- GD32 / TM4C: **Other team**.

### D-43 / D-44: images and version location (Code; files Other team)

- **Files:**
  - Application image: `LightSPinAir_v500.bin`. The default FTP path in code is `/SPIN_HP_TESTING_SOFTWARE/SW/LC/RMS/LightSPinAir_v500.bin`.
  - On the charger it is stored as `app.bin`, plus the marker file `adlcomp.txt` that tells the bootloader the download is complete.
  - The release `.bin` / `.hex` files must come from the **release owner**.
- **Corrupt image:** see F3. You can make one yourself by flipping one byte in a release `.bin`:
  - over **BLE** it must be refused: `CRC Verification Fail - <crc>` / `Expected CRC - <crc>`, reply `EE EE`;
  - over **FTP / OCPP / RMS** a same-size corrupt file is **not** refused;
  - a **short** file is refused: `Incomplete_file_deleted`.
- **D-44:** the version is **not** in a header or at a fixed offset, and not in the file name. It is compiled in. Read it after boot
  (D-33) or with BLE 0x52.

### D-45 / D-46 / D-49: calibration (Code)

- The calibration values live in the energy-meter IC. The MCU only passes them through.
- Each value is a **signed 32-bit integer, big-endian** in D0..D3.
- Sub-codes: `00` read high-range, `01` write high-range, `10` read low-range, `02` write low-range.
- A write while another calibration is still in progress replies `FF FF FF FF`.

| Quantity | R (L1) | Y (L2) | B (L3) |
|---|---|---|---|
| Voltage gain | 0x04 | 0x06 | 0x08 |
| Voltage offset | 0x05 | 0x07 | 0x09 |
| Current gain | 0x12 | 0x9F | 0xA1 |
| Active-power gain | 0xB6 | 0xB8 | 0xBA |
| Phase correction | 0xBF | 0xC0 | 0xC1 |
| N-E voltage gain / offset | 0xA5 / 0x44 / 0x45 | | |
| Current offset | 0x13 | | |
| External CT gain | 0xA3 | | |

- **D-46:** the firmware has **no range check**. A sanity band must come from the meter / production team. **Bench**: read the
  values from 3 good units to set one.
- **D-49:** the firmware has no calibration routine and no fixed points. The gains are calculated by the production calibration tool.
  The calibration points are that tool's choice. **Other team**: production / calibration tool owner.

### D-47: factory reset, 0x53 (Code)

Frame: `10 AC 53 01 00 00 00 <value>`. Every value reboots the charger.

| Value | Effect |
|---|---|
| 1 | Thresholds only: voltage / current / N-E / earth limits, temperature threshold, session-start energy, appointment, smart-charging limits → defaults. |
| **2** | **Full factory reset.** Thresholds as in 1, **plus** card / system serial numbers, part numbers, power-card serial / part, charger ID, Wi-Fi SSID / password, APN, server address / port / path, BLE and Wi-Fi passwords, time zone, **cumulative kWh and time (to 0)**, transaction ID, OCPP config keys, DLB / WLC settings, rated current, RFID list, recovery feature, RMS parameters → defaults. **Serial numbers become `123456789012345`.** |
| 3 | Settings reset that **keeps identity**. Like 2, but **keeps** serial / part numbers, server address / port / path, charger type, rated current, phase and RFID list. Also clears the pending firmware update and the RMS certificate download links. |
| 4 | Clears only the pending firmware-update info. |
| 5 | Restores the production snapshot saved with **0xD7**: port, rated current, phase, charger type, system serial / part number, RFID 1–2, alarm-enable mask, Wi-Fi SSID / password, charger ID, handshake path and server address. Does nothing if 0xD7 was never sent. |

### D-48: defaults and what is kept (Code)

- Calibration gains are **never** reset (they live in the meter IC).
- The MAC address is **never** reset (it belongs to the Wi-Fi/BLE module).
- Serial numbers are kept only by values **3** and **5**.

Defaults for the codes you listed:

| Code | Default |
|---|---|
| 0x1D (duty / rated current) | 32 A (`UL_1PH_FW`: 48 A) |
| 0x34 (RFID authentication / recovery) | on |
| 0x32 (BLE password) | 1234567 (`0x0012D687`) |
| Time zone | +05:30 |
| Phase | 1-phase |

0xAD, 0xC2 and 0xBD return the values set in `Default_Values_Init()`. We recommend validation reads them after a reset on a
**golden unit** and uses those as the reference.

---

## 6. BLE commands

### 6a. Missing commands

| # | Answer |
|---|---|
| D-50 | **The MAC is read-only.** It comes from the Wi-Fi/BLE module. Read it with **0xE1**: reply is the ASCII string `<system serial>\|<MAC>`. It is also printed at boot as `+QWLMAC:ec:b5:0a:26:45:15` (Wi-Fi MAC) and `+QBLEADDR:ec:b5:0a:26:1f:dc` (BLE MAC), both inside `#exicom:[WorldNetworkCommTask Receive:  :  ...` lines (real log). |
| D-51 | **No BLE command for the OCPP CA certificate.** The OCPP server certificate is the file `CERT.TXT`, installed through the FTP download path (OCPP UpdateFirmware or BLE 0x88 with a path containing `CERT.TXT`); the charger reboots after it. The 0x88 / 0x41 certificate commands are for the **RMS (MQTT)** certificates, not OCPP. |
| D-52 | **Not available.** There is no auxiliary-contact read. The only feedback input is the weld-detect pin, which is used for weld detection and is not exposed over BLE. |
| D-53 | **Partly.** BLE **0x73** D3: `0` = OCPP not connected, `1` = OCPP over Wi-Fi, `2` = OCPP over GSM **or** Ethernet (not separable). For the exact bearer use the UART line `NetworkArbiter: active bearer ...` (D-31), or OCPP StatusNotification `info`: `EthernetConnected` / `WifiConnected` / `GsmConnected, __rssi__:<n>`. |

### 6b. Encodings

All of these are the same in LC, NAND and HC.

| # | Code | Answer |
|---|---|---|
| D-54 | 0x35 | GET only. **u32 big-endian, unit 10 Wh** (value ÷ 100 = kWh). This is the energy of the current or last session. It **resets when a new session starts** and keeps its value after stop until then. |
| D-55 | 0x01 | GET only. **float, Wh**. This is the energy-meter IC's running total (sum of phases), **not** the charger's lifetime counter. For the lifetime counter use **0x65**: u32, unit 10 Wh. |
| D-56 | 0x0A / 0x0B / 0x0C | GET only (sub 00). **float, volts**, L1 / L2 / L3. Below 70 V reads 0. On 1-phase units L2 / L3 read 0. |
| D-57 | 0x14 / 0xA7 / 0xA9 | GET only. **float, amps**, L1 / L2 / L3. 0x14 reports < 1.0 A as 0. |
| D-58 | 0x84 | GET only. **float, apparent power** (sum of phases, VA; the meter's own scaling). There is no BLE command for total **active** power. Per-phase active power: 0xB0 / 0xB2 / 0xB4 (float). |
| D-59 | 0x1C | GET only. D0 = 0, D1 = 0, D2 = PWM status (`0` = off / 100 %, `1` = oscillating), D3 = CP state. The A–F letters below are the IEC states as the firmware maps them (Bench: confirm on a unit). |
| D-60 | 0xCD | GET only. **u32 big-endian**, count of relay operations (D-38). |
| D-61 | 0x3A | **Does nothing**: the firmware only echoes the frame. Start / stop is **0x3C**, see below. |
| D-62 | 0x80 | SET: D3 = `1` relays on, `0` relays off, `2` weld-detection test, `9` back to normal. GET returns the current mode (u32). **Debug only**: it overrides normal relay control. |
| D-63 | 0x99 | GET / SET. **float, amps** (maximum grid current for DLB). Stored in EEPROM. |
| D-64 | 0x64 / 0x5E / 0x60 | See below. |
| D-65 | 0xD6 | **Yes, this is the OCPP Basic-auth password** (`AuthorizationKey`, security profile 1). Storage is 64 bytes, written in chunks like 0x64 (16 chunks). OCPP-compliant form: **32–40 hex characters** (16–20 bytes); the charger sends `Authorization: Basic base64(<ChargerID>:<bytes>)`. A literal `user:password` string is also accepted. The server can change it with ChangeConfiguration `AuthorizationKey`. |
| D-66 | 0x73 | See D-53. |
| D-67 | 0xC3 / 0xC4 | 0xC3: u32 big-endian. Your assumption 0 = DHCP / 1 = static matches the firmware. **Bench**: confirm on Ethernet. 0xC4: IPv4 as 4 bytes **in order** (D0.D1.D2.D3). 0xC5 = netmask, 0xC6 = gateway, 0xC7 / 0xC8 = DNS 1 / 2, same format. |

**CP state values for 0x1C, D3:**

| Value | State | Value | State |
|---|---|---|---|
| 0 | A1 | 6 | D1 |
| 1 | B1 | 7 | D2 |
| 2 | C1 | 8 | F |
| 3 | A2 | 9 | E |
| 4 | B2 | 10 | EV self-test |
| 5 | C2 | 11 | none |

`1` = PWM off and `2` = PWM on.

**D-64: server address, port and path**

- **0x64 server address:** an ASCII string of up to 128 bytes. **A hostname is allowed.**
  - Write: in 4-byte chunks `10 AC 64 <chunk 1..32> c1 c2 c3 c4`, characters in order, NUL-padded.
  - Read: `10 AC 64 00 ..` returns 4 + 128 bytes.
  - The scheme is chosen by the **prefix inside this string**: `wss://`, `wss:` or `https://` = TLS (wss); `ws://`, `ws:` or no prefix =
    plain ws.
- **0x5E port:** u32 big-endian. Values 0–9 are replaced with 80.
- **0x60 handshake path:** the same 128-byte chunked string format as 0x64.

**Start / stop over BLE (0x3C)**

- Start: `10 AC 3C 01 01 <BLE password, 3 bytes>`
- Stop: `10 AC 3C 01 10 <BLE password, 3 bytes>`
- With the default password: start = `10 AC 3C 01 01 12 D6 87`, stop = `10 AC 3C 01 10 12 D6 87`.
- The reply echoes the frame. `FF FF FF FF` means wrong password, or the gun is Available / Finishing / Unavailable / Booting / Fault.
- An echo does not prove that charging started. Check 0x67, or the log `Gun 1 Parameter :  BLE Start Received`.

**Other useful commands**

| Command | Effect |
|---|---|
| 0x3B | `10 AC 3B 01 01 00 00 00` soft reset |
| 0x52 | Software version |
| 0x67 | Gun state |
| 0x86 | Set the current limit live: float A, 6..rated or 0 |
| 0x69 / 0x6F | Session / alarm log counts |
| 0x76 | SD test |
| 0x82 | EEPROM test |
| 0xCE / 0xCF | NAND build only: NAND write test (D3: 1 = OK, 2 = fail) / file count |

### 6c. Long replies

**D-68: 0x68 GET_SESSION_LOGS** (identical on SD and NAND)

- Request: `10 AC 68 00 <offset hi> <offset lo> <count hi> <count lo>`. Offset **0 = newest**. Newest first.
- The maximum stored is **2000** sessions (ring buffer). Use 0x69 to get the count first.
- Each record comes back as its own **26-byte** notification:

| Byte | Content |
|---|---|
| 0 | `0x7C` |
| 1–3 | Start hour, minute, second |
| 4 | `0x00` |
| 5 | `0x23` |
| 6 | Start year (RTC year byte) |
| 7 | Start month, **0-based** (Jan = 0) |
| 8 | Start day |
| 9 | `0x00` |
| 10 | `0x23` |
| 11–13 | Stop hour, minute, second |
| 14 | `0x00` |
| 15 | `0x23` |
| 16 | Stop year |
| 17 | Stop month (0-based) |
| 18 | Stop day |
| 19 | `0x00` |
| 20 | `0x23` |
| 21–24 | Session energy, u32 big-endian, **10 Wh units** |
| 25 | `0x25` |

- **There is no stop-reason field** in the BLE record. The stop reason is only in the OCPP StopTransaction: `Local`, `Remote`,
  `EVDisconnected`, `PowerLoss`, `DeAuthorized`, `HardReset`, `SoftReset`, `Other`.
- The year byte is the raw RTC value. **Bench**: confirm on one record whether it is 2-digit (26) or years since 1900 (126).

**D-69: 0x70 GET_Alarm_LOGS**

- Request: `10 AC 70 00 <offset hi> <offset lo> <count hi> <count lo>`. Offset **1 = newest** (F5). Newest first.
- The maximum stored is **1000** (ring buffer). Use 0x6F for the count.
- Sub `00` sends **16-byte** records:

| Byte | Content |
|---|---|
| 0 | `0x7C` |
| 1–3 | Hour, minute, second |
| 4 | Event: `1` = set, `0` = clear, `0x2B` = charger reset |
| 5 | `0x23` |
| 6 | Year |
| 7 | Month, 0-based |
| 8 | Day |
| 9 | `0x00` |
| 10 | `0x23` |
| 11–14 | Changed alarm bit as a mask, low 32 bits, big-endian |
| 15 | `0x25` |

- Sub `10` sends **20-byte** records: the same fields, but bytes 11–18 hold the full 64-bit mask (big-endian) and byte 19 is `0x25`.
- The mask has exactly one bit set. That bit is the alarm number in the D-23 table.

---

## 7. UART log lines

| # | Event | Exact firmware line | Tag |
|---|---|---|---|
| D-70 | Alarm raised | `Alarm SET Name :  <NAME>` | Code |
| D-71 | Alarm cleared | `Alarm CLEAR Name :  <NAME>` | Code |
| D-72 | RFID card read | **No line with the UID.** On a tap: `RFID :  Scan NEW=<n> START=<n> PREP=<n> CMD=<n>`, then `RFID :  Auth OK=...` or `RFID :  REJECTED: ...`. The UID only appears inside the OCPP `Authorize` / `StartTransaction` JSON (`WorldNetworkCommTask Send:  :  [2,...,"Authorize",{"idTag":"..."}]`). BLE **0x5F** returns the last scanned UID (sub 00 = high 4 bytes, sub 10 = low 4 bytes). | Code |
| D-73 | Session end | **No single line with energy and reason.** The sequence is: `Gun 1 Parameter :  Billing the Session`, then `Ocppsession counters:  :  OCPP Session counter: <n> \|\| Session overflowflag: <n>`, then `session counters:  :  Session counter: <n> \|\| Session overflowflag: <n>`, then the StopTransaction JSON (`meterStop` in Wh, `reason`). Use BLE 0x35 / 0x68 for the energy. | Code |
| D-74 | Wi-Fi connected | **FC41D module (AT mode):** `#exicom:[WorldNetworkCommTask Receive:  :  +QSTASTAT:WLAN_CONNECTED`, then `#exicom:[WorldNetworkCommTask Receive:  :  +QSTASTAT:GOT_IP`. Polling while up: `+QSTAST:STATION_UP`. **FCM266D module (PPP):** `NetworkArbiter: active bearer none -> wifi0`. **Bench**: the wrong-password / failed reply text from the module has not been captured. | Code + real log |
| D-75 | Ethernet got IP | `ETH IP confirmed: <ip>` | Code |
| D-76 | 4G registered | Accepted on modem replies `+CREG: 0,1` / `+CREG: 1,1` / `+CREG: 0,5` / `+CREG: 1,5` (and the same for `+CGREG`). On success: `PPP UP, IP = <ip>  Active interface -> ppp0`, plus `NetworkArbiter: active bearer ... -> ppp0(gsm)`. | Code |
| D-77 | SIM ICCID | The modem reply `+QCCID: <n>`, then `#exicom:[Rx modem data  :  CCID Verified`. The ICCID also goes in BootNotification `"iccid"`. BLE 0xCC returns CCID / IMSI. | Code |
| D-78 | OCPP connected | **CycloneTCP (Ethernet / GSM / FCM266D):** `#exicom:[WebSocket: Connected to server,OK :o)`. **FC41D Wi-Fi:** `WorldNetworkCommTask send:  :  OCPP_HANDSHAKE_SENT`, then `WorldNetworkCommTask send:  :  HANDSHAKE_RECIEVED`. Then the BootNotification JSON. | Code + real log |
| D-79 | FOTA progress | **No percentage line.** FTP (CycloneTCP): `FTP-OPEN: path=[<path>]`, `FTP-OPEN OK`, a `#exicom:[Read (<n> bytes)... :o)` per block, then `APP-DL: <n> bytes written to app.bin`, then `download Complete:  :  FTP download Complete:  :o)`. BLE: `[BLE-DL] ...` lines, then `CRC Verification Pass - <crc>`. | Code |
| D-80 | FOTA image refused | BLE: `CRC Verification Fail - <crc>` + `Expected CRC - <crc>`. FTP size mismatch: `FTP :  Incomplete_file_deleted  :O)` (CycloneTCP) or `WorldNetworkCommTask:  :  Incomplete_file_deleted` (FC41D). Gun busy: `#exicom:[FOTA: BLE firmware trigger rejected - gun busy (charging)]`. See F3 for what is **not** refused. | Code |
| D-81 | Derating active | **LC / NAND single-phase:** `TRACK_DERATE :  DERATE <old>-><new> A ntc=<t> I_RPH=<a> Rated=<a> track=<t> pred=<t> band=<low>..<high> I_allowed=<a>` and `TRACK_DERATE :  RECOVERY ...` in the same format. Stop: `TRACK_DERATE :  Allowed current below floor for two updates: charging cut-off (latched, restart required)`. **LC / NAND 3-phase and HC:** `TEMP_DERATE :  High temperature sustained: derated to 16A`, `TEMP_DERATE :  Temperature recovered: rated current restored`, `TEMP_DERATE :  High temperature sustained at/below 16A: charging cut-off (latched, restart required)`. | Code |

**D-82, sample log:** we have two real captures.

- `ntc1_asc.txt`: LC, 35.32.9.55, Wi-Fi + OCPP + a charging session.
- `Wifi2_asc.txt`: NAND, 35.39.1.4, boot.

Both are **older than the current code**: some lines differ (for example the RCMU line and the derate line format). We will send them as
a reference. A fresh capture from the release build covering every event in this section is **Bench** (firmware can run it with you).

---

## 8. Firmware update (FOTA)

### D-83: BLE FOTA protocol (Code)

**1. Arm the transfer.** Send one of these 8-byte commands:
- firmware: `10 AC 41 01 00 00 00 00`;
- RMS certificates: client key `10 AC 41 02 …`, client cert `10 AC 41 03 …`, root CA `10 AC 41 04 …`.
- The 0x88 forms `10 AC 88 01 00 00 00 09/0A/0B` do the same for the certificates; they are refused with `FF..` while charging.

The charger goes Unavailable and the LED blinks white.

**2. INIT.** Send `03 20 20`. The charger deletes any old file and replies `00 CC`.

**3. Header.** Send `0B ?? 21 ?? ?? ?? ?? S3 S2 S1 S0 ?? C3 C2 C1 C0`:
- bytes 7–10 = file size (u32, big-endian);
- bytes 12–15 = CRC-32 (big-endian).

The charger replies `00 CC`.

**4. Start marker.** Send one byte `CC`.

**5. Data.** Each chunk is `<len+3> ?? 24 <data…>`; the first byte is the payload length + 3, so up to 248 data bytes per chunk. Each chunk
is ACKed with `00 CC`.

**6. Finish.** Send `03 25 25`. The charger computes the CRC of the stored file:
- match → `24 24 24`, then a reboot (firmware or root CA; client key and client cert wait for the root CA);
- mismatch → `EE EE`, and the file is deleted.

**Optional:** `03 23 23` → reply `00 CC 03 40 40` (keep-alive / status).

**CRC:** standard **CRC-32 (IEEE 802.3 / zlib)**, polynomial `0x04C11DB7`, initial value `0xFFFFFFFF`, reflected input and output,
final XOR `0xFFFFFFFF`. It is computed over the file **padded with 0xFF to a multiple of 4 bytes**.

**Timeouts:**
- no data chunk for **10 s** → abort, reply `EE AA`;
- a **60 s** stall watchdog also aborts and makes the charger Available again.

### D-84: RMS FOTA (MQTT) (Code)

| Item | Value |
|---|---|
| Charger subscribes to | `rms/ser/ac/<system serial>\|<MAC>/#` |
| Server sends to | `rms/ser/ac/<system serial>\|<MAC>/ctrl.req` |
| Payload | `{"sender_id":"<id>","type":5,"param":["ftp://user:pass@host[:port]/path"]}`. `type` **3 or 5** = firmware; **7** = RMS certificates (key → cert → root CA, then reboot); **1** = soft reset; **2** = hard reset |
| Charger replies on | `rms/dev/ac/<system serial>\|<MAC>/ctrl.conf` with `{"timestamp":"<ts>","sender_id":"<id>","result":<n>}`. `result` 0 = accepted |
| Progress | There is no progress message on MQTT. After the reboot, the new version appears in `sysinfo.conf` (published after reconnect) |
| Logs | `MQTT: ctrl.req received from server`, `CTRL: ctrl.req type=<n>  sender=[<id>]`, `CTRL: param[0] = [<url>]` |

A firmware download is refused while a session is running.

### D-85: power loss during FOTA (Code)

There is **no dual bank and no rollback**; the old version is not kept.

| Power lost during | Result |
|---|---|
| **Download** | No `adlcomp.txt` marker is written, so the bootloader ignores the partial `app.bin` and the **old version keeps running**. |
| **Flashing** (in the bootloader) | `app.bin` and `adlcomp.txt` are still on the card, so the bootloader **repeats the flash** on the next boot. The application deletes both files only after it has started. The NAND bootloader also retries 3 times and will not jump into an incomplete image (`CRITICAL: no complete application image ...`). |
| **After the flash completes** | The **new** version boots. |

### D-86: OCPP UpdateFirmware (Code)

- **Only `ftp://user:password@host[:port]/path` is supported.** `http://` and `https://` are not.
- `retrieveDate` is honoured. `retries` and `retryInterval` are parsed.
- The download is ignored while another FTP download is active (`UpdateFirmware :  IGNORED ...`).
- FirmwareStatusNotification sequence: `Downloading` → `Downloaded` → `Installing` → `Installed` → reboot (see F4).
- On a failed download: `DownloadFailed`, then back to normal. `Idle` is used when the server asks for the status and nothing is
  running.

---

## 9. HMI and hardware

### D-87: LED (Code)

- The colour depends on the state and also on the **part number**. "TML" part numbers (`HE518504`, `HE531307`, `HE531554`) have their
  own scheme.
- Blink periods: *slow* = 1 s on / 1 s off; *fast* = 0.5 s on / 0.5 s off; *very slow* = 2 s on / 2 s off.

| State | Standard part numbers | TML part numbers |
|---|---|---|
| Booting | cyan, steady | white, steady |
| AVAILABLE | cyan, slow blink | blue, steady |
| GUN_CONNECTED | green, steady | blue, slow blink |
| PREPARING | yellow, steady | yellow, steady |
| CHARGING | green, slow blink | green, slow blink |
| EV_SUSPENDED | yellow, steady | green, steady |
| EVSE_SUSPENDED | yellow, slow blink | yellow, slow blink |
| FINISHING | white, fast blink | blue, fast blink |
| CHARGER_UNAVAILABLE | cyan, fast blink | yellow, steady |
| FAULT (general) | red, steady | red, steady |
| FAULT: earth open (`EARTH_DETECT`) | red, slow blink | red, slow blink |
| FAULT: N-E high voltage | red, fast blink | red, fast blink |
| FAULT: RCD latched (2nd trip) | red, very slow blink | red, very slow blink |
| Relay weld | red, fast blink | red, fast blink |
| Firmware / certificate download | white, blink every 125 ms | cyan, steady |
| Mains lost (LC/NAND supercap) | all off | all off |

**Bench**: please confirm the colours on one standard and one TML unit. The colour mixing is from code.

### D-88: buzzer (Code)

The buzzer is driven in 500 ms steps:

| Event | Sound |
|---|---|
| Card tap, accepted or sent to the server | one **1 s** tone |
| Card tap when charging is not possible (Available without plug-and-charge, Finishing, Booting, Unavailable, critical fault) | one **4 s** tone |
| Card tap in a charger mode other than public / private | one **0.5 s** beep |
| Emergency stop pressed (Home Pro, TML parts, alarm enabled) | one **5 s** tone |
| Start, stop, other faults | **no sound** |

### D-89: power rails

**Other team**: hardware. Firmware does not measure rails.

### D-90: RFID hold-off (`TAG_HOLD`) (Code)

- About **10 s**: 10 polling cycles of the reader. While held, a second tap is ignored.
- When the hold ends the log shows `RFID :  TAG_HOLD expired -> resuming poll` (real log).
- **Bench**: time it once.

---

## Summary of what we cannot provide

| Item | Why | Owner |
|---|---|---|
| D-10 | Physical measurement | Validation (bench) |
| D-34 (HC) | HC bootloader version not in the trees we have | Firmware, from an HC boot log |
| D-36 | Exact RSR hex per reset type | Validation (bench); firmware can help |
| D-40, D-41 | Spin Free is a different product and codebase | Spin Free firmware owner |
| D-42 (GD32, TM4C) | Not our codebase | GD / Spin Free owners |
| D-43 | Release files and a corrupt test image | Release owner (a corrupt image can be made by editing one byte) |
| D-46, D-49 | Calibration limits and points belong to the calibration tool | Production / calibration tool owner |
| D-52 | Relay auxiliary feedback is not exposed | Hardware / firmware feature request |
| D-74 (failure text) | Module reply for a wrong Wi-Fi password not captured | Validation (bench) |
| D-82 | A fresh full capture on the release build | Firmware + validation together |
| D-89 | Power-rail test points | Hardware |
| GD variant | We have no GD32 port code in these trees | GD firmware owner |
