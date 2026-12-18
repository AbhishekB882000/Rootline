"""Software No Ack: BLE OTA mode 0, ported from the reference script.

Source: New_No_Ack/Python logic no ack sw update.txt (ble_ota_tool.py, "update --mode 0"), proven on
SPINAIRNAND5 (New_No_Ack/log file.txt: 743,064 bytes, 1,481 packets, 50 s, 24 24 24). The frames, the
order and every timing below are the script's; only the BLE link and the reporting are the tool's.

    10 AC E7 01 00 00 00 00   set mode 0          -> byte 7 must be 00
    10 AC 41 01 00 00 00 00   arm                 -> echo; FF FF FF FF = busy: retry every 3 s, 60 s
    03 20 20                  start               -> 00 CC   \\
    0B 00 21 .. size .. CRC   size + CRC-32 (BE)  -> 00 CC    > each within 2 s, else restart from
    03 23 23                  ready               -> 00 CC   /  03 20 20 (3 attempts)
    CC 00 00 00 00            data phase, no reply; then 200 ms
    LL LL 24 NN NN <payload> CC CC   one write each, no reply; 00 EE NN NN = resend from NN (go-back-N)
    03 25 25                  -> 24 24 24 pass (reboots) | EE EE fail | 00 EE NN NN resend from NN
"""
from __future__ import annotations

import asyncio
import binascii
import time
import zlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from . import trace
from .trace import PacketEvent

# ---- frames and checksums (script: "Frames and checksums") ----
MAX_FRAME, HEADER, CRC_LEN = 509, 5, 2
MAX_PAYLOAD = MAX_FRAME - HEADER - CRC_LEN  # 502
ATT_HEADER = 3

REPLY_ACK = b"\x00\xCC"
REPLY_PASS = b"\x24\x24\x24"
START = b"\x03\x20\x20"
READY = b"\x03\x23\x23"
BEGIN_DATA = b"\xCC\x00\x00\x00\x00"
END = b"\x03\x25\x25"

MODE_CMD, ARM_CMD = 0xE7, 0x41
MODE_0 = 0

# ---- timings (script) ----
REPLY_TIMEOUT_S = 5.0        # Session.command(timeout=5.0)
HANDSHAKE_REPLY_S = 2.0
HANDSHAKE_ATTEMPTS = 3
ARM_READY_S = 60.0           # retry a refused arm (charger booting) this long ...
ARM_RETRY_S = 3.0            # ... every 3 s
DATA_START_DELAY_S = 0.2
STALE_NACK_S = 0.5
END_TIMEOUT_S = 6.0
END_ATTEMPTS = 4
WRITE_TIMEOUT_S = 10.0
REPORT_EVERY_S = 5.0
INSTALL_TIME_S = 50.0        # after 24 24 24, until the charger is back


def crc16(data: bytes) -> int:
    """CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF), as BLE_OTA_Crc16()."""
    return binascii.crc_hqx(data, 0xFFFF)


def file_crc32(data: bytes) -> int:
    """The charger's Verify_SD_File_CRC(): CRC-32 over the file padded with FF to a multiple of 4."""
    return zlib.crc32(data + b"\xFF" * ((-len(data)) % 4)) & 0xFFFFFFFF


def packet(n: int, payload: bytes) -> bytes:
    length = len(payload) + HEADER + CRC_LEN
    frame = bytes([length & 0xFF, length >> 8, 0x24, n & 0xFF, (n >> 8) & 0xFF]) + payload
    c = crc16(frame)
    return frame + bytes([c & 0xFF, c >> 8])


def size_frame(size: int, crc: int) -> bytes:
    return bytes([0x0B, 0x00, 0x21, 0, 0, 0, 0]) + size.to_bytes(4, "big") + b"\x00" + crc.to_bytes(4, "big")


def cmd(c: int, sub: int, value: int = 0) -> bytes:
    return bytes([0x10, 0xAC, c, sub]) + value.to_bytes(4, "big")


def is_nack(d: bytes) -> bool:
    return len(d) == 4 and d[0] == 0x00 and d[1] == 0xEE


def nack_no(d: bytes) -> int:
    return d[2] | (d[3] << 8)


def is_fail(d: bytes) -> bool:
    return len(d) == 2 and d[0] == 0xEE


def payload_for_mtu(mtu: int) -> int:
    """Script ``Ctx.payload``: 502, cut to fit the MTU (mtu - 3 - 7), at least 1."""
    return max(1, min(MAX_PAYLOAD, mtu - ATT_HEADER - HEADER - CRC_LEN))


def describe_fail(d: bytes) -> str:
    if d == b"\xEE\xAA":
        return "EE AA: the charger gave up - nothing stored for 10 s; nothing was installed"
    if d == b"\xEE\xEE":
        return "EE EE: the charger refused the file (CRC-32 or size wrong, or a storage error); nothing was installed"
    return f"{d.hex(' ').upper()}: the charger reported a failure"


class NoAckUpdateError(Exception):
    """The update failed; the message is shown to the operator."""


@dataclass
class Stats:
    total: int = 0
    payload: int = 0
    sent: int = 0          # data frames written, resends included
    rewinds: int = 0
    nacks: int = 0
    outcome: str = ""      # PASS | PASS_NO_REPLY | FAIL_EE | NACK_PAST_END | TIMEOUT | DISCONNECTED | SETUP
    seconds: float = 0.0   # data phase
    kb_per_s: float = 0.0


Write = Callable[[bytes], Awaitable[None]]
_LINK_LOST = object()


class NoAckUpdateSession:
    """One mode 0 update. The controller owns the radio: it passes ``write`` (one GATT write) and
    calls ``feed`` for every notification and ``link_lost`` when the link drops."""

    def __init__(self, image: bytes, write: Write, *, payload: int, gap_s: float = 0.0,
                 on_stage: Callable[[str], None] = lambda s: None,
                 on_progress: Callable[[int, int], None] = lambda a, b: None,
                 on_log: Callable[[str, str], None] = lambda lvl, m: None,
                 on_packet: Callable[[PacketEvent], None] | None = None) -> None:
        if not image:
            raise ValueError("The firmware image is empty.")
        if not 1 <= payload <= MAX_PAYLOAD:
            raise ValueError(f"Payload {payload} is outside 1..{MAX_PAYLOAD}; reconnect (MTU too small).")
        self._data = image
        self._write = write
        self._gap_s = max(0.0, gap_s)
        self._stage, self._progress, self._log, self._on_packet = on_stage, on_progress, on_log, on_packet
        self._rx: asyncio.Queue[object] = asyncio.Queue()
        self._connected = True
        self._step = "MODE"
        self.offsets = [(pos, min(payload, len(image) - pos)) for pos in range(0, len(image), payload)]
        if len(self.offsets) > 0x10000:
            raise ValueError(f"{len(self.offsets):,} packets do not fit the 16-bit packet number.")
        self.stats = Stats(total=len(self.offsets), payload=payload)
        self.verifying = False
        self.failure_reported = False

    # ---- interface for the controller ----
    @property
    def packet_count(self) -> int:
        return self.stats.total

    def feed(self, data: bytes) -> None:
        self._rx.put_nowait(bytes(data))

    def link_lost(self) -> None:
        self._connected = False
        self._rx.put_nowait(_LINK_LOST)

    def report_failure(self, message: str, cause: str = "") -> None:
        if not self.failure_reported:
            self.failure_reported = True
            self._emit(trace.FAIL, note=f"{message} - {cause}" if cause else message)

    async def run(self) -> bool:
        """True: 24 24 24 (the charger installs and reboots). False: the link dropped right after
        03 25 25 without a reply (most likely passed). Raises NoAckUpdateError otherwise."""
        await self._start()
        return await self._stream()

    # ---- script Session.start: 0xE7 + arm + handshake ----
    async def _start(self) -> None:
        self._stage("Selecting update mode 0…")
        r = await self._command(MODE_CMD, 0x01, MODE_0, "MODE")
        m = None if r is None else r[7]
        if m != MODE_0:
            raise self._fail("SETUP", f"0xE7 set 0 -> reply {m}" + (
                " (no reply)" if m is None else " (an update is still armed; wait ~1 min and retry)"))
        self._stage("Arming firmware update…")
        end = time.monotonic() + ARM_READY_S
        while True:
            r = await self._command(ARM_CMD, 0x01, 0, "ARM")
            if r is None:
                raise self._fail("SETUP", "arm: no reply")
            if r[4:8] != b"\xFF\xFF\xFF\xFF":
                break
            if time.monotonic() > end:
                raise self._fail("SETUP", f"arm refused for {ARM_READY_S:g} s (charging?)")
            self._emit(trace.RETRY, note=f"arm refused (charger booting or busy), retrying in {ARM_RETRY_S:g} s")
            self._stage("Charger busy, waiting…")
            await asyncio.sleep(ARM_RETRY_S)
        self._stage("Preparing the charger…")
        size, crc = len(self._data), file_crc32(self._data)
        self._log("INFO", f"File {size:,} bytes, CRC-32 {crc:08X}; {self.stats.total:,} packets of up to "
                          f"{self.stats.payload} bytes; gap {self._gap_s * 1000:g} ms.")
        for attempt in range(1, HANDSHAKE_ATTEMPTS + 1):
            for step, frame in (("START", START), ("SIZE", size_frame(size, crc)), ("READY", READY)):
                self._step = step
                await self._tx(frame)
                if await self._expect(lambda d: d[:2] == REPLY_ACK, HANDSHAKE_REPLY_S) is None:
                    self._emit(trace.RETRY, note=f"no reply to {frame.hex(' ').upper()} "
                                                 f"(attempt {attempt} of {HANDSHAKE_ATTEMPTS})")
                    break
            else:
                self._step = "BEGIN DATA"
                await self._tx(BEGIN_DATA)
                await asyncio.sleep(DATA_START_DELAY_S)
                return
            if not self._connected:
                raise self._fail("DISCONNECTED", "the connection was lost during the handshake")
        raise self._fail("SETUP", "handshake failed 3 times")

    # ---- script Session.stream_mode0 ----
    async def _stream(self) -> bool:
        st, offsets, data = self.stats, self.offsets, self._data
        total = st.total
        nxt, end_tries = 0, 0
        rewound_to, rewound_at = -1, 0.0
        t0 = last_report = time.monotonic()
        self._stage("Sending firmware…")
        self._progress(0, len(data))
        self._log("INFO", f"streaming {total} packets of up to {max(ln for _, ln in offsets)} bytes")
        while True:
            for d in self._poll():
                if is_nack(d):
                    n = nack_no(d)
                    st.nacks += 1
                    if n >= total:
                        raise self._fail("NACK_PAST_END", f"NACK {n}, but the file has {total} packets")
                    if n == rewound_to and time.monotonic() - rewound_at < STALE_NACK_S:
                        self._emit(trace.INFO, note=f"NACK {n} already acted on (sent before our resend), ignored")
                        continue
                    if n < nxt:
                        self._emit(trace.RETRY, note=f"NACK {n}: resending from packet {n} ({nxt - n} packet(s))")
                        nxt, st.rewinds = n, st.rewinds + 1
                        rewound_to, rewound_at = n, time.monotonic()
                elif is_fail(d):
                    raise self._fail("FAIL_EE", describe_fail(d))
            if not self._connected:
                raise self._fail("DISCONNECTED", "the connection to the charger was lost")
            if nxt < total:
                off, ln = offsets[nxt]
                self._step = "DATA"
                await self._tx(packet(nxt, data[off:off + ln]), n=nxt, offset=off)
                st.sent += 1
                nxt += 1
                self._progress(off + ln, len(data))
                now = time.monotonic()
                if now - last_report >= REPORT_EVERY_S:
                    last_report = now
                    text = (f"packet {nxt} / {total} ({100.0 * nxt / total:.0f} %), {st.sent} frames written, "
                            f"{st.rewinds} rewinds, {offsets[nxt - 1][0] / 1024 / (now - t0):.1f} KB/s")
                    self._emit(trace.INFO, note=text)
                    self._log("INFO", text)
                await asyncio.sleep(self._gap_s)
                continue
            if end_tries >= END_ATTEMPTS:
                raise self._fail("TIMEOUT", "no reply to 03 25 25")
            end_tries += 1
            self._log("INFO", f"all {total} packets sent ({st.sent} frames written, {st.rewinds} rewinds) -> 03 25 25")
            self._stage("Verifying the file CRC-32…")
            self._step = "END"
            self.verifying = True
            await self._tx(END)
            r = await self._expect(lambda d: d == REPLY_PASS or is_fail(d) or is_nack(d), END_TIMEOUT_S)
            dt = max(time.monotonic() - t0, 1e-3)  # never 0, even within one clock tick
            st.seconds, st.kb_per_s = round(dt, 1), round(len(data) / 1024 / dt, 2)
            if r is None:
                if not self._connected:
                    st.outcome = "PASS_NO_REPLY"
                    self._log("WARNING", "disconnected after 03 25 25 without a reply: the charger is most "
                                         "likely rebooting to install. Confirm the software version.")
                    return False
                self.verifying = False
                continue
            if r == REPLY_PASS:
                st.outcome = "PASS"
                self._log("SUCCESS", f"PASS: {total} packets, {st.sent} frames, {st.rewinds} rewinds, "
                                     f"{st.seconds} s, {st.kb_per_s} KB/s")
                self._stage("Installing… (about 1 minute)")
                return True
            if is_fail(r):
                raise self._fail("FAIL_EE", describe_fail(r))
            n = nack_no(r)
            st.nacks += 1
            if n >= total:
                raise self._fail("NACK_PAST_END", f"NACK {n} at 03 25 25, but the file has {total} packets")
            self.verifying = False
            self._emit(trace.RETRY, note=f"03 25 25 answered NACK {n}: resending from packet {n}")
            self._stage("Sending firmware…")
            nxt, st.rewinds = n, st.rewinds + 1

    # ---- I/O ----
    async def _command(self, c: int, sub: int, value: int, step: str) -> bytes | None:
        self._step = step
        await self._tx(cmd(c, sub, value))
        return await self._expect(lambda d: len(d) >= 8 and d[0] == 0x10 and d[1] == 0xAC and d[2] == c,
                                  REPLY_TIMEOUT_S)

    async def _tx(self, frame: bytes, n: int | None = None, offset: int | None = None) -> None:
        self._emit(trace.TX, data=frame, n=n, offset=offset)
        try:
            await asyncio.wait_for(self._write(frame), WRITE_TIMEOUT_S)
        except TimeoutError:
            raise self._fail("TIMEOUT", f"BLE write of {len(frame)} bytes not completed in {WRITE_TIMEOUT_S:g} s")
        except NoAckUpdateError:
            raise
        except Exception as exc:  # noqa: BLE001 - the link is gone or the stack refused the write
            if not self._connected:
                raise self._fail("DISCONNECTED", "the connection to the charger was lost") from exc
            raise

    async def _expect(self, pred: Callable[[bytes], bool], timeout: float) -> bytes | None:
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                return None
            try:
                d = await asyncio.wait_for(self._rx.get(), left)
            except TimeoutError:
                return None
            if d is _LINK_LOST:
                return None
            assert isinstance(d, bytes)
            self._record(d)
            if pred(d):
                return d

    def _poll(self) -> list[bytes]:
        out: list[bytes] = []
        while not self._rx.empty():
            d = self._rx.get_nowait()
            if isinstance(d, bytes):
                self._record(d)
                out.append(d)
        return out

    def _record(self, d: bytes) -> None:
        note = f"NACK {nack_no(d)}" if is_nack(d) else ""
        self._emit(trace.RX, data=d, note=note)

    def _fail(self, outcome: str, detail: str) -> NoAckUpdateError:
        if not self.stats.outcome:
            self.stats.outcome = outcome
        self.report_failure(f"{self._step}: {detail}")
        return NoAckUpdateError(f"{outcome}: {detail}")

    def _emit(self, kind: str, *, data: bytes = b"", note: str = "", n: int | None = None,
              offset: int | None = None) -> None:
        if self._on_packet is not None:
            self._on_packet(PacketEvent(kind=kind, step=self._step, data=data, packet=n,
                                        total=self.stats.total if n is not None else None,
                                        offset=offset, note=note))
