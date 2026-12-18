"""Layer 1: connections.

Time limits, retries, health checks and safe state for every link.
"""

from .bench import Bench, RealHardwareRefused, StepResult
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
from .link import Health, Link
from .policy import LossDecision
from .settings import ConnectionSettings, LinkSettings, load

__all__ = [
    "ATE",
    "CHARGER",
    "UNKNOWN",
    "BadReply",
    "Bench",
    "Cancelled",
    "ConnectionSettings",
    "Health",
    "Link",
    "LinkError",
    "LinkSettings",
    "LinkTimeout",
    "LinkUnavailable",
    "LossDecision",
    "NoReply",
    "NotConfirmed",
    "PortError",
    "RealHardwareRefused",
    "StepResult",
    "load",
]
