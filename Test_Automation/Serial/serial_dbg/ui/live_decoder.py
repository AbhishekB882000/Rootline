"""Live Decoder tab: every line decoded into a readable message, filterable, with a device summary.

Layout:
- summary cards (Device / Charging / Connectivity / Health) from ``MessageDecoder.state``;
- categories with live counts (tick to show, double-click for "only this one");
- message table (time, category, level, message, repeats); problems are tinted;
- detail panel for the selected message: meaning, notes, fields and the source lines.

The table is a model over the decoder's own ``Message`` objects, so a message that is
updated (an AT exchange getting its reply, a repeat) refreshes in place; a repeated one
moves to the bottom so the newest activity is always at the end.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
    Signal,
)
from PySide6.QtGui import QBrush, QColor, QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableView,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import config
from ..decode.catalog import CATEGORIES, SECTIONS, SEVERITIES, SEVERITY_LABELS, DeviceState
from ..decode.messages import Message, MessageDecoder
from .theme import TOKENS, chart_color, mono_font
from .widgets import Card, ToneLabel, field_label, make_button, muted_label, repolish

COLUMNS = ("Time", "Category", "Level", "Message", "Repeats")
TIME, CATEGORY, LEVEL, MESSAGE, REPEATS = range(len(COLUMNS))
MESSAGE_ROLE = Qt.ItemDataRole.UserRole + 1

_CATEGORY_KEYS = list(CATEGORIES)
_SEVERITY_TONE = {"debug": "muted", "info": "text", "ok": "success", "warning": "warning", "error": "danger"}
_SEVERITY_CHIP = {"debug": "neutral", "info": "info", "ok": "success", "warning": "warning", "error": "danger"}

# Level filter: (label, minimum severity, events always shown)
LEVELS = (
    ("Hide trace lines", "info", False),
    ("All lines", "debug", False),
    ("Events and problems", "warning", True),
    ("Problems only", "warning", False),
)


def category_color(key: str) -> str:
    return chart_color(_CATEGORY_KEYS.index(key)) if key in _CATEGORY_KEYS else TOKENS["muted"]


class MessageModel(QAbstractTableModel):
    def __init__(self, max_rows: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._max = max_rows
        self._rows: list[Message] = []
        self._pos: dict[int, int] = {}  # seq -> row
        self._shown_count: dict[int, int] = {}  # seq -> repeat count when last placed

    # ---- Qt model API -------------------------------------------------------------------

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section: int, orientation: Qt.Orientation,  # noqa: N802
                   role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def data(self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid():
            return None
        message = self._rows[index.row()]
        column = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if column == TIME:
                return message.received.strftime("%H:%M:%S.%f")[:-3]
            if column == CATEGORY:
                return CATEGORIES.get(message.category, message.category)
            if column == LEVEL:
                return SEVERITY_LABELS[message.severity]
            if column == MESSAGE:
                return message.title
            if column == REPEATS:
                return f"×{message.count}" if message.count > 1 else ""
        elif role == Qt.ItemDataRole.ForegroundRole:
            if column == TIME:
                return QBrush(QColor(TOKENS["muted"]))
            if column == CATEGORY:
                return QBrush(QColor(category_color(message.category)))
            return QBrush(QColor(TOKENS[_SEVERITY_TONE[message.severity]]))
        elif role == Qt.ItemDataRole.BackgroundRole:
            if message.severity == "error":
                return QBrush(QColor(TOKENS["danger_bg"]))
            if message.severity == "warning":
                return QBrush(QColor(TOKENS["warning_bg"]))
        elif role == Qt.ItemDataRole.FontRole and column == TIME:
            return mono_font(12)
        elif role == Qt.ItemDataRole.ToolTipRole and column == MESSAGE:
            return "\n".join(message.lines[-12:])
        elif role == MESSAGE_ROLE:
            return message
        return None

    # ---- updates --------------------------------------------------------------------------

    def message(self, row: int) -> Message:
        return self._rows[row]

    def row_of(self, seq: int) -> int | None:
        return self._pos.get(seq)

    def clear(self) -> None:
        self.beginResetModel()
        self._rows.clear()
        self._pos.clear()
        self._shown_count.clear()
        self.endResetModel()

    def refresh_all(self) -> None:
        if self._rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._rows) - 1, len(COLUMNS) - 1))

    def apply(self, messages: list[Message]) -> None:
        for message in messages:
            row = self._pos.get(message.seq)
            if message.removed:
                if row is not None:
                    self._remove(row)
                continue
            if row is None:
                self._append(message)
            elif message.count != self._shown_count.get(message.seq) and row != len(self._rows) - 1:
                self._remove(row)  # repeated: move it to the end, where the activity is
                self._append(message)
            else:
                self.dataChanged.emit(self.index(row, 0), self.index(row, len(COLUMNS) - 1))
            self._shown_count[message.seq] = message.count
        self._trim()

    def _append(self, message: Message) -> None:
        row = len(self._rows)
        self.beginInsertRows(QModelIndex(), row, row)
        self._rows.append(message)
        self._pos[message.seq] = row
        self.endInsertRows()

    def _remove(self, row: int) -> None:
        self.beginRemoveRows(QModelIndex(), row, row)
        message = self._rows.pop(row)
        self._pos.pop(message.seq, None)
        self._shown_count.pop(message.seq, None)
        for index in range(row, len(self._rows)):
            self._pos[self._rows[index].seq] = index
        self.endRemoveRows()

    def _trim(self) -> None:
        excess = len(self._rows) - self._max
        if excess <= 0:
            return
        excess += self._max // 10  # trim in chunks, not one row per update
        self.beginRemoveRows(QModelIndex(), 0, excess - 1)
        for message in self._rows[:excess]:
            self._shown_count.pop(message.seq, None)
        del self._rows[:excess]
        self._pos = {m.seq: i for i, m in enumerate(self._rows)}
        self.endRemoveRows()


class MessageFilter(QSortFilterProxyModel):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.categories: set[str] = set(CATEGORIES)
        self.min_severity = "info"
        self.events_too = False
        self.text = ""

    def update(self) -> None:
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex | QPersistentModelIndex) -> bool:  # noqa: N802
        model = self.sourceModel()
        assert isinstance(model, MessageModel)
        message = model.message(source_row)
        if message.category not in self.categories:
            return False
        level_ok = SEVERITIES.index(message.severity) >= SEVERITIES.index(self.min_severity)
        if not (level_ok or (self.events_too and message.event)):
            return False
        if self.text:
            haystack = " ".join([message.title, *message.fields.values(), *message.lines]).lower()
            return all(word in haystack for word in self.text.lower().split())
        return True


class ElidedLabel(QLabel):
    """One-line label that ends in "…" when it doesn't fit; the full text is in the tooltip."""

    def __init__(self, object_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._full = ""

    def set_full_text(self, text: str) -> None:
        if text != self._full:
            self._full = text
            self.setToolTip(text)
            self._elide()

    def full_text(self) -> str:
        return self._full

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        self.setText(self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, max(self.width(), 40)))


class SummaryCard(QFrame):
    """One section of the device summary: key / value rows, coloured by tone."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(6)
        outer.addWidget(field_label(title, "CardTitle"))
        holder = QWidget()
        holder.setObjectName("Page")
        self._holder = holder
        self._grid = QGridLayout(holder)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(10)
        self._grid.setVerticalSpacing(3)
        self._grid.setColumnStretch(1, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(holder)
        outer.addWidget(scroll, 1)
        self._empty = muted_label("Nothing received yet.")
        self._grid.addWidget(self._empty, 0, 0, 1, 2)
        self._grid.setRowStretch(999, 1)  # rows stay at the top
        self._rows: dict[str, tuple[QLabel, ElidedLabel]] = {}

    def show_values(self, values: dict[str, tuple[str, str]]) -> None:
        self._empty.setVisible(not values)
        added = False
        for key, (value, tone) in values.items():
            row = self._rows.get(key)
            if row is None:
                name = field_label(key, "FieldKey")
                text = ElidedLabel("SummaryValue")
                index = len(self._rows) + 1
                self._grid.addWidget(name, index, 0)
                self._grid.addWidget(text, index, 1)
                row = self._rows[key] = (name, text)
                added = True
            label = row[1]
            label.set_full_text(value)
            if label.property("tone") != tone:
                label.setProperty("tone", tone)
                repolish(label)
        if added:
            # The scroll area must scroll, not squeeze the rows together: pin the holder to its rows' height.
            row_height = max(self.fontMetrics().height(), 16) + self._grid.verticalSpacing()
            self._holder.setMinimumHeight(row_height * (len(self._rows) + 1))

    def clear(self) -> None:
        for name, value in self._rows.values():
            self._grid.removeWidget(name)
            self._grid.removeWidget(value)
            name.deleteLater()
            value.deleteLater()
        self._rows.clear()
        self._holder.setMinimumHeight(0)
        self._empty.show()


class DetailPanel(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        self._title = field_label("Select a message", "CardTitle")
        self._title.setWordWrap(True)
        self._title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._title)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        self._category = ToneLabel("Chip", "", "accent")
        self._level = ToneLabel("Chip", "", "neutral")
        chips.addWidget(self._category)
        chips.addWidget(self._level)
        chips.addStretch(1)
        layout.addLayout(chips)
        self._meta = muted_label("Click a row to see what it means, its fields and the lines it came from.")
        self._meta.setWordWrap(True)
        layout.addWidget(self._meta)
        self._notes = field_label("", "DetailNotes")
        self._notes.setWordWrap(True)
        self._notes.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._notes)
        self._fields = QTreeWidget()
        self._fields.setColumnCount(2)
        self._fields.setHeaderLabels(["Field", "Value"])
        self._fields.setRootIsDecorated(False)
        self._fields.setAlternatingRowColors(True)
        self._fields.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._fields.header().setStretchLastSection(True)
        layout.addWidget(self._fields, 3)
        layout.addWidget(field_label("Source lines", "FieldKey"))
        self._source = QPlainTextEdit()
        self._source.setObjectName("RawLog")
        self._source.setReadOnly(True)
        self._source.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        layout.addWidget(self._source, 2)
        self.seq: int | None = None
        self._category.hide()
        self._level.hide()
        self._notes.hide()

    def show_message(self, message: Message | None) -> None:
        if message is None:
            self.seq = None
            self._title.setText("Select a message")
            self._meta.setText("Click a row to see what it means, its fields and the lines it came from.")
            self._category.hide()
            self._level.hide()
            self._notes.hide()
            self._fields.clear()
            self._source.clear()
            return
        self.seq = message.seq
        self._title.setText(message.title)
        self._category.set_tone(CATEGORIES.get(message.category, message.category), "accent")
        self._level.set_tone(SEVERITY_LABELS[message.severity], _SEVERITY_CHIP[message.severity])
        self._category.show()
        self._level.show()
        meta = f"Received {message.received:%d-%m-%Y %H:%M:%S.%f}"[:-3]
        if message.count > 1 and message.last is not None:
            meta += f" · repeated {message.count}× · last at {message.last:%H:%M:%S}"
        if message.event:
            meta += " · event"
        self._meta.setText(meta)
        self._notes.setText("\n".join(f"• {note}" for note in message.notes))
        self._notes.setVisible(bool(message.notes))
        self._fields.clear()
        for key, value in message.fields.items():
            item = QTreeWidgetItem([key, value])
            item.setToolTip(1, value)
            self._fields.addTopLevelItem(item)
        self._source.setPlainText("\n".join(message.lines))


class LiveDecoderView(QWidget):
    pop_requested = Signal()  # open in its own window, or dock back when already popped out

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._cards = {section: SummaryCard(section) for section in SECTIONS}
        summary = QWidget()
        summary.setObjectName("Page")
        summary_layout = QHBoxLayout(summary)
        summary_layout.setContentsMargins(0, 0, 0, 10)
        summary_layout.setSpacing(10)
        for card in self._cards.values():
            summary_layout.addWidget(card, 1)

        self._model = MessageModel(config.DECODER_MAX_ROWS, self)
        self._filter = MessageFilter(self)
        self._filter.setSourceModel(self._model)
        self._detail = DetailPanel()

        board = Card("Live Decoder", "Every received line decoded into plain words. Problems are tinted; "
                     "repeats are counted, not listed again. Secrets are masked on screen.")
        self._shown = muted_label("")
        board.header.addWidget(self._shown, 0, Qt.AlignmentFlag.AlignTop)
        self._pop = make_button("⧉  Pop out", "secondary", "Open the Live Decoder in its own window")
        self._pop.clicked.connect(self.pop_requested)
        board.header.addWidget(self._pop, 0, Qt.AlignmentFlag.AlignTop)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self._level = QComboBox()
        for label, _minimum, _events in LEVELS:
            self._level.addItem(label)
        self._level.setToolTip("Trace lines are routine chatter (pings, heartbeats, packet sizes, clock ticks).")
        self._level.currentIndexChanged.connect(self._on_level)
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search messages, fields and source lines…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._on_search)
        self._follow = QCheckBox("Follow")
        self._follow.setChecked(True)
        self._follow.setToolTip("Keep the newest message in view")
        self._follow.toggled.connect(lambda on: on and self._table.scrollToBottom())
        toolbar.addWidget(self._level)
        toolbar.addWidget(self._search, 1)
        toolbar.addWidget(self._follow)
        board.body.addLayout(toolbar)

        self._categories = QListWidget()
        self._categories.setObjectName("CategoryList")
        self._categories.setToolTip("Tick the categories to show. Double-click one to show only that one.")
        for key, label in CATEGORIES.items():
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self._categories.addItem(item)
        self._categories.itemChanged.connect(self._on_categories)
        self._categories.itemDoubleClicked.connect(self._only_category)
        self._categories.setMinimumWidth(170)
        self._categories.setMaximumWidth(220)
        self._all = make_button("Show all", "ghost", "Show every category")
        self._all.clicked.connect(self._show_all)
        side = QWidget()
        side.setObjectName("Page")
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.setSpacing(4)
        side_layout.addWidget(self._categories, 1)
        side_layout.addWidget(self._all, 0, Qt.AlignmentFlag.AlignLeft)

        self._table = QTableView()
        self._table.setModel(self._filter)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table.setWordWrap(False)
        self._table.setShowGrid(False)
        self._table.verticalHeader().hide()
        self._table.verticalHeader().setDefaultSectionSize(24)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(MESSAGE, QHeaderView.ResizeMode.Stretch)
        for column, width in ((TIME, 108), (CATEGORY, 140), (LEVEL, 80), (REPEATS, 70)):
            self._table.setColumnWidth(column, width)
        self._table.selectionModel().currentRowChanged.connect(self._on_select)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(side)
        split.addWidget(self._table)
        split.addWidget(self._detail)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 3)
        split.setStretchFactor(2, 2)
        split.setSizes([180, 760, 400])
        board.body.addWidget(split, 1)

        outer = QSplitter(Qt.Orientation.Vertical)
        outer.addWidget(summary)
        outer.addWidget(board)
        outer.setStretchFactor(0, 0)
        outer.setStretchFactor(1, 1)
        outer.setSizes([210, 640])
        root.addWidget(outer, 1)
        self._state_revision = -1
        self._problems = (0, 0)  # errors, warnings
        self._update_shown()

    # ---- public ---------------------------------------------------------------------------

    def set_popped_out(self, popped: bool) -> None:
        self._pop.setText("⇲  Dock" if popped else "⧉  Pop out")
        self._pop.setToolTip("Put the Live Decoder back in the main window" if popped
                             else "Open the Live Decoder in its own window")

    def apply(self, messages: list[Message], decoder: MessageDecoder) -> None:
        if messages:
            self._model.apply(messages)
            if self._detail.seq is not None and any(m.seq == self._detail.seq for m in messages):
                row = self._model.row_of(self._detail.seq)
                self._detail.show_message(self._model.message(row) if row is not None else None)
            if self._follow.isChecked():
                self._table.scrollToBottom()
            self._update_counts(decoder)
            self._update_shown()
        if decoder.state.revision != self._state_revision:
            self._state_revision = decoder.state.revision
            self._show_state(decoder.state)

    def clear(self) -> None:
        self._model.clear()
        self._detail.show_message(None)
        for card in self._cards.values():
            card.clear()
        self._state_revision = -1
        self._problems = (0, 0)
        for index in range(self._categories.count()):
            item = self._categories.item(index)
            item.setText(CATEGORIES[str(item.data(Qt.ItemDataRole.UserRole))])
        self._update_shown()

    def apply_theme(self) -> None:
        self._model.refresh_all()
        self._color_categories()

    # ---- internals ------------------------------------------------------------------------

    def _show_state(self, state: DeviceState) -> None:
        for section, card in self._cards.items():
            card.show_values(state.values[section])

    def _update_counts(self, decoder: MessageDecoder) -> None:
        self._categories.blockSignals(True)
        for index in range(self._categories.count()):
            item = self._categories.item(index)
            key = str(item.data(Qt.ItemDataRole.UserRole))
            count = decoder.counts.get(key, 0)
            item.setText(f"{CATEGORIES[key]}  ({count:,})" if count else CATEGORIES[key])
        self._categories.blockSignals(False)
        self._color_categories()
        self._problems = (decoder.severity_counts["error"], decoder.severity_counts["warning"])

    def _color_categories(self) -> None:
        self._categories.blockSignals(True)
        for index in range(self._categories.count()):
            item = self._categories.item(index)
            item.setForeground(QBrush(QColor(category_color(str(item.data(Qt.ItemDataRole.UserRole))))))
        self._categories.blockSignals(False)

    def _update_shown(self) -> None:
        total, shown = self._model.rowCount(), self._filter.rowCount()
        errors, warnings = self._problems
        text = f"{shown:,} of {total:,} shown" if shown != total else f"{total:,} messages"
        if errors or warnings:
            text += f" · {errors} errors · {warnings} warnings"
        self._shown.setText(text)

    def _on_level(self, index: int) -> None:
        _label, minimum, events = LEVELS[index]
        self._filter.min_severity, self._filter.events_too = minimum, events
        self._refilter()

    def _on_search(self, text: str) -> None:
        self._filter.text = text.strip()
        self._refilter()

    def _on_categories(self, _item: QListWidgetItem) -> None:
        chosen = set()
        for index in range(self._categories.count()):
            item = self._categories.item(index)
            if item.checkState() == Qt.CheckState.Checked:
                chosen.add(str(item.data(Qt.ItemDataRole.UserRole)))
        self._filter.categories = chosen
        self._refilter()

    def _only_category(self, only: QListWidgetItem) -> None:
        self._set_checked(lambda item: item is only)

    def _show_all(self) -> None:
        self._set_checked(lambda _item: True)

    def _set_checked(self, rule: Callable[[QListWidgetItem], bool]) -> None:
        self._categories.blockSignals(True)
        for index in range(self._categories.count()):
            item = self._categories.item(index)
            item.setCheckState(Qt.CheckState.Checked if rule(item) else Qt.CheckState.Unchecked)
        self._categories.blockSignals(False)
        self._on_categories(self._categories.item(0))

    def _refilter(self) -> None:
        self._filter.update()
        self._update_shown()
        if self._follow.isChecked():
            self._table.scrollToBottom()

    def _on_select(self, current: QModelIndex, _previous: QModelIndex) -> None:
        if not current.isValid():
            return
        message = self._filter.data(current, MESSAGE_ROLE)
        self._detail.show_message(message if isinstance(message, Message) else None)
