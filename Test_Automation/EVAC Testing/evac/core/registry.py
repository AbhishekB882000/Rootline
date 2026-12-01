"""Registries of the step vocabulary, judge functions, value functions and namespace properties.

Modules in ``evac.steps`` and ``tests_custom`` register themselves with the decorators below;
``load_all()`` imports them. The catalogue validator checks every name against these tables."""
from __future__ import annotations

import importlib
import logging
import pkgutil
from dataclasses import dataclass, field
from typing import Any, Callable

log = logging.getLogger(__name__)


@dataclass
class Spec:
    name: str
    fn: Callable[..., Any]
    kind: str                         # step | judge | value | prop
    steps_args: tuple[int, ...] = ()  # positional args that hold nested step lists (-1 = last)
    instruments: tuple[str, ...] = ()
    doc: str = ""
    module: str = ""
    lazy: bool = False                # value functions that want Arg objects, not values
    extra: dict[str, Any] = field(default_factory=dict)


STEPS: dict[str, Spec] = {}
JUDGES: dict[str, Spec] = {}
VALUES: dict[str, Spec] = {}
PROPS: dict[str, Spec] = {}

#: step-name prefix -> instrument it needs
PREFIX_INSTRUMENT = {
    "uart": "uart", "ble": "ble", "meter": "modbus", "load": "load", "scope": "scope", "ev": "ev",
    "leak": "leak", "io": "io", "mains": "mains", "acsrc": "acsrc", "csms": "csms", "rms": "rms",
    "prog": "prog", "manual": "manual",
    "session": "ev",            # a charging session plugs the EV simulator in and out
}


def _add(table: dict[str, Spec], names: str | tuple[str, ...], spec_kw: dict[str, Any], kind: str):
    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        for name in (names if isinstance(names, tuple) else (names,)):
            if name in table:
                log.debug("re-registering %s %s", kind, name)
            table[name] = Spec(name=name, fn=fn, kind=kind, doc=(fn.__doc__ or "").strip().split("\n")[0],
                               module=fn.__module__, **spec_kw)
        return fn
    return deco


def step(*names: str, steps_args: tuple[int, ...] = (), instruments: tuple[str, ...] = ()):
    return _add(STEPS, names, {"steps_args": steps_args, "instruments": instruments}, "step")


def judge(*names: str):
    return _add(JUDGES, names, {}, "judge")


def value(*names: str, lazy: bool = False, bare: bool = False):
    """A value function. ``bare=True``: a bare name (no parentheses) calls it with no arguments,
    e.g. ``fuzz_set``; otherwise a bare name stays a Symbol (``Accepted``)."""
    return _add(VALUES, names, {"lazy": lazy, "extra": {"bare": bare}}, "value")


def prop(*names: str):
    """A namespace attribute such as ``csms.url`` or ``session.ended``."""
    return _add(PROPS, names, {}, "prop")


_loaded = False


def load_all() -> None:
    """Import every step/judge module (idempotent)."""
    global _loaded
    if _loaded:
        return
    import evac.steps as steps_pkg
    for mod in pkgutil.iter_modules(steps_pkg.__path__):
        importlib.import_module(f"evac.steps.{mod.name}")
    try:
        import tests_custom as custom_pkg
        for mod in pkgutil.iter_modules(custom_pkg.__path__):
            importlib.import_module(f"tests_custom.{mod.name}")
    except ImportError:
        log.warning("tests_custom package not found")
    _loaded = True


def instrument_for(step_name: str) -> str | None:
    head = step_name.split(".", 1)[0]
    return PREFIX_INSTRUMENT.get(head) if "." in step_name else None


def vocabulary() -> dict[str, list[dict[str, str]]]:
    """For the README / UI: every registered name with its one-line doc."""
    load_all()
    def rows(t: dict[str, Spec]) -> list[dict[str, str]]:
        return [{"name": k, "doc": v.doc, "module": v.module} for k, v in sorted(t.items())]
    return {"steps": rows(STEPS), "judges": rows(JUDGES), "values": rows(VALUES), "props": rows(PROPS)}
