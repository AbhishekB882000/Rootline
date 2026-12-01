"""What each firmware debug line means: categories, rules and lookup tables.

The Live Decoder (``messages.py``) normalises each line, removing the ``#exicom:[`` prefix,
the ``:o)`` / ``:o(`` markers and trailing ``...`` / ``!!!`` / ``]``. It then tries the
``RULES`` below in order, and the first pattern that matches decides the line's category,
severity and title.

Add a message type by appending a ``rule(...)`` here and a test in
``tests/test_messages.py``. A rule without ``severity`` guesses it from its wording (error,
not connected, successful ...). ``handle`` can update the device summary (``ctx.state``)
or override the title / severity / notes.

Multi-line conversations (Wi-Fi/BLE module AT exchanges, cellular modem commands, certificate
dumps, OCPP frames) are grouped by the decoder itself; the patterns they use live here too.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Protocol

# ---- categories and severities ---------------------------------------------------------

CATEGORIES: dict[str, str] = {
    "charging": "Charging",
    "temperature": "Temperature",
    "ocpp": "OCPP / WebSocket",
    "mqtt": "MQTT / RMS",
    "network": "Network",
    "cellular": "Cellular modem",
    "wifi": "Wi-Fi / BLE module",
    "boot": "Boot & init",
    "storage": "SD card",
    "system": "System",
    "other": "Unrecognised",
}

SEVERITIES = ("debug", "info", "ok", "warning", "error")  # low -> high
SEVERITY_LABELS = {"debug": "Trace", "info": "Info", "ok": "OK", "warning": "Warning", "error": "Error"}

# ---- device summary -------------------------------------------------------------------

SECTIONS = ("Device", "Charging", "Connectivity", "Health")


class DeviceState:
    """Latest known facts about the charger, grouped for the summary cards."""

    def __init__(self) -> None:
        self.values: dict[str, dict[str, tuple[str, str]]] = {section: {} for section in SECTIONS}
        self.revision = 0

    def set(self, section: str, key: str, value: str, tone: str = "neutral") -> None:
        value = value.strip()
        if not value or self.values[section].get(key) == (value, tone):
            return
        self.values[section][key] = (value, tone)
        self.revision += 1

    def get(self, section: str, key: str) -> str | None:
        item = self.values[section].get(key)
        return item[0] if item else None


class Ctx(Protocol):
    """What a rule handler can see: the summary, the decoder's memory and the line's context."""

    state: DeviceState
    memory: dict[str, object]
    now: datetime
    mood: str | None  # "happy" (:o) printed) / "sad" (:o( printed) / None


Outcome = dict[str, object]  # optional overrides: title, severity, event, notes (list[str]), category
Handler = Callable[[re.Match[str], Ctx], Outcome | None]


@dataclass(frozen=True)
class Rule:
    name: str
    pattern: re.Pattern[str]
    category: str
    title: str | None  # format string over the named groups; None = the normalised line
    severity: str | None  # None = guessed from the wording
    event: bool
    note: str
    handle: Handler | None


def rule(name: str, pattern: str, category: str, title: str | None = None, severity: str | None = None, *,
         event: bool = False, note: str = "", handle: Handler | None = None) -> Rule:
    return Rule(name, re.compile(pattern, re.IGNORECASE), category, title, severity, event, note, handle)


# ---- severity from wording ------------------------------------------------------------

_ERROR_WORDS = re.compile(r"\b(fail(ed|ure|s)?|error|fault|time ?out|timed out|denied|refused|invalid|abort(ed)?|"
                          r"crash(ed)?|exception|overflow|corrupt(ed)?)\b", re.IGNORECASE)
_NOT_ERROR = re.compile(r"\bno[_ ]?error\b|\bNoError\b", re.IGNORECASE)
_WARNING_WORDS = re.compile(r"\b(not (connected|available|found|present|ready|initiali[sz]ed)|missing|retry(ing)?|"
                            r"reconnect(ing)?|lost|wrong|drop(ped)?|skipping|fall(ing)? ?back|warning|no DNS)\b",
                            re.IGNORECASE)
_OK_WORDS = re.compile(r"\b(success(ful(ly)?)?|connected|accepted|verified|resolved|ok)\b", re.IGNORECASE)


def guess_severity(text: str) -> str:
    if _ERROR_WORDS.search(text) and not _NOT_ERROR.search(text):
        return "error"
    if _WARNING_WORDS.search(text):
        return "warning"
    if _OK_WORDS.search(text) or _NOT_ERROR.search(text):
        return "ok"
    return "info"


# ---- lookup tables ----------------------------------------------------------------------

# Quectel Wi-Fi/BLE module and cellular modem AT commands seen in the debug output.
AT_MEANINGS: dict[str, str] = {
    "ATI": "Module identification",
    "ATE0": "Turn command echo off",
    "AT+QRST": "Restart the module",
    "AT+QSTASTOP": "Stop Wi-Fi station mode",
    "AT+QBLEINIT": "Initialise BLE in the given role",
    "AT+QWLMAC": "Read the Wi-Fi MAC address",
    "AT+QBLEADDR": "Read the BLE address",
    "AT+QVERSION": "Read the module firmware version",
    "AT+QBLENAME": "Set the BLE device name",
    "AT+QBLEGATTSSRV": "Add a BLE GATT service",
    "AT+QBLEGATTSCHAR": "Add a BLE GATT characteristic",
    "AT+QBLEGATTSSRVDONE": "Finish the BLE GATT service setup",
    "AT+QBLEADVPARAM": "Set the BLE advertising interval",
    "AT+QBLEADVSTART": "Start BLE advertising",
    "AT+QSTADHCP": "Wi-Fi DHCP on/off",
    "AT+QSTAAPINFO": "Join a Wi-Fi access point (SSID, password)",
    "AT+QSTAAPINFO?": "Wi-Fi access point the module is joined to",
    "AT+QIDNSCFG": "DNS server configuration",
    "AT+CPIN": "SIM card status",
    "AT+QCCID": "SIM card ICCID",
    "AT+CIMI": "SIM card IMSI",
    "AT+QCSQ": "Signal quality (network type and levels)",
    "AT+CSQ": "Signal quality",
    "AT+CREG": "Network registration",
    "AT+CGREG": "Packet data (GPRS) registration",
    "AT+COPS": "Operator",
    "AT+CGDCONT": "Set the APN (packet data context)",
    "ATD*99": "Dial the data call (starts PPP)",
}


def at_base(command: str) -> str:
    """``AT+QBLENAME="x"`` -> ``AT+QBLENAME``; ``AT+QSTAAPINFO?`` keeps its ``?``."""
    command = command.strip()
    if command.upper().startswith("ATD*99"):
        return "ATD*99"
    base = re.split(r"[=?]", command, maxsplit=1)[0].upper()
    return base + "?" if command.endswith("?") and base + "?" in AT_MEANINGS else base


def at_meaning(command: str) -> str | None:
    base = at_base(command)
    return AT_MEANINGS.get(base) or AT_MEANINGS.get(base.rstrip("?"))


# IEC 61851-1 control pilot states; the digit says whether the PWM (charge offer) is on.
CP_STATES = {
    "A": "no vehicle (+12 V)",
    "B": "vehicle connected, not ready (+9 V)",
    "C": "vehicle ready / charging (+6 V)",
    "D": "charging, ventilation needed (+3 V)",
    "E": "error: pilot shorted or no supply (0 V)",
    "F": "fault: charger not available (-12 V)",
}
CP_PWM = {"1": "PWM off (no current offered)", "2": "PWM on (current offered)"}

# FatFs FRESULT codes (SD card).
FRESULT = {
    0: "FR_OK", 1: "FR_DISK_ERR", 2: "FR_INT_ERR", 3: "FR_NOT_READY", 4: "FR_NO_FILE", 5: "FR_NO_PATH",
    6: "FR_INVALID_NAME", 7: "FR_DENIED", 8: "FR_EXIST", 9: "FR_INVALID_OBJECT", 10: "FR_WRITE_PROTECTED",
    11: "FR_INVALID_DRIVE", 12: "FR_NOT_ENABLED", 13: "FR_NO_FILESYSTEM", 14: "FR_MKFS_ABORTED", 15: "FR_TIMEOUT",
    16: "FR_LOCKED", 17: "FR_NOT_ENOUGH_CORE", 18: "FR_TOO_MANY_OPEN_FILES", 19: "FR_INVALID_PARAMETER",
}

# STM32H7 RCC_RSR reset flags (bit -> meaning, severity).
RSR_FLAGS = {
    17: ("CPU reset", "info"),
    19: ("D1 domain power switch", "info"),
    20: ("D2 domain power switch", "info"),
    21: ("brown-out (supply dipped)", "warning"),
    22: ("reset pin (NRST)", "info"),
    23: ("power-on / power-down", "info"),
    24: ("software reset", "info"),
    26: ("independent watchdog (IWDG)", "error"),
    28: ("window watchdog (WWDG)", "error"),
    30: ("illegal low-power entry", "error"),
}

# 3GPP +CREG / +CGREG registration status.
REG_STATUS = {
    "0": ("not registered", "warning"), "1": ("registered (home)", "success"), "2": ("searching", "warning"),
    "3": ("registration denied", "danger"), "4": ("unknown", "warning"), "5": ("registered (roaming)", "success"),
}
ACCESS_TECH = {"0": "GSM", "2": "UTRAN (3G)", "3": "GSM/EGPRS", "4": "HSDPA", "6": "HSPA", "7": "LTE"}


def _sev_rank(severity: str) -> int:
    return SEVERITIES.index(severity)


def worst(*severities: str) -> str:
    return max(severities, key=_sev_rank)


# ---- handlers ---------------------------------------------------------------------------

def _store(section: str, key: str, group: str, tone: str = "neutral") -> Handler:
    def handle(m: re.Match[str], ctx: Ctx) -> None:
        ctx.state.set(section, key, re.sub(r"\s+", " ", m.group(group)), tone)
    return handle


def _reset_cause(m: re.Match[str], ctx: Ctx) -> Outcome:
    value = int(m.group("rsr"), 16)
    flags = [(text, sev) for bit, (text, sev) in RSR_FLAGS.items() if value & (1 << bit)]
    if not flags:
        text, severity = "no reset flags (already cleared before printing)", "info"
    else:
        text, severity = ", ".join(t for t, _ in flags), worst(*(s for _, s in flags))
    ctx.state.set("Device", "Reset cause", text, {"error": "danger", "warning": "warning"}.get(severity, "neutral"))
    return {"title": f"Reset cause: {text}", "severity": severity,
            "notes": [f"RSR={m.group('rsr')}, decoded with the STM32H7 RCC_RSR flags."]}


def _gun_state(m: re.Match[str], ctx: Ctx) -> Outcome:
    gun, state = m.group("gun"), m.group("state").upper()
    key = f"gun{gun}_state"
    previous = ctx.memory.get(key)
    tone = "danger" if re.search(r"FAULT|ERROR|FAIL", state) else "neutral"
    ctx.state.set("Charging", f"Gun {gun} state", state, tone)
    if previous == state:
        return {"title": f"Gun {gun} state {state} (unchanged)", "severity": "debug", "event": False}
    ctx.memory[key] = state
    title = f"Gun {gun} state {previous} → {state}" if previous else f"Gun {gun} state {state}"
    return {"title": title, "severity": "error" if tone == "danger" else "info"}


def _cp_state(m: re.Match[str], ctx: Ctx) -> Outcome:
    gun, cp, pwm = m.group("gun"), m.group("cp").upper(), m.group("pwm") or ""
    code = cp + pwm
    meaning = CP_STATES.get(cp, "unknown state") + (f", {CP_PWM[pwm]}" if pwm in CP_PWM else "")
    severity = "error" if cp in "EF" else "info"
    ctx.state.set("Charging", f"Gun {gun} pilot (CP)", f"{code}: {CP_STATES.get(cp, '?')}",
                  "danger" if severity == "error" else "neutral")
    key = f"gun{gun}_cp"
    if ctx.memory.get(key) == code:
        return {"title": f"Gun {gun} pilot state {code} (unchanged)", "severity": "debug", "event": False,
                "notes": [f"{code}: {meaning} (IEC 61851-1)."]}
    ctx.memory[key] = code
    return {"title": f"Gun {gun} pilot state {code}: {meaning}", "severity": severity,
            "notes": [f"Control pilot state {code}: {meaning} (IEC 61851-1)."]}


def _sd_file(m: re.Match[str], ctx: Ctx) -> None:
    text = m.group("msg")
    ok = int(ctx.memory.get("sd_ok", 0) or 0)
    missing = int(ctx.memory.get("sd_missing", 0) or 0)
    if re.search(r"success", text, re.IGNORECASE):
        ok += 1
    elif re.search(r"not (available|found)|FRESULT", text, re.IGNORECASE):
        missing += 1
    ctx.memory["sd_ok"], ctx.memory["sd_missing"] = ok, missing
    ctx.state.set("Health", "SD card files", f"{ok} OK · {missing} missing", "warning" if missing else "success")


def _wifi_status(m: re.Match[str], ctx: Ctx) -> None:
    if re.search(r"not connected", m.group("msg"), re.IGNORECASE):
        ctx.state.set("Connectivity", "Wi-Fi", "not connected", "warning")


def _bearer(m: re.Match[str], ctx: Ctx) -> Outcome:
    to = m.group("to")
    none = to.lower() == "none"
    ctx.state.set("Connectivity", "Active network", to, "warning" if none else "success")
    return {"severity": "warning" if none else "ok"}


def _dns_resolving(m: re.Match[str], ctx: Ctx) -> None:
    ctx.memory["dns_host"] = m.group("host")


def _dns_resolved(m: re.Match[str], ctx: Ctx) -> Outcome:
    host = ctx.memory.pop("dns_host", None)
    return {"title": f"{host} resolved to {m.group('ip')}" if host else f"Host name resolved to {m.group('ip')}"}


def _tls(m: re.Match[str], ctx: Ctx) -> Outcome:
    arrow = "→" if m.group("send") else "←"
    return {"title": f"TLS {arrow} {m.group('msg')} ({m.group('bytes')} B)"}


def _chap(m: re.Match[str], ctx: Ctx) -> Outcome | None:
    text = m.group(0)
    if re.search(r"Success", text, re.IGNORECASE):
        ctx.state.set("Connectivity", "PPP login (CHAP)", "OK", "success")
        return {"severity": "ok"}
    if re.search(r"Failure", text, re.IGNORECASE):
        ctx.state.set("Connectivity", "PPP login (CHAP)", "failed", "danger")
        return {"severity": "error"}
    return None


def _ppp_fsm(m: re.Match[str], ctx: Ctx) -> Outcome:
    return {"severity": "ok" if m.group("to").upper() == "OPENED" else "debug"}


def _ppp_up(m: re.Match[str], ctx: Ctx) -> None:
    ctx.state.set("Connectivity", "Local IP", f"{m.group('ip')} ({m.group('ifname')})", "success")


def _ethernet(m: re.Match[str], ctx: Ctx) -> None:
    if ctx.mood == "sad":
        ctx.state.set("Connectivity", "Ethernet", f"PHY {m.group('phy')} init failed (:o( printed)", "warning")
    else:
        ctx.state.set("Connectivity", "Ethernet", f"PHY {m.group('phy')} initialised")


def _ws_connected(m: re.Match[str], ctx: Ctx) -> None:
    ctx.state.set("Connectivity", "WebSocket (OCPP)", "connected", "success")


def _ws_closed(m: re.Match[str], ctx: Ctx) -> None:
    ctx.state.set("Connectivity", "WebSocket (OCPP)", "closed", "warning")


def _ws_uri(m: re.Match[str], ctx: Ctx) -> None:
    ctx.memory["ws_host"] = m.group("uri")
    ctx.state.set("Connectivity", "OCPP server", m.group("uri"))


def _ws_port(m: re.Match[str], ctx: Ctx) -> Outcome | None:
    host = ctx.memory.get("ws_host")
    port = m.group("port")
    ctx.state.set("Connectivity", "OCPP server", f"{host}:{port}" if host else f"port {port}",
                  "warning" if port == "80" else "neutral")
    if port == "80":
        return {"notes": ["Port 80 is plain ws:// - the OCPP traffic is not encrypted."]}
    return None


def _ws_error(m: re.Match[str], ctx: Ctx) -> None:
    drops = int(ctx.memory.get("ws_drops", 0) or 0) + 1
    ctx.memory["ws_drops"] = drops
    ctx.state.set("Connectivity", "WebSocket drops", f"{drops} (last: error {m.group('code')})", "warning")


def _ws_diag(m: re.Match[str], ctx: Ctx) -> Outcome:
    state = re.search(r"OCPP\s+\w+\s*->\s*(?P<state>\w+)", m.group("msg"))
    if state:
        ctx.state.set("Charging", "OCPP", state.group("state"), "success" if "READY" in state.group("state") else "neutral")
    return {"title": f"OCPP: {m.group('msg')}"}


def _cert(m: re.Match[str], ctx: Ctx) -> Outcome:
    what = re.sub(r"\s+", " ", m.group("what")).strip()
    if "KEY" in what.upper():
        ctx.state.set("Health", "Private key on debug port", "yes - printed at connect", "danger")
        return {"severity": "error", "event": True,
                "notes": ["The MQTT client private key is printed on the debug port: anyone with the "
                          "cable can copy it. It is hidden here; the .log file still has it."]}
    return {"severity": "info"}


def _connack(m: re.Match[str], ctx: Ctx) -> Outcome:
    accepted = m.group("rc") == "0"
    return {"title": f"MQTT CONNACK: {m.group('text')}", "severity": "ok" if accepted else "error"}


def _mqtt_connected(m: re.Match[str], ctx: Ctx) -> None:
    current = ctx.state.get("Connectivity", "MQTT (RMS)") or ""
    if "auth" not in current:
        ctx.state.set("Connectivity", "MQTT (RMS)", "connected", "success")


def _mqtt_auth(m: re.Match[str], ctx: Ctx) -> None:
    ctx.state.set("Connectivity", "MQTT (RMS)", "connected · auth OK", "success")


def _mqtt_topic(m: re.Match[str], ctx: Ctx) -> None:
    device = re.search(r"/(?P<id>[A-Z0-9]{6,})\|(?P<mac>[0-9A-F]{12})/", m.group("topic"), re.IGNORECASE)
    if device:
        ctx.state.set("Device", "Charger ID", device.group("id"))


def _mqtt_packet(m: re.Match[str], ctx: Ctx) -> Outcome:
    if m.group("sent"):
        return {"title": f"MQTT → {m.group('sent').upper()} ({m.group('bytes')} B)"}
    return {"title": f"MQTT ← {m.group('recv').upper()} ({m.group('bytes')} B)"}


# ---- rules (first match wins) ------------------------------------------------------------

RULES: list[Rule] = [
    # Boot & firmware identity
    rule("fw_banner", r"^\*{3,}\s*(?P<name>[^*]+?)\s*\*{3,}$", "boot", "Firmware {name}", "info", event=True,
         handle=_store("Device", "Firmware", "name")),
    rule("separator", r"^[*=#~_\- ]{5,}$", "system", "Separator line", "debug"),
    rule("fw_type", r"^(?P<desc>[\w\- ]*\bFirmware)\W*$", "boot", "Firmware type: {desc}", "info",
         handle=_store("Device", "Type", "desc")),
    rule("compiled", r"^Compiled\s*:\s*(?P<build>.+)$", "boot", "Built {build}", "info",
         handle=_store("Device", "Build", "build")),
    rule("reset_cause", r"^BOOT\s*:\s*reset cause\s*RSR\s*=\s*(?P<rsr>0x[0-9A-F]+)", "boot", event=True,
         handle=_reset_cause),
    rule("sw_version", r"^SOFTWARE DETAILS\s*:.*?VERSION\s*:\s*(?P<version>\S+)", "boot", "Software version {version}",
         "info", event=True, handle=_store("Device", "Software", "version")),
    rule("code_type", r"^Code Type\s*:\s*(?:The Charger is in\s*)?(?P<mode>.+)$", "boot", "Charger mode: {mode}",
         "info", handle=_store("Device", "Mode", "mode")),
    rule("module_init", r"^Module Initiali[sz]ation\s*:\s*\[?(?P<step>.+?)\]?$", "boot", "Init: {step}"),
    rule("sd_missing", r"^(?P<who>MQTT-[A-Z]+)\s*:\s*(?P<file>\S+) not found on SD card", "storage",
         "{file} not found on SD card", "warning"),
    rule("sd_file", r"^SD Card File Initiali[sz]ation\s*:\s*(?P<msg>.+)$", "storage", "SD card: {msg}",
         handle=_sd_file),
    rule("eeprom_writes", r"^EEPROM_WRITE_COUNT\s*:\s*(?P<count>\d+)", "system", "EEPROM write count {count}", "info",
         handle=_store("Health", "EEPROM writes", "count")),
    rule("relay_count", r"^Relay Switching Count\s*:.*?(?P<count>\d+)\s*$", "charging",
         "Relay switching count {count}", "info", handle=_store("Charging", "Relay switches", "count")),
    rule("rcmu_trip", r"^Active RCMU Trip Time\s*(?P<how>.*?)\s*in ms\s*:-?\s*(?P<ms>\d+)", "charging",
         "RCMU trip time {how}: {ms} ms", "info"),
    rule("task", r"^Entering Task\s*:\s*(?P<task>\S+)", "system", "Task {task} running", "debug"),
    rule("module_fw", r"^WiFi/BLE Module Firmware Version\s*:\s*(?P<version>\S+)", "wifi",
         "Wi-Fi/BLE module firmware {version}", "info", handle=_store("Device", "Wi-Fi/BLE firmware", "version")),

    # Charging
    rule("rfid", r"^RFID\s*:\s*(?P<msg>.+)$", "charging", "RFID: {msg}", "info"),
    rule("gun_state", r"^Gun\s*(?P<gun>\d+)\s*Parameter\s*:\s*Gun State\s*->\s*(?P<state>\S+)", "charging",
         event=True, handle=_gun_state),
    rule("gun_cp", r"^Gun\s*(?P<gun>\d+)\s*Parameter\s*:\s*Gun PWM State\s*->\s*(?:STATE_)?(?P<cp>[A-F])(?P<pwm>[12])?"
                   r"(?:\s*State)?\s*$", "charging", event=True, handle=_cp_state),
    rule("gun_other", r"^Gun\s*(?P<gun>\d+)\s*Parameter\s*:\s*(?P<msg>.+)$", "charging", "Gun {gun}: {msg}"),

    # Wi-Fi status (the module conversation itself is grouped by the decoder)
    rule("wifi_rx_len", r"^WorldNetworkCommTask Receive data-length\s*:\s*(?P<bytes>\d+)", "wifi",
         "Wi-Fi/BLE module sent {bytes} bytes", "debug"),
    rule("wncomm", r"^WNCommTask\s*:\s*(?P<msg>.+)$", "network", "Wi-Fi: {msg}", handle=_wifi_status),
    rule("dns_cfg", r"^GET_DNS_CFG\s*:\s*(?P<msg>.+)$", "network", "Wi-Fi DNS: {msg}",
         handle=_store("Connectivity", "Wi-Fi DNS", "msg", "warning")),

    # Cellular data call / PPP
    rule("ppp_fsm", r"^PPP FSM\s*:\s*(?P<from>\w+)\s*\(\d+\)\s*->\s*(?P<to>\w+)\s*\(\d+\)", "network",
         "PPP {from} → {to}", handle=_ppp_fsm),
    rule("chap", r"^(?:Starting CHAP authentication|CHAP\b.*)$", "network", None, "debug", handle=_chap),
    rule("ppp_proto", r"^(?P<proto>LCP|IPCP)\b\s*(?P<msg>.*)$", "network", "{proto} {msg}", "debug"),
    rule("ppp_packet", r"^Sending (?P<what>Configure-\w+|CHAP \w+) packet\s*\((?P<bytes>\d+) bytes\)", "network",
         "PPP → {what} ({bytes} B)", "debug"),
    rule("ppp_fcs", r"^Wrong FCS detected", "network", "PPP frame failed its FCS (checksum) check", "warning"),
    rule("link_up", r"^Link is up\s*\((?P<ifname>\w+)\)", "network", "Link up ({ifname})", "ok", event=True),
    rule("ppp_up", r"^PPP UP\s*\((?P<ifname>\w+)\)\s*,\s*IP\s*=\s*(?P<ip>\S+)", "network", "PPP up on {ifname}, IP {ip}",
         "ok", event=True, handle=_ppp_up),
    rule("ppp_start", r"^PPP CONNECT STARTED\s*\((?P<ifname>\w+)\)", "network", "PPP connect started ({ifname})", "info"),
    rule("ppp_init", r"^(?:PPP initiali[sz]ation|Initiali[sz]ing PPP HDLC driver)", "network", None, "debug"),
    rule("bearer", r"^NetworkArbiter\s*:\s*active bearer\s*(?P<from>\S+)\s*->\s*(?P<to>\S+)", "network",
         "Active network {from} → {to}", event=True, handle=_bearer),
    rule("dns_resolving", r"^Resolving host name\s*(?P<host>\S+)", "network", "Resolving {host}", "info",
         handle=_dns_resolving),
    rule("dns_resolved", r"^Host name resolved to\s*(?P<ip>[\d.]+)", "network", None, "ok", handle=_dns_resolved),
    rule("dns_packet", r"^(?:Sending DNS message|DNS message received)\s*\((?P<bytes>\d+) bytes\)", "network",
         None, "debug"),
    rule("tls", r"^(?P<send>Sending\s+)?(?P<msg>ClientHello|ServerHello|HelloRetryRequest|ChangeCipherSpec|"
                r"EncryptedExtensions|CertificateRequest|CertificateVerify|Certificate|Finished|NewSessionTicket) "
                r"message(?: received)?\s*\((?P<bytes>\d+) bytes\)", "network", None, "debug", handle=_tls),
    rule("eth_mac", r"^Initiali[sz]ing STM32\w* Ethernet MAC", "network", "Ethernet MAC initialising", "info"),
    rule("eth_phy", r"^Initiali[sz]ing (?P<phy>DP\d+\w*)", "network", "Ethernet PHY {phy} initialising", "info",
         handle=_ethernet),
    rule("dhcp", r"^(?:DHCP-ENABLED|Initiali[sz]ing DHCP client|Starting DHCP client)", "network", None, "info"),

    # OCPP over WebSocket
    rule("ws_connected", r"^WebSocket\s*:\s*Connected to server", "ocpp", "WebSocket connected", "ok", event=True,
         handle=_ws_connected),
    rule("ws_closed", r"^WebSocket\s*:\s*Gracefully Closed", "ocpp", "WebSocket closed", "info", event=True,
         handle=_ws_closed),
    rule("ws_opening", r"^WebSocket\s*:\s*Opening Connection", "ocpp", "WebSocket connecting", "info"),
    rule("ws_uri", r"^WebSocket\s*:\s*APP_WS_SERVER_URI\s*:\s*(?P<uri>\S*)", "ocpp", "OCPP server {uri}", "info",
         handle=_ws_uri),
    rule("ws_name", r"^WebSocket\s*:\s*APP_WSS_SERVER_NAME\s*:\s*(?P<name>\S*)", "ocpp", "TLS server name: {name}",
         "debug"),
    rule("ws_port", r"^WebSocket\s*:\s*Port\s*:\s*(?P<port>\d+)", "ocpp", "OCPP server port {port}", "info",
         handle=_ws_port),
    rule("ws_sent", r"^WebSocket\s*:\s*Sent\s*\((?P<bytes>\d+) bytes\)", "ocpp", "WebSocket frame sent ({bytes} B)",
         "debug"),
    rule("ws_ping", r"^WS\s*:\s*PING received.*PONG sent", "ocpp", "Ping from server, pong sent", "debug"),
    rule("ws_pong", r"^WS\s*:\s*PONG received", "ocpp", "Pong from server (keep-alive OK)", "debug"),
    rule("ws_send_ping", r"^Send Ping Payload\s*:\s*(?P<payload>.*?)\)?$", "ocpp", "Ping sent", "debug"),
    rule("ws_error", r"^WS\s*:\s*receive error\s*(?P<code>\d+)\s*-?\s*(?P<rest>.*)$", "ocpp",
         "WebSocket receive error {code} - {rest}", "warning", event=True, handle=_ws_error),
    rule("ws_diag", r"^WS-DIAG\s*:\s*(?P<msg>.+)$", "ocpp", None, "info", event=True, handle=_ws_diag),
    rule("ws_dns", r"^WS\s*:\s*(?:DNS resolved and cached for|reusing cached IP for)\s*(?P<host>\S+)", "ocpp",
         None, "debug"),
    rule("ws_other", r"^(?:WS|WebSocket)\s*:\s*(?P<msg>.+)$", "ocpp", "WebSocket: {msg}"),

    # MQTT / RMS
    rule("cert_begin", r"^MQTT-CERT\s*:\s*=+\s*(?P<what>[A-Z][A-Z\- ]*?)\s*\(in use\)\s*BEGIN\s*\((?P<bytes>\d+) bytes\)",
         "mqtt", "{what} printed on the debug port ({bytes} bytes)", handle=_cert),
    rule("cert_end", r"^MQTT-CERT\s*:.*\bEND\b", "mqtt", None, "debug"),
    rule("pem", r"^-----BEGIN (?P<kind>[A-Z ]+)-----", "mqtt", "{kind} printed on the debug port", "warning"),
    rule("mqtt_tls", r"^MQTT-TLS\s*:\s*(?P<msg>.+)$", "mqtt", "MQTT TLS: {msg}", "info"),
    rule("mqtt_sep", r"^MQTT\s*:\s*=+$", "mqtt", "Separator line", "debug"),
    rule("connack", r"^MQTT\s*:\s*CONNACK received.*?returnCode\s*=\s*(?P<rc>\d+)\s*\((?P<text>[^)]*)\)", "mqtt",
         event=True, handle=_connack),
    rule("mqtt_connected", r"^MQTT\s*:\s*Connected (?:to server|successfully)", "mqtt", "MQTT connected", "ok",
         event=True, handle=_mqtt_connected),
    rule("mqtt_auth", r"^MQTT\s*:\s*(?:Auth OK|auth\.ok received)", "mqtt", "RMS authentication OK", "ok", event=True,
         handle=_mqtt_auth),
    rule("mqtt_subscribe", r"^MQTT\s*:\s*Subscribing to\s*\[(?P<topic>[^\]]+)\]?", "mqtt", "Subscribe {topic}", "info",
         handle=_mqtt_topic),
    rule("mqtt_publish", r"^MQTT\s*:\s*Publishing\s*(?P<what>.+?)\s*(?:to\s*)?\[?#?(?P<topic>rms/[^\]\s]+)\]?$", "mqtt",
         "Publish {what} → {topic}", "info", handle=_mqtt_topic),
    rule("mqtt_packet", r"^MQTT\s*:\s*(?:Sending\s+(?P<sent>\w+)\s+packet|(?P<recv>\w+)\s+packet received)\s*"
                        r"\((?P<bytes>\d+) bytes\)", "mqtt", None, "debug", handle=_mqtt_packet),
    rule("mqtt_status", r"^MQTT\s*:\s*Status published OK\s*\(#(?P<n>\d+),\s*(?P<bytes>\d+) bytes\)", "mqtt",
         "Status #{n} published to RMS ({bytes} B)", "ok"),
    rule("mqtt_rms", r"^MQTT\s*:\s*RMS boot state from EEPROM\s*:\s*(?P<state>\w+)", "mqtt", "RMS {state} at boot",
         "info", handle=_store("Connectivity", "RMS at boot", "state")),
    rule("mqtt_rx", r"^MQTT RX\s*:?$", "mqtt", "MQTT message received", "info"),
    rule("mqtt_other", r"^MQTT[\w\- ]*\s*:\s*(?P<msg>.+)$", "mqtt", "MQTT: {msg}"),
]

# ---- reply lines that update the summary (wherever they appear) ---------------------------


def _mac(text: str) -> str:
    text = text.strip('" ').upper()
    return ":".join(text[i:i + 2] for i in range(0, len(text), 2)) if re.fullmatch(r"[0-9A-F]{12}", text) else text


def _reply_creg(m: re.Match[str], state: DeviceState, key: str) -> str:
    text, tone = REG_STATUS.get(m.group("stat"), (f"status {m.group('stat')}", "warning"))
    state.set("Connectivity", key, text, tone)
    return text


def _reply_cops(m: re.Match[str], state: DeviceState) -> str:
    text = m["op"] + (f" · {ACCESS_TECH.get(m['act'] or '', 'AcT ' + str(m['act']))}" if m["act"] else "")
    state.set("Connectivity", "Operator", text)
    return text


# A reply handler updates the summary; a returned text explains the reply in the message title.
ReplyHandler = Callable[[re.Match[str], DeviceState], str | None]

REPLY_RULES: list[tuple[re.Pattern[str], ReplyHandler]] = [
    (re.compile(r'^\+QWLMAC\s*:\s*"?(?P<v>[0-9A-F]+)', re.I), lambda m, s: s.set("Device", "Wi-Fi MAC", _mac(m["v"]))),
    (re.compile(r'^\+QBLEADDR\s*:\s*"?(?P<v>[0-9A-F]+)', re.I), lambda m, s: s.set("Device", "BLE address", _mac(m["v"]))),
    (re.compile(r"^\+QVERSION\s*:\s*(?P<v>\S+)", re.I), lambda m, s: s.set("Device", "Wi-Fi/BLE firmware", m["v"])),
    (re.compile(r"^\+QSTAAPINFO\s*:\s*(?P<ssid>[^,]+)", re.I),
     lambda m, s: s.set("Connectivity", "Wi-Fi access point", m["ssid"].strip('"'))),
    (re.compile(r"^\+CPIN\s*:\s*(?P<v>.+)", re.I),
     lambda m, s: s.set("Connectivity", "SIM", m["v"], "success" if "READY" in m["v"].upper() else "warning")),
    (re.compile(r"^\+QCCID\s*:\s*(?P<v>\d+)", re.I), lambda m, s: s.set("Device", "SIM ICCID", m["v"])),
    (re.compile(r'^\+QCSQ\s*:\s*"?(?P<rat>[A-Z0-9]+)"?\s*,?\s*(?P<rest>.*)', re.I),
     lambda m, s: s.set("Connectivity", "Cellular signal", f"{m['rat']} ({m['rest']})" if m["rest"] else m["rat"])),
    (re.compile(r"^\+CREG\s*:\s*\d+\s*,\s*(?P<stat>\d+)", re.I), lambda m, s: _reply_creg(m, s, "Cellular registration")),
    (re.compile(r"^\+CGREG\s*:\s*\d+\s*,\s*(?P<stat>\d+)", re.I), lambda m, s: _reply_creg(m, s, "Packet data")),
    (re.compile(r'^\+COPS\s*:\s*\d+\s*,\s*\d+\s*,\s*"(?P<op>[^"]+)"(?:\s*,\s*(?P<act>\d+))?', re.I), _reply_cops),
    (re.compile(r"^MCC\s*:\s*(?P<mcc>\d+)\s*,\s*MNC\s*:\s*(?P<mnc>\d+)", re.I),
     lambda m, s: s.set("Connectivity", "Network code", f"MCC {m['mcc']} · MNC {m['mnc']}")),
]

# Indented detail lines that update the summary: key -> (section, label).
DETAIL_KEYS = {
    "local ip addr": ("Connectivity", "PPP IP"),
    "primary dns": ("Connectivity", "DNS"),
    "selectedversion": ("Connectivity", "TLS version"),
}
