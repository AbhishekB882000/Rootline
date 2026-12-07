"""EV simulator operations, without any GUI: what the window calls now and automated tests can call later.

Every operation is one call that returns an :class:`OperationResult` and never raises for a hardware
problem. Only one operation runs at a time: a second one started meanwhile (from the window, or from
another thread such as a future sequence runner) is refused with ``busy`` instead of interleaving.

Success means the card took the write **and** reading the relay register back gives the expected
relays. It does not mean the CP is at that voltage: only a measurement shows that.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime

from ev_simulator.relay_card import RelayCard, RelayCardError, bits_text
from ev_simulator.voltage_map import VoltageMap, VoltageMapError

LOGGER = logging.getLogger(__name__)


@dataclass
class OperationResult:
    operation: str                          # "Set voltage", "Set relay", "Read", ...
    ok: bool
    message: str
    voltage: str | None = None              # the voltage asked for, if any
    relays_before: int | None = None
    relays_after: int | None = None         # as read back from the card; None if it couldn't be read
    status: int | None = None               # status register 0x0001, when read
    error: str = ""
    busy: bool = False                      # refused: another operation was running
    at: datetime = field(default_factory=datetime.now)
    duration_s: float = 0.0


class EvSimulator:
    """The EV simulator on one relay card, with one voltage map."""

    def __init__(self, card: RelayCard, vmap: VoltageMap) -> None:
        self.card = card
        self.vmap = vmap
        self._op = threading.Lock()
        self.last_relays: int | None = None     # last value read back from the card

    # ---- helpers ------------------------------------------------------------------------

    def _run(self, operation: str, voltage: str | None, body) -> OperationResult:
        if not self._op.acquire(blocking=False):
            return OperationResult(operation, False, "Refused: another EV simulator operation is still running.",
                                   voltage, busy=True, error="busy")
        started = time.monotonic()
        try:
            result = body()
        except (RelayCardError, VoltageMapError, ValueError) as exc:
            if isinstance(exc, RelayCardError) and operation != "Keep-alive":
                self.last_relays = None            # the card didn't answer: its relays are unknown now
            result = OperationResult(operation, False, f"{operation} failed.", voltage, error=str(exc))
        finally:
            self._op.release()
        result.duration_s = time.monotonic() - started
        (LOGGER.info if result.ok else LOGGER.warning)("%s%s: %s %s", operation, f" {voltage}" if voltage else "",
                                                     result.message, result.error)
        return result

    def _read_back(self) -> int | None:
        try:
            self.last_relays = self.card.read_relays()
        except RelayCardError as exc:
            LOGGER.warning("Read-back failed: %s", exc)
            self.last_relays = None                # unknown now: don't keep showing the old value
            return None
        return self.last_relays

    def voltage_of(self, relays: int | None) -> str | None:
        return None if relays is None else self.vmap.voltage_of(relays)

    # ---- operations ---------------------------------------------------------------------

    def connect(self) -> OperationResult:
        """Open the port and read the relays once (main.py's start-up). Nothing is switched."""
        def body() -> OperationResult:
            self.card.open()
            try:
                relays = self.card.read_relays()
            except RelayCardError as exc:
                return OperationResult("Connect", False, f"{self.card.settings.port} is open, but the card did not "
                                       "answer. Nothing was switched.", error=str(exc))
            self.last_relays = relays
            return OperationResult("Connect", True, f"Card answered. Relays: {bits_text(relays)}. Nothing was switched.",
                                   relays_after=relays)
        return self._run("Connect", None, body)

    def disconnect(self) -> OperationResult:
        """Close the port. Like main.py's quit, the relays are left as they are."""
        def body() -> OperationResult:
            self.card.close()
            return OperationResult("Disconnect", True, "Port closed. The relays stay as they were.")
        return self._run("Disconnect", None, body)

    def read_state(self) -> OperationResult:
        """Relay register (FC 03) and status register (FC 04)."""
        def body() -> OperationResult:
            relays = self.card.read_relays()
            self.last_relays = relays
            status = self.card.read_status()
            return OperationResult("Read", True, f"Relays {bits_text(relays)}, status 0x{status:04X}.",
                                   relays_after=relays, status=status)
        return self._run("Read", None, body)

    def keepalive(self) -> OperationResult:
        """main.py's keep-alive: read the status register. Skipped (busy) while another operation runs."""
        def body() -> OperationResult:
            status = self.card.read_status()
            return OperationResult("Keep-alive", True, f"Status 0x{status:04X}.", status=status)
        return self._run("Keep-alive", None, body)

    def read_coils(self) -> OperationResult:
        def body() -> OperationResult:
            coils = self.card.read_coils()
            return OperationResult("Read coils", True, f"Coils {bits_text(coils)}.", relays_after=coils)
        return self._run("Read coils", None, body)

    def set_voltage(self, voltage: str) -> OperationResult:
        """Switch the EV simulator's relays to ``voltage``; the card's other relays are kept."""
        def body() -> OperationResult:
            target_mask = self.vmap.mask(voltage)
            if target_mask is None:
                raise VoltageMapError(f"No relays are set up for {voltage}. Set them in Voltage map.")
            before = self.card.read_relays()
            target = self.vmap.target(voltage, before)
            try:
                self.card.write_relays(target)
            except RelayCardError as exc:
                return self._failed(voltage, before, target, str(exc))
            after = self._read_back()
            if after != target:
                found = "could not be read back" if after is None else f"read back as {bits_text(after)}"
                return self._failed(voltage, before, target, f"The relays {found}, expected {bits_text(target)}.",
                                    after)
            return OperationResult("Set voltage", True,
                                   f"{voltage}: relays {bits_text(before)} -> {bits_text(after)} (read back). "
                                   "Measure the CP to confirm the voltage.",
                                   voltage, before, after)
        return self._run("Set voltage", voltage, body)

    def _failed(self, voltage: str, before: int, target: int, error: str,
                after: int | None = None) -> OperationResult:
        """A switch failed: optionally return to the map's on-failure voltage, then report the real relays."""
        note = ""
        fallback = self.vmap.on_failure
        if fallback is not None and fallback != voltage:
            try:
                now = self.card.read_relays()
                self.card.write_relays(self.vmap.target(fallback, now))
                note = f" Returned to {fallback} (the voltage map's on-failure setting)."
            except RelayCardError as exc:
                note = f" Returning to {fallback} failed too: {exc}"
        after = self._read_back() if fallback is not None or after is None else after
        state = "unknown (could not be read)" if after is None else bits_text(after)
        return OperationResult("Set voltage", False, f"{voltage} was NOT set.{note} Relays now: {state}.",
                               voltage, before, after, error=error)

    def set_relay(self, bit: int, on: bool, method: str = "register") -> OperationResult:
        """One relay, as main.py does.

        'register': read 0x0000, change one bit, write it (FC 06), read it back.
        'coil': write coil ``bit`` (FC 05) and read the coils back (FC 01). Whether the coils and the
        register are the same relays is the card's business, so each method is checked with its own read.
        """
        label = f"Relay {bit} {'ON' if on else 'OFF'} ({'FC 05 coil' if method == 'coil' else 'FC 06 register'})"

        def body() -> OperationResult:
            if method == "register":
                before = self.card.read_relays()
                expected = (before | (1 << bit)) if on else (before & ~(1 << bit))
                self.card.write_relays(expected)
                after = self._read_back()
                ok = after == expected
                what = "relays"
            elif method == "coil":
                before = self.card.read_coils()
                self.card.write_coil(bit, on)
                try:
                    after = self.card.read_coils()
                except RelayCardError as exc:
                    LOGGER.warning("Coil read-back failed: %s", exc)
                    after = None
                ok = after is not None and bool(after >> bit & 1) == on
                what = "coils"
                self._read_back()                      # keep the register view current
            else:
                raise ValueError(f"Unknown method {method!r}: use 'register' or 'coil'")
            if not ok:
                found = "could not be read back" if after is None else f"read back as {bits_text(after)}"
                return OperationResult("Set relay", False, f"{label}: NOT confirmed.", None, before, after,
                                       error=f"The {what} {found}.")
            return OperationResult("Set relay", True, f"{label}: {what} {bits_text(after)} (read back).",
                                   None, before, after)
        return self._run("Set relay", None, body)
