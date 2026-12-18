"""Choosing a method (spec section 5.3).

1. Keep the methods that are enabled and whose links are healthy.
2. Keep the least used.
3. Pick one at random. The seed, the options and the choice go in the report.
4. None left: the caller reports NOT_TESTED.
"""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass
from typing import Any

from .db import Database


@dataclass(frozen=True)
class Choice:
    action: str
    usable: list[str]
    counts: dict[str, int]
    least_used: list[str]
    picked: str | None
    seed: int
    purpose: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Chooser:
    def __init__(self, methods: Any, db: Database, seed: int) -> None:
        self.methods = methods
        self.db = db
        self.seed = seed
        self.rng = random.Random(seed)
        self.choices: list[Choice] = []

    def choose(
        self, action: str, purpose: str, exclude: tuple[str, ...] = ()
    ) -> Choice:
        usable = [m.name for m in self.methods.usable(action) if m.name not in exclude]
        counts = self.db.method_counts(action)
        fewest = min((counts.get(m, 0) for m in usable), default=0)
        least = [m for m in usable if counts.get(m, 0) == fewest]
        picked = self.rng.choice(least) if least else None
        choice = Choice(
            action,
            usable,
            {m: counts.get(m, 0) for m in usable},
            least,
            picked,
            self.seed,
            purpose,
        )
        self.choices.append(choice)
        if picked is not None:
            self.db.count_use(action, picked)
        return choice
