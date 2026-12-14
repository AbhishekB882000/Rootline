"""Application settings. Edit here; nothing else hard-codes these values."""
from __future__ import annotations

from pathlib import Path

APP_NAME = "Serial Debug"
CODE = "SERIAL"  # Rootline tool code: sessions go to {dataRoot}\SERIAL\, the app log to %LOCALAPPDATA%\Rootline\Logs
APP_DIR = Path(__file__).resolve().parent.parent  # read-only program files (samples); never written
OLD_SETTINGS_FILE = APP_DIR / "data" / "serial_settings.json"  # before Rootline 1.0; moved to config.json once
SAMPLE_LOG = APP_DIR / "data" / "sample_debug.log"  # temperature blocks only (decoder tests)
SAMPLE_SESSION_LOG = APP_DIR / "data" / "sample_session.log"  # boot, modem, network, OCPP, MQTT + temperature

# Port settings offered in the UI (Docklight "COM Port Settings").
BAUD_RATES = (9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600)
DEFAULT_BAUD = 115200
DATA_BITS = (5, 6, 7, 8)
DEFAULT_DATA_BITS = 8
PARITIES = ("None", "Even", "Odd", "Mark", "Space")
DEFAULT_PARITY = "None"
STOP_BITS = ("1", "1.5", "2")
DEFAULT_STOP_BITS = "1"

PORT_POLL_MS = 1500  # how often the COM port list is refreshed (USB plug / unplug)
AUTO_RECONNECT = True  # reopen the port when the same USB device comes back

# Decoding
MAX_LINE_BYTES = 4096  # a line longer than this is cut and flagged as malformed
# A key=value line cut by another task's output (e.g. TRACK_TEMP split by [RTOS HEAP])
# is completed by an orphan continuation line arriving within this window.
CONTINUATION_WINDOW_S = 2.0

# UI refresh: received data is batched and drawn at this rate, so a fast stream
# never blocks the window.
UI_REFRESH_MS = 100
CHART_REFRESH_MS = 500
RAW_VIEW_MAX_LINES = 5000
DECODER_MAX_ROWS = 20000  # Live Decoder keeps this many messages on screen (the .log keeps everything)
HISTORY_POINTS = 3600  # trend samples kept per parameter
TREND_WINDOWS_S = (60, 300, 900, 3600)  # selectable chart time spans
DEFAULT_TREND_WINDOW_S = 300
STALE_AFTER_S = 10.0  # values are marked stale when no packet arrived for this long

# Replay of saved logs (Open log…): lines per second when the file has no timestamps.
REPLAY_LINES_PER_S = 20

# Session report (PDF written next to the log when logging stops).
REPORT_SUFFIX = "_report.pdf"  # serial_20261103_101500.log -> serial_20261103_101500_report.pdf
REPORT_MAX_EVENTS = 5000  # timeline rows; later events are counted, not listed (the .log has them all)
