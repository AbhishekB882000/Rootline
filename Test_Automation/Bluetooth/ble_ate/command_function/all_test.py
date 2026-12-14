"""All Command Test (pure): every command in the registry, one after another, then a verdict each.

It answers "does the charger implement the BLE commands?" without changing the charger:

* **GET** every readable command, on every GET sub-index the sheet lists. PASS = a reply for that
  request (header matches) that decodes; FAIL = no reply, a reply for another request, or an error;
  REJECTED = the charger answered FF FF FF FF. A rejection of a command whose access the sheet
  does not define (or of an other-model command) is NOT SUPPORTED, not a failure.
* **SET write-back** (off by default): GET the value, SET that same value, GET it again. PASS when
  the charger accepts it and reads back what was written. The value never changes, so the charger
  keeps its configuration. Only plain stored values qualify (see ``set_block``).
* Everything else is listed as **NOT RUN** with the reason: actions, reboots, commands the sheet
  asks to confirm, text written over several frames, GETs that change state, other models.

Nothing is guessed: what is sent comes from the registry and ``operations``; replies are judged
by ``service.classify``.
"""
from __future__ import annotations

import csv
import datetime as _dt
import json
from collections.abc import Callable, Generator, Iterable, Sequence
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from rootline_common import timeutil

from . import codec, operations
from .registry import Command, Registry
from .service import CommandService, Job, LogEntry, Result

TITLE = "All Command Test"
#: Consecutive items with no reply after which the run stops (the charger has gone quiet).
DEFAULT_MAX_SILENT = 10


class Verdict(Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    REJECTED = "REJECTED"
    NOT_SUPPORTED = "NOT SUPPORTED"
    NOT_RUN = "NOT RUN"
    STOPPED = "STOPPED"

    @property
    def tone(self) -> str:
        return {"PASS": "success", "FAIL": "danger", "REJECTED": "danger", "NOT SUPPORTED": "warning",
                "NOT RUN": "muted", "STOPPED": "muted"}[self.value]


@dataclass(frozen=True)
class Options:
    include_undefined: bool = True       # GET commands whose access the sheet doesn't define
    include_other_model: bool = False    # GET commands documented for other charger models
    set_write_back: bool = False         # SET the value just read and read it back


@dataclass(frozen=True)
class TestItem:
    index: int
    command: Command
    kind: str                            # "GET", "SET" (write-back) or "NONE" (not sent)
    sub: int | None = None               # GET: the D3 read; SET: the D3 written
    read_sub: int | None = None          # SET: the GET D3 that reads the value back
    reason: str = ""                     # NONE: why it is not sent

    @property
    def test(self) -> str:
        if self.kind == "GET":
            subs = operations.ascii_get_subs(self.command)
            if subs:
                return "GET " + " + ".join(f"0x{s:02X}" for s in subs)
            return f"GET 0x{self.sub:02X}"
        if self.kind == "SET":
            return f"SET 0x{self.sub:02X} write-back (GET 0x{self.read_sub:02X})"
        return "-"

    @property
    def runs(self) -> bool:
        return self.kind != "NONE"


@dataclass(frozen=True)
class ItemResult:
    item: TestItem
    verdict: Verdict
    value: str = ""
    detail: str = ""
    tx: tuple[str, ...] = ()
    rx: tuple[str, ...] = ()
    ms: float | None = None


# ---- what is sent --------------------------------------------------------------

def set_block(command: Command) -> str:
    """Why a command's SET is not part of the write-back test ('' = it is).

    Only a stored value that can be read, written and read again with plain 4-byte frames,
    and that the sheet marks with no confirmation, side effect or reboot, is written back."""
    if command.is_action:
        return "Action command: it makes the charger do something, so it is never sent automatically."
    if command.confirm_before_send:
        return "The sheet asks for confirmation before sending: test it from its own panel."
    if any(operations.reboots(command, codec.build_frame(command.code, o.value)) for o in command.set_options):
        return "Reboots the charger or its BLE module."
    if command.undefined_access:
        return "SET access is not defined in the command sheet."
    if not command.get:
        return "Write-only: there is no GET to read the value back."
    if command.echo_only:
        return "Echo only on SpinAir LC: there is no value to read back."
    if operations.is_ascii_command(command):
        return "Text written over several frames: test it from its own panel or Sequences."
    if command.code in operations.READ_ALL_SKIP:
        return f"Not sent automatically: {operations.READ_ALL_SKIP[command.code]}."
    if command.side_effect:
        return f"Side effect in the sheet: {command.side_effect}."
    if not command.set_options or not command.get_options:
        return "The sheet lists no SET or GET sub-index for it."
    if len(command.set_options) > 1 and len(command.set_options) != len(command.get_options):
        return "Its SET sub-indices don't pair one-to-one with GET sub-indices."
    return ""


def plan(registry: Registry, options: Options = Options()) -> list[TestItem]:
    """Every command of the registry, in order: what is sent for it, or why nothing is."""
    items: list[TestItem] = []

    def add(command: Command, kind: str, sub: int | None = None, read_sub: int | None = None,
            reason: str = "") -> None:
        items.append(TestItem(len(items), command, kind, sub, read_sub, reason))

    for command in registry.commands:
        if command.other_model and not options.include_other_model:
            add(command, "NONE", reason="Other charger models only (not in SpinAir LC firmware).")
            continue
        before = len(items)
        if command.get_capable:
            if command.code in operations.READ_ALL_SKIP:
                add(command, "NONE", reason=f"GET not sent: {operations.READ_ALL_SKIP[command.code]}.")
            elif command.undefined_access and not options.include_undefined:
                add(command, "NONE", reason="GET not sent: access not defined in the command sheet (option off).")
            elif operations.ascii_get_subs(command):
                add(command, "GET", operations.ascii_get_subs(command)[0])
            else:
                for option in command.get_options:
                    add(command, "GET", option.value)
        if command.set or command.is_action or command.access_class == "WO":
            if command.other_model:
                add(command, "NONE", reason="SET not sent: other charger models only.")
            elif why := set_block(command):
                add(command, "NONE", reason=why)
            elif not options.set_write_back:
                add(command, "NONE", reason="SET write-back is off.")
            else:
                for option in command.set_options:
                    add(command, "SET", option.value, operations.verify_sub(command, option.value))
        if len(items) == before:
            add(command, "NONE", reason="The sheet lists no sub-index to send.")
    return items


# ---- judging a reply -----------------------------------------------------------------

def verdict_of(command: Command, result: Result) -> Verdict:
    if result.good:
        return Verdict.PASS
    if result is Result.REJECTED:
        return Verdict.NOT_SUPPORTED if command.undefined_access or command.other_model else Verdict.REJECTED
    return Verdict.FAIL


def _hex(entries: Iterable[LogEntry]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    entries = list(entries)
    return (tuple(codec.to_hex(e.tx) for e in entries),
            tuple(codec.to_hex(e.rx) if e.rx else "-" for e in entries))


def _why(entry: LogEntry) -> str:
    return entry.message or entry.result.value


Step = Generator[Any, Any, "ItemResult"]


def run_get(service: CommandService, item: TestItem) -> Step:
    command = item.command
    subs = operations.ascii_get_subs(command) or [item.sub]
    entries: list[LogEntry] = []
    for sub in subs:
        entry = yield from service.exchange(command, "GET", codec.get_frame(command.code, sub))
        entries.append(entry)
        if not entry.result.good:
            tx, rx = _hex(entries)
            return ItemResult(item, verdict_of(command, entry.result), entry.decoded, _why(entry), tx, rx)
    tx, rx = _hex(entries)
    if len(entries) > 1:
        if all(e.result is Result.ECHO for e in entries):
            return ItemResult(item, Verdict.PASS, "echo", "Echo only on SpinAir LC: no value.", tx, rx)
        return ItemResult(item, Verdict.PASS, repr(codec.join_ascii([e.rx or b"" for e in entries])), "", tx, rx)
    entry = entries[0]
    note = entry.message if entry.result is Result.OK else ("Echo only on SpinAir LC: no value."
                                                            if entry.result is Result.ECHO else "")
    return ItemResult(item, Verdict.PASS, entry.decoded, note, tx, rx)


def run_set(service: CommandService, item: TestItem) -> Step:
    """GET -> SET the same D4..D7 -> GET; PASS when the value read back is the value written."""
    command = item.command
    entries: list[LogEntry] = []

    def done(verdict: Verdict, value: str, detail: str) -> ItemResult:
        tx, rx = _hex(entries)
        return ItemResult(item, verdict, value, detail, tx, rx)

    first = yield from service.exchange(command, "GET", codec.get_frame(command.code, item.read_sub))
    entries.append(first)
    if not first.result.good or first.rx is None or len(first.rx) < codec.FRAME_LEN:
        return done(verdict_of(command, first.result), "", f"Read before writing failed: {_why(first)}")
    data = first.rx[4:8]
    written = yield from service.exchange(command, "SET", codec.build_frame(command.code, item.sub, data))
    entries.append(written)
    if not written.result.good:
        return done(verdict_of(command, written.result), first.decoded,
                    f"SET of the value just read was not accepted: {_why(written)}")
    back = yield from service.exchange(command, "GET", codec.get_frame(command.code, item.read_sub))
    entries.append(back)
    if not back.result.good or back.rx is None:
        return done(Verdict.FAIL, first.decoded, f"Read-back failed: {_why(back)}")
    if back.rx[4:8] != data:
        return done(Verdict.FAIL, back.decoded, f"Wrote {codec.to_hex(data)} (the value read), "
                                                f"read back {codec.to_hex(back.rx[4:8])}.")
    return done(Verdict.PASS, first.decoded, f"Wrote back {codec.to_hex(data)} and read the same value.")


def job(service: CommandService, items: Sequence[TestItem], on_result: Callable[[ItemResult], None],
        max_silent: int = DEFAULT_MAX_SILENT) -> Job:
    """Runs the items in order; ``on_result`` gets each result as it is known."""
    results: list[ItemResult] = []
    runnable = [i for i in items if i.runs]
    silent = 0
    for item in runnable:
        start = service.now()
        result = yield from (run_get(service, item) if item.kind == "GET" else run_set(service, item))
        result = ItemResult(result.item, result.verdict, result.value, result.detail, result.tx, result.rx,
                            round((service.now() - start) * 1000, 1))
        results.append(result)
        on_result(result)
        if not service.connected:
            return service._outcome(Result.ERROR, f"The link dropped after {len(results)} of {len(runnable)} "
                                                  f"tests. {summary_text(results)}", data=results)
        no_reply = result.verdict is Verdict.FAIL and result.rx and all(r == "-" for r in result.rx)
        silent = silent + 1 if no_reply else 0
        if max_silent and silent >= max_silent:
            return service._outcome(Result.ERROR, f"Stopped: no reply to {silent} tests in a row (is the charger "
                                                  f"still answering?). {summary_text(results)}", data=results)
    overall = overall_verdict(results)
    return service._outcome(Result.OK if overall is Verdict.PASS else Result.VERIFY_FAIL,
                            f"{overall.value}: {summary_text(results)}", data=results)


# ---- summary and report ---------------------------------------------------------------

def counts(results: Iterable[ItemResult]) -> dict[Verdict, int]:
    out = {v: 0 for v in Verdict}
    for r in results:
        out[r.verdict] += 1
    return out


def overall_verdict(results: Sequence[ItemResult]) -> Verdict:
    """PASS when every test that was sent passed or is not supported; FAIL otherwise."""
    c = counts(results)
    if c[Verdict.FAIL] or c[Verdict.REJECTED]:
        return Verdict.FAIL
    if c[Verdict.STOPPED]:
        return Verdict.STOPPED
    return Verdict.PASS


def summary_text(results: Iterable[ItemResult]) -> str:
    c = counts(results)
    return ", ".join(f"{n} {v.value}" for v, n in c.items() if n) or "nothing run"


def commands_summary(results: Sequence[ItemResult]) -> dict[str, int]:
    """Per command (several tests can belong to one): worst verdict wins."""
    order = [Verdict.FAIL, Verdict.REJECTED, Verdict.STOPPED, Verdict.NOT_SUPPORTED, Verdict.PASS, Verdict.NOT_RUN]
    worst: dict[str, Verdict] = {}
    for r in results:
        cid = r.item.command.id
        if cid not in worst or order.index(r.verdict) < order.index(worst[cid]):
            worst[cid] = r.verdict
    return {v.value: sum(1 for w in worst.values() if w is v) for v in order}


CSV_COLUMNS = ("#", "command id", "name", "category", "access", "test", "verdict", "value", "detail",
               "TX", "RX", "time ms")


def csv_row(r: ItemResult) -> tuple[str, ...]:
    c = r.item.command
    return (str(r.item.index + 1), c.id, c.name, c.category, c.access_class, r.item.test, r.verdict.value,
            r.value, r.detail if r.item.runs else r.item.reason, " | ".join(r.tx), " | ".join(r.rx),
            "" if r.ms is None else f"{r.ms:g}")


@dataclass
class Report:
    results: list[ItemResult]
    device: str = ""
    started: _dt.datetime = field(default_factory=timeutil.now)
    finished: _dt.datetime | None = None
    end_text: str = ""
    options: Options = Options()

    def document(self) -> dict[str, Any]:
        sent = [r for r in self.results if r.item.runs]
        return {
            "kind": "BLE Command Function - All Command Test",
            "device": self.device,
            "started": self.started.isoformat(timespec="seconds"),
            "finished": self.finished.isoformat(timespec="seconds") if self.finished else None,
            "verdict": overall_verdict(sent).value,
            "end": self.end_text,
            "options": {"include_undefined": self.options.include_undefined,
                        "include_other_model": self.options.include_other_model,
                        "set_write_back": self.options.set_write_back},
            "tests": {v.value: n for v, n in counts(self.results).items()},
            "commands": commands_summary(self.results),
            "results": [dict(zip(CSV_COLUMNS, csv_row(r))) for r in self.results],
        }

    def save(self, csv_path: Path) -> Path:
        """Writes the CSV (a new file, or one reserved by naming.unique: appended to, never
        overwritten) and a JSON next to it (same name); returns the JSON path. Raises OSError."""
        csv_path = Path(csv_path)
        doc = self.document()
        with csv_path.open("a", newline="", encoding="utf-8-sig") as f:      # BOM: Excel reads it as UTF-8
            writer = csv.writer(f)
            writer.writerow(("All Command Test", doc["device"], doc["started"], doc["verdict"], doc["end"]))
            writer.writerow(CSV_COLUMNS)
            writer.writerows(csv_row(r) for r in self.results)
        json_path = csv_path.with_suffix(".json")
        with json_path.open("x", encoding="utf-8") as f:          # never overwrites an existing file
            f.write(json.dumps(doc, indent=2, ensure_ascii=False))
        return json_path
