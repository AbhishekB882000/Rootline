"""Command panel: list, add / edit / delete, send once, start / stop periodic."""
from __future__ import annotations

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from command_scheduler import Command

BUTTON_PADDING = 28


class CommandEditDialog(QDialog):
    def __init__(self, parent=None, command=None):
        super().__init__(parent)
        self.setWindowTitle("Edit command" if command else "Add command")
        self.setMinimumWidth(420)
        self.result_values: dict = {}

        self.name = QLineEdit(command["name"] if command else "")
        self.fmt = QComboBox()
        self.fmt.addItems(["HEX", "ASCII"])
        self.fmt.setCurrentText(command["fmt"] if command else "HEX")
        self.data = QLineEdit(command["data"] if command else "")
        self.data.setPlaceholderText("AA BB CC FF")
        self.interval = QDoubleSpinBox()
        self.interval.setRange(0, 86400)
        self.interval.setDecimals(1)
        self.interval.setSuffix(" s")
        self.interval.setValue(command["interval"] if command else 0)
        self.interval.setToolTip("0 sends once only")
        self.checksum = QCheckBox("Append DLB checksum")
        self.checksum.setChecked(command["use_checksum"] if command else False)

        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("Format", self.fmt)
        form.addRow("Data", self.data)
        form.addRow("Interval", self.interval)
        form.addRow("", self.checksum)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def _accept(self) -> None:
        values = {
            "name": self.name.text(),
            "fmt": self.fmt.currentText(),
            "data": self.data.text(),
            "interval": self.interval.value(),
            "use_checksum": self.checksum.isChecked(),
        }
        try:
            Command.from_dict(values)
        except ValueError as exc:
            QMessageBox.warning(self, "Command", str(exc))
            return
        self.result_values = values
        self.accept()


class CommandPanel(QWidget):
    message = pyqtSignal(str)

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        title = QLabel("Commands")
        title.setObjectName("sectionTitle")
        add = QPushButton("Add command")
        add.clicked.connect(self._add)
        head = QHBoxLayout()
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(add)

        self.note = QLabel("Monitoring mode is listen-only. Switch the mode to Send/Receive in Settings to transmit.")
        self.note.setObjectName("note")
        self.note.setWordWrap(True)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Name", "Data", "Every", ""])
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        for column in (0, 2):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.Fixed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(head)
        layout.addWidget(self.note)
        layout.addWidget(self.table)
        self.refresh()

    def refresh(self) -> None:
        status = self.session.status()
        self.note.setVisible(not status["tx_allowed"])
        can_tx = status["tx_allowed"] and status["connected"]
        commands = self.session.list_commands()
        self.table.setRowCount(len(commands))
        actions_width = 0
        for row, cmd in enumerate(commands):
            data = cmd["data"] + (" +cs" if cmd["use_checksum"] else "")
            every = f"{cmd['interval']:g} s" if cmd["interval"] > 0 else "Once"
            for column, text in enumerate((cmd["name"], data, every)):
                item = QTableWidgetItem(text)
                item.setFlags(Qt.ItemIsEnabled)
                self.table.setItem(row, column, item)
            actions = self._actions(cmd, can_tx)
            self.table.setCellWidget(row, 3, actions)
            actions_width = max(actions_width, actions.sizeHint().width())
        self.table.setColumnWidth(3, actions_width)
        self.table.resizeRowsToContents()

    def _actions(self, cmd: dict, can_tx: bool) -> QWidget:
        box = QWidget()
        layout = QHBoxLayout(box)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(4)

        def add(label, handler, enabled=True):
            button = QPushButton(label)
            button.setEnabled(enabled)
            button.clicked.connect(handler)
            # Qt's size hint misses the stylesheet padding here, which clipped the label.
            button.ensurePolished()
            button.setMinimumWidth(button.fontMetrics().horizontalAdvance(label) + BUTTON_PADDING)
            layout.addWidget(button)

        add("Send", lambda: self._result(*self.session.send_command(cmd["id"])), can_tx)
        if cmd["interval"] > 0:
            if cmd["periodic"]:
                add("Stop", lambda: self._stop(cmd["id"]))
            else:
                add("Start", lambda: self._result(*self.session.start_command(cmd["id"])), can_tx)
        add("Edit", lambda: self._edit(cmd))
        add("Delete", lambda: self._delete(cmd))
        return box

    def _result(self, ok: bool, error: str) -> None:
        if not ok:
            self.message.emit(error)
        self.refresh()

    def _stop(self, cmd_id: str) -> None:
        self.session.stop_command(cmd_id)
        self.refresh()

    def _add(self) -> None:
        dialog = CommandEditDialog(self)
        if dialog.exec_():
            self.session.add_command(dialog.result_values)
            self.refresh()

    def _edit(self, cmd: dict) -> None:
        dialog = CommandEditDialog(self, cmd)
        if dialog.exec_():
            self.session.update_command(cmd["id"], dialog.result_values)
            self.refresh()

    def _delete(self, cmd: dict) -> None:
        answer = QMessageBox.question(self, "Delete command", f'Delete the command "{cmd["name"]}"?')
        if answer == QMessageBox.Yes:
            self.session.remove_command(cmd["id"])
            self.refresh()
