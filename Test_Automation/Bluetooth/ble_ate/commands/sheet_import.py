"""Import command definitions from the Charger Technical Sheet (.xlsx).

What comes from the sheet:
- "Command Master": CMD -> header 10 AC <CMD>, names, category, access (RO/RW/WO),
  GET/SET examples (a missing example overrides the access column).
- "State Codes" / "Alarm Bit Map": labels for Charger State (0x67) and Alarms (0x39).
- "CAN & Baudrate Config": the 10 D0 / 10 D1 commands.

Data types are NOT taken from the "Value Type" column: it is filled down
(e.g. "0-Delete All S" repeats for ~40 unrelated rows, and float voltages say
"10"). A type is set only where the Worked Examples / Data Types sheets or a
confirmed device reply define it (``_RULES``); every other command imports as
raw hex and says so in its description, so nothing is guessed silently.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .model import CommandDefinition

HEADER_PREFIX = "10AC"
_CMD = re.compile(r"^0x([0-9A-Fa-f]{2})$")

_FLOAT: dict[str, Any] = {"data_type": "float", "byte_order": "big", "decimals": 3, "payload_length": 4}
_INT: dict[str, Any] = {"data_type": "decimal", "byte_order": "big", "payload_length": 4}
_DOTTED: dict[str, Any] = {"data_type": "string", "string_format": "dotted", "payload_length": 4}
_FLAG: dict[str, Any] = {"data_type": "boolean", "payload_length": 4}


def _enum(labels: dict[int, str]) -> dict[str, Any]:
    return {"data_type": "enum", "byte_order": "big", "payload_length": 4,
            "labels": {str(k): v for k, v in labels.items()}}


# CMD -> (definition fields, where the type comes from)
_RULES: dict[int, tuple[dict[str, Any], str]] = {
    0x01: ({**_FLOAT, "unit": "kWh"}, "Worked Examples: reply = float kWh"),
    0x0A: ({**_FLOAT, "unit": "V"}, "Worked Examples: reply = float volts; confirmed on DUT (43 63 72 F2 = 227.449 V)"),
    0x10: ({**_FLOAT, "unit": "V"}, "Worked Examples: SET 260.0 V = 43 82 00 00"),
    0x11: ({**_FLOAT, "unit": "V"}, "Worked Examples: SET 180.0 V = 43 34 00 00"),
    0x17: ({**_FLOAT, "unit": "%"}, "Worked Examples: SET 110% = 42 DC 00 00"),
    0x4F: ({**_FLOAT, "unit": "A"}, "Worked Examples: SET 32.0 A = 42 00 00 00"),
    0x86: ({**_FLOAT, "unit": "A"}, "Worked Examples: SET 24.0 A = 41 C0 00 00"),
    0x91: ({**_INT, "unit": "°C"}, "Worked Examples: SET 85 = 00 00 00 55"),
    0x32: (dict(_INT), "Worked Examples: SET 1234 = 00 00 04 D2"),
    0x78: ({**_INT, "signed": True, "unit": "min"}, "Worked Examples: +5:30 = 330 min = 00 00 01 4A"),
    0x3E: ({**_INT, "scale": 0.1, "decimals": 1, "unit": "%"}, "Control Pilot PWM: 505 = 50.5 %"),
    0x52: ({"data_type": "string", "string_format": "dotted"}, "Confirmed on DUT: 23 27 04 04 = 35.39.4.4"),
    0x64: (dict(_DOTTED), "WiFi EEPROM Params: server IP is 4 bytes (255.255.255.255)"),
    0xC4: (dict(_DOTTED), "Worked Examples: 192.168.1.100 = C0 A8 01 64"),
    0xC5: (dict(_DOTTED), "Worked Examples: 255.255.255.0 = FF FF FF 00"),
    0xC6: (dict(_DOTTED), "Worked Examples: 192.168.1.1 = C0 A8 01 01"),
    0xC7: (dict(_DOTTED), "Worked Examples: 8.8.8.8 = 08 08 08 08"),
    0xC8: (dict(_DOTTED), "Data Types: IP address = 4 octets"),
    0x3F: ({"data_type": "string", "string_format": "rtc_time", "payload_length": 4},
           "Worked Examples / Data Types: D7=HH D6=MM D5=SS"),
    0x40: ({"data_type": "string", "string_format": "rtc_date", "payload_length": 4},
           "Worked Examples / Data Types: D7=YY D6=MM D5=DD. Months are 1-based (01 = Jan, as in the "
           "Alarm Log sheet); note the sheet's own example encodes 2025-06-15 with MM = 05. Verify on the DUT"),
    0x6E: (dict(_FLAG), "Worked Examples: 1 = on, 0 = off"),
    0x56: (_enum({1: "1-Phase", 3: "3-Phase"}), "Worked Examples: 1 = 1-Ph, 3 = 3-Ph"),
    0x85: (_enum({1: "Red", 2: "Green", 3: "Blue"}), "Worked Examples: 1 = R, 2 = G, 3 = B"),
    0x77: (_enum({0: "Available", 1: "Unavailable"}), "Worked Examples: 1 = Unavailable, 0 = Available"),
    0x3A: (_enum({0x00: "Stop", 0x10: "Start"}), "Worked Examples: D7 0x10 = Start, 0x00 = Stop"),
    0x53: (_enum({1: "Thresholds", 2: "Factory", 3: "Full", 4: "Firmware"}),
           "Worked Examples: D7 1 = Thresh, 2 = Factory, 3 = Full, 4 = FW (reboots)"),
    0x88: (_enum({4: "Firmware update", 8: "Diagnostic"}), "Worked Examples: D7 04 = firmware, 08 = diagnostic"),
    0x41: (_enum({1: "Enter BLE OTA"}), "Worked Examples: 01 enters BLE firmware update"),
}
# Same measurement family as the confirmed float voltage (0x0A); the Modbus map
# also lists these as floats. Marked as inferred in the description.
_INFERRED_FLOAT: dict[int, str] = {
    0x0B: "V", 0x0C: "V", 0x0D: "V", 0x0E: "V", 0x0F: "V", 0x42: "V", 0x43: "V",
    0x14: "A", 0x15: "A", 0xA7: "A", 0xA8: "A", 0xA9: "A", 0xAA: "A", 0x16: "",
}
# Commands whose payload is not a single value: keep raw, explain how to use them.
_RAW_NOTES: dict[int, str] = {
    0x3B: "SET payload: D4 = 01 triggers a warm reboot (10 AC 3B 01 01 00 00 00).",
    0x3C: "SET payload: D4 = 01 Start / 10 Stop, D6–D7 = BLE password (e.g. 01 00 04 D2).",
    0x68: "Needs D4–D5 = offset, D6–D7 = count: send manually, e.g. 10 AC 68 00 00 01 00 05. "
          "Replies use the 26-byte session-log packet (Session Log Decode sheet); shown raw.",
    0x70: "Needs D4–D5 = offset, D6–D7 = count: send manually, e.g. 10 AC 70 00 00 01 00 05. "
          "Replies use the 16-byte alarm-log packet (Alarm Log Decode sheet); shown raw.",
    0x92: "Reply layout: Max Value Log Decode sheet (timestamp + float peak); shown raw.",
    0x93: "Reply layout: Max Value Log Decode sheet (timestamp + float peak); shown raw.",
}
_UNTYPED = "Data type not specified in the sheet; showing raw hex. Set the type once confirmed."


@dataclass
class ImportResult:
    commands: list[CommandDefinition]
    notes: list[str] = field(default_factory=list)


def _cell(value: object) -> str:
    return "" if value is None else str(value).strip()


def _rows(workbook: Any, title: str) -> list[list[str]]:
    if title not in workbook.sheetnames:
        return []
    return [[_cell(v) for v in row] for row in workbook[title].iter_rows(values_only=True)]


def _cardinality(access: str, get_example: str, set_example: str) -> tuple[str, str]:
    has_get = bool(get_example) and get_example != "—"
    has_set = bool(set_example) and set_example != "—"
    mapped = {"RO": "read_only", "RW": "read_write", "WO": "write_only"}.get(access.upper(), "read_only")
    if mapped == "read_write" and not has_set:
        return "read_only", "Sheet lists RW but gives no SET example; imported as Read Only."
    if mapped == "read_write" and not has_get:
        return "write_only", "Sheet lists RW but gives no GET example; imported as Write Only."
    return mapped, ""


def _master(rows: list[list[str]], notes: list[str]) -> list[CommandDefinition]:
    start = next((i for i, row in enumerate(rows) if row and row[0] == "CMD"), None)
    if start is None:
        notes.append("Command Master: header row (CMD …) not found.")
        return []
    columns = {name: i for i, name in enumerate(rows[start])}

    def col(row: list[str], name: str) -> str:
        index = columns.get(name)
        return row[index] if index is not None and index < len(row) else ""

    commands: list[CommandDefinition] = []
    for row in rows[start + 1:]:
        match = _CMD.match(row[0] if row else "")
        if not match:
            continue
        code = int(match.group(1), 16)
        fw_name = col(row, "Command Name")
        standard = col(row, "Standard Name (Industry)") or fw_name or f"Command 0x{code:02X}"
        get_ex, set_ex = col(row, "GET Example (Hex)"), col(row, "SET Example (Hex)")
        cardinality, access_note = _cardinality(col(row, "Access"), get_ex, set_ex)

        fields: dict[str, Any]
        if code in _RULES:
            fields, source = dict(_RULES[code][0]), f"Type: {_RULES[code][1]}."
        elif code in _INFERRED_FLOAT:
            fields = {**_FLOAT, "unit": _INFERRED_FLOAT[code]}
            source = "Type: float, inferred from the same family as 0x0A (Modbus map: float). Verify on the DUT."
        else:
            fields = {"data_type": "string", "string_format": "hex"}
            source = _RAW_NOTES.get(code, _UNTYPED)

        lines = [f"Firmware name: {fw_name}." if fw_name else "",
                 f"GET {get_ex}" if get_ex and get_ex != "—" else "",
                 f"SET {set_ex}" if set_ex and set_ex != "—" else "",
                 access_note, source, col(row, "Notes")]
        commands.append(CommandDefinition(
            name=standard,
            header=f"{HEADER_PREFIX}{code:02X}",
            description=" ".join(line for line in lines if line),
            category=col(row, "Category"),
            cardinality=cardinality,
            function="set" if cardinality == "write_only" else "get",
            **fields,
        ))
    return commands


def _state_labels(rows: list[list[str]]) -> dict[str, str]:
    labels: dict[str, str] = {}
    for row in rows:
        if row and _CMD.match(row[0]) and len(row) > 1 and row[1]:
            labels[str(int(row[0], 16))] = row[1]
    return labels


def _alarm_labels(rows: list[list[str]]) -> tuple[dict[str, str], dict[str, str]]:
    first: dict[str, str] = {}
    last: dict[str, str] = {}
    for row in rows:
        if len(row) >= 4 and row[0].isdigit() and row[2]:
            (first if row[3].startswith("First") else last)[row[0]] = row[2]
    return first, last


def _alarm_and_state(commands: list[CommandDefinition], workbook: Any, notes: list[str]) -> None:
    by_header = {c.header: c for c in commands}
    state = by_header.get(f"{HEADER_PREFIX}67")
    labels = _state_labels(_rows(workbook, "State Codes"))
    if state and labels:
        state.data_type, state.labels, state.payload_length, state.byte_order = "enum", labels, 4, "big"
        state.description = state.description.replace(_UNTYPED, "").strip() + (
            " Type: enum from the State Codes sheet (value in D7). The sheet notes the "
            "numbering can vary by firmware build; verify against GUN_STATES.")

    alarms = by_header.get(f"{HEADER_PREFIX}39")
    first, last = _alarm_labels(_rows(workbook, "Alarm Bit Map"))
    if alarms and first and last:
        alarms.name += " (first 32 bits)"
        alarms.data_type, alarms.labels, alarms.payload_length, alarms.byte_order = "bitmask", first, 4, "big"
        alarms.description = alarms.description.replace(_UNTYPED, "").strip() + \
            " Type: bitmask from the Alarm Bit Map sheet (sub 0x00 = first 32 bits)."
        commands.insert(commands.index(alarms) + 1, CommandDefinition(
            name=alarms.name.replace("(first 32 bits)", "(last 32 bits)"),
            header=alarms.header,
            description="Read with sub 0x10 (Get Low). Type: bitmask from the Alarm Bit Map sheet (last 32 bits).",
            category=alarms.category,
            function="get_low",
            cardinality="read_only",
            data_type="bitmask",
            payload_length=4,
            labels=last,
        ))
    elif alarms:
        notes.append("Alarm Bit Map sheet not found; Alarms imported as raw hex.")


def _can(workbook: Any) -> list[CommandDefinition]:
    if "CAN & Baudrate Config" not in workbook.sheetnames:
        return []
    source = "From the CAN & Baudrate Config sheet."
    return [
        CommandDefinition(name="CAN0 Bitrate", header="10D000", category="CAN",
                          description=f"Bitrate as 4-byte hex, e.g. 250000 bps = 00 03 D0 90. {source}",
                          cardinality="read_write", unit="bps", **_INT),
        CommandDefinition(name="CAN1 Bitrate", header="10D001", category="CAN",
                          description=f"Bitrate as 4-byte hex, e.g. 125000 bps = 00 01 E8 48. {source}",
                          cardinality="read_write", unit="bps", **_INT),
        CommandDefinition(name="GBT / Rectifier Mode", header="10D100", category="CAN",
                          description=f"D7: 0x00 = Rectifier, 0x01 = GBT. {source}",
                          cardinality="read_write", **_enum({0: "Rectifier", 1: "GBT"})),
    ]


def import_sheet(path: Path) -> ImportResult:
    """Read the workbook. Raises ImportError (openpyxl missing) or OSError/ValueError."""
    import openpyxl  # optional dependency: only needed for importing

    workbook = openpyxl.load_workbook(path, read_only=False, data_only=True)
    notes: list[str] = []
    commands = _master(_rows(workbook, "Command Master"), notes)
    _alarm_and_state(commands, workbook, notes)
    commands += _can(workbook)
    for command in commands:
        problems = command.validate()
        if problems:
            notes.append(f"{command.name}: {problems[0]}")
    return ImportResult(commands, notes)


def command_key(command: CommandDefinition) -> tuple[str, str]:
    return command.header, command.read_function if command.readable else command.write_function


def merge(existing: list[CommandDefinition],
          imported: list[CommandDefinition]) -> tuple[list[CommandDefinition], int, int]:
    """Add imported commands whose header + function are new; existing ones are kept as-is."""
    known = {command_key(c) for c in existing}
    added = [c for c in imported if command_key(c) not in known]
    return existing + added, len(added), len(imported) - len(added)
