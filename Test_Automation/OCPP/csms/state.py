"""What the CSMS knows: settings, charge points, transactions and every message.

The WebSocket side writes here from its event loop and the web screen reads from its own
threads, so every method takes the lock and hands out copies.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import threading
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

LOGGER = logging.getLogger("csms")

# A charge point chooses its own ID and connector numbers, so everything it can grow is
# capped.
MAX_STATIONS = 256
MAX_FRAMES = 5000
MAX_FRAME_TEXT = 65_536  # kept in memory per frame; the log file gets all of it
MAX_CONNECTORS = 64
MAX_METER_KEYS = 128
MAX_TRANSACTIONS = 500
MAX_CONFIG_KEYS = 5000
MAX_NET_EVENTS = 2000
NET_LEVELS = ("info", "ok", "problem")

BOOT_STATUSES = ("Accepted", "Pending", "Rejected")
TAG_STATUSES = ("Accepted", "Blocked", "Expired", "Invalid", "ConcurrentTx")
UNKNOWN_TAG_STATUSES = ("Accepted", "Invalid")
DATA_TRANSFER_STATUSES = (
    "Accepted",
    "Rejected",
    "UnknownMessageId",
    "UnknownVendorId",
)
MAX_TAG_LENGTH = 20  # OCPP 1.6 idToken; 2.0.1 allows more, so this suits both

DEFAULT_SETTINGS = {
    "ws_port": 9091,  # the older in-house CSMS's port, so chargers set for it connect
    "boot_status": "Accepted",
    "heartbeat_interval": 60,
    "response_timeout": 30,
    "unknown_tag_status": "Accepted",
    "id_tags": {},
    "default_id_tag": "TEST-TAG",
    "data_transfer_status": "Accepted",
    # Public address (for chargers on a SIM): see csms/tunnel.py
    "public_enabled": False,  # turned on from the screen; reopened at the next start
    "public_port": 0,  # the last port the relay gave, asked for again (0 = any)
    "public_ids": [],  # only these IDs may connect through it (empty = any)
}
MAX_PUBLIC_IDS = 20
_VISIBLE_ASCII = re.compile(r"^[\x21-\x7e]{1,48}$")
ENERGY_REGISTER = "Energy.Active.Import.Register"


def utc_now() -> str:
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def _is_int(value, low, high) -> bool:
    return (
        isinstance(value, int) and not isinstance(value, bool) and low <= value <= high
    )


def _bad_id_tags(tags) -> bool:
    return not isinstance(tags, dict) or any(
        not isinstance(tag, str)
        or not 1 <= len(tag) <= MAX_TAG_LENGTH
        or status not in TAG_STATUSES
        for tag, status in tags.items()
    )


def _bad_public_ids(ids) -> bool:
    return (
        not isinstance(ids, list)
        or len(ids) > MAX_PUBLIC_IDS
        or any(not isinstance(i, str) or not _VISIBLE_ASCII.match(i) for i in ids)
    )


def _bad_setting(name, value) -> bool:
    checks = {
        "ws_port": lambda v: not _is_int(v, 1, 65535),
        "boot_status": lambda v: v not in BOOT_STATUSES,
        "heartbeat_interval": lambda v: not _is_int(v, 0, 86400),
        "response_timeout": lambda v: not _is_int(v, 1, 600),
        "unknown_tag_status": lambda v: v not in UNKNOWN_TAG_STATUSES,
        "id_tags": _bad_id_tags,
        "default_id_tag": lambda v: not isinstance(v, str)
        or not 1 <= len(v) <= MAX_TAG_LENGTH,
        "data_transfer_status": lambda v: v not in DATA_TRANSFER_STATUSES,
        "public_enabled": lambda v: not isinstance(v, bool),
        "public_port": lambda v: not (v == 0 or _is_int(v, 1024, 65535)),
        "public_ids": _bad_public_ids,
    }
    try:
        return checks[name](value)
    except TypeError:  # an unhashable value tested against a tuple
        return True


def _as_wh(sample: dict) -> float | None:
    """A whole-charger energy register reading in Wh, or None if this isn't one."""
    measurand = sample.get("measurand", ENERGY_REGISTER)
    if measurand != ENERGY_REGISTER or sample.get("phase"):
        return None
    try:
        value = float(sample.get("value"))
    except (TypeError, ValueError):
        return None
    unit = sample.get("unit_of_measure") or {}
    name = sample.get("unit") or unit.get("unit") or "Wh"
    value *= 10 ** unit.get("multiplier", 0)
    return value * 1000 if name == "kWh" else value


def _safe_filename(station_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", station_id)


class Store:
    def __init__(self, data_dir: Path, log_dir: Path):
        self._lock = threading.RLock()
        self._settings_path = Path(data_dir) / "settings.json"
        self._log_dir = Path(log_dir)
        self._next_transaction_id = 1
        self._settings = self._load_settings()
        self._stations: dict[str, dict] = {}
        self._frames: dict[str, deque] = {}
        self._refused: deque = deque(maxlen=50)
        self._sequence = 0
        self._net: deque = deque(maxlen=MAX_NET_EVENTS)
        self._net_sequence = 0
        self.data_dir = Path(data_dir)
        # Set by the OCA tests (csms/oca): told of every message, and asked how to
        # answer a charge point while a test runs.
        self.on_frame = None
        self.overrides_for = None

    # Settings

    def _load_settings(self) -> dict:
        """A missing or damaged file gives the defaults. A bad value is just skipped."""
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        try:
            saved = json.loads(self._settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return settings
        if not isinstance(saved, dict):
            return settings
        for name in settings:
            if name in saved and not _bad_setting(name, saved[name]):
                settings[name] = saved[name]
        if _is_int(saved.get("next_transaction_id"), 1, 2**31 - 1):
            self._next_transaction_id = saved["next_transaction_id"]
        return settings

    def _save_settings(self) -> None:
        data = {**self._settings, "next_transaction_id": self._next_transaction_id}
        temporary = self._settings_path.with_suffix(".tmp")
        try:
            self._settings_path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
            os.replace(temporary, self._settings_path)
        except OSError:
            LOGGER.exception("Could not save the settings")

    def settings(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._settings)

    def setting(self, name: str):
        with self._lock:
            return copy.deepcopy(self._settings[name])

    def update_settings(self, values: dict) -> list[str]:
        """Apply the values, or apply nothing and return the names that were invalid."""
        bad = [
            name
            for name, value in values.items()
            if name not in DEFAULT_SETTINGS or _bad_setting(name, value)
        ]
        if bad:
            return bad
        with self._lock:
            self._settings.update(copy.deepcopy(values))
            self._save_settings()
        return []

    def tag_status(self, id_tag: str) -> str:
        with self._lock:
            listed = self._settings["id_tags"].get(id_tag)
            return listed or self._settings["unknown_tag_status"]

    # Connections

    def can_accept(self, station_id: str) -> bool:
        with self._lock:
            return station_id in self._stations or len(self._stations) < MAX_STATIONS

    def _station(self, station_id: str) -> dict:
        station = self._stations.get(station_id)
        if station is None:
            station = {
                "id": station_id,
                "version": None,
                "connected": False,
                "remote": None,
                "basic_user": None,
                "connected_at": None,
                "disconnected_at": None,
                "close_reason": None,
                "last_seen": None,
                "last_heartbeat": None,
                "last_tag": None,
                "boot": None,
                "boot_status": None,
                "connectors": {},
                "meters": {},
                "transactions": [],
                "config": {},
                "config_read_at": None,
                "message_count": 0,
                "problem_count": 0,
            }
            self._stations[station_id] = station
            self._frames[station_id] = deque(maxlen=MAX_FRAMES)
        return station

    def connected(self, station_id, version, remote, basic_user=None) -> None:
        with self._lock:
            station = self._station(station_id)
            station.update(
                version=version,
                connected=True,
                remote=remote,
                basic_user=basic_user,
                connected_at=utc_now(),
                disconnected_at=None,
                close_reason=None,
            )
            login = f", Basic auth user {basic_user!r}" if basic_user else ""
            self.add_note(
                station_id, f"Connected from {remote} using OCPP {version}{login}"
            )

    def disconnected(self, station_id, reason: str) -> None:
        with self._lock:
            station = self._station(station_id)
            station.update(
                connected=False, disconnected_at=utc_now(), close_reason=reason
            )
            self.add_note(station_id, f"Disconnected: {reason}")

    def refused(self, remote, path, reason: str) -> None:
        with self._lock:
            self._refused.appendleft(
                {"t": utc_now(), "remote": remote, "path": path, "reason": reason}
            )
        LOGGER.warning("Refused %s (%s): %s", remote, path, reason)

    def forget(self, station_id: str) -> bool:
        """Remove a charge point that has gone. A connected one can't be forgotten."""
        with self._lock:
            station = self._stations.get(station_id)
            if station is None or station["connected"]:
                return False
            del self._stations[station_id]
            del self._frames[station_id]
            return True

    # Messages

    def add_frame(self, station_id: str, frame: dict) -> None:
        with self._lock:
            station = self._station(station_id)
            self._sequence += 1
            entry = {"seq": self._sequence, "t": utc_now(), **frame}
            kept = entry
            if len(entry["raw"]) > MAX_FRAME_TEXT:
                raw = entry["raw"][:MAX_FRAME_TEXT] + " ... (cut; full text in the log)"
                kept = {**entry, "raw": raw}
            self._frames[station_id].append(kept)
            station["last_seen"] = (
                entry["t"] if frame["dir"] == "rx" else station["last_seen"]
            )
            station["message_count"] += frame["dir"] in ("rx", "tx")
            station["problem_count"] += bool(frame.get("problem"))
        self._write_log(station_id, entry)
        if self.on_frame is not None:
            try:
                self.on_frame(station_id, entry)
            except Exception:  # a test must never break a connection
                LOGGER.exception("The OCA test could not read a message")

    def overrides(self, station_id: str):
        """How a running test wants this charge point answered, or None."""
        return self.overrides_for(station_id) if self.overrides_for else None

    def add_note(self, station_id: str, text: str, problem: bool = False) -> None:
        self.add_frame(
            station_id,
            {
                "dir": "note",
                "type": "NOTE",
                "action": "",
                "id": "",
                "raw": text,
                "summary": text,
                "problem": text if problem else None,
            },
        )

    def _write_log(self, station_id: str, entry: dict) -> None:
        """Evidence for a test report, so it goes to disk as well as to the screen."""
        name = f"{_safe_filename(station_id)}_{entry['t'][:10]}.log"
        line = f"{entry['t']}  {entry['dir'].upper():4}  {entry['raw']}\n"
        if entry.get("problem") and entry["dir"] != "note":
            line += f"{entry['t']}  PROB  {entry['problem']}\n"
        try:
            self._log_dir.mkdir(parents=True, exist_ok=True)
            with open(self._log_dir / name, "a", encoding="utf-8") as log:
                log.write(line)
        except OSError:
            LOGGER.exception("Could not write the message log")

    def frames(self, station_id: str, since: int = 0, limit: int = 1000) -> list[dict]:
        with self._lock:
            frames = self._frames.get(station_id, ())
            newer = [frame for frame in frames if frame["seq"] > since]
        return newer[-limit:]

    def clear_frames(self, station_id: str) -> None:
        """Clears the screen and the counters. The log file on disk is kept."""
        with self._lock:
            if station_id in self._stations:
                self._frames[station_id].clear()
                self._stations[station_id].update(message_count=0, problem_count=0)

    # Network log: what happens below OCPP (relay, TCP, HTTP handshake), for finding
    # out why a charger doesn't connect. Each line also goes to
    # "logs\network <date>.log": no charger's log name can have a space, so they never
    # mix.

    def net_event(self, where: str, text: str, level: str = "info") -> None:
        """``where``: Relay, Public, Local or OCPP. ``level``: info, ok or problem."""
        if level not in NET_LEVELS:
            level = "info"
        with self._lock:
            self._net_sequence += 1
            entry = {
                "seq": self._net_sequence,
                "t": utc_now(),
                "where": where,
                "level": level,
                "text": text,
            }
            self._net.append(entry)
        mark = {"problem": "PROB", "ok": "OK"}.get(level, "")
        line = f"{entry['t']}  {where:6}  {mark:4}  {text}\n"
        path = self._log_dir / f"network {entry['t'][:10]}.log"
        try:
            self._log_dir.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as log:
                log.write(line)
        except OSError:
            LOGGER.exception("Could not write the network log")

    def net_events(self, since: int = 0) -> list[dict]:
        with self._lock:
            return [dict(e) for e in self._net if e["seq"] > since]

    def clear_net_events(self) -> None:
        """Clears the screen. The log file on disk is kept."""
        with self._lock:
            self._net.clear()

    # Charge point state

    def boot(self, station_id, info: dict, status: str) -> None:
        with self._lock:
            station = self._station(station_id)
            station.update(boot=info, boot_status=status)

    def heartbeat(self, station_id) -> None:
        with self._lock:
            self._station(station_id)["last_heartbeat"] = utc_now()

    def tag_seen(self, station_id, id_tag: str) -> None:
        """The last card presented, so its ID doesn't have to be typed."""
        with self._lock:
            self._station(station_id)["last_tag"] = id_tag

    def connector_status(self, station_id, evse, connector, status: dict) -> None:
        with self._lock:
            connectors = self._station(station_id)["connectors"]
            # 1.6 numbers connectors; 2.0.1 numbers connectors inside each EVSE.
            key = str(evse) if connector is None else f"{evse}.{connector}"
            if key not in connectors and len(connectors) >= MAX_CONNECTORS:
                return
            connectors[key] = {
                "evse": evse,
                "connector": connector,
                "updated": utc_now(),
                **status,
            }

    def meter_values(self, station_id, evse, meter_value: list, transaction_id=None):
        with self._lock:
            station = self._station(station_id)
            if evse is None:
                transaction = self._find_transaction(station, transaction_id)
                evse = (transaction or {}).get("evse") or 0
            for reading in meter_value:
                for sample in reading.get("sampled_value", []):
                    self._record_sample(
                        station, evse, reading.get("timestamp"), sample, transaction_id
                    )

    def _record_sample(self, station, evse, timestamp, sample, transaction_id) -> None:
        wh = _as_wh(sample)
        transaction = self._find_transaction(station, transaction_id)
        if wh is not None and transaction is not None:
            if transaction["meter_start"] is None:
                transaction["meter_start"] = wh
            transaction["meter_last"] = wh
        if sample.get("format") == "SignedData":
            return
        meters = station["meters"].setdefault(str(evse), {})
        measurand = sample.get("measurand", ENERGY_REGISTER)
        key = "|".join((measurand, sample.get("phase", ""), sample.get("location", "")))
        if key not in meters and len(meters) >= MAX_METER_KEYS:
            return
        unit = sample.get("unit_of_measure") or {}
        meters[key] = {
            "measurand": measurand,
            "phase": sample.get("phase"),
            "location": sample.get("location"),
            "value": sample.get("value"),
            "unit": sample.get("unit") or unit.get("unit"),
            "multiplier": unit.get("multiplier"),
            "context": sample.get("context"),
            "timestamp": timestamp,
        }

    @staticmethod
    def _find_transaction(station, transaction_id) -> dict | None:
        if transaction_id is None:
            return None
        for transaction in station["transactions"]:
            if transaction["id"] == transaction_id:
                return transaction
        return None

    def _add_transaction(self, station, transaction: dict) -> None:
        station["transactions"].insert(0, transaction)
        del station["transactions"][MAX_TRANSACTIONS:]

    def start_transaction(self, station_id, connector, id_tag, meter_start, started):
        """Record a 1.6 transaction and return its new ID."""
        with self._lock:
            transaction_id = self._next_transaction_id
            self._next_transaction_id += 1
            self._save_settings()
            self._add_transaction(
                self._station(station_id),
                {
                    "id": transaction_id,
                    "evse": connector,
                    "id_tag": id_tag,
                    "started": started,
                    "stopped": None,
                    "meter_start": meter_start,
                    "meter_last": meter_start,
                    "reason": None,
                    "active": True,
                },
            )
            return transaction_id

    def stop_transaction(self, station_id, transaction_id, meter_stop, stopped, reason):
        """Close a 1.6 transaction. False if this CSMS never issued that ID."""
        with self._lock:
            station = self._station(station_id)
            transaction = self._find_transaction(station, transaction_id)
            if transaction is None:
                return False
            transaction.update(
                stopped=stopped,
                meter_last=meter_stop,
                # OCPP 1.6 says a stop without a reason means Local.
                reason=reason or "Local",
                active=False,
            )
            return True

    def transaction_event(self, station_id, event: dict) -> str | None:
        """Apply a 2.0.1 TransactionEvent. Returns a problem to report, if any."""
        with self._lock:
            station = self._station(station_id)
            info = event["transaction_info"]
            transaction = self._find_transaction(station, info["transaction_id"])
            kind = event["event_type"]
            problem = None
            if transaction is None:
                if kind != "Started":
                    problem = (
                        f"TransactionEvent {kind} for unknown transaction "
                        f"{info['transaction_id']}"
                    )
                transaction = {
                    "id": info["transaction_id"],
                    "evse": None,
                    "id_tag": None,
                    "started": event["timestamp"],
                    "stopped": None,
                    "meter_start": None,
                    "meter_last": None,
                    "reason": None,
                    "active": True,
                }
                self._add_transaction(station, transaction)
            if event.get("evse"):
                transaction["evse"] = event["evse"]["id"]
            if event.get("id_token"):
                transaction["id_tag"] = event["id_token"]["id_token"]
            if kind == "Ended":
                transaction.update(
                    stopped=event["timestamp"],
                    active=False,
                    # OCPP 2.0.1 says an end without a reason means Local.
                    reason=info.get("stopped_reason") or "Local",
                )
            return problem

    def set_config(self, station_id, items: list[dict], replace: bool = False) -> None:
        with self._lock:
            station = self._station(station_id)
            if replace:
                station["config"] = {}
            for item in items:
                config = station["config"]
                if item["key"] in config or len(config) < MAX_CONFIG_KEYS:
                    config[item["key"]] = item
            station["config_read_at"] = utc_now()

    def set_config_value(self, station_id, key: str, value: str) -> None:
        with self._lock:
            item = self._station(station_id)["config"].get(key)
            if item is not None:
                item["value"] = value

    # Views for the screen

    def station(self, station_id: str) -> dict | None:
        with self._lock:
            return copy.deepcopy(self._stations.get(station_id))

    def overview(self) -> dict:
        with self._lock:
            summaries = [
                {
                    "id": s["id"],
                    "version": s["version"],
                    "connected": s["connected"],
                    "remote": s["remote"],
                    "last_seen": s["last_seen"],
                    "boot": copy.deepcopy(s["boot"]),
                    "boot_status": s["boot_status"],
                    "problem_count": s["problem_count"],
                    "active_transactions": sum(t["active"] for t in s["transactions"]),
                }
                for s in self._stations.values()
            ]
            summaries.sort(key=lambda s: (not s["connected"], s["id"]))
            return {"stations": summaries, "refused": list(self._refused)}
