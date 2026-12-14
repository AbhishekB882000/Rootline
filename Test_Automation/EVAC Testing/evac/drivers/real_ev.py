"""EV simulator on the custom RS-485 I/O relay card (Modbus RTU), through the EV_Simulator tool.

Reused from ``Test_Automation/EV_Simulator`` (read-only): ``relay_card.RelayCard`` (the console
tool's Modbus requests, slave 0x70, register 0x0000), ``controller.EvSimulator`` (one operation at
a time, write + read-back) and ``voltage_map`` (which relays give 12 / 9 / 6 V, kept in
``EV_Simulator/ev_simulator/config/voltage_map.json`` and edited in that tool's **Voltage map**).

CP states: A = 12 V (not connected), B = 9 V (connected), C = 6 V (ready / charging). The card
can't make D, E or a missing diode; those stay with the manual driver (the engineer is prompted).
A switch is OK only when the relays read back as expected; it does not prove the CP voltage, so
the tests measure it with the scope.

Keep-alive: the card has a communication watchdog. Measured on the bench (2026-12-10): with no
Modbus request for 16 s it turns every relay off (14 s still held). While the driver is open it
reads the status register every ``keepalive_s`` (2 s, as the console tool ``main.py`` does), and every
5th time the relays too: if they no longer give the state set, the run is alerted (card reset,
watchdog, brown-out)."""
from __future__ import annotations

import logging
import threading
from typing import Any

from .. import paths
from ..core.errors import InstrumentUnavailable, LinkError, NotSupported
from .base import Driver, register

log = logging.getLogger(__name__)

#: CP state letter -> the EV_Simulator voltage name
STATE_VOLTAGE = {"A": "12V", "B": "9V", "C": "6V"}
DEFAULT_SLAVE_ID = 0x70
DEFAULT_BAUD = 9600
KEEPALIVE_S = 2.0                 # the card drops its relays after ~15 s without a request
RELAY_CHECK_EVERY = 5             # keep-alives between relay read-backs (10 s)
KEEPALIVE_FAILS_LINK_DOWN = 3     # keep-alives in a row without an answer -> link_ok() False


class _QuietKeepalive(logging.Filter):
    """The EV_Simulator controller logs every operation at INFO: keep the keep-alive thread's requests
    (every 2 s) out of evac.log. Their warnings (no answer) still go through."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not (record.levelno <= logging.INFO and record.threadName == "ev-keepalive")


logging.getLogger("ev_simulator.controller").addFilter(_QuietKeepalive())


def _int(value: Any, default: int) -> int:
    if value in (None, ""):
        return default
    if isinstance(value, str):
        return int(value.strip(), 0)
    return int(value)


def _modules() -> tuple[Any, Any, Any]:
    if not paths.add_sibling("ev_simulator"):
        raise InstrumentUnavailable("ev: the EV_Simulator folder is missing next to EVAC Testing")
    try:
        from ev_simulator import controller, relay_card, voltage_map  # type: ignore[import-not-found]
    except ImportError as exc:
        raise InstrumentUnavailable(f"ev: cannot load the EV_Simulator module ({exc}); is pymodbus installed?") from None
    return relay_card, controller, voltage_map


@register("ev", "rootline_ev_simulator")
class IoCardEv(Driver):
    """``set_state(A|B|C)`` switches the relays; ``state`` is the last state set."""

    #: tests put a fake Modbus client factory here (EV_Simulator's RelayCard takes one)
    client_factory: Any = None

    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        super().__init__(run, settings)
        self.sim: Any = None
        self._state = ""
        self.vmap: Any = None
        self._lock = threading.Lock()              # one request at a time: set_state vs keep-alive
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._fails = 0
        self._drift_reported = False

    # ---- link -----------------------------------------------------------------------
    def open(self) -> None:
        relay_card, controller, voltage_map = _modules()
        port = relay_card.normalise_port(str(self.settings.get("port") or ""))
        if not port:
            raise InstrumentUnavailable("ev: choose the IO card's COM port (USB-RS485) in Instruments")
        try:
            card_settings = relay_card.CardSettings(port, _int(self.settings.get("slave_id"), DEFAULT_SLAVE_ID),
                                                    _int(self.settings.get("baud"), DEFAULT_BAUD))
        except ValueError as exc:
            raise InstrumentUnavailable(f"ev: {exc}") from None
        map_file = paths.resolve(self.settings.get("map_file")) or self._default_map()
        try:
            vmap = voltage_map.load(map_file)
        except voltage_map.VoltageMapError as exc:
            raise InstrumentUnavailable(f"ev: voltage map: {exc}") from None
        missing = [v for v in STATE_VOLTAGE.values() if not vmap.is_set(v)]
        if missing:
            raise InstrumentUnavailable(f"ev: the voltage map has no relays for {', '.join(missing)}. Set them in the "
                                        "EV Simulator tool (Voltage map).")
        factory = type(self).client_factory                 # read from the class: a plain function, not a method
        card = relay_card.RelayCard(card_settings, factory) if factory is not None else relay_card.RelayCard(card_settings)
        sim = controller.EvSimulator(card, vmap)
        result = sim.connect()
        if not result.ok:
            try:
                sim.card.close()
            except Exception:
                log.debug("closing is best effort: the device or handle may already be gone", exc_info=True)  # reviewed
            raise InstrumentUnavailable(f"ev: IO card on {card_settings.label}: {result.message} {result.error}".strip())
        self.sim, self.vmap = sim, vmap
        self._state = sim.voltage_of(result.relays_after) or ""
        if not vmap.verified:
            self.run.alert("EV simulator: the IO card's voltage map is NOT VERIFIED (EV Simulator tool, Voltage map). "
                           "The scope measurements in each test show the real CP levels.")
        self.publish("run", {"event": "ev_state", "state": self.state, "relays": result.relays_after})
        self._start_keepalive()

    # ---- keep-alive -----------------------------------------------------------------
    def _start_keepalive(self) -> None:
        interval = float(self.settings.get("keepalive_s") or KEEPALIVE_S)
        if interval <= 0:
            return
        self._stop.clear()
        self._fails = 0
        self._thread = threading.Thread(target=self._keepalive_loop, args=(interval,), name="ev-keepalive", daemon=True)
        self._thread.start()

    def _keepalive_loop(self, interval: float) -> None:
        n = 0
        while not self._stop.wait(interval):
            sim = self.sim
            if sim is None:
                return
            if not self._lock.acquire(timeout=interval):
                continue                                   # a state change is on the line: that is traffic too
            try:
                n += 1
                check = n % RELAY_CHECK_EVERY == 0
                result = sim.read_state() if check else sim.keepalive()
            except Exception as exc:                       # never let the thread die silently
                log.warning("IO card keep-alive: %s", exc)
                result = None
            finally:
                self._lock.release()
            if result is None or not result.ok:
                if result is not None and result.busy:
                    continue
                self._fails += 1
                if self._fails == KEEPALIVE_FAILS_LINK_DOWN:
                    log.warning("IO card: %d keep-alives without an answer", self._fails)
                    self.run.alert(f"EV simulator: the IO card stopped answering ({self._fails} keep-alives). "
                                   "Without requests it turns its relays off after ~15 s.")
                continue
            self._fails = 0
            if check and self._state:
                now = sim.voltage_of(result.relays_after)
                if now != self._state and not self._drift_reported:
                    self._drift_reported = True
                    log.warning("IO card relays changed by themselves: set %s, now %s", self._state, now or "no state")
                    self.run.alert(f"EV simulator: the IO card relays changed by themselves (set {self._state}, now "
                                   f"{now or 'no CP state'}). Card reset or power dip? The CP state is not what the test set.")
                    self.publish("run", {"event": "ev_state", "state": "", "relays": result.relays_after,
                                         "text": "relays changed by themselves"})

    def _stop_keepalive(self) -> None:
        self._stop.set()
        t, self._thread = self._thread, None
        if t is not None and t is not threading.current_thread():
            t.join(timeout=5)

    @staticmethod
    def _default_map() -> Any:
        folder = paths.SIBLINGS["ev_simulator"]
        return folder / "ev_simulator" / "config" / "voltage_map.json"

    def close(self) -> None:
        """Close the port. Like the EV Simulator tool, the relays are left as they are (the card's own
        watchdog turns them off ~15 s later, as no keep-alive comes any more)."""
        self._stop_keepalive()
        sim, self.sim = self.sim, None
        if sim is not None:
            try:
                sim.disconnect()
            except Exception:
                log.exception("closing the IO card")

    def connected(self) -> bool:
        return bool(self.sim is not None and self.sim.card.is_open)

    def link_ok(self) -> bool:
        return self.connected() and self._fails < KEEPALIVE_FAILS_LINK_DOWN

    def describe(self) -> str:
        if self.sim is None:
            return "ev: IO card (not connected)"
        return f"ev: IO card {self.sim.card.settings.label}"

    # ---- operations -----------------------------------------------------------------
    def set_state(self, state: str) -> None:
        s = str(state).upper()
        voltage = STATE_VOLTAGE.get(s)
        if voltage is None:
            raise NotSupported(f"the IO card switches CP states A, B and C only, not {state!r}")
        if self.sim is None:
            raise LinkError("ev: the IO card is not connected")
        with self._lock:                                 # waits for a keep-alive on the line (~40 ms)
            result = self.sim.set_voltage(voltage)
            if result.busy:                              # another operation still running: one retry
                self.sleep(0.5)
                result = self.sim.set_voltage(voltage)
        self.publish("run", {"event": "ev_state", "state": s, "voltage": voltage, "ok": result.ok,
                             "relays": result.relays_after, "text": result.message})
        if not result.ok:
            self._state = self.sim.voltage_of(result.relays_after) or ""
            raise LinkError(f"IO card: {voltage} (state {s}) was not set: {result.message} {result.error}".strip())
        self._state = voltage
        self._drift_reported = False
        log.info("IO card -> %s (state %s): %s", voltage, s, result.message)

    @property
    def state(self) -> str:
        """The CP state letter of the relays last read back ('' if unknown)."""
        return next((k for k, v in STATE_VOLTAGE.items() if v == self._state), "")
