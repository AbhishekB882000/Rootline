"""Application bootstrap: logging, Qt setup, main window."""
from __future__ import annotations

import logging
import sys
from types import TracebackType

from PySide6.QtWidgets import QApplication, QMessageBox

from . import __version__, config
from .ble_controller import BleController
from .ui.main_window import MainWindow
from .ui.theme import build_palette, build_stylesheet, ui_font

logger = logging.getLogger("ble_ate")


def configure_logging() -> None:
    """The Rootline app log, %LOCALAPPDATA%\\Rootline\\Logs\\BLE-ATE.log, and the console [B3-003]."""
    from rootline_common import applog

    from .rootline import CODE
    try:
        applog.setup(CODE)
    except OSError as exc:
        logging.basicConfig(level=logging.INFO)
        logger.error("File logging disabled: %s", exc)
    from rootline_common import ui as rl_ui
    from rootline_common import platform as rl_platform
    rl_platform.require_windows("Bluetooth ATE Dashboard")  # Windows 10/11 only: a clear message elsewhere [B1-003]
    rl_ui.check_config(gui=True)  # invalid config.json: message, exit 4 [B6-001]
    # Per-packet firmware update trace (TX/RX bytes) in the log file.
    if config.OTA_TRACE_LOG:
        logging.getLogger("ble_ate.ota.trace").setLevel(logging.DEBUG)


def _log_file() -> str:
    from rootline_common import applog

    from .rootline import CODE
    return applog.log_file(CODE)


def _install_excepthook() -> None:
    def hook(exc_type: type[BaseException], exc: BaseException,
             tb: TracebackType | None) -> None:
        logger.critical("Unhandled exception", exc_info=(exc_type, exc, tb))
        if QApplication.instance() is not None:
            QMessageBox.critical(
                None,
                "Unexpected error",
                f"{exc_type.__name__}: {exc}\n\nDetails were written to {_log_file()}.",
            )

    sys.excepthook = hook


def run() -> int:
    configure_logging()
    logger.info("Starting %s v%s", config.APP_NAME, __version__)
    from rootline_common import lifecycle, runinfo

    from . import rootline
    rootline.move_out_of_install_folder()

    QApplication.setApplicationName(config.APP_NAME)
    QApplication.setApplicationVersion(__version__)
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setPalette(build_palette())
    app.setFont(ui_font())
    app.setStyleSheet(build_stylesheet())
    _install_excepthook()

    controller = BleController()
    window = MainWindow(controller)

    def on_exit() -> None:
        """Once: Stop in Rootline, Ctrl+C or closing the console. Touches no widget: runs still open
        end 'aborted' (their files are already on disk)."""
        try:
            rootline.abort_open_sessions(f"{config.APP_NAME} closed")
        finally:
            runinfo.unregister(rootline.CODE)

    exit_once = lifecycle.install_shutdown(on_exit)
    runinfo.register(rootline.CODE)
    window.show()
    try:
        return app.exec()
    finally:
        controller.shutdown()
        exit_once()
        logger.info("%s stopped", config.APP_NAME)
