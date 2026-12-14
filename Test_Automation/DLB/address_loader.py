"""Addressing.xlsx -> PacketDef / FieldDef, with a static fallback. See MD_Files/ADDRESSING.md."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

APP_DIR = Path(__file__).resolve().parent
DEFAULT_XLSX = APP_DIR / "Addressing.xlsx"
FRAME_HEADER = [0xAA, 0xBB, 0xCC]
STATIC_SOURCE = "static fallback"

_OFFSET = re.compile(r"^(\d+)(?:\s*[-–—]\s*(\d+))?$")
_TYPE_HINT = re.compile(r"\s*\([^)]*\)\s*$")


@dataclass
class FieldDef:
    name: str
    start: int
    end: int
    dtype: str = "uint8"
    scale: float = 1.0
    unit: str = ""
    description: str = ""

    def extract(self, raw: list) -> Optional[float]:
        if self.end >= len(raw):
            return None
        value = 0
        for byte in raw[self.start:self.end + 1]:
            value = (value << 8) | byte
        return value * self.scale

    def format_value(self, raw: list) -> str:
        if self.end >= len(raw):
            return ""
        if self.dtype == "bytes":
            return " ".join(f"{b:02X}" for b in raw[self.start:self.end + 1])
        value = self.extract(raw)
        text = f"{value:.1f}" if self.scale != 1.0 else str(int(value))
        return f"{text} {self.unit}" if self.unit else text


@dataclass
class PacketDef:
    name: str
    header: List[int] = field(default_factory=lambda: list(FRAME_HEADER))
    length: int = 25
    fields: List[FieldDef] = field(default_factory=list)

    def matches(self, raw: list) -> bool:
        return raw[:len(self.header)] == self.header

    def decode_all(self, raw: list) -> dict:
        return {f.name: f.format_value(raw) for f in self.fields}


def _static_def() -> PacketDef:
    rows = [
        ("Header", 0, 2, "bytes", 1.0, ""),
        ("Charger Address", 3, 3, "uint8", 1.0, ""),
        ("Charging Power", 4, 4, "uint8", 1.0, "kW"),
        ("Active Charger Count", 5, 5, "uint8", 1.0, ""),
        ("Max Grid Power", 6, 7, "uint16", 1.0, "kW"),
        ("Config Changed", 8, 8, "bool", 1.0, ""),
        ("Charging Status", 9, 9, "enum", 1.0, ""),
        ("Actual Charging Power", 10, 11, "uint16", 0.1, "kW"),
        ("Power Change Offset", 12, 12, "uint8", 1.0, "kW"),
        ("Safe Power Offset", 13, 13, "uint8", 1.0, "kW"),
        ("WLC Priority", 14, 14, "enum", 1.0, ""),
        ("WLC Priority Mode Changed", 15, 15, "bool", 1.0, ""),
        ("Comm Charger Count", 16, 16, "uint8", 1.0, ""),
        ("Final Previous Current", 17, 17, "uint8", 1.0, "A"),
        ("Network ID", 18, 18, "uint8", 1.0, ""),
        ("Active Priority Count", 19, 19, "uint8", 1.0, ""),
        ("Dynamic Grid Current", 20, 21, "uint16", 1.0, ""),
        ("Solar Flag", 22, 22, "uint8", 1.0, ""),
        ("Checksum", 23, 24, "uint16", 1.0, ""),
    ]
    return PacketDef("DLB Status Packet", fields=[FieldDef(*row) for row in rows])


def _parse_offset(value) -> Optional[tuple]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return (int(value), int(value)) if float(value).is_integer() else None
    match = _OFFSET.match(str(value).strip())
    if not match:
        return None
    start = int(match.group(1))
    end = int(match.group(2)) if match.group(2) else start
    return (start, end) if end >= start else None


def _infer_dtype(name: str) -> str:
    lower = name.lower()
    if "header" in lower:
        return "bytes"
    if "uint16" in lower or "uint32" in lower:
        return "uint16"
    if any(word in lower for word in ("bool", "flag", "state", "changed")):
        return "bool"
    return "enum" if "enum" in lower else "uint8"


def _infer_unit(name: str, description: str) -> str:
    lower = name.lower()
    if "kw" in lower or "power" in lower:
        return "kW"
    if "raw" in description.lower():  # a raw sensor reading has no unit until it is scaled
        return ""
    return "A" if "current" in lower or " a)" in lower else ""


def _parse_row(row) -> Optional[FieldDef]:
    cells = list(row) + [None, None, None]
    offset = _parse_offset(cells[0])
    original = str(cells[1]).strip() if cells[1] is not None else ""
    if not offset or not original:
        return None
    description = str(cells[2]).strip() if cells[2] is not None else original
    # "Measured draw ×10" describes the stored value, so it is divided by 10 to read it.
    scaled = any(mark in description for mark in ("×0.1", "÷10", "x0.1", "/10", "×10", "x10"))
    return FieldDef(
        name=_TYPE_HINT.sub("", original) or original,
        start=offset[0],
        end=offset[1],
        dtype=_infer_dtype(original),
        scale=0.1 if scaled else 1.0,
        unit=_infer_unit(original, description),
        description=description,
    )


class AddressLoader:
    def __init__(self, xlsx_path=None):
        self.path = Path(xlsx_path) if xlsx_path else DEFAULT_XLSX
        self.defs: List[PacketDef] = []
        self.source = STATIC_SOURCE
        self.error = ""
        self._load()

    @property
    def status(self) -> str:
        return f"{self.source}: {self.error}" if self.error else self.source

    def _load(self) -> None:
        try:
            self.defs = self._read_excel()
            if not self.defs:
                raise ValueError("no sheet has byte offset rows")
            self.source = f"Excel ({self.path.name})"
        except Exception as exc:  # noqa: BLE001 - any unreadable workbook means the fallback, as documented
            self.error = "" if isinstance(exc, FileNotFoundError) else str(exc)
            self.defs = [_static_def()]
            self.source = STATIC_SOURCE

    def _read_excel(self) -> List[PacketDef]:
        if not self.path.exists():
            raise FileNotFoundError(self.path)
        from openpyxl import load_workbook

        book = load_workbook(self.path, read_only=True, data_only=True)
        try:
            defs = []
            for sheet in book.worksheets:
                rows = sheet.iter_rows(max_col=3, values_only=True)
                fields = [f for f in map(_parse_row, rows) if f]
                if fields:
                    defs.append(PacketDef(sheet.title, length=max(f.end for f in fields) + 1, fields=fields))
            return defs
        finally:
            book.close()

    def find(self, raw: list) -> Optional[PacketDef]:
        return next((d for d in self.defs if d.matches(raw)), None)
