"""Background acquisition: frames, pause handshake, error handling, bounded queue."""
from __future__ import annotations

import time
import unittest

from helpers import FakeDriver, comm_error, make_info, make_waveform

from oscilloscope.acquisition import AcquisitionWorker, Frame, FrameQueue
from oscilloscope.communication import CommunicationManager
from oscilloscope.drivers.errors import AcquisitionError, CommunicationError


def wait_until(predicate, timeout: float = 3.0) -> bool:  # type: ignore[no-untyped-def]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class Queue(unittest.TestCase):
    def test_drops_oldest_when_full(self) -> None:
        q = FrameQueue(maxsize=2)
        for i in range(1, 5):
            q.put(Frame(i, {}))
        self.assertEqual(q.dropped, 2)
        self.assertEqual(q.get(0).sequence, 3)
        self.assertEqual(q.latest().sequence, 4)
        self.assertIsNone(q.get(0.01))

    def test_frame_simulated_flag(self) -> None:
        self.assertTrue(Frame(1, {"CH1": make_waveform(simulated=True)}).simulated)
        self.assertFalse(Frame(1, {"CH1": make_waveform()}).simulated)


class Worker(unittest.TestCase):
    def setUp(self) -> None:
        self.driver = FakeDriver(make_info())
        self.driver.connect("USB0::FAKE", 1000)
        self.comms = CommunicationManager(self.driver)
        self.frames = FrameQueue(maxsize=4)
        self.errors: list[Exception] = []

    def start(self, **kwargs) -> AcquisitionWorker:  # type: ignore[no-untyped-def]
        worker = AcquisitionWorker(self.comms, ["CH1", "CH2"], self.frames, on_error=self.errors.append,
                                   trigger_timeout_s=0.2, retry_delay_s=0.01, **kwargs)
        worker.start()
        self.addCleanup(worker.stop)
        return worker

    def test_produces_frames_for_all_channels(self) -> None:
        self.start()
        frame = self.frames.get(timeout=3)
        self.assertIsNotNone(frame)
        assert frame is not None
        self.assertEqual(set(frame.waveforms), {"CH1", "CH2"})
        self.assertEqual(frame.waveforms["CH1"].origin, "HARDWARE")

    def test_no_trigger_produces_no_frame(self) -> None:
        self.driver.trigger = False
        worker = self.start()
        self.assertTrue(wait_until(lambda: worker.no_trigger_count >= 2))
        self.assertEqual(len(self.frames), 0)

    def test_pause_confirms_idle_and_resume_continues(self) -> None:
        self.driver.slow_s = 0.05
        worker = self.start()
        self.assertTrue(wait_until(lambda: len(self.frames) > 0))
        self.assertTrue(worker.pause(timeout=2))
        calls = len(self.driver.calls)
        time.sleep(0.2)
        self.assertEqual(len(self.driver.calls), calls, "no instrument access while paused")
        # the test runner can now take the instrument exclusively
        self.assertTrue(self.comms.claim("test_runner", timeout=0.5))
        self.comms.release("test_runner")
        worker.resume()
        self.assertTrue(wait_until(lambda: len(self.driver.calls) > calls))

    def test_comm_error_stops_and_is_reported(self) -> None:
        self.driver.fail_with["acquire_waveform"] = [comm_error("USB unplugged")]
        worker = self.start()
        self.assertTrue(wait_until(lambda: not worker.is_alive()))
        self.assertEqual(len(self.errors), 1)
        self.assertIsInstance(self.errors[0], CommunicationError)
        self.assertIs(worker.stopped_by_error, self.errors[0])

    def test_module_error_is_reported_and_loop_continues(self) -> None:
        self.driver.fail_with["single"] = [AcquisitionError("no trigger within 0.2 s")]
        worker = self.start()
        self.assertTrue(wait_until(lambda: len(self.frames) > 0))
        self.assertTrue(worker.is_alive())
        self.assertIsInstance(self.errors[0], AcquisitionError)

    def test_unexpected_error_ends_loop_visibly(self) -> None:
        self.driver.fail_with["single"] = [ZeroDivisionError("bug")]
        worker = self.start()
        self.assertTrue(wait_until(lambda: not worker.is_alive()))
        self.assertIsInstance(self.errors[0], ZeroDivisionError)

    def test_waits_while_another_owner_holds_the_instrument(self) -> None:
        self.comms.claim("test_runner")
        self.start()
        time.sleep(0.15)
        self.assertNotIn("single", self.driver.calls)
        self.comms.release("test_runner")
        self.assertTrue(wait_until(lambda: "single" in self.driver.calls))

    def test_stop_joins(self) -> None:
        worker = self.start()
        self.assertTrue(worker.stop(timeout=3))
        self.assertFalse(worker.is_alive())


if __name__ == "__main__":
    unittest.main()
