"""Skills for the test equipment: IO card, meters, load, DSO and UART log.

Commands to ATE equipment (CP level, load current, supply) are checked by
reading the state back, so the connection layer may send them again safely.
"""

from __future__ import annotations

import re
from typing import Any

from .base import Observation, Sent, Skill, SkillUnavailable, Watch


class IoCardSkills(Skill):
    link_name = "io_card"

    def set_cp(self, level: str) -> Sent:
        dev = self.device
        self.link.command(
            f"CP {level}",
            lambda: dev.set_cp(level),
            confirm=lambda: dev.read_cp() == level,
        )
        return self.sent("set_cp", "io_card", True, level)

    def read_cp(self) -> Observation:
        return self.observe(
            "CP",
            self.link.read("read CP", self.device.read_cp),
            note="set by the IO card: not proof of charging",
        )

    def set_supply(self, on: bool) -> Sent:
        dev = self.device
        self.link.command(
            f"supply {'on' if on else 'off'}",
            lambda: dev.set_supply(on),
            confirm=lambda: dev.read_supply() == on,
        )
        return self.sent("set_supply", "io_card", True, on)


class ExtMeterSkills(Skill):
    """The external meter measures the charger INPUT. Its voltage is mains all the
    time, so it is never proof that the output is on (spec section 3)."""

    link_name = "ext_meter"

    def read(self) -> Observation:
        return self.observe("input", self.link.read("read", self.device.read))

    def input_current(self) -> Observation:
        """The highest phase current, in A."""
        return self.observe("input current", self._current())

    def measure_standby(self) -> Observation:
        """Mean input current over a few readings, before any start (spec 11)."""
        n = int(self.cfg["meter"]["standby_samples"])
        values = []
        for i in range(n):
            values.append(self._current())
            if i < n - 1:
                self._sleep(float(self.cfg["meter"]["poll_s"]))
        return self.observe(
            "standby current",
            round(sum(values) / n, 3),
            note=f"mean of {n} readings: {values}",
        )

    def wait_current_at_least(
        self, amps: float, since_t: float, limit_s: float
    ) -> Watch:
        return self._watch(
            f"input current >= {amps:g} A", lambda a: a >= amps, since_t, limit_s
        )

    def wait_current_at_most(
        self, amps: float, since_t: float, limit_s: float
    ) -> Watch:
        return self._watch(
            f"input current <= {amps:g} A", lambda a: a <= amps, since_t, limit_s
        )

    def _watch(self, what: str, until: Any, since_t: float, limit_s: float) -> Watch:
        return self.watch(
            what,
            self._current,
            until,
            since_t,
            limit_s,
            float(self.cfg["meter"]["poll_s"]),
        )

    def _current(self) -> float:
        reading = self.link.read("read", self.device.read)
        return max(float(a) for a in reading["current_a"])


class IntMeterSkills(Skill):
    """The charger's own meter over RS485. No existing script reads it yet."""

    link_name = "int_meter"

    def read(self) -> Observation:
        value = self.link.read("read", self.device.read)
        note = (
            "SIM placeholder"
            if isinstance(value, dict) and value.get("SIM_PLACEHOLDER")
            else "no real script yet"
        )
        return self.observe("internal meter", value, note)


class LoadSkills(Skill):
    """Regenerative load on CAN (spec section 8)."""

    link_name = "can_load"

    def present(self) -> Observation:
        """A regenerative load is fitted when it replies on CAN."""
        health = self.link.health_check()
        return self.observe("regenerative load present", health.ok, note=health.error)

    def set_current(self, amps: float) -> Sent:
        dev = self.device
        self.link.command(
            f"set current {amps:g} A",
            lambda: dev.set_current(amps),
            confirm=lambda: abs(dev.read_set_current() - amps) < 1e-6,
        )
        return self.sent("set_current", "can_load", True, amps)

    def off(self) -> Sent:
        dev = self.device
        self.link.command("off", dev.off, confirm=lambda: dev.read_set_current() == 0)
        return self.sent("off", "can_load", True, 0.0)

    def read_current(self) -> Observation:
        return self.observe(
            "load current", self.link.read("read current", self.device.read_current)
        )


class DsoSkills(Skill):
    """CP waveform on the oscilloscope. The PWM is the charger's own response."""

    link_name = "dso"

    def read_duty(self) -> Observation:
        duty = self.link.read("CP duty", self.device.read_duty)
        return self.observe("CP duty %", duty, "" if duty is not None else "no PWM")

    def wait_pwm(self, since_t: float, limit_s: float, poll_s: float = 0.1) -> Watch:
        return self.watch(
            "CP PWM present",
            lambda: self.link.read("CP duty", self.device.read_duty),
            lambda d: d is not None,
            since_t,
            limit_s,
            poll_s,
        )


class UartSkills(Skill):
    """Charger debug log. Lines are kept with the time they were collected."""

    link_name = "uart"

    def __init__(self, bench: Any, cfg: dict[str, Any]) -> None:
        super().__init__(bench, cfg)
        self.lines: list[tuple[float, str]] = []
        self._from = 0

    def mark(self) -> float:
        """Collect every line already waiting, and wait only for lines after them.

        Call it just before a command whose log line you will wait for (a reset),
        so an older line is never taken as the new one. Returns the time."""
        self.collect()
        self._from = len(self.lines)
        return self.now()

    def collect(self) -> list[tuple[float, str]]:
        new = self.link.read("read lines", self.device.read_lines)
        t = self.now()
        added = [(t, str(line)) for line in new]
        self.lines.extend(added)
        return added

    def wait_for_line(self, pattern: str, since_t: float, limit_s: float) -> Watch:
        """First log line at or after `since_t` that matches (case-insensitive)."""
        rx = re.compile(pattern, re.IGNORECASE)

        def read() -> str | None:
            self.collect()
            return next(
                (
                    line
                    for t, line in self.lines[self._from :]
                    if t >= since_t and rx.search(line)
                ),
                None,
            )

        return self.watch(
            f"UART line /{pattern}/",
            read,
            lambda v: v is not None,
            since_t,
            limit_s,
            float(self.cfg["uart"]["poll_s"]),
        )

    def wait_for_boot(self, since_t: float, limit_s: float) -> Watch:
        """The boot line: an open item, so the pattern is in settings (spec 11)."""
        return self.wait_for_line(self.cfg["uart"]["boot_pattern"], since_t, limit_s)


class MainsSkills(Skill):
    """Power-cut test: planned hardware (automated mains off/on)."""

    link_name = "mains"

    def power_cut(self) -> Sent:
        raise SkillUnavailable("power cut: planned, needs automated mains off/on")
