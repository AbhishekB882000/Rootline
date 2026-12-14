"""Load, validate and expand ``catalogue/test_catalogue.yaml``.

Loading never raises for content problems: every problem becomes an ``Issue`` (error or
warning) attached to the catalogue and to the test. A test with an error issue is reported
NOT RUN with the message, and the rest of the catalogue still runs."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import paths
from .core import registry
from .core.errors import ExprError
from .expr import Arg, Call, Parsed, parse, walk_calls

log = logging.getLogger(__name__)

TEST_FIELDS = {"id", "name", "group", "level", "requires", "instruments", "depends_on", "pre", "steps",
               "judge", "cleanup", "timeout_s", "ref", "kind", "enabled_default", "plot", "note",
               "generate", "description", "link_retries", "network"}
#: cfg.net_mode values a test's ``network:`` section may name (see evac.netmode).
NETWORK_MODES = ("wifi", "sim")
DERIVED_FLAGS = {"three_phase", "has_cmd_path"}
LEVELS = {"A", "S", "M"}
KINDS = {"normal", "monitor", "post"}
_LIMIT_REF = re.compile(r"\blimits\.([A-Za-z_]\w*)")
_CFG_REF = re.compile(r"\bcfg\.([A-Za-z_]\w*)")
#: 'use(TC_01_Start_Stop_Session)' in pre / steps / cleanup: that test's lines of the same section.
_USE = re.compile(r"^\s*use\(\s*['\"]?([A-Za-z0-9_.-]+)['\"]?\s*\)\s*$")


@dataclass
class Issue:
    severity: str          # error | warning
    test_id: str
    where: str
    message: str

    def __str__(self) -> str:
        loc = f"{self.test_id} {self.where}".strip()
        return f"[{self.severity.upper()}] {loc}: {self.message}"

    def to_dict(self) -> dict[str, str]:
        return {"severity": self.severity, "test_id": self.test_id, "where": self.where, "message": self.message}


@dataclass
class LimitDef:
    key: str
    default: Any
    unit: str = ""
    min: float | None = None
    max: float | None = None
    src: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "default": self.default, "unit": self.unit, "min": self.min,
                "max": self.max, "src": self.src}


@dataclass
class TestDef:
    __test__ = False
    id: str
    name: str
    group: str
    level: str
    requires: list[str] = field(default_factory=list)
    instruments: list[str] = field(default_factory=list)
    depends_on: list[str] = field(default_factory=list)
    pre: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    judge: list[str] = field(default_factory=list)
    cleanup: list[str] = field(default_factory=list)
    timeout_s: float | None = None
    link_retries: int | None = None   # restarts after a link error (None = defaults.retries_on_link_error)
    #: Per OCPP network (cfg.net_mode): what the test needs in that mode, added to requires /
    #: instruments: {'wifi': {'requires': [...], 'instruments': [...]}, 'sim': {...}}. Empty = the
    #: test does not depend on the network. A test that lists only one mode is skipped in the other.
    network: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    ref: str = ""
    kind: str = "normal"
    enabled_default: bool = True
    plot: dict[str, Any] | None = None
    note: str = ""
    description: str = ""
    uses: list[str] = field(default_factory=list)
    generate: str = ""
    parent: str = ""               # generated rows: the template's id
    gen_key: str = ""              # the command id / config key it was generated for
    issues: list[Issue] = field(default_factory=list)
    cfg_keys: set[str] = field(default_factory=set)
    limit_keys: set[str] = field(default_factory=set)
    _calls: dict[str, list[Call]] = field(default_factory=dict, repr=False)
    _judges: list[Parsed] = field(default_factory=list, repr=False)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def is_template(self) -> bool:
        return bool(self.generate) and not self.parent

    def calls(self, section: str) -> list[Call]:
        return self._calls.get(section, [])

    # ---- OCPP network mode (cfg.net_mode) ------------------------------------------------
    def runs_in(self, mode: str) -> bool:
        """False when the test is written for the other network only (it is then SKIPPED)."""
        return not self.network or mode in self.network

    def requires_for(self, mode: str) -> list[str]:
        extra = (self.network.get(mode) or {}).get("requires") or []
        return self.requires + [r for r in extra if r not in self.requires]

    def instruments_for(self, mode: str) -> list[str]:
        extra = (self.network.get(mode) or {}).get("instruments") or []
        return self.instruments + [i for i in extra if i not in self.instruments]

    @property
    def judges(self) -> list[Parsed]:
        return self._judges

    def summary(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "group": self.group, "level": self.level,
                "requires": self.requires, "instruments": self.instruments, "depends_on": self.depends_on,
                "kind": self.kind, "enabled_default": self.enabled_default, "parent": self.parent,
                "gen_key": self.gen_key, "ref": self.ref, "note": self.note,
                "description": self.description, "uses": self.uses, "timeout_s": self.timeout_s,
                "steps": self.steps, "pre": self.pre, "judge": self.judge, "plot": self.plot,
                "network": self.network,
                "limit_keys": sorted(self.limit_keys), "cfg_keys": sorted(self.cfg_keys),
                "issues": [i.to_dict() for i in self.issues]}


@dataclass
class Catalogue:
    path: Path
    schema_version: Any = None
    spec_version: Any = None
    variants: dict[str, dict[str, Any]] = field(default_factory=dict)
    limits: dict[str, LimitDef] = field(default_factory=dict)
    instruments: dict[str, dict[str, Any]] = field(default_factory=dict)
    defaults: dict[str, Any] = field(default_factory=dict)
    entries: list[TestDef] = field(default_factory=list)      # the YAML rows (templates included)
    tests: list[TestDef] = field(default_factory=list)        # runnable rows (templates expanded)
    issues: list[Issue] = field(default_factory=list)
    default_cleanup: list[Call] = field(default_factory=list)

    def by_id(self, test_id: str) -> TestDef | None:
        for t in self.tests:
            if t.id == test_id:
                return t
        for t in self.entries:
            if t.id == test_id:
                return t
        return None

    def children(self, parent_id: str) -> list[TestDef]:
        return [t for t in self.tests if t.parent == parent_id]

    @property
    def groups(self) -> list[str]:
        seen: list[str] = []
        for t in self.entries:
            if t.group not in seen:
                seen.append(t.group)
        return seen

    def variant_flags(self, variant: str) -> dict[str, Any]:
        flags = dict(self.variants.get(variant, {}))
        phases = flags.get("phases") or [1]
        flags["three_phase"] = 3 in phases
        flags["has_cmd_path"] = bool(flags.get("ble"))
        flags["name"] = variant
        return flags

    def cfg_keys(self) -> list[str]:
        keys: set[str] = set()
        for t in self.tests + self.entries:
            keys |= t.cfg_keys
        return sorted(keys)

    @property
    def error_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "error")


# --------------------------------------------------------------------------- loading

def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _expand_use(t: TestDef, by_id: dict[str, TestDef], stack: list[str]) -> None:
    """Replace 'use(OTHER_ID)' lines with OTHER_ID's lines of the same section (recursively), so a
    test can extend another one without copying it. The other test's instruments and requirements
    are added too. Done once per test (t._used marks it)."""
    if getattr(t, "_used", False):
        return
    for section in ("pre", "steps", "cleanup"):
        out: list[str] = []
        for line in getattr(t, section):
            m = _USE.match(str(line))
            if not m:
                out.append(line)
                continue
            ref = by_id.get(m.group(1))
            if ref is None:
                t.issues.append(Issue("error", t.id, section, f"use(): no test '{m.group(1)}' in the catalogue"))
                continue
            if ref.id == t.id or ref.id in stack:
                t.issues.append(Issue("error", t.id, section, f"use(): '{ref.id}' would include itself"))
                continue
            _expand_use(ref, by_id, stack + [t.id])
            out.extend(getattr(ref, section))
            if ref.id not in t.uses:
                t.uses.append(ref.id)
            t.instruments += [x for x in ref.instruments if x not in t.instruments]
            t.requires += [x for x in ref.requires if x not in t.requires]
            for mode, spec in ref.network.items():            # a used test's network needs come along
                mine = t.network.setdefault(mode, {"requires": [], "instruments": []})
                for k in ("requires", "instruments"):
                    mine[k] = mine.get(k, []) + [x for x in spec.get(k, []) if x not in mine.get(k, [])]
        setattr(t, section, out)
    t._used = True                                  # type: ignore[attr-defined]


def _line(value: Any) -> str:
    """A step written as a YAML mapping (``ev.set_state(A)`` without quotes is fine, but
    ``wait: 5`` would be a dict) -> text."""
    if isinstance(value, dict) and len(value) == 1:
        k, v = next(iter(value.items()))
        return f"{k}({v})"
    return str(value)


def load(path: Path | None = None, *, expand: bool = True) -> Catalogue:
    registry.load_all()
    path = Path(path or paths.CATALOGUE_FILE)
    cat = Catalogue(path=path)
    try:
        import yaml
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        cat.issues.append(Issue("error", "", "file", f"catalogue not found: {path.name}"))
        return cat
    except Exception as exc:                               # yaml.YAMLError and anything odd
        cat.issues.append(Issue("error", "", "file", f"YAML error: {exc}"))
        return cat
    if not isinstance(data, dict):
        cat.issues.append(Issue("error", "", "file", "the catalogue must be a mapping"))
        return cat

    cat.schema_version = data.get("schema_version")
    cat.spec_version = data.get("spec_version")
    if cat.schema_version != 1:
        cat.issues.append(Issue("warning", "", "schema_version",
                                f"expected schema_version 1, found {cat.schema_version!r}"))
    _load_variants(cat, data.get("variants"))
    _load_limits(cat, data.get("limits"))
    cat.instruments = {k: (v or {}) for k, v in (data.get("instruments") or {}).items()}
    cat.defaults = dict(data.get("defaults") or {})
    for line in _as_list(cat.defaults.get("cleanup")):
        try:
            call = Call.from_text(_line(line))
            if call.name not in registry.STEPS:
                cat.issues.append(Issue("error", "", "defaults.cleanup", f"unknown step '{call.name}'"))
            else:
                cat.default_cleanup.append(call)
        except ExprError as exc:
            cat.issues.append(Issue("error", "", "defaults.cleanup", str(exc)))

    seen: set[str] = set()
    for index, raw in enumerate(_as_list(data.get("tests"))):
        if not isinstance(raw, dict):
            cat.issues.append(Issue("error", f"#{index + 1}", "", "a test must be a mapping"))
            continue
        t = _build_test(raw, index)
        if t.id in seen:
            t.issues.append(Issue("error", t.id, "id", "duplicate test id"))
        seen.add(t.id)
        cat.entries.append(t)

    by_id = {t.id: t for t in cat.entries}
    for t in cat.entries:
        _expand_use(t, by_id, [])
    ids = {t.id for t in cat.entries}
    for t in cat.entries:
        _validate(cat, t, ids)

    cat.tests = []
    for t in cat.entries:
        if t.generate:
            if expand:
                cat.tests.extend(_expand(cat, t))
        else:
            cat.tests.append(t)
    for t in cat.entries + [x for x in cat.tests if x.parent]:
        for issue in t.issues:
            if issue not in cat.issues:
                cat.issues.append(issue)
    return cat


def _load_variants(cat: Catalogue, raw: Any) -> None:
    if not isinstance(raw, dict) or not raw:
        cat.issues.append(Issue("error", "", "variants", "no variants defined"))
        return
    for name, flags in raw.items():
        if not isinstance(flags, dict):
            cat.issues.append(Issue("error", "", f"variants.{name}", "must be a mapping"))
            continue
        cat.variants[str(name)] = dict(flags)


def _load_limits(cat: Catalogue, raw: Any) -> None:
    if not isinstance(raw, dict):
        cat.issues.append(Issue("error", "", "limits", "no limits defined"))
        return
    for key, spec in raw.items():
        if not isinstance(spec, dict) or "default" not in spec:
            cat.issues.append(Issue("error", "", f"limits.{key}", "needs at least {default: ...}"))
            continue
        lim = LimitDef(str(key), spec.get("default"), str(spec.get("unit", "") or ""), spec.get("min"),
                       spec.get("max"), str(spec.get("src", "") or ""))
        problem = check_limit_value(lim, lim.default)
        if problem and lim.default is not None:
            cat.issues.append(Issue("error", "", f"limits.{key}", f"default {problem}"))
        cat.limits[lim.key] = lim


def check_limit_value(lim: LimitDef, value: Any) -> str:
    """'' if ``value`` is acceptable for ``lim``, else the reason."""
    if value is None:
        return ""
    if isinstance(lim.default, list) or isinstance(value, list):
        if not isinstance(value, list) or not value:
            return "must be a non-empty list of numbers"
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
            return "must be a list of numbers"
        return ""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return f"must be a number, not {value!r}"
    if lim.min is not None and value < lim.min:
        return f"{value} is below the minimum {lim.min}"
    if lim.max is not None and value > lim.max:
        return f"{value} is above the maximum {lim.max}"
    return ""


def _build_test(raw: dict[str, Any], index: int) -> TestDef:
    tid = str(raw.get("id") or f"#{index + 1}")
    t = TestDef(
        id=tid, name=str(raw.get("name") or tid), group=str(raw.get("group") or tid.split("-")[0]),
        level=str(raw.get("level") or "A"),
        requires=[str(x) for x in _as_list(raw.get("requires"))],
        instruments=[str(x) for x in _as_list(raw.get("instruments"))],
        depends_on=[str(x) for x in _as_list(raw.get("depends_on"))],
        pre=[_line(x) for x in _as_list(raw.get("pre"))],
        steps=[_line(x) for x in _as_list(raw.get("steps"))],
        judge=[_line(x) for x in _as_list(raw.get("judge"))],
        cleanup=[_line(x) for x in _as_list(raw.get("cleanup"))],
        ref=str(raw.get("ref") or ""), kind=str(raw.get("kind") or "normal"),
        enabled_default=bool(raw.get("enabled_default", True)),
        plot=raw.get("plot") if isinstance(raw.get("plot"), dict) else None,
        note=str(raw.get("note") or ""), generate=str(raw.get("generate") or ""),
        description=" ".join(str(raw.get("description") or "").split()),
    )
    if "id" not in raw:
        t.issues.append(Issue("error", tid, "id", "missing id"))
    if not t.description:
        t.issues.append(Issue("warning", tid, "description",
                              "no description: say what is tested, how, and what a pass means"))
    for key in raw:
        if key not in TEST_FIELDS:
            t.issues.append(Issue("warning", tid, key, "unknown field (ignored)"))
    if raw.get("timeout_s") is not None:
        try:
            t.timeout_s = float(raw["timeout_s"])
            if t.timeout_s <= 0:
                raise ValueError
        except (TypeError, ValueError):
            t.issues.append(Issue("error", tid, "timeout_s", f"must be a positive number, not {raw['timeout_s']!r}"))
    if raw.get("link_retries") is not None:
        try:
            t.link_retries = int(raw["link_retries"])
            if t.link_retries < 0:
                raise ValueError
        except (TypeError, ValueError):
            t.issues.append(Issue("error", tid, "link_retries", f"must be 0 or more, not {raw['link_retries']!r}"))
    if raw.get("network") is not None:
        net = raw["network"]
        if not isinstance(net, dict) or not net:
            t.issues.append(Issue("error", tid, "network", "must map wifi / sim to {requires, instruments}"))
        else:
            for mode, spec in net.items():
                if mode not in NETWORK_MODES:
                    t.issues.append(Issue("error", tid, "network", f"unknown network '{mode}' (wifi or sim)"))
                    continue
                spec = spec or {}
                if not isinstance(spec, dict) or set(spec) - {"requires", "instruments"}:
                    t.issues.append(Issue("error", tid, "network", f"{mode}: only 'requires' and 'instruments'"))
                    continue
                t.network[mode] = {k: [str(x) for x in _as_list(spec.get(k))] for k in ("requires", "instruments")}
    if raw.get("plot") is not None and t.plot is None:
        t.issues.append(Issue("warning", tid, "plot", "must be a mapping {type, x, y}"))
    return t


def _validate(cat: Catalogue, t: TestDef, ids: set[str]) -> None:
    if t.level not in LEVELS:
        t.issues.append(Issue("error", t.id, "level", f"must be A, S or M, not {t.level!r}"))
    if t.kind not in KINDS:
        t.issues.append(Issue("error", t.id, "kind", f"must be one of {sorted(KINDS)}, not {t.kind!r}"))
    flags = set(DERIVED_FLAGS)
    for v in cat.variants.values():
        flags |= set(v)
    for r in t.requires:
        if r not in flags:
            t.issues.append(Issue("error", t.id, "requires", f"unknown feature flag '{r}'"))
    for i in t.instruments:
        if cat.instruments and i not in cat.instruments:
            t.issues.append(Issue("error", t.id, "instruments", f"unknown instrument '{i}'"))
    for mode, spec in t.network.items():
        for r in spec.get("requires", []):
            if r not in flags:
                t.issues.append(Issue("error", t.id, "network", f"{mode}: unknown feature flag '{r}'"))
        for i in spec.get("instruments", []):
            if cat.instruments and i not in cat.instruments:
                t.issues.append(Issue("error", t.id, "network", f"{mode}: unknown instrument '{i}'"))
    for d in t.depends_on:
        if d not in ids:
            t.issues.append(Issue("error", t.id, "depends_on", f"unknown test '{d}'"))
    if t.plot is not None and not ({"x", "y"} <= set(t.plot)):
        t.issues.append(Issue("warning", t.id, "plot", "needs x and y"))
    if t.generate and not re.match(r"^(per_command\((read|write)\)|per_config_key)$", t.generate):
        t.issues.append(Issue("error", t.id, "generate", f"unknown generator '{t.generate}'"))
    if not t.generate:
        compile_test(cat, t)


def compile_test(cat: Catalogue, t: TestDef) -> None:
    """Parse every line, check names against the registries and the limit keys."""
    t._calls = {}
    for section in ("pre", "steps", "cleanup"):
        calls: list[Call] = []
        for n, line in enumerate(getattr(t, section)):
            where = f"{section}[{n + 1}]"
            try:
                call = Call.from_text(line)
            except ExprError as exc:
                t.issues.append(Issue("error", t.id, where, str(exc)))
                continue
            _check_step(t, call, where)
            calls.append(call)
        t._calls[section] = calls
    t._judges = []
    for n, line in enumerate(t.judge):
        where = f"judge[{n + 1}]"
        try:
            parsed = parse(line)
        except ExprError as exc:
            t.issues.append(Issue("error", t.id, where, str(exc)))
            continue
        _check_judge(t, parsed, where)
        t._judges.append(parsed)
    if t.kind == "normal" and not t.steps and not t.judge:
        t.issues.append(Issue("error", t.id, "steps", "a test needs steps or a judge"))
    text = " ".join(t.pre + t.steps + t.judge + t.cleanup)
    for key in _LIMIT_REF.findall(text):
        t.limit_keys.add(key)
        if cat.limits and key not in cat.limits:
            t.issues.append(Issue("error", t.id, "limits", f"unknown limit key 'limits.{key}'"))
    t.cfg_keys |= set(_CFG_REF.findall(text))


def _check_step(t: TestDef, call: Call, where: str) -> None:
    spec = registry.STEPS.get(call.name)
    if spec is None:
        t.issues.append(Issue("error", t.id, where, f"unknown step '{call.name}' in: {call.src}"))
        return
    nested = {i if i >= 0 else len(call.args) + i for i in spec.steps_args}
    for i, arg in enumerate(call.args):
        if i in nested and arg.is_list:
            for sub_n, sub in enumerate(_safe_steps(t, arg, where)):
                _check_step(t, sub, f"{where}.{i + 1}.{sub_n + 1}")
        else:
            _check_values(t, arg, where)
    for arg in call.kwargs.values():
        _check_values(t, arg, where)


def _safe_steps(t: TestDef, arg: Arg, where: str) -> list[Call]:
    try:
        return arg.steps()
    except ExprError as exc:
        t.issues.append(Issue("error", t.id, where, str(exc)))
        return []


def _check_values(t: TestDef, arg: Arg, where: str) -> None:
    for name, _node in walk_calls(arg.node, arg.p):
        if name not in registry.VALUES and name not in registry.JUDGES:
            t.issues.append(Issue("error", t.id, where, f"unknown function '{name}' in: {arg.src}"))


def _check_judge(t: TestDef, parsed: Parsed, where: str) -> None:
    import ast as _ast
    node = parsed.node
    top: Call | None = None
    if isinstance(node, (_ast.Call, _ast.Name, _ast.Attribute)):
        try:
            top = Call.from_node(node, parsed)
        except ExprError:
            top = None
    if top is not None and top.name in registry.JUDGES:
        for arg in top.args + list(top.kwargs.values()):
            _check_values(t, arg, where)
        return
    if top is not None and isinstance(node, (_ast.Name, _ast.Attribute)):
        t.issues.append(Issue("error", t.id, where, f"unknown judge '{top.name}'"))
        return
    if top is not None and isinstance(node, _ast.Call) and top.name not in registry.VALUES:
        t.issues.append(Issue("error", t.id, where, f"unknown judge '{top.name}' in: {parsed.src}"))
        return
    _check_values(t, Arg(node, parsed), where)


# --------------------------------------------------------------------------- generate: rows

def _expand(cat: Catalogue, template: TestDef) -> list[TestDef]:
    from . import generation
    try:
        if template.generate.startswith("per_command"):
            mode = "read" if "read" in template.generate else "write"
            items = generation.ble_commands(mode)
            placeholder = "cmd"
        else:
            items = generation.ocpp_config_keys()
            placeholder = "key"
    except Exception as exc:                        # registry missing, bad config file...
        template.issues.append(Issue("error", template.id, "generate", f"cannot expand: {exc}"))
        return [template]
    if not items:
        template.issues.append(Issue("warning", template.id, "generate", "the generator produced no rows"))
    out: list[TestDef] = []
    for item in items:
        key, label = item["key"], item["label"]
        child = TestDef(
            id=f"{template.id}.{item['suffix']}", name=f"{template.name}: {label}", group=template.group,
            level=template.level, requires=list(template.requires), instruments=list(template.instruments),
            depends_on=list(template.depends_on),
            pre=[generation.substitute(x, placeholder, key) for x in template.pre],
            steps=[generation.substitute(x, placeholder, key) for x in template.steps],
            judge=[generation.substitute(x, placeholder, key) for x in template.judge],
            cleanup=[generation.substitute(x, placeholder, key) for x in template.cleanup],
            timeout_s=template.timeout_s, link_retries=template.link_retries, ref=template.ref, kind=template.kind,
            network={m: {k: list(v) for k, v in spec.items()} for m, spec in template.network.items()},
            enabled_default=template.enabled_default and item.get("enabled", True), plot=template.plot,
            note=item.get("note", ""), parent=template.id, gen_key=key,
            description=template.description.replace("{" + placeholder + "}", key),
            issues=[i for i in template.issues if i.severity == "warning"],
        )
        compile_test(cat, child)
        out.append(child)
    return out
