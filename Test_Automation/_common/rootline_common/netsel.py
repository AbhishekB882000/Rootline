"""Which network address a CSMS listens on [B5-003, B6-002].

The two CSMS servers (the OCPP tool and EVAC's mock CSMS) are the only Rootline servers a
charger has to reach from another device. They listen on the bench network adapter chosen in
their settings (``config.json`` ``network.csmsAdapterIp``), never on every network unless the
user ticks "Allow all networks" (``network.allowAllInterfaces``). Every other server is
loopback-only.

``list_adapters()`` uses Windows' GetAdaptersAddresses through ctypes, so no extra package is
needed (each tool's lock stays as it is). Elsewhere it falls back to the resolver, which gives
addresses but no names.
"""
from __future__ import annotations

import ctypes
import logging
import socket
import sys
from typing import Any, Iterable

from . import config
from .errors import ConfigError

log = logging.getLogger("rootline.netsel")

LOOPBACK = "127.0.0.1"
ALL_NETWORKS = "0.0.0.0"  # reviewed-bind: the constant, used only when the user allows it
FIX = "Choose the bench network adapter in the CSMS settings"
ALL_NETWORKS_WARNING = ("Listening on ALL networks: any device on any network this PC is on can "
                        "reach the CSMS. Untick 'Allow all networks' when the test is done.")

Adapter = dict[str, Any]


# ----------------------------------------------------------------------------- adapters
def list_adapters() -> list[Adapter]:
    """``[{name, ip, is_up}]``: one entry per IPv4 address of a network adapter (no loopback)."""
    if sys.platform == "win32":
        try:
            return _windows_adapters()
        except OSError as exc:
            log.warning("GetAdaptersAddresses failed (%s): adapter names are not shown", exc)
    return _resolver_adapters()


def _resolver_adapters() -> list[Adapter]:
    found: list[Adapter] = []
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        infos = []
    for info in infos:
        ip = str(info[4][0])
        if not ip.startswith("127.") and all(a["ip"] != ip for a in found):
            found.append({"name": "", "ip": ip, "is_up": True})
    return found


class _SockAddr(ctypes.Structure):
    _fields_ = [("sa_family", ctypes.c_ushort), ("sa_data", ctypes.c_ubyte * 14)]


class _SocketAddress(ctypes.Structure):
    _fields_ = [("lpSockaddr", ctypes.POINTER(_SockAddr)), ("iSockaddrLength", ctypes.c_int)]


class _Unicast(ctypes.Structure):
    pass


_Unicast._fields_ = [("Length", ctypes.c_ulong), ("Flags", ctypes.c_ulong),
                     ("Next", ctypes.POINTER(_Unicast)), ("Address", _SocketAddress)]


class _Adapter(ctypes.Structure):
    pass


# Only the leading fields are declared: the buffer is Windows', and nothing past OperStatus is read.
_Adapter._fields_ = [
    ("Length", ctypes.c_ulong), ("IfIndex", ctypes.c_ulong), ("Next", ctypes.POINTER(_Adapter)),
    ("AdapterName", ctypes.c_char_p), ("FirstUnicastAddress", ctypes.POINTER(_Unicast)),
    ("FirstAnycastAddress", ctypes.c_void_p), ("FirstMulticastAddress", ctypes.c_void_p),
    ("FirstDnsServerAddress", ctypes.c_void_p), ("DnsSuffix", ctypes.c_wchar_p),
    ("Description", ctypes.c_wchar_p), ("FriendlyName", ctypes.c_wchar_p),
    ("PhysicalAddress", ctypes.c_ubyte * 8), ("PhysicalAddressLength", ctypes.c_ulong),
    ("Flags", ctypes.c_ulong), ("Mtu", ctypes.c_ulong), ("IfType", ctypes.c_ulong),
    ("OperStatus", ctypes.c_int),
]

_AF_INET = 2
_SKIP = 0x0002 | 0x0004 | 0x0008  # GAA_FLAG_SKIP_ANYCAST | _MULTICAST | _DNS_SERVER
_ERROR_BUFFER_OVERFLOW = 111
_IF_TYPE_LOOPBACK = 24
_OPER_UP = 1


def _windows_adapters() -> list[Adapter]:
    get = ctypes.windll.iphlpapi.GetAdaptersAddresses  # type: ignore[attr-defined]
    size = ctypes.c_ulong(16 * 1024)
    for _ in range(4):
        buffer = ctypes.create_string_buffer(size.value)
        result = get(_AF_INET, _SKIP, None, buffer, ctypes.byref(size))
        if result != _ERROR_BUFFER_OVERFLOW:
            break
    if result != 0:
        raise OSError(result, f"GetAdaptersAddresses returned {result}")
    found: list[Adapter] = []
    node = ctypes.cast(buffer, ctypes.POINTER(_Adapter))
    while node:
        adapter = node.contents
        if adapter.IfType != _IF_TYPE_LOOPBACK:
            unicast = adapter.FirstUnicastAddress
            while unicast:
                sa = unicast.contents.Address.lpSockaddr
                if sa and sa.contents.sa_family == _AF_INET:
                    ip = ".".join(str(b) for b in sa.contents.sa_data[2:6])
                    found.append({"name": adapter.FriendlyName or adapter.Description or "",
                                  "ip": ip, "is_up": adapter.OperStatus == _OPER_UP})
                unicast = unicast.contents.Next
        node = adapter.Next
    return found


def describe(adapter: Adapter) -> str:
    """'Ethernet 2 (192.168.1.20)' for a list; '(not connected)' when the adapter is down."""
    name = adapter.get("name") or "Network adapter"
    down = "" if adapter.get("is_up") else ", not connected"
    return f"{name} ({adapter['ip']}{down})"


# ----------------------------------------------------------------------------- the bind address
def network_settings(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    net = (cfg if cfg is not None else config.load()).get("network") or {}
    return {"csmsBind": net.get("csmsBind", "adapter"), "csmsAdapterIp": net.get("csmsAdapterIp"),
            "allowAllInterfaces": bool(net.get("allowAllInterfaces"))}


def csms_bind(net_mode: str | None = None, *, preferred_ip: str | None = None,
              cfg: dict[str, Any] | None = None, adapters: Iterable[Adapter] | None = None) -> str:
    """The address a CSMS listens on.

    - ``net_mode == "sim"``: 127.0.0.1 (the tunnel connects locally).
    - ``allowAllInterfaces`` (or ``csmsBind == "all"``): 0.0.0.0, with a warning in the log.
    - ``csmsBind == "loopback"``: 127.0.0.1 (a simulator on this PC only).
    - otherwise ``preferred_ip`` (e.g. the hotspot address a charger is given), else
      ``csmsAdapterIp``; it must be the address of an adapter that is up.

    Raises ConfigError naming ``network.csmsAdapterIp`` with the fix when there is none."""
    if net_mode == "sim":
        return LOOPBACK
    net = network_settings(cfg)
    if net["allowAllInterfaces"] or net["csmsBind"] == "all":
        log.warning(ALL_NETWORKS_WARNING)
        return ALL_NETWORKS
    if net["csmsBind"] == "loopback":
        return LOOPBACK
    up = {a["ip"] for a in (list_adapters() if adapters is None else adapters) if a.get("is_up")}
    for ip in (preferred_ip, net["csmsAdapterIp"]):
        if ip and ip in up:
            return ip
    chosen = net["csmsAdapterIp"]
    if not chosen:
        raise ConfigError("network.csmsAdapterIp", "no bench network adapter is chosen, so chargers can't connect",
                          FIX + " (it lists this PC's network adapters).")
    raise ConfigError("network.csmsAdapterIp",
                      f"{chosen} is not the address of a network adapter that is connected on this PC",
                      FIX + ", or reconnect that adapter (cable, Wi-Fi or hotspot), then try again.")


def bind_hosts(bind: str) -> list[str]:
    """The addresses to listen on: the bench adapter plus loopback (for a tunnel or a simulator
    on this PC). 0.0.0.0 already includes loopback."""
    return [bind] if bind in (LOOPBACK, ALL_NETWORKS) else [LOOPBACK, bind]


def save_network(adapter_ip: str | None, allow_all: bool) -> dict[str, Any]:
    """Save the CSMS network choice in config.json (shared by the OCPP tool and EVAC)."""
    if adapter_ip is not None and not isinstance(adapter_ip, str):
        raise ConfigError("network.csmsAdapterIp", "must be an IP address or empty")
    cfg = config.load()
    cfg["network"] = {**(cfg.get("network") or {}), "csmsBind": "adapter",
                      "csmsAdapterIp": (adapter_ip or "").strip() or None, "allowAllInterfaces": bool(allow_all)}
    config.save(cfg)
    log.info("CSMS network set: adapter %s, allow all networks %s",
             cfg["network"]["csmsAdapterIp"], cfg["network"]["allowAllInterfaces"])
    return network_settings(cfg)


def listen_line(hosts: Iterable[str], port: int, *, http: tuple[str, int] | None = None,
                allow_list: Iterable[str] | None = None, auth: str = "none") -> str:
    """The startup line B5-003 asks for:
    ``CSMS listening on ws://<addr>:<port> (http uploads <addr>:<port>); allow-list=[<ids>]; auth=<none|basic>``"""
    where = ", ".join(f"ws://{h}:{port}" for h in hosts)
    uploads = f" (http uploads {http[0]}:{http[1]})" if http else ""
    ids = "any" if allow_list is None else ", ".join(allow_list)
    return f"CSMS listening on {where}{uploads}; allow-list=[{ids}]; auth={auth}"
