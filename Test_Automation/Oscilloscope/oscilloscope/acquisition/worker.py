"""Background acquisition (CLAUDE.md rule 11): the UI thread never talks to the instrument.

Loop: arm (``single``) → wait for the trigger → fetch every selected channel in **one**
transaction → push a :class:`Frame` onto a bounded :class:`FrameQueue` that drops the oldest
frame when the viewer can't keep up.

The test runner takes over the instrument with :meth:`AcquisitionWorker.pause`, which returns only
once the worker has confirmed it is idle, and then claims the CommunicationManager.

Errors are never swallowed: each one goes to ``on_error``. A communication error ends the loop
(the ConnectionManager decides whether the link comes back); other module errors are reported and
the loop continues after ``retry_delay_s``; anything unexpected is reported and ends the loop.
"""
from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from oscilloscope.communication.comms_manager import CommunicationManager
from oscilloscope.drivers.errors import CommunicationError, InstrumentBusy, OscilloscopeError
from oscilloscope.models.waveform import Waveform

LOGGER = logging.getLogger(__name__)

LIVE_VIEW_OWNER = "live_view"


@dataclass(frozen=True)
class Frame:
    """One trigger's worth of waveforms (all from the same acquisition)."""

    sequence: int
    waveforms: dict[str, Waveform] = field(hash=False)

    @property
    def simulated(self) -> bool:
        return any(w.simulated for w in self.waveforms.values())


class FrameQueue:
    """Thread-safe bounded queue; ``put`` drops the oldest frame when full (live view wants the
    newest picture, not a backlog)."""

    def __init__(self, maxsize: int = 3) -> None:
        if maxsize < 1:
            raise ValueError("maxsize must be >= 1")
        self._items: deque[Frame] = deque(maxlen=maxsize)
        self._cond = threading.Condition()
        self.dropped = 0

    def put(self, frame: Frame) -> None:
        with self._cond:
            if len(self._items) == self._items.maxlen:
                self.dropped += 1
            self._items.append(frame)
            self._cond.notify_all()

    def get(self, timeout: float | None = None) -> Frame | None:
        """Oldest waiting frame, or None after ``timeout`` s."""
        with self._cond:
            if not self._cond.wait_for(lambda: bool(self._items), timeout=timeout):
                return None
            return self._items.popleft()

    def latest(self) -> Frame | None:
        """Newest frame, discarding older ones (what a viewer polling from a UI timer wants)."""
        with self._cond:
            if not self._items:
                return None
            frame = self._items[-1]
            self._items.clear()
            return frame

    def __len__(self) -> int:
        with self._cond:
            return len(self._items)


class AcquisitionWorker(threading.Thread):
    """Runs the live acquisition loop on its own thread."""

    def __init__(self, comms: CommunicationManager, channels: Sequence[str], frames: FrameQueue, *,
                 on_error: Callable[[Exception], None], trigger_timeout_s: float = 1.0,
                 retry_delay_s: float = 0.5, owner: str = LIVE_VIEW_OWNER) -> None:
        super().__init__(name="osc-acquisition", daemon=True)
        if not channels:
            raise ValueError("select at least one channel")
        if trigger_timeout_s <= 0:
            raise ValueError("trigger_timeout_s must be > 0")
        self._comms = comms
        self._channels = tuple(channels)
        self._frames = frames
        self._on_error = on_error
        self._trigger_timeout_s = trigger_timeout_s
        self._retry_delay_s = retry_delay_s
        self._owner = owner
        self._stop_req = threading.Event()
        self._pause_req = threading.Event()
        self._paused = threading.Event()
        self._sequence = 0
        self.no_trigger_count = 0
        self.stopped_by_error: Exception | None = None

    # ---- control (any thread) ----------------------------------------------------------

    def pause(self, timeout: float | None = None) -> bool:
        """Ask the loop to idle and wait until it has (it finishes the frame in progress first).
        True once paused; False on timeout or if the worker is no longer running."""
        self._pause_req.set()
        if not self.is_alive():
            return False
        return self._paused.wait(timeout)

    def resume(self) -> None:
        self._pause_req.clear()

    @property
    def paused(self) -> bool:
        return self._paused.is_set()

    def stop(self, timeout: float | None = 5.0) -> bool:
        """End the loop and join. True when the thread has finished."""
        self._stop_req.set()
        self._pause_req.clear()
        if self.is_alive() and threading.current_thread() is not self:
            self.join(timeout)
        return not self.is_alive()

    # ---- loop (worker thread) ----------------------------------------------------------

    def run(self) -> None:
        LOGGER.info("Acquisition started on %s", ", ".join(self._channels))
        try:
            while not self._stop_req.is_set():
                if self._pause_req.is_set():
                    self._paused.set()
                    while self._pause_req.is_set() and not self._stop_req.is_set():
                        self._stop_req.wait(0.02)
                    self._paused.clear()
                    continue
                self._acquire_once()
        finally:
            self._paused.set()
            LOGGER.info("Acquisition stopped")

    def _acquire_once(self) -> None:
        try:
            with self._comms.transaction(owner=self._owner, timeout=self._trigger_timeout_s) as drv:
                if not drv.single(self._trigger_timeout_s):
                    self.no_trigger_count += 1
                    return
                waveforms = {ch: drv.acquire_waveform(ch) for ch in self._channels}
        except InstrumentBusy:
            self._stop_req.wait(self._retry_delay_s)     # someone else owns it; try again later
            return
        except CommunicationError as exc:
            self.stopped_by_error = exc
            self._report(exc)
            self._stop_req.set()
            return
        except OscilloscopeError as exc:
            self._report(exc)
            self._stop_req.wait(self._retry_delay_s)
            return
        except Exception as exc:  # noqa: BLE001 - unexpected: reported, then the loop ends
            LOGGER.exception("Unexpected acquisition failure")
            self.stopped_by_error = exc
            self._report(exc)
            self._stop_req.set()
            return
        self._sequence += 1
        self._frames.put(Frame(self._sequence, waveforms))

    def _report(self, exc: Exception) -> None:
        try:
            self._on_error(exc)
        except Exception:  # noqa: BLE001 - the error callback itself failed; keep the original visible
            LOGGER.exception("Acquisition error handler failed while reporting: %s", exc)
