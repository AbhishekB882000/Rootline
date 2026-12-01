"""Engineer prompts (level S and M).

A step asks the broker; the broker publishes the prompt on the event bus and blocks until the UI
answers (Done / Skip / Abort, a value, a table, a yes/no) or the timeout expires. In a dry run
an *operator* callback answers instead (the simulated engineer), so no human is needed."""
from __future__ import annotations

import itertools
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from .errors import Cancelled, PromptTimeout, TestAborted, TestSkipped


@dataclass
class Prompt:
    id: int
    kind: str                     # prompt | enter | enter_table | confirm | choose
    text: str
    test_id: str = ""
    unit: str = ""
    fields: list[str] = field(default_factory=list)
    options: list[str] = field(default_factory=list)
    timeout_s: float = 600.0
    answer: dict[str, Any] | None = None
    event: threading.Event = field(default_factory=threading.Event, repr=False)

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "text": self.text, "test_id": self.test_id,
                "unit": self.unit, "fields": self.fields, "options": self.options,
                "timeout_s": self.timeout_s}


Operator = Callable[[Prompt], "dict[str, Any] | None"]


class PromptBroker:
    def __init__(self, bus: Any, clock: Any, default_timeout_s: float = 600.0) -> None:
        self.bus = bus
        self.clock = clock
        self.default_timeout_s = default_timeout_s
        self.operator: Operator | None = None
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._open: dict[int, Prompt] = {}

    def pending(self) -> list[dict[str, Any]]:
        with self._lock:
            return [p.public() for p in self._open.values()]

    def answer(self, prompt_id: int, answer: dict[str, Any]) -> bool:
        with self._lock:
            p = self._open.get(int(prompt_id))
        if p is None:
            return False
        p.answer = dict(answer)
        p.event.set()
        return True

    def cancel_all(self) -> None:
        with self._lock:
            prompts = list(self._open.values())
        for p in prompts:
            p.answer = {"action": "cancel"}
            p.event.set()

    def ask(self, kind: str, text: str, *, test_id: str = "", unit: str = "", fields: list[str] | None = None,
            options: list[str] | None = None, timeout_s: float | None = None,
            stop: threading.Event | None = None) -> dict[str, Any]:
        """Blocks. Returns the answer dict ({'action': 'done'|'yes'|'no', 'value': ..., 'values': {...}}).
        Raises TestSkipped / TestAborted / PromptTimeout / Cancelled."""
        p = Prompt(next(self._ids), kind, text, test_id, unit, list(fields or []), list(options or []),
                   float(timeout_s or self.default_timeout_s))
        if self.operator is not None:
            reply = self.operator(p)
            if reply is not None:
                self.bus.publish("prompt", {"event": "auto", **p.public(), "answer": reply})
                return self._result(reply)
        with self._lock:
            self._open[p.id] = p
        self.bus.publish("prompt", {"event": "open", **p.public()})
        try:
            end = self.clock.now() + p.timeout_s
            while not p.event.is_set():
                if stop is not None and stop.is_set():
                    raise Cancelled("cancelled while waiting for the engineer")
                if self.clock.now() >= end:
                    raise PromptTimeout(f"no answer to the prompt within {p.timeout_s:g} s: {text}")
                p.event.wait(0.1)
            return self._result(p.answer or {})
        finally:
            with self._lock:
                self._open.pop(p.id, None)
            self.bus.publish("prompt", {"event": "close", "id": p.id})

    @staticmethod
    def _result(answer: dict[str, Any]) -> dict[str, Any]:
        action = str(answer.get("action", "done")).lower()
        if action == "skip":
            raise TestSkipped("skipped by the engineer")
        if action == "abort":
            raise TestAborted("aborted by the engineer")
        if action == "cancel":
            raise Cancelled("prompt cancelled")
        return answer
