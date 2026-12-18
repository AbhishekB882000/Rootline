"""Errors raised by the connection layer.

Every error names the link it happened on and which side looks responsible
(spec section 6): "ate" (the test equipment), "charger", or "unknown".
"""

from __future__ import annotations

ATE = "ate"
CHARGER = "charger"
UNKNOWN = "unknown"


class LinkError(Exception):
    """A link did not do what was asked."""

    def __init__(self, link: str, message: str, side: str = UNKNOWN) -> None:
        super().__init__(f"{link}: {message}")
        self.link = link
        self.message = message
        self.side = side


class PortError(LinkError):
    """The ATE's own port or adapter failed (cable, USB adapter, COM port)."""

    def __init__(self, link: str, message: str) -> None:
        super().__init__(link, message, side=ATE)


class NoReply(LinkError):
    """The port is open but the device on the other end did not answer."""


class BadReply(LinkError):
    """A reply came back, but it is not a valid reply to what was sent."""


class LinkTimeout(LinkError):
    """A message or step did not finish within its time limit."""


class NotConfirmed(LinkError):
    """A command that changes something failed, and the real state could not
    confirm it. It was NOT sent again (spec section 6, rule 5)."""


class LinkUnavailable(LinkError):
    """The link is disabled in settings, not fitted, or already lost."""


class Cancelled(Exception):
    """The operator cancelled the run."""
