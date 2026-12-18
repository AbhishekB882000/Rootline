"""Firmware Brownout state machine.

For each cycle, every firmware step is sent over BLE (the same update procedure as
Software Update), the charger reboots and reconnects, and its Software Version
(10 AC 52) must equal the step's expected version before the next step starts.

    start ─► read initial version (rotate the sequence if it matches a step)
          ─► send firmware ─► wait for reconnect ─► read version ─► verify
                 ▲                                                   │
                 └──── retry after RETRY_DELAY_S (failed transfer / mismatch / timeout)

The update selects mode 1 (acked) first. A missing data ACK ends the transfer at once
(BROWNOUT_PACKET_RETRIES = 0 restarts): mode 1 never resends a packet, because a resent block
is stored twice if only its ACK was lost, so the whole firmware is sent again instead.
             PASS ─► next firmware / next cycle ─► COMPLETED

A CRC rejection at VERIFY (EE EE) is a FAIL at once, never retried: the charger
received the whole image and refused it, so the update a customer attempted failed.

The runner drives the shared BleController and CommandRunner, so every TX/RX
still appears in the terminal. Callbacks scheduled for an earlier step are
ignored via a generation counter.

Each run is one Rootline session [A3-001], made by the dialog when Start is pressed: the packet
trace ({stem}_trace.log, line-buffered, write errors counted and shown) and the PDF report
({stem}_report.pdf) go into its folder. PASS / FAIL end it completed (a FAIL is a result),
Stop ends it aborted, a fatal error failed.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal, Slot
from rootline_common import timeutil
from rootline_common.datafile import SessionFile

from .. import config, rootline
from ..ble_controller import BleController
from ..commands.model import CommandDefinition
from ..commands.runner import CommandResult, CommandRunner
from ..firmware import format_size
from ..models import ConnectionState
from ..ota import trace
from ..ota.protocol import pad_image
from ..ota.trace import PacketEvent
from .model import (
    BrownoutReport,
    BrownoutState,
    EventEntry,
    EventType,
    FirmwareStep,
    HistoryEntry,
    StepSummary,
    format_duration,
    rotation_start,
    versions_match,
)

logger = logging.getLogger(__name__)

AUTOMATION_NAME = "Firmware Brownout"


class BrownoutRunner(QObject):
    automation_name = AUTOMATION_NAME
    trace_prefix = "Firmware_Brownout_Trace"
    pacing_note = "Minimum gap between data packets: {gap} ms; each packet still waits for its ACK."
    gap_ms = config.OTA_PACKET_GAP_MS
    rotate = True  # start after the step whose version the charger already runs

    state_changed = Signal(object)  # BrownoutState
    event_logged = Signal(object)  # EventEntry
    progress_changed = Signal()  # cycle / firmware / retries counters changed
    transfer_progress = Signal(int, int)  # bytes sent, total
    packet_logged = Signal(object)  # PacketEvent of a brownout transfer
    transfer_marker = Signal(str)  # a transfer starts: "Cycle 1 · FW 2 · name"
    finished = Signal(object)  # BrownoutReport

    def __init__(self, controller: BleController, commands: CommandRunner,
                 definitions: Callable[[], Sequence[CommandDefinition]],
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._controller = controller
        self._commands = commands
        self._definitions = definitions
        self._state = BrownoutState.IDLE
        self._connected = False
        self._address = ""
        self._device = ""
        self._generation = 0
        self._reset()

        controller.connection_state_changed.connect(self._on_connection_state)
        controller.update_finished.connect(self._on_update_finished)
        controller.update_progress.connect(self._on_update_progress)
        controller.update_packet.connect(self._on_packet)
        commands.finished.connect(self._on_command_finished)

    def _reset(self) -> None:
        self._steps: list[FirmwareStep] = []
        self._order: list[int] = []
        self._cycle_count = 1
        self._cycle = 0
        self._position = 0  # position in _order within the current cycle
        self._start_index = 0
        self._retry = 0
        self._initial_version = ""
        self._initial_read_attempts = 0
        self._last_actual = ""
        self._version_deadline = 0.0
        self._transfer_started = 0.0
        self._transfer_s = 0.0
        self._packet_retries = 0  # packet resends for the current step (all its transfers)
        self._crc_rejected = False  # the current transfer failed CRC verification
        self._trace: SessionFile | None = None
        self._trace_path = ""
        self._session: Any = None
        self._report_path: Path | None = None
        self._awaiting_version = False
        self._stop_requested = False
        self._fatal = False
        self._started_at = timeutil.now()
        self._ended_at = self._started_at
        self._history: list[HistoryEntry] = []
        self._events: list[EventEntry] = []

    # ---- public API ---------------------------------------------------------

    @property
    def state(self) -> BrownoutState:
        return self._state

    @property
    def running(self) -> bool:
        return self._state.running

    @property
    def cycle(self) -> int:
        return self._cycle

    @property
    def cycle_count(self) -> int:
        return self._cycle_count

    @property
    def firmware_position(self) -> int:
        """1-based position of the firmware being flashed in this cycle."""
        return min(self._position + 1, len(self._order)) if self._order else 0

    @property
    def firmware_total(self) -> int:
        return len(self._steps)

    @property
    def total_retries(self) -> int:
        return sum(entry.retries for entry in self._history) + self._retry

    @property
    def total_packet_retries(self) -> int:
        return sum(entry.packet_retries for entry in self._history) + self._packet_retries

    @property
    def has_results(self) -> bool:
        return bool(self._events)

    def can_start(self, steps: Sequence[FirmwareStep], cycles: int) -> bool:
        return not self.running and bool(steps) and cycles >= 1 and self._connected

    @property
    def session(self) -> Any:
        """The Rootline session of the current or last run (None before the first run)."""
        return self._session

    @property
    def report_path(self) -> Path | None:
        """The PDF report the last run wrote into its session folder (None: not written)."""
        return self._report_path

    def start(self, steps: Sequence[FirmwareStep], cycles: int, address: str, device: str,
              session: Any) -> bool:
        """``session``: the run's Rootline session (rootline.start_session); this runner ends it."""
        if not self.can_start(steps, cycles):
            return False
        self._reset()
        self._session = session
        self._steps = list(steps)
        self._cycle_count = cycles
        self._address = address
        self._device = device
        self._started_at = session.start_time
        self._open_trace()
        self._log(EventType.INFO, f"{self.automation_name} started on {device}.")
        if self._trace_path:
            self._log(EventType.INFO, f"Packet trace (every TX / RX): {self._trace_path}")
        self._log(EventType.INFO, self.pacing_note.format(**self._pacing_values()))  # a failure can be matched to it
        self._log(EventType.INFO, f"Sequence: {len(steps)} firmware file(s) | {cycles} cycle(s)")
        for number, step in enumerate(steps, 1):
            image = step.image
            self._log(EventType.INFO, f"FW {number}: {step.label} ({format_size(image.size)}, "
                                      f"CRC32 0x{image.crc32:08X}) - {step.mechanism} - "
                                      f"expected: {step.expected_version}")
        self._set_state(BrownoutState.READING_INITIAL_VERSION)
        self._log(EventType.INFO, "Reading the current firmware version (Software Version)…")
        self._read_version()
        return True

    def _pacing_values(self) -> dict[str, int]:
        """The values pacing_note is formatted with."""
        return {"gap": self.gap_ms}

    def stop(self) -> None:
        if not self.running:
            return
        self._stop_requested = True
        if self._state is BrownoutState.SENDING_FIRMWARE:
            self._controller.cancel_update()
        self._log(EventType.ERROR, "Automation stopped by the operator.")
        self._finish(BrownoutState.STOPPED)

    def report(self) -> BrownoutReport:
        end = self._ended_at if not self.running and self._state is not BrownoutState.IDLE else timeutil.now()
        return BrownoutReport(
            automation_name=self.automation_name,
            device=self._device,
            start_time=self._started_at,
            end_time=end,
            cycle_count=self._cycle_count,
            current_cycle=self._cycle,
            steps=[StepSummary(s.image.name, str(s.image.path), s.image.size, s.image.crc32,
                               s.expected_version, s.ack, s.name) for s in self._steps],
            initial_version=self._initial_version,
            start_fw_index=self._start_index,
            overall_result=self._overall_result(),
            history=list(self._history),
            events=list(self._events),
            trace_path=self._trace_path,
        )

    # ---- sequence -----------------------------------------------------------

    def _begin_sequence(self) -> None:
        expected = [step.expected_version for step in self._steps]
        self._start_index = rotation_start(self._initial_version, expected) if self.rotate else 0
        n = len(self._steps)
        self._order = [(self._start_index + i) % n for i in range(n)]
        if self._start_index:
            self._log(EventType.WARNING,
                      f"The charger is already at {self._initial_version}; the sequence starts at "
                      f"FW {self._start_index + 1} so the same version isn't flashed twice in a row.")
        self._cycle = 1
        self._position = 0
        self.progress_changed.emit()
        self._send_firmware()

    @property
    def _current_index(self) -> int:
        return self._order[self._position]

    @property
    def _current_step(self) -> FirmwareStep:
        return self._steps[self._current_index]

    def _send_firmware(self) -> None:
        if not self.running:
            return
        if not self._connected:
            self._wait_for_connection()
            return
        if self._commands.busy:  # a terminal command is still waiting; try again shortly
            self._later(1.0, self._send_firmware)
            return
        step = self._current_step
        image = step.image
        retry = f" (retry #{self._retry})" if self._retry else ""
        self._log(EventType.INFO,
                  f"Sending firmware {self._position + 1} / {len(self._order)} (FW {self._current_index + 1}): "
                  f"{step.label} - {step.mechanism}{retry}")
        self._set_state(BrownoutState.SENDING_FIRMWARE)
        self._transfer_started = time.monotonic()
        self._transfer_s = 0.0
        self._crc_rejected = False
        marker = (f"Cycle {self._cycle} · FW {self._current_index + 1} · {step.label} · {step.mechanism}"
                  f"{retry} · {image.size:,} bytes · CRC32 0x{image.crc32:08X}")
        self._trace_line(f"==== {timeutil.iso(timeutil.now())}  {marker} ====")
        self.transfer_marker.emit(marker)
        self.transfer_progress.emit(0, image.size)
        self._start_transfer(step)

    def _start_transfer(self, step: FirmwareStep) -> None:
        """Mode 1 (acked): the image padded to OTA_PAD_TO."""
        self._controller.start_update(pad_image(step.image.data, config.OTA_PAD_TO),
                                      packet_retries=config.BROWNOUT_PACKET_RETRIES,
                                      gap_s=self.gap_ms / 1000)

    def _wait_for_connection(self) -> None:
        self._set_state(BrownoutState.WAITING_CONNECTION)
        self._log(EventType.WARNING, "Charger not connected - waiting for it to connect (no timeout).")
        self._ensure_reconnecting()

    def _advance(self) -> None:
        self._retry = 0
        self._packet_retries = 0
        self._last_actual = ""
        self._position += 1
        if self._position >= len(self._order):
            if self._cycle >= self._cycle_count:
                self.progress_changed.emit()
                self._log(EventType.SUCCESS, f"All {self._cycle_count} cycle(s) completed.")
                self._finish(BrownoutState.COMPLETED)
                return
            self._log(EventType.SUCCESS, f"Cycle {self._cycle} complete - starting cycle {self._cycle + 1}")
            self._cycle += 1
            self._position = 0
        else:
            self._log(EventType.INFO, f"Moving to firmware {self._position + 1} / {len(self._order)}")
        self.progress_changed.emit()
        self._set_state(BrownoutState.SENDING_FIRMWARE)  # leave WAITING_VERSION before the pause
        self._later(config.BROWNOUT_STEP_DELAY_S, self._send_firmware)

    def _retry_firmware(self, reason: str) -> None:
        self._retry += 1
        self.progress_changed.emit()
        if self._retry > config.BROWNOUT_MAX_RETRIES:
            self._retry -= 1
            self._fail_firmware(f"after {config.BROWNOUT_MAX_RETRIES} retries: {reason}")
            return
        self._set_state(BrownoutState.RETRY_FIRMWARE)
        self._log(EventType.WARNING,
                  f"Retrying firmware FW {self._current_index + 1} (retry #{self._retry}): {reason}")
        self._later(config.BROWNOUT_RETRY_DELAY_S, self._send_firmware)

    def _fail_firmware(self, reason: str) -> None:
        """Record the current step as FAIL, then stop or move on (BROWNOUT_STOP_ON_FAIL)."""
        step = self._current_step
        self._record(passed=False, actual=self._last_actual or "(not read)")
        self._log(EventType.ERROR,
                  f"Firmware Verification FAIL - FW {self._current_index + 1} ({step.label}) failed "
                  f"{reason}")
        if config.BROWNOUT_STOP_ON_FAIL:
            self._fatal = True
            self._finish(BrownoutState.FAILED)
        else:
            self._advance()

    def _record(self, *, passed: bool, actual: str) -> None:
        step = self._current_step
        self._history.append(HistoryEntry(
            cycle=self._cycle, fw_index=self._current_index, file_name=step.image.name,
            expected=step.expected_version, actual=actual, passed=passed,
            timestamp=timeutil.now(), retries=self._retry, transfer_s=self._transfer_s,
            packet_retries=self._packet_retries,
        ))

    # ---- version reads ------------------------------------------------------

    def _version_command(self) -> CommandDefinition | None:
        return next((c for c in self._definitions()
                     if c.header.upper() == config.OTA_VERIFY_HEADER and c.readable), None)

    def _read_version(self) -> None:
        if not self.running:
            return
        command = self._version_command()
        if command is None:
            self._log(EventType.ERROR, f"No saved readable command with header {config.OTA_VERIFY_HEADER} "
                                       "(Software Version); add it in Commands.")
            self._fatal = True
            self._finish(BrownoutState.FAILED)
            return
        if not self._connected or self._commands.busy:
            self._later(1.0, self._read_version)
            return
        self._awaiting_version = self._commands.execute(command, command.read_function)
        if not self._awaiting_version:
            self._later(config.RETRY_DELAY_S, self._read_version)

    @Slot(object)
    def _on_command_finished(self, result: CommandResult) -> None:
        if not self._awaiting_version:
            return
        self._awaiting_version = False
        if self._state is BrownoutState.READING_INITIAL_VERSION:
            self._on_initial_version(result)
        elif self._state is BrownoutState.WAITING_VERSION:
            self._on_version(result)

    def _on_initial_version(self, result: CommandResult) -> None:
        if result.ok and result.value:
            self._initial_version = result.value.strip()
            self._log(EventType.SUCCESS, f"Current firmware version: {self._initial_version}")
            self._begin_sequence()
            return
        self._initial_read_attempts += 1
        if self._initial_read_attempts < config.BROWNOUT_INITIAL_READ_ATTEMPTS:
            self._later(config.RETRY_DELAY_S, self._read_version)
            return
        self._log(EventType.WARNING,
                  f"Could not read the current version ({result.summary()}) - starting from FW 1")
        self._begin_sequence()

    def _on_version(self, result: CommandResult) -> None:
        if result.ok and result.value:
            actual = result.value.strip()
            self._last_actual = actual
            self._log(EventType.SUCCESS, f"Software Version received: {actual}")
            self._verify(actual)
            return
        if time.monotonic() >= self._version_deadline:
            self._retry_firmware(f"version not read within {config.BROWNOUT_VERSION_TIMEOUT_S:g} s "
                                 f"({result.summary()})")
            return
        self._later(config.BROWNOUT_VERSION_POLL_S, self._read_version)

    def _verify(self, actual: str) -> None:
        expected = self._current_step.expected_version
        if versions_match(expected, actual):
            self._record(passed=True, actual=actual)
            self._log(EventType.SUCCESS,
                      f"Firmware Verification PASS - Expected: {expected} Received: {actual}")
            self._advance()
        else:
            self._log(EventType.ERROR,
                      f"Firmware Verification mismatch - Expected: {expected} Received: {actual}")
            self._retry_firmware(f"expected {expected}, received {actual}")

    def _start_version_window(self) -> None:
        self._set_state(BrownoutState.WAITING_VERSION)
        self._version_deadline = time.monotonic() + config.BROWNOUT_VERSION_TIMEOUT_S
        self._log(EventType.INFO, f"Reading the Software Version in {config.OTA_VERIFY_DELAY_S:g} s…")
        self._later(config.OTA_VERIFY_DELAY_S, self._read_version)

    # ---- controller events --------------------------------------------------

    @Slot(int, int)
    def _on_update_progress(self, sent: int, total: int) -> None:
        if self._state is BrownoutState.SENDING_FIRMWARE:
            self.transfer_progress.emit(sent, total)

    @Slot(object)
    def _on_packet(self, event: PacketEvent) -> None:
        if self._state is not BrownoutState.SENDING_FIRMWARE:
            return
        self._trace_line(trace.format_event(event))
        self.packet_logged.emit(event)
        if event.kind == trace.RETRY:
            self._packet_retries += 1
            self.progress_changed.emit()
            self._log(EventType.WARNING, f"Packet retry at {event.location}: {event.note}")
        elif event.kind == trace.FAIL:
            self._log(EventType.ERROR, f"Transfer failed at {event.location}: {event.note}")
            if event.step == "VERIFY" and trace.CAUSES["EEEE_VERIFY"] in event.note:
                self._crc_rejected = True
            elif event.step == "END" and "EE EE" in event.note:  # mode 0: EE EE to 03 25 25
                self._crc_rejected = True

    @Slot(bool, str)
    def _on_update_finished(self, ok: bool, message: str) -> None:
        if self._state is not BrownoutState.SENDING_FIRMWARE:
            return
        self._transfer_s = time.monotonic() - self._transfer_started
        if not ok:
            self._log(EventType.ERROR, f"Firmware transfer failed after "
                                       f"{format_duration(self._transfer_s)}: {message}")
            if self._crc_rejected:
                self._fail_firmware(f"CRC verification (not retried - the update was attempted and "
                                    f"refused): {message}")
            else:
                self._retry_firmware(f"transfer failed - {message}")
            return
        self._log(EventType.SUCCESS, f"Firmware sent in {format_duration(self._transfer_s)} - "
                                     "CRC accepted by the charger")
        if self._connected:
            # The charger can take a while after VERIFY before it resets and drops the link.
            self._log(EventType.INFO, "Waiting for the charger to reboot and install the firmware "
                                      f"(link drop expected within {config.BROWNOUT_NO_REBOOT_GRACE_S:g} s)…")
        else:
            self._log(EventType.INFO, "Charger rebooting to install - waiting for it to reconnect…")
        self._await_reconnect()
        self._later(config.BROWNOUT_NO_REBOOT_GRACE_S, self._check_no_reboot)

    def _await_reconnect(self) -> None:
        self._set_state(BrownoutState.WAITING_RECONNECT)
        timeout = config.BROWNOUT_RECONNECT_TIMEOUT_S
        self._later(timeout, lambda: self._retry_firmware(f"charger did not reconnect within {timeout:g} s"))

    def _check_no_reboot(self) -> None:
        if self._connected:
            # The link never dropped after VERIFY; read the version on the current link.
            self._log(EventType.WARNING,
                      f"The charger kept the connection for {config.BROWNOUT_NO_REBOOT_GRACE_S:g} s after "
                      "VERIFY (no reboot seen); reading the version on the current link.")
            self._start_version_window()

    @Slot(object, str)
    def _on_connection_state(self, state: ConnectionState, address: str) -> None:
        was_connected = self._connected
        self._connected = state is ConnectionState.CONNECTED
        if address and not self.running:
            self._address = address
        if not self.running:
            return
        if self._connected and not was_connected:
            self._log(EventType.SUCCESS, "Charger connected")
            if self._state is BrownoutState.WAITING_RECONNECT:
                self._start_version_window()
            elif self._state is BrownoutState.WAITING_CONNECTION:
                self._later(config.OTA_VERIFY_DELAY_S, self._send_firmware)
        elif was_connected and not self._connected:
            if self._state is BrownoutState.WAITING_RECONNECT:
                self._log(EventType.INFO, "Charger disconnected - rebooting to install the firmware")
            else:
                self._log(EventType.WARNING, "Charger disconnected")
            if self._state is BrownoutState.WAITING_VERSION:
                self._await_reconnect()  # still rebooting
        if state is ConnectionState.DISCONNECTED:
            self._ensure_reconnecting()

    def _ensure_reconnecting(self) -> None:
        """Auto-reconnect gave up (or is off): keep trying the charger ourselves."""

        def retry() -> None:
            if not self._connected and self._address:
                self._log(EventType.INFO, f"Reconnecting to {self._address}…")
                self._controller.connect_device(self._address)

        self._later(config.BROWNOUT_RECONNECT_RETRY_S, retry)

    # ---- helpers ------------------------------------------------------------

    def _set_state(self, state: BrownoutState) -> None:
        self._generation += 1
        self._state = state
        self.state_changed.emit(state)

    def _later(self, seconds: float, callback: Callable[[], None]) -> None:
        """Run ``callback`` after ``seconds`` unless the state changes first."""
        generation = self._generation

        def fire() -> None:
            if self.running and self._generation == generation:
                callback()

        QTimer.singleShot(int(seconds * 1000), self, fire)

    def _log(self, kind: EventType, message: str) -> None:
        entry = EventEntry(timeutil.now(), kind, message)
        self._events.append(entry)
        logger.info("[brownout] %s", message)
        self._trace_line(f"#### {entry.timestamp:%H:%M:%S} {kind.value.upper()}: {message}")
        self.event_logged.emit(entry)

    def _open_trace(self) -> None:
        name = f"{self._session.stem}_trace.log"
        try:
            self._trace = SessionFile(self._session, name, on_error=self._trace_failed)
        except OSError as exc:
            logger.error("Could not create the packet trace %s: %s", name, exc)
            self._session.mark_failed(f"packet trace not created: {exc}")
            return
        self._trace_path = str(self._trace.path)

    def _trace_failed(self, log_file: SessionFile) -> None:
        """First write error of the trace (SessionFile counts the rest and marks the session
        failed). Called inside the trace's own lock: logs without writing to the trace."""
        entry = EventEntry(timeutil.now(), EventType.ERROR,
                           f"LOGGING FAILED: {log_file.path.name}: {log_file.last_error}")
        self._events.append(entry)
        logger.error("[brownout] %s", entry.message)
        self.event_logged.emit(entry)

    def _trace_line(self, line: str) -> None:
        if self._trace is None or self._trace.closed:
            return
        self._trace.write_line(line)

    def _close_trace(self) -> None:
        if self._trace is not None:
            self._trace.close()

    def _write_report(self, report: BrownoutReport) -> Path | None:
        """The PDF into the session folder. A failure is shown and marks the session failed."""
        try:
            from .report import write_report
            return Path(write_report(report, rootline.session_file(self._session, "report", ".pdf")))
        except Exception as exc:  # noqa: BLE001 - a report error must not break the window
            logger.exception("Report generation failed")
            self._session.mark_failed(f"report not written: {exc}")
            return None

    def _end_session(self, report: BrownoutReport) -> None:
        result = report.overall_result
        status = "aborted" if result == "STOPPED" else "failed" if self._fatal else "completed"
        rootline.end_session(self._session, status,
                             {"result": result, "passed": report.passed, "failed": report.failed,
                              "report": self._report_path.name if self._report_path else None},
                             reason="stopped by the operator" if status == "aborted" else
                             f"{self.automation_name} ended with an error")

    def _overall_result(self) -> str:
        if self._stop_requested:
            return "STOPPED"
        if self._state is BrownoutState.COMPLETED and not self._fatal and all(h.passed for h in self._history):
            return "PASS"
        if self.running:
            return "RUNNING"
        return "FAIL"

    def _finish(self, state: BrownoutState) -> None:
        self._awaiting_version = False
        self._ended_at = timeutil.now()
        self._set_state(state)
        report = self.report()
        self._log(
            EventType.SUCCESS if report.overall_result == "PASS" else
            EventType.WARNING if report.overall_result == "STOPPED" else EventType.ERROR,
            f"Automation {report.overall_result} - {report.passed} passed, {report.failed} failed, "
            f"{report.retries} retries, {report.packet_retries} packet retries in "
            f"{format_duration(report.duration_s)}")
        self._close_trace()
        report = self.report()
        self._report_path = self._write_report(report)
        self._end_session(report)
        self.finished.emit(self.report())
