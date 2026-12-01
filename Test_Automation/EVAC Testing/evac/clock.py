"""The run clock.

Real runs use wall time. Dry runs use a *scaled* clock: virtual time runs ``scale`` times faster
than wall time, so a 10-minute charging session takes 0.6 s at 1000x. Every component (runner
timeouts, drivers, the simulated charger, the mock CSMS) reads the same clock, so timings stay
consistent with each other."""
from __future__ import annotations

import threading
import time


class Clock:
    def __init__(self, scale: float = 1.0) -> None:
        self._lock = threading.Lock()
        self._scale = max(float(scale), 1e-6)
        self._r0 = time.perf_counter()
        self._v0 = 0.0
        self.epoch = time.time()           # wall time at virtual 0, for timestamps

    @property
    def scale(self) -> float:
        return self._scale

    @property
    def simulated(self) -> bool:
        return self._scale != 1.0

    def now(self) -> float:
        """Virtual seconds since the clock was created."""
        with self._lock:
            return self._v0 + (time.perf_counter() - self._r0) * self._scale

    def wall(self) -> float:
        """A wall-clock style timestamp (epoch seconds) for the virtual now."""
        return self.epoch + self.now()

    def set_scale(self, scale: float) -> None:
        with self._lock:
            now_r = time.perf_counter()
            self._v0 = self._v0 + (now_r - self._r0) * self._scale
            self._r0 = now_r
            self._scale = max(float(scale), 1e-6)

    def real(self, virtual_s: float) -> float:
        """Wall seconds that ``virtual_s`` virtual seconds take."""
        return max(0.0, virtual_s) / self._scale

    def sleep(self, virtual_s: float, stop: threading.Event | None = None) -> bool:
        """Sleep virtual seconds. Returns False early if ``stop`` is set.

        Uses time.sleep in short chunks: on Windows, Event.wait() rounds up to the ~15.6 ms
        system tick (15 virtual seconds at 1000x), while time.sleep uses a high-resolution timer."""
        end = self.now() + max(0.0, virtual_s)
        while True:
            if stop is not None and stop.is_set():
                return False
            left = end - self.now()
            if left <= 0:
                return True
            time.sleep(min(max(self.real(left), 0.0002), 0.02))

    def wait(self, event: threading.Event, virtual_s: float) -> bool:
        """Wait for ``event`` up to virtual seconds. True if it was set."""
        end = self.now() + max(0.0, virtual_s)
        while not event.is_set():
            left = end - self.now()
            if left <= 0:
                return event.is_set()
            time.sleep(min(max(self.real(left), 0.0002), 0.02))
        return True
