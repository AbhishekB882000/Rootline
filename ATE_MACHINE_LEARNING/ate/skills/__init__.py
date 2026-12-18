"""Layer 2: skills. One small action per link, with its time and value.

skills = Skills(bench)
skills.io.set_cp("9V")
mode = skills.ble.read_mode()
sent = skills.methods.run("start", "cms")
"""

from __future__ import annotations

from typing import Any

from ..connections import Bench
from . import settings
from .base import Observation, Sent, SkillUnavailable, Watch
from .charger import BleSkills, CmsSkills, RfidSkills, RmsSkills
from .methods import Method, Methods
from .station import (
    DsoSkills,
    ExtMeterSkills,
    IntMeterSkills,
    IoCardSkills,
    LoadSkills,
    MainsSkills,
    UartSkills,
)


class Skills:
    def __init__(self, bench: Bench, cfg: dict[str, Any] | None = None) -> None:
        cfg = cfg if cfg is not None else settings.load()
        self.ble = BleSkills(bench, cfg)
        self.cms = CmsSkills(bench, cfg)
        self.rms = RmsSkills(bench, cfg)
        self.rfid = RfidSkills(bench, cfg)
        self.io = IoCardSkills(bench, cfg)
        self.meter = ExtMeterSkills(bench, cfg)
        self.int_meter = IntMeterSkills(bench, cfg)
        self.load = LoadSkills(bench, cfg)
        self.dso = DsoSkills(bench, cfg)
        self.uart = UartSkills(bench, cfg)
        self.mains = MainsSkills(bench, cfg)
        self.methods = Methods(
            bench,
            cfg,
            {
                ("start", "ble"): self.ble.start,
                ("start", "cms"): self.cms.start,
                ("start", "rfid"): self.rfid.start,
                ("stop", "ble"): self.ble.stop,
                ("stop", "cms"): self.cms.stop,
                ("reset", "ble"): self.ble.reset,
                ("reset", "cms"): self.cms.reset,
                ("reset", "rms"): self.rms.reset,
                ("power_cut", "mains"): self.mains.power_cut,
            },
        )


__all__ = [
    "Method",
    "Methods",
    "Observation",
    "Sent",
    "SkillUnavailable",
    "Skills",
    "Watch",
    "settings",
]
