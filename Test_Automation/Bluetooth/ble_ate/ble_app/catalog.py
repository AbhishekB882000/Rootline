"""The Engineer BLE catalogue: CSV rows -> screens of fields with a GET frame, a SET plan and a decoder.

The CSV (ENGINEER_BLE_COMMANDS.md section 4) is the source. A row's decoder and SET kind are
derived from its opcode, category and ``set_command_pattern``; the derivations that the CSV
does not spell out are listed in ``DECODERS`` / ``_set_kind`` with the reason.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

CATALOG_FILE = Path(__file__).resolve().parent / "data" / "engineer_ble_commands.csv"

#: Category id -> (screen title, Engineer app source view). Order = the md's section 4 table.
SCREENS: dict[str, tuple[str, str]] = {
    "live_parameters": ("Live Parameters", "EngineerLiveParamView"),
    "system_settings": ("System Settings", "EngineerSystemSettingView"),
    "other_settings": ("Other Settings", "OtherSettingView"),
    "lan_config": ("LAN Config", "EngineerLanConfigView"),
    "temperature_config": ("Temperature Config", "EngineerTemperatureConfigView"),
    "wifi_config": ("Wi-Fi Config", "EngineerWiFiConfigView"),
    "wifi_scan": ("Wi-Fi Scan", "EngineerWifiScanView"),
    "ocpp_server": ("OCPP Server", "EngineerOcppConfigView"),
    "ocpp_auth": ("OCPP Auth", "EngineerOcppAuthView"),
    "rms_config": ("RMS Config", "EngineerRmsConfigView"),
    "alarm_settings": ("Alarm Settings", "EngineerAlarmsSettingViewNew"),
    "alarm_logs": ("Alarm Logs", "EngineerAlarmsLogsView"),
    "rfid_settings": ("RFID Settings", "EngineerRfidSettingView"),
    "appointment": ("Appointment", "EnginnerAppoinmentSetting"),
    "home_control": ("Home Control", "EngineerHomeView"),
    "identity": ("Identity", "EngineerHomeView"),
    "session_logs": ("Session Logs", "EngineerSessionLogsView"),
    "fota_ota": ("FOTA / OTA", "BluetoothServices"),
    "advanced_parameters": ("Advanced Parameters", "engineer_advanced_param_ble_bridge"),
}

#: Opcode -> decoder name (decode.py). Rows not listed fall back by category (see ``_decoder``).
#: The md (Engineer app) says floats are little-endian and names several decoders without
#: defining them. The firmware does not match the md: these come from the UART/BLE command sheet
#: (ble_ate/command_function/registry) and the EVAC bench-verified items (EVAC Testing/config/
#: ble_items.json): floats are IEEE-754 BIG-endian (D4 = MSB), energy is uint32 x 10 Wh, ...
DECODERS: dict[int, str] = {
    0x54: "float:V", 0x67: "charger_state", 0x0A: "float:V", 0x0B: "float:V", 0x0C: "float:V",
    0x14: "float:A", 0xA7: "float:A", 0xA9: "float:A", 0x86: "float:A", 0x4F: "float:A",
    0x43: "float:V", 0x46: "float:V", 0x16: "float:mA", 0x1A: "float:V", 0x1B: "float:V",
    0x84: "float:VA",
    0x59: "duration", 0x6A: "duration", 0x35: "energy_10wh", 0x65: "energy_10wh", 0x4E: "energy_10wh",
    0x47: "uint8:°C", 0x97: "uint8:°C",
    0x39: "alarms", 0x52: "version", 0xAE: "version", 0x75: "version",
    0x73: "ocpp_status", 0x5D: "charger_mode", 0x56: "phase_layout",
    0x3F: "time", 0x40: "date", 0x6D: "date", 0x6C: "time",
    0x96: "float:°C", 0x95: "float:", 0xE3: "float:°C", 0xE4: "float:°C", 0x94: "uint32:ms", 0x91: "float:°C",
    0xC3: "ip_mode", 0xC4: "ipv4", 0xC5: "ipv4", 0xC6: "ipv4", 0xC7: "ipv4", 0xC8: "ipv4",
    0x63: "ascii", 0x61: "ascii", 0x64: "ascii", 0x60: "ascii", 0x62: "ascii",
    0x5E: "uint32:",                    # OCPP port: a number (EVAC verified), not ASCII as the CSV says
    0xD6: "basic_auth",
    0xD9: "ascii", 0xDA: "ascii", 0xDB: "ascii", 0xDC: "ascii", 0xDD: "ascii", 0xE1: "ascii",
    0xDE: "port", 0xDF: "online", 0xE0: "on_off",
    0x50: "mask", 0x34: "bits", 0x71: "on_off", 0x81: "uint8:", 0x6F: "log_count", 0xC2: "uint8:s",
    0x04: "int32:", 0x06: "int32:", 0x08: "int32:", 0x12: "int32:",   # calibration gains (EVAC verified)
    0x3E: "duty", 0x17: "float:%", 0x98: "uint8:",
    0x4A: "ascii", 0x4C: "ascii", 0x4B: "ascii", 0x4D: "ascii", 0xE5: "ascii", 0xE6: "ascii",
    0x70: "stream", 0x68: "stream", 0xE2: "wifi_scan",
    0x1E: "rfid", 0x1F: "rfid", 0x20: "rfid", 0x21: "rfid", 0x22: "rfid", 0x23: "rfid", 0x24: "rfid",
    0x25: "rfid", 0x26: "rfid", 0x27: "rfid",
    0x58: "uint32:min", 0x6E: "on_off", 0x32: "uint32:",
}

#: Bank strings: four GETs (sub 00/10/20/30) joined (md section 3, "serial banks").
BANK_CODES = frozenset((0x4A, 0x4B, 0x4C, 0x4D, 0xE5, 0xE6))
#: Multi-packet strings (md section 8): one GET, the replies' payloads joined.
MULTI_PACKET_CODES = frozenset((0x63, 0x61, 0x64, 0x60, 0x62, 0xD6))
#: Replies longer than one frame: wait for the link to go quiet before decoding.
LONG_REPLY_CODES = MULTI_PACKET_CODES | {0x70, 0x68, 0xE2, 0xD9, 0xDA, 0xDB, 0xDC, 0xDD, 0xE1}


@dataclass(frozen=True)
class SetPlan:
    """How a field is written. ``kind``: none, fixed, choice, password, float, uint32,
    int32, duty, ipv4, seq_ascii, bank_string, rms, port, hex, time3, date3."""
    kind: str
    sub: int = 0x01
    choices: tuple[tuple[str, bytes], ...] = ()     # (label, frame) for fixed / choice / password
    note: str = ""


@dataclass(frozen=True)
class Field:
    category: str
    name: str
    code: int | None                 # None: not a 10AC command (firmware binary)
    sub: int | None                  # None: a range (Wi-Fi AP records)
    get_frame: bytes | None
    decoder: str
    set_plan: SetPlan
    csv_get: str = ""
    csv_set: str = ""
    csv_decode: str = ""
    source: str = ""                 # decode_implementation
    notes: str = ""
    bank_subs: tuple[int, ...] = ()  # a string read over several GET sub-indices (00, 10, 20, 30)
    parts: tuple[Field, ...] = ()    # a group read as one row (R / Y / B voltages, alarm banks...)
    part_labels: tuple[str, ...] = ()
    join: str = "labels"             # labels ('R 230 V · Y 0 V'), alarms (one list) or hex (RFID MSB+LSB)

    @property
    def key(self) -> str:
        if self.code is None:
            return f"{self.category}:{self.name}"
        sub = "xx" if self.sub is None else f"{self.sub:02X}"
        return f"{self.category}:{self.code:02X}/{sub}:{self.name}"

    @property
    def get_frames(self) -> tuple[bytes, ...]:
        """Every GET this field needs: one per bank for a bank string."""
        if self.parts:
            return tuple(p.get_frame for p in self.parts if p.get_frame is not None)
        if self.bank_subs and self.code is not None:
            return tuple(frame(self.code, s) for s in self.bank_subs)
        return (self.get_frame,) if self.get_frame is not None else ()

    @property
    def code_text(self) -> str:
        if self.code is None:
            return "—"
        if self.parts:
            codes = {p.code for p in self.parts}
            if len(codes) == 1:                                  # 39/00,10
                return f"{self.code:02X}/" + ",".join(f"{p.sub or 0:02X}" for p in self.parts)
            shared = {c for c in codes if sum(p.code == c for p in self.parts) > 1}   # AE/00, AE/10
            return ",".join(p.code_text if p.code in shared else f"{p.code:02X}" for p in self.parts)
        if self.bank_subs:
            return f"{self.code:02X}/" + ",".join(f"{s:02X}" for s in self.bank_subs)
        return f"{self.code:02X}/" + ("01-0A" if self.sub is None else f"{self.sub:02X}")

    @property
    def readable(self) -> bool:
        if self.parts:
            return any(p.get_frame is not None for p in self.parts)
        return self.get_frame is not None

    @property
    def writable(self) -> bool:
        return self.set_plan.kind != "none"

    @property
    def long_reply(self) -> bool:
        return self.code in LONG_REPLY_CODES


@dataclass(frozen=True)
class Screen:
    id: str
    title: str
    source: str
    fields: tuple[Field, ...] = field(default=())


@dataclass(frozen=True)
class Catalog:
    screens: tuple[Screen, ...]
    rows: int                         # CSV rows read

    def screen(self, screen_id: str) -> Screen:
        for screen in self.screens:
            if screen.id == screen_id:
                return screen
        raise KeyError(screen_id)

    @property
    def fields(self) -> tuple[Field, ...]:
        return tuple(f for s in self.screens for f in s.fields)


class CatalogError(ValueError):
    pass


def frame(code: int, sub: int, payload: bytes = bytes(4)) -> bytes:
    return bytes((0x10, 0xAC, code & 0xFF, sub & 0xFF)) + payload


def _hex_int(text: str) -> int | None:
    text = text.strip()
    return int(text, 16) if re.fullmatch(r"[0-9A-Fa-f]{1,2}", text) else None


def _literal(text: str) -> bytes | None:
    text = text.strip()
    return bytes.fromhex(text) if re.fullmatch(r"[0-9A-Fa-f]{16}", text) else None


def _decoder(category: str, code: int | None) -> str:
    if code is None:
        return "none"
    if code in DECODERS:
        return DECODERS[code]
    if category == "other_settings":
        return "float:"               # Float in the command sheet (big-endian on the wire)
    return "auto"


def _set_kind(category: str, code: int | None, sub: int | None, pattern: str) -> SetPlan:
    p = pattern.strip()
    if not p or code is None or "custom" in p or p.startswith("fillData"):
        note = "Appointment SETs are custom in the Engineer app (not catalogued)." if "custom" in p else ""
        if p.startswith("fillData"):
            note = "Firmware binary: use Software Update / Software No Ack."
        return SetPlan("none", note=note)
    sub_set = int(p[6:8], 16) if re.fullmatch(r"[0-9A-Fa-f]{2}", p[6:8]) else 0x01
    if "{pass}" in p:
        return SetPlan("password", choices=(("Start charge", frame(0x3C, 0x01)), ("Stop charge", frame(0x3C, 0x10))),
                       note="Password goes into D4..D7 as hex (md section 11: 'password suffix').")
    m = re.fullmatch(r"([0-9A-Fa-f]+)\{([0-9A-Fa-f]{2})\|([0-9A-Fa-f]{2})\}", p)   # 10ACC301000000{00|01}
    if m:
        a, b = bytes.fromhex(m.group(1) + m.group(2)), bytes.fromhex(m.group(1) + m.group(3))
        labels = ("DHCP", "Static") if code == 0xC3 else (f"D7 = {m.group(2)}", f"D7 = {m.group(3)}")
        return SetPlan("choice", sub_set, ((labels[0], a), (labels[1], b)))
    if "|" in p and all(_literal(x) for x in p.split("|")):
        frames = [_literal(x) for x in p.split("|")]
        names = {0x56: {0: "Single-phase", 1: "Three-phase"}, 0x3D: {0: "PWM gate disable", 1: "PWM gate enable"}}
        labels = [names.get(code, {}).get(f[7], f"D7 = {f[7]:02X}") for f in frames if f]
        return SetPlan("choice", sub_set, tuple(zip(labels, frames)))           # type: ignore[arg-type]
    if _literal(p):
        f = _literal(p)
        assert f is not None
        names = {0x5D: "Public mode (irreversible)", 0x3B: "Engineer reset", 0x41: "OTA/Certificate ARM",
                 0x53: "kWh charge preset 5"}
        return SetPlan("fixed", sub_set, ((names.get(code, p.upper()), f),))
    if code == 0x5E:
        return SetPlan("uint32", 0x01, note="OCPP port as uint32 at sub 01 (EVAC verified); the CSV's "
                                            "{seq}{chunk} ASCII form does not match the firmware.")
    if "{seq}{chunk}" in p:
        return SetPlan("seq_ascii", 0x00, note="10AC{op}{seq}{4 ASCII bytes}, seq 00..10 (md section 8).")
    if "{chunk}" in p:
        return SetPlan("bank_string", 0x01)          # replaced by merge_banks with the bank list
    if "{o1o2o3o4}" in p or "{octets}" in p:
        return SetPlan("ipv4", sub_set)
    if "{le_float8}" in p:
        return SetPlan("float", sub_set, note="Big-endian float: the md's 'le_float' does not match the firmware.")
    if "{hhmmss}" in p:
        return SetPlan("time3", sub_set, note="D4 = 00, D5..D7 = hh mm ss.")
    if "{yyMMdd}" in p:
        return SetPlan("date3", sub_set, note="D4 = 00, D5..D7 = yy MM dd.")
    if p.endswith("…"):
        if code == 0xDE:
            return SetPlan("port", sub_set, note="D6 = port high byte, D7 = low byte.")
        if code in (0xDF, 0xE0):
            return SetPlan("uint32", sub_set)
        return SetPlan("rms", sub_set, note="Segmented string write, as the UART/BLE command sheet defines it.")
    if "{payload}" in p:
        if code == 0x94:
            return SetPlan("uint32", sub_set)
        if category == "temperature_config":
            return SetPlan("float", sub_set)
        if code in (0x34, 0x5D, 0x71, 0x81, 0x98):
            return SetPlan("hex", sub_set, note="Byte/toggle register: the value goes in D7 (see the md section 11).")
        if DECODERS.get(code, "").startswith("int32"):
            return SetPlan("int32", sub_set, note="Calibration gain: signed int32 (EVAC verified).")
        if code == 0x3E:
            return SetPlan("duty", sub_set, note="Percent with 0.1 resolution, sent as uint32 x10 (50.5 -> 505).")
        return SetPlan("float", sub_set)
    return SetPlan("hex", sub_set)            # {mask}, {mask8}, {id}, {sub}{00|01}


def _expand(row: dict[str, str]) -> list[tuple[int | None, int | None, bytes | None]]:
    """(code, sub, GET frame) for a CSV row; '0A-0C' rows become one field per opcode."""
    op, sub_text, get = row["opcode"].strip(), row["sub_opcode"].strip(), row["get_command_hex"].strip()
    m = re.fullmatch(r"([0-9A-Fa-f]{2})-([0-9A-Fa-f]{2})", op)
    if m:
        sub = _hex_int(sub_text) or 0
        return [(c, sub, frame(c, sub)) for c in range(int(m.group(1), 16), int(m.group(2), 16) + 1)]
    code = _hex_int(op)
    if code is None:
        return [(None, None, None)]
    sub = _hex_int(sub_text)
    if not get:
        return [(code, sub, None)]
    literal = _literal(get)
    if literal is not None:
        return [(code, sub, literal)]
    return [(code, sub, frame(code, sub if sub is not None else 0))]      # '10AC700000…' streams, E2{NN}


#: One command whose value is read over several sub-indices, shown as ONE row (one command =
#: one row): (screen, row name, [(code, sub, label)], join). Different commands are never merged.
GROUPS: tuple[tuple[str, str, tuple[tuple[int, int, str], ...], str], ...] = (
    ("live_parameters", "Active alarms (bits 0-63)", ((0x39, 0x00, "bank 1"), (0x39, 0x10, "bank 2")), "alarms"),
    ("alarm_settings", "Alarm notification mask (bits 0-63)", ((0x50, 0x00, "bits 0-31"), (0x50, 0x10, "bits 32-63")),
     "labels"),
)


def merge_groups(screen_id: str, fields: list[Field]) -> list[Field]:
    """Replace each GROUPS entry's member rows with one row, at the first member's position."""
    out = list(fields)
    for sid, name, members, join in GROUPS:
        if sid != screen_id:
            continue
        parts = []
        for code, sub, _label in members:
            part = next((f for f in out if f.code == code and f.sub == sub and not f.parts), None)
            if part is not None:
                parts.append(part)
        if len(parts) < 2:
            continue
        at = min(out.index(p) for p in parts)
        labels = tuple(label for code, sub, label in members
                       if any(p.code == code and p.sub == sub for p in parts))
        group = replace(parts[0], name=name, parts=tuple(parts), part_labels=labels, join=join,
                        set_plan=(SetPlan("group", note="Set… asks which part to write, then re-reads the row.")
                                  if any(p.writable for p in parts) else SetPlan("none", note="Read-only readings.")),
                        csv_get=" ; ".join(p.csv_get for p in parts),
                        csv_decode=" ; ".join(f"{label}: {p.csv_decode}" for label, p in zip(labels, parts)),
                        notes="")
        out = [f for f in out if f not in parts]
        out.insert(at, group)
    return out


def merge_banks(fields: list[Field]) -> list[Field]:
    """The CSV lists serial / part numbers as one row per bank (4A/00, 4A/10, 4A/20, 4A/30).
    They are one value: merge them into a single field that reads every bank and joins the
    text (md section 3: convertHexToString, concatenated), and writes the whole string."""
    out: list[Field] = []
    groups: dict[int, list[Field]] = {}
    for f in fields:
        if f.code in BANK_CODES and f.sub is not None:
            if f.code not in groups:
                groups[f.code] = []
                out.append(f)                     # placeholder at the first bank's position
            groups[f.code].append(f)
        else:
            out.append(f)
    merged = []
    for f in out:
        banks = groups.get(f.code) if f.code in BANK_CODES else None
        if not banks:
            merged.append(f)
            continue
        subs = tuple(b.sub for b in banks if b.sub is not None)
        name = re.sub(r"\s+bank\s+\w+$", "", f.name)
        name += " Number" if name.split()[-1][:1].isupper() else " number"     # 'Card Serial Number'
        merged.append(replace(
            f, name=name, sub=0x00, bank_subs=subs, csv_get=" ; ".join(b.csv_get for b in banks),
            set_plan=SetPlan("bank_string", 0x01, note=f"{4 * len(subs)} characters, 4 per bank at SET sub "
                             + "/".join(f"{s | 1:02X}" for s in subs) + " (bank | 01, as 50/10 -> 5011)."
                             + (" Bank 30 of the system serial keeps 3 bytes." if f.code == 0x4B else ""))))
    return merged


def load(path: Path = CATALOG_FILE) -> Catalog:
    try:
        with open(path, encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
    except OSError as exc:
        raise CatalogError(f"Cannot read the Engineer BLE catalogue {path}: {exc}") from None
    missing = {"category", "field_name", "opcode", "sub_opcode", "get_command_hex", "set_command_pattern"} - set(
        rows[0].keys() if rows else ())
    if missing:
        raise CatalogError(f"{path} lacks the column(s) {', '.join(sorted(missing))}.")
    by_screen: dict[str, list[Field]] = {key: [] for key in SCREENS}
    for row in rows:
        category = row["category"].strip()
        if category not in by_screen:
            raise CatalogError(f"{path}: unknown category {category!r} ({row['field_name']}).")
        for code, sub, get in _expand(row):
            name = row["field_name"].strip()
            if row["opcode"].strip().find("-") > 0 and code is not None:
                name = {0x0A: "R phase voltage (LB)", 0x0B: "Y phase voltage (LB)", 0x0C: "B phase voltage (LB)"}.get(
                    code, f"{name} {code:02X}")
            by_screen[category].append(Field(
                category, name, code, sub, get, _decoder(category, code),
                _set_kind(category, code, sub, row["set_command_pattern"]),
                row["get_command_hex"].strip(), row["set_command_pattern"].strip(),
                row.get("response_decode", "").strip(), row.get("decode_implementation", "").strip(),
                " ".join(x for x in (row.get("set_notes", "").strip(), row.get("notes", "").strip()) if x)))
    screens = tuple(Screen(key, title, source, tuple(merge_groups(key, merge_banks(by_screen[key]))))
                    for key, (title, source) in SCREENS.items())
    return Catalog(screens, len(rows))
