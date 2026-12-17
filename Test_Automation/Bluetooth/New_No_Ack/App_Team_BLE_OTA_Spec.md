# SpinAir charger – BLE firmware update protocol (app implementation spec)

**Audience:** the mobile app team (Flutter) and the AI assistant helping them implement this.
**Firmware:** 35.32.10.1 and later (SpinAir LC, FC41D and FCM266D BLE modules).
**Status:** firmware implemented and tested on hardware 15-Dec-2026. This document is the contract. Byte layouts, CRCs, timeouts and replies are exactly what the firmware does.
**Questions:** if the charger behaves differently from this document, send the charger serial log and the app log to the firmware team.

---

## 1. Summary

1. Connect, request MTU 512 and a fast connection interval (Android: `ConnectionPriority.high`).
2. Subscribe to the notify characteristic.
3. Send `10 AC E7 01 00 00 00 00` (select mode 0) and check that byte 7 of the reply is `00`.
4. Send `10 AC 41 01 00 00 00 00` (arm). If the reply bytes 4–7 are `FF FF FF FF`, the charger is busy (charging or booting): retry every 3 s.
5. Handshake: `03 20 20` → `00 CC`; `0B 00 21 …size…CRC-32` → `00 CC`; `03 23 23` → `00 CC 03 40 40`; then `CC 00 00 00 00`.
6. Stream data packets `LL LL 24 NN NN <payload> CC CC` with no delay between them, one write-with-response at a time. A good packet gets **no reply**.
7. On `00 EE NN NN` (NACK), go back to packet `NN NN` and continue from there.
8. When every packet is sent, send `03 25 25`. Possible replies:
   - `24 24 24`: success. The charger reboots and installs.
   - `EE EE`: failed.
   - `00 EE NN NN`: something is still missing; resend from `NN NN`.

On a good link a 712 KB image takes about 51 s of transfer. After `24 24 24`, the charger needs about 50 s to install and become available again.

---

## 2. BLE link

| Item | Value |
|---|---|
| Service UUID | `49535343-FE7D-4AE5-8FA9-9FAFD205E455` |
| Write characteristic (app → charger) | `49535343-8841-43F4-A8D4-ECBE34729BB3` (**write with response only**) |
| Notify characteristic (charger → app) | `49535343-1E4D-4BD9-BA61-23C647249616` |
| MTU | Request **512**. The charger's module accepts 512. |
| Max frame | 509 bytes (fits MTU 512 − 3) |

### Connection interval decides the speed

Every write waits for the module's write response, so each packet costs about 2–3 connection intervals. These were measured on the charger with the same firmware:

| Connection interval | Per 509-byte packet | 712 KB transfer |
|---|---|---|
| 60 ms (Windows default) | 132 ms | 188 s |
| **15 ms** | **36 ms** | **51 s** |

- **Android:** after connecting, call `requestMtu(512)`, then `requestConnectionPriority(high)` (11.25–15 ms). This is required to reach about 1 minute.
- **iOS:** the app can't choose the interval; iOS usually uses 30 ms, so expect about 1.5–2× the Android time. The MTU is negotiated automatically; read the actual value.
- **Don't add any delay between packets.** The write response already paces the transfer. Bench tests with no gap, and with a 10 ms gap, showed no NACKs and no queue overflow.

### Payload size from MTU

```
payload = min(502, mtu - 3 - 7)      // 3 = ATT header, 7 = packet header + CRC
```
- MTU 512 → 502-byte payload (509-byte frame).
- MTU 185 → 175-byte payload. This works too: the charger accepts any payload from 1 to 502 bytes.
- Use **one payload size for the whole transfer**, so packet `n` always starts at file offset `n × payload`.

### Notifications

- Each charger reply arrives as one notification.
- Match replies by their exact content (section 5), not by order.
- Ignore any other notification during an update.

---

## 3. Commands and frames

All multi-byte numbers are **little-endian** unless marked otherwise.

### 3.1 Settings frames (8 bytes): `10 AC <cmd> <sub> <b4> <b5> <b6> <b7>`

The charger echoes bytes 0–3, and bytes 4–7 carry the result.

| Purpose | App sends | Charger replies |
|---|---|---|
| Read update mode | `10 AC E7 00 00 00 00 00` | `10 AC E7 00 00 00 00 MM` |
| Set mode 0 (packet number + CRC) | `10 AC E7 01 00 00 00 00` | `10 AC E7 01 00 00 00 MM` |
| Set mode 1 (old, acked) | `10 AC E7 01 00 00 00 01` | `10 AC E7 01 00 00 00 MM` |
| Arm firmware update | `10 AC 41 01 00 00 00 00` | `10 AC 41 01 00 00 00 00` = armed · `10 AC 41 01 FF FF FF FF` = refused |

- `MM` is the mode now in force: `00` = mode 0, `01` = mode 1.
- **Always check `MM`.** The charger ignores a mode change while an update is already armed and replies with the unchanged mode.
- The mode is kept in RAM only, so every boot starts in mode 0. Send the mode command before every update anyway.

### 3.2 Handshake

| Step | App sends | Expected reply |
|---|---|---|
| Start, clears any old partial file | `03 20 20` | `00 CC` |
| Size and CRC-32 | `0B 00 21 00 00 00 00 S3 S2 S1 S0 00 C3 C2 C1 C0` (16 bytes) | `00 CC` |
| Ready | `03 23 23` | `00 CC 03 40 40` |
| Begin data | `CC 00 00 00 00` | none |

- **The size and CRC-32 in the `0B` frame are big-endian.** `S3..S0` = file size in bytes; `C3..C0` = file CRC-32.
- Example for a 711,904-byte file with CRC `677A57BE`:
  `0B 00 21 00 00 00 00 00 0A DC E0 00 67 7A 57 BE`

### 3.3 Data packet (mode 0)

```
byte 0-1   total frame length = payload + 7          (little-endian, 8..509)
byte 2     0x24
byte 3-4   packet number, starting at 0              (little-endian)
byte 5..   payload, 1..502 bytes
last 2     CRC-16 over every byte before it          (little-endian)
```
- Full frame: `FD 01 24 NN NN <502 bytes> CC CC`.
- Worked example: packet 5 with payload `01 02 03 04` is `0B 00 24 05 00 01 02 03 04 FB FD`.

### 3.4 End

| App sends | Charger replies |
|---|---|
| `03 25 25` | `24 24 24` = file CRC-32 passed; the charger reboots in 0.5 s and installs |
| | `EE EE` = failed (file CRC-32 wrong, size wrong, or storage error) |
| | `00 EE NN NN` = bytes still missing; resend from packet `NN NN`, then `03 25 25` again |

### 3.5 Replies the charger can send on its own during the data phase

| Reply | Meaning | App action |
|---|---|---|
| `00 EE NN NN` | NACK: packet `NN NN` (little-endian) is needed next | go back to packet `NN NN` (section 4) |
| `EE AA` | aborted: nothing stored for 10 s | update failed; restart from the beginning |
| `EE EE` | aborted: error (packet past the end of the file, storage write error) | update failed; restart from the beginning |

---

## 4. Checksums

### 4.1 CRC-16 of each packet: CRC-16/CCITT-FALSE

- Polynomial 0x1021, initial value 0xFFFF, no reflection, no final XOR.
- Check value: ASCII `123456789` → `0x29B1`.

```dart
int crc16(Uint8List data, [int start = 0, int? end]) {
  end ??= data.length;
  var crc = 0xFFFF;
  for (var i = start; i < end; i++) {
    crc ^= data[i] << 8;
    for (var b = 0; b < 8; b++) {
      crc = (crc & 0x8000) != 0 ? ((crc << 1) ^ 0x1021) : (crc << 1);
      crc &= 0xFFFF;
    }
  }
  return crc;
}
// test: crc16(ascii "123456789") == 0x29B1
// test: crc16([0x0B,0x00,0x24,0x05,0x00,1,2,3,4]) == 0xFDFB
```

### 4.2 CRC-32 of the whole file (`0B` frame)

- Standard CRC-32 (IEEE 802.3, the same as zlib or `package:archive` `getCrc32`).
- It is computed over the file **padded with 0xFF bytes to a multiple of 4**. This matches the charger's hardware CRC. Only the CRC is computed over the padding: send the real size and the real bytes.

```dart
import 'package:archive/archive.dart' show getCrc32;

int fileCrc32(Uint8List file) {
  final pad = (4 - file.length % 4) % 4;
  final padded = Uint8List(file.length + pad)
    ..setAll(0, file)
    ..fillRange(file.length, file.length + pad, 0xFF);
  return getCrc32(padded);
}
// LightSPinAir_v500_10.1.bin: 711904 bytes -> 0x677A57BE
```

---

## 5. Frame builders (Dart)

```dart
Uint8List cmd8(int c, int sub, int value) => Uint8List.fromList([
  0x10, 0xAC, c, sub,
  (value >> 24) & 0xFF, (value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF,
]);

Uint8List sizeFrame(int size, int crc32) => Uint8List.fromList([
  0x0B, 0x00, 0x21, 0, 0, 0, 0,
  (size >> 24) & 0xFF, (size >> 16) & 0xFF, (size >> 8) & 0xFF, size & 0xFF,
  0x00,
  (crc32 >> 24) & 0xFF, (crc32 >> 16) & 0xFF, (crc32 >> 8) & 0xFF, crc32 & 0xFF,
]);

Uint8List dataPacket(int n, Uint8List file, int payloadSize) {
  final start = n * payloadSize;
  final end = (start + payloadSize < file.length) ? start + payloadSize : file.length;
  final len = (end - start) + 7;
  final f = Uint8List(len);
  f[0] = len & 0xFF; f[1] = len >> 8; f[2] = 0x24;
  f[3] = n & 0xFF;   f[4] = (n >> 8) & 0xFF;
  f.setRange(5, 5 + (end - start), file, start);
  final c = crc16(f, 0, len - 2);
  f[len - 2] = c & 0xFF; f[len - 1] = c >> 8;
  return f;
}

bool isAck(Uint8List d)  => d.length >= 2 && d[0] == 0x00 && d[1] == 0xCC;
bool isNack(Uint8List d) => d.length == 4 && d[0] == 0x00 && d[1] == 0xEE;
int  nackNo(Uint8List d) => d[2] | (d[3] << 8);
bool isFail(Uint8List d) => d.length == 2 && d[0] == 0xEE;     // EE EE or EE AA
bool isPass(Uint8List d) => d.length == 3 && d[0] == 0x24 && d[1] == 0x24 && d[2] == 0x24;
```

---

## 6. The update procedure (rules the app must follow)

These rules come from hardware testing. Each one fixes a failure we actually saw.

### 6.1 Connect

1. Connect. Request MTU 512. On Android, request high connection priority.
2. Subscribe to notify. Put every notification into a queue the update logic reads from.

### 6.2 Mode and arm

1. Send the set-mode-0 command. If reply byte 7 ≠ `00`, the charger still has an armed update from an earlier attempt:
   - wait 12 s and try again;
   - it clears after a 10 s data-phase abort, or after 60 s if the update was armed but never continued.
2. Send the arm command. If the reply bytes 4–7 are `FF FF FF FF`, the charger is busy:
   - Show "Charger busy, waiting…" and **retry every 3 s for up to 60 s**.
   - Right after a reboot the charger refuses for about 10 s while it boots; this is normal.
   - During a charging session it stays refused. Tell the user to stop charging.

### 6.3 Handshake

- Send each frame and wait **2 s** for its reply (normally < 0.1 s).
- **If any reply is missing, restart the handshake from `03 20 20`**, up to 3 attempts.
  - Don't resend only the missing frame: `03 20 20` resets the charger to a clean start.
  - On the bench, the module dropped one `0B` frame in about 40 handshakes; the restart recovered it.
- After `00 CC 03 40 40`, send `CC 00 00 00 00` and wait 200 ms before the first data packet.

### 6.4 Streaming (go-back-N)

```
total      = ceil(fileSize / payload)
next       = 0
rewoundTo  = -1;  rewoundAt = 0
loop:
  for each notification received so far:
     NACK n:
        if n >= total              -> ABORT ("size mismatch")
        if n == rewoundTo and now - rewoundAt < 500 ms -> ignore (stale, see 6.5)
        if n <  next               -> next = n; rewoundTo = n; rewoundAt = now
     EE xx                         -> FAIL (EE AA = timeout, EE EE = error)
  if not connected                 -> FAIL ("disconnected")
  if next < total:
        await write(dataPacket(next))      // write with response, no extra delay
        next++
        continue
  -> end phase (6.6)
```

- **Resend from the NACKed packet onwards (go-back-N), not just that one packet.** The charger drops every packet after a missing one until it arrives.
- A resent packet must carry **exactly the same bytes** as the first time.
- **A write error** (a GATT error that is not a disconnect) means that packet may be lost. Keep going: the charger NACKs it.
- Keep the progress bar based on `next / total`.

### 6.5 NACK handling details

- **The charger repeats a NACK once per second** while the packet it needs is missing, and for as long as nothing new is stored. This keeps going until the 10 s abort.
  - So a lost NACK is not fatal: the next one comes 1 s later.
  - It also means that if the app pauses (backgrounded, busy), it gets a NACK telling it where to resume.
- **Stale NACK:** after going back to packet N, a NACK N that was already on its way can arrive within a few tens of ms. Acting on it again sends packet N twice. That's harmless, but wasted, so ignore NACK N for 500 ms after going back to N.
  - A real repeat (the resent packet was lost again) always comes ≥ 1 s later, so it is never ignored.
- **NACK number ≥ total packets** means the charger expects more bytes than the file has: the size in the `0B` frame was wrong. Abort. The charger then aborts itself after 10 s with `EE AA`.

### 6.6 End phase

1. Send `03 25 25`, and wait up to 6 s for `24 24 24`, `EE xx` or `00 EE NN NN`.
2. On `00 EE NN NN`: set `next = NN NN`, go back to streaming, then send `03 25 25` again. This happens when the last packet was lost.
3. On no reply: send `03 25 25` again, up to 4 times.
4. On a disconnect right after `03 25 25`: the charger most likely passed and is rebooting (it sends `24 24 24` 0.5 s before reset, but the notification can be lost). Treat it as "installing, verifying…" and check the version after reconnecting.
5. On `24 24 24`:
   - Show "Installing… (about 1 minute)" and expect the BLE link to drop.
   - Reconnect after about 50 s; retry the connection every 5 s for up to 3 min.
   - Read the software version with the existing version command to confirm.

### 6.7 Timeouts the charger enforces (app must stay inside them)

| Charger rule | Value |
|---|---|
| Data phase: nothing new stored | 10 s → `EE AA`, partial file deleted |
| Any stage after arm, no progress | 60 s → back to idle |
| NACK repeat interval | 1 s |
| Packet sizes | 1..502 payload, 8..509 frame |

- After a **disconnect in the middle of a transfer**, there is no resume: wait 12 s, reconnect and start again from section 6.2.
- A pause shorter than 10 s is fine: the charger keeps NACKing and the app resumes from the NACK. A 9 s pause was tested and recovered.

---

## 7. Mode 1 (old, acked) – keep only as a fallback

- **Select:** `10 AC E7 01 00 00 00 01` before every update (byte 7 of the reply must be `01`).
- **Data:** `FB 00 24` + 248 bytes. The file remainder goes as 4-byte frames `07 00 24` + 4 bytes, so the file size must be a multiple of 4.
- **Each frame is answered `00 CC`.** Wait for it before sending the next frame.
- **The weakness:** if a single frame or its `00 CC` is lost, the app can't tell which, and the transfer stalls.
  - **Rule:** if no `00 CC` arrives within 2 s, restart the whole update from `03 20 20`. Never resend the frame: if only the `00 CC` was lost, a resend writes the data twice.
  - On the bench this stall happened after 565 frames at a 15 ms interval.
- **Certificate push** (existing 0x88 commands) always uses this mode 1 frame format, whatever the mode setting. Apply the same rule: no `00 CC` within 2 s → restart the cert push.

**Use mode 0 for every firmware update.**

---

## 8. Error messages for the user

| Situation | Message |
|---|---|
| Arm refused for 60 s | "Charger is busy (charging). Stop charging and try again." |
| Handshake failed 3 times | "Could not start the update. Move closer to the charger and retry." |
| `EE AA` / disconnect mid-transfer | "Connection lost during update. Retry." (restart; nothing was installed) |
| `EE EE` | "Update file rejected by the charger." (wrong file or file corrupted) |
| NACK ≥ total | "Update file size mismatch." (app bug: log it) |
| Version unchanged after reboot | "Update not applied." (log it) |

**Nothing is installed unless the charger replied `24 24 24`.** Any failure leaves the old firmware running.

---

## 9. Acceptance tests (run them on a real charger)

The charger firmware passed all of these on hardware. The app should produce the same results.

| Test | Expected |
|---|---|
| Normal update | `24 24 24`, reboot, new version |
| Lose packet 7 / a packet mid-file / 5 in a row | 1 NACK, resend from that packet, completes |
| Damaged packet (bad CRC-16) | NACK, completes |
| Duplicate packets | ignored silently, no NACK, completes |
| Two packets swapped | NACK, completes |
| Last packet lost | `03 25 25` answered NACK, resend, completes |
| App pauses 3 s, 9 s | NACK every 1 s, resume at the NACK, completes |
| App ignores the first NACK(s) | the repeated NACK recovers it |
| App stops for > 10 s | `EE AA`, nothing installed |
| BLE disconnect mid-transfer | charger aborts after 10 s; a fresh update then works |
| Wrong CRC-32 in `0B` | `EE EE` at the end, nothing installed |
| Size in `0B` too small / too large | `EE EE` / NACK ≥ total then `EE AA` |
| Charging session active | arm refused `FF FF FF FF`, session not interrupted |
| Update started right after reboot | arm refused about 10 s, then accepted on retry |
| Payload 175 (MTU 185) | completes |
