"""Shared parts of the skills layer (layer 2).

A skill does one thing on one link (read a value, send a command, watch a value)
and reports what happened with its time. It never judges pass or fail: that is
the brain's job (layer 3), from fixed limits.

Every message goes through the connection layer, so time limits, retries, the
no-blind-resend rule and loss handling always apply. A LinkError from a skill
means the link failed; the caller passes it to Bench.on_link_lost().
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from ..connections import Bench, Cancelled, Link


class SkillUnavailable(Exception):
    """The skill is planned, disabled, or has no script behind it yet."""


@dataclass(frozen=True)
class Observation:
    """A value read from a device, with the time it was read."""

    what: str
    value: Any
    t: float
    link: str
    note: str = ""


@dataclass(frozen=True)
class Sent:
    """A command that changes something. `accepted` is None when the reply is
    not judged (for example the set-mode reply, spec section 11)."""

    action: str
    method: str
    link: str
    t: float
    accepted: bool | None
    reply: Any = None
    note: str = ""


@dataclass
class Watch:
    """Repeated readings until a condition is met or the time limit passes."""

    what: str
    since_t: float
    limit_s: float
    met: bool = False
    t_met: float | None = None
    value_met: Any = None
    samples: list[tuple[float, Any]] = field(default_factory=list)

    @property
    def seconds(self) -> float | None:
        """Time from `since_t` to the first reading that met the condition."""
        return None if self.t_met is None else round(self.t_met - self.since_t, 4)


class Skill:
    link_name = ""

    def __init__(self, bench: Bench, cfg: dict[str, Any]) -> None:
        self.bench = bench
        self.cfg = cfg
        self.journal = bench.journal

    @property
    def link(self) -> Link:
        return self.bench.link(self.link_name)

    @property
    def device(self) -> Any:
        return self.link.device

    def now(self) -> float:
        return self.journal.now()

    def observe(self, what: str, value: Any, note: str = "") -> Observation:
        obs = Observation(what, value, self.now(), self.link_name, note)
        self.journal.add(
            "observation", self.link_name, what=what, value=value, note=note
        )
        return obs

    def sent(
        self,
        action: str,
        method: str,
        accepted: bool | None,
        reply: Any = None,
        note: str = "",
    ) -> Sent:
        record = Sent(action, method, self.link_name, self.now(), accepted, reply, note)
        self.journal.add(
            "sent",
            self.link_name,
            action=action,
            method=method,
            accepted=accepted,
            reply=reply,
            note=note,
        )
        return record

    def watch(
        self,
        what: str,
        read: Callable[[], Any],
        until: Callable[[Any], bool],
        since_t: float,
        limit_s: float,
        poll_s: float,
    ) -> Watch:
        """Read until `until(value)` is true or `since_t + limit_s` passes.

        Always takes at least one reading. Every reading has its own time limit
        (connection layer), so the whole watch is bounded."""
        result = Watch(what, since_t, limit_s)
        deadline = since_t + limit_s
        while True:
            value = read()
            t = self.now()
            result.samples.append((t, value))
            if until(value):
                result.met, result.t_met, result.value_met = True, t, value
                break
            if t >= deadline:
                break
            self._sleep(min(poll_s, max(0.0, deadline - t)))
        self.journal.add(
            "watch",
            self.link_name,
            what=what,
            met=result.met,
            seconds=result.seconds,
            limit_s=limit_s,
            samples=len(result.samples),
        )
        return result

    def pause(self, seconds: float) -> None:
        """Wait, but stop at once on an operator cancel."""
        self._sleep(seconds)

    def _sleep(self, seconds: float) -> None:
        if self.bench.cancel_event.wait(seconds):
            raise Cancelled("cancelled by the operator")
