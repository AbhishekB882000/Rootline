"""Generic judge functions (spec 6.3): comparisons, tolerances, sets, collections, sub-test results.

A judge returns ``J(passed, measured, limit, detail)``. A value that was never measured raises
NotMeasured (the judge becomes an ERROR line); a False result is a FAIL line."""
from __future__ import annotations

import re
from typing import Any, Callable

from ..core.errors import NotMeasured
from ..core.model import Verdict
from ..core.registry import judge
from ..expr import Arg, TestRef
from ..util import as_number, fmt
from .common import J, as_dict, as_list, deep_eq, flatten, loopvar, num, val


# ----------------------------------------------------------------------------- comparisons
@judge("eq")
def eq(ctx: Any, a: Arg, b: Arg) -> Any:
    x, y = val(ctx, a), val(ctx, b)
    return J(deep_eq(x, y), x, f"= {fmt(y)}")


@judge("setup_ok")
def setup_ok(ctx: Any, a: Arg) -> Any:
    """setup_ok(list): the test setup could observe everything it needed. A non-empty list of reasons
    (e.g. the broker refused EVAC's own RMS login) makes the judge not evaluable, so the test is ERROR,
    not FAIL: the charger was not shown to be wrong."""
    why = [str(x) for x in as_list(val(ctx, a)) if x]
    if why:
        return J(None, len(why), "no test setup problem", "test setup: " + " ".join(why))
    return J(True, 0, "no test setup problem")


def _cmp(op: Callable[[float, float], bool], sym: str):
    def fn(ctx: Any, a: Arg, b: Arg) -> Any:
        xa = val(ctx, a)
        if isinstance(xa, (list, dict)):          # per-phase readings: the worst phase decides
            xs = flatten(xa)
            if not xs:
                raise NotMeasured(f"{a.src} has no values")
            x = max(xs) if sym in ("<=", "<") else min(xs)
        else:
            x = num(ctx, a)
        y = num(ctx, b)
        return J(op(x, y), x, f"{sym} {fmt(y)}")
    return fn


judge("le")(_cmp(lambda x, y: x <= y, "<="))
judge("ge")(_cmp(lambda x, y: x >= y, ">="))
judge("lt")(_cmp(lambda x, y: x < y, "<"))
judge("gt")(_cmp(lambda x, y: x > y, ">"))


def _worst(ctx: Any, x: Arg, n: float) -> float:
    """A scalar, or the per-phase reading furthest from the nominal."""
    v = val(ctx, x)
    if isinstance(v, (list, dict)):
        xs = flatten(v)
        if not xs:
            raise NotMeasured(f"{x.src} has no values")
        return max(xs, key=lambda a: abs(a - n))
    return num(ctx, x)


@judge("in_tol")
def in_tol(ctx: Any, x: Arg, nominal: Arg, tol: Arg) -> Any:
    n, t = num(ctx, nominal), num(ctx, tol)
    v = _worst(ctx, x, n)
    return J(abs(v - n) <= t + 1e-12, v, f"{fmt(n)} ± {fmt(t)}")


@judge("in_tol_pct")
def in_tol_pct(ctx: Any, x: Arg, nominal: Arg, pct: Arg) -> Any:
    n, p = num(ctx, nominal), num(ctx, pct)
    v = _worst(ctx, x, n)
    return J(abs(v - n) <= abs(n) * p / 100.0 + 1e-12, v, f"{fmt(n)} ± {fmt(p)} %")


@judge("tol")
def tol(ctx: Any, a: Arg, b: Arg, t: Arg) -> Any:
    x, y, d = num(ctx, a), num(ctx, b), num(ctx, t)
    return J(abs(x - y) <= d + 1e-12, x, f"{fmt(y)} ± {fmt(d)}")


@judge("tol_pct")
def tol_pct(ctx: Any, a: Arg, b: Arg, p: Arg) -> Any:
    x, y, q = num(ctx, a), num(ctx, b), num(ctx, p)
    return J(abs(x - y) <= abs(y) * q / 100.0 + 1e-12, x, f"{fmt(y)} ± {fmt(q)} %",
             f"error {((x - y) / y * 100.0) if y else float('nan'):.3g} %")


@judge("true")
def is_true(ctx: Any, a: Arg) -> Any:
    v = val(ctx, a)
    return J(v is True or (isinstance(v, (int, float)) and v == 1) or (isinstance(v, str) and v.lower() in ("true", "yes")),
             v, "true")


@judge("false")
def is_false(ctx: Any, a: Arg) -> Any:
    v = val(ctx, a)
    return J(v is False or v == 0 or (isinstance(v, str) and v.lower() in ("false", "no")), v, "false")


@judge("not_empty")
def not_empty(ctx: Any, a: Arg) -> Any:
    v = val(ctx, a)
    return J(v not in (None, "", [], {}), v, "not empty")


@judge("in_set")
def in_set(ctx: Any, a: Arg, allowed: Arg) -> Any:
    v = val(ctx, a)
    options = as_list(val(ctx, allowed))
    return J(any(deep_eq(v, o) or (isinstance(v, str) and str(o).upper() == v.upper()) for o in options), v,
             f"in {fmt(options)}")


# ----------------------------------------------------------------------------- text / collections
@judge("none_match")
def none_match(ctx: Any, lines: Arg, pattern: Arg) -> Any:
    items = [str(x) for x in as_list(val(ctx, lines))]
    rx = re.compile(pattern.text, re.IGNORECASE)
    bad = [x for x in items if rx.search(x)]
    return J(not bad, len(bad), f"no line matching /{pattern.text}/", "; ".join(bad[:5]))


@judge("count_ge")
def count_ge(ctx: Any, lines: Arg, n: Arg) -> Any:
    count = len(as_list(val(ctx, lines)))
    want = num(ctx, n)
    return J(count >= want, count, f">= {fmt(want)}")


@judge("contains")
def contains(ctx: Any, lines: Arg, text: Arg) -> Any:
    items = [str(x) for x in as_list(val(ctx, lines))]
    needle = text.text
    return J(any(needle in x for x in items), len(items), f"contains '{needle}'")


@judge("contains_all")
def contains_all(ctx: Any, have: Arg, want: Arg) -> Any:
    log_items = [str(x) for x in as_list(val(ctx, have))]
    needed = [str(x) for x in as_list(val(ctx, want))]
    missing = [w for w in needed if w not in log_items]
    return J(not missing, log_items[-10:], f"contains {fmt(needed)}", f"missing: {', '.join(missing)}" if missing else "")


@judge("contains_text")
def contains_text(ctx: Any, a: Arg, b: Arg) -> Any:
    """contains_text(value, part): str(part) appears in str(value) (e.g. the app version inside the
    BootNotification firmwareVersion 'B:<module>_M:<a.b.c.d>_EM1:..')."""
    x, y = val(ctx, a), val(ctx, b)
    return J(str(y) in str(x), x, f"contains '{y}'")


@judge("has_words")
def has_words(ctx: Any, a: Arg, words: Arg) -> Any:
    """has_words(text, [W1, W2]): every word is in the text (the reset-cause words after RSR=)."""
    text = str(val(ctx, a)).upper().split()
    want = [str(w).upper() for w in as_list(val(ctx, words))]
    missing = [w for w in want if w not in text]
    return J(not missing, " ".join(text), f"has {fmt(want)}", f"missing: {', '.join(missing)}" if missing else "")


@judge("matches_all")
def matches_all(ctx: Any, lines: Arg, patterns: Arg) -> Any:
    """matches_all(lines, [regex...]): every pattern matches at least one line (boot lines are not a
    fixed count: match the ones that must be there)."""
    items = [str(x) for x in as_list(val(ctx, lines))]
    want = [str(p) for p in as_list(val(ctx, patterns))]
    missing = [p for p in want if not any(re.search(p, x) for x in items)]
    return J(not missing, f"{len(want) - len(missing)}/{len(want)} found", f"lines for {len(want)} patterns",
             f"missing: {'; '.join(missing[:5])}" if missing else "")


@judge("bit_set")
def bit_set(ctx: Any, word: Arg, bit: Arg) -> Any:
    w, b = int(num(ctx, word)), int(num(ctx, bit))
    return J(bool(w >> b & 1), f"0x{w:016X}", f"bit {b} set")


@judge("all_true")
def all_true(ctx: Any, a: Arg) -> Any:
    v = val(ctx, a)
    items = list(v.values()) if isinstance(v, dict) else as_list(v)
    if not items:
        raise NotMeasured(f"{a.src} has no entries")
    bad = [k for k, x in (v.items() if isinstance(v, dict) else enumerate(items)) if x is not True]
    return J(not bad, v, "all true", f"false: {fmt(bad)}" if bad else "")


@judge("all_pass")
def all_pass(ctx: Any, a: Arg) -> Any:
    v = val(ctx, a)
    items = as_list(v)
    if not items:
        raise NotMeasured(f"{a.src} has no iterations")
    failed = [i + 1 for i, x in enumerate(items) if x is not True]
    return J(not failed, f"{len(items) - len(failed)}/{len(items)} passed", "all iterations pass",
             f"failed iterations: {failed[:20]}" if failed else "")


@judge("pass")
def passed(ctx: Any, ref: Arg) -> Any:
    tr = ref.value(ctx)
    tid = tr.id if isinstance(tr, TestRef) else str(tr)
    v = ctx.subresults.get(tid)
    if v is None:
        res = ctx.run.latest(tid)
        v = res.verdict if res else None
    if v is None:
        raise NotMeasured(f"{tid} has not run")
    return J(v == Verdict.PASS, v.value if hasattr(v, "value") else v, "PASS")


@judge("pass_all")
def pass_all(ctx: Any) -> Any:
    ran = {k: v for k, v in ctx.subresults.items() if v != Verdict.SKIPPED}   # not applicable to the variant
    if not ran:
        raise NotMeasured("no sub-test ran")
    bad = {k: v.value for k, v in ran.items() if v != Verdict.PASS}
    return J(not bad, {k: v.value for k, v in ctx.subresults.items()}, "all PASS", fmt(bad) if bad else "")


@judge("in_range")
def in_range(ctx: Any, a: Arg, rng: Arg) -> Any:
    v = val(ctx, a)
    r = val(ctx, rng)
    if r is None:
        return J(True, v, "no range in the command sheet", "the sheet states no range: read succeeded")
    lo, hi = float(r[0]), float(r[1])
    try:
        x = as_number(v)
    except TypeError:
        return J(None, v, f"{fmt(lo)} .. {fmt(hi)}", "not a number")
    return J(lo <= x <= hi, x, f"{fmt(lo)} .. {fmt(hi)}")


@judge("in_range_each")
def in_range_each(ctx: Any, a: Arg, sanity: Arg) -> Any:
    values = as_dict(val(ctx, a), a.src)
    s = val(ctx, sanity)
    bad = []
    for k, x in values.items():
        bounds = s.get(str(k)) if isinstance(s, dict) else s
        if bounds is None:
            continue
        if not (float(bounds[0]) <= as_number(x) <= float(bounds[1])):
            bad.append(f"{k}={fmt(x)}")
    return J(not bad, values, f"within {fmt(s)}", ", ".join(bad))


# ----------------------------------------------------------------------------- each_* (keyed results)
def _table(ctx: Any, name: str, rows: list[dict[str, Any]]) -> None:
    ctx.tables[name] = rows


def _each(ctx: Any, measured: Arg, expected: Arg | None, check: Callable[[Any, Any, Any], tuple[bool, Any]],
          limit_text: str, table: str) -> Any:
    data = as_dict(val(ctx, measured), measured.src)
    lv = loopvar(ctx, measured)
    rows, bad = [], []
    if not data:
        raise NotMeasured(f"{measured.src} has no entries")
    for key, m in data.items():
        e = None
        if expected is not None:
            bind = {lv: key} if lv else {}
            e = val(ctx, expected, **bind)
            if isinstance(e, dict):
                e = e.get(key, e.get(str(key)))
        ok, extra = check(key, m, e)
        rows.append({"key": key, "measured": m, "expected": e, "ok": ok, **(extra or {})})
        if not ok:
            bad.append(f"{key}: {fmt(m)}" + (f" (expected {fmt(e)})" if e is not None else ""))
    _table(ctx, table, rows)
    return J(not bad, {r["key"]: r["measured"] for r in rows}, limit_text, "; ".join(bad[:8]))


@judge("each_in_tol")
def each_in_tol(ctx: Any, m: Arg, expected: Arg, t: Arg) -> Any:
    tolv = num(ctx, t)
    return _each(ctx, m, expected, lambda k, x, e: (abs(as_number(x) - as_number(e)) <= tolv + 1e-12, None),
                 f"{expected.src} ± {fmt(tolv)}", m.ident or "each")


@judge("each_tol")
def each_tol(ctx: Any, m: Arg, expected: Arg, t: Arg) -> Any:
    tolv = num(ctx, t)
    def chk(k: Any, x: Any, e: Any) -> tuple[bool, Any]:
        xs = flatten(x)
        return (all(abs(v - as_number(e)) <= tolv + 1e-12 for v in xs) and bool(xs), None)
    return _each(ctx, m, expected, chk, f"{expected.src} ± {fmt(tolv)}", m.ident or "each")


@judge("each_le")
def each_le(ctx: Any, m: Arg, limit: Arg) -> Any:
    lim = num(ctx, limit)
    return _each(ctx, m, None, lambda k, x, e: (all(v <= lim for v in flatten(x)) and bool(flatten(x)), None),
                 f"each <= {fmt(lim)}", m.ident or "each")


@judge("le_each")
def le_each(ctx: Any, m: Arg, limit: Arg) -> Any:
    lim = num(ctx, limit)
    xs = flatten(val(ctx, m))
    if not xs:
        raise NotMeasured(f"{m.src} has no samples")
    return J(max(xs) <= lim, max(xs), f"every sample <= {fmt(lim)}", f"{sum(1 for v in xs if v > lim)} samples above")


@judge("each_eq")
def each_eq(ctx: Any, m: Arg, expected: Arg) -> Any:
    return _each(ctx, m, expected, lambda k, x, e: (deep_eq(x, e), None), f"= {expected.src}", m.ident or "each")


def _pct_err(x: float, ref: float) -> float:
    return (x - ref) / ref * 100.0 if ref else (0.0 if x == 0 else float("inf"))


@judge("each_tol_pct")
def each_tol_pct(ctx: Any, dut: Arg, ref: Arg, t: Arg) -> Any:
    tol_v = val(ctx, t)
    refs = as_dict(val(ctx, ref), ref.src)

    def chk(k: Any, x: Any, e: Any) -> tuple[bool, Any]:
        r = refs.get(k)
        if r is None:
            raise NotMeasured(f"{ref.src}[{k}] was never measured")
        xs, rs = flatten(x), flatten(r)
        pairs = [(a, b) for a, b in zip(xs, rs) if abs(b) > 1e-9]
        point = max(rs) if rs else k
        tl = tol_v(point) if callable(tol_v) else as_number(tol_v)
        errs = [_pct_err(a, b) for a, b in pairs]
        ok = bool(errs) and all(abs(er) <= tl + 1e-9 for er in errs)
        return ok, {"ref": r, "error_pct": max(errs, key=abs) if errs else None, "tol_pct": tl}
    return _each(ctx, dut, None, chk, "± tol % of the reference", dut.ident or "each")


@judge("each_phase_tol_pct")
def each_phase_tol_pct(ctx: Any, dut: Arg, ref: Arg, t: Arg) -> Any:
    xs, rs = flatten(val(ctx, dut)), flatten(val(ctx, ref))
    tl = num(ctx, t)
    if not xs or len(xs) != len(rs):
        raise NotMeasured(f"{dut.src} and {ref.src} don't have the same phases ({len(xs)} vs {len(rs)})")
    errs = [_pct_err(a, b) for a, b in zip(xs, rs)]
    _table(ctx, dut.ident or "phases", [{"key": f"L{i + 1}", "measured": a, "expected": b, "error_pct": e,
                                         "ok": abs(e) <= tl} for i, (a, b, e) in enumerate(zip(xs, rs, errs))])
    return J(all(abs(e) <= tl + 1e-9 for e in errs), xs, f"± {fmt(tl)} % of {fmt(rs)}",
             "errors % " + ", ".join(f"{e:.3g}" for e in errs))


@judge("each_in_tol_pct")
def each_in_tol_pct(ctx: Any, m: Arg, nominal: Arg, t: Arg) -> Any:
    tl = num(ctx, t)
    nom = val(ctx, nominal)

    def chk(k: Any, x: Any, e: Any) -> tuple[bool, Any]:
        n = nom.get(k, nom.get(str(k))) if isinstance(nom, dict) else nom
        if n is None:
            raise NotMeasured(f"no nominal for {k} in {nominal.src}")
        n = as_number(n)
        return abs(as_number(x) - n) <= abs(n) * tl / 100.0 + 1e-12, {"nominal": n}
    return _each(ctx, m, None, chk, f"nominal ± {fmt(tl)} %", m.ident or "each")
