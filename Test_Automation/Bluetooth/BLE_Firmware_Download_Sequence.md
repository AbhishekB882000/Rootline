# BLE Firmware Download Sequence (for the App team)

End-to-end sequence the mobile app must follow to update LightSPinAir charger firmware over BLE. This is the acknowledged (standard) flow: every data packet is followed by an ACK from the charger before the next packet is sent.

---

## 1. Transport

| Item | Value |
|---|---|
| Charger role | BLE peripheral (GATT server), advertises, app connects |
| Advertised name | `<12 chars of charger serial (bytes 3..14)>_<last 4 hex chars of BLE MAC>` |
| Advertising interval | 50 ms (80 x 0.625 ms) |
| GATT service UUID | `49535343-FE7D-4AE5-8FA9-9FAFD205E455` |
| Write characteristic (App -> Charger) | `49535343-8841-43F4-A8D4-ECBE34729BB3` |
| Notify characteristic (Charger -> App) | `49535343-1E4D-4BD9-BA61-23C647249616` |
| MTU | Request >= 254 (negotiated 517 in field) |

- Enable notifications on the Notify characteristic before sending anything.
- Each data packet (251 bytes) must be one single GATT write. The charger does NOT reassemble packets split across writes.
- Charger replies are hex-encoded single notifications (for example `00 CC` is one 2-byte notification).

---

## 2. Packet format

Every app-to-charger packet during an update starts with a 3-byte header:

```
byte 0   LEN    total packet length (header + payload)
byte 1   CHK    checksum (XOR of bytes 2..end)
byte 2   CMD    command / packet type
byte 3.. PAYLOAD
```

- `LEN` = payload bytes + 3. For a 248-byte data block LEN = `FB` (251). For a 4-byte tail piece LEN = `07` (7).
- `CHK` for data packets: XOR of bytes 2..end. The charger does not reject any value here, but include a correct XOR.
- Allowed first bytes during an update: `03`, `0B`, `FB`, `CC`, `07`. Anything else is silently discarded. This is why the tail of the image is sent in 4-byte pieces.

---

## 3. Message catalog

### App -> Charger

| # | Bytes | Meaning | Charger reply |
|---|---|---|---|
| A1 | `10 AC 41 01 b4 b5 b6 b7` | ARM firmware update. Fixed 8-byte frame; `b4..b7` are echoed (use `00 00 00 00`) | `10 AC 41 01 b4 b5 b6 b7` (echo) |
| A2 | `03 20 20` | INIT: charger deletes any old `app.bin` / `adlcomp.txt` and resets counters | `00 CC` |
| A3 | `0B <chk> 21 ...` | FILE INFO: image size and CRC (layout in section 4) | `00 CC` |
| A4 | `03 23 23` | Ready / sync check | `00 CC 03 40 40` |
| A5 | `CC 00 00 00 00 00 00 00` | START data phase | `00 00 00 00 00` |
| A6 | `FB <chk> 24` + 248 data bytes | DATA, full block (251 bytes) | `00 CC` |
| A7 | `07 <chk> 24` + 4 data bytes | DATA, 4-byte tail piece (7 bytes) | `00 CC` |
| A8 | `03 23 23` | Sync check after the last data packet | `00 CC 03 40 40` |
| A9 | `CC 00 00 00 00 00 00 00` | Continue after the last data packet | `00 00 00 00 00` |
| A10 | `03 25 25` | VERIFY + REBOOT. Last packet the app sends | see section 7 |

### Charger -> App (notifications)

| Bytes | Meaning |
|---|---|
| `00 CC` | Generic ACK. Sent after INIT, FILE INFO and after every data packet |
| `00 CC 03 40 40` | Reply to the `03 23 23` sync check |
| `00 00 00 00 00` | Reply to the `CC 00 ...` start / continue |
| `10 AC 41 01 ...` | Echo reply to ARM |
| `EE EE` | Failure (CRC mismatch, or received more bytes than declared) |
| `EE AA` | Failure (transfer timeout) |

---

## 4. FILE INFO packet (A3)

16 bytes total:

| Byte | Value (example) | Meaning |
|---|---|---|
| 0 | `0B` | Fixed header byte |
| 1 | `<chk>` | Not read by the charger |
| 2 | `21` | Selector (required) |
| 3..6 | `00 00 28 00` | Fixed/unused fields |
| 7..10 | size, big-endian | Image size in bytes (example: `00 0B 07 80` = 722,816) |
| 11 | `00` | Padding |
| 12..15 | CRC32, big-endian | Image CRC-32 (example: `E8 2D 29 5C`) |

The charger stores size and CRC only; the rest of its receive buffer is zeroed.

---

## 5. Data phase

- Cut the image into 248-byte blocks, then the remainder into 4-byte pieces.
  - Example (722,816 bytes): 2,914 blocks x 248 = 722,672, remainder 144 = 36 x 4-byte pieces. Total 2,950 data packets.
- The image size must be a multiple of 4 (STM32 images normally are).
- Flow control is strict stop-and-wait: send one data packet, wait for `00 CC`, then send the next.
- Every data packet must have CMD byte (`byte 2`) = `0x24`.
- The charger accepts data packets only after A5 (`CC 00 ...`) has moved it to the data state.
- The first data packet is slower (filesystem allocates the file): expect 230-300 ms before its ACK. Subsequent packets: 60-105 ms each. Full transfer ~5 minutes for a ~720 KB image.

---

## 6. CRC-32 definition

Standard CRC-32 (IEEE 802.3 / zlib `crc32`):

- Polynomial `0x04C11DB7`, initial value `0xFFFFFFFF`
- Input reflected, output reflected
- Final value XORed with `0xFFFFFFFF`
- File fed as 32-bit little-endian words; last partial word padded with `0xFF` (not needed when size is a multiple of 4)

```python
import zlib
crc = zlib.crc32(open("app.bin", "rb").read()) & 0xFFFFFFFF
```

Put this value into bytes 12..15 of the FILE INFO packet (big-endian).

---

## 7. How the update ends

The last bytes the app sends are `03 25 25`. On receipt the charger computes the CRC of the stored file and compares it with the value from FILE INFO:

| Result | Charger action | What the app sees |
|---|---|---|
| CRC equal | Write `adlcomp.txt`, wait 100 ms, reset the MCU | Nothing. BLE link drops as the charger reboots. |
| CRC different (or file missing) | Delete the image, clear state | `EE EE` |

There is no completion notification. A successful update is recognised by:

1. `03 25 25` was sent, and
2. the BLE connection is lost within a few seconds (charger rebooted), and
3. optionally, the app reconnects after ~20-40 s and reads the firmware version to confirm.

After reboot the bootloader finds `app.bin` plus `adlcomp.txt`, erases the application area (~10 s) and flashes it, then starts the new firmware (~15-20 s).

---

## 8. End-to-end sequence

```
App                                              Charger
 |  (BLE connected, notifications enabled, MTU >= 254)
 |-- 10 AC 41 01 00 00 00 00 ------------------>|  ARM
 |<-- 10 AC 41 01 00 00 00 00 ------------------|
 |-- 03 20 20 ---------------------------------->|  INIT
 |<-- 00 CC ------------------------------------|
 |-- 0B DB 21 00 00 28 00 00 <size4> 00 <crc4> ->|  FILE INFO
 |<-- 00 CC ------------------------------------|
 |-- 03 23 23 ---------------------------------->|  SYNC
 |<-- 00 CC 03 40 40 ---------------------------|
 |-- CC 00 00 00 00 00 00 00 ------------------>|  START data phase
 |<-- 00 00 00 00 00 ---------------------------|
 |-- FB <chk> 24 <248 bytes> ------------------->|  data packet 1 (first ACK ~250 ms)
 |<-- 00 CC ------------------------------------|
 |-- FB <chk> 24 <248 bytes> ------------------->|  data packet 2
 |<-- 00 CC ------------------------------------|
 |      ... all full blocks ...
 |-- 07 <chk> 24 <4 bytes> --------------------->|  tail piece 1
 |<-- 00 CC ------------------------------------|
 |      ... all 4-byte tail pieces ...
 |-- 03 23 23 ---------------------------------->|  SYNC (post-data)
 |<-- 00 CC 03 40 40 ---------------------------|
 |-- CC 00 00 00 00 00 00 00 ------------------>|
 |<-- 00 00 00 00 00 ---------------------------|
 |-- 03 25 25 ---------------------------------->|  VERIFY + REBOOT (last app packet)
 |  (BLE link drops on success; EE EE on CRC failure)
```

---

## 9. State machine (charger side, for reference)

| State | Entered by | Accepts |
|---|---|---|
| 0 idle | boot, abort, failure, watchdog | normal `10 AC ...` commands only |
| 1 armed | A1 (`10 AC 41 01 ...`) | A2, A3, A4, A5 |
| 2 data | A5 (`CC 00 ...`) | data packets (`FB`/`07`, CMD `0x24`), plus A4 / A5 / A10 |
| 3 complete | received bytes == declared size | A4, A5 (returns to 2), A10 |

A10 (`03 25 25`) is handled in any non-zero state.

---

## 10. App implementation checklist

1. Scan for the charger name, connect, request MTU >= 254, enable notifications on the Notify characteristic.
2. Send A1 (ARM) and wait for the 8-byte echo.
3. Send A2 (`03 20 20`) and wait for `00 CC`.
4. Send A3 (FILE INFO) with the image size and CRC-32 (big-endian). Wait for `00 CC`.
5. Send A4 (`03 23 23`) and wait for `00 CC 03 40 40`.
6. Send A5 (`CC 00 ...`) and wait for `00 00 00 00 00`.
7. For every 248-byte block, then every 4-byte tail piece:
   - Build `LEN | CHK | 24 | data`.
   - Write once as a single GATT write.
   - Wait for `00 CC` before sending the next packet.
8. Send A4 and A5 again (same as steps 5 and 6).
9. Send A10 (`03 25 25`).
10. Treat "BLE disconnect within a few seconds, no `EE EE`" as success. Reconnect after ~30 s and confirm the firmware version if desired.

---

## 11. Timeouts

- If the charger receives no update packet for 60 seconds at any stage after ARM, it aborts the update and deletes the partial file. The app must then restart the sequence from step 1.
- Recommended app-side ACK wait: 3-5 s per data packet.
