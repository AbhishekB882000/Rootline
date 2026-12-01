# Address Loader & Packet Definitions

## Overview

`address_loader.py` provides a unified source of truth for packet field structure. It reads `Addressing.xlsx` and builds `PacketDef` + `FieldDef` objects, which are used by `PacketDecoder` to provide named field extraction and enhanced decode output.

---

## Class Hierarchy

```
AddressLoader
  └── defs: List[PacketDef]
        └── fields: List[FieldDef]
```

### `FieldDef`

Describes a single field within a packet frame.

| Attribute | Type | Description |
|---|---|---|
| `name` | str | Human-readable field name |
| `start` | int | Start byte offset (0-indexed) |
| `end` | int | End byte offset (inclusive) |
| `dtype` | str | `"uint8"`, `"uint16"`, `"bool"`, `"enum"`, `"float"` |
| `scale` | float | Multiply raw value by this (e.g. `0.1` for `÷10`) |
| `unit` | str | Display unit (e.g. `"kW"`, `"A"`, `""`) |
| `description` | str | Raw description from Excel |

**`extract(raw: list) -> Optional[float]`** — extracts and scales the field value from a 25-byte raw list.

**`format_value(raw: list) -> str`** — returns a display string like `"25.0 kW"`.

---

### `PacketDef`

Describes a complete packet type.

| Attribute | Type | Description |
|---|---|---|
| `name` | str | Packet name (from Excel sheet name) |
| `header` | List[int] | Expected leading bytes (`[0xAA, 0xBB, 0xCC]`) |
| `length` | int | Total frame length (25) |
| `fields` | List[FieldDef] | All field definitions |

**`matches(raw: list) -> bool`** — returns `True` if the frame starts with `header`.

**`decode_all(raw: list) -> dict`** — returns `{field_name: formatted_value}` for all fields.

---

### `AddressLoader`

```python
loader = AddressLoader()           # uses Addressing.xlsx in project root
loader = AddressLoader(xlsx_path)  # explicit path

loader.find(raw)     # -> PacketDef or None
loader.source        # "Excel (Addressing.xlsx)" or "static fallback"
loader.status        # source + any error message
```

---

## Excel Format (`Addressing.xlsx`)

Each worksheet becomes one `PacketDef` (named after the sheet).

Expected column layout (no required header row):

| Column A | Column B | Column C |
|---|---|---|
| Byte offset | Field name (with optional type hint) | Description / notes |

**Offset formats supported:** `3`, `6-7`, `10–11`, `6–7` (em-dash), `0–2`

**Type hints in field name are stripped:** `Charging Power (uint8)` → `"Charging Power"`

**Dtype inferred from name:**
- Contains `uint16` or `uint32` → `"uint16"`
- Contains `bool`, `flag`, `state`, `changed` → `"bool"`
- Contains `enum` → `"enum"`
- Otherwise → `"uint8"`

**Scale inferred from description:**
- Contains `×0.1`, `÷10`, or `÷10` → `0.1`
- Otherwise → `1.0`

**Unit inferred from name:**
- Contains `kw` or `power` → `"kW"`
- Contains `current` or ` a)` → `"A"`

---

## Static Fallback

If `openpyxl` is not installed or the file cannot be parsed, the loader falls back to a hard-coded definition that exactly mirrors `decode_packet()`:

| Byte | Field Name | Type | Scale | Unit |
|---|---|---|---|---|
| 0–2 | Header | bytes | 1.0 | — |
| 3 | Charger Address | uint8 | 1.0 | — |
| 4 | Charging Power | uint8 | 1.0 | kW |
| 5 | Active Charger Count | uint8 | 1.0 | — |
| 6–7 | Max Grid Power | uint16 | 1.0 | kW |
| 8 | Config Changed | bool | 1.0 | — |
| 9 | Charging Status | enum | 1.0 | — |
| 10–11 | Actual Charging Power | uint16 | 0.1 | kW |
| 12 | Power Change Offset | uint8 | 1.0 | kW |
| 13 | Safe Power Offset | uint8 | 1.0 | kW |
| 14 | WLC Priority | enum | 1.0 | — |
| 15 | WLC Priority Mode Changed | bool | 1.0 | — |
| 16 | Comm Charger Count | uint8 | 1.0 | — |
| 17 | Final Previous Current | uint8 | 1.0 | A |
| 18 | Network ID | uint8 | 1.0 | — |
| 19 | Active Priority Count | uint8 | 1.0 | — |
| 20–21 | Dynamic Grid Current | uint16 | 1.0 | — |
| 22 | Solar Flag | uint8 | 1.0 | — |
| 23–24 | Checksum | uint16 | 1.0 | — |
