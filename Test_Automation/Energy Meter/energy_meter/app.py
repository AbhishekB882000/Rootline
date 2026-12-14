"""The Energy Meter window's back end: meter selection, connection, live state, logs, settings.

``EnergyMeterApp`` has no UI code (the tests drive it directly); ``Bridge`` exposes it to the
page (window.pywebview.api.*), answering plain JSON and never raising into the page.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from rootline_common import config as rl_config
from rootline_common import migrate, naming
from rootline_common import paths as rl_paths
from rootline_common import platform as rl_platform
from rootline_common import ui as rl_ui
from rootline_common.datafile import SessionFile
from rootline_common.errors import ConfigError, DataRootNotSet, DataRootUnavailable
from rootline_common.session import Session

from . import parameters, paths
from .communication.transport import SERIAL_ERROR, SIMULATOR_PORT, available_ports
from .config import loader
from .config.loader import BAUD_RATES, Communication, MeterConfig
from .diagnostics import register_order
from .diagnostics.communication_logger import COLUMNS
from .services.meter_service import MeterError, MeterService
from .simulator.simulated_meter import SimulatedMeter

SIM_FAULTS = ("", "silent", "crc", "short", "wrong_slave", "exception:2", "exception:4", "unplug")
LOG = logging.getLogger(__name__)
DATA_ROOT_NOT_SET = "data_root_not_set"


def _load_settings(path: Path | None) -> dict[str, Any]:
    """config.json tools.EMETER (an old energy_meter_settings.json is moved there once), or ``path`` (tests)."""
    if path is None:
        try:
            return migrate.migrate_settings(paths.CODE, paths.OLD_SETTINGS_FILE)
        except (OSError, ConfigError) as exc:
            LOG.warning("Settings not loaded, defaults used: %s", exc)
            return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        LOG.warning("Ignoring %s: %s", path, exc)
        return {}


def _save_settings(path: Path | None, data: dict[str, Any]) -> None:
    """Preferences only: a failure is logged and never blocks the meter."""
    try:
        if path is None:
            rl_config.save_tool_settings(paths.CODE, data)
            return
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except (OSError, ConfigError) as exc:
        LOG.warning("Settings not saved: %s", exc)


class EnergyMeterApp:
    def __init__(self, meters_dir: Path = paths.METERS_DIR, settings_file: Path | None = None) -> None:
        self.meters_dir, self.settings_file = meters_dir, settings_file
        self.settings = _load_settings(settings_file)
        self.configs: list[MeterConfig] = loader.load_all(meters_dir)
        self.service: MeterService | None = None
        self.simulator: SimulatedMeter | None = None
        self.last_error = ""
        self.last_error_code = ""            # DATA_ROOT_NOT_SET: the page offers "Choose data folder"
        self.session: Session | None = None  # Connect -> Disconnect: one EMETER session [D6]
        self.session_csv: SessionFile | None = None
        self.last_session_dir: Path | None = None

    # ---- session (Connect starts it, Disconnect ends it) --------------------------------

    def _start_session(self, cfg: MeterConfig, port: str, comm: Communication) -> None:
        """Raises DataRootNotSet / DataRootUnavailable (nothing written) or OSError."""
        session = Session.start(paths.CODE, f"{port}-A{comm.slave_id}",
                                meta={"model": cfg.key, "port": port, "slave_id": comm.slave_id,
                                      "simulated": port == SIMULATOR_PORT, "verified_map": cfg.verified})
        try:
            self.session_csv = SessionFile(session, f"{session.stem}.csv", encoding="utf-8-sig", header=COLUMNS)
        except OSError as exc:
            session.finish("failed", {"reason": f"could not create the CSV: {exc.strerror or exc}"})
            raise
        self.session = session
        self.last_session_dir = session.dir

    def _attach(self, service: MeterService) -> None:
        csv = self.session_csv
        if csv is not None:
            service.log.sink = lambda row: None if csv.closed else csv.write_row(row)

    def _end_session(self, status: str, summary: dict[str, Any] | None = None) -> None:
        session, self.session = self.session, None
        if self.session_csv is not None:
            self.session_csv.close()
        if session is None:
            return
        try:
            if status == "aborted":
                session.abort((summary or {}).get("reason", "closed"))
            else:
                session.finish(status, summary)
        except OSError as exc:
            LOG.error("Could not record the end of the session: %s", exc)

    def logging_error(self) -> str:
        csv = self.session_csv
        if csv is None or not csv.write_errors:
            return ""
        return f"LOGGING FAILED: {csv.last_error} ({csv.write_errors} exchange(s) not saved). The session is marked failed."

    # ---- meters ----------------------------------------------------------------

    def reload_configs(self) -> tuple[bool, str]:
        if self.connected:
            return False, "Disconnect first: the connected meter's configuration is in use."
        self.configs = loader.load_all(self.meters_dir)
        bad = [c.key for c in self.configs if c.errors]
        return True, f"{len(self.configs)} meter configuration(s) loaded." + (f" With errors: {', '.join(bad)}." if bad else "")

    def config(self, key: str) -> MeterConfig | None:
        return next((c for c in self.configs if c.key == key), None)

    def meters(self) -> list[dict[str, Any]]:
        return [{"key": c.key, "manufacturer": c.manufacturer, "model": c.model, "verified": c.verified,
                 "usable": c.usable, "testable": c.testable, "why": c.why_not_usable, "errors": list(c.errors),
                 "description": c.raw.get("description", ""), "source": c.verification.get("source", ""),
                 "verification_notes": c.verification.get("notes", ""),
                 "supported": sorted(c.supported()), "defaults": self._comm_dict(c.communication)}
                for c in self.configs]

    @staticmethod
    def _comm_dict(c: Communication) -> dict[str, Any]:
        return {"baudrate": c.baudrate, "slave_id": c.slave_id, "databits": c.databits, "parity": c.parity,
                "stopbits": c.stopbits, "timeout": c.timeout, "polling_interval_ms": c.polling_interval_ms}

    def comm_for(self, key: str) -> dict[str, Any]:
        """The model's documented defaults, overridden by what was last used with it."""
        cfg = self.config(key)
        base = self._comm_dict(cfg.communication) if cfg else self._comm_dict(Communication())
        saved = self.settings.get("comm", {}).get(key, {})
        return {**base, **{k: v for k, v in saved.items() if k in base}}

    # ---- connection -------------------------------------------------------------

    @property
    def connected(self) -> bool:
        return self.service is not None and self.service.running

    @staticmethod
    def parse_comm(raw: dict[str, Any]) -> Communication:
        try:
            comm = Communication(
                baudrate=int(raw["baudrate"]), slave_id=int(raw["slave_id"]), databits=int(raw["databits"]),
                parity=str(raw["parity"]).upper()[:1], stopbits=int(raw["stopbits"]),
                timeout=float(raw["timeout"]), polling_interval_ms=int(float(raw["polling_interval_ms"])))
        except (KeyError, TypeError, ValueError):
            raise MeterError("Every communication setting must be filled in with a number.") from None
        problems = comm.problems()
        if problems:
            raise MeterError(" ".join(problems))
        return comm

    def connect(self, key: str, port: str, raw_comm: dict[str, Any],
                allow_unverified: bool = False) -> tuple[bool, str]:
        if self.connected:
            return False, "Already connected. Disconnect first to change the settings."
        cfg = self.config(key)
        if cfg is None:
            return False, "Choose a manufacturer and model."
        self.last_error_code = ""
        if self.session is not None:                 # polling stopped on its own; no Disconnect pressed
            reason = (self.service.message if self.service else "") or "communication stopped"
            self._end_session("failed", {"reason": reason})
        try:
            comm = self.parse_comm(raw_comm)
            # the checks MeterService.start makes before opening the port, made here first so a
            # refused setting never leaves an empty session folder
            if not (cfg.usable or (allow_unverified and cfg.testable)):
                raise MeterError(f"{cfg.manufacturer} {cfg.model} can't be used: {cfg.why_not_usable}")
            if not port:
                raise MeterError("Choose a COM port.")
        except MeterError as exc:
            self.last_error = str(exc)
            return False, str(exc)
        try:
            self._start_session(cfg, port, comm)
        except DataRootNotSet:
            self.last_error_code = DATA_ROOT_NOT_SET
            return False, "Choose the Rootline data folder first: every connection is recorded there."
        except DataRootUnavailable as exc:
            return False, str(exc)
        except OSError as exc:
            return False, f"Could not create the session: {exc}"
        try:
            factory = None
            if port == SIMULATOR_PORT:
                # the simulated meter keeps the model's documented slave ID, so a different one
                # in the window behaves like a wrong slave ID on a real bus
                self.simulator = SimulatedMeter(cfg, live=True)
                factory = self.simulator.reopen
            else:
                self.simulator = None
            service = MeterService(cfg, comm, port, transport_factory=factory)
            self._attach(service)
            service.start(allow_unverified=allow_unverified)
        except MeterError as exc:
            self.last_error = str(exc)
            self._end_session("failed", {"reason": str(exc)})
            return False, str(exc)
        self.service = service
        self.settings.setdefault("comm", {})[key] = self._comm_dict(comm)
        self.settings.update(last_model=key, last_port=port)
        _save_settings(self.settings_file, self.settings)
        mode = " (SIMULATED meter, no hardware)" if port == SIMULATOR_PORT else ""
        check = ("" if cfg.verified else " UNVERIFIED register map: compare the readings with the meter's display "
                                        "before trusting them.")
        return True, (f"Connected to {cfg.manufacturer} {cfg.model} on {port}{mode}; polling every "
                      f"{comm.polling_interval_ms} ms.{check}")

    # ---- register order check (maps whose manual doesn't state the order) ---------------

    def check_register_order(self) -> dict[str, Any]:
        """Decodes the words the meter last sent in all four byte / word orders (no extra request)."""
        if not self.connected:
            return {"ok": False, "message": "Connect to the meter first, then wait a few cycles."}
        raw = {k: v["raw"] for k, v in self.service.raw_readings().items()}
        result = register_order.check(self.service.config, raw)
        return {"ok": True, "message": result.verdict, "check": result.to_dict(), "simulated": self.simulator is not None}

    def apply_register_order(self, byte_order: str, word_order: str) -> tuple[bool, str]:
        """Writes the order the check found into the model's JSON, then reconnects with it."""
        svc = self.service
        if svc is None or not svc.running:
            return False, "Connect to the meter first."
        if self.simulator is not None:
            return False, "The simulated meter is built from the map itself, so it always agrees: nothing to apply."
        raw = {k: v["raw"] for k, v in svc.raw_readings().items()}
        result = register_order.check(svc.config, raw)
        best = result.best
        if best is None or (best.byte_order, best.word_order) != (byte_order, word_order):
            return False, f"The meter's latest replies don't support that order. {result.verdict}"
        if best.current:
            return False, "The map already uses this order."
        cfg, comm, port, factory = svc.config, svc.comm, svc.port, svc.transport_factory
        hz = best.value("frequency")
        evidence = f"{best.plausible} of {best.informative} readings in range" + (f", frequency {hz:.2f} Hz" if hz else "")
        svc.stop()
        try:
            backup = register_order.apply(cfg, byte_order, word_order, evidence)
        except (OSError, ValueError) as exc:
            return False, f"Could not update {cfg.path.name}: {exc}. Connect again to carry on with the old map."
        self.configs = loader.load_all(self.meters_dir)
        new_cfg = self.config(cfg.key)
        if new_cfg is None or new_cfg.errors:
            return False, (f"{cfg.path.name} was updated but no longer loads ({'; '.join(new_cfg.errors) if new_cfg else 'missing'}). "
                           f"The previous version is in {backup.name}.")
        service = MeterService(new_cfg, comm, port, transport_factory=factory)
        self._attach(service)
        try:
            service.start(allow_unverified=True)
        except MeterError as exc:
            return False, f"Saved {cfg.path.name}, but reconnecting failed: {exc}"
        self.service = service
        return True, (f"Saved {best.label} to {cfg.path.name} (the previous file is {backup.name}) and reconnected. "
                      f"Compare voltage, current and kW with the meter's display; when they agree, set "
                      f"\"status\": \"verified\" in that file.")

    def disconnect(self) -> tuple[bool, str]:
        if self.service is None:
            return True, "Not connected."
        self.service.stop()
        if self.session is not None:
            folder = self.session.dir
            self._end_session("completed", self.service.log.stats())
            return True, f"Disconnected. The port is closed. Session saved in {folder}"
        return True, "Disconnected. The port is closed."

    def set_sim_fault(self, fault: str) -> tuple[bool, str]:
        if self.simulator is None:
            return False, "Faults can only be injected into the simulated meter (port SIM)."
        if fault not in SIM_FAULTS:
            return False, "Unknown fault."
        self.simulator.fault = fault or None
        return True, f"Simulated meter fault: {fault or 'none'}."

    # ---- live data visibility (window only: never touches polling) ----------------

    def visibility(self, key: str) -> list[str] | None:
        return self.settings.get("visibility", {}).get(key)

    def set_visibility(self, key: str, ids: list[str]) -> tuple[bool, str]:
        known = [i for i in ids if i in parameters.BY_ID]
        self.settings.setdefault("visibility", {})[key] = known
        _save_settings(self.settings_file, self.settings)
        return True, ""

    # ---- state / logs -------------------------------------------------------------

    def state(self, since: int = 0) -> dict[str, Any]:
        svc = self.service
        if svc is None:
            return {"connected": False, "status": "disconnected", "message": self.last_error, "snapshot": None,
                    "stats": None, "log": [], "sim": False}
        snap = svc.snapshot()
        return {"connected": svc.running, "status": snap.communication["status"], "message": svc.message,
                "logging_error": self.logging_error(),
                "session_dir": str(self.session.dir) if self.session else "",
                "key": svc.config.key, "snapshot": snap.to_dict(), "stats": svc.log.stats(),
                "log": svc.log.since(int(since or 0)), "sim": self.simulator is not None,
                "sim_fault": (self.simulator.fault or "") if self.simulator else ""}

    def clear_log(self) -> tuple[bool, str]:
        if self.service is not None:
            self.service.log.clear()
        return True, "Monitor cleared."

    def session_folder(self) -> Path | None:
        """The open session's folder, else the last one, else {dataRoot}\\EMETER (None: no data folder)."""
        if self.session is not None:
            return self.session.dir
        if self.last_session_dir is not None and self.last_session_dir.is_dir():
            return self.last_session_dir
        try:
            folder = rl_paths.data_root() / paths.CODE
        except DataRootNotSet:
            return None
        return folder if folder.is_dir() else None

    def export_log(self) -> tuple[bool, str]:
        """The Modbus log is written to the session CSV as it happens: this just says where."""
        folder = self.session_folder()
        if folder is None:
            return False, "No session yet: connect first. Every exchange is then saved as it happens."
        return True, f"Every exchange is saved as it happens in {folder}"

    def export_snapshot(self) -> tuple[bool, str]:
        if self.service is None:
            return False, "Nothing to export: connect first."
        folder = self.session_folder()
        if folder is None:
            return False, "No session folder: connect first."
        try:
            path = naming.unique(folder / "measurements.json")
            path.write_text(json.dumps(self.service.snapshot().to_dict(), indent=2), encoding="utf-8")
        except OSError as exc:
            return False, f"Could not save the measurements in {folder}: {exc}"
        return True, f"Measurements saved to {path}"

    def shutdown(self, reason: str = "window closed") -> None:
        """Window closed, logoff or shutdown: stop polling; a session still open is 'aborted'."""
        if self.service is not None:
            self.service.stop()
        self._end_session("aborted", {"reason": reason})


class Bridge:
    """window.pywebview.api.* : every call answers JSON; a Python error never reaches the page."""

    def __init__(self, app: EnergyMeterApp) -> None:
        self._app = app

    @staticmethod
    def _wrap(fn, *args) -> dict[str, Any]:
        try:
            ok, msg = fn(*args)
            return {"ok": ok, "message": msg}
        except Exception as exc:                        # noqa: BLE001
            return {"ok": False, "message": f"{type(exc).__name__}: {exc}"}

    def init(self) -> dict[str, Any]:
        app = self._app
        return {"meters": app.meters(), "ports": self.ports(), "serial_error": SERIAL_ERROR,
                "baud_rates": list(BAUD_RATES), "settings": {"last_model": app.settings.get("last_model", ""),
                                                             "last_port": app.settings.get("last_port", "")},
                "parameters": [{"id": p.id, "name": p.name, "category": p.category, "unit": p.unit}
                               for p in parameters.PARAMETERS],
                "categories": [{"id": c, "title": t} for c, t in parameters.CATEGORIES],
                "sim_faults": list(SIM_FAULTS)}

    def ports(self) -> list[dict[str, str]]:
        return [{"device": p.device, "description": p.description} for p in available_ports()]

    def model(self, key: str) -> dict[str, Any]:
        return {"comm": self._app.comm_for(str(key)), "visibility": self._app.visibility(str(key))}

    def reload_configs(self) -> dict[str, Any]:
        result = self._wrap(self._app.reload_configs)
        result["meters"] = self._app.meters()
        return result

    def connect(self, key, port, comm, allow_unverified=False) -> dict[str, Any]:
        result = self._wrap(self._app.connect, str(key), str(port), dict(comm or {}), bool(allow_unverified))
        if not result["ok"] and self._app.last_error_code:
            result["error"] = self._app.last_error_code
        return result

    def pick_data_root(self) -> dict[str, Any]:
        """The page's "Choose data folder" button: the folder dialog, then the same checks as the portal."""
        def ask(_parent: Any) -> str:
            import webview
            chosen = webview.windows[0].create_file_dialog(webview.FOLDER_DIALOG) if webview.windows else None
            return chosen[0] if chosen else ""
        try:
            root = rl_ui.require_data_root(ask_folder=ask, retry=lambda _p, _e: False)
            return {"ok": True, "message": f"Data folder: {root}"}
        except DataRootNotSet:
            return {"ok": False, "message": "No data folder chosen."}
        except DataRootUnavailable as exc:
            return {"ok": False, "message": str(exc)}

    def disconnect(self) -> dict[str, Any]:
        return self._wrap(self._app.disconnect)

    def check_register_order(self) -> dict[str, Any]:
        try:
            return json.loads(json.dumps(self._app.check_register_order(), default=str))
        except Exception as exc:                        # noqa: BLE001
            return {"ok": False, "message": f"{type(exc).__name__}: {exc}"}

    def apply_register_order(self, byte_order, word_order) -> dict[str, Any]:
        result = self._wrap(self._app.apply_register_order, str(byte_order), str(word_order))
        result["meters"] = self._app.meters()
        return result

    def state(self, since=0) -> dict[str, Any]:
        try:
            return json.loads(json.dumps(self._app.state(int(since or 0)), default=str))
        except Exception as exc:                        # noqa: BLE001
            return {"connected": False, "status": "error", "message": f"{type(exc).__name__}: {exc}",
                    "snapshot": None, "stats": None, "log": [], "sim": False}

    def set_visibility(self, key, ids) -> dict[str, Any]:
        return self._wrap(self._app.set_visibility, str(key), list(ids or []))

    def sim_fault(self, fault) -> dict[str, Any]:
        return self._wrap(self._app.set_sim_fault, str(fault or ""))

    def clear_log(self) -> dict[str, Any]:
        return self._wrap(self._app.clear_log)

    def export_log(self) -> dict[str, Any]:
        return self._wrap(self._app.export_log)

    def export_snapshot(self) -> dict[str, Any]:
        return self._wrap(self._app.export_snapshot)

    def open_logs(self) -> dict[str, Any]:
        """Open session folder (the open one, else the last one, else the EMETER data folder)."""
        try:
            folder = self._app.session_folder()
            if folder is None:
                return {"ok": False, "message": "No session yet: connect first."}
            rl_platform.open_folder(folder)
            return {"ok": True, "message": str(folder)}
        except Exception as exc:                        # noqa: BLE001
            return {"ok": False, "message": str(exc)}


def main() -> None:
    import webview

    from rootline_common import applog, lifecycle, runinfo
    try:
        applog.setup(paths.CODE)            # %LOCALAPPDATA%\\Rootline\\Logs\\EMETER.log
    except OSError as exc:
        logging.basicConfig(level=logging.INFO)
        LOG.error("File logging disabled: %s", exc)
    from rootline_common import ui as rl_ui
    from rootline_common import platform as rl_platform
    rl_platform.require_windows("Energy Meter (Modbus RTU)")  # Windows 10/11 only: a clear message elsewhere [B1-003]
    rl_ui.check_config(gui=True)  # invalid config.json: message, exit 4 [B6-001]
    app = EnergyMeterApp()
    lifecycle.install_shutdown(lambda: app.shutdown("closed (logoff, shutdown or console window)"))
    runinfo.register(paths.CODE)
    window = webview.create_window("Energy Meter", html=paths.UI_FILE.read_text(encoding="utf-8"),
                                   js_api=Bridge(app), width=1500, height=950, min_size=(1100, 680), maximized=True)
    window.events.closing += lambda: app.shutdown()
    try:
        webview.start()
    finally:
        app.shutdown()
        runinfo.unregister(paths.CODE)


__all__ = ["EnergyMeterApp", "Bridge", "main"]
