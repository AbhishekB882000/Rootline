"""Builds the field map at startup: RMS_Packet.xlsx, then the code on top of it."""

from __future__ import annotations

import copy
import logging
import re
from pathlib import Path

from decoder.field_map import FIELD_MAP

LOGGER = logging.getLogger("rms")

# Sheet name -> (key column, name column, unit column), as 08-business-logic.md lists.
_SHEETS = {
    "Status(Param)": (10, 3, 11),
    "System_info": (14, 4, 15),
    "Settings": (14, 6, 15),
}
_KEY = re.compile(r"^\d+\.\d+(\.\d+)*$")


def _text(row: tuple, column: int) -> str:
    if column >= len(row) or row[column] is None:
        return ""
    return str(row[column]).strip()


def _read_sheet(sheet, columns: tuple[int, int, int]) -> dict:
    rows = list(sheet.iter_rows(values_only=True))
    # The docs don't say whether their column numbers start at 0 or 1. The right reading
    # is the one where the key column is full of keys.
    best: dict = {}
    for base in (0, 1):
        key_col, name_col, unit_col = (column - base for column in columns)
        found = {}
        for row in rows:
            key = _text(row, key_col)
            if _KEY.match(key):
                found[key] = {
                    "name": _text(row, name_col) or key,
                    "unit": _text(row, unit_col),
                    "dtype": "auto",
                    "enum": None,
                    "min": None,
                    "max": None,
                    "confidence": "excel",
                }
        if len(found) > len(best):
            best = found
    return best


def load_excel(path: Path) -> dict:
    """The fields in a workbook. A damaged workbook is logged and gives none."""
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except Exception:
        LOGGER.exception("Could not read %s", path)
        return {}
    fields: dict = {}
    try:
        for sheet_name, columns in _SHEETS.items():
            if sheet_name in workbook.sheetnames:
                fields.update(_read_sheet(workbook[sheet_name], columns))
    finally:
        workbook.close()
    return fields


def build_field_map(root: Path) -> tuple[dict, Path | None]:
    """Protocol entries override Excel ones. Returns the map and the workbook used."""
    fields: dict = {}
    source = None
    for candidate in (root / "RMS_Packet.xlsx", root.parent / "RMS_Packet.xlsx"):
        if candidate.is_file():
            fields = load_excel(candidate)
            source = candidate
            break
    fields.update(copy.deepcopy(FIELD_MAP))
    return fields, source
