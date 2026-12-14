"""Live Decoder: every received line becomes a readable, categorised message.

Pipeline per line (after ``BlockDecoder``):

1. Lines the block decoder understood (TRACK_TEMP, RTOS heap, calendar ...) become one
   message per block, updated in place when the block is.
2. Two tasks printing at once can end up on one line
   (``Send : [2,"1200#exicom:[WS-DIAG: ...``), so the line is split at an embedded
   ``#exicom:[`` / ``MQTT:`` marker.
3. Each part is normalised (``#exicom:[`` prefix, ``:o)`` markers, trailing ``...``/``!!!``)
   and offered, in order, to:
   - an open conversation: a Wi-Fi/BLE module AT exchange, a cellular modem command, a
     certificate dump or a cut OCPP frame;
   - the previous message, if the line is an indented detail (``  Local IP Addr = ...``);
   - the ``catalog.RULES``;
   - otherwise it is "Unrecognised" (or a fragment cut by another task).

A conversation is closed by the next one of its kind, after ``GROUP_WINDOW_S`` without a
line, or at the end of the stream.

Routine messages identical to one seen in the last ``REPEAT_WINDOW_S`` (same category,
title and severity) are folded into it as a repeat count (``AT+QIDNSCFG? → ERROR ×14``),
and the view moves it to the bottom. Events (state changes, connects, derates, faults)
always get their own row, so the timeline stays readable.

Secrets are masked in everything shown (Wi-Fi password, PEM keys and certificates). The
capture file always keeps the exact bytes.

Messages are mutable and shared with the view: ``feed`` / ``poll`` / ``flush`` return the
messages that were created or changed. ``removed`` means "folded into another one".
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

from .. import clock as wall_clock
from . import catalog
from .blocks import CALENDAR, HEAP, Block
from .catalog import CATEGORIES, DeviceState, Rule, at_base, at_meaning, guess_severity, worst
from .framer import Line

GROUP_WINDOW_S = 1.5  # a conversation with no new line for this long is complete
DETAIL_WINDOW_S = 1.0  # an indented line within this time belongs to the previous message
REPEAT_WINDOW_S = 120.0  # an identical AT exchange within this time is counted, not listed again
MAX_FIELD_CHARS = 400


@dataclass(eq=False)
class Message:
    seq: int
    received: datetime
    category: str
    severity: str
    title: str
    kind: str  # rule name, or "exchange", "ocpp", "block", "unknown", "fragment" ...
    fields: dict[str, str] = field(default_factory=dict)
    lines: list[str] = field(default_factory=list)  # source lines, secrets masked
    notes: list[str] = field(default_factory=list)  # meaning, hints, firmware issues
    event: bool = False  # worth a place in the events view (state change, boot, fault ...)
    count: int = 1  # identical repeats folded into this message
    last: datetime | None = None  # time of the latest repeat / update
    removed: bool = False  # folded into another message: the view drops it

    @property
    def problem(self) -> bool:
        return self.severity in ("warning", "error")


@dataclass(eq=False)
class _Group:
    kind: str  # "wifi" / "modem" (exchanges), "cert", "ocpp"
    message: Message
    last: datetime  # line time of the latest line
    wall: float  # monotonic time of the latest line (closes conversations when the stream goes quiet)
    command: str | None = None
    replies: list[str] = field(default_factory=list)
    result: str | None = None  # OK / ERROR / RDY / CONNECT ...
    meaning: list[str] = field(default_factory=list)  # the firmware's own reading of the reply
    nbytes: int = 0


# ---- line clean-up -------------------------------------------------------------------------

_PREFIX = re.compile(r"^\s*#+(?P<tag>[A-Za-z]\w*)?:?\[\s*")  # "#exicom:[", "####MQTT:[", "#exicom["
_INNER_PREFIX = re.compile(r"#[A-Za-z]\w*:?\[")
_EMBEDDED = re.compile(r"(?<=[^\s#])(?=#{1,4}[A-Za-z]\w*:\[)|(?<=[^\s#\[-])(?=MQTT: )")
_MOOD = re.compile(r"[\s,!.]*\(?:o(?P<face>[()])\s*")
_TRAILING = re.compile(r"(?:\s|\.{2,}|!+|\]|,)+$")
_DOUBLE_COLON = re.compile(r"\s*:\s+:\s*")
_UTF8_RUN = re.compile(r"(?:<[0-9A-F]{2}>)+")
_HAS_TEXT = re.compile(r"[A-Za-z0-9]")

_WIFI_PASSWORD = re.compile(r'(AT\+QSTAAPINFO\s*=\s*"[^"]*"\s*,\s*")([^"]*)(")', re.IGNORECASE)
_PEM = re.compile(r"(-----BEGIN [A-Z ]+-----)\S*")
_BASE64_LINE = re.compile(r"^[A-Za-z0-9+/=]{40,}$")

_RX = re.compile(r"^WorldNetworkCommTask Receive\s*:\s*(?P<data>.*)$", re.IGNORECASE)
_RX_LEN = re.compile(r"^WorldNetworkCommTask Receive data-length\s*:\s*(?P<bytes>\d+)", re.IGNORECASE)
_TX = re.compile(r"^WorldNetworkCommTask Send\s*:\s*(?P<data>.*)$", re.IGNORECASE)
_MODEM_TX = re.compile(r"^Sending modem data\s*:\s*(?:(?P<what>[A-Za-z][\w ]*?)\s*:\s*)?(?P<cmd>.+)$", re.IGNORECASE)
_MODEM_MEANING = re.compile(r"^(?:Receiving modem data|GSM_Reply|Rx modem data)\s*:\s*(?P<msg>.+)$", re.IGNORECASE)
_RESULT = re.compile(r"^(?P<result>OK|ERROR|RDY|CONNECT|NO CARRIER|BUSY|NO DIALTONE|NO ANSWER)$", re.IGNORECASE)
_PLUS_REPLY = re.compile(r"^\+[A-Z]+\s*:", re.IGNORECASE)
_DIGITS = re.compile(r"^\d{6,}$")
_CERT_END = re.compile(r"^MQTT-CERT\s*:.*\bEND\b", re.IGNORECASE)
_JSON_KEY = re.compile(r'"\w+"\s*:|"\s*:\s*"|"\s*,\s*"')
# A fragment can start inside a key (`Code":"NoError"`), so the opening quote is optional at the start.
_JSON_PAIR = re.compile(r'(?:^|(?<=[{,\s]))"?(?P<key>\w+)"\s*:\s*'
                        r'(?:"(?P<text>[^"]*)"|(?P<num>-?\d+(?:\.\d+)?)|(?P<word>true|false|null))')
_DETAIL = re.compile(r"^\*?(?P<key>[A-Za-z][\w ()/.-]*?)\s*(?:=|:)\s*(?P<value>.*)$")
_HEX_DUMP = re.compile(r"^(?:[0-9A-F]{2}\s+)*[0-9A-F]{2}$")
_KV = re.compile(r"(?P<key>[A-Za-z_][\w-]*)=(?P<value>[^\s,()]+)")
_FRESULT = re.compile(r"FRESULT\s*=\s*(?P<code>\d+)")
_FRAGMENT_START = re.compile(r"^[a-z,\"'\])}=.;:]")


def split_interleaved(text: str) -> list[str]:
    """Split a line where a second task's output starts in the middle of it."""
    parts = [p for p in _EMBEDDED.split(text) if p.strip()]
    return parts or [text]


def _restore_utf8(text: str) -> str:
    """``<E2><80><94>`` (how the framer shows non-ASCII bytes) back to the character, when valid UTF-8."""
    def repl(m: re.Match[str]) -> str:
        data = bytes(int(h, 16) for h in re.findall(r"<([0-9A-F]{2})>", m.group(0)))
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return m.group(0)
    return _UTF8_RUN.sub(repl, text)


@dataclass(frozen=True)
class Normalised:
    text: str  # cleaned, for matching and titles
    core: str  # prefix removed only (keeps JSON intact)
    mood: str | None  # "happy" / "sad"
    indented: bool


def normalise(raw: str) -> Normalised:
    indented = raw[:1] in (" ", "\t") and bool(raw.strip())
    text = _restore_utf8(raw)
    prefix = _PREFIX.match(text)
    if prefix:
        text = text[prefix.end():]
        tag = prefix.group("tag")
        if tag and tag.lower() != "exicom":
            text = f"{tag}: {text}"
    text = _INNER_PREFIX.sub("", text).strip()
    core = _DOUBLE_COLON.sub(" : ", text)
    mood = None
    face = _MOOD.search(text)
    if face:
        mood = "happy" if face.group("face") == ")" else "sad"
        text = (text[:face.start()] + " " + text[face.end():]).strip()
    text = _DOUBLE_COLON.sub(" : ", text)
    text = _TRAILING.sub("", text).strip()
    return Normalised(re.sub(r"[ \t]{2,}", " ", text), core, mood, indented)


def mask(text: str) -> tuple[str, bool]:
    """Hide secrets in a line for display; returns (text, whether anything was hidden)."""
    masked = _WIFI_PASSWORD.sub(lambda m: m.group(1) + "******" + m.group(3), text)
    masked = _PEM.sub(lambda m: m.group(1) + " [hidden]", masked)
    return masked, masked != text


# ---- decoder ----------------------------------------------------------------------------------


class MessageDecoder:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._seq = 0
        self.state = DeviceState()
        self.memory: dict[str, object] = {}
        self.now = wall_clock.now()
        self.mood: str | None = None
        self.counts: dict[str, int] = {key: 0 for key in CATEGORIES}  # live messages per category
        self.severity_counts: dict[str, int] = {key: 0 for key in catalog.SEVERITIES}
        self._groups: dict[str, _Group] = {}
        self._recent: dict[tuple[str, str, str], Message] = {}  # (category, title, severity) -> message, for repeats
        self._recent_text: list[str] = []  # last normalised lines, to spot re-printed tails
        self._block_messages: dict[int, Message] = {}  # block seq -> message
        self._last: Message | None = None  # for indented detail lines
        self._last_at: datetime | None = None
        self._last_exchange_kind = "wifi"
        self._out: list[Message] = []

    # ---- public -----------------------------------------------------------------------------

    def feed(self, line: Line, blocks: list[Block]) -> list[Message]:
        """Messages created or changed by this line."""
        self.now = line.received
        self._expire(line.received)
        if blocks:
            for block in blocks:
                self._block(block, line)
            self._recent_text = (self._recent_text + [normalise(line.text).text])[-20:]
        else:
            for part in split_interleaved(line.text):
                self._part(part, line)
        return self._take()

    def poll(self) -> list[Message]:
        """Close conversations that went quiet (call on a timer)."""
        now = self._clock()
        for kind, group in list(self._groups.items()):
            if now - group.wall > GROUP_WINDOW_S:
                self._close(kind)
        return self._take()

    def flush(self) -> list[Message]:
        """End of stream: close everything still open."""
        for kind in list(self._groups):
            self._close(kind)
        return self._take()

    # ---- plumbing ------------------------------------------------------------------------------

    def _take(self) -> list[Message]:
        out, self._out = self._out, []
        return out

    def _emit(self, message: Message) -> None:
        if not any(m is message for m in self._out):
            self._out.append(message)

    def _new(self, category: str, severity: str, title: str, kind: str, line: Line, source: str | None = None,
             *, event: bool = False) -> Message:
        self._seq += 1
        message = Message(self._seq, line.received, category, severity, title, kind, event=event)
        if source is not None:
            self._add_line(message, source)
        self.counts[category] += 1
        self.severity_counts[severity] += 1
        self._emit(message)
        return message

    def _set_severity(self, message: Message, severity: str) -> None:
        if message.severity != severity:
            if not message.removed:
                self.severity_counts[message.severity] -= 1
                self.severity_counts[severity] += 1
            message.severity = severity
        self._emit(message)

    def _remove(self, message: Message) -> None:
        if not message.removed:
            message.removed = True
            self.counts[message.category] -= 1
            self.severity_counts[message.severity] -= 1
        self._emit(message)

    def _add_line(self, message: Message, raw: str) -> None:
        shown, hidden = mask(raw)
        message.lines.append(shown)
        if hidden and not any("masked" in note for note in message.notes):
            message.notes.append("Secrets are masked here; the .log file keeps the exact line.")

    def _fold(self, message: Message) -> Message:
        """Fold a finished routine message into an identical recent one; returns the message that stays."""
        if message.event or message.removed:
            return message
        key = (message.category, message.title, message.severity)
        old = self._recent.get(key)
        if (old is not None and old is not message and not old.removed
                and message.received - (old.last or old.received) < timedelta(seconds=REPEAT_WINDOW_S)):
            old.count += message.count
            old.last = message.last or message.received
            old.lines = (old.lines + message.lines)[-60:]
            old.fields["repeats"] = str(old.count)
            self._remove(message)
            self._emit(old)
            if self._last is message:
                self._last = old
            return old
        self._recent[key] = message
        if len(self._recent) > 1000:
            self._recent.pop(next(iter(self._recent)))
        return message

    def _expire(self, now: datetime) -> None:
        for kind, group in list(self._groups.items()):
            if now - group.last > timedelta(seconds=GROUP_WINDOW_S):
                self._close(kind)

    # ---- blocks (temperature, heap, clock ...) -----------------------------------------------------

    def _block(self, block: Block, line: Line) -> None:
        message = self._block_messages.get(block.seq)
        category, severity, title, event = _describe_block(block)
        if message is None:
            message = self._new(category, severity, title, "block", line, event=event)
            self._block_messages[block.seq] = message
            if len(self._block_messages) > 200:
                self._block_messages.pop(next(iter(self._block_messages)))
        else:
            message.title = title
            self._set_severity(message, severity)
        message.lines = [mask(text)[0] for text in block.source]
        message.fields = {key: f.raw for key, f in block.fields.items()}
        message.notes = [issue for issue in block.issues if not issue.startswith("waiting for")]
        message.last = line.received
        self._block_state(block)
        self._last, self._last_at = message, line.received
        self._emit(message)

    def _block_state(self, block: Block) -> None:
        state = self.state
        if block.name == HEAP and block.complete:
            free, low = block.number("free"), block.number("min_ever_free")
            if free is not None and low is not None:
                state.set("Health", "Heap free", f"{free // 1024:.0f} KB (lowest {low // 1024:.0f} KB)")
        elif block.name == CALENDAR and block.device_time is not None:
            offset = (block.device_time - block.received).total_seconds()
            state.set("Health", "Device clock", f"{block.device_time:%d-%m %H:%M:%S} ({offset:+.0f} s vs PC)")
        elif block.name == "TRACK_TEMP":
            current = block.fields.get("I_RPH") or block.fields.get("I")
            if current is not None:
                state.set("Charging", "Current", f"{current.raw} A")
            allowed = block.fields.get("I_allowed")
            if allowed is not None:
                state.set("Charging", "Allowed current", f"{allowed.raw} A")
            ntc = block.fields.get("ntc")
            if ntc is not None:
                state.set("Charging", "NTC temperature", f"{ntc.raw} °C")
        elif block.name == "TRACK_DERATE":
            event = block.fields.get("event")
            if event is not None:
                count = int(self.memory.get("derates", 0) or 0) + 1
                self.memory["derates"] = count
                to = block.fields.get("to")
                state.set("Charging", "Last derate", f"{event.raw} → {to.raw if to else '?'} A ({count} so far)",
                          "warning" if event.raw.upper() == "DERATE" else "success")

    # ---- text lines --------------------------------------------------------------------------------

    def _part(self, raw: str, line: Line) -> None:
        norm = normalise(raw)
        self.mood = norm.mood
        text = norm.text
        if not _HAS_TEXT.search(text):
            title = "Separator line" if len(text.strip()) >= 5 else "Empty line"
            self._fold(self._new("system", "debug", title, "empty", line, raw))
            return
        retold = not norm.indented and self._retold(text)
        self._recent_text = (self._recent_text + [text])[-20:]
        if retold:
            message = self._new("other", "debug", "Fragment: the tail of an earlier line printed again", "fragment",
                                line, raw)
            message.fields["text"] = text
            return
        if self._conversation(norm, raw, line):
            return
        if norm.indented and self._detail(text, raw, line):
            return
        for rule in catalog.RULES:
            match = rule.pattern.match(text)
            if match:
                self._apply(rule, match, text, raw, line)
                return
        if self._reply(text, raw, line):
            return
        self._unknown(text, raw, line)

    def _retold(self, text: str) -> bool:
        """The firmware sometimes prints the end of a line again on its own (``PP_READY (reconnect ...)``)."""
        if len(text) < 12:
            return False
        return any(earlier.endswith(text) and earlier != text for earlier in self._recent_text)

    def _apply(self, rule: Rule, match: re.Match[str], text: str, raw: str, line: Line) -> None:
        groups = {k: re.sub(r"\s+", " ", v).strip() for k, v in match.groupdict().items() if v}
        try:
            title = rule.title.format_map(_Missing(groups)) if rule.title else text
        except (IndexError, ValueError):
            title = text
        severity = rule.severity or guess_severity(text)
        message = self._new(rule.category, severity, title, rule.name, line, raw, event=rule.event)
        message.fields.update(groups)
        if rule.note:
            message.notes.append(rule.note)
        if rule.handle is not None:
            outcome = rule.handle(match, self) or {}
            message.title = str(outcome.get("title", message.title))
            if "severity" in outcome:
                self._set_severity(message, str(outcome["severity"]))
            if "event" in outcome:
                message.event = bool(outcome["event"])
            notes = outcome.get("notes")
            if isinstance(notes, list):
                message.notes.extend(str(n) for n in notes)
        self._finish(message, text)
        self._last, self._last_at = message, line.received
        if rule.name == "cert_begin":
            self._open("cert", message, line)
        else:
            self._fold(message)

    def _finish(self, message: Message, text: str) -> None:
        """Common touches: :o( marker, FRESULT codes, key=value fields."""
        if self.mood == "sad" and message.severity in ("debug", "info", "ok"):
            self._set_severity(message, "warning")
            message.notes.append("The firmware printed its failure marker :o( on this line.")
        code = _FRESULT.search(text)
        if code:
            name = catalog.FRESULT.get(int(code.group("code")), "unknown")
            message.notes.append(f"FRESULT={code.group('code')} is {name} (FatFs).")
        for kv in _KV.finditer(text):
            message.fields.setdefault(kv.group("key"), kv.group("value"))

    def _unknown(self, text: str, raw: str, line: Line) -> None:
        if _FRAGMENT_START.match(text) or len(text) < 4 or (" " not in text and len(text) < 16):
            message = self._new("other", "debug", "Fragment of a line cut by another task's output", "fragment",
                                line, raw)
            message.fields["text"] = text
        else:
            message = self._new("other", guess_severity(text), text, "unknown", line, raw)
        self._last, self._last_at = message, line.received
        self._fold(message)

    def _detail(self, text: str, raw: str, line: Line) -> bool:
        """An indented line right after a message adds detail to it (IP addresses, TLS fields, MQTT topic)."""
        message, at = self._last, self._last_at
        if message is None or message.removed or at is None:
            return False
        if line.received - at > timedelta(seconds=DETAIL_WINDOW_S):
            return False
        self._add_line(message, raw)
        stripped = text.strip()
        detail = _DETAIL.match(stripped)
        if _HEX_DUMP.match(stripped):
            self._payload(message, stripped)
        elif detail:
            key, value = detail.group("key").strip(), detail.group("value").strip()
            if _HEX_DUMP.match(value):
                self._payload(message, value)
            else:
                message.fields[key] = value[:MAX_FIELD_CHARS]
                target = catalog.DETAIL_KEYS.get(key.lower())
                if target:
                    self.state.set(target[0], target[1], value)
        message.last = line.received
        self._last_at = line.received
        self._emit(message)
        return True

    def _payload(self, message: Message, hex_text: str) -> None:
        dump = (message.fields.get("payload (hex)", "") + " " + hex_text).strip()
        message.fields["payload (hex)"] = dump[:MAX_FIELD_CHARS * 3]
        data = bytes(int(h, 16) for h in dump.split())
        message.fields["payload"] = data.decode("utf-8", errors="replace")[:MAX_FIELD_CHARS]

    # ---- conversations ------------------------------------------------------------------------------

    def _open(self, kind: str, message: Message, line: Line, command: str | None = None) -> _Group:
        self._close(kind)
        group = _Group(kind, message, line.received, self._clock(), command=command)
        self._groups[kind] = group
        return group

    def _touch(self, group: _Group, line: Line, raw: str) -> None:
        group.last = line.received
        group.wall = self._clock()
        self._add_line(group.message, raw)
        group.message.last = line.received

    def _conversation(self, norm: Normalised, raw: str, line: Line) -> bool:
        text = norm.text
        wifi = self._groups.get("wifi")

        length = _RX_LEN.match(text)
        if length:
            if wifi is None:
                return False
            wifi.nbytes += int(length.group("bytes"))
            self._touch(wifi, line, raw)
            self._exchange_update(wifi)
            if wifi.result is not None:
                self._close("wifi")
            return True

        rx = _RX.match(norm.core) if _RX.match(text) else None
        if rx:
            data = rx.group("data").strip()
            if data.startswith("["):
                self._ocpp(data, "←", line, raw)
            elif data.upper().startswith("AT"):
                message = self._new("wifi", "info", data, "exchange", line, raw)
                group = self._open("wifi", message, line, command=_DOUBLE_COLON.sub(" : ", data))
                if at_base(data) == "AT+QRST":
                    self.memory["qrst_at"] = line.received
                self._exchange_update(group)
            elif wifi is not None and wifi.result is None:
                self._touch(wifi, line, raw)
                if data:
                    self._exchange_reply(wifi, data)
                self._exchange_update(wifi)
            else:
                message = self._new("wifi", "debug", "Wi-Fi/BLE module output", "exchange", line, raw)
                group = self._open("wifi", message, line)
                if data:
                    self._exchange_reply(group, data)
                self._exchange_update(group)
            self._last_exchange_kind = "wifi"
            return True

        tx = _TX.match(norm.core) if _TX.match(text) else None
        if tx:
            data = tx.group("data").strip()
            if data.startswith("["):
                self._ocpp(data, "→", line, raw)
            else:
                message = self._new("wifi", "info", f"Sent to the Wi-Fi/BLE module: {data}", "exchange", line, raw)
                self._last, self._last_at = message, line.received
            return True

        modem = _MODEM_TX.match(text)
        if modem:
            command = modem.group("cmd").strip()
            message = self._new("cellular", "info", command, "exchange", line, raw)
            if modem.group("what"):
                message.fields["step"] = modem.group("what")
            group = self._open("modem", message, line, command=command)
            self._exchange_update(group)
            self._last_exchange_kind = "modem"
            return True

        meaning = _MODEM_MEANING.match(text)
        if meaning and "modem" in self._groups:
            group = self._groups["modem"]
            self._touch(group, line, raw)
            group.meaning.append(meaning.group("msg").strip())
            self._exchange_update(group)
            return True

        result = _RESULT.match(text)
        if result:
            group = self._open_exchange()
            if group is None:
                kind = self._last_exchange_kind
                category = "wifi" if kind == "wifi" else "cellular"
                message = self._new(category, "info", f"Module reply {result.group('result').upper()}", "exchange",
                                    line, raw)
                group = self._open(kind, message, line)
            else:
                self._touch(group, line, raw)
            group.result = result.group("result").upper()
            self._exchange_update(group)
            if group.kind == "modem":
                self._close("modem")
            return True

        if _PLUS_REPLY.match(text) or (_DIGITS.match(text) and "modem" in self._groups) or text.upper().startswith("MCC"):
            self._reply_state(text)
            group = self._open_exchange()
            if group is not None:
                self._touch(group, line, raw)
                self._exchange_reply(group, text)
                self._exchange_update(group)
                return True
            if _PLUS_REPLY.match(text):
                cmd = text.split(":", 1)[0]
                category = "cellular" if re.match(r"^\+(C|QC)", cmd, re.IGNORECASE) else "wifi"
                message = self._new(category, "info", text, "reply", line, raw)
                self._last, self._last_at = message, line.received
                self._fold(message)
                return True
            return False

        cert = self._groups.get("cert")
        if cert is not None:
            if _CERT_END.match(text):
                self._touch(cert, line, raw)
                self._close("cert")
                return True
            if text.startswith("-----BEGIN") or _BASE64_LINE.match(text):
                self._touch(cert, line, raw if text.startswith("-----") else "[base64 hidden]")
                self._emit(cert.message)
                return True

        ocpp = self._groups.get("ocpp")
        if ocpp is not None and _JSON_KEY.search(norm.core):
            self._touch(ocpp, line, raw)
            self._ocpp_fields(ocpp.message, norm.core)
            self._emit(ocpp.message)
            return True
        return False

    def _reply(self, text: str, raw: str, line: Line) -> bool:
        """A plain line nothing else claimed, while a module is answering (e.g. ``Quectel``)."""
        group = self._open_exchange()
        if group is None:
            return False
        self._touch(group, line, raw)
        self._exchange_reply(group, text)
        self._exchange_update(group)
        return True

    def _open_exchange(self) -> _Group | None:
        candidates = [g for kind, g in self._groups.items() if kind in ("wifi", "modem") and g.result is None]
        return max(candidates, key=lambda g: g.last) if candidates else None

    def _reply_state(self, text: str) -> str | None:
        """Update the summary from a module reply; returns a plain-words reading of it, if there is one."""
        for pattern, handler in catalog.REPLY_RULES:
            match = pattern.match(text)
            if match:
                return handler(match, self.state)
        return None

    def _exchange_reply(self, group: _Group, text: str) -> None:
        shown = mask(text)[0]
        if group.command is not None and shown.strip().upper() == mask(group.command)[0].strip().upper():
            return  # the module echoing the command back
        group.replies.append(shown)
        reading = self._reply_state(text)
        if reading and reading not in group.meaning:
            group.meaning.append(reading)

    def _exchange_update(self, group: _Group) -> None:
        message = group.message
        command = mask(group.command)[0] if group.command else None
        reply = next((r for r in group.replies if r.strip()), None)
        if command is None:
            if group.result == "RDY":
                title = "Wi-Fi/BLE module ready (RDY)"
            elif reply is not None:
                title = f"Module output: {reply}" + (f" (+{len(group.replies) - 1} lines)" if len(group.replies) > 1 else "")
            else:
                title = message.title if message.title.startswith("Module reply") else "Wi-Fi/BLE module output"
        else:
            parts = [command]
            reading = ", ".join(group.meaning)
            if reply and reading:
                detail = f"{reply} ({reading})"
            else:
                detail = reply or reading
            if detail:
                more = len(group.replies) - 1 if len(group.replies) > 1 else 0
                parts.append(f"→ {detail}" + (f" (+{more} lines)" if more else ""))
            if group.result and group.result != detail:
                parts.append(f"→ {group.result}" if len(parts) == 1 else f"· {group.result}")
            title = " ".join(parts)
            meaning = at_meaning(group.command or "")
            if meaning:
                message.fields["command meaning"] = meaning
            message.fields["command"] = command
        message.title = title
        if group.replies:
            message.fields["reply"] = " | ".join(group.replies)[:MAX_FIELD_CHARS]
        if group.meaning:
            message.fields["firmware reads it as"] = ", ".join(group.meaning)
        if group.result:
            message.fields["result"] = group.result
        if group.nbytes:
            message.fields["bytes"] = str(group.nbytes)
        severity = "info"
        if group.result in ("ERROR", "NO CARRIER", "BUSY", "NO DIALTONE", "NO ANSWER"):
            severity = "error"
        elif group.meaning:
            severity = worst("info", guess_severity(" ".join(group.meaning)))
            severity = "info" if severity == "ok" else severity
        elif command is None and group.result is None and (reply is None or reply in ("~!E",)):
            severity = "debug"
            if reply == "~!E":
                message.title = f"Binary frame from the module ({group.nbytes} B)" if group.nbytes else \
                    "Binary frame from the module"
        self._set_severity(message, severity)

    def _close(self, kind: str) -> None:
        group = self._groups.pop(kind, None)
        if group is None:
            return
        message = group.message
        if kind in ("wifi", "modem"):
            self._exchange_close(group)
        if kind == "ocpp" and message.severity == "debug":
            self._set_severity(message, "info")
        self._emit(message)

    def _exchange_close(self, group: _Group) -> None:
        message = group.message
        command = group.command
        if command is None and group.result == "RDY":
            qrst = self.memory.get("qrst_at")
            if isinstance(qrst, datetime) and message.received - qrst < timedelta(seconds=10):
                message.title = "Wi-Fi/BLE module ready after AT+QRST"
                self._set_severity(message, "info")
            else:
                message.title = "Wi-Fi/BLE module restarted by itself (RDY without AT+QRST)"
                message.event = True
                message.notes.append("The module sent RDY (its power-up message) although the firmware did not "
                                     "ask for a restart: it reset or browned out.")
                self._set_severity(message, "warning")
                restarts = int(self.memory.get("module_restarts", 0) or 0) + 1
                self.memory["module_restarts"] = restarts
                self.state.set("Health", "Wi-Fi/BLE module restarts", str(restarts), "warning")
        if command is not None:
            base = at_base(command)
            if base == "ATI" and group.replies:
                model = " ".join(r for r in group.replies[:2] if not r.lower().startswith("revision"))
                self.state.set("Device", "Wi-Fi/BLE module", model)
            elif base == "AT+QBLENAME":
                name = re.search(r'"([^"]+)"', command)
                if name:
                    self.state.set("Device", "BLE name", name.group(1))
            elif base == "AT+QSTAAPINFO" and _WIFI_PASSWORD.search(command):
                if not self.memory.get("password_noted"):
                    self.memory["password_noted"] = True
                    message.notes.append("The Wi-Fi password is printed in clear on the debug port (the module's "
                                         "own reply masks it). Firmware issue: mask it in the debug print too.")
                    self._set_severity(message, worst(message.severity, "warning"))
            elif base == "AT+QIDNSCFG" and group.result == "ERROR":
                self.state.set("Connectivity", "Wi-Fi DNS", "AT+QIDNSCFG? keeps returning ERROR", "warning")
        self._fold(message)  # same command, same reply as a recent exchange: count it

    # ---- OCPP -------------------------------------------------------------------------------------

    def _ocpp(self, data: str, arrow: str, line: Line, raw: str) -> None:
        message = self._new("ocpp", "info", f"OCPP {arrow} frame", "ocpp", line, raw, event=True)
        message.fields["direction"] = "to server" if arrow == "→" else "from server"
        try:
            frame = json.loads(data)
        except ValueError:
            frame = None
        if isinstance(frame, list) and frame and isinstance(frame[0], int):
            self._ocpp_frame(message, frame, arrow)
        else:
            call = re.match(r'^\[\s*(?P<type>[234])\s*,\s*"(?P<id>[^"]*)"(?:\s*,\s*"(?P<action>\w+)")?', data)
            action = call.group("action") if call else None
            message.title = f"OCPP {arrow} {action or 'frame'} (cut by another task's output, partly decoded)"
            message.notes.append("Another task printed in the middle of this frame, so only part of it arrived "
                                 "in one piece. Fields found in the following fragments are added here.")
            self._ocpp_fields(message, data)
            self._open("ocpp", message, line)
            self._set_severity(message, "debug")
        self._last, self._last_at = message, line.received

    def _ocpp_frame(self, message: Message, frame: list[object], arrow: str) -> None:
        ids = self.memory.setdefault("ocpp_ids", {})
        assert isinstance(ids, dict)
        kind = frame[0]
        if kind == 2 and len(frame) >= 4:
            uid, action, payload = str(frame[1]), str(frame[2]), frame[3]
            ids[uid] = action
            message.fields.update({"message id": uid, "action": action})
            summary = self._ocpp_payload(message, payload)
            message.title = f"OCPP {arrow} {action}" + (f" · {summary}" if summary else "")
        elif kind == 3 and len(frame) >= 3:
            uid, payload = str(frame[1]), frame[2]
            action = ids.pop(uid, None)
            message.fields["message id"] = uid
            summary = self._ocpp_payload(message, payload)
            message.title = f"OCPP {arrow} {action + ' ' if action else ''}response" + (f" · {summary}" if summary else "")
            if re.search(r"Rejected|Invalid|Blocked", summary or "", re.IGNORECASE):
                self._set_severity(message, "warning")
        elif kind == 4 and len(frame) >= 4:
            uid = str(frame[1])
            action = ids.pop(uid, None)
            message.fields.update({"message id": uid, "error code": str(frame[2]), "description": str(frame[3])})
            message.title = f"OCPP {arrow} error{' for ' + action if action else ''}: {frame[2]} {frame[3]}".strip()
            self._set_severity(message, "error")
        else:
            message.title = f"OCPP {arrow} frame type {kind}"

    def _ocpp_payload(self, message: Message, payload: object) -> str:
        if not isinstance(payload, dict):
            return ""
        for key, value in payload.items():
            text = value if isinstance(value, str) else json.dumps(value)
            message.fields[str(key)] = text[:MAX_FIELD_CHARS]
        self._ocpp_state({str(k): (v if isinstance(v, str) else json.dumps(v)) for k, v in payload.items()})
        wanted = [payload.get(k) for k in ("status", "errorCode", "currentTime", "interval", "idTagInfo")]
        return " · ".join(str(v) if not isinstance(v, dict) else str(v.get("status", "")) for v in wanted if v)

    def _ocpp_fields(self, message: Message, text: str) -> None:
        found: dict[str, str] = {}
        for pair in _JSON_PAIR.finditer(text):
            value = pair.group("text") if pair.group("text") is not None else pair.group("num") or pair.group("word")
            found[pair.group("key")] = value or ""
        message.fields.update({k: v[:MAX_FIELD_CHARS] for k, v in found.items()})
        self._ocpp_state(found)
        status = message.fields.get("status")
        if status and "·" not in message.title:
            message.title = f"{message.title} · {status}"

    def _ocpp_state(self, fields: dict[str, str]) -> None:
        status = fields.get("status")
        if status:
            tone = "danger" if status in ("Faulted", "Unavailable") else "success" if status == "Charging" else "neutral"
            self.state.set("Charging", "OCPP status", status, tone)
        error = fields.get("errorCode")
        if error:
            self.state.set("Charging", "OCPP error code", error, "neutral" if error == "NoError" else "danger")


class _Missing(dict[str, str]):
    """``str.format_map`` helper: a group that did not match shows as empty text."""

    def __missing__(self, key: str) -> str:
        return ""


_TEMPERATURE_BLOCKS = re.compile(r"^(TRACK_|NTC_|AMBIENT_|LOCAL_TRACK|TEMP)", re.IGNORECASE)


def _describe_block(block: Block) -> tuple[str, str, str, bool]:
    """(category, severity, title, event) for a decoded block."""
    problems = [i for i in block.issues if not i.startswith("waiting for")]
    if block.name == HEAP:
        free, total, low = block.number("free"), block.number("total"), block.number("min_ever_free")
        if free is not None and total:
            title = f"RTOS heap: {free // 1024:.0f} KB free of {total // 1024:.0f} KB"  # KB as the firmware prints it
            if low is not None:
                title += f" (lowest {low // 1024:.0f} KB)"
        else:
            title = "RTOS heap report"
        return "system", "warning" if problems else "debug", title, False
    if block.name == CALENDAR:
        if block.device_time is not None:
            return "system", "debug", f"Device clock {block.device_time:%d-%m-%Y %H:%M:%S}", False
        return "system", "warning", "Device clock (invalid date/time)", False
    if block.name == "TRACK_DERATE":
        event = block.fields.get("event")
        step = ""
        if event is not None:
            frm, to, unit = block.fields.get("from"), block.fields.get("to"), block.fields.get("step_unit")
            step = f"{event.raw} {frm.raw if frm else '?'} → {to.raw if to else '?'} {unit.raw if unit else ''}".strip()
        extras = [f"{k} {block.fields[k].raw}" for k in ("ntc", "I_allowed", "track", "pred") if k in block.fields]
        title = "Temperature derate: " + " · ".join([s for s in [step, *extras] if s])
        recovery = event is not None and event.raw.upper() == "RECOVERY"
        return "temperature", "ok" if recovery else "warning", title, True
    category = "temperature" if _TEMPERATURE_BLOCKS.match(block.name) else "other"
    shown = [f"{k}={f.raw}" for k, f in list(block.fields.items())[:8]]
    more = len(block.fields) - len(shown)
    title = f"{block.name}: {' '.join(shown)}" + (f" (+{more})" if more > 0 else "")
    return category, "warning" if problems else "info", title, False
