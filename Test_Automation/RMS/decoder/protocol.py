"""MQTT topics and the message types they carry."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

_BLUE = "#4C92F2"
_PINK = "#CE93D8"
_GREEN = "#4ADE80"
_AMBER = "#F4A623"
_TEAL = "#00BFA6"
_RED = "#E5484D"
_ORANGE = "#F97316"
_PURPLE = "#7C3AED"
_GREY = "#6B7280"


def _type(label: str, category: str, direction: str, color: str) -> dict:
    return {"label": label, "category": category, "dir": direction, "color": color}


MESSAGE_TYPES = {
    "auth.req": _type("Authentication Request", "auth", "dev", _BLUE),
    "auth.ok": _type("Authentication Accepted", "auth", "ser", _BLUE),
    "sysinfo.req": _type("System Info Request", "sysinfo", "ser", _PINK),
    "trig.stat": _type("Status Trigger", "status", "ser", _GREEN),
    "sysinfo.conf": _type("System Information", "sysinfo", "dev", _PINK),
    "cfg.conf": _type("Configuration Report", "settings", "dev", _AMBER),
    "status": _type("Live Charger Status", "status", "dev", _GREEN),
    "heartbeat": _type("Heartbeat", "health", "dev", _TEAL),
    "heartbeat.ok": _type("Heartbeat Ack", "health", "ser", _TEAL),
    "boot.req": _type("Boot Request", "auth", "dev", _BLUE),
    "boot.ok": _type("Boot Accepted", "auth", "ser", _BLUE),
    "config.req": _type("Configuration Request", "settings", "dev", _AMBER),
    "config.ok": _type("Configuration Accepted", "settings", "ser", _AMBER),
    "fw.req": _type("Firmware Update Request", "fwupdate", "dev", _RED),
    "fw.ok": _type("Firmware Update Accepted", "fwupdate", "ser", _RED),
    "meter.req": _type("Meter Data", "status", "dev", _GREEN),
    "event": _type("Event Notification", "event", "dev", _AMBER),
    "set.req": _type("Set Config Request", "set_req", "ser", _ORANGE),
    "set.conf": _type("Set Config Response", "set_conf", "dev", _ORANGE),
    "cfg.req": _type("Config Read Request", "cfg_req", "ser", _AMBER),
    "ctrl.req": _type("Remote Control Request", "ctrl", "ser", _PURPLE),
    "ctrl.conf": _type("Remote Control Confirmation", "ctrl", "dev", _PURPLE),
}

_DIRECTIONS = {"dev": "Device → RMS Server", "ser": "RMS Server → Device"}
_TOPIC = re.compile(r"^rms/(dev|ser)/([^/]+)/([^/|]+)\|([^/]+)/(.+)$")


@dataclass
class TopicInfo:
    source: str = ""
    charger_type: str = ""
    serial: str = ""
    mac: str = ""
    msg_type: str = ""
    direction: str = ""
    label: str = "Unknown topic"
    category: str = "unknown"
    color: str = _GREY
    known: bool = False

    def as_dict(self) -> dict:
        return asdict(self)


def parse_topic(topic: str) -> TopicInfo:
    match = _TOPIC.match(topic or "")
    if not match:
        return TopicInfo()
    source, charger_type, serial, mac, msg_type = match.groups()
    described = MESSAGE_TYPES.get(msg_type)
    return TopicInfo(
        source=source,
        charger_type=charger_type,
        serial=serial,
        mac=mac,
        msg_type=msg_type,
        direction=_DIRECTIONS[source],
        label=described["label"] if described else msg_type,
        category=described["category"] if described else "unknown",
        color=described["color"] if described else _GREY,
        known=described is not None,
    )
