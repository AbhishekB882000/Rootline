"""What a lost link means for the run (spec section 6, "Link lost" table).

The action for each link comes from settings (on_loss / on_loss_idle), so a
change needs no code change.
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import ATE, CHARGER, LinkError
from .settings import LinkSettings

# The result given to the tests that need the link.
RESULT_OF = {
    "abort_ate_error": "ATE_ERROR",
    "stop_charging_then_safe": "ATE_ERROR",
    "skip_not_tested": "NOT_TESTED",
    "continue_not_verified": "NOT_VERIFIED",
}
ENDS_RUN = {"abort_ate_error", "stop_charging_then_safe"}

SIDE_TEXT = {
    ATE: "the ATE side looks responsible",
    CHARGER: "the charger side looks responsible "
    "(repeated drops can be a real charger fault)",
}


@dataclass(frozen=True)
class LossDecision:
    link: str
    action: str
    result: str
    ends_run: bool
    side: str
    message: str


def decide(
    link: LinkSettings, error: LinkError | None, drawing_current: bool
) -> LossDecision:
    action = link.on_loss if drawing_current else link.on_loss_idle
    side = error.side if error is not None else "unknown"
    cause = error.message if error is not None else "lost"
    side_text = SIDE_TEXT.get(side, "it is unknown which side is responsible")
    return LossDecision(
        link=link.name,
        action=action,
        result=RESULT_OF[action],
        ends_run=action in ENDS_RUN,
        side=side,
        message=f"{link.bus} link '{link.name}' lost ({cause}); {side_text}",
    )
