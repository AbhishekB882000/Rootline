# Engineer Module — BLE Connection, Send/Receive & Parsing

This document describes the full Bluetooth Low Energy (BLE) implementation used by the Spin engineer app. It is intended for sharing with teams porting the logic (e.g. RMS ATE) or integrating with the same charger GATT stack.

**Primary source file:** `lib/Screens/EngineerModule/BluetoothServices.dart`  
**Service class:** `BluetoothConnectingService` (singleton `ChangeNotifier`)

**Related docs**

| Topic | File |
|-------|------|
| Certificate file transfer only | `CERTIFICATE_BLE_TRANSFER.md` |
| Shared frame builder (customer / partner) | `lib/features/bluetooth/domain/ble_command_builder.dart` |

---

## 1. Architecture overview

```
┌─────────────────────────────────────────────────────────────────────────┐
│                     BluetoothConnectingService                          │
│  (singleton — one instance for entire engineer module)                  │
├─────────────────────────────────────────────────────────────────────────┤
│  Scan / adapter     │  connectToDevice → discoverServices → notify ON  │
│  writeCommand (TX)  │  registerNotificer → onReceivedDataByBluetooth    │
│  Frame helpers      │  fillData / getCheckSum / hexStringToByteArray    │
│  RX parsers         │  live params, serial/part, version, OTA, cert     │
└─────────────────────────────────────────────────────────────────────────┘
           │ flutter_blue_plus                    │
           ▼                                        ▼
    GATT write (TX)                          GATT notify (RX)
           │                                        │
           └────────── same characteristic ─────────┘
```

The charger uses a **single write+notify characteristic** on a Microchip-style UART service. All engineer screens call `writeCommand(hex, screenName)`; responses arrive asynchronously on `onValueReceived` and are normalized to a hex (or ASCII) string before parsing.

---

## 2. Service lifecycle & state

### 2.1 Singleton

```dart
factory BluetoothConnectingService(MyCallback onStateChanged) {
  _instance._onStateChanged = onStateChanged;
  return _instance;
}
static BluetoothConnectingService get instance => _instance;
```

`EngineerHomeView` and other screens obtain the same instance. `_onStateChanged` is a lightweight UI refresh callback registered per construction.

### 2.2 Key fields

| Field | Purpose |
|-------|---------|
| `activeDevice` | Connected `BluetoothDevice` |
| `activeService` | Matched GATT service |
| `activeCharacteristic` | Write + notify characteristic |
| `isConnected` / `isBluetoothConnected` | Connection flags (`ValueNotifier` + `RxBool`) |
| `data_Received` | Latest raw RX string |
| `_currentValue` | Append-only list of all notify payloads |
| `commandList` | Rolling TX/RX log (max 20 entries) for engineer debug UI |
| `getPartAndVersion` | When `true`, RX handler collects serial/part frames |
| `isLiveParameterDataFetching` | When `true`, RX routed to `update_live_parameters` |
| `softwareDownloadFlag` | Firmware OTA active → RX → `softwareUpdate()` |
| `certificateDownloadFlag` | Certificate transfer active → RX → `_certResponseStream` |

### 2.3 Initialization

Called from engineer home / scan setup:

```dart
void initialize() {
  createAdapterObserver();   // BluetoothAdapterState on/off
  createScanDeviceObserver(); // scanResults + isScanning streams
}
```

`enableBle()` calls `FlutterBluePlus.turnOn()` when adapter is off.

---

## 3. Scanning

| Method | Behavior |
|--------|----------|
| `startDeviceScanning()` | `FlutterBluePlus.startScan(timeout: 10s)` if not already scanning |
| `stopDeviceScanning()` | Stops active scan |
| `createScanDeviceObserver()` | Subscribes to `scanResults` and `isScanning`; auto-stops scan after 15s |
| `scanResultsStream` | Exposed `FlutterBluePlus.scanResults` for UI lists |

Scan results are stored in `_scanResults`. The UI (scan screen) filters devices by name / RSSI and calls `connectToDevice(device)`.

---

## 4. Connection flow

### 4.1 Sequence diagram

```
User taps device
      │
      ▼
connectToDevice(device)          retringCount = 0
      │
      ▼
retryTConnectToDevice(device)
      │  isConnecting = true
      ▼
device.connect(timeout: 10s)
      │
      ├─ success ──► connectionState.listen(...)
      │                    │
      │                    ├─ connected ──► _optimizeBleLinkAfterConnect()
      │                    │                discoverServices()
      │                    │                onConnectedWithCharger callback
      │                    │
      │                    └─ disconnected ──► cleanup, navigate home
      │
      └─ failure ──► one auto-retry (retringCount < 1)
                     finally: isConnecting = false
```

### 4.2 Connect implementation details

```dart
await device.connect(timeout: const Duration(seconds: 10));
```

- **10 s connect timeout** prevents the UI freezing on unreachable devices.
- **One bounded retry** on failure (`retringCount < 1`).
- On **connected**:
  1. Log `"Connect to <name>"` in command list
  2. `_optimizeBleLinkAfterConnect(device)` — MTU 517 + Android high priority
  3. `discoverServices()`
  4. `notifyListeners()` + `_onStateChanged()`

### 4.3 Link optimization (`_optimizeBleLinkAfterConnect`)

```dart
await device.requestMtu(517);           // ~512 byte ATT payload
// Android only:
await device.requestConnectionPriority(connectionPriorityRequest: ConnectionPriority.high);
```

Large MTU is required so OTA/certificate chunks (~248 bytes payload + framing) are not split into 20-byte default packets.

### 4.4 Disconnect

**User-initiated:** `disconnectFromDevice()` → `activeDevice.disconnect()` → `cleanUp()` → Redux `updateBluetoothStatus false`.

**Charger-initiated / link loss:** `connectionState` listener:

- Ends activity session, clears serial/part/version state
- Unless `expectedRebootDisconnect` (one-shot guard after intentional reset, e.g. Wi-Fi config), navigates to `EngineerHomeView`
- Clears command log, sets `isConnected` / `isBluetoothConnected` false

`markExpectedRebootDisconnect()` sets a 20 s one-shot flag so the next drop does not bounce the user to home.

---

## 5. GATT discovery

### 5.1 Service & characteristic UUIDs

| Role | UUID |
|------|------|
| **Service** | `49535343-FE7D-4AE5-8FA9-9FAFD205E455` |
| **Characteristic** (read/write/notify) | `49535343-1E4D-4BD9-BA61-23C647249616` |

This is the standard Microchip RN4870 / BM70 transparent UART service used across Spin customer and engineer apps.

### 5.2 Discovery code path

```dart
List<BluetoothService>? services =
    await activeDevice?.discoverServices(subscribeToServicesChanged: false);
```

**Important:** `subscribeToServicesChanged: false` — subscribing to Service Changed (0x2A05) causes GATT error 133 on many charger stacks and destabilizes the link.

Loop services → match service UUID → `activeCharactureSticsFromDevice()` → match characteristic UUID → `registerNotificer()` → fire `onConnectedWithCharger` callback.

---

## 6. Post-connect identity fetch

`EngineerHomeView` registers:

```dart
bluetoothService.registerCallbackChargerConnected(_fetchChargerPartNoAndSerialNo);
```

### 6.1 Commands sent after connect

1. `10ac520000000000` with `screenName: "HOME_SCREEN"` — mode / version priming (sets `getPartAndVersion = true`)
2. After **2 s delay**, burst of 8 commands (100 ms apart):

| Command | Purpose |
|---------|---------|
| `10AC4b0000000000` | Serial bank 0 |
| `10AC4b1000000000` | Serial bank 1 |
| `10AC4b2000000000` | Serial bank 2 |
| `10AC4b3000000000` | Serial bank 3 |
| `10AC4d0000000000` | Part number bank 0 |
| `10AC4d1000000000` | Part number bank 1 |
| `10AC4d2000000000` | Part number bank 2 |
| `10AC4d3000000000` | Part number bank 3 |

### 6.2 RX parsing for serial / part (`getPartAndVersion == true`)

Response frame layout (hex string):

```
[0..3]   "10AC"     — fixed header (4 hex chars)
[4..5]   identifier — e.g. "4b" (serial), "4d" (part), "52" (version)
[6..7]   type       — bank index: "00", "10", "20", "30"
[8..]    payload    — ASCII data encoded as hex
```

Parsing in `onReceivedDataByBluetooth`:

```dart
String id = data_Received.substring(4, 6).toLowerCase();  // "4b" / "4d" / "52"
String type = data_Received.substring(6, 8);                // "00" / "10" / ...
```

- `4b` + `00/10/20/30` → stored in `command_list_setting_reply[0..3]`
- `4d` + `00/10/20/30` → stored in `command_list_setting_reply[4..7]`
- When all four `4b` banks received → `chargerSerialNo` = concatenation of decoded payload hex (bank `30` uses only first 3 bytes of payload)
- When all four `4d` banks received → `chargerPartCode` assembled, `getPartAndVersion = false`, logo/version fetch triggered

**Hex → ASCII:** `convertHexToStringOcpp(hex)` — each byte pair → char if printable (32–126).

---

## 7. Transmit path — `writeCommand`

### 7.1 Signature

```dart
Future<bool> writeCommand(
  final String cmd,
  String screenName, {
  bool clearResponseBuffer = true,
}) async
```

### 7.2 Guards & side effects

| Condition | Effect |
|-----------|--------|
| `!isConnected.value` | Return `false` immediately |
| `screenName == "SOFT_UPGRADE"` or `"CERT_UPGRADE"` | `downloadSoftwareFlag = true` |
| `screenName == "HOME_SCREEN"` | `getPartAndVersion = true` |

### 7.3 Write execution

1. `Globals.hexStringToByteArray(cmd)` — hex string → `List<int>` bytes
2. Append to `commandList` as TX (unless OTA/cert flags suppress full notify — uses throttled notify instead)
3. Choose write mode from characteristic properties:
   - Prefer **write with response** (`props.write == true`)
   - Else **write without response** (`writeWithoutResponse`)
4. `activeCharacteristic.write(strBytes, withoutResponse: useWithoutResponse)`
5. If `clearResponseBuffer` → `_currentValue.clear()`

Returns `true` on success, `false` on disconnect or exception.

### 7.4 `screenName` usage

`screenName` is mostly a **caller tag** for logging and a few flags. Common values: `"HEX"`, `"HOME_SCREEN"`, `"SOFT_UPGRADE"`, `"CERT_UPGRADE"`, `"LIVE_PARAMETER"`, `"screenName"`, feature-specific labels.

---

## 8. Receive path — notify → parse

### 8.1 Enabling notifications

```dart
registerNotificer() async {
  await activeCharacteristic?.setNotifyValue(true);
  final subscription = activeCharacteristic?.onValueReceived.listen((value) {
    // decode → onReceivedDataByBluetooth(receivedData)
  });
  activeDevice?.cancelWhenDisconnected(subscription!);
}
```

### 8.2 Byte array → string normalization

Every notify payload is converted **before** any business logic:

```dart
final bool isAsciiPacket = value.every((b) => b >= 32 && b <= 126);

final String receivedData = isAsciiPacket
    ? String.fromCharCodes(value)
    : value
        .map((e) => e.toRadixString(16).padLeft(2, '0').toUpperCase())
        .join();
```

| Notify bytes | `receivedData` format |
|--------------|----------------------|
| All printable ASCII | Literal string (e.g. `"00CC"`) |
| Binary / mixed | Upper-case hex concatenation (e.g. `"10AC5200…"`) |

Then: `_currentValue.add(receivedData)` → `onReceivedDataByBluetooth(receivedData)`.

### 8.3 Central RX dispatcher — `onReceivedDataByBluetooth`

```
onReceivedDataByBluetooth(data)
        │
        ├─ data empty → return
        │
        ├─ softwareDownloadFlag → log RX → softwareUpdate(data) → return
        │
        ├─ certificateDownloadFlag → log RX → _certResponseStream.add(data) → return
        │
        └─ normal path:
              • log RX, notifyListeners()
              • onSuccess callback
              • parse version (identifier "52")
              • if isLiveParameterDataFetching → update_live_parameters(data)
              • if getPartAndVersion → serial/part/version assembly
```

During OTA, `notifyListeners` is **throttled** to 250 ms (`_throttledNotifyDuringEngineerOta`) to avoid rebuilding the whole engineer UI on every packet.

---

## 9. Spin frame format & `fillData`

Many commands (bootloader, some config) use a **3-byte header** prepended to the payload:

```
┌──────────┬────────────┬─────────────────┐
│ SIZE (1) │ CHECKSUM(1)│ PAYLOAD (n)     │
└──────────┴────────────┴─────────────────┘
```

```dart
String fillData(String commandData) {
  int sizeOfData = (commandData.length ~/ 2) + 2;
  String hexSize = sizeOfData.toRadixString(16).padLeft(2, '0').toUpperCase();
  String crc = getCheckSum(commandData);
  return (hexSize + crc + commandData).toUpperCase();
}

String getCheckSum(String checkData) {
  // sum of payload bytes & 0xFF → 2 hex digits
}
```

**Example:** PING opcode `20` → wire hex `032020` (size `03`, checksum `20`, opcode `20`).

**Unframed commands:** Many engineer `10AC…` commands are sent as **raw hex** without `fillData` (e.g. `10AC4b0000000000`, certificate priming `10ac410400000000`, bare `CC`).

### Bootloader opcodes (framed via `fillData`)

| Constant | Hex opcode | Role |
|----------|------------|------|
| `PING_COMMAND` | `20` | Enter download / wake bootloader |
| `DOWNLOAD_COMMAND` | `21` | Announce size + flash address |
| `GET_STATUS_COMMAND` | `23` | Ready / verify |
| `SEND_DATA_COMMAND` | `24` | Data chunk prefix |
| `RESET_COMMAND` | `25` | Reset after transfer |
| `START_ADDRESS` | `00002800` | Flash address in DOWNLOAD |
| `ACK_COMMAND` | `00CC` | Success ACK (RX, not framed) |
| `NACK_COMMAND` | `0033` | NACK (RX) |

See `CERTIFICATE_BLE_TRANSFER.md` for the full certificate / OTA byte sequence.

---

## 10. Live parameters — polling & parsing

### 10.1 Activation

`EngineerLiveParamView` sets `updateLiveParameterFlag(true)` and `cleanUpAndSetLength()` (32-slot `_liveParams` buffer) **before** sending commands.

### 10.2 Poll commands

Periodic burst of `10AC…` read frames (see `Command_List` in `EngineerLiveParamView.dart`), e.g.:

`10AC540000000000`, `10AC670000000000`, … `10ACA90000000000`

Includes `10AC390000000000` (alarm bank 1) and `10AC391000000000` (alarm bank 2).

### 10.3 `update_live_parameters` — identifier routing

Uses the same `substring(4,6)` / `substring(6,8)` keys:

| ID | Type | `_liveParams` slot | Notes |
|----|------|-------------------|-------|
| `54` | `00` | [0] | |
| `67` | `00` | [1] | |
| `0a` | `00` | [2] | |
| `14` | `00` | [3] | |
| `59` | `00` | [4] | |
| `35` | `00` | [5] | |
| `43` | `00` | [6] | |
| `16` | `00` | [7] | |
| `39` | `00` | [8] | + alarm bank 1 labels |
| `39` | `10` | — | alarm bank 2 only (not stored in `_liveParams[25]`) |
| `47` | `00` | [9] | |
| `52` | `00` | [10] | Main board version frame |
| `75` | `00` | [11] | |
| `1a` | `00` | [12] | |
| `1b` | `00` | [13] | |
| `73` | `00` | [14] | |
| `5d` | `00` | [15] | |
| `84` | `00` | [16] | |
| `6a` | `00` | [17] | |
| `65` | `00` | [18] | |
| `40` | `00` | [19] | |
| `3f` | `00` | [20] | |
| `56` | `00` | [21] | |
| `0b` | `00` | [22] | |
| `0c` | `00` | [23] | |
| `97` | `00` | [24] | |
| `ae` | `00` | [26] | EM1 version |
| `ae` | `10` | [27] | EM2 version |
| `a7` | `00` | [28] | L2 current |
| `a9` | `00` | [29] | L3 current |

Alarm parsing delegates to `engineer_alarm_live_parse.dart` (`engineerAlarmLiveActiveLabelsBank1Frame` / `Bank2Frame`).

UI reads `_liveParams` via `EngineerLiveParamsState` redux helpers after raw frames arrive.

---

## 11. Version & menu gating

When RX contains identifier `52` (main board version):

- `EngineerLiveParamsState.getMainBoardVersion(data_Received)` → `ocppSoftwareVersion`
- `isSupportedVersion` — prefix in `['35.24','35.32','35.39','35.43','35.44']`
- `isRestrictedMenuCharger` — hides SW update / RFID / OCPP / etc. on home for certain SW builds
- `currentSoftwareVersion` charger family hint from bytes at hex offset `10..12` (`"13"…` → Slim, `"24"/"18"` → spin_ul)

---

## 12. Firmware OTA RX state machine (summary)

When `softwareDownloadFlag == true`, all RX goes to `softwareUpdate(softData)` — an event-driven state machine keyed on `lastCommandSent` and `softData`:

| RX (`softData`) | State (`lastCommandSent`) | Action |
|-----------------|---------------------------|--------|
| `10AC410100000000` | — | Send framed PING |
| `0033` | `ping_command_sent` | Retry PING |
| `00CC` | `ping_command_sent` | Send DOWNLOAD selector (+ CRC for LightSpinAir) |
| `00CC` | `download_after_ping` | GET_STATUS |
| `00CC034040` | `getstatus_after_download` | `CC` + first SEND_DATA chunk |
| `00CC` | `first_data_packet_send` | Next chunk or final GET_STATUS |
| `00CC034040` | `getstatus_after_sendData` | `CC` + RESET, complete |
| `0033` / `EEEE…` | various | Abort |

Handshake entry: `sendPingCommand()` timer loop after `writeCommand("10AC410100000000")` from `startUpgrade()`.

**Certificate path** uses a separate async/await flow (`startCertificateUpgrade`) — see `CERTIFICATE_BLE_TRANSFER.md`.

---

## 13. Engineer BLE traffic log

Rolling window of last **20** `CommandDetail` entries:

```dart
class CommandDetail {
  String time, displayTime, displayvalue, command;
}
```

- TX/RX logged via `commandDetailWith("TX"|"RX", hex)`
- Connect/disconnect events logged with custom labels
- `appendBleTrafficLogTx/Rx` — public API for customer OTA paths that write outside this service

---

## 14. Error handling & recovery

| Scenario | Handling |
|----------|----------|
| Connect timeout | Single retry, then `isConnecting = false` |
| Write failure | `writeCommand` returns `false` (callers may retry — e.g. Wi-Fi config) |
| OTA packet timeout | `_scheduleDataPacketRetry` resends last chunk after 800 ms |
| OTA stuck at 0% | `_startEngineerStuckAtZeroWatch` aborts after 1 s |
| OTA GET_STATUS timeout | `_handleTimeoutRestart` restarts ping handshake |
| Certificate failure | `_abortEngineerBleFirmwareUpdate` + clear cert flags |
| Expected reboot | `markExpectedRebootDisconnect()` suppresses home navigation |

---

## 15. End-to-end flow (typical engineer session)

```
1. initialize() + startScan
2. User selects charger → connectToDevice
3. MTU 517 + discoverServices + registerNotificer
4. onConnectedWithCharger:
      10ac52… → wait 2s → 8× (4b/4d) banks
5. RX assembles serial + part; UI shows charger identity
6. User opens feature screen:
      writeCommand(10AC… frames)  ──TX──► charger
      notify ──RX──► onReceivedDataByBluetooth → screen-specific parse
7. Optional OTA / certificate:
      flags steer RX to softwareUpdate or cert stream
8. Disconnect or link loss → cleanup + home (unless expected reboot)
```

---

## 16. Porting checklist (ATE / external client)

1. [ ] Implement adapter on/off + scan (or direct connect by known MAC/name).
2. [ ] Connect with **10 s timeout**; request **MTU 517** before service discovery.
3. [ ] Discover service `49535343-FE7D-4AE5-8FA9-9FAFD205E455`, char `49535343-1E4D-4BD9-BA61-23C647249616`.
4. [ ] Do **not** subscribe to Service Changed (0x2A05).
5. [ ] Enable notify; decode bytes → ASCII-if-printable else upper hex.
6. [ ] Implement `writeCommand`: hex → bytes; write with/without response per properties.
7. [ ] Parse responses: `id = hex[4:6]`, `type = hex[6:8]`, `payload = hex[8:]`.
8. [ ] Post-connect: send `10ac520000000000`, then serial/part bank commands.
9. [ ] For bootloader transfers: implement `fillData`, ACK waits (`00CC`, `00CC034040`), chunked `24` payloads.
10. [ ] Route RX exclusively during OTA/cert (do not interleave live-param parsing).

---

## 17. Source map

| Symbol | Location (approx.) |
|--------|-------------------|
| `initialize`, scan, connect | `BluetoothServices.dart` L724–873 |
| `discoverServices`, characteristic pick | L918–959 |
| `writeCommand` | L966–1016 |
| `registerNotificer` | L1018–1044 |
| `onReceivedDataByBluetooth` | L1068–1219 |
| `update_live_parameters` | L1221–1306 |
| `softwareUpdate` | L1315–1483 |
| `fillData` / `getCheckSum` | L1502–1520 |
| `sendPingCommand` | L1523–1555 |
| Post-connect fetch | `EngineerHomeView._fetchChargerPartNoAndSerialNo` L2714–2741 |
| Live param poll list | `EngineerLiveParamView` `Command_List` |
| Shared `BleCommandBuilder` | `lib/features/bluetooth/domain/ble_command_builder.dart` |

---

*Keep this document aligned with `BluetoothServices.dart` when connection UUIDs, frame offsets, or RX routing flags change.*
