# Skills map: which existing script covers which skill

Checked on 16 December 2026 against `Test_Automation/` (the existing independent scripts).
The ATE wraps these scripts. It does not rewrite them.

Legend:
- **Ready**: the script does it and it was verified on a bench.
- **Partial**: the command exists, but something is unconfirmed.
- **Missing**: nothing in the project does it yet.

Most real drivers already exist twice: as the stand-alone tool, and as a wrapper in
`EVAC Testing/evac/drivers/real_*.py`. The EVAC wrappers carry EVAC's run context, so the
ATE adapters should call the stand-alone tools' modules, as EVAC does, and use the EVAC
wrapper as a worked example.

## Layer 2 skills, by link

| Link | Skill | Script | Status |
|---|---|---|---|
| BLE | Read software version | `Bluetooth/ble_ate` (spec: "already works"); EVAC `ble_items.json` `fw_version` 0x52 | Ready |
| BLE | Read part number | `Bluetooth/data/commands.json` "System Part Number" `10AC4D` | Ready: reply decoded hex to ASCII (owner, 2026-12-16) |
| BLE | Read MAC | EVAC `ble_items.json` `mac` 0xE1, reply `<serial>|<MAC>` | Ready |
| BLE | Read mode (`10acad00`) | EVAC `start_mode` 0xAD; `steps/cp_sequence.py` | Ready |
| BLE | Set mode (`10acad01…`) | `Bluetooth/data/commands.json` "Authorization Bypass" SET | Partial: reply not recorded (spec 5.1). Confirm by reading after reboot |
| BLE | Start / stop | EVAC `start` / `stop` 0x3C + 3-byte BLE password | Ready |
| BLE | Reset | EVAC `soft_reset` 0x3B | Ready |
| TCP (CMS) | Start / stop / reset | EVAC `ocpp/csms.py` (MockCsms), `steps/csms_steps.py`: RemoteStartTransaction, RemoteStopTransaction, Reset; `drivers/csms_driver.py` for the tunnel | Ready. The charger must be pointed at the CSMS first (EVAC `point_ocpp`) |
| MQTT (RMS) | Reset | `RMS/automation/runner.py` `ctrl.req` type 2 (Hard Reset); EVAC `real_rms.py` `request()` | Ready. Needs the charger serial and MAC in `settings/connections.json` (rms `real`); until then RMS is NOT_TESTED |
| MQTT (RMS) | Start / stop | None. RMS removed them on purpose: the charger has no such message | Not needed (spec uses BLE/CMS) |
| RS485 IO card | CP 12V / 9V / 6V | `EV_Simulator` `controller.set_voltage`, `config/voltage_map.json` (verified 2026-12-10); EVAC `real_ev.py` | Ready |
| RS485 IO card | 12V supply on/off | `EV_Simulator` `controller.set_relay`. Relay 0 = "simulator ON" | Ready: relay 0 is the 12V supply (owner, 2026-12-16) |
| RS485 IO card | Watchdog (CP 12V by itself) | None | Missing: needs IO card firmware (planned) |
| RS485 external meter | Voltage, current, energy | `Energy Meter` (Selec EM4M, Modbus RTU); EVAC `real_meter.py` | Ready |
| RS485 internal meter | Read the charger's meter | None over RS485. The values are read over BLE today (`live_voltage`, `live_current`, `meter_energy`) | Missing (RS485) |
| CAN | Regenerative load current set / off | `Load_Sim` `smr_can.SMRBus.set_current`, `off_now`; EVAC `real_load.py` | Ready |
| USB DSO | CP PWM duty, PWM present | `Oscilloscope` (`iec61851/cp_analysis.py`); EVAC `real_scope.py` (`pwm_present`, `cp_snapshot`) | Ready |
| UART | Debug log, boot line | `Serial` (`serial_dbg`); EVAC `real_uart.py` + `uart_parser.py`; `config/uart_patterns.json` `boot_banner` "Starting Bootloader Ver:" (verified) | Ready |
| RS232 RFID | Card reader | None | Missing (planned with the card fixture) |
| Mains | Power-cut test | None | Missing (planned hardware) |

## Not skills: still to build (layers 1 to 3)

| Item | Status |
|---|---|
| Layer 1: time limits, retries, health checks, safe state, loss rules | **Built**, simulated devices only (`ate/connections`) |
| Layer 2: skills (`ate/skills`) | **Built**, simulated devices only. `ate/skills/interfaces.py` lists what each real adapter must offer |
| Real adapters for each link (`ate/real`) | **Written**, tested with fake drivers only, **never run on hardware**. They wrap the EVAC drivers. RFID, internal meter and mains have none (Missing above) |
| SQLite part number table (part number → rating, Spin model) | **Built** (`ate/brain/db.py`). The table starts empty: add rows with `python -m ate partnumber add` |
| Identification rules (version → model, mismatch → stop) | **Built** (`ate/brain/identify.py`) |
| Method chooser (least used, random, seed saved) | **Built** (`ate/brain/chooser.py`) |
| Test cases TC01 to TC13, results, report | **Built** (`ate/brain/run.py`, `report.py`), simulated devices only |
| Failure explanations (spec section 10) | **Built** (`ate/brain/explain.py`) |
| Electrical safety tests | Not designed (spec section 11). Listed as NOT_TESTED, not required |
| Layer 4: AI | Not built. The spec says build it only when the owner asks |
