"""Groups a meter's registers into as few reads as the meter allows (pure).

Registers with the same function code and polling group are merged into one read when they
are consecutive (or separated by at most ``max_gap`` registers the documentation says are
readable), up to ``max_per_read`` registers. Blocks are ordered by read priority, then
address. A block the meter refuses with "illegal data address" is split into one read per
register (``split``), so one unsupported register can't hide the others.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..config.loader import Register


@dataclass(frozen=True)
class Block:
    function_code: int
    address: int
    count: int
    registers: tuple[Register, ...]
    priority: int

    @property
    def key(self) -> tuple[int, int, int]:
        return (self.function_code, self.address, self.count)

    def words(self, words: list[int], register: Register) -> list[int]:
        offset = register.address - self.address
        return words[offset:offset + register.register_count]


def plan(registers: list[Register] | tuple[Register, ...], max_per_read: int, max_gap: int = 0) -> list[Block]:
    active = sorted((r for r in registers if r.enabled and r.available),
                    key=lambda r: (r.function_code, r.polling_group, r.address))
    blocks: list[Block] = []
    current: list[Register] = []

    def close() -> None:
        if current:
            start = current[0].address
            end = max(r.end for r in current)
            blocks.append(Block(current[0].function_code, start, end - start, tuple(current),
                                min(r.read_priority for r in current)))
            current.clear()

    for reg in active:
        if current:
            first = current[0]
            end = max(r.end for r in current)
            same = reg.function_code == first.function_code and reg.polling_group == first.polling_group
            gap_ok = 0 <= reg.address - end <= max_gap or reg.address < end
            fits = max(end, reg.end) - first.address <= max_per_read
            if not (same and gap_ok and fits):
                close()
        current.append(reg)
    close()
    return sorted(blocks, key=lambda b: (b.priority, b.function_code, b.address))


def split(block: Block) -> list[Block]:
    """One read per register of ``block``."""
    return [Block(r.function_code, r.address, r.register_count, (r,), r.read_priority) for r in block.registers]
