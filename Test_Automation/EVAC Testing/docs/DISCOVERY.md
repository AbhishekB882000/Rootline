# EVAC Testing – Discovery report (Step 0)

Date: 2026-11-29. Read-only exploration of Rootline and `Test_Automation`; nothing outside
`Test_Automation\EVAC Testing` was changed. `docs\EVAC_Test_Spec.md` was **not present**, so the
catalogue's structure and comments were used as the specification (see ASSUMPTIONS.md, A-01).

## 1. How a test module is registered in Rootline

| Item | How it works today |
|---|---|
| Portal | React + Vite (`src/`). "Test Automation" is the page `src/features/automation/AutomationPage.tsx`. |
| Menu entry / card | One entry in the `builtInTools` list in `src/data/seed.ts` (`id`, `name`, `category: 'test_automation'`, `purpose`, `usage`, `integration: 'integrated'`, `location: 'Test_Automation\\<Tool>'`, `launcher: '<Tool>.bat'`). `db.ts ensureBuiltIns()` adds new entries to every browser. |
| Launch | Launch button → `toolsService.launch()` → `POST /api/tools/launch` (Vite plugin `server/toolLauncher.ts`) → starts the `.bat` inside the project folder. Works when the portal runs locally (Rootline.bat). |
| Backend framework | No shared Python backend: each tool is its own process. Flask on 127.0.0.1 is used by OCPP CSMS (5100), DLB (5000) and RMS (5200); PySide6 by Bluetooth / Calibration / Serial / Oscilloscope; pywebview by Energy Meter / Load_Sim. |
| Live logs to the UI | Flask tools push events to the browser (RMS: a `Hub` of per-client queues + WebSocket; DLB/OCPP: polling / SSE). Qt tools use signals. |
| Packaging | `Package.bat` (robocopy) excludes `.venv`, logs, reports and per-PC settings. |

**EVAC Testing follows the Flask pattern**: `EVAC_Testing.bat` (venv bootstrap copied from
Calibration.bat) → `evac_app.py` → Flask on `127.0.0.1:5300`, live data over Server-Sent Events.
The card and Package.bat lines are in `ROOTLINE_INTEGRATION.md` (not applied).

## 2. Shared utilities found, and what is reused

| Utility | Where | Reused? |
|---|---|---|
| BLE command list (231 commands) + frame codec | `Bluetooth/ble_ate/command_function/registry.py`, `codec.py` (pure Python) | **Yes**: item map, value encode/decode, ranges, rejection test, BLE-02/03/04 generation |
| GATT UUIDs | `Bluetooth/ble_ate/config.py` (`SET_GATT_TX_CHAR`, `SET_GATT_RX_CHAR`) | **Yes** |
| BLE link (`BleController`) and BLE OTA | `Bluetooth/ble_ate/ble_controller.py` – a Qt `QObject` | **No**: Qt object; EVAC runs bleak directly with the same UUIDs/framing. BLE FOTA not wrapped (OPEN_ITEMS O-12) |
| CAN load control | `Load_Sim/smr_can.py` `SMRBus` | **Yes** (real load driver) |
| RMS MQTT session | `RMS/mqtt_session.py` `MqttSession`, `Hub` | **Yes** (real RMS driver) |
| Modbus RTU + serial transport + meter map | `Energy Meter/energy_meter/communication/modbus_rtu.py` (`transact`), `transport.py` (`SerialTransport`), `config/manufacturers/selec/EM4M-3P-C-100A.json` | **Yes** (real reference-meter driver) |
| Keysight SCPI, CP analysis | `Oscilloscope/` | Patterns only (EVAC needs only :MEASure values; the Oscilloscope app is Qt) |
| Logging | rotating file in `logs/` | Same pattern (`logs/evac.log`) |
| Atomic JSON writes, reportlab PDFs, unittest | all tools | Same patterns |
| Database | none (files only; portal data is in the browser) | Files: `Results/...` |

Imports from sibling folders are read-only and guarded (`evac/paths.add_sibling`, as Calibration
does): a missing folder makes that driver unavailable, never a crash.

## 3. BLE command list → tests

The registry has 231 commands (RW 114, UNDEFINED 69, RO 35, WO_ACTION 11, WO 2).

**Generated tests** (`config/ble_generation.json`):

| Template | Rows | Rule |
|---|---|---|
| BLE-02 every read command | 118 | access RO/RW, `ui_state: active`, GET capable |
| BLE-03 every write command | 23 | access RW, numeric SET input (float32/uint32/uint8_d7), excluding 0x32 BLE password, 0x49 unlatch alarms, 0x50 enable alarm, 0x52 version, 0xD5 RCMU override, 0x8A bootloader version |
| BLE-04 invalid input | 23 | same commands as BLE-03 |

BLE-03 commands: 0x04 0x10 0x12 0x17 0x1D 0x34 0x45 0x46 0x4F 0x56 0x86 0x91 0x94(D3 0x00) 0x94(D3 0x02)
0x95(D3 0x00/0x02/0x04) 0xAD 0xBD 0xD8 0xE0 0xE3 0xE4.

**Logical items used by named tests** (`config/ble_items.json`):

| Item | Code(s) | Tests |
|---|---|---|
| serial_no | 0x4B SYSTEM_SERIAL_NUMBER | PRG-03, PRG-05, PRG-06, PWR-06 (snapshot) |
| mac | **none** | PRG-03, PRG-05 → NOT RUN on hardware (O-05) |
| calibration | 0x04 / 0x12 / 0xB6 (R gains) | PRG-04, PRG-05, PRG-06, MTR-05 |
| user_config | 0x1D 0x34 0xAD 0xC2 0xBD | PRG-06 |
| factory_reset | 0x53 RESTORE/RESET (data 1, unverified) | PRG-06 |
| set_current | 0x4F CHANGE_RATED_CURRENT_DYNAMIC | CP-06, PROT-07, CHG-03, every session start |
| start_stop | 0x3A | session start/stop (BLE method) |
| live_voltage / live_current / live_power | 0x0A/0x0B/0x0C, 0x14/0xA7/0xA9, 0x84 | MTR-01/02/03, BLE-06, PCB-08 |
| session_energy | 0x35 SESSION_KWH (encoding not stated) | MTR-04, MTR-06, CHG-09 |
| session_log_last / alarm_log_last_n | 0x68 / 0x70 (long reply, layout undocumented) | PWR-07, CHG-09 / PROT-18 |
| duty, cp_state, charger_state, ntc, alarms | 0x3E, 0x1C, 0x67, 0x47, 0x39 | live values, monitors |
| fw_version / bl_version | 0x52 / 0x8A | NET-06, OCPP-22 |
| dlb_sanctioned | 0x99 | CHG-07 |
| rms_enable / rms_online | 0xE0 / 0xDF | NET-05 |
| relay_on / relay_off / relay_feedback | 0x80 / – | PCB-05 (feedback has no command) |
| ocpp_server_ip / ocpp_port / ocpp_path | 0x64 / 0x5E / 0x60 | OCPP-01…24 (ble.set_ocpp_url) |
| ocpp_auth_key | 0xD6 AUTHORIZATION KEY | OCPP-02 |
| ocpp_ca | **none** | OCPP-03 → NOT RUN on hardware (O-06) |
| wifi_ssid / wifi_password | 0x63 / 0x61 | NET-01 |
| ip_mode / ip_addr | 0xC3 / 0xC4 | NET-02 |
| FOTA | 0x41 BLE OTA (protocol in Qt controller) | NET-06, NET-08 (O-12) |

## 4. How Load_Sim and RMS are called

**Load_Sim** (`Load_Sim/smr_can.py`, imported by `evac/drivers/real_load.py`):
`SMRBus(name)` → `.open("ixxat", channel, addr)` → `.set_mode(smr_can.MODE_INVERTER)` →
`.set_current(amps)` → `.power(True)`; safety stop `.off_now()`; state `.snapshot()`; `.close()`.
"Follow the PWM" (an EV's behaviour) is done by EVAC: duty is read over BLE once a second and the
setpoint becomes min(setpoint, duty × 0.6).

**RMS** (`RMS/mqtt_session.py`, imported by `evac/drivers/real_rms.py`):
`MqttSession(Hub(), on_packet=callback)` → `.start({rms_url, rms_port, ca_path, cert_path, key_path,
mac_address, serial_number, log_file_path})` (spawns MQTTX CLI) → packets on
`rms/dev/ac/<serial>|<mac>/#` mark the charger connected / telemetry; `.publish(topic, payload)`;
`.stop()`. RMS FOTA's command topic/payload are not defined by the RMS module (O-13).

**Energy Meter** (`energy_meter.communication`): `SerialTransport(port, 9600, 8, "N", 1)` and
`modbus_rtu.transact(port, slave, fc, address, count, timeout)`; floats decoded per the EM4M map.

## 5. What cannot be implemented with what exists

| Test(s) | Missing |
|---|---|
| CP-*, PROT-*, CHG-*, PWR-05/07/08, many OCPP | In-house EV emulator, RCD/leakage circuit, IO board: manual (prompt) drivers until built |
| PWR-01/03/06/08, PRG-02/05, OCPP-13, NET-08, PCB-02 | Mains switching: manual until the IO board exists |
| PROT-14, PROT-15 | Programmable AC source (manual entry) |
| HV-01…04 | Insulation / hipot / earth-bond / touch-current testers (manual entry) |
| PRG-03/05 (MAC), OCPP-03 (CA install), PCB-05 (aux feedback) | No BLE command |
| PWR-07, CHG-09, PROT-18 | Session / alarm log record layout (0x68, 0x70) undocumented |
| NET-06, NET-08 | BLE OTA lives in the Qt BleController |
| NET-07 | RMS FOTA command not defined |
| Alarm-name checks (CP-11/12, PROT-*) | Fault code list "to be supplied"; alarm UART line format assumed |
| PROT-09/10, PROT-14/15, CHG-08 | Null limits: temp_derate_c, temp_max_c, temp_hyst_c, ov/uv_threshold_v, dlb_safe_current_a |

Details and suggested fixes: `OPEN_ITEMS.md`.
