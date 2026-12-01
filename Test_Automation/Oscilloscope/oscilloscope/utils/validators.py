"""Checks on user-entered instrument addresses (manual connect)."""
from __future__ import annotations

import ipaddress
import re

_VISA_RE = re.compile(
    r"^(USB\d*::0x[0-9A-F]{1,4}::0x[0-9A-F]{1,4}::[^:]+(::\d+)?::INSTR"
    r"|TCPIP\d*::[^:]+::(inst\d+|hislip\d+)(,\d+)?::INSTR"
    r"|TCPIP\d*::[^:]+::\d{1,5}::SOCKET"
    r"|ASRL(\d+|COM\d+|/dev/[\w/]+)::INSTR"
    r"|GPIB\d*::\d{1,2}(::\d{1,2})?::INSTR)$",
    re.IGNORECASE)


def normalise_resource(text: str) -> str:
    """A VISA resource string from what the user typed.

    Accepts full VISA strings, ``SIM``, a bare IP address (→ VXI-11 ``TCPIP0::<ip>::inst0::INSTR``)
    or ``ip:port`` (→ raw socket ``TCPIP0::<ip>::<port>::SOCKET``). Raises ValueError with a hint
    otherwise; nothing is ever connected to without the user typing or choosing it.
    """
    value = text.strip()
    if not value:
        raise ValueError("Enter a VISA address, an IP address, or choose an instrument from the list")
    if value.upper() == "SIM":
        return "SIM"
    host, _, port = value.partition(":") if value.count(":") == 1 else (value, "", "")
    try:
        ipaddress.IPv4Address(host)
        if port:
            if not port.isdigit() or not 1 <= int(port) <= 65535:
                raise ValueError(f"Port must be 1–65535, not {port!r}")
            return f"TCPIP0::{host}::{int(port)}::SOCKET"
        return f"TCPIP0::{host}::inst0::INSTR"
    except ipaddress.AddressValueError:
        pass
    if _VISA_RE.match(value):
        return value
    raise ValueError(f"{value!r} is not a VISA address. Examples: USB0::0x1AB1::0x04CE::DS1ZA000000000::INSTR, "
                     "TCPIP0::192.168.1.50::inst0::INSTR, TCPIP0::192.168.1.50::5025::SOCKET, 192.168.1.50")
