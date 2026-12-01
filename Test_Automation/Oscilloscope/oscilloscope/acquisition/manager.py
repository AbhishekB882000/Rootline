"""Live view and single captures for the UI; hands the instrument to the test runner on request."""
from __future__ import annotations

import logging
from collections.abc import Callable, Sequence

from oscilloscope.acquisition.worker import LIVE_VIEW_OWNER, AcquisitionWorker, Frame, FrameQueue
from oscilloscope.communication.comms_manager import CommunicationManager
from oscilloscope.drivers.errors import AcquisitionError

LOGGER = logging.getLogger(__name__)


class AcquisitionManager:
    def __init__(self, comms: CommunicationManager, on_error: Callable[[Exception], None], *,
                 trigger_timeout_s: float = 1.0, queue_size: int = 3) -> None:
        self.comms = comms
        self._on_error = on_error
        self._trigger_timeout_s = trigger_timeout_s
        self.frames = FrameQueue(queue_size)
        self._worker: AcquisitionWorker | None = None
        self._paused_for_runner = False

    @property
    def running(self) -> bool:
        return self._worker is not None and self._worker.is_alive()

    def start(self, channels: Sequence[str]) -> None:
        """Start live acquisition on ``channels`` (restarts if already running)."""
        self.stop()
        self._worker = AcquisitionWorker(self.comms, channels, self.frames, on_error=self._on_error,
                                         trigger_timeout_s=self._trigger_timeout_s)
        self._worker.start()

    def stop(self) -> None:
        if self._worker is not None:
            if not self._worker.stop(timeout=5):
                LOGGER.warning("Acquisition worker did not stop within 5 s")
            self._worker = None

    def latest_frame(self) -> Frame | None:
        return self.frames.latest()

    def single(self, channels: Sequence[str], timeout_s: float | None = None) -> Frame:
        """One triggered capture of ``channels`` (live view must be stopped)."""
        if self.running:
            raise AcquisitionError("Stop the live view before a single capture")
        with self.comms.transaction(owner=LIVE_VIEW_OWNER) as drv:
            if not drv.single(timeout_s or self._trigger_timeout_s):
                raise AcquisitionError(f"No trigger within {timeout_s or self._trigger_timeout_s:g} s. "
                                       "Check the trigger level and source.")
            frame = Frame(0, {ch: drv.acquire_waveform(ch) for ch in channels})
        self.frames.put(frame)
        return frame

    def pause_for_runner(self, timeout: float = 5.0) -> bool:
        """Idle the live view so the test runner can claim the instrument."""
        if not self.running:
            return True
        assert self._worker is not None
        ok = self._worker.pause(timeout)
        self._paused_for_runner = ok
        return ok

    def resume_after_runner(self) -> None:
        if self._paused_for_runner and self._worker is not None:
            self._worker.resume()
        self._paused_for_runner = False
