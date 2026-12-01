"""What to send for a command (pure): ASCII chunking, action selectors, read-back, reboots.

The rules come from the spec's Sections 5 and 6 (and the sheet text in the registry); a
record's own fields are never edited. Where the sheet is silent the panel says so instead
of guessing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import codec
from .registry import FIELD_KEYS, Command, SubOption

#: SET on these replaces out-of-range values (spec 6.1): always GET afterwards to show what was applied.
CLAMPED_CODES = frozenset((0x94, 0x95, 0xE3, 0xE4))

#: ASCII strings written 4 bytes per frame over the SET sub-indices listed in d3_raw.
WORD_CODES = frozenset((0x4A, 0x4B, 0x4C, 0x4D, 0x60, 0x61, 0x62, 0x63, 0xD6, 0xE5, 0xE6))
#: FTP URLs (spec 5.7): words 0x01..0x30, the transfer ends at a NUL byte. Max 192 characters.
NUL_TERMINATED_CODES = frozenset((0xDA, 0xDB, 0xDC))
#: RMS URL (spec 5.6): D4 = chunk index, D5..D7 = 3 bytes, II = 0xFF commits. Max 128 characters.
RMS_URL_MAX = 128
FTP_URL_MAX = 192
BLE_NAME_MAX = 12
BLE_NAME_SUBS = (0x01, 0x11, 0x21)
BLE_APPLY = codec.build_frame(0x5B, 0x31)          # 10 AC 5B 31 00 00 00 00: BLE boots (spec 5.2 / 5.3)

#: Not part of "Read all" / the configuration snapshot, and why.
READ_ALL_SKIP: dict[int, str] = {
    0x5C: "reading it resets the scan flag to 0",
    0x68: "needs a log offset and count",
    0x70: "needs a log offset and count",
    0xE2: "starts a Wi-Fi scan",
}

#: Preconditions and side effects the spec calls out (Section 6.2 / 6.3), shown in the panel.
COMMAND_NOTES: dict[int, str] = {
    0x88: "Precondition: rejected (FF) while a charging session is active or when there is no network.",
    0xDE: "Port 0 is rejected. A change triggers an RMS reconnect: check 0xDF RMS ONLINE STATUS afterwards.",
    0x5C: "Reading this command resets the scan flag to 0: polling it changes the charger's state.",
    0x18: "GET always returns 6.0 A. SET is not supported.",
    0x3D: "Debug mode: a power reset is needed to return to normal mode.",
    0x58: "The sheet marks 0x58 RO, yet the appointment sequence sets it (open item).",
    0x5B: "SpinAir LC lists 0x5B as Echo only, but the 0x4B sequence ends with 10 AC 5B 31 (open item).",
}

_REBOOT = re.compile(r"reboot|boots\b|soft reset", re.IGNORECASE)


# ---- reboots ----------------------------------------------------------------

def reboots(command: Command | None, frame: bytes) -> bool:
    """A frame after which the charger or its BLE module restarts (spec 9): 0x3B, 0x53, and
    0x5B sub 0x31 (also the end of the 0x4B sequence)."""
    if frame[2] == 0x5B:
        return frame[3] == 0x31
    if command is None or not command.side_effect:
        return False
    return command.code != 0x4B and bool(_REBOOT.search(command.side_effect))


# ---- read-back ----------------------------------------------------------------

def verify_sub(command: Command, set_sub: int) -> int | None:
    """The GET sub-index that reads back what ``set_sub`` wrote: same label (High / Low),
    else the same position, else the only GET option."""
    gets, sets = command.get_options, command.set_options
    if not gets:
        return None
    chosen = next((o for o in sets if o.value == set_sub), None)
    if chosen and chosen.label:
        same = next((g for g in gets if g.label and g.label.lower() == chosen.label.lower()), None)
        if same:
            return same.value
    if chosen is not None and len(gets) == len(sets):
        return gets[sets.index(chosen)].value
    return gets[0].value


# ---- ASCII --------------------------------------------------------------------

def is_ascii_command(command: Command) -> bool:
    return command.set_input == "ascii_chunked" or (command.code == 0x5B)


@dataclass(frozen=True)
class AsciiPlan:
    frames: tuple[bytes, ...]
    note: str = ""
    reboot: bool = False


def ascii_plan(command: Command, text: str, sub: int | None = None, as_hex: bool = False) -> AsciiPlan:
    """Frames that write ``text`` (or hex bytes) to an ASCII command. Raises CodecError."""
    data = bytes.fromhex(re.sub(r"[\s,:-]", "", text)) if as_hex else codec.ascii_bytes(text)
    code = command.code
    sets = [o.value for o in command.set_options]
    if code == 0x5B:                                    # BLE name: 3 x 4 characters, then apply
        if len(data) > BLE_NAME_MAX:
            raise codec.CodecError(f"A BLE name is at most {BLE_NAME_MAX} characters.")
        frames = codec.word_frames(code, list(BLE_NAME_SUBS), data) + [BLE_APPLY]
        return AsciiPlan(tuple(frames), "BLE reboots after 10 AC 5B 31. SpinAir LC lists 0x5B as Echo only.", True)
    if code == 0xDD or (code == 0xD9 and sub == 0x41):
        return AsciiPlan(tuple(codec.indexed_frames(code, 0x01 if code == 0xDD else 0x41, data, RMS_URL_MAX)),
                         "Chunk index from 01, 3 characters each; the last frame (index FF) commits.")
    if code == 0xD9 and sub == 0x01:
        frames = codec.indexed_frames(code, 0x01, data, RMS_URL_MAX)[:-1]
        return AsciiPlan(tuple(frames), "FOTA link: 3 characters per frame with an index. The sheet does not "
                                        "say how the FOTA link is committed, so no commit frame is sent.")
    if code in NUL_TERMINATED_CODES:
        subs = sets or list(range(0x01, 0x31))
        if len(data) > FTP_URL_MAX:
            raise codec.CodecError(f"An FTP URL is at most {FTP_URL_MAX} characters.")
        return AsciiPlan(tuple(codec.word_frames(code, subs, data, terminate=True)),
                         "Word N carries bytes (N-1)*4; a NUL byte ends the transfer.")
    if not sets:
        raise codec.CodecError("The command sheet lists no SET sub-index for this command.")
    frames = codec.word_frames(code, sets, data)
    note = f"4 bytes per frame over SET sub-indices {', '.join(f'0x{s:02X}' for s in sets)}, NUL padded."
    if code in (0x60, 0x61, 0x62, 0x63):
        note += " Bytes per frame are not confirmed for this command (Word guide 13.1 #41, #42)."
    if code == 0x4B:                                    # serial number + BLE name sequence (spec 5.2)
        frames.append(BLE_APPLY)
        note += " Then 10 AC 5B 31: BLE boots and its name becomes the last 12 characters of the serial."
        return AsciiPlan(tuple(frames), note, True)
    return AsciiPlan(tuple(frames), note)


def ascii_get_subs(command: Command) -> list[int]:
    """GET sub-indices read in turn and joined (identification strings); [] = a single GET."""
    if not is_ascii_command(command) or command.code == 0x5B or command.code == 0xD9:
        return []
    subs = [o.value for o in command.get_options]
    return subs if len(subs) > 1 else []


# ---- action selectors -------------------------------------------------------

@dataclass(frozen=True)
class Selector:
    byte: str                                   # "D3" or one of D4..D7
    choices: tuple[SubOption, ...]
    source: str                                 # which sheet column the choices came from


_CHOICE = re.compile(r"^\s*(?:D[4-7]\s*=\s*)?(0[xX][0-9A-Fa-f]{1,2}|\d{1,3})\b\s*(?:--|-|=|:)?\s*(.*?)\s*\.?$")


def parse_choices(text: str | None) -> list[SubOption]:
    """'1 = threshold reset\\n2 = ...', '0X01 to turn ON / 0X00 to turn OFF', 'D4 = 0x01 start, ...'.

    Lines like '0x09 / 0x0A / 0x0B RMS key / cert / root CA' give each value the line's label."""
    if not text:
        return []
    out: list[SubOption] = []
    for line in text.splitlines():
        multi = re.match(r"^\s*((?:0[xX][0-9A-Fa-f]{1,2}\s*/\s*)+0[xX][0-9A-Fa-f]{1,2})\s+(.*)$", line)
        if multi:
            for token in re.findall(r"0[xX][0-9A-Fa-f]{1,2}", multi.group(1)):
                out.append(SubOption(int(token, 16), multi.group(2).strip()))
            continue
        for piece in re.split(r"\s*[/,;]\s*(?=(?:D[4-7]\s*=\s*)?(?:0[xX]|\d))", line):
            m = _CHOICE.match(piece)
            if not m or not m.group(2):
                continue
            token = m.group(1)
            value = int(token, 16) if token.lower().startswith("0x") else int(token)
            if value <= 0xFF:
                out.append(SubOption(value, m.group(2)))
    seen: set[int] = set()
    unique = [o for o in out if not (o.value in seen or seen.add(o.value))]
    return unique if len(unique) >= 2 else []


def selector(command: Command) -> Selector | None:
    """The dropdown an action / selector command needs (spec 3.3), parsed from the sheet text."""
    if len(command.set_options) > 1 and command.is_action:     # 0x41 target, 0xE2 start/poll/fetch
        return Selector("D3", command.set_options, "d3_raw")
    for key in FIELD_KEYS:
        choices = parse_choices(command.fields.get(key))
        if choices:
            return Selector(key, tuple(choices), f"fields {key}")
    valid = command.raw.get("valid_values") or ""
    mentioned = re.search(r"\b(D[4-7])\b", valid)
    if not mentioned:                    # the sheet doesn't say which byte the values go in
        return None
    for column in ("unit", "valid_values"):
        choices = parse_choices(command.raw.get(column))
        if choices:
            return Selector(mentioned.group(1), tuple(choices), column)
    return None
