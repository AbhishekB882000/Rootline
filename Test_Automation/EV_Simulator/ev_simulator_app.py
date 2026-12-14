"""Entry point: ``python ev_simulator_app.py`` (EV_Simulator.bat creates the environment first).

main.py, next to this file, is the original console tool; it is kept as it is.
"""
from __future__ import annotations

import logging
import sys

from ev_simulator import __version__, paths


def main() -> int:
    missing = paths.add_sibling_tools()
    if missing:
        logging.getLogger(__name__).error(
            "EV Simulator uses the Bluetooth tool's look; its folder must be next to this one. Missing:\n  %s",
            "\n  ".join(missing))
        return 1
    from rootline_common import applog, lifecycle, runinfo
    try:
        applog.setup(paths.CODE)           # %LOCALAPPDATA%\Rootline\Logs\EVSIM.log, not the program folder
    except OSError as exc:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
        logging.getLogger(__name__).error("File logging disabled: %s", exc)
    from rootline_common import ui as rl_ui
    from rootline_common import platform as rl_platform
    rl_platform.require_windows("EV Simulator")  # Windows 10/11 only: a clear message elsewhere [B1-003]
    rl_ui.check_config(gui=True)  # invalid config.json: message, exit 4 [B6-001]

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
        QMessageBox.critical(None, "EV Simulator", f"{exc}\n\nFix or delete {paths.voltage_map_to_load()}.")
        return 1
    lifecycle.install_shutdown(window.emergency_stop)   # logoff / shutdown / console closed: 'aborted'
    window.showMaximized()
    runinfo.register(paths.CODE)
    try:
        return app.exec()
    finally:
        runinfo.unregister(paths.CODE)


if __name__ == "__main__":
    sys.exit(main())
