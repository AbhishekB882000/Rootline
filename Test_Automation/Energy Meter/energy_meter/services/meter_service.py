"""MeterService: one connection to one meter, polled on its own thread.

    service = MeterService(config, comm, port="COM5")
    service.start()                 # opens the port (raises MeterError with a clear message)
    snap = service.snapshot()       # standard measurements (services/measurement.py)
    service.stop()

One thread owns the port, so requests never overlap. Each cycle reads every block of the plan
(config -> planner); a block that fails marks only its own parameters invalid, the rest carry
on. A single lost or damaged answer is asked for once more before that. Nothing here knows about the window or about which parameters are shown: hiding a
parameter never changes what is polled.

Recovery (controlled, never an endless tight loop):
  * the port vanishes (converter unplugged)  -> close, reopen after RecoveryPolicy.delays_s
  * every request fails for ``fail_cycles_reconnect`` cycles (meter off, wrong ID / baud)
                                             -> close and reopen the port the same way
  * after ``max_attempts`` failed recoveries -> stop polling; status "stopped"; press Connect
Values are shown stale (never as current) while communication is down.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .. import parameters
from ..communication import modbus_rtu as rtu
from ..communication import planner
from ..communication.transport import SIMULATOR_PORT, SerialTransport, friendly_open_error
from ..config.loader import Communication, MeterConfig
from ..decoders.register_decoder import DecodeError, decode
from ..diagnostics.communication_logger import CommunicationLogger
from .measurement import INVALID, NO_DATA, STALE, UNSUPPORTED, VALID, Measurement, MeterSnapshot

CONNECTED, CONNECTING, COMM_ERROR, RECOVERING, STOPPED, DISCONNECTED = (
    "connected", "connecting", "comm_error", "recovering", "stopped", "disconnected")
RETRY_RESULTS = ("timeout", "crc", "invalid")
FAIL_CYCLES_ERROR = 2          # this many all-failed cycles in a row -> "Communication error"


class MeterError(RuntimeError):
    """A connection can't be started (invalid config, settings, port)."""


@dataclass(frozen=True)
class RecoveryPolicy:
    delays_s: tuple[float, ...] = (1.0, 2.0, 5.0, 10.0, 30.0)    # the last one repeats
    max_attempts: int = 10
    fail_cycles_reconnect: int = 5

    def delay(self, attempt: int) -> float:
        return self.delays_s[min(attempt, len(self.delays_s)) - 1] if attempt > 0 else 0.0


@dataclass
class _Reading:
    value: float | None = None
    time: float | None = None          # epoch of the last good value
    error: str = ""                     # set when the last attempt failed
    raw: list[int] = field(default_factory=list)


TransportFactory = Callable[[], rtu.Transport]


class MeterService:
    def __init__(self, config: MeterConfig, comm: Communication, port: str,
                 transport_factory: TransportFactory | None = None,
                 policy: RecoveryPolicy = RecoveryPolicy(),
                 on_update: Callable[[MeterSnapshot], None] | None = None) -> None:
        self.config, self.comm, self.port = config, comm, port
        self.policy = policy
        self.log = CommunicationLogger()
        self._factory = transport_factory or self._serial_factory
        self._on_update = on_update
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._transport: rtu.Transport | None = None
        self._blocks = planner.plan(config.registers, config.max_registers_per_read, config.max_gap_registers)
        self._readings: dict[str, _Reading] = {r.parameter: _Reading() for r in config.registers
                                               if r.enabled and r.available}
        self.status = DISCONNECTED
        self._last_exchange = 0.0          # monotonic time the last one ended
        self.message = ""
        self.cycles = 0
        self.overruns = 0
        self.cycle_ms: float | None = None
        self.recovery_attempts = 0
        self.reconnects = 0
        self.started_at: float | None = None

    @property
    def stale_after_s(self) -> float:
        interval = self.comm.polling_interval_ms / 1000
        return max(3 * interval, 2.0) + self.comm.timeout * len(self._blocks)

    @property
    def transport_factory(self) -> TransportFactory:
        """Opens this service's port (reused to reconnect with a changed map)."""
        return self._factory

    @property
    def blocks(self) -> list[planner.Block]:
        return list(self._blocks)

    # ---- lifecycle --------------------------------------------------------------

    def _serial_factory(self) -> rtu.Transport:
        c = self.comm
        return SerialTransport(self.port, c.baudrate, c.databits, c.parity, c.stopbits)

    def start(self, allow_unverified: bool = False) -> None:
        """``allow_unverified``: connect a valid map that isn't verified against the manufacturer's
        document (to check it on a real meter). Its readings are flagged as such."""
        if not (self.config.usable or (allow_unverified and self.config.testable)):
            raise MeterError(f"{self.config.manufacturer} {self.config.model} can't be used: "
                             f"{self.config.why_not_usable}")
        problems = self.comm.problems()
        if problems:
            raise MeterError(" ".join(problems))
        if not self.port:
            raise MeterError("Choose a COM port.")
        self.status, self.message = CONNECTING, f"Opening {self.port}…"
        try:
            self._transport = self._factory()
        except Exception as exc:                       # noqa: BLE001 - shown to the operator
            self.status = DISCONNECTED
            message = friendly_open_error(self.port, exc)
            self.log.note_error(message)
            raise MeterError(message) from None
        self.started_at = time.time()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="energy-meter-poll", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5 + self.comm.timeout * 2)
        self._close()
        self.status, self.message = DISCONNECTED, "Disconnected."

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _close(self) -> None:
        if self._transport is not None:
            self._transport.close()
            self._transport = None

    # ---- polling ----------------------------------------------------------------

    def _run(self) -> None:
        interval = self.comm.polling_interval_ms / 1000
        failed_cycles = 0
        next_due = time.monotonic()
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                any_ok = self._cycle()
            except OSError as exc:                          # the port is gone
                self.log.note_error(f"{self.port}: {exc}")
                if not self._recover(f"Lost {self.port}: {exc}"):
                    return
                failed_cycles = 0
                next_due = time.monotonic()
                continue
            self.cycles += 1
            self.cycle_ms = (time.monotonic() - started) * 1000
            if self.cycle_ms > self.comm.polling_interval_ms:
                self.overruns += 1
            if any_ok:
                failed_cycles = 0
                self.recovery_attempts = 0
                self.status, self.message = CONNECTED, "Receiving data."
            else:
                failed_cycles += 1
                if failed_cycles >= FAIL_CYCLES_ERROR:
                    self.status = COMM_ERROR
                    self.message = (f"No valid response for {failed_cycles} cycles: {self.log.last_error or 'no reply'}. "
                                    "Check the meter's power, slave ID, baud rate, parity and wiring.")
                if failed_cycles >= self.policy.fail_cycles_reconnect:
                    if not self._recover(self.message):
                        return
                    failed_cycles = 0
            self._notify()
            next_due = max(next_due + interval, time.monotonic())
            self._stop.wait(max(0.0, next_due - time.monotonic()))

    def _ask(self, block: planner.Block) -> rtu.Exchange:
        transport = self._transport
        if transport is None:
            raise OSError("port closed")
        pause = self._last_exchange + self.config.request_pause_ms / 1000 - time.monotonic()
        if pause > 0:
            time.sleep(pause)
        try:
            ex = rtu.transact(transport, self.comm.slave_id, block.function_code, block.address, block.count,
                              self.comm.timeout)
        finally:
            self._last_exchange = time.monotonic()
        self.log.record(ex)
        return ex

    def _cycle(self) -> bool:
        any_ok = False
        may_retry = self.status == CONNECTED        # a meter that doesn't answer at all isn't asked twice
        for block in list(self._blocks):
            if self._stop.is_set():
                break
            ex = self._ask(block)
            if ex.result in RETRY_RESULTS and may_retry and not self._stop.is_set():
                ex = self._ask(block)
                may_retry = ex.result not in RETRY_RESULTS      # still nothing: no more retries this cycle
            if ex.result == "ok":
                any_ok = True
                self._store_block(block, ex.registers, ex.time)
                continue
            if ex.result == "exception" and len(block.registers) > 1 and ex.response[2:3] == b"\x02":
                # the meter refused part of the block: read its registers one by one from now on
                at = self._blocks.index(block)
                self._blocks[at:at + 1] = planner.split(block)
                self.log.note_error(f"0x{block.address:04X} x{block.count} refused (illegal address): "
                                    "reading those registers one at a time.")
            with self._lock:
                for reg in block.registers:
                    self._readings[reg.parameter].error = ex.message
        return any_ok

    def _store_block(self, block: planner.Block, words: list[int], when: float) -> None:
        with self._lock:
            for reg in block.registers:
                reading = self._readings[reg.parameter]
                raw = block.words(words, reg)
                reading.raw = raw
                try:
                    reading.value = decode(raw, reg.layout, reg.scaling_factor, reg.unit_factor,
                                           self.config.overflow_msw, self.config.overflow_value)
                    reading.time, reading.error = when, ""
                except DecodeError as exc:
                    reading.error = str(exc)

    def _recover(self, why: str) -> bool:
        """Close and reopen the port per the policy. False: gave up (or Stop was pressed)."""
        self._close()
        while not self._stop.is_set():
            self.recovery_attempts += 1
            if self.recovery_attempts > self.policy.max_attempts:
                self.status = STOPPED
                self.message = (f"Recovery stopped after {self.policy.max_attempts} attempts ({why}). "
                                "Check the converter, cable, meter and settings, then press Connect.")
                self._notify()
                return False
            delay = self.policy.delay(self.recovery_attempts)
            self.status = RECOVERING
            self.message = (f"{why} Reconnecting in {delay:g} s (attempt {self.recovery_attempts} of "
                            f"{self.policy.max_attempts}).")
            self._notify()
            if self._stop.wait(delay):
                return False
            try:
                self._transport = self._factory()
            except Exception as exc:                       # noqa: BLE001 - retried
                self.log.note_error(friendly_open_error(self.port, exc))
                continue
            self.reconnects += 1
            self.status, self.message = CONNECTING, f"{self.port} reopened; waiting for the meter…"
            return True
        return False

    def _notify(self) -> None:
        if self._on_update is not None:
            try:
                self._on_update(self.snapshot())
            except Exception:                              # noqa: BLE001 - a consumer must not stop polling
                pass  # reviewed: a failing display callback must not stop polling

    # ---- the standard data --------------------------------------------------------

    def snapshot(self) -> MeterSnapshot:
        now = time.time()
        live = self.status == CONNECTED
        by_param = {r.parameter: r for r in self.config.registers}
        out: dict[str, Measurement] = {}
        cfg = self.config
        with self._lock:
            readings = {k: _Reading(v.value, v.time, v.error, list(v.raw)) for k, v in self._readings.items()}
        last_good = max((r.time for r in readings.values() if r.time), default=None)
        for p in parameters.PARAMETERS:
            reg = by_param.get(p.id)
            base = dict(parameter=p.id, name=p.name, category=p.category, unit=p.unit,
                        manufacturer=cfg.manufacturer, model=cfg.model)
            if reg is None or not reg.enabled or not reg.available:
                why = "Not provided by this meter." if reg is None or not reg.available else "Disabled in the config."
                out[p.id] = Measurement(value=None, timestamp=None, validity=UNSUPPORTED, message=why, **base)
                continue
            source = f"{reg.display_name} @ 0x{reg.address:04X}"
            base["unit_confirmed"] = reg.unit_confirmed
            r = readings[p.id]
            if r.error:
                out[p.id] = Measurement(value=None, timestamp=r.time, validity=INVALID, message=r.error,
                                        source=source, **base)
            elif r.time is None:
                out[p.id] = Measurement(value=None, timestamp=None, validity=NO_DATA, message="Not read yet.",
                                        source=source, **base)
            elif live and now - r.time <= self.stale_after_s:
                out[p.id] = Measurement(value=r.value, timestamp=r.time, validity=VALID, source=source, **base)
            else:
                out[p.id] = Measurement(value=r.value, timestamp=r.time, validity=STALE, source=source,
                                        message=f"Last good reading {now - r.time:.0f} s ago.", **base)
        return MeterSnapshot(
            manufacturer=cfg.manufacturer, model=cfg.model, timestamp=now,
            communication={"status": self.status, "message": self.message, "port": self.port,
                           "map_verified": cfg.verified,
                           "simulated": self.port == SIMULATOR_PORT, "slave_id": self.comm.slave_id,
                           "baudrate": self.comm.baudrate, "parity": self.comm.parity, "databits": self.comm.databits,
                           "stopbits": self.comm.stopbits, "timeout_s": self.comm.timeout,
                           "polling_interval_ms": self.comm.polling_interval_ms, "cycles": self.cycles,
                           "overruns": self.overruns, "cycle_ms": None if self.cycle_ms is None else round(self.cycle_ms),
                           "blocks": len(self._blocks), "reconnects": self.reconnects,
                           "recovery_attempts": self.recovery_attempts},
            freshness={"last_good_reading": last_good, "age_s": None if last_good is None else round(now - last_good, 1),
                       "stale_after_s": round(self.stale_after_s, 1)},
            measurements=out)

    def raw_readings(self) -> dict[str, Any]:
        with self._lock:
            return {k: {"raw": list(v.raw), "error": v.error} for k, v in self._readings.items()}
