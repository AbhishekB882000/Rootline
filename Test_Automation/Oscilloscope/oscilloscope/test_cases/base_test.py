"""Base class and data shapes for CP tests (docs/IEC61851_TEST_SPEC.md §6, §7).

A test only *evaluates* captured waveforms; the runner does all instrument work. That keeps every
verdict reproducible from the stored raw samples.

Verdict rules (CLAUDE.md rule 6): PASS/FAIL only on a valid signal with a finite measured value.
Missing setup, capability or data → NOT_TESTED. Acquisition/communication failure → ERROR.
"""
from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import ClassVar

from oscilloscope.iec61851.cp_analysis import CpAnalysis, analyse
from oscilloscope.iec61851.limits import Limit, LimitSet
from oscilloscope.models.measurement import MeasurementResult
from oscilloscope.models.test_result import TestStatus
from oscilloscope.models.waveform import Waveform


@dataclass(frozen=True)
class TestDefinition:
    __test__ = False

    test_id: str
    name: str
    description: str
    clause: str
    measured_quantity: str
    criterion: str
    setup: str
    channels: tuple[str, ...] = ("CP",)
    extra_setup_required: bool = False


@dataclass
class TestContext:
    """What the operator configured for the run (IEC panel)."""

    __test__ = False

    limits: LimitSet
    cp_channel: str = "CH1"
    contactor_channel: str | None = None
    expected_state: str | None = None          # for CP-001
    duty_setpoint_pct: float | None = None      # for CP-004 / CP-014
    expected_current_a: float | None = None     # for CP-014
    expected_sequence: tuple[str, ...] = ()     # for CP-012, e.g. ("A", "B", "C")
    interruption_expected: bool = False         # CP-019/020 need a controlled interruption


@dataclass(frozen=True)
class Outcome:
    status: TestStatus
    message: str = ""
    measured: float | None = None
    expected: str = ""
    tolerance: str = ""
    unit: str = ""
    limit_verified: bool = False
    waveform_index: int = 0                     # which capture the verdict is based on
    measurements: tuple[MeasurementResult, ...] = field(default_factory=tuple)


class CpTest(ABC):
    __test__ = False

    definition: ClassVar[TestDefinition]
    captures: ClassVar[int] = 1                 # captures needed (overridden by stability/transition tests)
    needs_contactor: ClassVar[bool] = False

    def capture_count(self, ctx: TestContext) -> int:
        return self.captures

    def precondition(self, ctx: TestContext) -> str | None:
        """Return why the test can't run with this configuration (→ NOT_TESTED), or None."""
        if self.needs_contactor and not ctx.contactor_channel:
            return "needs a second channel on contactor/coil feedback (set 'Contactor channel')"
        return None

    @abstractmethod
    def evaluate(self, ctx: TestContext, waveforms: list[dict[str, Waveform]]) -> Outcome:
        """Verdict from the captured waveforms (one dict per capture: channel → waveform)."""

    # ---- helpers ---------------------------------------------------------------------------

    @staticmethod
    def cp(ctx: TestContext, capture: dict[str, Waveform]) -> CpAnalysis:
        return analyse(capture[ctx.cp_channel], ctx.limits)

    @staticmethod
    def not_tested(reason: str, **kwargs: object) -> Outcome:
        return Outcome(TestStatus.NOT_TESTED, reason, **kwargs)  # type: ignore[arg-type]

    @staticmethod
    def quality_gate(a: CpAnalysis) -> Outcome | None:
        """NOT_TESTED (or ERROR for an acquisition problem) when the signal fails the quality gate."""
        if a.quality.ok:
            return None
        status = TestStatus.ERROR if a.quality.acquisition_problem else TestStatus.NOT_TESTED
        return Outcome(status, "signal quality: " + "; ".join(a.quality.reasons))

    @staticmethod
    def judge(value: float | None, limit: Limit, unit: str | None = None, *, scale: float = 1.0,
              measured_name: str = "") -> Outcome:
        """PASS/FAIL of ``value`` against ``limit``; NOT_TESTED when the value is missing."""
        if value is None or not math.isfinite(value):
            return Outcome(TestStatus.NOT_TESTED, f"{measured_name or 'value'} could not be measured")
        status = TestStatus.PASS if limit.contains(value) else TestStatus.FAIL
        return Outcome(status, "" if status is TestStatus.PASS else
                       f"{value * scale:.4g} {unit or limit.unit} outside {limit.criterion}",
                       measured=value, expected=limit.criterion, tolerance=f"[{limit.min:g}, {limit.max:g}]",
                       unit=limit.unit, limit_verified=limit.verified)
