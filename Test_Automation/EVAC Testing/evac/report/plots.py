"""Turn a test's ``plot:`` field plus its recorded series / tables into chart data, and draw it as
inline SVG. Never raises: missing data gives None and the report says so."""
from __future__ import annotations

import html
import math
from typing import Any

from ..util import as_number

#: categorical slots 1-3 of the validated reference palette (light surface)
SERIES_COLORS = ["#257de0", "#f47230", "#00b894"]
INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"


def _num(v: Any) -> float | None:
    if isinstance(v, list):
        nums = [x for x in (_num(i) for i in v) if x is not None]
        return max(nums) if nums else None
    try:
        x = as_number(v)
        return x if math.isfinite(x) else None
    except TypeError:
        return None


def build(result: Any) -> dict[str, Any] | None:
    """{'title', 'x_label', 'series': [{'name', 'points': [(x, y)]}], 'kind'} or None."""
    spec = result.plot
    if not spec:
        return None
    x_name = str(spec.get("x", ""))
    ys = spec.get("y") or []
    ys = [str(y) for y in (ys if isinstance(ys, list) else [ys])]
    kind = str(spec.get("type", "line"))
    series_out: list[dict[str, Any]] = []
    s = result.series or {}
    if x_name in s and s.get(x_name):
        xs = s[x_name]
        for y in ys:
            col = s.get(y)
            if not col:
                continue
            if any(isinstance(v, list) and len(v) > 1 for v in col):
                n = max(len(v) for v in col if isinstance(v, list))
                for ph in range(n):
                    pts = [(x, _num(v[ph])) for x, v in zip(xs, col) if isinstance(v, list) and len(v) > ph]
                    series_out.append({"name": f"{y} L{ph + 1}", "points": [p for p in pts if p[1] is not None]})
            else:
                pts = [(x, _num(v)) for x, v in zip(xs, col)]
                series_out.append({"name": y, "points": [p for p in pts if p[1] is not None and p[0] is not None]})
    else:
        tables = result.tables or {}
        table = None
        for key in ys + list(tables):
            rows = tables.get(key)
            if isinstance(rows, list) and rows and isinstance(rows[0], dict) and "key" in rows[0]:
                table = rows
                break
        if table is None:
            return None
        for y in ys:
            pts = []
            for r in table:
                if "ref" in r and x_name not in ("setpoint_a", "house_load_a"):
                    xv = _num(r.get("ref"))
                else:
                    xv = _num(r.get("key"))
                if "expected" in y or y == "expected":
                    yv = _num(r.get("expected"))
                elif "error" in y:
                    yv = _num(r.get("error_pct"))
                else:
                    yv = _num(r.get("measured"))
                if xv is not None and yv is not None:
                    pts.append((xv, yv))
            if pts:
                series_out.append({"name": y, "points": sorted(pts)})
    series_out = [x for x in series_out if x["points"]][:3]
    if not series_out:
        return None
    return {"title": f"{result.id} {result.name}", "x_label": x_name, "series": series_out, "kind": kind}


def _ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    if hi <= lo:
        hi = lo + 1.0
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = min((m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw), default=raw)
    start = math.floor(lo / step) * step
    out, v = [], start
    while v <= hi + step * 0.01:
        out.append(round(v, 10))
        v += step
    return out


def _fmt(v: float) -> str:
    return f"{v:.4g}"


def svg(chart: dict[str, Any], width: int = 640, height: int = 260) -> str:
    left, right, top, bottom = 56, 16, 16, 40
    all_pts = [p for s in chart["series"] for p in s["points"]]
    xs = [p[0] for p in all_pts]
    ys = [p[1] for p in all_pts]
    xt, yt = _ticks(min(xs), max(xs)), _ticks(min(min(ys), 0.0) if min(ys) >= 0 else min(ys), max(ys))
    x0, x1, y0, y1 = xt[0], xt[-1], yt[0], yt[-1]
    pw, ph = width - left - right, height - top - bottom

    def X(v: float) -> float:
        return left + (v - x0) / ((x1 - x0) or 1) * pw

    def Y(v: float) -> float:
        return top + ph - (v - y0) / ((y1 - y0) or 1) * ph
    parts = [f'<svg viewBox="0 0 {width} {height}" width="100%" role="img" aria-label="{html.escape(chart["title"])}" '
             f'style="max-width:{width}px;font:11px system-ui,-apple-system,Segoe UI,sans-serif">']
    for v in yt:
        parts.append(f'<line x1="{left}" x2="{width - right}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" stroke="{GRID}" stroke-width="1"/>')
        parts.append(f'<text x="{left - 6}" y="{Y(v) + 4:.1f}" text-anchor="end" fill="{INK2}">{_fmt(v)}</text>')
    for v in xt:
        parts.append(f'<text x="{X(v):.1f}" y="{height - bottom + 16}" text-anchor="middle" fill="{INK2}">{_fmt(v)}</text>')
    parts.append(f'<line x1="{left}" x2="{width - right}" y1="{top + ph}" y2="{top + ph}" stroke="{AXIS}" stroke-width="1"/>')
    parts.append(f'<text x="{left + pw / 2:.1f}" y="{height - 6}" text-anchor="middle" fill="{INK2}">'
                 f'{html.escape(chart["x_label"])}</text>')
    step_kind = chart.get("kind") == "step"
    for i, s in enumerate(chart["series"]):
        color = SERIES_COLORS[i % len(SERIES_COLORS)]
        pts = s["points"]
        if step_kind:
            path = []
            for j, (x, y) in enumerate(pts):
                if j:
                    path.append(f"{X(x):.1f},{Y(pts[j - 1][1]):.1f}")
                path.append(f"{X(x):.1f},{Y(y):.1f}")
            d = " ".join(path)
        else:
            d = " ".join(f"{X(x):.1f},{Y(y):.1f}" for x, y in pts)
        parts.append(f'<polyline points="{d}" fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round"/>')
        if len(pts) <= 60:
            for x, y in pts:
                parts.append(f'<circle cx="{X(x):.1f}" cy="{Y(y):.1f}" r="4" fill="{color}" stroke="#ffffff" stroke-width="2">'
                             f'<title>{html.escape(s["name"])}: x={_fmt(x)}, y={_fmt(y)}</title></circle>')
        else:
            parts.append(f'<polyline points="{d}" fill="none" stroke="transparent" stroke-width="12">'
                         f'<title>{html.escape(s["name"])}: {len(pts)} samples, '
                         f'{_fmt(min(p[1] for p in pts))} to {_fmt(max(p[1] for p in pts))}</title></polyline>')
    parts.append("</svg>")
    legend = ""
    if len(chart["series"]) >= 2:
        items = "".join(f'<span class="lg"><i style="background:{SERIES_COLORS[i % 3]}"></i>{html.escape(s["name"])}</span>'
                        for i, s in enumerate(chart["series"]))
        legend = f'<div class="legend">{items}</div>'
    return legend + "".join(parts)
