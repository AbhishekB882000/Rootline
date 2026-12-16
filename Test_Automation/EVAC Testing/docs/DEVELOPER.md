# EVAC Testing: information needed from the firmware team

**To:** EVAC charger firmware developers
**From:** Validation
**Date:** 2026-11-30

## Why we are asking

EVAC Testing runs the R&D validation suite for the charger: 120 tests across Spin Air (HC, LC, NAND,
GD) and Spin Free (13 A, 16 A, 32 A). To decide PASS or FAIL, it needs to know what the firmware is
*supposed* to do. Today some of that is missing, so:

- tests that need a missing value are reported **NOT RUN**;
- tests that rely on a guessed log line or command encoding may give a **false FAIL or ERROR** on a
  correct charger.

The test tool never makes these values up. Each answer below turns one or more tests into a real
verdict. The test IDs are listed so you can see what each answer unlocks.

## How to answer

- Fill in the **Your answer** column, or reply on the same item number (D-01, D-02 and so on).
- If the answer differs by variant or firmware build, give each one, for example
  "LC/NAND: 70 °C, GD: 75 °C".
- For log lines, **paste the exact text the firmware prints**, copied from a real UART log. Spacing
  and capitals matter, because the tool matches the text exactly.
- For BLE commands, give the command code, read/write access, data length, byte order, scaling and
  units, plus one example frame if you can.
- "Not supported" or "planned for version x" is a useful answer: we can then mark the test as not
  applicable instead of leaving it open.

---

## 1. Firmware limits (thresholds the tests judge against)

| # | Value | Unit | Used by | Your answer |
|---|---|---|---|---|
| D-01 | Temperature where **derating** starts | °C | PROT-09 | |
| D-02 | Temperature where charging **stops** | °C | PROT-10 | |
| D-03 | **Hysteresis**: how far it must cool before charging resumes | °C | PROT-10 | |
| D-04 | Derating curve: the current allowed at each temperature, or the rule used | A vs °C | PROT-09, CHG-06 | |
| D-05 | Minimum current the charger still allows while hot, during a long run at full load | A | CHG-06 | |
| D-06 | **Over-voltage** trip threshold, plus its delay and recovery level | V, s | PROT-14 | |
| D-07 | **Under-voltage** trip threshold, plus its delay and recovery level | V, s | PROT-15 | |
| D-08 | **DLB safe current**: what the charger falls back to when the DLB meter is lost | A | CHG-08 | |
| D-09 | Overcurrent trip rule (trip level above the setpoint, and trip time) if it differs from IEC 61851-1 (+2 A up to 20 A, +10 % above 20 A) | A, s | PROT-07, PROT-08 | |
| D-10 | Metering current reading at no load (maximum offset) | A | PCB-08 | |

## 2. Fault and alarm codes

The tests start a fault and then check that the charger raises the **right** alarm. We need the
alarm name the firmware uses for each fault, both in the UART log and in BLE 0x39 (ALARMS).

| # | Fault | Used by | Alarm name/code (UART) | BLE 0x39 bit/value |
|---|---|---|---|---|
| D-11 | CP fault, state E (CP shorted to PE) | CP-11 | | |
| D-12 | Missing EV diode | CP-12 | | |
| D-13 | RCD trip (6 mA DC / 30 mA AC) | PROT-01, PROT-02, PROT-03, PCB-06 | | |
| D-14 | RCD self-test failed at power-on | PROT-05 | | |
| D-15 | NTC open / NTC short | PROT-11 | | |
| D-16 | Relay weld | PROT-12 | | |
| D-17 | Earth fault / no earth | PROT-13 | | |
| D-18 | Over-temperature (derate and stop, if they are separate alarms) | PROT-09, PROT-10 | | |
| D-19 | Over-voltage / under-voltage | PROT-14, PROT-15 | | |
| D-20 | Phase loss | PROT-16 | | |
| D-21 | Emergency stop (EPO) | PROT-17 | | |
| D-22 | Overcurrent | PROT-07 | | |

**D-23. The complete fault code list.** Please send the firmware's full alarm/fault table: name,
code, BLE 0x39 bit, whether it latches, and how it clears.

## 3. Expected behaviour after an event

The tests compare what the charger does with what the firmware is designed to do. Please choose one
of the listed words, or describe the behaviour if none fits.

| # | Event | Choices | Used by | Your answer |
|---|---|---|---|---|
| D-24 | Mains lost during charging, then restored | `resumed` (charging restarts on its own) / `stopped` | PWR-07 | |
| D-25 | EV requests ventilation (CP state D) | `charging` / `stopped` | CP-04 | |
| D-26 | After an RCD trip, once the leakage is removed | `continued` / `resumed` (auto-reclose; give the delay and retry count) / `stopped` (needs replug or reset) | PROT-06 | |
| D-27 | Phase loss on a 3-phase charge | `continued` (on the remaining phases) / `resumed` / `stopped` | PROT-16 | |
| D-28 | EPO pressed, then released | `stopped` (latched until reset; say how to reset) / `resumed` | PROT-17 | |
| D-29 | OCPP DataTransfer with our vendor ID: the expected status | `Accepted` / `Rejected` / `UnknownMessageId` | OCPP-16 | |
| D-30 | Vendor ID the firmware accepts in DataTransfer | text | OCPP-16 | |
| D-31 | Network interface priority order (for example Ethernet > Wi-Fi > 4G) | list per variant | NET-04 | |
| D-32 | Charger state name shown when idle (we assume `IDLE`) | text | PWR-05, CP-10 | |

## 4. Boot and identity facts (per variant and firmware build)

| # | Value | Used by | Your answer |
|---|---|---|---|
| D-33 | Application firmware version for this release (as printed in `CURRENT SOFTWARE VERSION:`) | PWR-01, OCPP-01 | |
| D-34 | Bootloader version (as printed in `Starting Bootloader Ver:`) | PWR-01 | |
| D-35 | Number of `Module Initialization` / `NAND File Initialization` lines a healthy boot prints | PWR-02 | |
| D-36 | `reset cause RSR=` value after a normal power-on (and after a soft reset, watchdog and brown-out, if you have them) | PWR-04 | |
| D-37 | How much `EEPROM_WRITE_COUNT` should increase per boot / per session / per setting change | PRG-07 | |
| D-38 | Does `Relay Switching Count` (and BLE 0xCD) increase by 1 per session or by 1 per relay operation? When is it saved? | PWR-08 | |
| D-39 | BLE advertising name format (for example `<model>_<last 4 of MAC>`) | BLE-01 | |
| D-40 | Spin Free 13/16/32 A firmware version strings | PWR-01 | |
| D-41 | Spin Free has no Wi-Fi/BLE module: confirm the boot log has no `WiFi/BLE Module Firmware Version` and no `+QWLMAC` lines | PWR-01, PCB-07 | |

## 5. Programming, calibration and factory reset

| # | Value | Used by | Your answer |
|---|---|---|---|
| D-42 | Flash start address of the **application** for each MCU (bootloader assumed at `0x08000000`; please confirm for STM32H7, GD32 and TM4C) | PRG-01 | |
| D-43 | Release image files: bootloader and application file names for each variant. Please also supply one **intentionally corrupt** image (bad CRC or signature) that the firmware must refuse | PRG-01, PRG-02, NET-06, NET-07, OCPP-22 | |
| D-44 | Where the version is stored in the image, if it is not in the file name as `a.b.c.d` | NET-06, OCPP-22 | |
| D-45 | Calibration constants: which codes make up a full calibration set (we know R-phase 0x04 / 0x12 / 0xB6; how are **Y and B** gains read and written?), plus format, scaling and a typical value | PRG-04, PRG-05, MTR-05 | |
| D-46 | Valid range of each calibration gain (a sanity band) | PRG-04 | |
| D-47 | Factory reset (0x53): which data value 1–5 means "factory reset", and what each other value does | PRG-06 | |
| D-48 | Factory default values of the user settings (we assume 0x1D, 0x34, 0xAD, 0xC2 and 0xBD; please correct the list) and what a reset must **keep** (serial number, MAC, calibration) | PRG-06 | |
| D-49 | Calibration points the firmware expects for the calibration routine (we use 6, 16 and 32 A) | MTR-05 | |

## 6. BLE commands: missing or unclear

### 6a. Commands we could not find

| # | Need | Used by | Your answer |
|---|---|---|---|
| D-50 | **Write/read the MAC address** over BLE (or confirm the MAC is read-only and comes from `+QWLMAC`) | PRG-03, PRG-05 | |
| D-51 | **Install an OCPP CA certificate** for security profile 2 (or document how 0x88 certificate download works) | OCPP-03 | |
| D-52 | **Relay auxiliary-contact feedback** (the relay's actual state, not the command) | PCB-05 | |
| D-53 | **Active network interface** in use (Wi-Fi / Ethernet / 4G), over BLE or as a UART line | NET-04 | |

### 6b. Encodings to confirm

For each: data type, length, byte order, scaling and units, read/write access, plus one example.

| # | Code | Item | What is unclear | Your answer |
|---|---|---|---|---|
| D-54 | 0x35 | SESSION_KWH | Encoding; does it reset at each session start or keep counting? | |
| D-55 | 0x01 | TOTAL KWH | Encoding | |
| D-56 | 0x0A / 0x0B / 0x0C | Voltage R / Y / B | Access for 0x0B and 0x0C is undefined in the sheet | |
| D-57 | 0x14 / 0xA7 / 0xA9 | Current R / Y / B | Access for 0xA7 and 0xA9 is undefined | |
| D-58 | 0x84 | Power | Apparent or active power? Is there an active-power command? | |
| D-59 | 0x1C | CP state | Access undefined; value meanings (A–F) | |
| D-60 | 0xCD | Relay count | Encoding | |
| D-61 | 0x3A | START_STOP | Is it a toggle, or does the data byte select start/stop? | |
| D-62 | 0x80 | Relay port test | Meaning of the data byte (we assume 1 = on, 0 = off) | |
| D-63 | 0x99 | DLB max grid current | Encoding and units | |
| D-64 | 0x64 / 0x5E / 0x60 | OCPP server IP / port / path | IPv4 as 4 bytes? Port as u16? Can a hostname be set? How is `wss://` chosen? | Bench 2026-12-16 (firmware 35.32.9.77): a hostname with `wss://` works, port is u16. The path (0x60) is stored and read back (up to 128 characters, `/` allowed) but **not used**: the charger always dials `/ocpp/<charge point ID>`, also after a reboot. |
| D-65 | 0xD6 | AUTHORIZATION KEY | Is this the OCPP Basic-auth password (security profile 1)? Maximum length? | |
| D-66 | 0x73 | OCPP status | Value meanings | |
| D-67 | 0xC3 / 0xC4 | IP mode / IP address | We assume 0 = DHCP, 1 = static; IP format | |

### 6c. Long replies

| # | Code | What we need | Used by | Your answer |
|---|---|---|---|---|
| D-68 | 0x68 GET_SESSION_LOGS | Record layout: fields, sizes, order, timestamp format, stop-reason codes, how many records and which comes first | PWR-07, CHG-09 | |
| D-69 | 0x70 GET_Alarm_LOGS | Record layout: alarm code, set/clear time, how many records | PROT-18 | |

## 7. UART log lines to confirm

These lines are matched in the UART log, but we have not seen them in a real log yet. Please paste
the **exact** line the firmware prints for each event, or say that it doesn't print one.

| # | Event | What we currently expect | Used by | Exact firmware line |
|---|---|---|---|---|
| D-70 | Alarm raised | `ALARM : <NAME>` | all PROT tests, CP-11, CP-12 | |
| D-71 | Alarm cleared | `ALARM CLEAR : <NAME>` | PROT-06, PROT-10 | |
| D-72 | RFID card read | `RFID :  UID = <hex>` | HMI-01 | |
| D-73 | Session end | `SESSION END : energy=<kWh> kWh reason=<r>` | CHG-01, CHG-05, PWR-07 | |
| D-74 | Wi-Fi connected / failed / wrong password | `WiFi : Connected` / `WiFi : Connect failed` | NET-01 | |
| D-75 | Ethernet got IP | `ETH : IP = <ip>` | NET-02 | |
| D-76 | 4G registered | `LTE : Registered` or `+CREG: x,1/5` | NET-03 | |
| D-77 | SIM ICCID | `+QCCID: <n>` | NET-03, PCB-07 | |
| D-78 | OCPP connected to server | `OCPP : Connected` | OCPP-01, OCPP-21 | |
| D-79 | FOTA progress | `FOTA : <n>%` | NET-06, NET-08 | |
| D-80 | FOTA image refused (bad CRC or signature) | (none known) | NET-06, NET-07, OCPP-22 | |
| D-81 | Derating active / current reduced to x A | (none known) | PROT-09 | |

**D-82. A sample UART log** from one charger that shows each of the events above would close this
whole section at once.

## 8. Firmware update (FOTA)

| # | Need | Used by | Your answer |
|---|---|---|---|
| D-83 | **BLE FOTA protocol**: command codes, block size, CRC/acknowledge rules and the end-of-transfer step (today it exists only inside the Qt Bluetooth app) | NET-06, NET-08 | |
| D-84 | **RMS FOTA**: MQTT topic and payload that start an update, and the status messages sent back | NET-07 | |
| D-85 | Power loss during FOTA: is a dual bank / rollback expected? Which version should boot afterwards? | NET-08 | |
| D-86 | OCPP UpdateFirmware: supported URL schemes (http/https/ftp), and the FirmwareStatusNotification sequence | OCPP-22 | |

## 9. HMI and hardware facts

| # | Value | Used by | Your answer |
|---|---|---|---|
| D-87 | LED colour/pattern for each state: idle, EV connected, charging, fault (plus any others) | HMI-03 | |
| D-88 | Buzzer pattern for each event: card tap, fault, start, stop | HMI-04 | |
| D-89 | Power rails to measure on the PCB (name, test point, nominal voltage) | PCB-01 | |
| D-90 | RFID hold-off time after a card tap (`TAG_HOLD`) | HMI-02 | |

---

## What validation fills in (no action needed)

These are bench values that we set ourselves: the charger serial number, the Wi-Fi SSID and
password, the static IP, the RFID card UIDs, the OCPP test password and ID tag, the DLB house-load
steps, and all IEC tolerances.

## What happens with your answers

Each answer goes into the test profile or the tool's configuration files. No test code changes. The
matching tests then move from NOT RUN, or a guessed check, to a real PASS or FAIL. Items still open
are tracked in `docs/OPEN_ITEMS.md`.
