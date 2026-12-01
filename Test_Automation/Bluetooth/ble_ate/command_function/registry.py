"""The BLE Command Function registry (pure).

``registry/ble_commands.json`` is Appendix B of BLE_Command_Function_Implementation_Spec.md,
copied verbatim (231 records from EVAC_UART_BLE_Command_Set.xlsx). Everything the window
shows - categories, buttons, badges, sub-index choices - is generated from it. Nothing here
edits a record; ``Command.raw`` is the record exactly as loaded.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REGISTRY_FILE = Path(__file__).resolve().parent / "registry" / "ble_commands.json"
EXPECTED_RECORDS = 231
EXPECTED_CATEGORIES = 20
NOT_SPECIFIED = "Not specified in the command sheet"

ACCESS_CLASSES = ("RO", "RW", "WO", "WO_ACTION", "UNDEFINED")
UI_STATES = ("active", "echo_only", "hidden_other_model")
REQUIRED_KEYS = ("id", "code", "name", "category_id", "category", "access_class", "get", "set", "d3_raw",
                 "get_sub", "set_sub", "fields", "data_type", "set_input", "ui_state", "confirm_before_send")
FIELD_KEYS = ("D4", "D5", "D6", "D7")


class RegistryError(ValueError):
    """The registry file is missing, unreadable or fails validation."""


@dataclass(frozen=True)
class SubOption:
    """One D3 value a command can be sent with, and the sheet's label for it."""
    value: int
    label: str = ""

    @property
    def text(self) -> str:
        return f"0x{self.value:02X}" + (f"  {self.label}" if self.label else "")


@dataclass(frozen=True)
class Command:
    raw: dict[str, Any] = field(repr=False)
    id: str
    code: int
    name: str
    category_id: str
    category: str
    access_class: str
    get: bool
    set: bool
    ui_state: str
    confirm_before_send: bool
    set_input: str | None
    data_type: str | None
    get_options: tuple[SubOption, ...]
    set_options: tuple[SubOption, ...]

    @property
    def label(self) -> str:
        """Button text: ``<code> <name>``; codes shared by several rows use the registry id."""
        return f"{self.id} {self.name}"

    @property
    def fields(self) -> dict[str, str]:
        return dict(self.raw.get("fields") or {})

    @property
    def side_effect(self) -> str | None:
        return self.raw.get("side_effect")

    @property
    def echo_only(self) -> bool:
        return self.ui_state == "echo_only"

    @property
    def other_model(self) -> bool:
        return self.ui_state == "hidden_other_model"

    @property
    def undefined_access(self) -> bool:
        return self.access_class == "UNDEFINED"

    @property
    def is_action(self) -> bool:
        return self.access_class == "WO_ACTION" or self.set_input == "action"

    @property
    def get_capable(self) -> bool:
        """GET is offered: the sheet allows it, or access is undefined (GET with a warning)."""
        return (self.get or self.undefined_access) and bool(self.get_options)

    def text(self, key: str) -> str:
        """A registry field for display; null/empty values read "Not specified in the command sheet"."""
        value = self.raw.get(key)
        if value is None or value == "" or value == {}:
            return NOT_SPECIFIED
        if isinstance(value, dict):
            return "\n".join(f"{k}: {v}" for k, v in value.items())
        if isinstance(value, bool):
            return "Yes" if value else "No"
        return str(value)

    def search_text(self) -> str:
        return f"{self.id} {self.raw.get('code', '')} {self.name} {self.category}".lower()


@dataclass(frozen=True)
class Category:
    id: str
    title: str
    commands: tuple[Command, ...]


@dataclass(frozen=True)
class Registry:
    commands: tuple[Command, ...]
    categories: tuple[Category, ...]

    def by_id(self, command_id: str) -> Command:
        for command in self.commands:
            if command.id == command_id:
                return command
        raise KeyError(command_id)

    def by_code(self, code: int, sub: int | None = None) -> Command | None:
        """The record for a frame's D2 (and D3 for the shared codes 0x94, 0x95, 0xC9)."""
        rows = [c for c in self.commands if c.code == code]
        if len(rows) > 1 and sub is not None:
            for row in rows:
                if any(o.value == sub for o in row.get_options + row.set_options):
                    return row
        return rows[0] if rows else None


# ---- loading ----------------------------------------------------------------

def load(path: Path = REGISTRY_FILE) -> Registry:
    try:
        records = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RegistryError(f"Cannot read the command registry {path}: {exc}") from None
    return build(records)


def build(records: Any) -> Registry:
    """Validate the records and wrap them. Raises RegistryError listing every problem found."""
    if not isinstance(records, list):
        raise RegistryError("The command registry must be a JSON list of records.")
    problems: list[str] = []
    seen: set[str] = set()
    commands: list[Command] = []
    for index, record in enumerate(records):
        where = f"record {index + 1}"
        if not isinstance(record, dict):
            problems.append(f"{where} is not an object")
            continue
        missing = [k for k in REQUIRED_KEYS if k not in record]
        if missing:
            problems.append(f"{where} ({record.get('id', '?')}) lacks {', '.join(missing)}")
            continue
        rid = str(record["id"])
        if rid in seen:
            problems.append(f"id {rid} appears more than once")
        seen.add(rid)
        try:
            code = int(str(record["code"]), 16)
        except ValueError:
            problems.append(f"{rid}: code {record['code']!r} is not hex")
            continue
        if record["access_class"] not in ACCESS_CLASSES:
            problems.append(f"{rid}: unknown access_class {record['access_class']!r}")
        if record["ui_state"] not in UI_STATES:
            problems.append(f"{rid}: unknown ui_state {record['ui_state']!r}")
        gets, sets = sub_options(record)
        commands.append(Command(
            raw=record, id=rid, code=code, name=str(record["name"]), category_id=str(record["category_id"]),
            category=str(record["category"]), access_class=str(record["access_class"]), get=bool(record["get"]),
            set=bool(record["set"]), ui_state=str(record["ui_state"]),
            confirm_before_send=bool(record["confirm_before_send"]), set_input=record.get("set_input"),
            data_type=record.get("data_type"), get_options=gets, set_options=sets))
    if len(records) != EXPECTED_RECORDS:
        problems.append(f"{len(records)} records, expected {EXPECTED_RECORDS}")

    # Categories in category_id order (G01..G20), titles from the records.
    titles: dict[str, str] = {}
    for command in commands:
        if titles.setdefault(command.category_id, command.category) != command.category:
            problems.append(f"{command.id}: category {command.category_id} has two titles")
    categories = tuple(Category(cid, titles[cid], tuple(c for c in commands if c.category_id == cid))
                       for cid in sorted(titles))
    if len(categories) != EXPECTED_CATEGORIES:
        problems.append(f"{len(categories)} categories, expected {EXPECTED_CATEGORIES}")
    if problems:
        raise RegistryError("Command registry is invalid: " + "; ".join(problems) + ".")
    return Registry(tuple(commands), categories)


# ---- D3 sub-index parsing ---------------------------------------------------

_HEX = r"0[xX][0-9A-Fa-f]{1,2}"
_OPTION = re.compile(rf"({_HEX})\s*(?:\(([^)]*)\))?")
_CALL = re.compile(r"\b(GET|SET)(?:_(\w+))?\s*\(([^)]*)\)", re.IGNORECASE)
_RANGE = re.compile(rf"^({_HEX})\s*(?:-|to)\s*({_HEX})\s*(.*)$", re.IGNORECASE)
_PAIR = re.compile(rf"^({_HEX})\s*/\s*({_HEX})\s*(.*)$")
_SINGLE = re.compile(rf"^({_HEX})\s*(?:=|--)?\s*(.*)$")


def _hex(token: str) -> int:
    """'0x10', '0X10' or a bare '10' (the sheet writes GET(0x00,10,20,30)) -> int."""
    token = token.strip()
    return int(token[2:] if token.lower().startswith("0x") else token, 16)


def _from_sub_text(text: str | None) -> list[SubOption]:
    """``get_sub`` / ``set_sub``: '0x00', or '0x00 (High) / 0x10 (Low)'."""
    if not text:
        return []
    return [SubOption(_hex(v), (label or "").strip()) for v, label in _OPTION.findall(text)]


def _role(label: str) -> str:
    words = label.lower()
    has_get, has_set = re.search(r"\bget\b", words) is not None, re.search(r"\bset\b", words) is not None
    if has_get and has_set:
        return "pair"
    return "get" if has_get else "set" if has_set else ""


def _clean(label: str) -> str:
    label = re.sub(r"\b(GET/SET|GET|SET|to get|to set)\b", "", label, flags=re.IGNORECASE)
    label = re.sub(r"\s{2,}", " ", label).strip(" -=,")
    if label.startswith("(") and label.endswith(")") and label.count("(") == 1:
        label = label[1:-1].strip()
    return label


def parse_d3(d3_raw: str | None) -> tuple[list[SubOption], list[SubOption], list[SubOption]]:
    """The sheet's D3 text -> (GET options, SET options, options whose role the text doesn't say)."""
    gets: list[SubOption] = []
    sets: list[SubOption] = []
    other: list[SubOption] = []
    text = (d3_raw or "").strip()
    if not text:
        return gets, sets, other
    for kind, suffix, items in _CALL.findall(text):       # GET(0x00,10,20) / Get_Low(0x10) / Get(0x00: EM1, ...)
        target = gets if kind.upper() == "GET" else sets
        for item in items.split(","):
            if m := re.fullmatch(r"\s*((?:0[xX])?[0-9A-Fa-f]{1,2})\s*(?::\s*(.*?))?\s*", item):
                target.append(SubOption(_hex(m.group(1)), m.group(2) or suffix or ""))
    if gets or sets:
        return gets, sets, other
    for line in text.splitlines():
        for piece in re.split(r",\s*|\s+/\s+(?=0[xX])", line.strip()):
            piece = piece.strip()
            if not piece:
                continue
            if m := _RANGE.match(piece):
                lo, hi, label = _hex(m.group(1)), _hex(m.group(2)), m.group(3)
                target = {"get": gets, "set": sets}.get(_role(label), other)
                name = _clean(label)
                target.extend(SubOption(v, re.sub(r"\bN$", str(v - lo + 1), name) if re.search(r"\bN$", name)
                                        else f"{name} {v - lo + 1}".strip()) for v in range(lo, hi + 1))
            elif m := _PAIR.match(piece):
                first, second, label = _hex(m.group(1)), _hex(m.group(2)), m.group(3)
                gets.append(SubOption(first, _clean(label)))
                sets.append(SubOption(second, _clean(label)))
            elif m := _SINGLE.match(piece):
                value, label = _hex(m.group(1)), m.group(2)
                target = {"get": gets, "set": sets, "pair": other}.get(_role(label), other)
                target.append(SubOption(value, _clean(label)))
    return gets, sets, other


def sub_options(record: dict[str, Any]) -> tuple[tuple[SubOption, ...], tuple[SubOption, ...]]:
    """GET and SET D3 choices: ``get_sub``/``set_sub`` when given, else parsed from ``d3_raw``.

    Values whose role the sheet doesn't state go to GET for read-only rows and to SET (the
    selector of an action) for rows that can be set; a row that does both gets them on both."""
    parsed_get, parsed_set, other = parse_d3(record.get("d3_raw"))
    gets = _from_sub_text(record.get("get_sub")) or parsed_get
    sets = _from_sub_text(record.get("set_sub")) or parsed_set
    can_get = bool(record.get("get")) or record.get("access_class") == "UNDEFINED"
    if other and not gets and can_get:
        gets = list(other)
    if other and not sets and record.get("set"):
        sets = list(other)
    if record.get("access_class") == "WO_ACTION" or (not record.get("get") and record.get("set")):
        gets = [] if not record.get("get") else gets
    return tuple(_unique(gets)), tuple(_unique(sets))


def _unique(options: list[SubOption]) -> list[SubOption]:
    seen: set[int] = set()
    out: list[SubOption] = []
    for option in options:
        if option.value not in seen:
            seen.add(option.value)
            out.append(option)
    return out
