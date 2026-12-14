"""Entry point: ``python calibration_app.py`` (Calibration.bat creates the environment first)."""
from __future__ import annotations

import logging
import sys

from calibration import __version__, paths


def main() -> int:
    missing = paths.add_sibling_tools()
    if missing:
        logging.getLogger("calibration").error(
            "Calibration needs the Bluetooth and Energy Meter tools next to it. Missing:\n  %s", "\n  ".join(missing))
        return 1
    from rootline_common import applog, lifecycle, runinfo
    try:
        applog.setup(paths.CODE)            # %LOCALAPPDATA%\\Rootline\\Logs\\CAL.log
    except OSError as exc:
        logging.basicConfig(level=logging.INFO)
        logging.getLogger("calibration").error("File logging disabled: %s", exc)
    from rootline_common import ui as rl_ui
    from rootline_common import platform as rl_platform
    rl_platform.require_windows("Calibration")  # Windows 10/11 only: a clear message elsewhere [B1-003]
    rl_ui.check_config(gui=True)  # invalid config.json: message, exit 4 [B6-001]

    from PySide6.QtWidgets import QApplication, QMessageBox

    from ble_ate.ui.theme import build_palette, build_stylesheet, ui_font
    from calibration.mapping import MapError
    from calibration.ui.window import CalibrationWindow

    QApplication.setApplicationName("Calibration")
    QApplication.setApplicationVersion(__version__)
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setPalette(build_palette())
    app.setFont(ui_font())
    app.setStyleSheet(build_stylesheet())
    try:
        window = CalibrationWindow()
    except MapError as exc:
        QMessageBox.critical(None, "Calibration", str(exc))
        return 1
    lifecycle.install_shutdown(window.emergency_stop)
    runinfo.register(paths.CODE)
    window.showMaximized()
    try:
        return app.exec()
    finally:
        runinfo.unregister(paths.CODE)


if __name__ == "__main__":
    sys.exit(main())
