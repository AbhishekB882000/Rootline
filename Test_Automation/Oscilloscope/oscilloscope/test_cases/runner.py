"""Runs a CP test sequence on its own thread (docs/ARCHITECTURE.md §5).

The runner pauses the live view, claims the instrument exclusively, applies the setup, then for each
test: captures (single → acquire), stores every waveform with its hash, evaluates, and records the
verdict, measurements and events in the session as it goes. A communication failure turns the test
in progress, and every remaining one, into ERROR; nothing is ever reported as PASS without data.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from oscilloscope.acquisition.manager import AcquisitionManager
from oscilloscope.communication.comms_manager import CommunicationManager
from oscilloscope.drivers.errors import CommunicationError, OscilloscopeError, UnsupportedFeature
from oscilloscope.models.session import EventCategory, EventLevel, SessionStatus, now
from oscilloscope.models.settings import AcquisitionSettings, ChannelSettings, TimebaseSettings, TriggerSettings
from oscilloscope.models.test_result import TestResult, TestStatus
from oscilloscope.models.waveform import Waveform
from oscilloscope.session_logger.session_manager import SessionManager
from oscilloscope.test_cases.base_test import CpTest, Outcome, TestContext

LOGGER = logging.getLogger(__name__)
RUNNER_OWNER = "test_runner"


@dataclass(frozen=True)
class InstrumentSetup:
    channels: tuple[ChannelSettings, ...]
    timebase: TimebaseSettings
    trigger: TriggerSettings
    acquisition: AcquisitionSettings | None = None


def default_cp_setup(cp_channel: str = "CH1", probe_atten: float = 10.0, contactor_channel: str | None = None,
                     ) -> InstrumentSetup:
    """CP acquisition per the README quick start: 5 V/div, 1 ms/div (10 periods at 1 kHz), edge trigger
    on the CP channel rising at 0 V in AUTO (so DC states E/F still capture), 100 k points
    (0.1 µs/sample, enough samples on a 1–2 µs edge)."""
    channels = [ChannelSettings(cp_channel, True, 5.0, 0.0, "DC", probe_atten)]
    if contactor_channel:
        channels.append(ChannelSettings(contactor_channel, True, 5.0, 0.0, "DC", probe_atten))
    return InstrumentSetup(tuple(channels), TimebaseSettings(1e-3, 0.0), TriggerSettings(cp_channel, 0.0, "RISE", "AUTO"),
                           AcquisitionSettings("NORMAL", 100_000, None))


class TestRunner(threading.Thread):
    __test__ = False

    def __init__(self, comms: CommunicationManager, sessions: SessionManager, tests: Sequence[CpTest],
                 ctx: TestContext, setup: InstrumentSetup | None, *, acquisition: AcquisitionManager | None = None,
                 on_result: Callable[[TestResult], None] | None = None,
                 on_progress: Callable[[str], None] | None = None,
                 on_finished: Callable[[list[TestResult]], None] | None = None,
                 trigger_timeout_s: float = 2.0, sleep: Callable[[float], None] = time.sleep) -> None:
        super().__init__(name="osc-test-runner", daemon=True)
        self.comms = comms
        self.sessions = sessions
        self.tests = list(tests)
        self.ctx = ctx
        self.setup = setup
        self.acquisition = acquisition
        self._on_result = on_result or (lambda r: None)
        self._on_progress = on_progress or (lambda m: None)
        self._on_finished = on_finished or (lambda rs: None)
        self.trigger_timeout_s = trigger_timeout_s
        self._sleep = sleep
        self._stop_req = threading.Event()
        self._resume = threading.Event()
        self._resume.set()
        self.results: list[TestResult] = []
        self._link_lost: str | None = None

    # ---- control --------------------------------------------------------------------------

    def stop_sequence(self) -> None:
        self._stop_req.set()
        self._resume.set()

    def pause_sequence(self) -> None:
        self._resume.clear()

    def resume_sequence(self) -> None:
        self._resume.set()

    @property
    def paused(self) -> bool:
        return not self._resume.is_set()

    # ---- thread ---------------------------------------------------------------------------

    def run(self) -> None:
        claimed = False
        try:
            if self.acquisition is not None and not self.acquisition.pause_for_runner():
                raise OscilloscopeError("Live view did not pause; can't take the instrument")
            if not self.comms.claim(RUNNER_OWNER, timeout=5.0):
                raise OscilloscopeError(f"Instrument is in use by {self.comms.owner}")
            claimed = True
            self.sessions.set_status(SessionStatus.RUNNING)
            if self.setup is not None:
                self._apply_setup(self.setup)
            for test in self.tests:
                if self._stop_req.is_set():
                    self._finish_unrun(test, TestStatus.NOT_TESTED, "sequence stopped by the user")
                    continue
                self._wait_if_paused()
                if self._link_lost:
                    self._finish_unrun(test, TestStatus.ERROR, f"communication lost: {self._link_lost}")
                    continue
                self._run_one(test)
        except Exception as exc:  # noqa: BLE001 - reported as ERROR results and an event
            LOGGER.exception("Test sequence failed")
            self.sessions.log(EventLevel.ERROR, EventCategory.ERROR, f"Test sequence failed: {exc}")
            done = {r.test_id for r in self.results}
            for test in self.tests:
                if test.definition.test_id not in done:
                    self._finish_unrun(test, TestStatus.ERROR, f"sequence failed: {exc}")
        finally:
            if claimed:
                self.comms.release(RUNNER_OWNER)
            if self.acquisition is not None:
                self.acquisition.resume_after_runner()
            self._on_finished(list(self.results))

    def _wait_if_paused(self) -> None:
        if self._resume.is_set():
            return
        self.sessions.set_status(SessionStatus.PAUSED)
        self.sessions.log(EventLevel.INFO, EventCategory.USER_ACTION, "Sequence paused")
        self._resume.wait()
        if not self._stop_req.is_set():
            self.sessions.set_status(SessionStatus.RUNNING)
            self.sessions.log(EventLevel.INFO, EventCategory.USER_ACTION, "Sequence resumed")

    def _apply_setup(self, setup: InstrumentSetup) -> None:
        with self.comms.transaction(owner=RUNNER_OWNER) as drv:
            for ch in setup.channels:
                drv.configure_channel(ch.channel, ch.enabled, ch.volts_per_div, ch.offset, ch.coupling,
                                      ch.probe_atten, ch.bw_limit)
                self.sessions.record_configuration(channel=ch)
            drv.configure_timebase(setup.timebase.sec_per_div, setup.timebase.position)
            tr = setup.trigger
            drv.configure_trigger(tr.source, tr.level, tr.slope, tr.mode)
            if setup.acquisition is not None:
                acq = setup.acquisition
                try:
                    drv.configure_acquisition(acq.mode, acq.record_length, acq.sample_rate)
                except UnsupportedFeature as exc:
                    self.sessions.log(EventLevel.WARNING, EventCategory.WARNING,
                                      f"Acquisition settings not applied: {exc.reason}")
            self.sessions.record_configuration(timebase=setup.timebase, trigger=tr, acquisition=setup.acquisition)
        self.sessions.log(EventLevel.INFO, EventCategory.CONFIG_CHANGE, "Test setup applied",
                          {"channels": [c.to_dict() for c in setup.channels], "timebase": setup.timebase.to_dict(),
                           "trigger": setup.trigger.to_dict()})

    def _channels(self) -> list[str]:
        chans = [self.ctx.cp_channel]
        if self.ctx.contactor_channel:
            chans.append(self.ctx.contactor_channel)
        return chans

    def _capture(self) -> dict[str, Waveform] | None:
        """One triggered capture, stored. None when nothing triggered."""
        with self.comms.transaction(owner=RUNNER_OWNER) as drv:
            if not drv.single(self.trigger_timeout_s):
                return None
            capture = {ch: drv.acquire_waveform(ch) for ch in self._channels()}
        for wf in capture.values():
            stored = self.sessions.save_waveform(wf)
            self.sessions.log(EventLevel.INFO, EventCategory.CAPTURE, f"{wf.channel} captured ({wf.n} samples)",
                              {"waveform_id": wf.waveform_id, "sha256": stored.sha256, "origin": wf.origin})
        return capture

    def _run_one(self, test: CpTest) -> None:
        d = test.definition
        started = now()
        self._on_progress(f"{d.test_id} {d.name}…")
        self.sessions.log(EventLevel.INFO, EventCategory.TEST_START, f"{d.test_id} {d.name} started")
        reason = test.precondition(self.ctx)
        if reason:
            self._record(test, started, Outcome(TestStatus.NOT_TESTED, reason), [])
            return
        captures: list[dict[str, Waveform]] = []
        try:
            count = test.capture_count(self.ctx)
            interval = self.ctx.limits.engineering.get("transition_interval_s", 1.0) if count > 1 else 0.0
            for i in range(count):
                if self._stop_req.is_set():
                    self._record(test, started, Outcome(TestStatus.NOT_TESTED, "stopped by the user during capture"),
                                 captures)
                    return
                capture = self._capture()
                if capture is None:
                    self.sessions.log(EventLevel.WARNING, EventCategory.WARNING,
                                      f"{d.test_id}: no trigger within {self.trigger_timeout_s:g} s")
                    self._record(test, started, Outcome(TestStatus.NOT_TESTED,
                                 f"No trigger within {self.trigger_timeout_s:g} s. Check trigger level/source."),
                                 captures)
                    return
                captures.append(capture)
                if count > 1:
                    self._on_progress(f"{d.test_id}: capture {i + 1}/{count}")
                    if i < count - 1:
                        self._sleep(interval)
        except CommunicationError as exc:
            self._link_lost = str(exc)
            self.sessions.log(EventLevel.ERROR, EventCategory.COMM_ERROR, f"{d.test_id}: {exc}",
                              {"instrument_errors": exc.instrument_errors})
            self._record(test, started, Outcome(TestStatus.ERROR, f"communication failure: {exc}"), captures)
            return
        except OscilloscopeError as exc:
            self.sessions.log(EventLevel.ERROR, EventCategory.ERROR, f"{d.test_id}: {exc}")
            self._record(test, started, Outcome(TestStatus.ERROR, f"acquisition failure: {exc}"), captures)
            return
        try:
            outcome = test.evaluate(self.ctx, captures)
        except Exception as exc:  # noqa: BLE001 - a processing bug becomes an ERROR verdict, logged with traceback
            LOGGER.exception("%s evaluation failed", d.test_id)
            outcome = Outcome(TestStatus.ERROR, f"processing failure: {type(exc).__name__}: {exc}")
        self._record(test, started, outcome, captures)

    def _record(self, test: CpTest, started, outcome: Outcome, captures: list[dict[str, Waveform]]) -> None:  # type: ignore[no-untyped-def]
        d = test.definition
        wf = None
        if captures:
            idx = min(outcome.waveform_index, len(captures) - 1)
            wf = captures[idx].get(self.ctx.cp_channel)
        status = outcome.status
        message = outcome.message
        if status in (TestStatus.PASS, TestStatus.FAIL) and wf is None:
            status, message = TestStatus.ERROR, f"verdict without a stored waveform refused: {message}"
        origin = wf.origin if wf is not None else ("SIMULATED" if self._simulated() else "HARDWARE")
        result = TestResult(test_id=d.test_id, name=d.name, status=status, origin=origin,  # type: ignore[arg-type]
                            started_at=started, ended_at=now(), measured=outcome.measured, expected=outcome.expected,
                            tolerance=outcome.tolerance, unit=outcome.unit, clause=d.clause,
                            limit_verified=outcome.limit_verified, waveform_id=wf.waveform_id if wf else None,
                            message=message or status.value)
        self.sessions.record_result(result, d.description)
        for m in outcome.measurements:
            self.sessions.record_measurement(m, d.test_id)
        category = EventCategory.TEST_FAIL if status is TestStatus.FAIL else EventCategory.TEST_END
        self.sessions.log(EventLevel.WARNING if status in (TestStatus.FAIL, TestStatus.ERROR) else EventLevel.INFO,
                          category, f"{d.test_id} {status.value}: {message}")
        self.results.append(result)
        self._on_result(result)

    def _finish_unrun(self, test: CpTest, status: TestStatus, reason: str) -> None:
        self._record(test, now(), Outcome(status, reason), [])

    def _simulated(self) -> bool:
        return self.comms.driver.simulated
