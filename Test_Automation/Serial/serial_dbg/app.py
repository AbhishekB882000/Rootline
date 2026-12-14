"""Application bootstrap: logging, Qt setup, main window."""
from __future__ import annotations

import logging
import sys
from types import TracebackType

from PySide6.QtWidgets import QApplication, QMessageBox
from rootline_common import applog, lifecycle, runinfo

from . import __version__, config, settings
from .link import SerialLink
from .ui import theme
from .ui.main_window import MainWindow
from .ui.theme import build_palette, build_stylesheet, ui_font

logger = logging.getLogger("serial_dbg")


def configure_logging() -> None:
    """The app log goes to %LOCALAPPDATA%\\Rootline\\Logs\\SERIAL.log (never the program folder)."""
    try:
        applog.setup(config.CODE)
    except OSError as exc:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
        logger.error("File logging disabled: %s", exc)
    from rootline_common import ui as rl_ui
    from rootline_common import platform as rl_platform
    rl_platform.require_windows("Serial Debug Dashboard")  # Windows 10/11 only: a clear message elsewhere [B1-003]
    rl_ui.check_config(gui=True)  # invalid config.json: message, exit 4 [B6-001]


def _install_excepthook() -> None:
    def hook(exc_type: type[BaseException], exc: BaseException,
             tb: TracebackType | None) -> None:
        logger.critical("Unhandled exception", exc_info=(exc_type, exc, tb))
        if QApplication.instance() is not None:
            QMessageBox.critical(
                None,
                "Unexpected error",
                f"{exc_type.__name__}: {exc}\n\nDetails were written to {applog.log_file(config.CODE)}.",
            )

    sys.excepthook = hook


def run() -> int:
    configure_logging()
    logger.info("Starting %s v%s", config.APP_NAME, __version__)

    QApplication.setApplicationName(config.APP_NAME)
    QApplication.setApplicationVersion(__version__)
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    theme.set_mode(settings.load().theme)
    app.setPalette(build_palette())
    app.setFont(ui_font())
    app.setStyleSheet(build_stylesheet())
    _install_excepthook()

    link = SerialLink()
    window = MainWindow(link)
    lifecycle.install_shutdown(window.emergency_stop)  # logoff / shutdown / console closed: 'aborted'
    window.show()
    runinfo.register(config.CODE)
    try:
        return app.exec()
    finally:
        link.shutdown()
        runinfo.unregister(config.CODE)
        logger.info("%s stopped", config.APP_NAME)
