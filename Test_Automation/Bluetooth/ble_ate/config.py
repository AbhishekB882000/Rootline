"""Static configuration for the Bluetooth ATE dashboard."""
from __future__ import annotations

from pathlib import Path

from .models import ExpectedCharacteristic

# GATT characteristics the DUT must expose (Transparent UART profile).
SET_GATT_TX_CHAR = "49535343-8841-43F4-A8D4-ECBE34729BB3"
SET_GATT_RX_CHAR = "49535343-1E4D-4BD9-BA61-23C647249616"

EXPECTED_CHARACTERISTICS: tuple[ExpectedCharacteristic, ...] = (
    ExpectedCharacteristic(
        role="TX",
        uuid=SET_GATT_TX_CHAR,
        purpose="Host → device commands",
        required_properties=("write", "write-without-response"),
    ),
    ExpectedCharacteristic(
        role="RX",
        uuid=SET_GATT_RX_CHAR,
        purpose="Device → host responses",
        required_properties=("notify", "indicate"),
    ),
)

DEFAULT_SCAN_TIMEOUT_S = 8
MIN_SCAN_TIMEOUT_S = 3
MAX_SCAN_TIMEOUT_S = 60
CONNECT_TIMEOUT_S = 20.0
DISCONNECT_TIMEOUT_S = 10.0
SHUTDOWN_TIMEOUT_S = 8.0
# Pause before every retry: reconnecting, resending ARM / a packet, resending a firmware,
# re-reading the version. Gives the charger time to settle.
RETRY_DELAY_S = 5.0

# Auto-reconnect: after an unexpected drop, retry the last device until it
# reconnects or the user presses Disconnect. Delays per attempt; the last one repeats.
AUTO_RECONNECT = True
RECONNECT_DELAYS_S: tuple[float, ...] = (RETRY_DELAY_S,)
RECONNECT_ATTEMPT_TIMEOUT_S = 10.0

# Terminal: appended to every TX command in text mode.
LINE_ENDINGS: tuple[tuple[str, bytes], ...] = (
    ("None", b""),
    ("CR+LF", b"\r\n"),
    ("CR", b"\r"),
    ("LF", b"\n"),
)
# Defaults confirmed against the DUT: raw hex frames, no line ending (e.g. 10 AC 52 00).
DEFAULT_INPUT_FORMAT = "Hex"  # "Hex" or "Text"
DEFAULT_LINE_ENDING = "None"  # a label from LINE_ENDINGS
# RX notifications arriving within this window are shown as one message
# (long responses are split across several notifications by the MTU).
RX_COALESCE_MS = 60
TERMINAL_MAX_ENTRIES = 5000
COMMAND_HISTORY_SIZE = 100

# Commands: how long to wait for a matching response after sending.
COMMAND_TIMEOUT_MS = 3000
# Zero bytes appended to Get frames. The technical sheet shows 8-byte frames
# (10 AC CMD 00 + D4–D7 = 00 00 00 00); the DUT also answers the 4-byte form
# (confirmed with 10 AC 52 00). Set to 4 to send the sheet's full frame.
GET_DATA_PADDING = 0

APP_NAME = "Bluetooth ATE"
APP_DIR = Path(__file__).resolve().parent.parent
# Read-only inputs in the program folder. Test data, settings and logs go elsewhere: see
# ble_ate/rootline.py (the Rootline data folder, config.json, %LOCALAPPDATA%\Rootline\Logs).
COMMANDS_FILE = APP_DIR / "data" / "commands.json"   # the shipped command list (the default)

# Software update: the file browser opens here first (falls back to APP_DIR if missing).
FIRMWARE_DIR = APP_DIR / "firmware"
FIRMWARE_TYPES: dict[str, str] = {
    ".bin": "Binary image",
    ".hex": "Intel HEX",
    ".srec": "Motorola S-record",
    ".s19": "Motorola S-record",
}
FIRMWARE_FILE_FILTER = (
    f"Firmware images ({' '.join('*' + ext for ext in FIRMWARE_TYPES)});;All files (*)"
)
FIRMWARE_MAX_BYTES = 16 * 1024 * 1024
# Only raw binary images can be sent: the charger stores the bytes as app.bin.
FIRMWARE_SENDABLE = (".bin",)

# BLE firmware update, Software Update / Firmware Brownout (BLE_OTA_Protocol.md from the firmware
# developer): mode 1, selected before ARM on firmware 35.32.10.1+ (New_No_Ack/App_Team_BLE_OTA_Spec.md
# §7). The frames and the mode rules are fixed by the protocol (ble_ate/ota/protocol.py).
OTA_PAD_TO = 4  # the tail goes in 4-byte pieces; pad other sizes with FF (CRC covers the padding)
OTA_ARM_TIMEOUT_S = 3.0  # wait for the ARM echo
OTA_ARM_RETRIES = 3
OTA_REPLY_TIMEOUT_S = 5.0  # INIT, FILE INFO, SYNC, START replies
# A data packet without 00 CC: mode 1 restarts the whole update from 03 20 20 after 2 s and never
# resends the packet (the charger has no sequence numbers, so a resend after a lost ACK is stored
# twice). The timeout is the specification's; OTA_PACKET_RETRIES is how many restarts Software
# Update makes (Firmware Brownout: BROWNOUT_PACKET_RETRIES).
OTA_PACKET_TIMEOUT_S = 2.0  # = protocol.DATA_ACK_TIMEOUT_S (first packet: 230–300 ms seen)
OTA_PACKET_RETRIES = 3
# After VERIFY (03 25 25): a CRC match replies 24 24 24 and reboots the charger (older firmware
# reboots without the reply; the link drops = success); a mismatch replies EE EE.
OTA_VERIFY_TIMEOUT_S = 15.0
# Request a 15 ms connection interval (Windows "throughput optimized") right after connecting and
# hold it for the connection, as ble_ota_tool.py does; checked again before an update. Asked only
# at update start, the interval stayed at 60 ms (~6 KB/s instead of ~13 KB/s). Harmless when refused.
OTA_FAST_LINK = True
OTA_FAST_LINK_SETTLE_S = 2.0       # wait up to this long for the new interval
OTA_FAST_LINK_TARGET_MS = 15.0     # at or below this the link is "fast"
# After the update, the charger installs the image (about 20–40 s) and the app
# reconnects automatically; then wait this long and read the Software Version (10 AC 52).
OTA_VERIFY_DELAY_S = 3.0
OTA_VERIFY_HEADER = "10AC52"
# Write every update packet (TX and RX bytes) to logs/ble_ate.log. Useful while validating.
OTA_TRACE_LOG = True
# Units of the progress line in Software Update, until changed in the window
# (each window then keeps its own choice in config.json). Size: bytes | KB | MB; speed: B/s | KB/s |
# kbit/s. KB and MB are 1024-based (as the file size is shown); kbit is 1000 bits.
OTA_PROGRESS_SIZE_UNIT = "bytes"
OTA_PROGRESS_RATE_UNIT = "KB/s"
# Packet trace panels (Software Update, Firmware Brownout) keep this many recent lines.
OTA_TRACE_VIEW_LINES = 20000

# Minimum time from one data packet to the next, set in each update and brownout window.
# With ACKs it comes on top of waiting for the ACK (0 = no extra wait).
OTA_PACKET_GAP_MS = 50
OTA_PACKET_GAP_MIN_MS = 0
OTA_PACKET_GAP_MAX_MS = 1000

# Firmware Brownout: flash a sequence of images for N cycles, verifying each version.
BROWNOUT_INITIAL_READ_ATTEMPTS = 3  # Software Version reads before the first flash
# After a successful transfer the charger may stay connected for a while before it resets;
# only if the link is still up after this long is the version read on the same link.
BROWNOUT_NO_REBOOT_GRACE_S = 60.0
BROWNOUT_RECONNECT_TIMEOUT_S = 300.0  # after a transfer, no reconnect within this -> retry the firmware
BROWNOUT_RECONNECT_RETRY_S = RETRY_DELAY_S  # when auto-reconnect has given up, reconnect this often
BROWNOUT_VERSION_TIMEOUT_S = 180.0  # after reconnecting, keep reading the version this long
BROWNOUT_VERSION_POLL_S = RETRY_DELAY_S  # between failed version reads
BROWNOUT_MAX_RETRIES = 3  # resends of one firmware before it is recorded as FAIL
BROWNOUT_RETRY_DELAY_S = RETRY_DELAY_S
# Update restarts (from 03 20 20) within one brownout transfer after a missing data ACK. 0: the
# transfer ends at once and the runner sends the whole firmware again after its retry delay (mode 1
# never resends a packet: a resent block is stored twice if only its ACK was lost).
BROWNOUT_PACKET_RETRIES = 0
BROWNOUT_STEP_DELAY_S = 1.0  # pause between a verified firmware and the next transfer
BROWNOUT_STOP_ON_FAIL = False  # False: record the FAIL and continue with the next firmware
# The last sequence, cycle count and gap are kept in config.json (tools.BLE-ATE.brownout). Each
# run's trace and PDF report go into its session folder.
