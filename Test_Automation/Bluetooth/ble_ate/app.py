"""Application bootstrap: logging, Qt setup, main window."""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from types import TracebackType

from PySide6.QtWidgets import QApplication, QMessageBox

from . import __version__, config
from .ble_controller import BleController
from .ui.main_window import MainWindow
from .ui.theme import build_palette, build_stylesheet, ui_font

logger = logging.getLogger("ble_ate")


def configure_logging() -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    try:
        config.LOG_DIR.mkdir(parents=True, exist_ok=True)
        handlers.append(
            RotatingFileHandler(config.LOG_FILE, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        )
    except OSError as exc:
        print(f"File logging disabled: {exc}", file=sys.stderr)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        handlers=handlers,
    )
    # Per-packet firmware update trace (TX/RX bytes) in the log file.
    if config.OTA_TRACE_LOG:
        logging.getLogger("ble_ate.ota.trace").setLevel(logging.DEBUG)


def _install_excepthook() -> None:
    def hook(exc_type: type[BaseException], exc: BaseException,
             tb: TracebackType | None) -> None:
        logger.critical("Unhandled exception", exc_info=(exc_type, exc, tb))
        if QApplication.instance() is not None:
            QMessageBox.critical(
                None,
                "Unexpected error",
                f"{exc_type.__name__}: {exc}\n\nDetails were written to {config.LOG_FILE}.",
            )

    sys.excepthook = hook


def run() -> int:
    configure_logging()
    logger.info("Starting %s v%s", config.APP_NAME, __version__)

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
    window.show()
    try:
        return app.exec()
    finally:
        controller.shutdown()
        logger.info("%s stopped", config.APP_NAME)
