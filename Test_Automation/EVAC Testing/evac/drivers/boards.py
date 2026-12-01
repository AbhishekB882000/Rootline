"""Planned in-house hardware: the EV emulator board, the RCD/leakage circuit and the IO board.
They are registered so profiles can already select them; until they exist, opening one fails
and the DriverSet falls back to the manual driver. To add one, implement the same methods as
the manual driver of that instrument (see manual.py) and replace ``NotBuilt``."""
from __future__ import annotations

from .base import NotBuilt, register


@register("ev", "emulator_board")
class EvEmulatorBoard(NotBuilt):
    pass


@register("leak", "io_board")
class LeakIoBoard(NotBuilt):
    pass


@register("io", "io_board")
class IoBoard(NotBuilt):
    pass


@register("mains", "io_board")
class MainsIoBoard(NotBuilt):
    pass
