"""The BLE OTA mode 0 validation cases of 4_Validation_Python_BLE_OTA_Guide.md section 7.

Each case drives the production sender (ble_ate.ota.session_no_ack.NoAckUpdateSession) or, for
the cases that need a custom command sequence (1, 2, 26, 27), the guide's section 5.2 primitives,
over a Rig: a real charger (ble_ota_mode0.py, bleak) or the simulated one (mode0_sim.py).

Faults are injected the guide's way (section 5.3), outside the sender: ``inject(n, frame)`` returns
what goes on the air instead of packet n the first time it is sent - bytes are written, a float is
a pause in seconds, [] drops it. ``ignore_nacks`` hides the first N NACKs from the sender.
``stop_after`` stops sending at that packet.

Guide section 6: with ``install=False`` (the default) the "completes" cases declare a deliberately
wrong CRC-32 (real ^ 0x5A5A5A5A), so the charger receives the whole file and then replies EE EE
and installs nothing. The serial log's "calculated" CRC must then equal the real file CRC; the
simulator checks that itself, a real charger needs Docklight.
"""
from __future__ import annotations

import asyncio
import dataclasses
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from ble_ate.ota import protocol_no_ack as p0
from ble_ate.ota import trace
from ble_ate.ota.session_no_ack import VERIFY, NoAckSettings, NoAckUpdateError, NoAckUpdateSession

WRONG_CRC_MASK = 0x5A5A5A5A  # guide section 6
VERSION_FRAME = bytes.fromhex("10AC5200")  # Software Version read (config.OTA_VERIFY_HEADER, 4-byte form)

PASS, FAIL, NA, SKIPPED, INCONCLUSIVE = "PASS", "FAIL", "N/A", "SKIPPED", "INCONCLUSIVE"

Inject = Callable[[int, bytes], list]


# ---- the link to a charger --------------------------------------------------------------

class Rig:
    """A connection to a charger. Subclasses provide _open (returns the MTU), _close and _write."""

    scale = 1.0  # every documented time is multiplied by this (1.0 on a real charger)

    def __init__(self) -> None:
        self.rx_log: list[tuple[float, bytes]] = []  # every notification, with its arrival time
        self.connected = False
        self.mtu = 23
        self.session: NoAckUpdateSession | None = None
        self.ignore_nacks = 0
        self._queue: asyncio.Queue[bytes] = asyncio.Queue()

    async def _open(self) -> int:
        raise NotImplementedError

    async def _close(self) -> None:
        raise NotImplementedError

    async def _write(self, data: bytes) -> None:
        raise NotImplementedError

    def calculated_crc(self) -> int | None:
        """The CRC-32 the charger computed at the last 03 25 25, if the rig can see it."""
        return None

    async def connect(self) -> None:
        self.mtu = await self._open()
        self.connected = True

    async def disconnect(self) -> None:
        self.connected = False
        await self._close()

    async def write(self, data: bytes) -> None:
        await self._write(data)

    def received(self, data: bytes) -> None:
        self.rx_log.append((time.monotonic(), bytes(data)))
        if p0.is_nack(data) and self.ignore_nacks > 0:
            self.ignore_nacks -= 1  # "lost": the sender never sees it
            return
        if self.session is not None:
            self.session.feed(bytes(data))
        else:
            self._queue.put_nowait(bytes(data))

    def lost(self) -> None:
        self.connected = False
        if self.session is not None:
            self.session.link_lost()

    def drain(self) -> None:
        while not self._queue.empty():
            self._queue.get_nowait()

    async def expect(self, match: Callable[[bytes], bool], timeout_s: float) -> bytes | None:
        deadline = time.monotonic() + timeout_s
        while (left := deadline - time.monotonic()) > 0:
            try:
                d = await asyncio.wait_for(self._queue.get(), left)
            except TimeoutError:
                return None
            if match(d):
                return d
        return None

    def s(self, seconds: float) -> float:
        return seconds * self.scale


def scaled_settings(scale: float) -> NoAckSettings:
    base = NoAckSettings()
    return dataclasses.replace(base, **{f.name: getattr(base, f.name) * scale
                                        for f in dataclasses.fields(base) if f.name.endswith("_s")})


# ---- guide section 5.2 primitives (custom sequences only; updates use the real sender) ----

async def request(rig: Rig, frame: bytes, match: Callable[[bytes], bool], timeout_s: float) -> bytes | None:
    rig.drain()
    await rig.write(frame)
    return await rig.expect(match, timeout_s)


async def set_mode(rig: Rig, mode: int) -> int | None:
    r = await request(rig, p0.set_mode_frame(mode), lambda d: p0.is_settings_reply(d, p0.MODE_CMD, p0.SUB_SET),
                      rig.s(p0.REPLY_TIMEOUT_S))
    return None if r is None else r[7]


async def read_mode(rig: Rig) -> int | None:
    r = await request(rig, p0.read_mode_frame(), lambda d: p0.is_settings_reply(d, p0.MODE_CMD, p0.SUB_READ),
                      rig.s(p0.REPLY_TIMEOUT_S))
    return None if r is None else r[7]


async def arm_when_ready(rig: Rig, wait_s: float = p0.ARM_WAIT_S) -> tuple[bool | None, int, float]:
    """(armed, refusals, seconds): True armed, False still refused after wait_s, None no reply."""
    t0 = time.monotonic()
    refusals = 0
    while True:
        r = await request(rig, p0.ARM_FRAME, lambda d: p0.is_settings_reply(d, p0.ARM_CMD, p0.SUB_SET),
                          rig.s(p0.REPLY_TIMEOUT_S))
        if r is None:
            return None, refusals, time.monotonic() - t0
        if r[4:8] != p0.ARM_REFUSED:
            return True, refusals, time.monotonic() - t0
        refusals += 1
        if time.monotonic() - t0 > rig.s(wait_s):
            return False, refusals, time.monotonic() - t0
        await asyncio.sleep(rig.s(p0.ARM_RETRY_S))


async def handshake(rig: Rig, size: int, crc: int) -> float | None:
    """03 20 20 / 0B / 03 23 23 with restarts; returns the time CC 00 00 00 00 was sent, or None."""
    steps = ((p0.INIT, p0.is_ack), (p0.size_frame(size, crc), p0.is_ack), (p0.READY, p0.is_ready))
    for _attempt in range(p0.HANDSHAKE_ATTEMPTS):
        for frame, match in steps:
            if await request(rig, frame, match, rig.s(p0.HANDSHAKE_TIMEOUT_S)) is None:
                break
        else:
            await rig.write(p0.BEGIN_DATA)
            return time.monotonic()
    return None


async def collect(rig: Rig, seconds: float) -> list[tuple[float, bytes]]:
    """Notifications that arrive in the next ``seconds`` (also kept in rig.rx_log)."""
    start = len(rig.rx_log)
    await asyncio.sleep(seconds)
    return rig.rx_log[start:]


# ---- a full update through the production sender ------------------------------------------

class Injector:
    """Wraps the rig's write: applies ``inject`` / ``stop_after`` to data packets; counts what
    really went on the air."""

    def __init__(self, rig: Rig, inject: Inject | None, stop_after: int | None) -> None:
        self.rig, self.inject, self.stop_after = rig, inject, stop_after
        self.injected: set[int] = set()
        self.air_frames = 0
        self.stopped = asyncio.Event()

    @staticmethod
    def packet_number(frame: bytes) -> int | None:
        if len(frame) >= p0.MIN_FRAME and frame[2] == p0.DATA_MARKER and (frame[0] | frame[1] << 8) == len(frame):
            return frame[3] | (frame[4] << 8)
        return None

    async def write(self, frame: bytes) -> None:
        n = self.packet_number(frame)
        if n is None:
            await self.rig.write(frame)
            return
        if self.stop_after is not None and n >= self.stop_after:
            self.stopped.set()
            await asyncio.Event().wait()  # the case cancels the sender now
        items: list = [frame]
        if self.inject is not None and n not in self.injected:
            self.injected.add(n)
            items = self.inject(n, frame)
        for item in items:
            if isinstance(item, (int, float)):
                await asyncio.sleep(self.rig.s(item))
            else:
                await self.rig.write(item)
                self.air_frames += 1


@dataclass
class UpdateResult:
    outcome: str                      # PASS | PASS_NO_REPLY | FAIL_EE | NACK_PAST_END | DISCONNECTED | TIMEOUT | STOPPED | FAIL
    error: str = ""
    fail_step: str = ""
    fail_code: bytes = b""
    total: int = 0
    air_frames: int = 0
    session_nacks: list[tuple[float, int]] = field(default_factory=list)
    rx: list[tuple[float, bytes]] = field(default_factory=list)
    t_stop: float = 0.0
    seconds: float = 0.0

    @property
    def extra_frames(self) -> int:
        return self.air_frames - self.total

    def nacks(self, after: float = 0.0) -> list[tuple[float, int]]:
        """(time since ``after``, packet) of every NACK the charger sent, seen by the sender or not."""
        return [(t - after, p0.nack_number(d)) for t, d in self.rx if p0.is_nack(d) and t >= after]


async def run_update(rig: Rig, ctx: Ctx, *, payload: int | None = None, inject: Inject | None = None,
                     ignore_nacks: int = 0, stop_after: int | None = None, crc: int | None = None,
                     size: int | None = None, wrong_crc: bool | None = None) -> UpdateResult:
    """One update with the production sender. ``wrong_crc`` None: the context decides (guide 6)."""
    if crc is None and (ctx.wrong_crc if wrong_crc is None else wrong_crc):
        crc = p0.file_crc32(ctx.data) ^ WRONG_CRC_MASK
    injector = Injector(rig, inject, stop_after)
    events: list[trace.PacketEvent] = []
    session = NoAckUpdateSession(
        ctx.data, injector.write, on_stage=lambda _s: None, on_progress=lambda _a, _b: None,
        on_log=lambda level, text: ctx.log(f"    {level}: {text}"), on_packet=events.append,
        payload=payload or p0.payload_for_mtu(rig.mtu), settings=scaled_settings(rig.scale),
        declared_size=size, declared_crc=crc)
    result = UpdateResult(outcome="", total=session.packet_count)
    rx_start = len(rig.rx_log)
    rig.ignore_nacks = ignore_nacks
    rig.session = session
    t0 = time.monotonic()
    task = asyncio.ensure_future(session.run())
    stop = asyncio.ensure_future(injector.stopped.wait())
    try:
        await asyncio.wait({task, stop}, return_when=asyncio.FIRST_COMPLETED)
        if stop.done() and not task.done():
            result.outcome, result.t_stop = "STOPPED", time.monotonic()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        else:
            try:
                confirmed = task.result()
                result.outcome = "PASS" if confirmed else "PASS_NO_REPLY"
            except NoAckUpdateError as exc:
                result.outcome, result.error = session.stats.outcome or "FAIL", str(exc)
    finally:
        stop.cancel()
        rig.session = None
        rig.ignore_nacks = 0
    fail = next((e for e in events if e.kind == trace.FAIL), None)
    result.fail_step = fail.step if fail else ""
    result.rx = rig.rx_log[rx_start:]
    result.fail_code = next((d for _t, d in reversed(result.rx) if p0.is_fail(d)), b"")
    result.air_frames = injector.air_frames
    result.session_nacks = list(session.stats.nacks)
    result.seconds = round(time.monotonic() - t0, 1)
    return result


# ---- cases --------------------------------------------------------------------------------

@dataclass
class Ctx:
    data: bytes
    log: Callable[[str], None] = print
    install: bool = False        # False: the "completes" cases use the wrong-CRC trick (guide 6)
    charging: bool = False       # the operator started a charging session (case 26)
    settle_s: float = p0.TEST_SETTLE_S
    reconnected_at: float | None = None  # set by case 25: BLE came back after the install

    @property
    def wrong_crc(self) -> bool:
        return not self.install

    @property
    def crc(self) -> int:
        return p0.file_crc32(self.data)


@dataclass
class CaseResult:
    number: int
    name: str
    status: str
    detail: str
    seconds: float = 0.0


CaseFn = Callable[[Rig, Ctx], Awaitable[tuple[str, str]]]


def completes(rig: Rig, ctx: Ctx, r: UpdateResult) -> tuple[bool, str]:
    """Guide 7: PASS with the correct CRC, or with the wrong-CRC trick EE EE at 03 25 25 with the
    calculated CRC equal to the real file CRC."""
    if not ctx.wrong_crc:
        return r.outcome in ("PASS", "PASS_NO_REPLY"), f"outcome {r.outcome}"
    if not (r.outcome == "FAIL_EE" and r.fail_step == VERIFY and r.fail_code == p0.FAIL_ERROR):
        return False, f"expected EE EE at 03 25 25 (wrong-CRC trick), got {r.outcome} at {r.fail_step or '-'}"
    calc = rig.calculated_crc()
    if calc is None:
        return True, (f"EE EE at 03 25 25 as expected; check the serial log: 'calculated' must be "
                      f"{ctx.crc} (0x{ctx.crc:08X})")
    return calc == ctx.crc, f"charger calculated CRC 0x{calc:08X}, real 0x{ctx.crc:08X}"


async def settle(rig: Rig, ctx: Ctx) -> None:
    """Guide 6: after a failed or aborted case, let the 60 s watchdog return the charger to idle."""
    if ctx.settle_s > 0:
        ctx.log(f"    waiting {ctx.settle_s:g} s for the charger to return to idle...")
        await asyncio.sleep(rig.s(ctx.settle_s))
    if not rig.connected:
        await reconnect(rig, ctx, rig.s(p0.RECONNECT_WINDOW_S))


async def reconnect(rig: Rig, ctx: Ctx, window_s: float) -> bool:
    """Retry the connection every 5 s (App spec 6.6) until ``window_s`` has passed."""
    deadline = time.monotonic() + window_s
    while True:
        try:
            await rig.connect()
            return True
        except Exception as exc:  # noqa: BLE001 - retried
            if time.monotonic() >= deadline:
                ctx.log(f"    reconnect failed: {exc}")
                return False
            await asyncio.sleep(rig.s(p0.RECONNECT_RETRY_S))


def _verdict(checks: list[tuple[bool, str]]) -> tuple[str, str]:
    return (PASS if all(ok for ok, _ in checks) else FAIL,
            "; ".join(f"{'ok' if ok else 'FAILED'}: {text}" for ok, text in checks))


def _total(rig: Rig, ctx: Ctx, payload: int | None = None) -> int:
    return p0.packet_total(len(ctx.data), payload or p0.payload_for_mtu(rig.mtu))


def _gaps_ok(rig: Rig, times: list[float]) -> bool:
    """NACKs repeat about once a second (App spec 6.5)."""
    gaps = [b - a for a, b in zip(times, times[1:])]
    return all(rig.s(0.7) <= g <= rig.s(1.6) for g in gaps)


async def c01_mode_command(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    replies = (await set_mode(rig, 1), await read_mode(rig), await set_mode(rig, 0))
    return _verdict([(replies == (1, 1, 0), f"set 1 / read / set 0 replied {replies}, expected (1, 1, 0)")])


async def c02_mode_locked_while_armed(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    await set_mode(rig, 0)
    armed, _refusals, _s = await arm_when_ready(rig)
    mode = await set_mode(rig, 1)
    begin = await handshake(rig, len(ctx.data), ctx.crc) if armed else None
    rx = await collect(rig, rig.s(12)) if begin else []
    await settle(rig, ctx)
    nacks = [t - begin for t, d in rx if p0.is_nack(d)] if begin else []
    eeaa = next((t - begin for t, d in rx if d == p0.FAIL_TIMEOUT), None) if begin else None
    return _verdict([
        (bool(armed), "armed"),
        (mode == 0, f"set mode 1 while armed replied mode {mode}, expected 0 (unchanged)"),
        (begin is not None, "handshake"),
        (len(nacks) >= 5 and _gaps_ok(rig, nacks), f"{len(nacks)} NACK(s) about 1 s apart"),
        (eeaa is not None and rig.s(9) <= eeaa <= rig.s(12),
         f"EE AA {eeaa / rig.scale:.1f} s after the data phase began" if eeaa is not None else "EE AA"),
    ])


async def c03_silence(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    r = await run_update(rig, ctx, stop_after=10)
    rx = await collect(rig, rig.s(15))
    await settle(rig, ctx)
    t0 = r.t_stop
    nacks = [(t - t0, p0.nack_number(d)) for t, d in rx if p0.is_nack(d)]
    eeaa = next((t - t0 for t, d in rx if d == p0.FAIL_TIMEOUT), None)
    return _verdict([
        (r.outcome == "STOPPED", "sending stopped at packet 10"),
        (len(nacks) >= 7 and all(n == 10 for _t, n in nacks) and _gaps_ok(rig, [t for t, _n in nacks]),
         f"NACKs {[n for _t, n in nacks]} about 1 s apart"),
        (eeaa is not None and rig.s(9) <= eeaa <= rig.s(11.5),
         f"EE AA {eeaa / rig.scale:.1f} s after the last packet" if eeaa is not None else "EE AA"),
    ])


async def c04_wrong_crc(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    r = await run_update(rig, ctx, crc=ctx.crc ^ 1)
    return _verdict([
        (r.air_frames >= r.total, f"whole file sent ({r.air_frames} frames, {r.total} packets)"),
        (r.outcome == "FAIL_EE" and r.fail_step == VERIFY and r.fail_code == p0.FAIL_ERROR,
         f"EE EE at 03 25 25 (got {r.outcome} at {r.fail_step or '-'})"),
    ])


async def c05_size_too_small(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    r = await run_update(rig, ctx, size=len(ctx.data) - 600, wrong_crc=False)
    await settle(rig, ctx)
    return _verdict([(r.outcome == "FAIL_EE" and r.fail_code == p0.FAIL_ERROR and r.fail_step != VERIFY,
                      f"EE EE during the data (packet past the end); got {r.outcome} at {r.fail_step or '-'}")])


async def c06_size_too_large(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    r = await run_update(rig, ctx, size=len(ctx.data) + 1000, wrong_crc=False)
    rx = await collect(rig, rig.s(12))
    await settle(rig, ctx)
    past = [n for _t, n in r.session_nacks if n >= r.total]
    return _verdict([
        (r.outcome == "NACK_PAST_END" and past == [r.total], f"03 25 25 -> NACK {past} = total {r.total}"),
        (any(d == p0.FAIL_TIMEOUT for _t, d in rx), "then EE AA"),
    ])


async def c07_disconnect(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    r = await run_update(rig, ctx, stop_after=20)
    await rig.disconnect()
    await asyncio.sleep(rig.s(p0.DISCONNECT_RESTART_WAIT_S + 1))
    connected = await reconnect(rig, ctx, rig.s(p0.RECONNECT_WINDOW_S))
    fresh = await run_update(rig, ctx) if connected else UpdateResult("NOT RUN")
    ok, text = completes(rig, ctx, fresh)
    return _verdict([(r.outcome == "STOPPED", "stopped at packet 20, then disconnected"),
                     (connected, "reconnected after 13 s"), (ok, f"fresh update: {text}")])


async def _completes_with(rig: Rig, ctx: Ctx, extra: Callable[[UpdateResult], list[tuple[bool, str]]],
                          **kwargs) -> tuple[str, str]:
    r = await run_update(rig, ctx, **kwargs)
    ok, text = completes(rig, ctx, r)
    checks = [(ok, text), *extra(r)]
    if not ok:
        await settle(rig, ctx)
    return _verdict(checks)


async def c08_one_lost(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    return await _completes_with(
        rig, ctx, lambda r: [(bool(r.nacks()) and r.nacks()[0][1] == 7, f"first NACK {[n for _t, n in r.nacks()[:1]]} is 7")],
        inject=lambda n, f: [] if n == 7 else [f])


async def c09_lost_mid_file(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    k = _total(rig, ctx) // 2
    return await _completes_with(
        rig, ctx, lambda r: [(bool(r.nacks()) and r.nacks()[0][1] == k, f"first NACK = {k}"),
                             (r.extra_frames <= 3, f"{r.extra_frames} extra frame(s), at most 3")],
        inject=lambda n, f: [] if n == k else [f])


async def c10_five_lost(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    def extra(r: UpdateResult) -> list[tuple[bool, str]]:
        nacks = r.nacks()
        first = [n for t, n in nacks if nacks and t - nacks[0][0] < rig.s(1.0)]
        return [(bool(nacks), "NACKed"), (len(first) <= 2, f"{len(first)} NACK(s) in the first second")]
    return await _completes_with(rig, ctx, extra, inject=lambda n, f: [] if 5 <= n < 10 else [f])


async def c11_damaged(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    def damage(n: int, f: bytes) -> list:
        if n != 4:
            return [f]
        bad = bytearray(f)
        bad[p0.HEADER_LEN] ^= 0xFF  # one payload byte; the old CRC is kept
        return [bytes(bad)]
    return await _completes_with(rig, ctx, lambda r: [(any(n == 4 for _t, n in r.nacks()), "NACK 4")],
                                 inject=damage)


async def c12_duplicates(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    return await _completes_with(rig, ctx, lambda r: [(not r.nacks(), f"{len(r.nacks())} NACK(s), expected none")],
                                 inject=lambda n, f: [f, f] if n % 5 == 0 else [f])


async def c13_swapped(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    payload = p0.payload_for_mtu(rig.mtu)
    seven = p0.data_packet(7, ctx.data[7 * payload:8 * payload])
    return await _completes_with(rig, ctx, lambda r: [(any(n == 6 for _t, n in r.nacks()), "NACK 6")],
                                 inject=lambda n, f: [seven, f] if n == 6 else [f])


async def c14_last_lost(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    last = _total(rig, ctx) - 1
    return await _completes_with(rig, ctx, lambda r: [(any(n == last for _t, n in r.nacks()), f"NACK {last}")],
                                 inject=lambda n, f: [] if n == last else [f])


def _garbage(seed: int) -> bytes:
    rnd = random.Random(seed)
    first = rnd.choice([b for b in range(256) if b not in (0x03, 0x0B, 0x10, 0xCC)])  # not a command
    return bytes([first]) + bytes(rnd.randrange(256) for _ in range(rnd.randrange(1, 40)))


async def c15_garbage(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    def inject(n: int, f: bytes) -> list:
        if n % 7 == 3:
            return [_garbage(n), f]
        if n % 7 == 5:
            return [f[:max(1, len(f) // 2)], b"\x24", f]  # a truncated frame and a 1-byte one
        return [f]
    return await _completes_with(rig, ctx, lambda _r: [], inject=inject)


async def c16_variable_payload(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    return NA, ("the sender uses one payload size for the whole transfer, as the App spec (section 2) and "
                "BLE_OTA_MODE.pdf recommend; variable sizes are a charger-side test")


async def c17_small_mtu(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    payload = p0.payload_for_mtu(185)
    return await _completes_with(rig, ctx, lambda r: [(r.total == _total(rig, ctx, payload),
                                                       f"{r.total} packets of {payload} bytes")], payload=payload)


async def c18_fast_pace(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    return await _completes_with(rig, ctx, lambda r: [(not r.nacks(), f"{len(r.nacks())} NACK(s), expected none")],
                                 inject=lambda _n, f: [0.010, f])


def _mid(rig: Rig, ctx: Ctx) -> int:
    return _total(rig, ctx) // 2


async def c19_pause_3s(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    k = _mid(rig, ctx)

    def extra(r: UpdateResult) -> list[tuple[bool, str]]:
        nk = [t for t, n in r.nacks() if n == k]
        return [(2 <= len(nk) <= 4 and _gaps_ok(rig, nk), f"{len(nk)} NACK {k} about 1 s apart"),
                (r.extra_frames == 0, f"{r.extra_frames} extra frame(s), expected 0")]
    return await _completes_with(rig, ctx, extra, inject=lambda n, f: [3.0] if n == k else [f])


async def c20_pause_9s(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    k = _mid(rig, ctx)

    def extra(r: UpdateResult) -> list[tuple[bool, str]]:
        nk = [n for _t, n in r.nacks() if n == k]
        return [(6 <= len(nk) <= 10, f"{len(nk)} NACK {k} (about 8)"),
                (not any(d == p0.FAIL_TIMEOUT for _t, d in r.rx), "no EE AA")]
    return await _completes_with(rig, ctx, extra, inject=lambda n, f: [9.0] if n == k else [f])


async def c21_skip_then_pause(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    k = _mid(rig, ctx)

    def extra(r: UpdateResult) -> list[tuple[bool, str]]:
        nk = [n for _t, n in r.nacks() if n == k]
        return [(len(nk) >= 2, f"NACK {k} repeated ({len(nk)}x)"),
                (r.extra_frames == 1, f"{r.extra_frames} extra frame(s), expected 1")]
    return await _completes_with(rig, ctx, extra,
                                 inject=lambda n, f: [] if n == k else ([f, 3.0] if n == k + 1 else [f]))


async def c22_first_nack_lost(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    k = _mid(rig, ctx)

    def extra(r: UpdateResult) -> list[tuple[bool, str]]:
        nk = [t for t, n in r.nacks() if n == k]
        gap = nk[1] - nk[0] if len(nk) >= 2 else None
        return [(gap is not None and rig.s(0.7) <= gap <= rig.s(1.6),
                 f"repeat NACK {k} {gap / rig.scale:.2f} s after the lost one" if gap is not None
                 else f"repeat NACK {k}")]
    return await _completes_with(rig, ctx, extra, ignore_nacks=1, inject=lambda n, f: [] if n == k else [f])


async def c23_two_nacks_lost(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    k = _mid(rig, ctx)

    def extra(r: UpdateResult) -> list[tuple[bool, str]]:
        return [(len([n for _t, n in r.nacks() if n == k]) >= 3, f"acted on the 3rd NACK {k}"),
                (r.extra_frames == 0, f"{r.extra_frames} extra frame(s), expected 0")]
    return await _completes_with(rig, ctx, extra, ignore_nacks=2, inject=lambda n, f: [4.0] if n == k else [f])


async def c24_mode1(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    return NA, ("mode 1 (acked) is not part of Software No Ack, which always selects mode 0 (App spec 7: "
                "'Use mode 0 for every firmware update')")


async def c25_normal_update(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    r = await run_update(rig, ctx, wrong_crc=False)
    passed = r.outcome in ("PASS", "PASS_NO_REPLY")
    checks = [(passed, f"outcome {r.outcome} ({r.seconds:g} s)")]
    calc = rig.calculated_crc()
    if passed and calc is not None:
        checks.append((calc == ctx.crc, f"installed image CRC-32 0x{calc:08X}, file 0x{ctx.crc:08X}"))
    if not passed:
        await settle(rig, ctx)
        return _verdict(checks)
    # The charger resets 0.5 s after 24 24 24. Retry the connection every 5 s from then on (so case 27
    # can arm right after boot), for the install time plus the App spec's 3 min.
    drop_deadline = time.monotonic() + rig.s(p0.END_TIMEOUT_S)
    while rig.connected and time.monotonic() < drop_deadline:
        await asyncio.sleep(rig.s(0.1))
    checks.append((not rig.connected, "the charger reset after 24 24 24"))
    if rig.connected:
        await rig.disconnect()
    back = await reconnect(rig, ctx, rig.s(p0.INSTALL_TIME_S + p0.RECONNECT_WINDOW_S))
    checks.append((back, "reconnected after the install"))
    if back:
        ctx.reconnected_at = time.monotonic()
        reply = await request(rig, VERSION_FRAME, lambda d: d[:3] == VERSION_FRAME[:3], rig.s(p0.REPLY_TIMEOUT_S))
        version = reply.hex(" ").upper() if reply else "no reply"
        checks.append((True, f"Software Version reply: {version} - compare with the new image's version"))
    return _verdict(checks)


async def c26_charging(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    if not ctx.charging:
        return SKIPPED, "manual: start a charging session, then run case 26 with --charging"
    await set_mode(rig, 0)
    armed, refusals, seconds = await arm_when_ready(rig, wait_s=15)
    return _verdict([(armed is False and refusals >= 1,
                      f"arm refused {refusals}x over {seconds / rig.scale:.0f} s (FF FF FF FF); check the "
                      "charging session was not interrupted")])


async def c27_arm_after_boot(rig: Rig, ctx: Ctx) -> tuple[str, str]:
    if ctx.reconnected_at is None or time.monotonic() - ctx.reconnected_at > rig.s(p0.ARM_RETRY_S * 3):
        return SKIPPED, "needs a fresh boot: run case 25 immediately before it"
    await set_mode(rig, 0)
    armed, refusals, seconds = await arm_when_ready(rig)
    await settle(rig, ctx)  # armed, never continued: the 60 s watchdog clears it
    if armed and refusals == 0:
        return INCONCLUSIVE, "armed at once: BLE came back after the ~10 s boot refusal had ended"
    return _verdict([(bool(armed) and refusals >= 1,
                      f"refused {refusals}x, then armed {seconds / rig.scale:.1f} s after reconnecting")])


CASES: dict[int, tuple[str, CaseFn]] = {
    1: ("Mode command", c01_mode_command),
    2: ("Mode locked while armed", c02_mode_locked_while_armed),
    3: ("Silence mid-transfer", c03_silence),
    4: ("Wrong CRC-32", c04_wrong_crc),
    5: ("Size too small", c05_size_too_small),
    6: ("Size too large", c06_size_too_large),
    7: ("BLE disconnect", c07_disconnect),
    8: ("One packet lost", c08_one_lost),
    9: ("Packet lost mid-file", c09_lost_mid_file),
    10: ("5 lost in a row", c10_five_lost),
    11: ("Damaged packet", c11_damaged),
    12: ("Duplicates", c12_duplicates),
    13: ("Swapped order", c13_swapped),
    14: ("Last packet lost", c14_last_lost),
    15: ("Garbage frames", c15_garbage),
    16: ("Variable payload", c16_variable_payload),
    17: ("Small MTU", c17_small_mtu),
    18: ("Fast pace", c18_fast_pace),
    19: ("App pauses 3 s", c19_pause_3s),
    20: ("App pauses 9 s", c20_pause_9s),
    21: ("Skip then pause", c21_skip_then_pause),
    22: ("First NACK lost (streaming)", c22_first_nack_lost),
    23: ("Two NACKs lost (paused)", c23_two_nacks_lost),
    24: ("Mode 1 full update", c24_mode1),
    25: ("Normal update", c25_normal_update),
    26: ("Charging (manual)", c26_charging),
    27: ("Arm right after boot", c27_arm_after_boot),
}


async def run_cases(rig: Rig, ctx: Ctx, numbers: list[int]) -> list[CaseResult]:
    results: list[CaseResult] = []
    for number in numbers:
        name, fn = CASES[number]
        ctx.log(f"[{number:2}] {name}...")
        t0 = time.monotonic()
        try:
            if not rig.connected and not await reconnect(rig, ctx, rig.s(p0.RECONNECT_WINDOW_S)):
                status, detail = FAIL, "not connected to the charger"
            else:
                status, detail = await fn(rig, ctx)
        except Exception as exc:  # noqa: BLE001 - one broken case must not stop the run
            status, detail = FAIL, f"{type(exc).__name__}: {exc}"
            rig.session = None
            await settle(rig, ctx)
        result = CaseResult(number, name, status, detail, round(time.monotonic() - t0, 1))
        ctx.log(f"     {status}  {detail}")
        results.append(result)
    return results
