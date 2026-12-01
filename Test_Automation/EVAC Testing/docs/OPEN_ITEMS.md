# Open items

What is still needed before every test can give a real verdict. The firmware team's answers
(`validation.md`, 2026-11-30) closed most of the firmware questions; see `FIRMWARE_ALIGNMENT.md` for
what changed and for the firmware findings the tests will report.

## Closed by the firmware answers

| # | Item | Now |
|---|---|---|
| O-01 | Temperature limits | Two schemes (D-01…D-05): `cfg.temp_scheme`, `limits.temp_derate_c` (ntc), `cfg.track_t_limit_c` (track) |
| O-02 | OV / UV thresholds | 265 V / 90 V (D-06, D-07) |
| O-03 | DLB fall-back current | 0 A after 10 s (D-08) |
| O-04 | Fault names, alarm line | `Alarm SET Name :  <NAME>`, full table (D-23) |
| O-05 | BLE MAC | read-only, 0xE1 (D-50) |
| O-09 | 0x68 / 0x70 layouts | decoded (D-68, D-69) |
| O-10 | Unclear encodings | all answered (D-54…D-67) |
| O-11 | 0x35 reset rule | resets at each session start (D-54) |
| O-12 | BLE FOTA | wrapped with the Bluetooth module's Qt-free `UpdateSession` (D-83) |
| O-13 | RMS FOTA topic / payload | defaults in `real_rms.py` (D-84) |
| O-14 | Assumed UART lines | replaced by the real lines (D-70…D-81) |
| O-15 | Interface after failover | `NetworkArbiter: active bearer` line (D-31) |
| O-30 | OCPP-12 start while Inoperative | `ChangeAvailability Operative` added before the start |
| O-32 | PWR-08 counter from the last boot | power-cycle first; +2 per session (D-38) |

## Values to fill (profile)

| # | Item | Affects | Close by |
|---|---|---|---|
| O-07 | Per-unit facts still null | NOT RUN with the key named: expected_fw / expected_bl, temp_scheme, track_t_limit_c, fw_good / fw_good_version / fw_good_url / fw_short_url, cal_constants / cal_sanity, factory_defaults, ble_name, Wi-Fi, static IP, RFID UIDs, rails, no-load offset | Release note, a lab FTP server, golden units (FIRMWARE_ALIGNMENT §4) |
| O-16 | Bench captures | RSR hex per reset type, current RCMU line (PROT-05), wrong-password Wi-Fi reply (NET-01), session-log year byte, 0x1C letters | One capture each on a unit; edit `config/uart_patterns.json` / `ble_items.json` |

## Not available on the charger

| # | Item | Affects | Today |
|---|---|---|---|
| O-06 | No BLE command installs the OCPP CA | OCPP-03 NOT RUN | Install CERT.TXT through the FTP path by hand, then run OCPP-03 |
| O-08 | No relay auxiliary feedback | PCB-05 | Manual check with a voltmeter at the gun |
| O-17 | Spin Air GD, Spin Free | All firmware facts | The GD / Spin Free firmware owners |

## Hardware not available yet

| # | Item | Today |
|---|---|---|
| O-20 | In-house EV emulator | `ev` manual driver: the engineer sets states A–E / no diode when prompted |
| O-21 | RCD / leakage injection circuit | `leak` manual driver |
| O-22 | IO board (PE break, aux short, NTC open/short, RCD line, mains switching, house load) | `io` and `mains` manual drivers |
| O-23 | Programmable AC source | PROT-14/15 manual entry (off by default) |
| O-24 | Hipot / insulation / earth-bond / touch-current testers | HV-01…04 manual entry |
| O-25 | Scope timing for trips needs the IO board to mark the fault time on a scope channel | `measure_trip` uses current polling (~0.2 s) on the bench |

Adding a board = implement the manual driver's methods in `evac/drivers/boards.py` and select it in
the profile; no test changes.

## Not verified on hardware

Every real driver has been written against the firmware answers and the reused Rootline modules, but
has **not been run on the bench**: `real_uart`, `real_ble` (now with the firmware encodings and BLE
FOTA), `real_meter`, `real_load`, `real_scope`, `real_prog`, `real_rms`, and the CSMS against a real
charger. The parts most likely to need adjustment:

- the Keysight SCPI and trigger set-up;
- the 0x64 / 0xD6 chunked writes;
- the 0x68 / 0x70 record notifications;
- the BLE MTU (the update needs 254);
- the STM32_Programmer_CLI output parsing.

## Dry-run flakiness (simulation only)

| # | Item |
|---|---|
| O-40 | At high virtual speed a few timing-sensitive results can be intermittent (Windows thread scheduling at 30–1000× virtual speed). Lower `sim.time_scale` / `time_scale_by_group` for a slower, steadier dry run. |

## Catalogue items still to review

| # | Test | Problem | Suggested change |
|---|---|---|---|
| O-31 | PWR-01, PCB-07 | Capture the Wi-Fi/BLE module firmware / `+QWLMAC` unconditionally; Spin Free has no such module | `requires: [wifi]` on those captures |
| O-33 | PROT-10 | Depends on PROT-09's heating; it now starts its own session (pre) | — |
| O-34 | CHG-01/02, MTR-04, OCPP-05 and others | Default 120 s timeout shorter than their own steps | Runner raises it automatically (A-13) |
| O-35 | HMI-01 `valid_started` | No EV is plugged in, so "started" means "card accepted" (`RFID :  Auth OK`) | Clarify |
