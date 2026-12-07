"""Entry point: ``python ev_simulator_app.py`` (EV_Simulator.bat creates the environment first).

main.py, next to this file, is the original console tool; it is kept as it is.
"""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from ev_simulator import __version__, paths


def main() -> int:
    missing = paths.add_sibling_tools()
    if missing:
        print("EV Simulator uses the Bluetooth tool's look; its folder must be next to this one. Missing:\n  "
              + "\n  ".join(missing))
        return 1
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    try:
        paths.LOG_DIR.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(paths.LOG_DIR / "ev_simulator.log", maxBytes=2_000_000, backupCount=3,
                                            encoding="utf-8"))
    except OSError as exc:
        print(f"File logging disabled: {exc}", file=sys.stderr)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
                        handlers=handlers)

    from PySide6.QtWidgets import QApplication, QMessageBox

    from ble_ate.ui.theme import build_palette, build_stylesheet, ui_font
    from ev_simulator.ui.window import EvSimulatorWindow
    from ev_simulator.voltage_map import VoltageMapError

    QApplication.setApplicationName("EV Simulator")
    QApplication.setApplicationVersion(__version__)
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setPalette(build_palette())
    app.setFont(ui_font())
    app.setStyleSheet(build_stylesheet())
    try:
        window = EvSimulatorWindow()
    except VoltageMapError as exc:
        QMessageBox.critical(None, "EV Simulator", f"{exc}\n\nFix or delete {paths.VOLTAGE_MAP_FILE}.")
        return 1
    window.showMaximized()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
