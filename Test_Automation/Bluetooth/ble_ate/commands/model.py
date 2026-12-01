"""Command definitions: protocol constants and the user-editable record.

Frame layout (protocol): ``[header: 3 bytes][function: 1 byte][payload: N bytes]``,
e.g. ``10 AC 52 00``. Responses echo the header and function; only the bytes
after them are payload. A reply of ``FF FF FF FF`` is the device's error code.

The option tables below are the single source for the editor's choices; add a
new data type by adding it here and a codec entry in ``parser.DATA_TYPES``.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import asdict, dataclass, field, fields
from typing import Any

HEADER_BYTES = 3
PREFIX_BYTES = HEADER_BYTES + 1  # header + function
ERROR_REPLY = b"\xff\xff\xff\xff"


@dataclass(frozen=True)
class Function:
    label: str
    code: int
    writes: bool  # False = read (response is parsed), True = write (response is an ack)


# Sub-command byte (D3). "Low" variants address the calibration low register.
FUNCTIONS: dict[str, Function] = {
    "get": Function("Get", 0x00, writes=False),
    "set": Function("Set", 0x01, writes=True),
    "get_low": Function("Get Low", 0x10, writes=False),
    "set_low": Function("Set Low", 0x02, writes=True),
}
CARDINALITIES: dict[str, str] = {
    "read_only": "Read Only",
    "read_write": "Read & Write",
    "write_only": "Write Only (action)",
}
DATA_TYPES: dict[str, str] = {
    "string": "String",
    "boolean": "Boolean",
    "float": "Float",
    "decimal": "Decimal",
    "enum": "Enum (value → label)",
    "bitmask": "Bitmask (bit → label)",
}
# How a String payload is turned into text.
STRING_FORMATS: dict[str, str] = {
    "dotted": "Bytes as decimals, dot-joined (e.g. 35.39.4.4, 192.168.1.100)",
    "ascii": "ASCII / UTF-8 text",
    "hex": "Hex bytes (raw)",
    "rtc_time": "RTC time: D7=HH D6=MM D5=SS",
    "rtc_date": "RTC date: D7=YY D6=MM D5=DD",
}
BYTE_ORDERS: dict[str, str] = {
    "big": "Big-endian (MSB first)",
    "little": "Little-endian (LSB first)",
}

_HEX_ONLY = re.compile(r"[^0-9A-Fa-f]")


def function_by_code(code: int) -> tuple[str, Function] | None:
    return next(((key, f) for key, f in FUNCTIONS.items() if f.code == code), None)


def function_label(code: int) -> str:
    found = function_by_code(code)
    return found[1].label if found else f"0x{code:02X}"


def normalize_header(text: str) -> str:
    """'10 ac 52' / '0x10AC52' -> '10AC52' (validation is separate)."""
    return _HEX_ONLY.sub("", text.replace("0x", "").replace("0X", "")).upper()


def parse_labels(text: str) -> dict[str, str]:
    """'0 = Idle\\n0x02 = Charging' -> {'0': 'Idle', '2': 'Charging'}. Raises ValueError."""
    labels: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, label = line.partition("=")
        if not sep or not label.strip():
            raise ValueError(f"Line {number}: use 'value = label'.")
        try:
            value = int(key.strip(), 0)
        except ValueError:
            raise ValueError(f"Line {number}: {key.strip()!r} is not a number (use 5 or 0x05).") from None
        labels[str(value)] = label.strip()
    return labels


def format_labels(labels: dict[str, str]) -> str:
    return "\n".join(f"{key} = {label}" for key, label in sorted(labels.items(), key=lambda kv: int(kv[0])))


@dataclass
class CommandDefinition:
    name: str
    header: str  # 6 hex digits, normalized
    description: str = ""
    category: str = ""  # free-text group, e.g. "Energy Metering"
    function: str = "get"  # default operation; key of FUNCTIONS
    cardinality: str = "read_only"
    data_type: str = "string"
    # Parsing / encoding options. Each applies only to the data types that use it.
    string_format: str = "dotted"  # string
    byte_order: str = "big"  # float, decimal, enum, bitmask
    signed: bool = False  # decimal
    scale: float = 1.0  # decimal: value = raw integer * scale
    decimals: int = 3  # float, decimal (scaled): digits after the point
    unit: str = ""  # appended to the displayed value, e.g. "V"
    payload_length: int = 0  # expected payload bytes; 0 = any length
    labels: dict[str, str] = field(default_factory=dict)  # enum: value -> label; bitmask: bit -> label
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    # Keys from newer versions of the file, preserved on save.
    extra: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)

    @property
    def header_bytes(self) -> bytes:
        return bytes.fromhex(self.header)

    @property
    def readable(self) -> bool:
        return self.cardinality != "write_only"

    @property
    def writable(self) -> bool:
        return self.cardinality in ("read_write", "write_only")

    @property
    def read_function(self) -> str:
        """Function the Get button sends: the default when it is a read, else Get."""
        known = FUNCTIONS.get(self.function)
        return self.function if known and not known.writes else "get"

    @property
    def write_function(self) -> str:
        """Function the Set button sends: the default when it is a write, else Set."""
        known = FUNCTIONS.get(self.function)
        return self.function if known and known.writes else "set"

    def frame(self, function: str, payload: bytes = b"") -> bytes:
        return self.header_bytes + bytes([FUNCTIONS[function].code]) + payload

    def validate(self) -> list[str]:
        """Problems that would make the command unusable; empty when valid."""
        errors: list[str] = []
        if not self.name.strip():
            errors.append("Name is required.")
        if len(self.header) != HEADER_BYTES * 2 or _HEX_ONLY.search(self.header):
            errors.append(f"Header must be exactly {HEADER_BYTES} bytes of hex (e.g. 10AC52).")
        for value, options, label in (
            (self.function, FUNCTIONS, "function"),
            (self.cardinality, CARDINALITIES, "cardinality"),
            (self.data_type, DATA_TYPES, "data type"),
            (self.string_format, STRING_FORMATS, "string format"),
            (self.byte_order, BYTE_ORDERS, "byte order"),
        ):
            if value not in options:
                errors.append(f"Unknown {label}: {value!r}.")
        default = FUNCTIONS.get(self.function)
        if default is not None:
            if default.writes and not self.writable:
                errors.append(f"Default function {default.label} needs a writable cardinality.")
            if not default.writes and not self.readable:
                errors.append(f"Write Only commands need a write default function (Set), not {default.label}.")
        if self.payload_length < 0:
            errors.append("Payload length cannot be negative.")
        if self.data_type == "float" and self.payload_length not in (0, 4, 8):
            errors.append("Float payloads are 4 (32-bit) or 8 (64-bit) bytes.")
        if self.data_type in ("decimal", "enum", "bitmask") and self.payload_length > 8:
            errors.append("Integer payloads are at most 8 bytes.")
        if self.data_type in ("enum", "bitmask"):
            if not self.labels:
                errors.append("Add at least one label (value = label).")
            elif not all(k.lstrip("-").isdigit() for k in self.labels):
                errors.append("Label values must be numbers.")
            elif self.data_type == "bitmask" and any(not 0 <= int(k) <= 63 for k in self.labels):
                errors.append("Bitmask labels use bit numbers 0–63.")
        if self.scale == 0:
            errors.append("Scale cannot be 0.")
        if not 0 <= self.decimals <= 9:
            errors.append("Decimals must be between 0 and 9.")
        return errors

    # ---- serialization --------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        extra = data.pop("extra")
        return {**extra, **data}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CommandDefinition:
        known = {f.name for f in fields(cls)} - {"extra"}
        values = {k: v for k, v in data.items() if k in known}
        values["header"] = normalize_header(str(values.get("header", "")))
        values["name"] = str(values.get("name", ""))
        # Coerce hand-edited JSON (e.g. "4" for 4); fall back to defaults when unusable.
        for key, kind in (("payload_length", int), ("decimals", int), ("scale", float)):
            if key in values:
                try:
                    values[key] = kind(values[key])
                except (TypeError, ValueError):
                    del values[key]
        if "signed" in values:
            values["signed"] = bool(values["signed"])
        if "labels" in values:
            raw = values["labels"]
            values["labels"] = {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}
        command = cls(**values)
        command.extra = {k: v for k, v in data.items() if k not in known}
        return command
