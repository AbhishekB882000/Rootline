"""Test library: tests register themselves, so new tests are added without touching the runner."""
from __future__ import annotations

from typing import TypeVar

from oscilloscope.test_cases.base_test import CpTest

_LIBRARY: dict[str, type[CpTest]] = {}
T = TypeVar("T", bound=type[CpTest])


def register(cls: T) -> T:
    test_id = cls.definition.test_id
    if test_id in _LIBRARY:
        raise ValueError(f"duplicate test id {test_id}")
    _LIBRARY[test_id] = cls
    return cls


def library() -> dict[str, type[CpTest]]:
    """All registered tests, sorted by ID."""
    import oscilloscope.test_cases.cp_tests  # noqa: F401  (registers the catalogue)
    return dict(sorted(_LIBRARY.items()))


def create(test_ids: list[str]) -> list[CpTest]:
    lib = library()
    unknown = [t for t in test_ids if t not in lib]
    if unknown:
        raise KeyError(f"unknown test(s): {', '.join(unknown)}")
    return [lib[t]() for t in test_ids]
