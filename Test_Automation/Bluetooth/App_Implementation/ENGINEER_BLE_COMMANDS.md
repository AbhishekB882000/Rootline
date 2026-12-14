# Engineer Module — BLE Command Catalog

Machine-readable catalog: [`engineer_ble_commands.csv`](engineer_ble_commands.csv) (160 rows).  
Literal inventory from `lib/Screens/EngineerModule/**/*.dart`: [`engineer_ble_literals_inventory.txt`](engineer_ble_literals_inventory.txt) (152 unique `10AC…` strings).

Regenerate:

```bash
python3 tools/generate_engineer_ble_catalog.py
```

Related implementation docs:

| Topic | Path |
|--------|------|
| Connection, TX/RX, parsers | `lib/Screens/EngineerModule/ENGINEER_BLE_IMPLEMENTATION.md` |
| Certificate transfer | `lib/Screens/EngineerModule/CERTIFICATE_BLE_TRANSFER.md` |
| FOTA wire changes | `docs/BLE_FOTA_App_Changes.md` |
| Live alarms (partner parity) | `docs/EngineerLiveParamView_Alarms_Implementation.md` |

---

## 1. Standard `10AC` frame (8 bytes / 16 hex chars)

```
Byte:  D0   D1   D2     D3     D4   D5   D6   D7
Hex:   10   AC   OP     SUB    payload (4 bytes)
```

| Index | Role |
|--------|------|
| `[0..3]` | Fixed header `10AC` |
| `[4..5]` | **Opcode** (parameter id) |
| `[6..7]` | **Sub-opcode** — bank index (`00`/`10`/`20`/`30`), get/set discriminator, or field index |
| `[8..15]` | **Payload** — float, ASCII-as-hex, IPv4 octets, bit masks, etc. |

**Get** frames in engineer UI usually use sub `00` and zero padding: `10ACxx0000000000`.  
**Set** frames typically use sub `01` (or feature-specific sub) with payload in `[8..15]` or extended multi-packet writes.

LAN and some RMS fields document **D3 = `00` Get / `01` Set** explicitly (`EngineerLanConfigView`).

---

## 2. Stack: how commands flow

```
Screen / ViewModel
    → BluetoothConnectingService.writeCommand(hex, screenName)
        → Globals.hexStringToByteArray
        → GATT write (Microchip UART characteristic)
    ← notify onValueReceived
        → Globals.notifyBytesToHex (or ASCII string)
        → onReceivedDataByBluetooth
            ├─ OTA → softwareUpdate()
            ├─ Certificate → _certResponseStream
            ├─ getPartAndVersion → serial/part assembly
            ├─ isLiveParameterDataFetching → update_live_parameters()
            └─ screen callbacks / sendKeyedReadAndAwaitFrame completers
```

**Keyed read** (config screens): `sendKeyedReadAndAwaitFrame('10AC…')` writes once, assembles 16-nibble reply (handles split ASCII notifies). Used heavily in `EngineerSystemSettingView`, `EngineerTemperatureConfigView`, RMS, OCPP helpers.

---

## 3. Decode primitives (reuse across screens)

| Primitive | Used for | Implementation |
|-----------|----------|----------------|
| IEEE float (LE) | Voltages, currents, many thresholds | `Globals.getHexToFloat(response)` — payload from full frame |
| IEEE float (LE) | Other settings calibrations | `OtherSettingView.Get_Hex_To_Float` — `substring(8)`, `Endian.little` |
| IEEE float (BE) | Track temp, temperature config | `Globals.convertHexToFloat` / `EngineerTemperatureConfigView._floatToBigEndianHex` on `[8:16]` |
| ASCII string | SSID, OCPP URL, serial banks | `convertHexToString` / `convertHexToStringOcpp` on `substring(8)` |
| Printable filter | Wi‑Fi / OCPP / RMS strings | `.replaceAll(RegExp(r'[^\x20-\x7E]'), '')` |
| Port / integer | OCPP port, RMS port, uint32 temp fields | `convertHexToDecimal(substring(8))` or `int.parse(payload, radix: 16)` |
| IPv4 | LAN | Four byte pairs in D4–D7 → dotted quad (`EngineerLanConfigView._parseDottedIp`) |
| Enum byte | Charger state | `response.substring(14, 16)` → `EngineerLiveParamsState.get_charger_state` |
| Bit mask | Alarm settings / live alarms | `engineer_alarm_bitmask.dart`, `engineer_alarm_live_parse.dart` |

---

## 4. Categories (CSV `category` column)

| Category | Primary UI / module | Notes |
|----------|---------------------|--------|
| `live_parameters` | `EngineerLiveParamView.dart` | 35-command poll list; RX router `BluetoothServices.update_live_parameters` |
| `system_settings` | `EngineerSystemSettingView.dart` | Quad-bank strings + rated current, NE, phase, charger type, random delay |
| `other_settings` | `OtherSettingView.dart` | 26 GETs + many SET branches (calibration, toggles, appointment bytes) |
| `lan_config` | `EngineerLanConfigView.dart` | Opcodes `C3`–`C8` |
| `temperature_config` | `EngineerTemperatureConfigView.dart` | `94`/`95`/`96`/`E3`/`E4` + subs |
| `wifi_config` | `EngineerWiFiConfigView.dart` | `63` SSID, `61` password (chunked) |
| `wifi_scan` | `EngineerWifiScanView.dart`, `BluetoothServices.dart` | Opcode `E2` scan protocol |
| `ocpp_server` | `EngineerOcppConfigView.dart`, `ocpp_server_config_ble.dart` | `64`/`5E`/`60`/`62` |
| `ocpp_auth` | `EngineerOcppAuthView.dart` | `D6` Basic auth string |
| `rms_config` | `EngineerRmsConfigView.dart` | `D9`–`E1` |
| `alarm_settings` | `EngineerAlarmsSettingViewNew.dart` | `50`/`51` masks, `34` RFID auth |
| `alarm_logs` | `EngineerAlarmsLogsView.dart`, `EngineerAlarmsLogsSpinAirView.dart` | `70`/`7010` streams |
| `rfid_settings` | `EngineerRfidSettingView.dart` | `1E`–`27` five slots |
| `appointment` | `EnginnerAppoinmentSetting.dart` | `4E`/`58`/`6C`–`6E`, related `32`/`3C` |
| `home_control` | `EngineerHomeView.dart` | Reset `3B`, start/stop `3C` |
| `identity` | `EngineerHomeView.dart`, `BluetoothServices.dart` | Post-connect `4B`/`4D` banks |
| `session_logs` | `EngineerSessionLogsView.dart` | `68` stream prefix |
| `fota_ota` | `BluetoothServices.dart`, FOTA views | ARM `41`; binary uses non-`10AC` framing |
| `advanced_parameters` | `engineer_advanced_param_ble_bridge.dart` | LB voltage reads `0A`–`0C` |

---

## 5. Live parameters: opcode → buffer slot → UI

`EngineerLiveParamView.Command_List` issues GETs; `update_live_parameters` stores replies in `_liveParams[]`; `_refreshLiveParamsFromBuffer` maps slots to `EngineerLiveParamsState` fields.

| Opcode | Sub | `_liveParams` index | UI field (EngineerLiveParamView) | Decode |
|--------|-----|---------------------|-----------------------------------|--------|
| 54 | 00 | 0 | *(not displayed)* | Raw frame cached |
| 67 | 00 | 1 | Charger state | `get_charger_state` |
| 0A | 00 | 2 | R phase voltage | `getHexToFloat` |
| 14 | 00 | 3 | Current | `getHexToFloat` |
| 59 | 00 | 4 | Session time | `getSessionTime` |
| 35 | 00 | 5 | Session kWh | `getSessionKWH` |
| 43 | 00 | 6 | N-E voltage | `getHexToFloat` |
| 16 | 00 | 7 | Earth leakage | `getHexToFloat` |
| 39 | 00 | 8 | Active alarms | `engineerAlarmLiveActiveLabelsBank1Frame` |
| 39 | 10 | — | Bank 2 alarms | `engineerAlarmLiveActiveLabelsBank2Frame` (not stored in slot) |
| 47 | 00 | 9 | Temperature 1 | `getTemperature` |
| 52 | 00 | 10 | Main board version | `getMainBoardVersion` |
| 75 | 00 | 11 | OCPP board version | `getOcppBoardVersion` / float |
| 1A | 00 | 12 | PWM + | `getHexToFloat` |
| 1B | 00 | 13 | PWM − | `getHexToFloat` |
| 73 | 00 | 14 | OCPP status | `getOcppConnectStatus` |
| 5D | 00 | 15 | Charger mode | `getChargerMode` |
| 84 | 00 | 16 | Apparent power | `getHexToFloat` + phase layout |
| 6A | 00 | 17 | Cumulative time | `setTime` |
| 65 | 00 | 18 | Cumulative kWh | `setTotalKWH` |
| 40 | 00 | 19 | Charger TS date | `setTimeStampChargerDate` |
| 3F | 00 | 20 | Charger TS time | `setTimeStampCharger` |
| 56 | 00 | 21 | Phase layout | `SetLayoutThreePhase` |
| 0B | 00 | 22 | Y voltage | `getHexToFloat` |
| 0C | 00 | 23 | B voltage | `getHexToFloat` |
| 97 | 00 | 24 | Temperature 2 | `getTemperature` |
| AE | 00 | 26 | EM1 version | `getMainBoardVersion` |
| AE | 10 | 27 | EM2 version | `getMainBoardVersion` |
| A7 | 00 | 28 | L2 current | `getHexToFloat` |
| A9 | 00 | 29 | L3 current | `getHexToFloat` |
| 96 | 00 | 30 | Track temperature | `convertHexToFloat` on `[8:16]` |
| 86 | 00 | 31 | Dynamic rated current | `getHexToFloat` |

Source: `BluetoothServices.update_live_parameters`, `EngineerLiveParamView._refreshLiveParamsFromBuffer`.

---

## 6. Other settings: GET command list order

`OtherSettingView.commandListOtherSetting` (index → opcode):

| Index | GET hex | Typical field |
|------|---------|----------------|
| 0–5 | `04`–`09` | R/Y/B gain & offset |
| 6–7 | `44`–`45` | N-E gain/offset |
| 8–9 | `10`–`11` | OV/UV threshold |
| 10 | `4F` | Rated current |
| 11 | `86` | Dynamic rated current |
| 12 | `17` | Current percentage |
| 13 | `3E` | PWM (with `3D` enable gate) |
| 14 | `34` | Phase / recovery / RFID modes |
| 15 | `5D` | Charger mode switches |
| 16 | `71` | Lock feature |
| 17 | `81` | Emergency beep |
| 18–25 | `12`–`13`, `8B`–`8C`, `92`–`93`, `91`, `98` | Threshold / param reads |

RX: `update_Other_Setting_parameters` matches opcode + sub `00` into `command_list_other_setting_reply[]`.  
SET: search `OtherSettingView.dart` for `10AC${…}01` and toggle-specific `10AC3401…`, `10AC5d01…`, `10AC7101…`, `10AC8101…`.

---

## 7. Alarms

| Purpose | GET | SET | Parser |
|---------|-----|-----|--------|
| Notification mask reg 0 | `10AC500000000000` | `10AC5001{mask}` | `engineer_alarm_bitmask.dart` |
| Notification mask reg 1 | `10AC501000000000` | `10AC5011{mask}` | 8-hex mask for bits 32–63 |
| Live active bank 1 | `10AC390000000000` | — | `engineerAlarmLiveActiveLabelsBank1Frame` |
| Live active bank 2 | `10AC391000000000` | — | `engineerAlarmLiveActiveLabelsBank2Frame` |
| RFID auth (with Other settings) | `10AC340000000000` | `10AC3401…` | Bit in `34` reply |
| Legacy log stream | `10AC700000…` | — | `EngineerAlarmsLogsView` |
| Spin Air log stream | `10AC701000…` | — | `EngineerAlarmsLogsSpinAirView` |

Globals aliases: `GET_ALARM_SETTINGS`, `GET_ALARM_SETTINGS_BANK1`, `GET_RFID_AUTH`, `GET_ALARM_LOG_COUNT`.

---

## 8. Multi-packet strings (OCPP, Wi‑Fi, auth)

Pattern shared by `ocpp_server_config_ble.dart`, `EngineerWiFiConfigView`, `EngineerOcppAuthView`:

1. **GET** base frame `10AC{op}0000000000` (or keyed read).
2. **SET** sequence `10AC{op}{seq}{up to 8 hex chars ASCII}`, `seq` = `00`…`10` (`commandNumber` table in OCPP auth).

Decode: concatenate decoded ASCII from each reply’s `substring(8)`; strip non-printable.

---

## 9. Wi‑Fi scan (`0xE2`)

Not a classic single-payload `10AC` read:

| Step | Command | Decode |
|------|---------|--------|
| Start | `10ACE20000000000` | — |
| Poll | `10ACE2FF00000000` | State `[8:10]`, count `[10:12]`; state `2` or `3` = done |
| AP *n* | `10ACE2{nn}00000000` | SSID UTF-8 from `[16:80]` |

Implementation: `BluetoothServices.scanWifiNetworksFromCharger`.

---

## 10. FOTA / certificate (non-catalog binary path)

| Step | Wire | Doc |
|------|------|-----|
| ARM | `10AC410100000000` | `CERTIFICATE_BLE_TRANSFER.md`, CSV `fota_ota` |
| ACK file chunks | `fillData` → `<len><crc><payload>` | `ENGINEER_BLE_IMPLEMENTATION.md` §9 |
| No-ACK OTA | `[len_lo][len_hi][0x24][payload…]` | `engineer_firmware_ota_noack.dart`, `BLE_FOTA_App_Changes.md` |

---

## 11. Concrete SET examples (from source literals)

These appear verbatim in `EngineerModule` and illustrate toggle SETs; see CSV `set_command_pattern` for the general rule.

| Hex | Screen | Meaning |
|-----|--------|---------|
| `10AC3b0101000000` | EngineerHomeView | Engineer reset |
| `10AC3C0101…` / `10AC3C0110…` | EngineerHomeView | Start / stop charge (password suffix) |
| `10AC560100000001` / `…000000` | System / Other | Three-phase / single-phase |
| `10AC5d0100000002` | System / Other | Public charger mode |
| `10AC34010001…` / `…0000…` | Other / Alarms | RFID / phase / recovery toggles |
| `10AC710100000001` / `…000000` | Other | Lock feature on/off |
| `10AC810100000001` / `…000000` | Other | Emergency beep on/off |
| `10ACC3010000001` / `…000` | LAN | Static vs DHCP |

---

## 12. File index (where commands are defined)

| File | Commands / role |
|------|-----------------|
| `BluetoothServices.dart` | Central RX dispatch, live params, Wi‑Fi scan, OTA/cert |
| `EngineerLiveParamView.dart` | `Command_List` (live GET burst) |
| `EngineerSystemSettingView.dart` | `command_list_setting` |
| `OtherSettingView.dart` | `commandListOtherSetting` + SET UI |
| `EngineerLanConfigView.dart` | `_readCommands`, LAN SET |
| `EngineerTemperatureConfigView.dart` | `_fields` opcode/subs |
| `EngineerWiFiConfigView.dart` | SSID/password GET/SET |
| `ocpp_server_config_ble.dart` | OCPP server four-tuple |
| `EngineerOcppAuthView.dart` | `D6` auth |
| `EngineerRmsConfigView.dart` | `D9`–`E1` |
| `EngineerAlarmsSettingViewNew.dart` | Alarm mask fetch/set |
| `EngineerRfidSettingView.dart` | `commandRFIDList` |
| `EnginnerAppoinmentSetting.dart` | Appointment GET list |
| `EngineerHomeView.dart` | Identity burst, reset, charge control |
| `engineer_alarm_bitmask.dart` / `engineer_alarm_live_parse.dart` | Alarm encode/decode |
| `engineer_advanced_param_ble_bridge.dart` | Load balancing voltage reads |

---

*Generated to match engineer app sources under `lib/Screens/EngineerModule/`. For CMS REST command metadata (`CommandResponseModel`), use backend/CMS docs — not charger BLE.*