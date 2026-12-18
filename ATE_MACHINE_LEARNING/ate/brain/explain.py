"""Failure explanations (spec section 10). Rules, not AI.

They are likely causes, never certain ones, and they never change a result.
"""

from __future__ import annotations

from typing import Any, Callable

LIKELY = "Likely cause (not certain): "

RULES: list[tuple[Callable[[dict[str, Any]], bool], str]] = [
    (
        lambda f: (
            f.get("start_accepted")
            and f.get("pwm_ok")
            and f.get("load_fitted")
            and f.get("current") is False
        ),
        "Charger relay or load wiring",
    ),
    (
        lambda f: f.get("start_accepted") and f.get("pwm_present") is False,
        "CP circuit or firmware",
    ),
    (
        lambda f: f.get("ble_start_failed") and f.get("cms_start_worked"),
        "BLE side, not the power side",
    ),
    (
        lambda f: f.get("boot_line") is True and f.get("mode_reply") is False,
        "Stuck during startup, or BLE not up",
    ),
    (lambda f: f.get("boot_line") is False, "Reset not carried out, or UART problem"),
    (
        lambda f: f.get("current_after_stop") is True,
        "Possible stuck relay. Go to safe state and warn the operator",
    ),
    (
        lambda f: f.get("pwm_matches_rating") is False,
        "Wrong database entry, wrong charger setting, or PWM fault",
    ),
]


def likely_causes(facts: dict[str, Any]) -> list[str]:
    return [LIKELY + text for rule, text in RULES if rule(facts)]
