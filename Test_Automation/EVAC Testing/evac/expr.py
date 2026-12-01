"""The catalogue's step / judge mini-language.

Lines such as ``uart.capture(fw_ver, 'CURRENT SOFTWARE VERSION: (\\S+)')`` or
``each_tol(i_ch, max(limits.dlb_sanctioned_a - h, 0) floor 6 else pause, limits.dlb_tol_a)`` are
close to Python but not quite. ``parse()`` rewrites the non-Python parts, then uses Python's
``ast`` to build a tree; nothing is ever passed to ``eval``. Rewrites (string contents are never
touched):

* string literals -> placeholders ``__sN`` (their text is kept verbatim, so regex backslashes work)
* test IDs ``PWR-01`` -> ``__t_PWR_01`` (a TestRef when evaluated; ``GUN-01.r_pp`` reads its var)
* ``pass(`` -> ``pass_(`` (Python keyword)
* numbers with units ``50pct``, ``+120s``, ``16A`` -> the number
* ``X floor N else NAME`` -> ``floor_else(X, N, NAME)``

Arguments are kept lazy (``Arg``): a step decides whether an argument is an output name
(``fw_ver``), a target with a key (``duty[i]``), a nested step list, or a value to evaluate.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Any, Iterator

from .core.errors import ExprError

_TEST_ID = re.compile(r"\b([A-Z]{2,4})-(\d{2})\b")
_UNIT_NUM = re.compile(r"(?<![\w.])\+?(\d+(?:\.\d+)?)(pct|s|A)\b")
_KEYWORDS = {"pass": "pass_", "lambda": "lambda_", "with": "with_", "from": "from_"}
_KEYWORD_RE = re.compile(r"\b(" + "|".join(_KEYWORDS) + r")\b(?=\s*\()")
_FLOOR = re.compile(r"\s+floor\s+([\d.]+)\s+else\s+(\w+)")
_STR = re.compile(r"^__s(\d+)$")
_TID = re.compile(r"^__t_([A-Z]{2,4})_(\d{2})$")


class Symbol(str):
    """A bare name that is not a variable: an enum value (A, Accepted), an output name, or a
    value no step produced yet. Judges treat lowercase unbound symbols as 'not measured'."""
    unbound = True

    def __repr__(self) -> str:
        return f"Symbol({str.__repr__(self)})"


@dataclass(frozen=True)
class TestRef:
    __test__ = False
    id: str

    def __str__(self) -> str:
        return self.id


def looks_like_var(value: Any) -> bool:
    return isinstance(value, Symbol) and bool(re.match(r"^[a-z][a-z0-9_]*$", value))


# --------------------------------------------------------------------------- parsing

def _split_strings(text: str) -> tuple[str, list[str]]:
    out: list[str] = []
    strings: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in "'\"":
            quote, j, buf = ch, i + 1, []
            while j < n and text[j] != quote:
                if text[j] == "\\" and j + 1 < n and text[j + 1] == quote:
                    buf.append(quote)
                    j += 2
                    continue
                buf.append(text[j])
                j += 1
            if j >= n:
                raise ExprError(f"unterminated string in: {text}")
            out.append(f"__s{len(strings)}")
            strings.append("".join(buf))
            i = j + 1
        else:
            out.append(ch)
            i += 1
    return "".join(out), strings


def _floor_else(code: str) -> str:
    while True:
        m = _FLOOR.search(code)
        if not m:
            return code
        # walk back from the match to the start of this argument
        depth, k = 0, m.start() - 1
        while k >= 0:
            c = code[k]
            if c in ")]}":
                depth += 1
            elif c in "([{":
                if depth == 0:
                    break
                depth -= 1
            elif c == "," and depth == 0:
                break
            k -= 1
        left = code[k + 1:m.start()].strip()
        code = code[:k + 1] + f" floor_else({left}, {m.group(1)}, {m.group(2)})" + code[m.end():]


def preprocess(text: str) -> tuple[str, list[str]]:
    code, strings = _split_strings(str(text).strip())
    code = _TEST_ID.sub(lambda m: f"__t_{m.group(1)}_{m.group(2)}", code)
    code = _KEYWORD_RE.sub(lambda m: _KEYWORDS[m.group(1)], code)
    code = _UNIT_NUM.sub(lambda m: m.group(1), code)
    code = _floor_else(code)
    return code, strings


@dataclass
class Parsed:
    src: str
    node: ast.expr
    strings: list[str]


def parse(text: str) -> Parsed:
    if not isinstance(text, str):
        text = str(text)
    code, strings = preprocess(text)
    try:
        tree = ast.parse(code, mode="eval")
    except SyntaxError as exc:
        raise ExprError(f"cannot parse {text!r}: {exc.msg}") from None
    return Parsed(text, tree.body, strings)


def decode_name(name: str) -> str:
    m = _TID.match(name)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    if name.endswith("_") and name[:-1] in _KEYWORDS:
        return name[:-1]
    return name


def dotted(node: ast.AST, p: Parsed) -> str | None:
    if isinstance(node, ast.Name):
        if _STR.match(node.id):
            return None
        return decode_name(node.id)
    if isinstance(node, ast.Attribute):
        base = dotted(node.value, p)
        return f"{base}.{node.attr}" if base else None
    return None


def source(node: ast.AST, p: Parsed) -> str:
    """Readable text of a sub-expression (placeholders restored)."""
    text = ast.unparse(node)
    text = re.sub(r"__s(\d+)", lambda m: repr(p.strings[int(m.group(1))]), text)
    text = re.sub(r"__t_([A-Z]{2,4})_(\d{2})", r"\1-\2", text)
    text = re.sub(r"\bpass_\(", "pass(", text)
    return text


# --------------------------------------------------------------------------- lazy args

class Arg:
    """One argument of a step or judge, unevaluated."""
    __slots__ = ("node", "p")

    def __init__(self, node: ast.AST, p: Parsed) -> None:
        self.node = node
        self.p = p

    def __repr__(self) -> str:
        return f"Arg({self.src})"

    @property
    def src(self) -> str:
        return source(self.node, self.p)

    @property
    def string(self) -> str | None:
        """The literal text if the argument is a quoted string."""
        if isinstance(self.node, ast.Name):
            m = _STR.match(self.node.id)
            if m:
                return self.p.strings[int(m.group(1))]
        if isinstance(self.node, ast.Constant) and isinstance(self.node.value, str):
            return self.node.value
        return None

    @property
    def ident(self) -> str | None:
        """A bare (possibly dotted) name: ``fw_ver``, ``ble.live``, ``PWR-01``."""
        return dotted(self.node, self.p)

    @property
    def text(self) -> str:
        """String content, bare name or source text - for names and enum-like arguments."""
        s = self.string
        if s is not None:
            return s
        return self.ident or self.src

    @property
    def is_list(self) -> bool:
        return isinstance(self.node, (ast.List, ast.Tuple))

    def items(self) -> list["Arg"]:
        if not self.is_list:
            return [self]
        return [Arg(n, self.p) for n in self.node.elts]          # type: ignore[attr-defined]

    def steps(self) -> list["Call"]:
        """The argument as a nested step list."""
        return [Call.from_node(n, self.p) for n in (self.node.elts if self.is_list else [self.node])]  # type: ignore[attr-defined]

    def target(self, ctx: Any) -> tuple[str, Any]:
        """An output target: ``name`` -> (name, None); ``name[key]`` -> (name, evaluated key)."""
        node = self.node
        if isinstance(node, ast.Subscript):
            base = dotted(node.value, self.p)
            if not base:
                raise ExprError(f"bad output target {self.src}")
            return base, Arg(node.slice, self.p).value(ctx)
        name = self.string or self.ident
        if not name:
            raise ExprError(f"bad output target {self.src}")
        return name, None

    def value(self, ctx: Any, **bind: Any) -> Any:
        return evaluate(self.node, self.p, ctx, bind)


@dataclass
class Call:
    """A step (or judge) invocation: dotted name + lazy args."""
    name: str
    args: list[Arg] = field(default_factory=list)
    kwargs: dict[str, Arg] = field(default_factory=dict)
    src: str = ""
    node: ast.AST | None = None
    p: Parsed | None = None

    @classmethod
    def from_node(cls, node: ast.AST, p: Parsed) -> "Call":
        if isinstance(node, ast.Name) and _STR.match(node.id):
            inner = parse(p.strings[int(_STR.match(node.id).group(1))])   # type: ignore[union-attr]
            return cls.from_parsed(inner)
        if isinstance(node, ast.Call):
            name = dotted(node.func, p)
            if not name:
                raise ExprError(f"not a step/judge call: {source(node, p)}")
            return cls(name, [Arg(a, p) for a in node.args],
                       {k.arg: Arg(k.value, p) for k in node.keywords if k.arg}, source(node, p), node, p)
        name = dotted(node, p)
        if name:
            return cls(name, [], {}, source(node, p), node, p)
        raise ExprError(f"not a step/judge call: {source(node, p)}")

    @classmethod
    def from_parsed(cls, parsed: Parsed) -> "Call":
        return cls.from_node(parsed.node, parsed)

    @classmethod
    def from_text(cls, text: str) -> "Call":
        return cls.from_parsed(parse(text))


def walk_calls(node: ast.AST, p: Parsed) -> Iterator[tuple[str, ast.AST]]:
    """Every call name inside an expression (dotted), for validation."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            name = dotted(sub.func, p)
            if name:
                yield name, sub


def walk_strings(p: Parsed) -> list[str]:
    return list(p.strings)


# --------------------------------------------------------------------------- evaluation

_BIN = {
    ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b, ast.FloorDiv: lambda a, b: a // b, ast.Mod: lambda a, b: a % b,
    ast.Pow: lambda a, b: a ** b,
}
_CMP = {
    ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b, ast.Lt: lambda a, b: a < b,
    ast.LtE: lambda a, b: a <= b, ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b,
    ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b,
}


def _num(v: Any) -> Any:
    from .util import coerce
    if isinstance(v, Symbol):
        from .core.errors import NotMeasured
        if looks_like_var(v):
            raise NotMeasured(f"'{v}' was never measured")
        return v
    if isinstance(v, str):
        return coerce(v)
    return v


def evaluate(node: ast.AST, p: Parsed, ctx: Any, bind: dict[str, Any] | None = None) -> Any:
    bind = bind or {}
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        m = _STR.match(node.id)
        if m:
            return p.strings[int(m.group(1))]
        m = _TID.match(node.id)
        if m:
            return TestRef(f"{m.group(1)}-{m.group(2)}")
        return ctx.resolve(decode_name(node.id), bind)
    if isinstance(node, ast.Attribute):
        base_name = dotted(node.value, p)
        if base_name is not None and isinstance(node.value, ast.Name) and ctx.is_namespace(base_name, bind):
            return ctx.ns_attr(base_name, node.attr, bind)
        base = evaluate(node.value, p, ctx, bind)
        return ctx.get_attr(base, node.attr)
    if isinstance(node, ast.Subscript):
        base = evaluate(node.value, p, ctx, bind)
        key = evaluate(node.slice, p, ctx, bind)
        try:
            return base[key]
        except (KeyError, IndexError, TypeError):
            from .core.errors import NotMeasured
            raise NotMeasured(f"{source(node, p)} has no value") from None
    if isinstance(node, ast.Call):
        name = dotted(node.func, p)
        if not name:
            raise ExprError(f"cannot call {source(node.func, p)}")
        args = [evaluate(a, p, ctx, bind) for a in node.args]
        kwargs = {k.arg: evaluate(k.value, p, ctx, bind) for k in node.keywords if k.arg}
        return ctx.call_value(name, args, kwargs, [Arg(a, p) for a in node.args], bind)
    if isinstance(node, ast.BinOp):
        op = _BIN.get(type(node.op))
        if op is None:
            raise ExprError(f"operator not allowed: {source(node, p)}")
        a, b = _num(evaluate(node.left, p, ctx, bind)), _num(evaluate(node.right, p, ctx, bind))
        try:
            return op(a, b)
        except TypeError as exc:
            raise ExprError(f"{source(node, p)}: {exc}") from None
    if isinstance(node, ast.UnaryOp):
        v = evaluate(node.operand, p, ctx, bind)
        if isinstance(node.op, ast.USub):
            return -_num(v)
        if isinstance(node.op, ast.UAdd):
            return +_num(v)
        if isinstance(node.op, ast.Not):
            return not v
        raise ExprError(f"operator not allowed: {source(node, p)}")
    if isinstance(node, ast.Compare):
        left = _num(evaluate(node.left, p, ctx, bind))
        for op, comp in zip(node.ops, node.comparators):
            right = _num(evaluate(comp, p, ctx, bind))
            fn = _CMP.get(type(op))
            if fn is None:
                raise ExprError(f"comparison not allowed: {source(node, p)}")
            try:
                if not fn(left, right):
                    return False
            except TypeError as exc:
                raise ExprError(f"{source(node, p)}: {exc}") from None
            left = right
        return True
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            result: Any = True
            for v in node.values:
                result = evaluate(v, p, ctx, bind)
                if not result:
                    return result
            return result
        result = False
        for v in node.values:
            result = evaluate(v, p, ctx, bind)
            if result:
                return result
        return result
    if isinstance(node, (ast.List, ast.Tuple)):
        return [evaluate(e, p, ctx, bind) for e in node.elts]
    if isinstance(node, ast.Dict):
        out = {}
        for k, v in zip(node.keys, node.values):
            key = evaluate(k, p, ctx, bind) if k is not None else None
            out[str(key) if isinstance(key, Symbol) else key] = evaluate(v, p, ctx, bind)
        return out
    if isinstance(node, ast.IfExp):
        return evaluate(node.body if evaluate(node.test, p, ctx, bind) else node.orelse, p, ctx, bind)
    raise ExprError(f"expression not allowed: {source(node, p)}")
