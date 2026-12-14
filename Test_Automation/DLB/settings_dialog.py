"""Serial port and logging settings dialog."""
from __future__ import annotations

from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from serial_manager import list_ports
from settings_manager import BAUDS, DATABITS, LOG_FORMATS, PARITIES, STOPBITS, validate

MODE_LABELS = {"monitoring": "Monitoring (listen only)", "send_receive": "Send/Receive"}


class SettingsDialog(QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(480)
        self.settings = settings
        self.result_settings: dict = {}

        self.mode = QComboBox()
        for value, label in MODE_LABELS.items():
            self.mode.addItem(label, value)
        self.mode.setCurrentIndex(self.mode.findData(settings.get("mode")))

        self.port = QComboBox()
        self.port.setEditable(True)
        scan = QPushButton("Scan")
        scan.clicked.connect(self._scan)
        port_row = QHBoxLayout()
        port_row.addWidget(self.port, 1)
        port_row.addWidget(scan)
        self._scan(selected=settings.get("port"))

        self.baud = QComboBox()
        self.baud.setEditable(True)
        self.baud.addItems([str(b) for b in BAUDS])
        self.baud.setCurrentText(str(settings.get("baud")))
        self.databits = self._combo([str(b) for b in DATABITS], str(settings.get("databits")))
        self.stopbits = self._combo(STOPBITS, settings.get("stopbits"))
        self.parity = self._combo(PARITIES, settings.get("parity"))

        comm = QGroupBox("Communication")
        comm_form = QFormLayout(comm)
        comm_form.addRow("Mode", self.mode)
        comm_form.addRow("COM port", port_row)
        comm_form.addRow("Baud rate", self.baud)
        comm_form.addRow("Data bits", self.databits)
        comm_form.addRow("Stop bits", self.stopbits)
        comm_form.addRow("Parity", self.parity)

        self.folder = QLineEdit(settings.get("watch_folder"))
        self.folder.setPlaceholderText("Where Docklight writes its .txt logs (read only)")
        browse = QPushButton("Browse")
        browse.clicked.connect(self._browse)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder, 1)
        folder_row.addWidget(browse)
        self.filename = QLineEdit(settings.get("log_filename"))
        self.log_format = self._combo(LOG_FORMATS, settings.get("log_format"))
        self.auto_connect = QCheckBox("Connect to this port on startup")
        self.auto_connect.setChecked(settings.get("auto_connect"))
        self.auto_log = QCheckBox("Start logging when a port connects")
        self.auto_log.setChecked(settings.get("auto_log"))

        logs = QGroupBox("Log settings")
        log_form = QFormLayout(logs)
        log_form.addRow("Read log folder", folder_row)
        log_form.addRow("File label (optional)", self.filename)
        log_form.addRow("Format", self.log_format)
        log_form.addRow("", self.auto_connect)
        log_form.addRow("", self.auto_log)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(comm)
        layout.addWidget(logs)
        layout.addWidget(buttons)

    @staticmethod
    def _combo(items, current) -> QComboBox:
        combo = QComboBox()
        combo.addItems(list(items))
        combo.setCurrentText(current)
        return combo

    def _scan(self, _checked=False, selected=None) -> None:
        selected = selected or self.port.currentText()
        self.port.clear()
        self.port.addItems(list_ports())
        self.port.setCurrentText(selected)

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Read log folder", self.folder.text())
        if folder:
            self.folder.setText(folder)

    def _accept(self) -> None:
        baud = self.baud.currentText().strip()
        values = {
            "mode": self.mode.currentData(),
            "port": self.port.currentText().strip(),
            "baud": int(baud) if baud.isdigit() else 0,
            "databits": int(self.databits.currentText()),
            "stopbits": self.stopbits.currentText(),
            "parity": self.parity.currentText(),
            "watch_folder": self.folder.text().strip(),
            "log_filename": self.filename.text().strip(),
            "log_format": self.log_format.currentText(),
            "auto_connect": self.auto_connect.isChecked(),
            "auto_log": self.auto_log.isChecked(),
        }
        clean, bad = validate(values)
        if bad or not values["port"]:
            names = ", ".join(bad) or "port"
            QMessageBox.warning(self, "Settings", f"Please check: {names}")
            return
        self.result_settings = clean
        self.accept()
