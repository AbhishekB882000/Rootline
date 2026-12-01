"""Persistent command library: a versioned JSON file next to the app.

File shape::

    {"version": 1, "commands": [{...CommandDefinition.to_dict()...}, ...]}

Writes are atomic (temp file + replace). A missing file is seeded with the
default commands; an unreadable one is moved aside and reported, never lost.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .model import CommandDefinition

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1


def default_commands() -> list[CommandDefinition]:
    return [
        CommandDefinition(
            name="Software Version",
            description="Identify the software version of the system",
            header="10AC52",
            function="get",
            cardinality="read_only",
            data_type="string",
            string_format="dotted",
        ),
        CommandDefinition(
            name="R Phase Voltage",
            description="Read the R phase voltage",
            header="10AC0A",
            function="get",
            cardinality="read_only",
            data_type="float",
            byte_order="big",
            decimals=3,
            unit="V",
            payload_length=4,
        ),
    ]


@dataclass
class LoadResult:
    commands: list[CommandDefinition]
    warnings: list[str] = field(default_factory=list)


class CommandStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> LoadResult:
        if not self.path.exists():
            commands = default_commands()
            try:
                self.save(commands)
            except OSError as exc:
                return LoadResult(commands, [f"Could not create {self.path}: {exc}"])
            return LoadResult(commands)
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            raw = data["commands"]
            if not isinstance(raw, list):
                raise TypeError("'commands' is not a list")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            backup = self._move_aside()
            message = (f"Command file {self.path.name} is unreadable ({exc}); "
                       f"moved to {backup.name if backup else '(could not move)'} and restored defaults.")
            logger.error(message)
            return LoadResult(default_commands(), [message])

        commands: list[CommandDefinition] = []
        warnings: list[str] = []
        if data.get("version", SCHEMA_VERSION) > SCHEMA_VERSION:
            warnings.append(f"{self.path.name} was written by a newer version; unknown fields are kept.")
        for index, item in enumerate(raw):
            if not isinstance(item, dict):
                warnings.append(f"Skipped entry {index + 1}: not an object.")
                continue
            try:
                commands.append(CommandDefinition.from_dict(item))
            except TypeError as exc:
                warnings.append(f"Skipped entry {index + 1}: {exc}")
        return LoadResult(commands, warnings)

    def save(self, commands: list[CommandDefinition]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": SCHEMA_VERSION, "commands": [c.to_dict() for c in commands]}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    def _move_aside(self) -> Path | None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = self.path.with_name(f"{self.path.stem}.broken-{stamp}{self.path.suffix}")
        try:
            os.replace(self.path, backup)
        except OSError:
            return None
        return backup
