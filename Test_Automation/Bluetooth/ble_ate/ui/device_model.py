"""Table model for discovered devices, plus a filter/sort proxy."""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
)
from PySide6.QtGui import QColor, QFont

from ..models import DeviceInfo
from .theme import TOKENS, mono_font

SORT_ROLE = Qt.ItemDataRole.UserRole + 1

ModelIndex = QModelIndex | QPersistentModelIndex


class DeviceTableModel(QAbstractTableModel):
    NAME, ADDRESS, RSSI = range(3)
    HEADERS = ("DEVICE NAME", "ADDRESS", "RSSI")

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._rows: list[DeviceInfo] = []
        self._row_of: dict[str, int] = {}
        self._mono = mono_font()
        self._italic = QFont()
        self._italic.setItalic(True)
        self._muted = QColor(TOKENS["muted"])

    # ---- Qt model API -----------------------------------------------------

    def rowCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section: int, orientation: Qt.Orientation,
                   role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return self.HEADERS[section]
            if role == Qt.ItemDataRole.TextAlignmentRole and section == self.RSSI:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def data(self, index: ModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid():
            return None
        device = self._rows[index.row()]
        column = index.column()

        if role == Qt.ItemDataRole.DisplayRole:
            if column == self.NAME:
                return device.display_name
            if column == self.ADDRESS:
                return device.address
            return "—" if device.rssi is None else f"{device.rssi} dBm"
        if role == SORT_ROLE:
            if column == self.NAME:
                # Named devices first, then alphabetical.
                return ("0" if device.name else "1") + device.name.lower()
            if column == self.ADDRESS:
                return device.address
            return -999 if device.rssi is None else device.rssi
        if role == Qt.ItemDataRole.FontRole:
            if column == self.ADDRESS:
                return self._mono
            if column == self.NAME and not device.name:
                return self._italic
        if role == Qt.ItemDataRole.ForegroundRole and column == self.NAME and not device.name:
            return self._muted
        if role == Qt.ItemDataRole.TextAlignmentRole and column == self.RSSI:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{device.display_name}\n{device.address}"
        return None

    # ---- mutation -----------------------------------------------------------

    def upsert(self, device: DeviceInfo) -> None:
        row = self._row_of.get(device.address)
        if row is None:
            row = len(self._rows)
            self.beginInsertRows(QModelIndex(), row, row)
            self._rows.append(device)
            self._row_of[device.address] = row
            self.endInsertRows()
            return
        current = self._rows[row]
        # Some adverts omit the name (it arrives in the scan response); keep the known one.
        if not device.name and current.name:
            device = replace(device, name=current.name)
        if device == current:
            return
        self._rows[row] = device
        self.dataChanged.emit(self.index(row, 0), self.index(row, len(self.HEADERS) - 1))

    def clear(self) -> None:
        self.beginResetModel()
        self._rows.clear()
        self._row_of.clear()
        self.endResetModel()

    def device_at(self, row: int) -> DeviceInfo:
        return self._rows[row]


class DeviceFilterProxy(QSortFilterProxyModel):
    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.setSortRole(SORT_ROLE)
        self.setDynamicSortFilter(True)
        self._text = ""
        self._named_only = False

    def set_text(self, text: str) -> None:
        self._text = text.strip().lower()
        self.invalidateFilter()

    def set_named_only(self, named_only: bool) -> None:
        self._named_only = named_only
        self.invalidateFilter()

    def device_at(self, proxy_row: int) -> DeviceInfo:
        source_row = self.mapToSource(self.index(proxy_row, 0)).row()
        return self._source().device_at(source_row)

    def filterAcceptsRow(self, source_row: int, source_parent: ModelIndex) -> bool:
        device = self._source().device_at(source_row)
        if self._named_only and not device.name:
            return False
        if self._text and self._text not in device.name.lower() \
                and self._text not in device.address.lower():
            return False
        return True

    def _source(self) -> DeviceTableModel:
        source = self.sourceModel()
        assert isinstance(source, DeviceTableModel)
        return source
