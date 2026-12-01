# Firmware alignment (validation.md, 2026-11-30)

The firmware team answered `DEVELOPER.md` in `validation.md`. Their answers come from the LC, NAND, LC-SD and HC
source trees. This page records what EVAC Testing changed because of those answers, and what is still open.

- **Spin Air GD and Spin Free are not covered.** The firmware team does not have that code.
- **Item numbers.** D-xx and F-x refer to `validation.md`. O-xx refers to `OPEN_ITEMS.md`.

## 1. Guesses that were wrong, now corrected

| Area | What EVAC assumed | What the firmware does | Changed in |
|---|---|---|---|
| Alarm lines | `ALARM : <NAME>`, `ALARM CLEAR : <NAME>` | `Alarm SET Name :  <NAME>`, `Alarm CLEAR Name :  <NAME>` | `config/uart_patterns.json` |
| RCD alarm name | `EARTH_LEAKAGE` | `EARTH_LEAKGE` on the UART (sic); bit 5 of 0x39 | profiles, sim |
| Idle state | `IDLE` | `AVAILABLE` (0x67 = 1); 12 gun states | profiles, `ble_items.py` |
| CP state codes (0x1C) | command sheet: 11 = A1, 21 = B1 … | D3 = 0..11 (A1, B1, C1, A2, B2, C2, D1, D2, F, E, self-test, none) | `ble_items.py` |
| BLE start / stop | 0x3A START_STOP (toggle) | 0x3A does nothing. 0x3C sub 01, D0 = 01 start / 10 stop, plus the 3-byte BLE password | `real_ble.py`, session steps |
| Current limit | 0x4F | 0x86, float A (0x4F configures the overcurrent level) | `ble_items.json` |
| MAC | writable | Read-only: 0xE1 returns `<serial>\|<MAC>` | PRG-03 / PRG-05 |
| OCPP server address | IPv4 as 4 bytes | ASCII string, 32 chunks of 4 bytes; hostname allowed; `wss://` prefix selects TLS | `ble.set_ocpp_url` |
| AuthorizationKey (0xD6) | literal password | 32–40 hex characters, sent as bytes in Basic auth (64-byte store, 16 chunks) | profile `ocpp_pw`, CSMS check |
| Session energy (0x35) | counter, end − start | u32 in units of 10 Wh, reset at each session start | MTR-04, session tracker |
| Lifetime energy | 0x01 | 0x65, u32 in units of 10 Wh (0x01 is the meter IC's float Wh) | `ble_items.json` |
| Calibration | float gains, R phase only | signed int32 in the meter IC; L1/L2/L3 voltage, current and power gains (9 codes) | `ble_items.json` |
| Session / alarm logs (0x68 / 0x70) | undocumented → ERROR | 26-byte and 20-byte records, decoded | `ble_items.py`, `real_ble.py` |
| Factory reset (0x53) | data 1 | 3 = settings reset that keeps the identity (2 = full reset, never used) | `ble_items.json` |
| Relay test (0x80) | 1 / 0 | 1 on / 0 off / **9 back to normal**, always sent afterwards | PCB-05 |
| Session end on the UART | `SESSION END : energy= reason=` | only `Billing the Session`; energy comes from BLE and the reason from OCPP | MTR-06, session tracker |
| RFID UID on the UART | `RFID :  UID = <hex>` | never printed: BLE 0x5F; `Auth OK` / `REJECTED` lines | HMI-01 |
| Wi-Fi / Ethernet / 4G / OCPP lines | `WiFi : Connected` and similar | `+QSTASTAT:GOT_IP`, `ETH IP confirmed:`, `+CREG: x,1/5` / `PPP UP`, `WebSocket: Connected to server` / `HANDSHAKE_RECIEVED` | `uart_patterns.json` |
| Interface in use | not visible | `NetworkArbiter: active bearer <old> -> <new>` | NET-04 |
| FOTA progress | `FOTA : <n>%` | no percentage line; `CRC Verification Pass/Fail`, `Incomplete_file_deleted` | patterns, sim |
| BLE FOTA | not wrapped (NOT RUN) | uses the Bluetooth module's Qt-free `UpdateSession` | `real_ble.py` |
| Firmware file version | in the file name | compiled in: `cfg.fw_good_version` | PRG-02, NET-06, OCPP-22 |
| OCPP UpdateFirmware | http:// URL served by the mock CSMS | FTP only: `cfg.fw_good_url` / `fw_short_url` | OCPP-22, NET-07 |
| RMS FOTA | topic / payload unknown | `rms/ser/ac/<serial>\|<MAC>/ctrl.req`, `{"type":5,"param":["ftp://…"]}` | `real_rms.py` defaults |
| Reset cause | hex value | match the words (`POWERON`, `SOFTWARE`) | PWR-04 |
| Boot lines | fixed count | the count varies; required lines are matched by pattern | PWR-02 |
| Relay counter | +1 per session | +2 per session (close + open) | PWR-08 |
| BootNotification firmwareVersion | `a.b.c.d` | `B:<module>_M:<a.b.c.d>_EM1:…_EM2:…` | OCPP-01 |
| DLB meter loss | fall back to 6 A | 0 A (pause) after 10 s | limit `dlb_safe_current_a` = 0 |
| OV / UV | null | > 265 V trips, < 255 V recovers / < 90 V trips, > 100 V recovers | limits |
| Overcurrent trip time | 5 s (our proposal) | 3 s hold, then the relays open 3 s later | limit `oc_trip_max_s` = 6.5 |
| Temperature | one fixed derate / stop / hysteresis | two schemes (see PROT-09 / PROT-10 below) | new judge `derate_ok` |
| Behaviour words | state D `stopped`, phase loss `stopped`, power restore unknown | D → `charging`, phase loss → `resumed`, power restore → `resumed`, RCD → `resumed` then `stopped` (LC) / `stopped` (HC) | profiles |
| LEDs, buzzer | invented placeholder tables | D-87 / D-88 (standard part numbers) | profiles |

## 2. Tests that changed

| Test | Change | Why |
|---|---|---|
| PWR-02 | Required lines matched by pattern instead of a count. The F9 line counts as a failure. | D-35, F9 |
| PWR-04 | Judges the reset-cause words | D-36 |
| PWR-08 | Power-cycle before the first read; expects +2 per session | D-38 |
| PRG-02 | Expects `cfg.expected_fw` (not a version from the file name) | D-44 |
| PRG-03 / PRG-05 | Writes the serial number; reads the MAC (read-only) | D-50 |
| PRG-06 | Also checks that the MAC is kept; the reset is value 3 | D-47 / D-48 |
| PRG-07 | Counts EEPROM writes while idle over 10 min (≤ 50) | D-37 |
| CP-04 | Charges first, then state D | D-25 |
| CP-11 / CP-12 | CP-12 authorises first (PWM must oscillate); both restart the charger at cleanup | D-11, D-12 |
| PROT-01…05, 07, 08, 12, 13, PCB-06, OCPP-06 | Cleanup restarts the charger (the alarm stays until restart) | D-23 |
| PROT-06 | Self-contained: 1st trip → `resumed` after 2 min, 2nd trip → `stopped` | D-26 |
| PROT-07 | Restarts between set-points (OUTPUT_CURRENT_HIGH latches) | D-09 |
| PROT-09 | `temp.track` plus `derate_ok(cfg.temp_scheme)`, covering both schemes | D-01…D-05 |
| PROT-10 | Now a latched cut-off: TEMPERATURE_HIGH, still stopped after cooling (no recovery) | D-02 |
| PROT-11 | Expects the 16 A fail-safe after 2 min (no NTC alarm exists) | D-15 |
| PROT-12 | Weld is checked about 3 s after the relays open (start → short aux → stop) | D-16 |
| PROT-16 | Opens L2 → paused; closes L2 → `resumed` | D-20, D-27 |
| PROT-17 | Checks the EPO enable bit (F2), enables it, and expects no restart by itself | D-28, F2 |
| MTR-04 / MTR-06 | 0x35 read after the stop; BLE compared against OCPP (no UART energy) | D-54, D-73 |
| CHG-08 | Expects 0 A after 10 s | D-08 |
| HMI-01 / HMI-02 | UID from BLE 0x5F; `Auth OK` / `REJECTED` lines; 15 s window | D-72, D-90 |
| PCB-04 | NTC from BLE 0x47 | TRACK_TEMP is printed on single-phase units only |
| PCB-05 | Relay test is now manual (voltmeter at the gun); always ends with `relay_normal` | D-52, D-62 |
| OCPP-01 | firmwareVersion contains `expected_fw` | D-33 |
| OCPP-12 | Sends `ChangeAvailability Operative` before the start (O-30) | the test could never pass as written |
| OCPP-16 | messageId `CC_CONFIG` for the known vendor | D-29 |
| OCPP-22 / NET-07 | FTP URLs. The refusal check uses a truncated image, because a same-size corrupt image would be flashed (F3). | D-84, D-86 |
| NET-04 | Bearer read from the NetworkArbiter line | D-31 |
| NET-06 | Refusal check uses a wrong header CRC. After a link drop, a fresh update must complete. | D-83 |

The simulator now behaves like the documented firmware: lines, names, latching, schemes, RCD filter, overcurrent rule, EPO
default, DataTransfer. A dry run therefore shows the FAILs listed in section 3.

## 3. Findings for the firmware team (the tests will FAIL on hardware)

These are not tool errors. Each one is the documented behaviour checked against the standard or against
what the product should do.

| # | Test | Finding | Basis |
|---|---|---|---|
| 1 | PROT-17 | The EPO alarm is disabled by default (bit 14 = 0), so pressing EPO does nothing on a unit from the factory. | F2 |
| 2 | PROT-17 | Once enabled, EPO is a Critical alarm, and Critical alarms open the relays 3 s later. That is far above the 100 ms limit. *Inferred from the D-23 class description: please confirm for EPO.* | D-23, D-28 |
| 3 | PROT-08 | A 16 A set-point trips at 17 A. The limit is 16 × 1.1 = 17.6 A, compared in whole amps on L1. IEC 61851-1 allows the EV +2 A up to 20 A. | D-09 |
| 4 | PROT-02, PROT-03 | The RCMU feedback is filtered for 400 ms (or 2000 ms by card date) before the relays open. That exceeds 0.3 s at 60 mA DC (IEC 62955) and 300 ms at 30 mA AC (IEC 61008). | D-26 |
| 5 | PROT-11 | On three-phase LC/NAND and HC there is no NTC check: an open NTC reads cold and is never detected. | D-15 |
| 6 | OCPP-16 | An unknown vendorId gets `Rejected`. OCPP 1.6 requires `UnknownVendorId`. | D-29 |
| 7 | PROT-15 (with an AC source and per-phase ramp) | The L3 under-voltage check `V_B > V_Lo && V_B < V_Lo` can never be true. | F1 |
| 8 | OCPP-22 / NET-07 (not run) | An FTP, OCPP or RMS image is only size-checked, and the bootloaders do not check CRC or signature, so a corrupt image is flashed. EVAC does not send one because it would brick the unit. | F3 |
| 9 | PWR-08 | The relay count is saved lazily, so a power cut right after a session can lose increments. | F8 |
| 10 | PWR-02 | NAND build: when the alarm-log file fails to open, the line says `... Initialization Successful`. EVAC treats that line as a failure. | F9 |
| 11 | CP-04 (off by default) | State D is handled like C, with no ventilation check. IEC 61851-1 lets an EVSE that has no ventilation refuse state D. The test passes with `state_d_behaviour = charging`; review the requirement. | D-25 |
| 12 | OCPP-22 | `Installed` is sent before the reboot and `InstallationFailed` is never sent. This is informational; the test accepts it. | F4 |

Dry run on SPIN_AIR_LC, which simulates the documented firmware: findings 1–6 appear as FAILs. Every other test passes.

## 4. Still open: to fill on the bench or by another team

| Item | Where | Owner |
|---|---|---|
| `expected_fw`, `expected_bl` per release (the last digit changes with each build) | profile | release note |
| `temp_scheme` per unit (`track` = LC/NAND single-phase, `ntc` = three-phase / HC); `limits.temp_derate_c` (70 LC/NAND, 80 HC); `track_t_limit_c` (95, or 102 for control cards dated before Feb 2026) | profile | validation |
| `fw_good`, `fw_good_version`, `fw_good_url`, `fw_short_url` (a lab FTP server) | profile | release owner / validation |
| `cal_constants`, `cal_sanity` (read 3 good units); `factory_defaults` (a golden unit after a value-3 reset) | profile | validation / production |
| `ble_name` = serial characters 4–15 + `_` + last 4 hex characters of the BLE MAC | profile | validation |
| Exact RSR hex per reset type; the RCMU line in the current code; the module's wrong-password Wi-Fi reply; the session-log year byte (26 or 126); the 0x1C letters | bench capture | validation |
| HC bootloader version | HC boot log | firmware |
| Power rails (PCB-01), no-load offset (PCB-08) | hardware team / bench | hardware |
| OCPP CA for security profile 2 (OCPP-03): CERT.TXT over FTP, no BLE command | manual step | validation |
| Relay auxiliary feedback | not available (feature request) | hardware / firmware |
| Spin Air GD, Spin Free 13/16/32 A | everything above | the GD and Spin Free owners |

## 5. Points to confirm with the firmware team

- **DataTransfer data (D-29 / D-2):** the example `10AC39000000000000` has 18 hex characters, but the text says 16 (an 8-byte frame). EVAC sends `10AC390000000000`.
- **BLE FOTA (D-83):** the answer describes a one-byte `CC` start marker. EVAC reuses the Bluetooth module's update session, which follows the earlier `BLE_OTA_Protocol.md` from the same team: SYNC `03 23 23`, then START `CC 00 00 00 00 00 00 00`, before and after the data. The image CRC is computed the same way in both: CRC-32 over the image padded with `FF` to a multiple of 4.
- **Wi-Fi status (D-53):** 0x73 cannot tell GSM from Ethernet, so NET-04 uses the UART arbiter line. The FC41D Wi-Fi module is not part of the arbiter.
