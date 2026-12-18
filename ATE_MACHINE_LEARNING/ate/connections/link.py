"""One link to one device, with the spec section 6 rules built in.

- Health check with a real reply, not just an open port.
- A time limit on every message.
- Reads are retried up to `retries` times; every retry is recorded.
- Commands that change something are never blindly sent again: after a failure
  the real state is checked first (`confirm`), and only a state that shows the
  command did NOT take effect allows another send.
- After the last failed attempt the link is marked lost, naming the side that
  looks responsible.

A device is any object with open(), close() and ping(). ping() must return a
real reply from the far end (or raise). Simulated devices are in ate.sim;
adapters for the existing scripts in Test_Automation come later.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from .errors import (
    ATE,
    CHARGER,
    UNKNOWN,
    BadReply,
    Cancelled,
    LinkError,
    LinkTimeout,
    LinkUnavailable,
    NoReply,
    NotConfirmed,
    PortError,
)
from .journal import Journal
from .settings import LinkSettings
from .timelimit import call_with_time_limit

CLOSED, OPEN, HEALTHY, LOST, DISABLED = "closed", "open", "healthy", "lost", "disabled"


class Device(Protocol):
    def open(self) -> None: ...
    def close(self) -> None: ...
    def ping(self) -> Any: ...


@dataclass(frozen=True)
class Health:
    link: str
    ok: bool
    reply: Any
    seconds: float
    attempts: int
    error: str = ""
    side: str = ""


class Link:
    def __init__(
        self,
        settings: LinkSettings,
        device: Device | None,
        journal: Journal,
        cancel: threading.Event | None = None,
    ) -> None:
        self.s = settings
        self.name = settings.name
        self.device = device
        self.journal = journal
        self.cancel = cancel or threading.Event()
        self.state = DISABLED if not settings.enabled or device is None else CLOSED
        self.drops = 0
        self.port_errors = 0
        self.lost_error: LinkError | None = None
        self._confirm_failed = False

    # ---- state ---------------------------------------------------------------
    @property
    def usable(self) -> bool:
        return self.state in (OPEN, HEALTHY)

    def open(self) -> None:
        if self.state == DISABLED:
            raise LinkUnavailable(self.name, self._disabled_reason(), side=ATE)
        self._timed("open", self.device.open, self.s.timeout_s)
        self.state = OPEN
        self.lost_error = None
        self.journal.add("open", self.name, port=self.s.port)

    def close(self) -> None:
        """Close the device. Never raises: closing is best effort."""
        if self.device is None or self.state == DISABLED:
            return
        try:
            self._timed("close", self.device.close, self.s.timeout_s)
        except (LinkError, Cancelled) as exc:
            self.journal.add("close_failed", self.name, error=str(exc))
        if self.state != LOST:
            self.state = CLOSED
        self.journal.add("close", self.name)

    def reopen(self) -> bool:
        """Try to bring a lost link back. True if it answers a health check."""
        self.close()
        self.state = CLOSED
        try:
            self.open()
        except LinkError as exc:
            self._lose("reopen", exc)
            return False
        return self.health_check().ok

    # ---- health ----------------------------------------------------------------
    def health_check(self) -> Health:
        if self.state == DISABLED:
            return Health(self.name, False, None, 0.0, 0, self._disabled_reason(), ATE)
        started = self.journal.add("health_start", self.name)["t"]
        try:
            if self.state in (CLOSED, LOST):
                self.state = CLOSED
                self.open()
            reply = self.read(
                "health", self.device.ping, self.s.health_timeout_s, _real_reply
            )
        except LinkError as exc:
            if self.state != LOST:  # e.g. the port would not open: lost, with its side
                self._lose("health", exc)
            seconds = self._since(started)
            self.journal.add(
                "health", self.name, ok=False, error=str(exc), side=exc.side
            )
            return Health(
                self.name,
                False,
                None,
                seconds,
                self._attempts("health", started),
                exc.message,
                exc.side,
            )
        self.state = HEALTHY
        seconds = self._since(started)
        self.journal.add("health", self.name, ok=True, reply=reply, seconds=seconds)
        return Health(
            self.name, True, reply, seconds, self._attempts("health", started)
        )

    # ---- messages --------------------------------------------------------------
    def read(
        self,
        what: str,
        fn: Callable[[], Any],
        timeout_s: float | None = None,
        valid: Callable[[Any], bool] | None = None,
        force: bool = False,
    ) -> Any:
        """A message that changes nothing. Retried up to `retries` times."""
        self._require_usable(what, force)
        last: LinkError | None = None
        for attempt in range(1, self.s.retries + 2):
            try:
                value = self._timed(what, fn, timeout_s, force)
                if valid is not None and not valid(value):
                    raise BadReply(self.name, f"{what}: not a valid reply: {value!r}")
                self.journal.add(
                    "reply", self.name, what=what, attempt=attempt, value=value
                )
                return value
            except LinkError as exc:
                last = self._failed(what, attempt, exc)
            if attempt <= self.s.retries:
                self._pause_before_retry(what, attempt, force)
        raise self._lose(what, last)

    def command(
        self,
        what: str,
        fn: Callable[[], Any],
        confirm: Callable[[], bool] | None,
        timeout_s: float | None = None,
        force: bool = False,
    ) -> Any:
        """A message that changes something (start, stop, reset, set mode, CP level).

        On failure, `confirm()` reads the real state: True means the command took
        effect after all; False means it did not, so it may be sent again; an error
        or no `confirm` means the state is unknown, so it is NOT sent again."""
        self._require_usable(what, force)
        last: LinkError | None = None
        for attempt in range(1, self.s.retries + 2):
            try:
                value = self._timed(what, fn, timeout_s, force)
                self.journal.add(
                    "command_ok", self.name, what=what, attempt=attempt, value=value
                )
                return value
            except LinkError as exc:
                last = self._failed(what, attempt, exc)
            done = self._confirm(what, confirm, timeout_s, force)
            if done is True:
                self.journal.add(
                    "command_confirmed",
                    self.name,
                    what=what,
                    attempt=attempt,
                    note="the reply was lost, but the state shows it took effect",
                )
                return None
            if done is None:
                raise self._not_confirmed(what, last)
            if attempt <= self.s.retries:
                self._pause_before_retry(what, attempt, force)
        raise self._lose(what, last)

    # ---- internals -------------------------------------------------------------
    def _timed(
        self,
        what: str,
        fn: Callable[[], Any],
        timeout_s: float | None,
        force: bool = False,
    ) -> Any:
        """`force` (the safe state) still has a time limit, but ignores a cancel."""
        limit = self.s.timeout_s if timeout_s is None else timeout_s
        side = self._silence_side()
        cancel = None if force else self.cancel
        try:
            return call_with_time_limit(fn, limit, self.name, what, side, cancel)
        except (LinkError, Cancelled):
            raise
        # A device adapter may raise anything; it is reported as a link error
        # with the side unknown.
        except Exception as exc:  # noqa: BLE001
            raise LinkError(
                self.name, f"{what}: {type(exc).__name__}: {exc}", UNKNOWN
            ) from exc

    def _confirm(
        self,
        what: str,
        confirm: Callable[[], bool] | None,
        timeout_s: float | None,
        force: bool = False,
    ) -> bool | None:
        if confirm is None:
            return None
        try:
            done = bool(self._timed(f"{what}:confirm", confirm, timeout_s, force))
        except LinkError as exc:
            self.journal.add("confirm_failed", self.name, what=what, error=str(exc))
            self._confirm_failed = True
            return None
        self.journal.add("confirm", self.name, what=what, took_effect=done)
        return done

    def _failed(self, what: str, attempt: int, exc: LinkError) -> LinkError:
        if isinstance(exc, PortError):
            self.port_errors += 1
        elif isinstance(exc, (NoReply, LinkTimeout)):
            self.drops += 1
        exc.side = self._side_of(exc)
        self.journal.add(
            "fail",
            self.name,
            what=what,
            attempt=attempt,
            error=exc.message,
            error_type=type(exc).__name__,
            side=exc.side,
            drops=self.drops,
        )
        return exc

    def _pause_before_retry(self, what: str, attempt: int, force: bool = False) -> None:
        self.journal.add(
            "retry",
            self.name,
            what=what,
            next_attempt=attempt + 1,
            of=self.s.retries + 1,
        )
        if force:
            time.sleep(self.s.retry_pause_s)
        elif self.cancel.wait(self.s.retry_pause_s):
            raise Cancelled("cancelled by the operator")

    def _lose(self, what: str, exc: LinkError | None) -> LinkError:
        error = exc or LinkError(self.name, f"{what}: failed", UNKNOWN)
        self.state = LOST
        self.lost_error = error
        self.journal.add(
            "link_lost",
            self.name,
            what=what,
            error=error.message,
            side=error.side,
            drops=self.drops,
            port_errors=self.port_errors,
        )
        return error

    def _not_confirmed(self, what: str, exc: LinkError | None) -> NotConfirmed:
        side = exc.side if exc else UNKNOWN
        error = NotConfirmed(
            self.name,
            f"{what}: failed and the real state could not be "
            "confirmed, so it was not sent again",
            side,
        )
        # One unconfirmed command (a reply lost, no way to check) does not lose
        # the link. It is lost when the port failed or the state check failed too.
        if isinstance(exc, PortError) or self._confirm_failed:
            self._confirm_failed = False
            self._lose(what, error)
            return error
        self.journal.add(
            "command_not_confirmed",
            self.name,
            what=what,
            side=side,
            error=exc.message if exc else "",
        )
        return error

    def _require_usable(self, what: str, force: bool) -> None:
        if force and self.state != DISABLED:
            return
        if self.state == DISABLED:
            raise LinkUnavailable(self.name, self._disabled_reason(), side=ATE)
        if self.state == LOST:
            reason = self.lost_error.message if self.lost_error else "lost"
            raise LinkUnavailable(
                self.name,
                f"{what}: link lost earlier ({reason})",
                self.lost_error.side if self.lost_error else UNKNOWN,
            )
        if self.state == CLOSED:
            raise LinkUnavailable(self.name, f"{what}: link is not open", ATE)

    def _side_of(self, exc: LinkError) -> str:
        if isinstance(exc, PortError):
            return ATE
        if isinstance(exc, (NoReply, LinkTimeout, BadReply)):
            return self._silence_side()
        return exc.side

    def _silence_side(self) -> str:
        """Who looks responsible when the far end is silent or garbled."""
        if self.s.owner == "ate":
            return ATE
        if self.port_errors == 0 and self.drops >= self.s.drops_suspect_charger:
            return CHARGER  # repeated drops with a healthy adapter: suspect the charger
        return UNKNOWN

    def _attempts(self, what: str, since: float) -> int:
        return len(
            [
                e
                for e in self.journal.events(link=self.name)
                if e["t"] >= since
                and e.get("what") == what
                and e["kind"] in ("reply", "fail")
            ]
        )

    def _since(self, started: float) -> float:
        now = self.journal.events(link=self.name)[-1]["t"]
        return round(now - started, 4)

    def _disabled_reason(self) -> str:
        if self.s.planned:
            return "planned, kept disabled until its hardware and skill exist"
        if self.device is None:
            return "no device for this link"
        return "disabled in settings"


def _real_reply(value: Any) -> bool:
    """A health reply must carry something.

    None, '' and empty containers are not replies."""
    if value is None:
        return False
    if isinstance(value, (str, bytes, list, tuple, dict)):
        return len(value) > 0
    return True
