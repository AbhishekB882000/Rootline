# BLE firmware update (OTA) protocol, end to end

For: building a laptop simulator of the mobile app that updates a LightSPinAir charger over BLE.

How to read this document. Every statement is tagged:

| Tag | Meaning |
|---|---|
| **[FW]** | Read directly from the charger firmware source |
| **[LOG]** | Observed in your captured logs (log5, log6, log7 and the pasted success log, 722,816-byte image) |
| **[INFER]** | Deduced from [FW]/[LOG], not directly proven |
| **[OPEN]** | Not known. Capture it from the real app before relying on it (see section 12) |

The charger never sees the app's BLE traffic as raw bytes in your logs; it only prints the first 8 bytes of each
packet. Everything the app sends beyond that is reconstructed from what the firmware parses.

---

## 1. Transport

| Item | Value | Source |
|---|---|---|
| Charger role | BLE peripheral (GATT server), advertises, app connects | [FW] |
| Advertised name | `<12 chars of the charger serial number (stored bytes 3..14)>_<last 4 hex chars of the BLE MAC>` | [FW] BLE_Module.c |
| Advertising interval | `AT+QBLEADVPARAM=80,80` (80 x 0.625 ms = 50 ms) | [FW] |
| GATT service | `49535343-FE7D-4AE5-8FA9-9FAFD205E455` (ISSC transparent UART) | [FW] |
| App to charger (WRITE) characteristic | `49535343-8841-43F4-A8D4-ECBE34729BB3` | [FW] module "TX char" setup; [INFER] write char |
| Charger to app (NOTIFY) characteristic | `49535343-1E4D-4BD9-BA61-23C647249616`. Enable notifications on it first | [FW] all replies are sent with `AT+QBLEGATTSNTFY` on this UUID |
| MTU | Module configured to 512; the phone negotiated **517** | [FW] `AT+QBLECFGMTU=512`, [LOG] `+QBLEMTU:<517>` |
| Write type (with / without response) | unknown | [OPEN] |

A 251-byte data packet must go out as **one single GATT write**, so the MTU must be at least 254. The charger does not
reassemble packets that the phone splits across several writes. Your simulator must request a large MTU.

Replies are sent as hex-encoded single notifications, for example `00 CC` is one 2-byte notification.

---

## 2. Packet format

Every app-to-charger packet during an update starts with the same 3-byte header:

```
byte 0   LEN    total length rule below
byte 1   CHK    see below
byte 2   CMD    command / packet type
byte 3.. PAYLOAD
```

* **LEN** for data packets = payload bytes + 3, i.e. the **total packet length** (`FB` = 251 = 3 + 248). [FW][LOG]
* **CHK**
  * For the control packets `03 20 20`, `03 23 23`, `03 25 25` the firmware requires **byte 1 == byte 2**. [FW]
  * For data packets and the `0x21` packet the firmware **does not read byte 1**. [FW]
  * What the app puts there looks like a checksum of bytes 2..end. Observed: `FB FF 24 ...`, `FB B0 24 ...`, and for an
    all-zero data block `FB 24 24 00 00 ...` (byte 1 = 0x24). Both "XOR of bytes 2..end" and "sum of bytes 2..end"
    fit those observations. [LOG][INFER]
  * For the simulator: compute XOR of bytes 2..end (it fits everything observed). The charger will not reject any value.
* **Dispatch filter [FW]:** while an update is armed, the charger forwards a packet to the update handler **only if
  byte 0 is one of `03`, `0B`, `FB`, `CC`, `07`**. Any other first byte is silently discarded. This is why the tail of the
  file is sent in 4-byte pieces (`07 = 4 + 3`): a tail with any other length would be dropped.

---

## 3. Message catalog

### App to charger

| # | Bytes | Meaning | Charger reply (notify) |
|---|---|---|---|
| A1 | `10 AC 41 01 b4 b5 b6 b7` | **ARM firmware update**. Fixed 8-byte command frame. `b4..b7` are echoed (observed `00 00 00 00`) | `10 AC 41 01 b4 b5 b6 b7` (echo) |
| A2 | `03 20 20` | **INIT**: charger deletes any old `app.bin` / `adlcomp.txt` and resets counters | `00 CC` |
| A3 | `0B <chk> 21 ...` | **FILE INFO**: image size and CRC (layout below) | `00 CC` |
| A4 | `03 23 23` | Ready / sync check | `00 CC 03 40 40` |
| A5 | `CC 00 00 00 00 00 00 00` | **START data phase** (moves charger to data state) | `00 00 00 00 00` (observed) |
| A6 | `FB <chk> 24` + 248 data bytes | **DATA, full block** (251 bytes) | `00 CC` |
| A7 | `07 <chk> 24` + 4 data bytes | **DATA, 4-byte tail piece** (7 bytes) | `00 CC` |
| A8 | `03 23 23` | Ready / sync check again (after the last data packet) | `00 CC 03 40 40` |
| A9 | `CC 00 00 00 00 00 00 00` | Continue, again after the last data packet | `00 00 00 00 00` |
| A10 | `03 25 25` | **VERIFY + REBOOT request**: this is the last byte sequence the app sends | see section 8 |

The `[BLE-DL]` lines in your log show packets A2, A3, A4, A5, A8, A9, A10 exactly in this order. [LOG]

### Charger to app (all are notifications on the NOTIFY characteristic)

| Bytes | Meaning |
|---|---|
| `00 CC` | Generic ACK. Sent after INIT, FILE INFO and after **every** data packet |
| `00 CC 03 40 40` | Reply to the `03 23 23` sync check |
| `00 00 00 00 00` | Reply to the `CC 00 ...` start / continue |
| `10 AC 41 01 ...` | Reply to ARM |
| `EE EE` | Failure: CRC mismatch, **or** (new firmware) received more bytes than declared |
| `EE AA` | Failure: transfer timeout (see section 9; delivery is not reliable) |
| `24 24 24` | Intended CRC-pass ACK, but it is **never delivered** (the charger resets first, see section 8) |

---

## 4. FILE INFO packet (A3), byte by byte

Reconstructed from the firmware parser [FW] and your log [LOG]. Only bytes 0..7 were ever printed.

| Byte | Value in your update | Notes |
|---|---|---|
| 0 | `0B` | Matched by the filter and by the handler (`Receive_Value[0] == 0x0B`) |
| 1 | `DB` | Not read by the firmware |
| 2 | `21` | Selector, required (`Receive_Value[2] == 0x21`) |
| 3 | `00` | Not read by the firmware |
| 4 | `00` | Not read |
| 5 | `28` | Not read |
| 6 | `00` | Not read |
| 7..10 | `00 0B 07 80` | **Image size, big-endian** = 722,816 (`0x000B0780`) |
| 11 | ? | Not read; value unknown [OPEN] |
| 12..15 | `E8 2D 29 5C` | **Image CRC-32, big-endian** = 3,895,273,820 (`0xE82D295C`) |

**Open inconsistency [OPEN]:** byte 0 is `0B` (11), but the firmware reads bytes up to index 15, and the CRC check passed in the
success log, so the real packet is at least 16 bytes long. The `LEN` rule from section 2 clearly does not apply to this
packet. Capture one raw copy of this packet from the real app (see section 12) and copy it byte for byte.

The charger stores size and CRC only; it fills the rest of its receive buffer with zeros.

---

## 5. Data phase

* Chunking: the image is cut into **248-byte blocks**, then the remainder into **4-byte pieces**.
  For 722,816 bytes: 2,914 blocks x 248 = 722,672, remainder 144 = **36 x 4-byte pieces**. Total **2,950 data packets**. [LOG]
* The image size must be a multiple of 4 for this scheme to work (a remainder of 1..3 bytes would need a first byte
  of `04`/`05`/`06`, which the filter discards). STM32 images normally are. [INFER]
* Flow control is **stop-and-wait**: the app sends one data packet, waits for the `00 CC` ACK, then sends the next. [INFER]
  Evidence: packet-to-packet gaps are 45 to 135 ms, always multiples of about 15 ms. [LOG]
* Typical pace: 60 to 105 ms per packet, so the full transfer takes about **5 minutes**. [LOG]
* **Resend behaviour of the real app [LOG][INFER]:** if no ACK arrives, the phone sends the **same packet again after about
  800 ms** (observed gaps of 844 ms and 795 ms), and it retries more than once (one packet arrived 3 times, another 5 times,
  both right after a lost ACK or a multi-second charger stall). The firmware cannot prove these were resends, but nothing else explains identical consecutive blocks at those moments.
  The charger has no sequence number, so it cannot tell a resend from the next block; see section 9.
* The first data packet is slower (the filesystem allocates the file): 230 to 300 ms before its ACK. [LOG]
* Data bytes 0x24 as the CMD byte (`byte 2`) is required for every data packet. [FW]
* The charger accepts data packets only after A5 (`CC 00 ...`) has moved it to the data state. [FW]

---

## 6. CRC definition

The charger computes the CRC with the STM32 hardware CRC unit. [FW] stl_util.c:

* polynomial `0x04C11DB7`, initial value `0xFFFFFFFF`
* input reflected, output reflected
* final value XORed with `0xFFFFFFFF`
* the file is fed as 32-bit little-endian words; a last partial word, if any, is padded with `0xFF`

That is the standard **CRC-32 (IEEE 802.3 / zlib `crc32`)**. [INFER from the configuration: it is described in the source as
"fit with PC CRC32"; I could not test it against the original image because that file is not in the workspace.]
For a file whose size is a multiple of 4 (yours is: 722,816):

```python
import zlib
crc = zlib.crc32(open("app.bin", "rb").read()) & 0xFFFFFFFF   # expect 3895273820 for your image
```

Run that on the exact file your app sends. If it prints `3895273820` for the 722,816-byte image, the formula is confirmed.

---

## 7. End-to-end sequence (your successful run, byte by byte)

```
App                                              Charger
 |  (BLE connected, notifications enabled, MTU 517)
 |-- 10 AC 41 01 00 00 00 00 ------------------>|  ARM: update flag = 1, 60 s watchdog starts
 |<-- 10 AC 41 01 00 00 00 00 -----------------|
 |-- 03 20 20 ---------------------------------->|  INIT: delete old app.bin / adlcomp.txt
 |<-- 00 CC -----------------------------------|
 |-- 0B DB 21 00 00 28 00 00 0B 07 80 .. E8 2D 29 5C -->|  FILE INFO: size 722816, CRC 0xE82D295C
 |<-- 00 CC -----------------------------------|
 |-- 03 23 23 ---------------------------------->|
 |<-- 00 CC 03 40 40 --------------------------|
 |-- CC 00 00 00 00 00 00 00 ------------------>|  state = 2 (data phase)
 |<-- 00 00 00 00 00 --------------------------|
 |-- FB FF 24 <248 bytes> --------------------->|  data packet 1 (first write is slow, ~250 ms)
 |<-- 00 CC -----------------------------------|
 |-- FB B0 24 <248 bytes> --------------------->|  data packet 2
 |<-- 00 CC -----------------------------------|
 |      ... 2,914 full blocks ...
 |-- 07 xx 24 <4 bytes> ------------------------>|  tail piece 1
 |<-- 00 CC -----------------------------------|
 |      ... 36 tail pieces; after the last one the charger has exactly 722,816 bytes ...
 |-- 03 23 23 ---------------------------------->|  (charger state = 3, file flushed and closed)
 |<-- 00 CC 03 40 40 --------------------------|
 |-- CC 00 00 00 00 00 00 00 ------------------>|
 |<-- 00 00 00 00 00 --------------------------|
 |-- 03 25 25 ---------------------------------->|  VERIFY + REBOOT request  <== last app packet
 |                                               |  charger: CRC of app.bin == 0xE82D295C ?
 |                                               |  pass -> writes adlcomp.txt, reboots (no notify)
 |  (BLE link drops, charger reboots into the bootloader)
```

After the reboot the bootloader finds `app.bin` plus `adlcomp.txt` on the NAND, erases the application area (about 10 s)
and flashes it, then starts the new firmware (about 15 to 20 s in your success log). [LOG]

---

## 8. How the update ends, and what the app sees

The **last bytes the app sends are `03 25 25`**. [LOG][FW]

On receiving it, the charger computes the CRC of the stored file and compares with the value from the FILE INFO packet:

| Result | Charger action | What the app receives |
|---|---|---|
| CRC equal | Log `CRC Verification Pass`, write `adlcomp.txt` (new firmware), wait 100 ms, **reset the MCU** | **Nothing.** The intended `24 24 24` ACK is queued but the reset happens before it is sent. In your success log no notification follows. The BLE link just drops. |
| CRC different (or file missing: computed CRC is 0) | Delete the image, clear state | `EE EE` |

**So there is no completion byte.** A successful update is recognised only by:
1. `03 25 25` was sent, and
2. the BLE connection is then lost (the charger rebooted), and
3. optionally, the app reconnects after about 20 to 40 s and reads the firmware version with its usual version command
   to confirm the new version is running.

A simulator should treat "disconnect within a few seconds of `03 25 25` with no `EE EE`" as success.

---

## 9. Error handling, timeouts and abort rules

| Situation | Charger behaviour |
|---|---|
| CRC mismatch at `03 25 25` | Reply `EE EE`; delete `app.bin` and `adlcomp.txt`; leave update state |
| **More bytes than declared (new firmware)** | At the first packet that would pass the declared size: the packet is **not written**, partial file deleted, state reset, reply `EE EE` |
| Packet length byte < 4 (new firmware) | Same as above (aborts) |
| No update packet for **60 s** (any stage after ARM) | Watchdog aborts: deletes the partial file if any data arrived, clears state. Charger returns to normal |
| In-band 10 s check | Only evaluated when some other packet arrives while armed; replies `EE AA` then. Not reliable to count on |
| Late/lost ACK, phone resends | The resent copy is **written again** (no sequence number). Result: byte count passes the declared size, which (new firmware) now aborts with `EE EE`. Old firmware wrote the corrupt data and the CRC failed |
| Charger busy (gun charging) | The `0x41` ARM does **not** check this. (The separate `0x88` FTP/cert ARMs do and answer `FF FF FF FF`) |

During an update the charger now also pauses MQTT and answers a rejected ACK notification by sending it once more,
to reduce lost ACKs. These changes are in the merged firmware only; the NAND_Debug / Debug builds contain them.

---

## 10. Charger-side state machine [FW]

`BLE_Software_download_initiated`:

| State | Entered by | Accepts |
|---|---|---|
| 0 idle | boot, any abort / failure / watchdog | normal `10 AC ...` commands only |
| 1 armed | A1 `10 AC 41 01 ...` | `03 20 20` (A2), `0B .. 21` (A3), `03 23 23` (A4), `CC ..` (A5) |
| 2 data | A5 (`CC 00 ...`) | data packets (`FB`/`07`, CMD `0x24`), plus A4 / A5 / A10 |
| 3 complete | received bytes == declared size | A4, A5 (returns to 2), A10 |

A10 (`03 25 25`) is handled in any non-zero state.

---

## 11. Simulator checklist

1. Scan for the charger name (section 1), connect, request MTU >= 254 (ask for 517), enable notifications on the NOTIFY
   characteristic.
2. Send the ARM frame A1 and wait for the echo.
3. Send A2 and wait for `00 CC`. Send A3 (copy the real packet, section 4) and wait for `00 CC`.
4. Send A4, wait for `00 CC 03 40 40`. Send A5, wait for `00 00 00 00 00`.
5. For every 248-byte block, then every 4-byte tail piece: build `LEN CHK 24 data`, write once, **wait for `00 CC`**
   before the next packet. Use a resend timeout of at least 3 to 5 s (the real app uses about 800 ms, which is what causes
   duplicate packets; the charger's pause of MQTT should make late ACKs rare).
6. Send A4 and A5 again, then `03 25 25`.
7. Expect either the connection to drop (success) or `EE EE` (failure).

Suggested simulator tests (each is a real failure mode seen on the charger):

* **Normal run**: full transfer, expect the link to drop after `03 25 25`.
* **Duplicate packet injection**: resend one packet, expect `EE EE` and the file deleted (new firmware).
* **Wrong CRC in A3**: expect `EE EE` at the end.
* **Stall**: stop sending mid-way for 60 s, expect the charger to abort and a later fresh ARM to work.
* **ACK loss**: ignore an ACK on purpose to see how the firmware handles a resend.

Minimal reference sketch (Python with `bleak`):

```python
import asyncio, zlib
from bleak import BleakClient

WRITE  = "49535343-8841-43f4-a8d4-ecbe34729bb3"
NOTIFY = "49535343-1e4d-4bd9-ba61-23c647249616"

def xor(b): 
    r = 0
    for x in b: r ^= x
    return r

def ctl(code):                      # 03 20 20 / 03 23 23 / 03 25 25
    return bytes([0x03, code, code])

def data_pkt(chunk):                # FB .. 24 <248>  or  07 .. 24 <4>
    body = bytes([0x24]) + chunk
    return bytes([len(chunk) + 3, xor(body)]) + body

async def run(addr, image):
    acks = asyncio.Queue()
    async with BleakClient(addr) as c:
        await c.start_notify(NOTIFY, lambda _, d: acks.put_nowait(bytes(d)))
        async def send(pkt, expect=None, t=5):
            await c.write_gatt_char(WRITE, pkt, response=True)       # write type: see section 1
            if expect is not None:
                r = await asyncio.wait_for(acks.get(), t)
                assert r.startswith(expect), r.hex()
        await send(bytes.fromhex("10AC410100000000"), bytes.fromhex("10AC4101"))
        await send(ctl(0x20), b"\x00\xCC")
        info = bytes.fromhex("0BDB2100 00 28 00")                    # bytes 0..6 as seen in the log
        info += len(image).to_bytes(4, "big") + b"\x00" + (zlib.crc32(image) & 0xFFFFFFFF).to_bytes(4, "big")
        await send(info, b"\x00\xCC")                                # byte 11 and byte 1 are [OPEN]
        await send(ctl(0x23), b"\x00\xCC\x03\x40\x40")
        await send(bytes.fromhex("CC00000000000000"), b"\x00\x00\x00\x00\x00")
        n = len(image) - len(image) % 248
        for i in range(0, n, 248):  await send(data_pkt(image[i:i+248]), b"\x00\xCC")
        for i in range(n, len(image), 4): await send(data_pkt(image[i:i+4]), b"\x00\xCC")
        await send(ctl(0x23), b"\x00\xCC\x03\x40\x40")
        await send(bytes.fromhex("CC00000000000000"), b"\x00\x00\x00\x00\x00")
        await c.write_gatt_char(WRITE, ctl(0x25), response=True)     # then expect a disconnect
```

---

## 12. Open items: capture these from the real app before trusting the simulator

1. **The exact A3 (FILE INFO) packet**, all bytes. The most reliable way is a BLE sniffer or the phone's "Bluetooth HCI snoop log".
   Alternatively add one temporary `printf` of all 16 bytes of `Receive_Value` at the `selector 0x21` print in `Command_Parser.c`.
2. **How byte 1 (CHK) is computed** for data packets and for A3. Take two or three raw data packets and compare with
   XOR vs sum of bytes 2..end. The charger does not enforce it, so a wrong guess is harmless for now.
3. **Write type** (with or without response) and the **connection interval** the phone uses.
4. **Whether the app ever sends anything after `03 25 25`**, and what its own completion screen waits for (disconnect, a reconnect, or a version read).
5. **The app's ACK timeout and retry count**, so the simulator can reproduce the real resend behaviour. Observed: about 800 ms, at least 4 attempts.
6. **How the app splits a file whose size is not a multiple of 4.**
