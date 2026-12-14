"""Tolerant parser for the charger's UART debug log (115200 8N1, log output only).

What the real log does (see tests/fixtures/sample_uart_boot.log):

* lines carry ``#exicom:[`` / ``#exicom[`` prefixes, sometimes in the middle of a line;
* two tasks print at once, so one task's line is cut into pieces between the other task's
  lines (``LFS geometryMQTT: Task started`` / ``: page=2048 blocQTT: ...``);
* a capture tool may add ``20-11-2026 14:59:36.126 [RX] - `` timestamps and literal
  ``<CR><LF>`` markers, and its own line breaks cut lines (``#exicom:[NAND Fi`` | ``le Initial...``).

The parser rebuilds logical lines, strips prefixes, keeps a numbered history, extracts the
known patterns (``config/uart_patterns.json``) into ``state``, and lets steps search, wait and
collect. Searches also try each pair of adjacent lines joined, for splits it could not undo."""
from __future__ import annotations

import logging
import re
import threading
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable

from . import paths
from .util import coerce, read_json

log = logging.getLogger(__name__)

_TS = re.compile(r"(?:^|\r?\n)\d{2}-\d{2}-\d{4} \d{2}:\d{2}:\d{2}\.\d{3} \[(?:RX|TX)\] - ")
_MARKERS = re.compile(r"<CR><LF>|<LF><CR>|<CR>|<LF>")
_KV = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(-?[\d.]+)")


def _num(text: str) -> bool:
    try:
        float(text)
        return True
    except ValueError:                  # 'band=90..95'
        return False


@dataclass
class Line:
    idx: int
    t: float
    text: str


def load_patterns() -> dict[str, Any]:
    data = read_json(paths.CONFIG_DIR / "uart_patterns.json", {}) or {}
    return data


class UartParser:
    def __init__(self, clock: Any = None, maxlines: int = 200000,
                 on_line: Callable[[Line], None] | None = None, patterns: dict[str, Any] | None = None) -> None:
        self.clock = clock
        self.on_line = on_line
        cfg = patterns if patterns is not None else load_patterns()
        self._prefix = re.compile("|".join(cfg.get("prefixes") or [r"#exicom:\[", r"#exicom\["]))
        self._markers: dict[str, str] = dict(cfg.get("interleave_markers") or {})
        self.patterns: dict[str, re.Pattern[str]] = {}
        for name, spec in (cfg.get("patterns") or {}).items():
            try:
                self.patterns[name] = re.compile(spec["re"] if isinstance(spec, dict) else str(spec))
            except re.error:
                continue
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self.lines: deque[Line] = deque(maxlen=maxlines)
        self._next = 0
        self._partial = ""
        self._orphan: str | None = None
        self.state: dict[str, Any] = {}
        self.track: list[tuple[float, dict[str, float]]] = []
        self.boots: list[int] = []          # line index of each bootloader banner
        self.alarms: list[tuple[float, str]] = []
        self.last_rx = 0.0
        self.bytes_in = 0

    # ------------------------------------------------------------------ input
    _t_override: float | None = None

    def now(self) -> float:
        if self._t_override is not None:
            return self._t_override
        return self.clock.now() if self.clock is not None else 0.0

    def feed_line(self, text: str, t: float | None = None) -> None:
        """One complete physical line with an exact timestamp (used by the simulated charger)."""
        with self._lock:
            self._t_override = t
            try:
                self.bytes_in += len(text) + 2
                self.last_rx = self.now()
                self._physical(text)
                if self._orphan is not None and not text.strip():
                    pass
            finally:
                self._t_override = None

    def feed(self, data: bytes | str) -> None:
        """Live serial bytes. Lines end at \\n; \\r is dropped. A partial tail waits for more."""
        text = data.decode("utf-8", "replace") if isinstance(data, (bytes, bytearray)) else str(data)
        with self._lock:
            self.bytes_in += len(text)
            self.last_rx = self.now()
            buf = self._partial + text.replace("\r", "")
            parts = buf.split("\n")
            self._partial = parts.pop()
            for p in parts:
                self._physical(p)

    def feed_replay(self, text: str) -> None:
        """Text saved by a capture tool: timestamps + literal <CR><LF> markers. Real newlines in
        such text are the tool's chunk breaks, not line ends, so they are removed."""
        if "<LF>" not in text and "<CR>" not in text:
            self.feed(_TS.sub("\n", text))
            return
        body = _TS.sub("", text)
        body = re.sub(r"\r?\n", "", body)
        body = _MARKERS.sub("\n", body)
        self.feed(body)
        self.flush()

    def flush(self) -> None:
        with self._lock:
            if self._partial:
                p, self._partial = self._partial, ""
                self._physical(p)
            if self._orphan is not None:
                o, self._orphan = self._orphan, None
                self._logical(o)

    # ------------------------------------------------------------------ reconstruction
    def _split(self, s: str) -> list[str]:
        pieces: list[str] = []
        while True:
            best: tuple[int, str] | None = None
            for marker, repl in self._markers.items():
                start = 1
                while True:
                    pos = s.find(marker, start)
                    if pos <= 0:
                        break
                    head = repl[: len(repl) - len(marker)] if repl.endswith(marker) else ""
                    if head and s[:pos].endswith(head):      # part of the full marker, not a cut
                        start = pos + 1
                        continue
                    if best is None or pos < best[0]:
                        best = (pos, marker)
                    break
            if best is None:
                pieces.append(s)
                return pieces
            pos, marker = best
            pieces.append(s[:pos])
            s = self._markers[marker] + s[pos + len(marker):]

    def _physical(self, raw: str) -> None:
        s = raw.rstrip()
        if not s.strip():
            return
        pieces = self._split(s)
        if len(pieces) > 1:
            orphan, messages = pieces[0], pieces[1:]
            self._orphan = (self._orphan or "") + orphan
            for m in messages:
                self._logical(m)
            return
        if self._orphan is not None:
            joined, self._orphan = self._orphan + s, None
            self._logical(joined)
            return
        self._logical(s)

    def _logical(self, text: str) -> None:
        clean = self._prefix.sub("", text).strip()
        if not clean:
            return
        line = Line(self._next, self.now(), clean)
        self._next += 1
        self.lines.append(line)
        self._extract(line)
        self._cond.notify_all()
        if self.on_line is not None:
            try:
                self.on_line(line)
            except Exception:
                log.debug("a listener error must not stop the UART reader", exc_info=True)  # reviewed

    def _extract(self, line: Line) -> None:
        text = line.text
        for name, rx in self.patterns.items():
            m = rx.search(text)
            if not m:
                continue
            if name == "boot_banner":
                self.boots.append(line.idx)
                self.state["booting"] = True
                self.state["bl_version"] = m.group(1)
                self.state.pop("i_allowed_cap", None)
            elif name == "temp_derate":                 # three-phase / HC: one step to 16 A
                self.state["i_allowed_cap"] = coerce(m.group(1))
            elif name == "temp_recover":
                self.state.pop("i_allowed_cap", None)
            elif name == "track_derate":                # single-phase decision line: carries ntc and I_allowed
                values = {k: float(v) for k, v in _KV.findall(m.group(4)) if _num(v)}
                values.setdefault("I_allowed", float(m.group(3)))
                merged = dict(self.state.get("track_temp") or {})
                merged.update(values)
                self.state["track_temp"] = merged
                self.state["track_derate"] = m.group(1)
                self.track.append((line.t, merged))
            elif name == "main_app":
                self.state["booting"] = False
                self.state["main_app_t"] = line.t
            elif name == "gun_pwm_state":
                self.state["gun_pwm_state"] = m.group(1)
                self.state["gun_pwm_digit"] = m.group(2) if m.lastindex and m.lastindex >= 2 else None
            elif name == "gun_state":
                self.state["gun_state"] = m.group(1)
            elif name == "track_temp":
                values = {k: float(v) for k, v in _KV.findall(m.group(1)) if _num(v)}
                self.state["track_temp"] = values
                self.track.append((line.t, values))
                if len(self.track) > 50000:
                    del self.track[:10000]
            elif name == "alarm":
                self.alarms.append((line.t, m.group(1)))
                self.state["last_alarm"] = m.group(1)
            elif m.groups():
                self.state[name] = coerce(m.group(1))
            else:
                self.state[name] = True

    # ------------------------------------------------------------------ queries
    @property
    def mark(self) -> int:
        """Index the next line will get."""
        with self._lock:
            return self._next

    def last_boot(self) -> int:
        with self._lock:
            return self.boots[-1] if self.boots else 0

    def _window(self, since: int) -> list[Line]:
        return [ln for ln in self.lines if ln.idx >= since]

    def _matches(self, rx: re.Pattern[str], lines: list[Line]) -> list[tuple[re.Match[str], Line]]:
        out: list[tuple[re.Match[str], Line]] = []
        seen: set[int] = set()
        for i, ln in enumerate(lines):
            m = rx.search(ln.text)
            if m:
                out.append((m, ln))
                seen.add(ln.idx)
        for a, b in zip(lines, lines[1:]):          # adjacent pairs, for splits not undone
            if a.idx in seen or b.idx in seen:
                continue
            m = rx.search(a.text + b.text)
            if m and m.end() > len(a.text) and m.start() < len(a.text):
                out.append((m, b))
                seen.add(b.idx)
        out.sort(key=lambda x: x[1].idx)
        return out

    def search(self, pattern: str | re.Pattern[str], since: int = 0, last: bool = True) -> tuple[re.Match[str], Line] | None:
        rx = re.compile(pattern) if isinstance(pattern, str) else pattern
        with self._lock:
            found = self._matches(rx, self._window(since))
        if not found:
            return None
        return found[-1] if last else found[0]

    def find_all(self, pattern: str | re.Pattern[str], since: int = 0) -> list[tuple[re.Match[str], Line]]:
        rx = re.compile(pattern) if isinstance(pattern, str) else pattern
        with self._lock:
            return self._matches(rx, self._window(since))

    def wait_for(self, pattern: str | re.Pattern[str], since: int, timeout_s: float,
                 stop: threading.Event | None = None, check: Callable[[], None] | None = None,
                 last: bool = False) -> tuple[re.Match[str], Line] | None:
        """First match at or after ``since``, waiting up to ``timeout_s`` (clock seconds)."""
        rx = re.compile(pattern) if isinstance(pattern, str) else pattern
        end = self.now() + timeout_s
        while True:
            hit = self.search(rx, since, last=last)
            if hit:
                return hit
            if check is not None:
                check()
            if stop is not None and stop.is_set():
                return None
            left = end - self.now()
            if left <= 0:
                return None
            with self._cond:
                real = self.clock.real(left) if self.clock is not None else left
                self._cond.wait(min(max(real, 0.0005), 0.05))

    def text_since(self, since: int) -> str:
        with self._lock:
            return "\n".join(ln.text for ln in self._window(since))

    @property
    def uart_state(self) -> str | None:
        """CP state letter from the last 'Gun PWM State ->' line (A..F)."""
        return self.state.get("gun_pwm_state")
