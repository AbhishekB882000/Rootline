"""Per-instrument lock, exclusive ownership and connection recovery."""
from __future__ import annotations

import threading
import unittest

from helpers import FakeDriver, comm_error, make_info

from oscilloscope.communication import CommunicationManager, ConnectionManager, ConnectionState, ReconnectPolicy
from oscilloscope.drivers.errors import CommunicationError, IdentityMismatch, InstrumentBusy, NotConnected
from oscilloscope.models.session import EventCategory


def connected_driver() -> FakeDriver:
    d = FakeDriver()
    d.connect("USB0::FAKE", 1000)
    return d


class Comms(unittest.TestCase):
    def test_transactions_never_interleave(self) -> None:
        drv = connected_driver()
        comms = CommunicationManager(drv)

        def worker() -> None:
            for _ in range(20):
                with comms.transaction() as d:
                    d.configure_timebase(1e-3, 0.0)
                    d.configure_timebase(1e-3, 0.0)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(drv.max_active, 1)
        self.assertEqual(drv.calls.count("configure_timebase"), 160)

    def test_exclusive_owner_blocks_others(self) -> None:
        comms = CommunicationManager(connected_driver())
        self.assertTrue(comms.claim("test_runner"))
        with self.assertRaises(InstrumentBusy):
            comms.call("run", owner="live_view")
        comms.call("run", owner="test_runner")        # the owner still works
        self.assertFalse(comms.claim("live_view", timeout=0.05))
        with self.assertRaises(RuntimeError):
            comms.release("live_view")
        comms.release("test_runner")
        comms.call("run", owner="live_view")

    def test_claim_waits_for_release(self) -> None:
        comms = CommunicationManager(connected_driver())
        comms.claim("a")
        threading.Timer(0.05, comms.release, args=("a",)).start()
        self.assertTrue(comms.claim("b", timeout=2))
        self.assertEqual(comms.owner, "b")

    def test_lock_timeout_raises_busy(self) -> None:
        comms = CommunicationManager(connected_driver())
        entered, leave = threading.Event(), threading.Event()

        def hold() -> None:
            with comms.transaction():
                entered.set()
                leave.wait(2)

        t = threading.Thread(target=hold)
        t.start()
        entered.wait(2)
        with self.assertRaises(InstrumentBusy):
            with comms.transaction(timeout=0):
                pass
        leave.set()
        t.join()

    def test_comm_error_drains_error_queue_and_is_reraised(self) -> None:
        drv = connected_driver()
        drv.errors_queue = ['-113,"Undefined header"']
        drv.fail_with["run"] = [comm_error()]
        comms = CommunicationManager(drv)
        with self.assertRaises(CommunicationError) as ctx:
            comms.call("run")
        self.assertEqual(ctx.exception.instrument_errors, ['-113,"Undefined header"'])
        self.assertIn("Undefined header", str(ctx.exception))

    def test_not_connected(self) -> None:
        with self.assertRaises(NotConnected):
            CommunicationManager(FakeDriver()).call("run")


class Connection(unittest.TestCase):
    def setUp(self) -> None:
        self.driver = FakeDriver()
        self.events: list[tuple[str, str, str]] = []
        self.states: list[ConnectionState] = []
        self.sleeps: list[float] = []
        self.manager = ConnectionManager(lambda: self.driver, ReconnectPolicy(backoff_s=(0.5, 1.0, 2.0)),
                                         on_event=lambda lvl, cat, msg, data: self.events.append(
                                             (lvl.value, cat.value, msg)),
                                         sleep=self.sleeps.append)
        self.manager.add_listener(self.states.append)

    def categories(self) -> list[str]:
        return [c for _, c, _ in self.events]

    def test_connect_identifies_and_detects_capabilities(self) -> None:
        info = self.manager.connect("  USB0::FAKE  ")
        self.assertEqual(self.manager.state, ConnectionState.CONNECTED)
        self.assertTrue(info.capabilities.live_waveform)
        self.assertEqual(self.driver.resource, "USB0::FAKE")
        self.assertEqual(self.states, [ConnectionState.CONNECTING, ConnectionState.CONNECTED])
        self.assertIn(EventCategory.CONNECT.value, self.categories())

    def test_user_must_choose_a_resource(self) -> None:
        with self.assertRaises(ValueError):
            self.manager.connect("  ")
        self.assertEqual(self.driver.calls, [])

    def test_connect_failure_closes_and_reports(self) -> None:
        self.driver.fail_with["identify"] = [comm_error("timeout")]
        with self.assertRaises(CommunicationError):
            self.manager.connect("USB0::FAKE")
        self.assertEqual(self.manager.state, ConnectionState.DISCONNECTED)
        self.assertIn("disconnect", self.driver.calls)
        self.assertIn(EventCategory.COMM_ERROR.value, self.categories())

    def test_heartbeat_failure_then_reconnect(self) -> None:
        self.manager.connect("USB0::FAKE")
        self.driver.fail_with["ping"] = [comm_error()]
        self.driver.fail_with["connect"] = [comm_error("unplugged")]     # first reconnect attempt fails
        self.assertTrue(self.manager.heartbeat())
        self.assertEqual(self.manager.state, ConnectionState.CONNECTED)
        self.assertEqual(self.sleeps, [0.5, 1.0])
        self.assertIn(ConnectionState.DEGRADED, self.states)
        self.assertTrue(any("Reconnecting (2/3)" in m for _, _, m in self.events))

    def test_gives_up_after_all_attempts(self) -> None:
        self.manager.connect("USB0::FAKE")
        self.driver.fail_with["ping"] = [comm_error()]
        self.driver.fail_with["connect"] = [comm_error() for _ in range(3)]
        self.assertFalse(self.manager.heartbeat())
        self.assertEqual(self.manager.state, ConnectionState.DISCONNECTED)
        self.assertEqual(self.sleeps, [0.5, 1.0, 2.0])
        with self.assertRaises(NotConnected):
            _ = self.manager.comms

    def test_different_serial_after_reconnect_is_refused(self) -> None:
        self.manager.connect("USB0::FAKE")
        self.driver.identities = [make_info(serial="OTHER")]
        with self.assertRaises(IdentityMismatch):
            self.manager.recover(comm_error())
        self.assertEqual(self.manager.state, ConnectionState.DISCONNECTED)

    def test_heartbeat_leaves_an_owned_instrument_alone(self) -> None:
        self.manager.connect("USB0::FAKE")
        self.manager.comms.claim("test_runner")
        self.assertTrue(self.manager.heartbeat())
        self.assertNotIn("ping", self.driver.calls)

    def test_disconnect(self) -> None:
        self.manager.connect("USB0::FAKE")
        self.manager.disconnect()
        self.assertEqual(self.manager.state, ConnectionState.DISCONNECTED)
        self.assertIsNone(self.driver.resource)
        self.assertIn(EventCategory.DISCONNECT.value, self.categories())
        self.manager.disconnect()     # idempotent


if __name__ == "__main__":
    unittest.main()
