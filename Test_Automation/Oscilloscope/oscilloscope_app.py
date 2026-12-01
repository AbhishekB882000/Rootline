"""Entry point: ``python oscilloscope_app.py`` (Oscilloscope.bat creates the environment first)."""
from __future__ import annotations

import atexit
import logging
import sys
from logging.handlers import RotatingFileHandler

from oscilloscope import __version__, paths


def main() -> int:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    try:
        paths.LOG_DIR.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(paths.LOG_DIR / "oscilloscope.log", maxBytes=2_000_000, backupCount=3,
                                            encoding="utf-8"))
    except OSError as exc:
        print(f"File logging disabled: {exc}", file=sys.stderr)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
                        handlers=handlers)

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
    atexit.register(window.shutdown)
    atexit.register(lambda: VisaBackend.release())
    window.showMaximized()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
