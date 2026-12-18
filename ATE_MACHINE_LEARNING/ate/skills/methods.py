"""The methods for start, stop, reset and power cut (spec section 5.2).

This lists the methods and runs the one asked for. Choosing one (least used,
random, seed saved) is the brain's job (spec 5.3, layer 3).

Enabling a planned method needs only a settings change and its skill.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from .base import Sent, SkillUnavailable


@dataclass(frozen=True)
class Method:
    action: str
    name: str
    link: str
    enabled: bool
    planned: bool


class Methods:
    def __init__(
        self,
        bench: Any,
        cfg: dict[str, Any],
        runners: dict[tuple[str, str], Callable[[], Sent]],
    ) -> None:
        self.bench = bench
        self.runners = runners
        self.table = {
            action: [
                Method(
                    action,
                    name,
                    str(m["link"]),
                    bool(m.get("enabled")),
                    bool(m.get("planned", False)),
                )
                for name, m in methods.items()
            ]
            for action, methods in cfg["methods"].items()
        }

    def listed(self, action: str) -> list[Method]:
        return list(self.table.get(action, []))

    def usable(self, action: str) -> list[Method]:
        """Enabled, not planned, with a skill, and a healthy link (spec 5.3, 1)."""
        return [
            m
            for m in self.listed(action)
            if m.enabled
            and not m.planned
            and (action, m.name) in self.runners
            and self.bench.available(m.link)
        ]

    def run(self, action: str, name: str) -> Sent:
        method = next((m for m in self.listed(action) if m.name == name), None)
        if method is None:
            raise SkillUnavailable(f"{action} by {name}: not a listed method")
        if method.planned or not method.enabled:
            state = "planned" if method.planned else "disabled in settings"
            raise SkillUnavailable(f"{action} by {name}: {state}")
        runner = self.runners.get((action, name))
        if runner is None:
            raise SkillUnavailable(f"{action} by {name}: no skill for it yet")
        return runner()
