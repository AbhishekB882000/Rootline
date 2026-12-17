# SpinAir LC – BLE firmware update: guide for Python test scripts

**Audience:** the validation team, adding BLE firmware update (mode 0 and mode 1) and its error-case tests to their own Python test scripts.
**Firmware:** SD 35.32.10.2 / NAND 35.39.5.2 (SpinAir LC, FC41D and FCM266D BLE modules).
**What you get:**
- the protocol;
- working Python building blocks (library `bleak`, tested on Windows 11);
- the sender logic;
- every error-case test we ran on hardware, with how to cause the fault and what the charger must do.

---

## 1. Setup

```
pip install bleak
```

| Item | Value |
|---|---|
| Service UUID | `49535343-fe7d-4ae5-8fa9-9fafd205e455` |
| Write characteristic (PC → charger) | `49535343-8841-43f4-a8d4-ecbe34729bb3`, **write with response only** |
| Notify characteristic (charger → PC) | `49535343-1e4d-4bd9-ba61-23c647249616` |
| MTU | 512 on Windows (negotiated automatically); read `client.mtu_size` |
| Max frame | 509 bytes → payload up to 502 bytes |

**Keep the charger's serial log (Docklight) running during every test.** The pass/fail lines in section 8 come from it.

---

## 2. Speed: ask Windows for a 15 ms connection interval

Windows connects with a 60 ms connection interval. Every write waits for the module's write response, so each packet costs about 2–3 intervals:

| Interval | Per 509-byte packet | 712 KB transfer |
|---|---|---|
| 60 ms (Windows default) | 132 ms | 188 s |
| 15 ms (requested) | 36 ms | 51 s |

Windows 11 lets a program request the faster setting (`bleak` installs the `winrt` packages it needs):

```python
from winrt.windows.devices.bluetooth import BluetoothLEPreferredConnectionParameters as Pref

async def request_fast_interval(client):
    dev = client._backend._requester                 # WinRT BluetoothLEDevice (bleak on Windows)
    before = dev.get_connection_parameters().connection_interval * 1.25
    dev.request_preferred_connection_parameters(Pref.throughput_optimized)
    await asyncio.sleep(1.0)
    after = dev.get_connection_parameters().connection_interval * 1.25
    print(f"connection interval {before:.2f} ms -> {after:.2f} ms")
```

- Call it right after connecting. Log both values: "after" should read 15.00 ms.
- `_backend._requester` is internal to bleak (checked on bleak 3.1). Re-check it after upgrading bleak.

---

## 3. Frames and checksums

All values are little-endian, **except the size and CRC-32 in the `0B` frame, which are big-endian.**

```python
import asyncio, binascii, time, zlib

HEADER, CRC_LEN, MAX_PAYLOAD = 5, 2, 502
ACK, PASS = b"\x00\xCC", b"\x24\x24\x24"

def crc16(data: bytes) -> int:
    """CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF. crc16(b'123456789') == 0x29B1"""
    return binascii.crc_hqx(data, 0xFFFF)

def file_crc32(data: bytes) -> int:
    """What the charger computes: CRC-32 (zlib) over the file padded with 0xFF to a multiple of 4."""
    return zlib.crc32(data + b"\xFF" * ((-len(data)) % 4)) & 0xFFFFFFFF

def cmd(c: int, sub: int, value: int = 0) -> bytes:           # 8-byte settings frame
    return bytes([0x10, 0xAC, c, sub]) + value.to_bytes(4, "big")

def size_frame(size: int, crc: int) -> bytes:                 # 16 bytes, size and CRC big-endian
    return bytes([0x0B, 0x00, 0x21, 0, 0, 0, 0]) + size.to_bytes(4, "big") + b"\x00" + crc.to_bytes(4, "big")

def packet(n: int, payload: bytes) -> bytes:                  # mode 0 data packet
    length = len(payload) + HEADER + CRC_LEN
    f = bytes([length & 0xFF, length >> 8, 0x24, n & 0xFF, (n >> 8) & 0xFF]) + payload
    c = crc16(f)
    return f + bytes([c & 0xFF, c >> 8])

def is_ack(d):  return d[:2] == ACK
def is_nack(d): return len(d) == 4 and d[0] == 0x00 and d[1] == 0xEE
def nack_no(d): return d[2] | (d[3] << 8)
def is_fail(d): return len(d) == 2 and d[0] == 0xEE       # EE EE = error, EE AA = timeout

# self-checks
assert crc16(b"123456789") == 0x29B1
assert packet(5, bytes([1, 2, 3, 4])).hex() == "0b0024050001020304fbfd"
```

Example: `LightSPinAir_v500_10.1.bin` = 711904 bytes, `file_crc32` = `0x677A57BE` → `size_frame` = `0B 00 21 00 00 00 00 00 0A DC E0 00 67 7A 57 BE`.

---

## 4. Protocol

### 4.1 Commands

| Step | PC sends | Charger replies |
|---|---|---|
| Read mode | `10 AC E7 00 00 00 00 00` | `10 AC E7 00 00 00 00 MM` |
| Set mode 0 / mode 1 | `10 AC E7 01 00 00 00 00` / `…01` | `10 AC E7 01 00 00 00 MM` (MM = mode in force) |
| Arm | `10 AC 41 01 00 00 00 00` | same echo = armed · `10 AC 41 01 FF FF FF FF` = refused (charging / booting) |
| Start | `03 20 20` | `00 CC` |
| Size + CRC-32 | `size_frame(size, crc)` | `00 CC` |
| Ready | `03 23 23` | `00 CC 03 40 40` |
| Begin data | `CC 00 00 00 00` | none |
| Data (mode 0) | `packet(n, payload)` | none if good · `00 EE NN NN` NACK |
| Data (mode 1) | `FB 00 24` + 248 bytes, or `07 00 24` + 4 bytes | `00 CC` per frame |
| End | `03 25 25` | `24 24 24` pass → reboot · `EE EE` fail · `00 EE NN NN` bytes missing (mode 0) |

### 4.2 Charger rules your tests will check

| Rule | Value |
|---|---|
| Good mode 0 packet | stored, **no reply** |
| Bad CRC-16, or packet number > expected | `00 EE <expected>` |
| Packet number < expected (duplicate) | dropped silently, no NACK |
| Nothing stored for ≥ 1 s | `00 EE <expected>`, repeated every 1 s |
| NACK rate | at most 1 per second |
| Nothing stored for 10 s | `EE AA`, partial file deleted |
| Packet past the size in `0B` | `EE EE` |
| No progress at any stage after arm | back to idle after 60 s |
| Mode change while armed | ignored; the reply shows the old mode |
| Arm while charging / within ~10 s of boot | `FF FF FF FF` |
| Mode after boot | always 0 |

---

## 5. Building blocks

### 5.1 Link with a notification queue

```python
from bleak import BleakClient

WRITE_UUID  = "49535343-8841-43f4-a8d4-ecbe34729bb3"
NOTIFY_UUID = "49535343-1e4d-4bd9-ba61-23c647249616"

class Link:
    def __init__(self, address):
        self.address, self.rx, self.connected = address, asyncio.Queue(), False

    async def connect(self):
        self.client = BleakClient(self.address, disconnected_callback=lambda _: self._lost())
        await self.client.connect()
        self.connected = True
        await self.client.start_notify(NOTIFY_UUID, lambda _, d: self.rx.put_nowait(bytes(d)))
        await request_fast_interval(self.client)
        return self.client.mtu_size

    def _lost(self):
        self.connected = False

    async def write(self, data: bytes):
        await asyncio.wait_for(self.client.write_gatt_char(WRITE_UUID, data, response=True), 10.0)

    async def expect(self, match, timeout):
        """First notification for which match(d) is true, else None. Others are logged and dropped."""
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            try:
                d = await asyncio.wait_for(self.rx.get(), left)
            except asyncio.TimeoutError:
                return None
            if match(d):
                return d
            print("RX (ignored)", d.hex(" "))
        return None

    def poll(self):
        out = []
        while not self.rx.empty():
            out.append(self.rx.get_nowait())
        return out
```

### 5.2 Mode, arm (with retry), handshake (with restart)

```python
async def set_mode(link, mode):
    await link.write(cmd(0xE7, 0x01, mode))
    r = await link.expect(lambda d: d[:4] == bytes([0x10, 0xAC, 0xE7, 0x01]), 3)
    return None if r is None else r[7]

async def arm_when_ready(link, wait_s=60):
    """Right after a reboot the charger refuses for ~10 s (gun BOOTING). Retry every 3 s."""
    end = time.monotonic() + wait_s
    while True:
        await link.write(cmd(0x41, 0x01))
        r = await link.expect(lambda d: d[:4] == bytes([0x10, 0xAC, 0x41, 0x01]), 3)
        if r is None:
            return None                                   # no reply
        if r[4:8] != b"\xFF\xFF\xFF\xFF":
            return True                                   # armed
        if time.monotonic() > end:
            return False                                  # still refused: charging
        await asyncio.sleep(3)

async def handshake(link, size, crc, attempts=3):
    """A missing reply restarts from 03 20 20 (resets the charger cleanly). The module can
    drop one handshake frame now and then; this recovers it."""
    for _ in range(attempts):
        for frame in (b"\x03\x20\x20", size_frame(size, crc), b"\x03\x23\x23"):
            await link.write(frame)
            if await link.expect(is_ack, 2.0) is None:
                break
        else:
            await link.write(b"\xCC\x00\x00\x00\x00")
            await asyncio.sleep(0.2)
            return True
    return False
```

### 5.3 Mode 0 sender (go-back-N) with fault-injection hooks

```python
STALE_NACK_S = 0.5

async def stream_mode0(link, data, payload=502, inject=None, ignore_nacks=0, stop_after=None):
    """
    inject(n, frame) -> list of items to send instead of packet n (first time only):
        bytes = write it, float = pause that many seconds, [] = drop the packet.
    ignore_nacks: act as if the first N NACKs were lost.
    stop_after: stop sending at this packet number (for abort tests).
    Returns (outcome, info dict).
    """
    total = (len(data) + payload - 1) // payload
    nxt, sent, rewinds, injected, nacks = 0, 0, 0, set(), []
    rewound_to, rewound_at, t0 = -1, 0.0, time.monotonic()

    while True:
        for d in link.poll():
            if is_nack(d):
                n = nack_no(d)
                nacks.append((round(time.monotonic() - t0, 3), n))
                if ignore_nacks > 0:
                    ignore_nacks -= 1
                    continue
                if n >= total:
                    return "NACK_PAST_END", dict(packet=n, total=total)
                if n == rewound_to and time.monotonic() - rewound_at < STALE_NACK_S:
                    continue                                  # sent before our resend arrived
                if n < nxt:
                    nxt, rewinds = n, rewinds + 1
                    rewound_to, rewound_at = n, time.monotonic()
            elif is_fail(d):
                return "FAIL_EE", dict(code=d[1], sent=sent, rewinds=rewinds, nacks=nacks)
        if not link.connected:
            return "DISCONNECTED", dict(sent=sent)
        if stop_after is not None and nxt >= stop_after:
            return "STOPPED", dict(sent=sent, nacks=nacks)

        if nxt < total:
            frame = packet(nxt, data[nxt * payload:(nxt + 1) * payload])
            items = [frame]
            if inject and nxt not in injected:
                injected.add(nxt)
                items = inject(nxt, frame)
            for it in items:
                if isinstance(it, (int, float)):
                    await asyncio.sleep(it)
                else:
                    await link.write(it)
                    sent += 1
            nxt += 1
            continue

        for _ in range(4):                                   # end phase
            await link.write(b"\x03\x25\x25")
            r = await link.expect(lambda d: d == PASS or is_fail(d) or is_nack(d), 6)
            if r is None and not link.connected:
                return "PASS_NO_REPLY", dict(sent=sent)       # charger is probably rebooting
            if r == PASS:
                dt = time.monotonic() - t0
                return "PASS", dict(sent=sent, packets=total, rewinds=rewinds, seconds=round(dt, 1),
                                    KB_per_s=round(len(data) / 1024 / dt, 2), nacks=nacks)
            if r is not None and is_fail(r):
                return "FAIL_EE", dict(code=r[1], sent=sent, rewinds=rewinds, nacks=nacks)
            if r is not None and is_nack(r):
                n = nack_no(r)
                if n >= total:
                    return "NACK_PAST_END", dict(packet=n, total=total)
                nxt, rewinds = n, rewinds + 1
                break                                         # resend from n, then 03 25 25 again
        else:
            return "TIMEOUT", dict(detail="no reply to 03 25 25")
```

**Important for pause tests:** inject a pause **without** the packet (`[3.0]`, not `[3.0, frame]`). The sender then resumes only when the charger's NACK tells it where, which is what the test checks.

### 5.4 Mode 1 sender

```python
async def stream_mode1(link, data):
    """FB 00 24 + 248 bytes, remainder as 07 00 24 + 4 bytes. File size must be a multiple of 4.
    No 00 CC within 2 s = stall: mode 1 cannot recover (restart the whole update)."""
    pos, frames = 0, 0
    while pos < len(data):
        chunk = 248 if len(data) - pos >= 248 else 4
        hdr = bytes([0xFB if chunk == 248 else 0x07, 0x00, 0x24])
        await link.write(hdr + data[pos:pos + chunk])
        if await link.expect(is_ack, 2.0) is None:
            return "STALLED", dict(frame=frames, bytes=pos)
        pos, frames = pos + chunk, frames + 1
    await link.write(b"\x03\x25\x25")
    r = await link.expect(lambda d: d == PASS or is_fail(d), 6)
    return ("PASS" if r == PASS else "FAIL"), dict(frames=frames)
```

### 5.5 One full update

```python
async def update(address, path, mode=0, crc=None):
    data = open(path, "rb").read()
    link = Link(address)
    mtu = await link.connect()
    payload = min(MAX_PAYLOAD, mtu - 3 - HEADER - CRC_LEN)
    assert await set_mode(link, mode) == mode
    assert await arm_when_ready(link) is True
    assert await handshake(link, len(data), file_crc32(data) if crc is None else crc)
    return await (stream_mode0(link, data, payload) if mode == 0 else stream_mode1(link, data))
```

---

## 6. Running tests without installing every time

To run error-case tests without reinstalling and rebooting after each one, send a **deliberately wrong CRC-32** in the `0B` frame (`file_crc32(data) ^ 0x5A5A5A5A`):

- the charger receives the whole file;
- at `03 25 25` it replies `EE EE` and installs nothing;
- its serial log still prints the CRC it **calculated**. If that equals the real `file_crc32` of your file, the transfer and the recovery were byte-perfect.

```
CRC Verification Fail - calculated 1736071102, expected 1025510884
                                   ^ 0x677A57BE = real CRC of the file -> transfer correct
```

For tests that do install, wait about 50 s after `24 24 24`, then reconnect:
- install ≈ 20 s;
- app boot and BLE ≈ 20 s;
- gun BOOTING → AVAILABLE ≈ 10 s.

`arm_when_ready()` absorbs any remaining boot time.

If a test fails or aborts mid-transfer, **wait 65 s before the next test**, so the charger's 60 s watchdog returns it to idle.

---

## 7. Test cases (all passed on hardware)

`k` is the packet number where the fault is injected. Total for the 712 KB file at 502 bytes = 1419 packets.

| # | Test | How to cause it | Pass criteria |
|---|---|---|---|
| 1 | Mode command | `set_mode(1)`, read, `set_mode(0)` | replies 1, 1, 0 |
| 2 | Mode locked while armed | arm, then `set_mode(1)`, handshake, send nothing | mode reply stays 0; NACK every ~1 s; `EE AA` after ~10 s |
| 3 | Silence mid-transfer | `stop_after=10`, wait 15 s | NACK 10 at ~1, 2, … 9 s; `EE AA` at ~10 s |
| 4 | Wrong CRC-32 | `0B` with CRC ^ 1 | full transfer, then `EE EE`; nothing installed |
| 5 | Size too small | `0B` size = real − 600 | `EE EE` (packet past the end) |
| 6 | Size too large | `0B` size = real + 1000 | `03 25 25` → NACK = total (past end); then `EE AA` |
| 7 | BLE disconnect | `stop_after=20`, disconnect, wait 13 s, full update | charger aborts silently; fresh update passes |
| 8 | One packet lost | `inject=lambda n,f: [] if n==7 else [f]` | 1 NACK 7; completes |
| 9 | Packet lost mid-file | drop `k = total//2` | first NACK = k; ≤ 3 extra frames; completes |
| 10 | 5 lost in a row | drop 5 ≤ n < 10 | at most 2 NACKs in the first second; completes |
| 11 | Damaged packet | flip one payload byte of packet 4 (keep the old CRC) | NACK 4; completes |
| 12 | Duplicates | every 5th packet sent twice: `[f, f]` | **no** NACK; completes |
| 13 | Swapped order | at n = 6 send `[packet(7), f]` | NACK 6; completes |
| 14 | Last packet lost | drop `total−1` | `03 25 25` → NACK last; resend; completes |
| 15 | Garbage frames | random bytes, short / truncated frames between packets | ignored or NACKed; completes |
| 16 | Variable payload | random size 1..502 per packet (track each packet's offset) | completes |
| 17 | Small MTU | payload 175 | completes |
| 18 | Fast pace | `await asyncio.sleep(0.010)` between packets | completes, 0 NACKs |
| 19 | App pauses 3 s | at k: `[3.0]` | NACK k 2–4 times ~1 s apart; resume at k; 0 extra frames; completes |
| 20 | App pauses 9 s | at k: `[9.0]` | about 8 NACKs, **no** `EE AA`; completes |
| 21 | Skip then pause | drop k; at k+1 `[f, 3.0]` | NACK k repeated; completes, 1 extra frame |
| 22 | First NACK lost (streaming) | drop k, `ignore_nacks=1` | repeat NACK k about 1.0 s later; completes (~1 s of extra frames) |
| 23 | Two NACKs lost (paused) | at k `[4.0]`, `ignore_nacks=2` | acts on the 3rd NACK; completes, 0 extra frames |
| 24 | Mode 1 full update | `update(mode=1)` | completes (may stall rarely; see section 9) |
| 25 | Normal update | `update(mode=0)` | `24 24 24`; reboot; new version |
| 26 | Charging (manual) | start a charging session, then arm | `FF FF FF FF` for the whole session; session not interrupted |
| 27 | Arm right after boot | arm within 10 s of BLE coming up | refused, then accepted on retry within ~10 s |

"Completes" means `PASS` with the correct CRC, or, with the wrong-CRC trick, `EE EE` with the calculated CRC equal to the real file CRC.

---

## 8. Charger serial log lines to check

| Line | Meaning |
|---|---|
| `BLE baud 1500000 detected` | module UART at 1.5 Mbaud (boot) |
| `[BLE-DL] 0xE7: update mode 0` | mode set |
| `[BLE-DL: ARM rejected - gun busy (charging)]` | arm refused; also shown while booting |
| `[BLE-DL] 0xCC header matched -> dl_init=2, frames: mode 0 …` | data phase started |
| `AT+QBLEGATTSNTFY=…,4,00EE<lo><hi>` | NACK sent (packet number little-endian, e.g. `C502` = 709) |
| `[BLE-DL] 03 25 25: X / Y bytes, mode 0, frames lost to a full queue 0` | end received; the queue-loss count must be 0 |
| `CRC Verification Pass/Fail - calculated A, expected B` | file check |
| `[BLE-DL] update failed: <reason>` | abort (`no packet stored for 10 s`, `file CRC mismatch`, `packet past the end of the file`, `file write error`) |
| `[BLE-OTA-WATCHDOG: BLE transfer stalled …]` | 60 s all-stage watchdog |
| `Starting Bootloader … Gonna Jump to Application` → `CURRENT SOFTWARE VERSION` | install done |

---

## 9. Known behaviour (not failures)

- **About 1 handshake in 40, the module drops a frame** that arrives just after a charger notification. The handshake restart (5.2) recovers it.
- **Mode 1 can stall** for the same reason, because it has no packet numbers. The charger aborts with `EE AA` after 10 s and nothing is installed. Mode 0 recovers from this with a NACK.
- **At the start of a run, the first BLE connection can drop after about 3 s.** Retry the connection.
- **Downgrading below this build makes BLE unusable,** because the module stays at 1.5 Mbaud. Don't downgrade without telling the firmware team.
