"""The monitor itself: serial or file input, decode, charger state, logging and commands.

The web server and the desktop GUI are both thin front ends on this class. They assign the on_*
callbacks, which run on background threads, and poll take_status_dirty() to refresh the status.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

from rootline_common import paths as rl_paths
from rootline_common import platform as rl_platform
from rootline_common.errors import DataRootNotSet, DataRootUnavailable
from rootline_common.session import Session

from address_loader import AddressLoader
from command_scheduler import Command, CommandScheduler
from file_reader import LogFileReader, text_logs
from logger import DataLogger
from packet_decoder import (
    PACKET_NAME,
    PacketDecoder,
    ascii_text,
    gun_name,
    hex_text,
    prio_name,
    summary_text,
)
from serial_manager import SerialManager, list_ports, timestamp
from settings_manager import CODE, SettingsManager, validate

log = logging.getLogger(__name__)

DATA_ROOT_NOT_SET = "data_root_not_set"
DATA_ROOT_FIX = "Choose the Rootline data folder (Choose data folder, or the portal's Settings), then start logging again."
TX_MONITORING = "Monitoring mode is listen-only. Switch the mode to Send/Receive to transmit."
TX_NOT_CONNECTED = "Not connected"


class MonitorSession:
    def __init__(self, settings: Optional[SettingsManager] = None, serial=None, loader=None):
        self.settings = settings or SettingsManager().load()
        self.loader = loader or AddressLoader()
        self.logger = DataLogger()
        self.serial = serial or SerialManager()
        self.serial.rx_callback = self._on_serial_rx
        self.serial.error_callback = self._on_serial_error
        self.scheduler = CommandScheduler(self._transmit, self._on_command_sent)
        self.scheduler.from_list(self.settings.get("commands", []))

        self.on_packet: Callable[[dict], None] = lambda card: None
        self.on_raw: Callable[[dict], None] = lambda entry: None
        self.on_clear: Callable[[], None] = lambda: None
        self.on_error: Callable[[str], None] = lambda message: None

        self._decoder = PacketDecoder(self.loader)
        self._lock = threading.RLock()
        self._reader: Optional[LogFileReader] = None
        self._file_name = ""
        self._status_dirty = threading.Event()
        self.run: Optional[Session] = None          # the logging run's Rootline session
        self.last_run_dir: Optional[Path] = None
        self.last_log_error = ""                    # DATA_ROOT_NOT_SET when Start logging had no data folder
        self._reset_state()

    def _reset_state(self) -> None:
        self._decoder.reset()
        self._chargers: Dict[int, dict] = {}
        self._last_ts: Dict[int, str] = {}
        self._pkt_count: Dict[int, int] = {}
        self._valid_count: Dict[int, int] = {}
        self._err_count: Dict[int, int] = {}
        self._total_pkts = 0
        self._total_errs = 0
        self._tx_count = 0
        self._rx_bytes = 0
        self._first_ts = ""
        self._latest_ts = ""
        self._status_dirty.set()

    # ---- Input: bytes from the port or a log file -------------------------------------------

    def _on_serial_rx(self, data: bytes, ts: str) -> None:
        self.feed_bytes(data, ts, log=True)

    def _on_file_bytes(self, data: bytes, ts: str, quiet: bool) -> None:
        self.feed_bytes(data, ts, log=False, quiet=quiet)

    def feed_bytes(self, data: bytes, ts: str, log: bool = False, quiet: bool = False) -> None:
        """Quiet updates state without events, so replaying a large file doesn't flood the UI."""
        events = []
        with self._lock:
            self._rx_bytes += len(data)
            for item in self._decoder.feed_items(data):
                if item.packet:
                    card = self._record(ts, item.packet)
                    if card:
                        events.append(("packet", card))
                if not quiet:
                    events.append(("raw", self._raw_entry(ts, "RX", item.raw, item.packet)))
                if log:
                    self._log_rx(ts, item.raw, item.packet)
            self._status_dirty.set()
        if not quiet:
            self._dispatch(events)

    def _record(self, ts: str, p: dict) -> Optional[dict]:
        """Update the counters. Returns the card for a valid packet; a failed one keeps the last values."""
        addr = p["addr"]
        self._pkt_count[addr] = self._pkt_count.get(addr, 0) + 1
        self._total_pkts += 1
        self._first_ts = self._first_ts or ts
        self._latest_ts = ts
        if not p["cs_ok"]:
            self._err_count[addr] = self._err_count.get(addr, 0) + 1
            self._total_errs += 1
            return None
        self._valid_count[addr] = self._valid_count.get(addr, 0) + 1
        self._chargers[addr] = p
        self._last_ts[addr] = ts
        return self.card(addr)

    def card(self, addr: int) -> dict:
        p = self._chargers[addr]
        return {
            **p,
            "ts": self._last_ts[addr],
            "pkt_count": self._pkt_count.get(addr, 0),
            "valid": self._valid_count.get(addr, 0),
            "errs": self._err_count.get(addr, 0),
            "gun_name": gun_name(p["gun"]),
            "prio_name": prio_name(p["wlc_prio"]),
        }

    def cards(self) -> list:
        with self._lock:
            return [self.card(addr) for addr in sorted(self._chargers)]

    def _raw_entry(self, ts, direction, raw, packet=None, name="") -> dict:
        return {
            "ts": ts,
            "direction": direction,
            "hex": hex_text(raw),
            "ascii": ascii_text(raw),
            "packet_name": PACKET_NAME if packet else name,
            "decoded": summary_text(packet) if packet else "",
        }

    def _log_rx(self, ts, raw, packet) -> None:
        decoded = PacketDecoder.human_readable(packet) if packet else None
        self.logger.log_raw(ts, "RX", raw, PACKET_NAME if packet else "", decoded)

    def _dispatch(self, events: list) -> None:
        for kind, payload in events:
            (self.on_packet if kind == "packet" else self.on_raw)(payload)

    def _flush_partial(self, log: bool) -> None:
        """Bytes of an unfinished frame still appear in the raw log and the log file."""
        ts = timestamp()
        with self._lock:
            rest = self._decoder.flush()
            if not rest:
                return
            entry = self._raw_entry(ts, "RX", rest)
            if log:
                self._log_rx(ts, rest, None)
        self.on_raw(entry)

    # ---- Status -----------------------------------------------------------------------------

    def status(self) -> dict:
        with self._lock:
            stats = self.serial.stats()
            watching = self._reader is not None
            if stats["connected"]:
                mode, source = f"LIVE (serial:{stats['port']})", stats["port"]
            elif watching:
                mode, source = f"FILE ({self._file_name})", self._file_name
            else:
                mode, source = "IDLE", ""
            seen = sorted(self._pkt_count)
            return {
                "mode": mode,
                "source": source,
                "total_pkts": self._total_pkts,
                "total_errs": self._total_errs,
                "tx_count": self._tx_count,
                "rx_bytes": self._rx_bytes,
                "connected": stats["connected"],
                "port": stats["port"],
                "baud": stats["baud"],
                "logging": self.logger.is_logging,
                "log_file": self.logger.log_filename() if self.logger.is_logging else "",
                "log_error": self.logger.failure(),
                "session_dir": str(self.run.dir) if self.run else "",
                "addr_loader": self.loader.status,
                "chargers": seen,
                "first_ts": self._first_ts,
                "latest_ts": self._latest_ts,
                "noise": sum(1 for addr in seen if not self._valid_count.get(addr)),
                "tx_allowed": self.settings.get("mode") == "send_receive",
            }

    def take_status_dirty(self) -> bool:
        if self._status_dirty.is_set():
            self._status_dirty.clear()
            return True
        return False

    # ---- Serial port ------------------------------------------------------------------------

    def connect(self, **port_settings) -> Tuple[bool, str]:
        clean, bad = validate(port_settings)
        if bad or not clean.get("port", self.settings.get("port")):
            return False, f"Invalid setting: {', '.join(bad) or 'port'}"
        self.settings.update(clean)
        self.settings.save()
        was_reading_file = self._reader is not None
        self.stop_watching()
        if self.serial.connected:
            self.disconnect()
        if was_reading_file:
            self.clear()  # replayed history must not mix with live cards

        port = self.settings.get("port")
        if not self.serial.connect(
            port,
            self.settings.get("baud"),
            self.settings.get("databits"),
            self.settings.get("stopbits"),
            self.settings.get("parity"),
        ):
            reason = self.serial.last_error
            self._status_dirty.set()
            return False, f"Failed to open {port}" + (f": {reason}" if reason else "")
        if self.settings.get("auto_log") and not self.logger.is_logging:
            ok, detail = self.start_log()
            if not ok:
                self.on_error(f"Logging not started: {detail}")
        self._status_dirty.set()
        return True, ""

    def disconnect(self) -> None:
        """Closing the port also ends a logging run (session completed)."""
        self.scheduler.stop_all()
        self.serial.disconnect()
        self._flush_partial(log=True)
        self.stop_log()
        self._status_dirty.set()

    def _on_serial_error(self, message: str) -> None:
        """The port was lost: a logging run ends as failed, with the reason."""
        self.scheduler.stop_all()
        self._flush_partial(log=True)
        self._end_log("failed", message)
        self._status_dirty.set()
        self.on_error(message)

    @staticmethod
    def ports() -> list:
        return list_ports()

    # ---- Log file input ---------------------------------------------------------------------

    def watch_dir(self) -> Tuple[bool, str]:
        """Replay the .txt logs in the Read log folder, then tail the newest. Not while the port is open."""
        if self.serial.connected:
            return False, "Disconnect the serial port first"
        folder = self.settings.watch_folder()
        if folder is None:
            return False, "Set the Read log folder (where Docklight writes its .txt logs) in Settings first"
        exclude = self._own_log()
        files = text_logs(folder, exclude)
        if not files:
            return False, f"No .txt files in {folder}"
        self.stop_watching()
        self.clear()
        self._file_name = files[-1].name
        reader = LogFileReader(
            folder,
            on_bytes=self._on_file_bytes,
            on_file=self._set_file_name,
            on_history_done=self._publish_snapshot,
            on_new_file=self._decoder.reset,
            exclude=self._own_log,
        )
        with self._lock:
            self._reader = reader
        reader.start()
        self._status_dirty.set()
        return True, files[-1].name

    def stop_watching(self) -> None:
        with self._lock:
            reader, self._reader = self._reader, None
        if reader:
            reader.stop()
            self._status_dirty.set()

    def _own_log(self) -> Optional[Path]:
        return self.logger.log_path() if self.logger.is_logging else None

    def _set_file_name(self, name: str) -> None:
        with self._lock:
            self._file_name = name
        self._status_dirty.set()

    def _publish_snapshot(self) -> None:
        for card in self.cards():
            self.on_packet(card)
        self._status_dirty.set()

    # ---- Logging ----------------------------------------------------------------------------

    def start_log(self) -> Tuple[bool, str]:
        """Start a logging run: a DLB session (device = the COM port) and its log file.
        No data folder: (False, reason) and last_log_error = DATA_ROOT_NOT_SET; nothing is written."""
        if self.logger.is_logging:
            return True, self.logger.log_filename()
        self.last_log_error = ""
        port = self.serial.port if self.serial.connected else self.settings.get("port")
        meta = {"port": port, "baud": self.settings.get("baud"), "mode": self.settings.get("mode"),
                "format": self.settings.get("log_format"), "connected": bool(self.serial.connected)}
        try:
            run = Session.start(CODE, port, meta=meta)
        except DataRootNotSet:
            self.last_log_error = DATA_ROOT_NOT_SET
            return False, "No Rootline data folder is set: every log goes there. " + DATA_ROOT_FIX
        except DataRootUnavailable as exc:
            return False, str(exc)
        except OSError as exc:
            return False, f"Could not create the session: {exc}"
        if not self.logger.start(run, self.settings.get("log_format"), self.settings.get("log_filename")):
            reason = self.logger.last_error
            try:
                run.finish("failed", {"reason": f"log file not created: {reason}"})
            except OSError as exc:
                log.error("Could not record the end of the session: %s", exc)
            self._status_dirty.set()
            return False, f"Could not create the log file: {reason}"
        with self._lock:
            self.run = run
        self._status_dirty.set()
        return True, self.logger.log_filename()

    def stop_log(self) -> None:
        self._end_log("completed")

    def _end_log(self, status: str, reason: str = "") -> None:
        """Stop the writer, then end the session (a write error already made it 'failed')."""
        self.logger.stop()
        with self._lock:
            run, self.run = self.run, None
        if run is None:
            return
        self.last_run_dir = run.dir
        summary = {"entries": self.logger.entry_count, "write_errors": self.logger.error_count}
        if reason:
            summary["reason"] = reason
        try:
            if status == "aborted":
                run.abort(reason)
            else:
                run.finish(status, summary)
        except OSError as exc:
            log.error("Could not record the end of the session: %s", exc)
        self._status_dirty.set()

    def session_folder(self) -> Optional[Path]:
        """The running session's folder, else the last one, else {dataRoot}\\DLB (None: no data folder)."""
        if self.run is not None:
            return self.run.dir
        if self.last_run_dir is not None and self.last_run_dir.is_dir():
            return self.last_run_dir
        try:
            folder = rl_paths.data_root() / CODE
        except DataRootNotSet:
            return None
        return folder if folder.is_dir() else None

    def open_log_folder(self) -> None:
        """Open the session folder. OSError when there is none yet or it can't be opened."""
        folder = self.session_folder()
        if folder is None:
            raise FileNotFoundError("No session yet: start logging first")
        rl_platform.open_folder(folder)

    def clear(self) -> None:
        with self._lock:
            self._reset_state()
        self.on_clear()

    # ---- Settings ---------------------------------------------------------------------------

    def update_settings(self, values: dict) -> list:
        """Save the valid values and return the names of any that were refused.
        Commands change through their own methods, so they aren't accepted here."""
        values = {key: value for key, value in values.items() if key != "commands"}
        clean, bad = validate(values)
        if bad:
            return bad
        self.settings.update(clean)
        self.settings.save()
        if clean.get("mode") == "monitoring":
            self.scheduler.stop_all()
        self._status_dirty.set()
        return []

    # ---- Commands ---------------------------------------------------------------------------

    def _tx_problem(self) -> str:
        if self.settings.get("mode") != "send_receive":
            return TX_MONITORING
        return "" if self.serial.connected else TX_NOT_CONNECTED

    def _transmit(self, data: bytes) -> bool:
        return not self._tx_problem() and self.serial.send(data)

    def _on_command_sent(self, name: str, payload: bytes) -> None:
        ts = timestamp()
        with self._lock:
            self._tx_count += 1
        self.logger.log_raw(ts, "TX", payload, name, {})
        self.on_raw(self._raw_entry(ts, "TX", payload, name=name))
        self._status_dirty.set()

    def _save_commands(self) -> None:
        self.settings.set("commands", self.scheduler.to_list())
        self.settings.save()

    def command_dict(self, cmd: Command) -> dict:
        return {**cmd.to_dict(), "periodic": self.scheduler.is_periodic(cmd.id)}

    def list_commands(self) -> list:
        return [
            {**item, "periodic": self.scheduler.is_periodic(item["id"])}
            for item in self.scheduler.to_list()
        ]

    def add_command(self, values: dict) -> Command:
        cmd = Command.from_dict({**values, "id": None})
        self.scheduler.add(cmd)
        self._save_commands()
        return cmd

    def update_command(self, cmd_id: str, values: dict) -> Optional[Command]:
        existing = self.scheduler.get(cmd_id)
        if existing is None:
            return None
        cmd = Command.from_dict({**existing.to_dict(), **values, "id": cmd_id})
        self.scheduler.update(cmd)
        self._save_commands()
        return cmd

    def remove_command(self, cmd_id: str) -> bool:
        if self.scheduler.get(cmd_id) is None:
            return False
        self.scheduler.remove(cmd_id)
        self._save_commands()
        return True

    def send_command(self, cmd_id: str) -> Tuple[bool, str]:
        problem = self._tx_problem()
        if problem:
            return False, problem
        return (True, "") if self.scheduler.send_once(cmd_id) else (False, "Command not sent")

    def start_command(self, cmd_id: str) -> Tuple[bool, str]:
        problem = self._tx_problem()
        if problem:
            return False, problem
        if self.scheduler.start_periodic(cmd_id):
            return True, ""
        return False, "Set an interval above 0 to send this command periodically"

    def stop_command(self, cmd_id: str) -> None:
        self.scheduler.stop_periodic(cmd_id)

    # ---- Lifecycle --------------------------------------------------------------------------

    def startup(self) -> None:
        """Apply auto_connect; otherwise replay any logs that exist."""
        if self.settings.get("auto_connect"):
            ok, message = self.connect()
            if not ok:
                self.on_error(message)
            return
        self.watch_dir()

    def shutdown(self, reason: str = "closed (console window, logoff or shutdown)") -> None:
        """The app is closing: a logging run still open ends as 'aborted' (its file is kept)."""
        self.stop_watching()
        self.scheduler.stop_all()
        self.serial.disconnect()
        self._end_log("aborted", reason)
