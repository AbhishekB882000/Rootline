"""Entry point: ``python calibration_app.py`` (Calibration.bat creates the environment first)."""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from calibration import __version__, paths


def main() -> int:
    missing = paths.add_sibling_tools()
    if missing:
        print("Calibration needs the Bluetooth and Energy Meter tools next to it. Missing:\n  " + "\n  ".join(missing))
        return 1
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    try:
        paths.LOG_DIR.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(paths.LOG_DIR / "calibration.log", maxBytes=2_000_000, backupCount=3,
                                            encoding="utf-8"))
    except OSError as exc:
        print(f"File logging disabled: {exc}", file=sys.stderr)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
                        handlers=handlers)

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
    window.showMaximized()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
