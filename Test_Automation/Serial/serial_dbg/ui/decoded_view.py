"""Decoded blocks ("Step 2"): every block and field as decoded, refreshed in place."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTreeWidget, QTreeWidgetItem, QWidget

from .. import params
from ..decode.blocks import Block, DecodeStats
from .theme import TOKENS
from .widgets import Card, make_button, muted_label

COLUMNS = ("Block / field", "Value", "Unit", "Raw", "Received", "Status")
NAME, VALUE, UNIT, RAW, RECEIVED, STATUS = range(len(COLUMNS))

# Units from the dashboard parameter map (only for fields it names).
_UNITS = {(s.block, s.key): p.unit for p in (*params.TEMPERATURES, *params.ELECTRICAL) for s in p.sources}
_UNITS.update({(s.block, s.key): p.unit for p, _meaning in params.SLOPE_FIELDS for s in p.sources})
_UNITS.update({(params.HEAP_TOTAL.block, k): "bytes" for k in ("total", "used", "free", "min_ever_free")})
_UNITS.update({(params.DERATE, key): unit for _label, key, unit in params.DERATE_COLUMNS if unit})
_UNITS.update({(params.DERATE, "from"): "A", (params.DERATE, "to"): "A"})  # "DERATE 30->29 A"


class DecodedView(Card):
    pop_requested = Signal()  # open in its own window, or dock back when already popped out

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Decoded Blocks",
                         "Each block is decoded as it arrives; the newest one is highlighted. "
                         "Lines cut by another task's output are joined back.", parent)
        self._stats = muted_label("")
        self.header.addWidget(self._stats)
        self._pop = make_button("⧉  Pop out", "secondary", "Open Decoded Blocks in its own window")
        self._pop.clicked.connect(self.pop_requested)
        self.header.addWidget(self._pop, 0, Qt.AlignmentFlag.AlignTop)
        self._tree = QTreeWidget()
        self._tree.setColumnCount(len(COLUMNS))
        self._tree.setHeaderLabels(list(COLUMNS))
        self._tree.setAlternatingRowColors(True)
        self._tree.setUniformRowHeights(True)
        self._tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = self._tree.header()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        for column, width in ((NAME, 220), (VALUE, 110), (UNIT, 60), (RAW, 150), (RECEIVED, 110)):
            self._tree.setColumnWidth(column, width)
        self.body.addWidget(self._tree, 1)
        self._items: dict[str, QTreeWidgetItem] = {}
        self._counts: dict[str, int] = {}
        self._seqs: dict[str, int] = {}
        self._latest: QTreeWidgetItem | None = None

    def set_popped_out(self, popped: bool) -> None:
        self._pop.setText("⇲  Dock" if popped else "⧉  Pop out")
        self._pop.setToolTip("Put Decoded Blocks back in the main window" if popped
                             else "Open Decoded Blocks in its own window")

    def apply_theme(self) -> None:
        for item in self._items.values():
            ok = item.text(STATUS) == "OK"
            item.setForeground(STATUS, QBrush(QColor(TOKENS["success" if ok else "warning"])))
        latest, self._latest = self._latest, None
        if latest is not None:
            self._mark_latest(latest)

    def clear(self) -> None:
        self._tree.clear()
        self._items.clear()
        self._counts.clear()
        self._seqs.clear()
        self._latest = None

    def update_blocks(self, blocks: list[Block], stats: DecodeStats) -> None:
        for block in blocks:
            self._show(block)
        if blocks:
            self._mark_latest(self._items[blocks[-1].name])
        self._stats.setText(f"{stats.lines:,} lines · {stats.blocks:,} blocks · {stats.continuations} rejoined · "
                            f"{stats.malformed} malformed · {stats.unknown} unrecognised")

    def _show(self, block: Block) -> None:
        item = self._items.get(block.name)
        if item is None:
            item = QTreeWidgetItem([block.name])
            item.setFont(NAME, _bold())
            # Blocks sorted by name; fields stay in the order the firmware sends them.
            names = [self._tree.topLevelItem(i).text(NAME) for i in range(self._tree.topLevelItemCount())]
            self._tree.insertTopLevelItem(sum(name < block.name for name in names), item)
            item.setExpanded(True)
            self._items[block.name] = item
        if self._seqs.get(block.name) != block.seq:
            self._seqs[block.name] = block.seq
            self._counts[block.name] = self._counts.get(block.name, 0) + 1
        item.setText(VALUE, f"#{self._counts[block.name]:,}")
        item.setText(RECEIVED, block.received.strftime("%H:%M:%S.%f")[:-3])
        item.setText(STATUS, "OK" if block.complete else "; ".join(block.issues))
        item.setForeground(STATUS, QBrush(QColor(TOKENS["success" if block.complete else "warning"])))
        item.setToolTip(NAME, "\n".join(block.source))

        # Rebuild children only when the field set changed; otherwise update in place.
        keys = list(block.fields)
        if [item.child(i).text(NAME) for i in range(item.childCount())] != keys:
            item.takeChildren()
            for key in keys:
                item.addChild(QTreeWidgetItem([key]))
        for index, f in enumerate(block.fields.values()):
            child = item.child(index)
            child.setText(VALUE, f"{f.number:g}" if f.number is not None else f.raw)
            child.setText(UNIT, _UNITS.get((block.name, f.key), ""))
            child.setText(RAW, f.raw)
            child.setText(RECEIVED, block.received.strftime("%H:%M:%S.%f")[:-3])
            child.setText(STATUS, "not available" if f.unavailable else "" if f.raw else "no value")
        if block.device_time is not None:
            item.setText(RAW, block.device_time.strftime("%d-%m-%Y %H:%M:%S.%f")[:-3])

    def _mark_latest(self, item: QTreeWidgetItem) -> None:
        if self._latest is item:
            return
        if self._latest is not None:
            for column in range(len(COLUMNS)):
                if column != STATUS:
                    self._latest.setBackground(column, QBrush())
        for column in range(len(COLUMNS)):
            if column != STATUS:
                item.setBackground(column, QBrush(QColor(TOKENS["accent_soft"])))
        self._latest = item


def _bold() -> QFont:
    font = QFont()
    font.setBold(True)
    return font
