"""Entry point: ``python oscilloscope_app.py`` (Oscilloscope.bat creates the environment first)."""
from __future__ import annotations

import atexit
import logging
import sys

from rootline_common import applog, lifecycle, runinfo

from oscilloscope import __version__, paths


def main() -> int:
    try:
        applog.setup(paths.CODE)            # %LOCALAPPDATA%\Rootline\Logs\SCOPE.log, not the program folder
    except OSError as exc:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
        logging.getLogger("oscilloscope").error("File logging disabled: %s", exc)
    from rootline_common import ui as rl_ui
    from rootline_common import platform as rl_platform
    rl_platform.require_windows("Oscilloscope")  # Windows 10/11 only: a clear message elsewhere [B1-003]
    rl_ui.check_config(gui=True)  # invalid config.json: message, exit 4 [B6-001]

    from PySide6.QtWidgets import QApplication

    QApplication.setApplicationName("Oscilloscope")
    QApplication.setApplicationVersion(__version__)
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    missing = paths.add_sibling_tools()
    if missing:
        logging.getLogger("oscilloscope").warning("Bluetooth tool not found (%s): using the default Qt look", missing)
    else:
        from ble_ate.ui.theme import build_palette, build_stylesheet, ui_font
        app.setPalette(build_palette())
        app.setFont(ui_font())
        app.setStyleSheet(build_stylesheet())

    from oscilloscope.communication.transport import VisaBackend
    from oscilloscope.ui.window import OscilloscopeWindow

    window = OscilloscopeWindow()
    atexit.register(lambda: VisaBackend.release())
    lifecycle.install_shutdown(window.emergency_stop)   # logoff / shutdown / console closed: ABORTED
    window.showMaximized()
    runinfo.register(paths.CODE)
    try:
        return app.exec()
    finally:
        runinfo.unregister(paths.CODE)


if __name__ == "__main__":
    sys.exit(main())
