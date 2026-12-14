"""The "CP Sequence" section: for every test that recorded ``tables['cp_sequence']`` (scope.cp_capture),
the captures in order with their parameters and waveforms, the step log, and a summary of the raw
UART / BLE logs and test log lines written while the test ran. Never raises."""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.model import TestResult
from ..waveform import PARAMS

#: UART lines worth showing in the summary (state, session, PWM / CP, relay, alarms, BLE commands)
UART_KEY = re.compile(r"state|session|pwm|\bcp\b|duty|relay|alarm|charg|start|stop|gun|ble", re.IGNORECASE)
UART_ALARM = re.compile(r"Alarm SET|ALARM", re.IGNORECASE)
MAX_LINES = 40


@dataclass
class LogSummary:
    uart_total: int = 0
    uart_alarms: list[tuple[float, str]] = field(default_factory=list)
    uart_key: list[tuple[float, str]] = field(default_factory=list)
    uart_key_total: int = 0
    ble_total: int = 0
    ble_tx: int = 0
    ble_rx: int = 0
    ble_lines: list[tuple[float, str]] = field(default_factory=list)
    test_log: list[tuple[float, str]] = field(default_factory=list)
    has_uart_log: bool = False
    has_ble_log: bool = False


@dataclass
class Sequence:
    result: TestResult
    rows: list[dict[str, Any]]
    rated_a: float | None
    expected_duty: float | None
    steps: list[dict[str, Any]]
    logs: LogSummary

    @property
    def title(self) -> str:
        return f"{self.result.id} {self.result.name}"


def _num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def expected_duty(amps: float | None) -> float | None:
    if amps is None:
        return None
    return round(amps / 0.6, 2) if amps <= 51 else round(amps / 2.5 + 64, 2)


def _stamp(text: str) -> float | None:
    try:
        return dt.datetime.strptime(text[:23], "%Y-%m-%d %H:%M:%S.%f").timestamp()
    except ValueError:
        return None


def _read_lines(path: Path, t0: float, t1: float) -> list[tuple[float, str]]:
    out: list[tuple[float, str]] = []
    if not path.is_file():
        return out
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                t = _stamp(line)
                if t is None or t < t0 or t > t1:
                    continue
                out.append((t, line[24:].rstrip("\n")))
    except OSError:
        pass  # reviewed: an optional log missing from the run folder: the report shows what exists
    return out


def _ble_text(raw: str) -> tuple[str, str]:
    try:
        d = json.loads(raw)
    except ValueError:
        return "", raw
    if not isinstance(d, dict):
        return "", raw
    direction = str(d.get("dir", ""))
    return direction, f"{direction.upper():4} {d.get('hex') or d.get('text') or ''}".strip()


def summarise_logs(run_dir: Path, r: TestResult) -> LogSummary:
    s = LogSummary()
    t0, t1 = (r.started or 0) - 0.5, (r.finished or r.started or 0) + 0.5
    uart_path, ble_path = run_dir / "uart.log", run_dir / "ble.log"
    s.has_uart_log, s.has_ble_log = uart_path.is_file(), ble_path.is_file()
    uart = _read_lines(uart_path, t0, t1)
    s.uart_total = len(uart)
    s.uart_alarms = [x for x in uart if UART_ALARM.search(x[1])][:MAX_LINES]
    key = [x for x in uart if UART_KEY.search(x[1])]
    s.uart_key_total = len(key)
    s.uart_key = key[-MAX_LINES:]
    for t, raw in _read_lines(ble_path, t0, t1):
        direction, text = _ble_text(raw)
        s.ble_total += 1
        s.ble_tx += direction == "tx"
        s.ble_rx += direction == "rx"
        if len(s.ble_lines) < MAX_LINES:
            s.ble_lines.append((t, text))
    ev = run_dir / "events.jsonl"
    if ev.is_file():
        try:
            with open(ev, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    data = e.get("data") or {}
                    if e.get("ch") == "log" and isinstance(data, dict) and data.get("test") == r.id:
                        t = _stamp(str(e.get("t", "")))
                        if t is not None and t0 <= t <= t1:
                            s.test_log.append((t, str(data.get("text", ""))))
        except OSError:
            pass  # reviewed: an optional log missing from the run folder: the report shows what exists
    return s


def build(run_dir: Path, results: list[TestResult]) -> list[Sequence]:
    out: list[Sequence] = []
    for r in results:
        rows = (r.tables or {}).get("cp_sequence")
        if not isinstance(rows, list) or not rows:
            continue
        try:
            rated = _num((r.vars or {}).get("rated_a"))
            steps = [s for s in r.steps if s.get("depth", 0) == 0]
            out.append(Sequence(r, rows, rated, expected_duty(rated), steps, summarise_logs(Path(run_dir), r)))
        except Exception:                      # the report must still be written
            continue
    return out


def summary(row: dict[str, Any]) -> str:
    """One line per capture: a DC level has no duty or frequency, so it is shown as its level."""
    if row.get("pwm"):
        return (f"PWM on, top {fmt_param(row, 'top')} V, base {fmt_param(row, 'base')} V, duty {fmt_param(row, 'duty')} %, "
                f"{fmt_param(row, 'frequency')} Hz")
    return f"DC {fmt_param(row, 'top')} V (PWM off)"


def fmt_param(row: dict[str, Any], key: str) -> str:
    v = row.get(key)
    if v is None:
        return "-"
    if key == "frequency":
        return f"{v:.1f}"
    if key in ("duty",):
        return f"{v:.2f}"
    return f"{v:.3g}" if abs(v) < 100 else f"{v:.1f}"


def chart(row: dict[str, Any]) -> dict[str, Any] | None:
    """A plots.svg chart dict for one capture's reduced waveform."""
    wave = row.get("wave") or {}
    ts, vs = wave.get("t_ms") or [], wave.get("v") or []
    if not ts or len(ts) != len(vs):
        return None
    return {"title": str(row.get("label", "")), "x_label": "time (ms)",
            "series": [{"name": "CP (V)", "points": list(zip(ts, vs))}], "kind": "line"}


PARAM_HEADERS = [(k, f"{label} ({unit})") for k, label, unit in PARAMS]
