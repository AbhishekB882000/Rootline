"""Load_Sim -- the load-test jig: one Infy BEG1K075G bidirectional 22 kW module (the "SMR")
on CAN bus 1, in load (grid-inverter) mode.

    py load_sim.py

What it does:
  * manual control: load mode, cut-off and sink current, Power ON / OFF, Identify;
  * AC charger test: step / random (V, I) sequences with a CSV data log;
  * automatic load: connects to the charger over BLE (the Bluetooth ATE's protocol), reads
    its rated current every interval (default 500 ms) and sets the module's DC current to
    the equivalent of that AC load (auto_load.py);
  * free recording of every live value, and the bus logs;
  * unattended running: a fault never ends a run (recovery.py), and a run cut off by a crash, a
    power cut or a Windows restart goes on when the app starts again (session_store.py).

Where the files go (Rootline, decisions D4-D6):
  * test data: one Rootline session folder, {dataRoot}\\LOAD-SIM\\<YYYY-MM>\\<session>\\, started by
    Connect, Start recording or a resumed run, and ended when Load_Sim is idle again (not
    connected, nothing running or recording). Everything of that time goes in it: bus_NNN.log,
    raw_<port>_NNN.log, events.log, the AC test / EV simulator / recording CSVs and PDFs. A run
    resumed after a restart goes on in its own session folder (Session.reopen).
  * settings: config.json tools.LOAD-SIM; the resume checkpoint: %APPDATA%\\Rootline\\LOAD-SIM\\.
  * the app log: %LOCALAPPDATA%\\Rootline\\Logs\\LOAD-SIM.log. Nothing is written in this folder.

One pywebview window, no web server and no port. The page (ui/index.html) calls the
Python methods of `Bridge` directly through js_api.

Safety:
  * The module is only switched on by the operator's "Power ON", the AC test, or the
    automatic load -- each after load mode and its set-points.
  * While the AC test or the automatic load owns the module, manual Apply / ON are refused;
    Power OFF always works and also ends them.
  * Disconnect and closing the window send module OFF. If the app dies, the module switches
    itself off after 10 s without a frame.
  * A resumed run first confirms the module OFF, then re-arms it exactly like a start. Critical
    faults stay latched, across a restart too, until the operator acknowledges them.
  * Only load (grid-inverter) mode is ever sent; rectifier mode is refused (smr_can).
  * Set-points are checked against the limits the module reports about itself.
"""
from __future__ import annotations

import concurrent.futures
import json
import logging
import os
import shutil
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import smr_can as SMR  # noqa: E402
import logfile  # noqa: E402
import test_sequencer as TS  # noqa: E402
import recorder as REC  # noqa: E402
import auto_load as AL  # noqa: E402
import ble_link  # noqa: E402
import ev_data  # noqa: E402
import ev_profile as EVP  # noqa: E402
import ev_sim  # noqa: E402
import can_hold  # noqa: E402
import recovery as R  # noqa: E402
import session_store  # noqa: E402
from rootline_common import applog, lifecycle, migrate, runinfo  # noqa: E402
from rootline_common import config as rl_config  # noqa: E402
from rootline_common import paths as rl_paths  # noqa: E402
from rootline_common import platform as rl_platform  # noqa: E402
from rootline_common import session as rl_session  # noqa: E402
from rootline_common import ui as rl_ui  # noqa: E402
from rootline_common.errors import RootlineError  # noqa: E402

log = logging.getLogger("load_sim")

APP_TITLE = "Load_Sim  -  Exicom"
CODE = session_store.CODE                # LOAD-SIM
BUS_NAME = "load_sim"
#: Fallback limits until the module has reported its own (registers 11 30..33).
#: BEG1K075G: 1000 V DC port, 22 kW; the how-to guide releases the limit at 90 A.
DEFAULT_MAX_V = 1000.0
DEFAULT_MAX_A = 90.0
#: Read only, committed: the starting values until the operator saves their own (config.json).
SHIPPED_DEFAULTS_FILE = HERE / "load_sim_settings.defaults.json"
#: Per-PC files of earlier versions, moved out once at start (move_out_of_install_folder).
OLD_SETTINGS_FILE = HERE / "load_sim_settings.json"
OLD_SESSION_FILE = HERE / session_store.FILE_NAME
#: Where the resume checkpoint lives; None = %APPDATA%\Rootline\LOAD-SIM (tests set a folder).
STATE_DIR: Optional[Path] = None
KIND_NAMES = {"test": "The AC test", "auto": "The automatic load", "ev": "The EV simulator"}
BLE_RESET_AFTER = 5          # failed BLE connections in a row before the link is rebuilt
DEFAULTS: Dict[str, Dict[str, Any]] = {
    # sys_current: also send 10 02 (system discharge current) with every current set;
    # auto_switch: send 11 26 = A2 after load mode. Both from the NPI grid-on script.
    "bus": {"interface": "ixxat", "channel": "0", "addr": "00", "sys_current": True, "auto_switch": True},
    "test_ac": dict(TS.DEFAULTS),
    "recorder": {"interval_s": 1.0},
    "auto": {"interval_ms": AL.INTERVAL_MS[2], "power_factor": AL.POWER_FACTOR[2],
             "efficiency_pct": AL.EFFICIENCY_PCT[2], "aux_power_w": AL.AUX_POWER_W[2],
             "current_limit_a": AL.CURRENT_LIMIT_A[2], "cutoff_v": AL.CUTOFF_V[2], "trip_pct": AL.TRIP_PCT[2],
             "rated_cmd": ble_link.DEFAULT_RATED,
             "ble_address": ""},
    # EV Simulator. Profile values left out here come from EV_Sim.xlsx (sheet Settings).
    "ev": {"xlsx_path": "", "vehicle_id": "", "start_soc": 0.0, "time_factor": 1, "rampup_mode": "time",
           "taper": False, "soc_source": "measured", "read_state": True, "follow_state": True,
           "accuracy_pct": 5.0, "accuracy_min_a": 0.5, "rampup_margin_s": 5.0,
           "repeat": True},          # a full battery starts the next session, until Stop
    "recovery": R.Policy().to_dict(),
}
#: EV form fields that override the spreadsheet's Settings for one run -> (Settings name, kind)
EV_SHEET_FIELDS = {"rampup_time_s": "Rampup_Time_s", "rampup_end_soc": "Rampup_End_SOC",
                   "rampdown_start_soc": "Rampdown_Start_SOC", "taper_start_soc": "Taper_Start_SOC",
                   "taper_end_fraction": "Taper_End_Fraction", "efficiency": "Charge_Efficiency"}


def _overlay(data: Dict[str, Dict[str, Any]], saved: Any) -> None:
    if not isinstance(saved, dict):
        return
    for sect, dflt in DEFAULTS.items():
        if isinstance(saved.get(sect), dict):
            data[sect].update({k: saved[sect][k] for k in dflt if k in saved[sect]})


def load_settings() -> Dict[str, Dict[str, Any]]:
    """DEFAULTS, then the shipped load_sim_settings.defaults.json, then config.json
    tools.LOAD-SIM [A1-001]. An unreadable source is logged and skipped."""
    data = json.loads(json.dumps(DEFAULTS))
    try:
        if SHIPPED_DEFAULTS_FILE.is_file():
            _overlay(data, json.loads(SHIPPED_DEFAULTS_FILE.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError) as exc:
        log.warning("shipped defaults %s not read: %s", SHIPPED_DEFAULTS_FILE.name, exc)
    try:
        _overlay(data, rl_config.tool_settings(CODE))
    except Exception:  # damaged config.json: the defaults, the reason in the app log
        log.exception("Load_Sim settings could not be read from config.json; defaults used")
    return data


def save_settings(section: str, **vals: Any) -> None:
    """Into config.json tools.LOAD-SIM. A failure is logged and does not fail a start."""
    try:
        saved = rl_config.tool_settings(CODE)
        sect = saved.get(section) if isinstance(saved.get(section), dict) else {}
        sect.update({k: v for k, v in vals.items() if k in DEFAULTS[section]})
        saved[section] = sect
        rl_config.save_tool_settings(CODE, saved)
    except Exception:  # a locked or damaged config.json must not fail a start: logged
        log.exception("Load_Sim settings (%s) not saved to config.json", section)


def state_dir() -> Path:
    return STATE_DIR if STATE_DIR is not None else rl_paths.user_config_dir() / CODE


def move_out_of_install_folder() -> None:
    """Once, at start [A1-001]: the per-PC load_sim_settings.json goes into config.json (renamed
    *.migrated; its old log folder is dropped: the data root replaces it), and the resume
    checkpoint load_sim_session.json(.bak) moves to %APPDATA%\\Rootline\\LOAD-SIM. Old logs\\ data
    is left where it is."""
    migrate.migrate_settings(CODE, OLD_SETTINGS_FILE, keys=list(DEFAULTS))
    dest = state_dir()
    for old in (OLD_SESSION_FILE, Path(str(OLD_SESSION_FILE) + ".bak")):
        if not old.is_file():
            continue
        target = dest / old.name
        if target.exists():
            log.info("%s already in %s: the old one stays in the program folder", old.name, dest)
            continue
        dest.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old), str(target))
        log.info("resume checkpoint %s moved to %s", old.name, dest)


def _chan(ch: str) -> Any:
    ch = str(ch).strip()
    return int(ch) if ch.isdigit() else ch


def _keep_awake(on: bool) -> None:
    """Keep Windows from sleeping while a run is active (the screen may still go dark). Per thread:
    always called from the supervisor."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (0x00000001 if on else 0))


def _autostart_file() -> Optional[Path]:
    base = os.environ.get("APPDATA")
    return Path(base) / "Microsoft/Windows/Start Menu/Programs/Startup/Load_Sim.cmd" if base else None


def _autostart_text() -> str:
    return '@start "Load_Sim" /min "' + str(HERE / "Load_Sim.bat").replace("%", "%%") + '"\r\n'


def autostart_on() -> bool:
    path = _autostart_file()
    try:
        return path is not None and path.read_bytes() == _autostart_text().encode("mbcs", "replace")
    except (OSError, LookupError):
        return False


def set_autostart(on: bool) -> Tuple[bool, str]:
    """Start Load_Sim when this user signs in to Windows (only ever on the operator's request)."""
    path = _autostart_file()
    if path is None:
        return False, "The Windows Startup folder was not found."
    if on:
        path.write_bytes(_autostart_text().encode("mbcs", "replace"))
        return True, "Load_Sim now starts when you sign in to Windows, and resumes an interrupted run."
    path.unlink(missing_ok=True)
    return True, "Load_Sim no longer starts with Windows."


class LoadSim:
    """The module on CAN bus 1, the AC test, the automatic load and the recorder, plus the
    checks between the operator and the hardware."""

    def __init__(self, ble_factory: Any = None, ev_xlsx: Optional[str] = None) -> None:
        self._lock = threading.RLock()
        self.bus = SMR.SMRBus(BUS_NAME)
        saved = load_settings()
        self.policy = R.Policy.from_dict(saved["recovery"])
        self.events = R.EventLog()
        self.store = session_store.SessionStore(state_dir() / session_store.FILE_NAME)
        self._session_lock = threading.RLock()
        self._session: Optional[Dict[str, Any]] = None       # what the session file says
        self._pending: Optional[Dict[str, Any]] = None       # the saved run starts again at this time
        self._checkpoint_due, self._closing = threading.Event(), threading.Event()
        self._can_args: Optional[Tuple[str, str, str]] = None
        self._can_wanted = False                             # False after Disconnect: don't reopen it
        self._ble_address, self._ble_fails = "", 0
        self._ble_factory = ble_factory or ble_link.BleLink
        self.bus.sys_current = bool(saved["bus"].get("sys_current", True))
        self.bus.auto_switch = bool(saved["bus"].get("auto_switch", True))
        self.test: Any = None                      # the current / last TestRun
        self.recorder: Any = None                  # the current / last DataRecorder
        self.auto: Any = None                      # the current / last AutoLoad
        self.ble_status = {"state": "disconnected", "detail": ""}
        self.ble: Any = None
        self.ble_error = ble_link.IMPORT_ERROR
        if not self.ble_error:
            try:
                self.ble = self._ble_factory(on_state=self._ble_state)
            except Exception as exc:
                self.ble_error = f"BLE unavailable: {exc}"
        # the Rootline session: all data files of the time Load_Sim is in use [A3-001, A3-002]
        self._rl_lock = threading.RLock()
        self.rl: Any = None                        # the open rootline_common Session, or None
        self.last_session_dir: Optional[Path] = None
        self._rl_runs: List[Dict[str, Any]] = []   # the runs of the open session (session.json notes.runs)
        self.data_root_error = ""                  # why the last session could not start
        #: Asks the operator for a folder (the window's folder dialog); None: never asks (tests, resume)
        self.ask_folder: Optional[Callable[[], str]] = None
        self.ev: Any = None                        # the current / last EvSimLoad
        self._last_raw: Dict[str, Dict[str, Any]] = {}   # what each kind was last started with (Start again)
        # A saved path that no longer exists falls back to EV_Sim.xlsx next to this script.
        saved_xlsx = str(saved["ev"].get("xlsx_path") or "")
        self.ev_catalogue = ev_data.load(ev_xlsx or (saved_xlsx if saved_xlsx and Path(saved_xlsx).is_file() else None))
        self._supervisor = threading.Thread(target=self._supervise, name="supervisor", daemon=True)
        self._supervisor.start()

    # -- link ---------------------------------------------------------------
    def connect(self, interface: str, channel: str, addr: str) -> Tuple[bool, str]:
        interface, channel = (interface or "ixxat").strip(), str(channel).strip()
        try:
            a = int(str(addr or "0").strip(), 16)
        except ValueError:
            return False, "Module address must be hex, 00 to 3E."
        if not 0 <= a <= 0x3E:
            return False, "Module address must be 00 to 3E (3F is broadcast)."
        with self._rl_lock, self._lock:
            new = self.rl is None
            why = self._need_session(self._device(interface, channel, f"{a:02X}"), "connect")
            if why:
                return False, why
            try:
                self.bus.open(interface, _chan(channel), a)
            except Exception as exc:
                why = (f"Could not open {interface} channel {channel}: {exc}. "
                       f"Is the adapter plugged in and not held by another program?")
                if new:
                    self._end_session("failed", reason=why)
                return False, why
            self._can_args, self._can_wanted = (interface, channel, f"{a:02X}"), True
        save_settings("bus", interface=interface, channel=channel, addr=f"{a:02X}")
        return True, (f"Open on {interface} channel {channel} (125 kbit/s). "
                      f"Polling module {a:02X}; it should answer within a second.")

    def disconnect(self) -> Tuple[bool, str]:
        """Ends a running test / load, but NOT one that is held: Disconnect and Connect is one
        way to get CAN back, and the run then resumes."""
        self._can_wanted = False
        self._end_owners(keep_held=True)
        held = self._owner()
        if not self.bus.connected:
            self._end_session_if_idle()
            return True, "Not connected."
        self.bus.close()
        self._end_session_if_idle()
        return True, ("Module OFF sent and channel closed."
                      + (f" {self._Owner()} is still waiting: Connect again to resume it, or End it."
                         if held else ""))

    def _end_owners(self, hard: bool = False, keep_held: bool = False) -> None:
        """Stop the AC test / automatic load / EV simulator (each switches the module OFF
        itself), and forget one that is about to start again. The EV simulator ramps to 0 A
        first unless `hard` (Power OFF). With `keep_held`, a held run is left waiting."""
        self._cancel_pending("Cancelled by the operator.")
        for owner in (self.test, self.auto, self.ev):
            if owner is None or not owner.active or (keep_held and owner.held):
                continue
            if owner is self.ev:
                owner.stop(soft=not hard)
            else:
                owner.stop()

    # -- a held run: Resume now (or Acknowledge) / Start again / End (recovery.py) -
    def _run_of(self, kind: str) -> Any:
        return {"test": self.test, "auto": self.auto, "ev": self.ev}.get(kind)

    def run_resume(self, kind: str) -> Tuple[bool, str]:
        run = self._run_of(kind)
        if run is None or not run.held:
            return False, "It is not waiting."
        return run.recovery.request_resume(run)

    def run_restart(self, kind: str) -> Tuple[bool, str]:
        """End the held run (its CSV / PDF are written) and start a new one with the same
        settings, from the beginning."""
        run, raw = self._run_of(kind), self._last_raw.get(kind)
        if run is None or not run.held:
            return False, "It is not waiting."
        if raw is None:
            return False, "The settings of this run are not known; End it and start it again by hand."
        ok, why = can_hold.ready(self.bus)
        if not ok:
            return False, f"Cannot start again yet: {why}."
        if kind != "test" and not (self.ble is not None and self.ble.connected):
            return False, "Cannot start again yet: the charger is not connected over BLE."
        if kind == "ev":
            run.stop(soft=False)
        else:
            run.stop()
        start = {"test": self.test_start, "auto": self.auto_start, "ev": self.ev_start}[kind]
        ok, msg = start(dict(raw))
        return ok, ("Started again from the beginning (the previous run's CSV / PDF are kept). " + msg if ok
                    else f"The held run was ended, but starting again failed: {msg}")

    def run_end(self, kind: str) -> Tuple[bool, str]:
        stop = {"test": self.test_stop, "auto": self.auto_stop, "ev": self.ev_stop}.get(kind)
        if stop is None:
            return False, "Unknown run."
        return stop()

    # -- manual control -----------------------------------------------------
    def _owner(self) -> str:
        if self.test is not None and self.test.active:
            return "the AC test"
        if self.auto is not None and self.auto.active:
            return "the automatic load"
        if self.ev is not None and self.ev.active:
            return "the EV simulator"
        pending, rec = self._pending, self._session
        if pending is not None and rec is not None:      # about to start again by itself
            name = KIND_NAMES[rec["kind"]]
            return name[0].lower() + name[1:]
        return ""

    def _Owner(self) -> str:
        """_owner() for the start of a sentence ("The AC test ...")."""
        owner = self._owner()
        return owner[:1].upper() + owner[1:]

    def limits(self) -> Tuple[float, float, float]:
        v = self.bus.values
        return (float(v.get("min_v") or 0.0), float(v.get("max_v") or DEFAULT_MAX_V),
                float(v.get("max_a") or DEFAULT_MAX_A))

    def apply(self, volts: float, amps: float) -> Tuple[bool, str]:
        """Load mode set-points (does not switch on): `amps` = DC current it sinks,
        `volts` = cut-off (it stops sinking if the DC port falls below this)."""
        b = self.bus
        if not b.connected:
            return False, "Connect first."
        owner = self._owner()
        if owner:
            return False, f"{self._Owner()} is driving the module. Stop it to control the module by hand."
        _min_v, max_v, max_a = self.limits()
        if not (0 < volts <= max_v):
            return False, f"Cut-off voltage must be above 0 and at most {max_v:g} V."
        if not (0 <= amps <= max_a):
            return False, f"Sink current must be 0 to {max_a:g} A."
        b.set_mode(SMR.MODE_INVERTER)
        b.set_cutoff(volts)
        b.set_current(amps)
        live = "Applied live." if b.commanded_on else "Press Power ON to start."
        return True, f"Sink up to {amps:g} A, stop below {volts:g} V. {live}"

    def set_options(self, sys_current: bool, auto_switch: bool) -> Tuple[bool, str]:
        """The two NPI-script commands. They take effect at the next Apply / test point /
        automatic-load start (the next mode and current set)."""
        b = self.bus
        b.sys_current, b.auto_switch = bool(sys_current), bool(auto_switch)
        save_settings("bus", sys_current=b.sys_current, auto_switch=b.auto_switch)
        on_off = lambda x: "ON" if x else "OFF"                       # noqa: E731
        return True, (f"10 02 system current {on_off(b.sys_current)}, "
                      f"11 26 auto switching {on_off(b.auto_switch)}. Used from the next Apply / start.")

    def power(self, on: bool) -> Tuple[bool, str]:
        b = self.bus
        if not b.connected:
            return False, "Connect first."
        owner = self._owner()
        if owner:
            if not on:          # OFF is always allowed: it also ends the test / automatic load
                self._end_owners(hard=True)
                b.power(False)
                return True, f"Module OFF sent; {owner} stopped."
            return False, f"{self._Owner()} is driving the module; it switches it on itself."
        if on and b.commanded_mode is None:
            return False, "Apply the set-points first (power-on order: load mode, V/I, ON)."
        if on and not b.values_at.get("dc_v"):
            return False, "The module has not answered yet; check wiring, 120 ohm ends and address."
        b.power(on)
        return True, f"Module {'ON' if on else 'OFF'} sent."

    def blink(self) -> Tuple[bool, str]:
        b = self.bus
        if not b.connected:
            return False, "Connect first."
        b.blink(True)
        threading.Timer(5.0, lambda: b.connected and b.blink(False)).start()
        return True, "Green LED blinking for 5 s -- that is the module on this bus."

    # -- AC charger test ----------------------------------------------------
    def test_start(self, raw: Dict[str, Any], restore: Optional[Dict[str, Any]] = None,
                   session_no: int = 1) -> Tuple[bool, str]:
        """`restore` (also for auto_start / ev_start): the saved progress of a run that goes on
        after a restart. It starts held, so the module and charger need not be ready yet."""
        if restore is None and self._owner():
            return False, f"{self._Owner()} is running. Stop it first."
        cfg = dict(TS.DEFAULTS)
        try:
            for k in ("v_min", "v_max", "v_step", "i_min", "i_max", "i_step", "dwell_s", "sample_s"):
                if k in raw:
                    cfg[k] = float(raw[k])
            for k in ("random_points", "loops"):
                if k in raw:
                    cfg[k] = int(float(raw[k]))
        except (TypeError, ValueError):
            return False, "Every test field must be a number."
        cfg["pattern"] = "random" if raw.get("pattern") == "random" else "step"
        cfg["repeat"] = raw.get("repeat") is True
        why = TS.check_shape(cfg)
        if why:
            return False, why
        if restore is not None:
            self.test = TS.TestRun(cfg, self, restore)
            self.test.start()
            self._begin_session(self.test, raw, session_no)
            return True, "AC test resumed."
        s = self.bus
        if not s.connected or not s.snapshot()["answering"]:
            return False, "The module is not connected and answering."
        if s.commanded_on:
            return False, "Switch the module OFF first: the AC test switches it on itself."
        min_v, max_v, max_a = self.limits()
        if cfg["v_max"] > max_v:
            return False, f"Voltage max {cfg['v_max']:g} V is above the module's {max_v:g} V."
        if cfg["v_min"] < min_v:
            return False, f"Cut-off min {cfg['v_min']:g} V is below the module's {min_v:g} V."
        if cfg["i_max"] > max_a:
            return False, f"Current max {cfg['i_max']:g} A is more than the module can sink ({max_a:g} A)."
        self.test = TS.TestRun(cfg, self)
        self.test.start()
        self._begin_session(self.test, raw)
        save_settings("test_ac", **cfg)
        pts = self.test.points_per_loop
        return True, (f"AC test started: {cfg['pattern']}, {pts} point(s) x {self.test._loops_text()} loop(s), "
                      f"{cfg['dwell_s']:g} s each. Data: {self.test.csv_path}")

    def test_stop(self) -> Tuple[bool, str]:
        if self.test is None or not self.test.active:
            return True, "The test was about to resume: cancelled." if self._cancel_pending("Cancelled by the operator.") else "No test is running."
        self.test.stop()
        return True, "Test stopped, module switched off."

    # -- charger BLE + automatic load ----------------------------------------
    def _ble_state(self, state: str, detail: str) -> None:
        self.ble_status = {"state": state if state in ("connected", "connecting") else "disconnected",
                           "detail": detail}

    def ble_scan(self) -> Dict[str, Any]:
        if self.ble is None:
            return {"ok": False, "devices": [], "message": self.ble_error}
        try:
            devices = self.ble.scan().result(ble_link.SCAN_TIMEOUT_S + 10)
        except Exception as exc:
            return {"ok": False, "devices": [], "message": ble_link.describe_error(exc, "BLE scan")}
        return {"ok": True, "devices": [{"address": a, "name": n, "rssi": r} for a, n, r in devices],
                "message": f"{len(devices)} BLE device(s) found." if devices else
                "No BLE devices found. Check the charger is powered and Bluetooth is on."}

    def ble_connect(self, text: str) -> Tuple[bool, str]:
        if self.ble is None:
            return False, self.ble_error
        address = ble_link.parse_address(text)
        if not address:
            return False, "Scan and pick the charger, or type its BLE address (e.g. AC:D9:29:8E:5E:0B)."
        try:
            self.ble.connect(address).result(ble_link.ble_config.CONNECT_TIMEOUT_S + 15)
        except Exception as exc:
            if ble_link._POLICY_BLOCK.search(str(exc)):
                return False, ble_link.describe_error(exc, f"BLE connection to {address}")
            return False, self.ble_status.get("detail") or f"BLE connection to {address} failed: {exc}"
        self._ble_address, self._ble_fails = address, 0
        save_settings("auto", ble_address=address)
        return True, f"Charger connected over BLE ({address})."

    def ble_disconnect(self) -> Tuple[bool, str]:
        if self.ble is None:
            return True, "BLE is not available."
        if (self.auto is not None and self.auto.active) or (self.ev is not None and self.ev.active):
            return False, f"Stop {self._owner()} first."
        try:
            self.ble.disconnect().result(15)
        except Exception as exc:
            return False, f"BLE disconnect did not complete: {exc}"
        return True, "BLE disconnected."

    @staticmethod
    def _auto_settings(raw: Dict[str, Any], phases: Optional[str]) -> "AL.AutoSettings":
        """The automatic-load fields (also used by the EV simulator). Raises ValueError."""
        try:
            numbers = {k: float(raw.get(k)) for k in ("interval_ms", "power_factor", "efficiency_pct",
                                                      "aux_power_w", "current_limit_a", "cutoff_v", "trip_pct")}
        except (TypeError, ValueError):
            raise ValueError("Every automatic-load field must be a number.") from None
        return AL.AutoSettings(
            phases=phases,
            interval_s=numbers["interval_ms"] / 1000,
            power_factor=numbers["power_factor"],
            efficiency=numbers["efficiency_pct"] / 100,
            aux_power_w=numbers["aux_power_w"],
            current_limit_a=numbers["current_limit_a"],
            cutoff_v=numbers["cutoff_v"],
            trip_pct=numbers["trip_pct"],
            rated_cmd=ble_link.rated_choice(raw.get("rated_cmd")),
        ).validate()

    def _ready_to_drive(self, settings: "AL.AutoSettings", who: str) -> str:
        """Why the module / charger is not ready for an automatic run ('' = ready)."""
        s = self.bus
        if not s.connected or not s.snapshot()["answering"]:
            return "Connect the module first: it must be connected and answering on CAN."
        if s.commanded_on:
            return f"Switch the module OFF first: {who} switches it on itself."
        if self.ble is None or not self.ble.connected:
            return "Connect the charger over BLE first."
        dc_v = s.values.get("dc_v")
        if isinstance(dc_v, float) and settings.cutoff_v >= dc_v:
            return (f"Cut-off {settings.cutoff_v:g} V must be below the DC voltage the module sees "
                    f"({dc_v:g} V), or it sinks nothing.")
        return ""

    def auto_start(self, raw: Dict[str, Any], restore: Optional[Dict[str, Any]] = None,
                   session_no: int = 1) -> Tuple[bool, str]:
        if restore is None and self._owner():
            return False, f"{self._Owner()} is running. Stop it first."
        try:
            settings = self._auto_settings(raw, raw.get("phases") or None)
        except ValueError as exc:
            return False, str(exc)
        why = "" if restore is not None else self._ready_to_drive(settings, "the automatic load")
        if why:
            return False, why
        try:
            definitions = ble_link.load_definitions(rated=settings.rated_cmd)
        except ble_link.BleError as exc:
            return False, str(exc)
        self._ble_address = getattr(self.ble, "address", "") or self._ble_address
        self.auto = AL.AutoLoad(self, settings, self.ble, definitions, restore)
        self.auto.start()
        self._begin_session(self.auto, raw, session_no)
        save_settings("auto", interval_ms=round(settings.interval_s * 1000), power_factor=settings.power_factor,
                      efficiency_pct=round(settings.efficiency * 100, 1), aux_power_w=settings.aux_power_w,
                      current_limit_a=settings.current_limit_a, cutoff_v=settings.cutoff_v,
                      trip_pct=settings.trip_pct, rated_cmd=settings.rated_cmd)
        return True, (f"Automatic load started: {AL.PHASE_NAMES[settings.phases]}, rated current from "
                      f"{settings.rated_cmd}, every "
                      f"{settings.interval_s * 1000:g} ms. The module switches on after the first confirmed current.")

    def auto_stop(self) -> Tuple[bool, str]:
        if self.auto is None or not self.auto.active:
            return True, ("The automatic load was about to resume: cancelled."
                          if self._cancel_pending("Cancelled by the operator.") else "The automatic load is not running.")
        self.auto.stop()
        return True, f"Automatic load stopped. {self.auto.outcome}"

    # -- EV simulator ---------------------------------------------------------
    def ev_reload(self, path: str = "") -> Tuple[bool, str]:
        if self.ev is not None and self.ev.active:
            return False, "Stop the EV simulator first."
        path = str(path or "").strip().strip('"')
        cat = ev_data.load(path or None)
        self.ev_catalogue = cat
        if cat.error:
            return False, cat.error
        save_settings("ev", xlsx_path=path)
        return True, (f"{len(cat.vehicles)} vehicle(s) from {cat.path}."
                      + (" " + " ".join(cat.warnings) if cat.warnings else ""))

    def ev_detect_phases(self) -> Dict[str, Any]:
        """The charger's phase configuration from 10AC56 (1 / 3)."""
        if self.ble is None or not self.ble.connected:
            return {"ok": False, "message": "Connect the charger over BLE first."}
        if self._owner():
            return {"ok": False, "message": f"{self._Owner()} is running; it uses the BLE link."}
        try:
            value = self.ble.read_int(ble_link.load_enum(ev_sim.PHASE_CONFIG_HEADER))
        except ble_link.BleError as exc:
            return {"ok": False, "message": f"Could not read the phase configuration: {exc}"}
        if value not in (1, 3):
            return {"ok": False, "message": f"10AC56 answered {value}, not 1 or 3: choose the configuration by hand."}
        return {"ok": True, "phases": "three" if value == 3 else "single",
                "message": f"The charger reports {value}-phase (10AC56). Check it matches the wiring."}

    def ev_start(self, raw: Dict[str, Any], restore: Optional[Dict[str, Any]] = None,
                 session_no: int = 1) -> Tuple[bool, str]:
        if restore is None and self._owner():
            return False, f"{self._Owner()} is running. Stop it first."
        cat = self.ev_catalogue
        if cat.error:
            return False, cat.error
        vehicle = cat.get(str(raw.get("vehicle_id") or ""))
        if vehicle is None:
            return False, "Choose a vehicle."
        charger = raw.get("phases")
        if charger not in AL.PHASE_NAMES:
            return False, "Select the charger configuration: single-phase or three-phase."
        charger_phases = 3 if charger == AL.THREE_PHASE else 1
        used = EVP.phases_used(vehicle.obc_phases, charger_phases)
        sheet = cat.settings
        try:
            settings = self._auto_settings(raw, AL.THREE_PHASE if used == 3 else AL.SINGLE_PHASE)
            num = lambda k, d: float(raw[k]) if raw.get(k) not in (None, "") else float(d)  # noqa: E731
            profile = EVP.ProfileParams(
                start_soc=num("start_soc", 0.0),
                rampup_mode=str(raw.get("rampup_mode") or EVP.RAMPUP_TIME),
                rampup_time_s=num("rampup_time_s", sheet["Rampup_Time_s"]),
                rampup_end_soc=num("rampup_end_soc", sheet["Rampup_End_SOC"]),
                rampdown_start_soc=num("rampdown_start_soc", sheet["Rampdown_Start_SOC"]),
                taper=bool(raw.get("taper")),
                taper_start_soc=num("taper_start_soc", sheet["Taper_Start_SOC"]),
                taper_end_fraction=num("taper_end_fraction", sheet["Taper_End_Fraction"]))
            ev = ev_sim.EvSettings(
                vehicle_id=vehicle.vehicle_id, charger_phases=charger_phases,
                time_factor=num("time_factor", 1), soc_source=str(raw.get("soc_source") or "measured"),
                read_state=raw.get("read_state", True) is not False,
                follow_state=raw.get("follow_state", True) is not False,
                efficiency=num("efficiency", sheet["Charge_Efficiency"]), profile=profile,
                tol=EVP.Tolerances(accuracy_pct=num("accuracy_pct", 5.0), accuracy_min_a=num("accuracy_min_a", 0.5),
                                   rampup_margin_s=num("rampup_margin_s", 5.0))).validate()
        except (TypeError, ValueError) as exc:
            return False, str(exc) if str(exc) else "Every EV simulator field must be a number."
        why = "" if restore is not None else self._ready_to_drive(settings, "the EV simulator")
        if why:
            return False, why
        try:
            definitions = ble_link.load_definitions(rated=settings.rated_cmd)
        except ble_link.BleError as exc:
            return False, str(exc)
        state_def, note = None, ""
        if ev.read_state or ev.follow_state:
            try:
                state_def = ble_link.load_enum(ev_sim.STATE_HEADER)
            except ble_link.BleError as exc:
                note = f" Charger state not read: {exc}"
                if ev.follow_state:
                    return False, f"'Follow the charger state' needs {ev_sim.STATE_HEADER}: {exc}"
        self._ble_address = getattr(self.ble, "address", "") or self._ble_address
        p, repeat = ev.profile, raw.get("repeat") is True
        # the values used, not the form's: the spreadsheet may change before a restart
        raw = {**raw, "start_soc": p.start_soc, "rampup_time_s": p.rampup_time_s, "rampup_end_soc": p.rampup_end_soc,
               "rampdown_start_soc": p.rampdown_start_soc, "taper_start_soc": p.taper_start_soc,
               "taper_end_fraction": p.taper_end_fraction, "efficiency": ev.efficiency}
        self.ev = ev_sim.EvSimLoad(self, settings, self.ble, definitions, vehicle, ev, state_def,
                                   restore=restore, session_no=session_no)
        self.ev.start()
        self._begin_session(self.ev, raw, session_no)
        save_settings("ev", vehicle_id=vehicle.vehicle_id, start_soc=p.start_soc, time_factor=ev.time_factor,
                      rampup_mode=p.rampup_mode, taper=p.taper, soc_source=ev.soc_source,
                      read_state=ev.read_state, follow_state=ev.follow_state, accuracy_pct=ev.tol.accuracy_pct,
                      accuracy_min_a=ev.tol.accuracy_min_a, rampup_margin_s=ev.tol.rampup_margin_s, repeat=repeat)
        return True, (f"EV simulator started: {vehicle.display_name} on a {AL.PHASE_NAMES[charger].lower()} charger "
                      f"(EV draws on {used} phase{'s' if used == 3 else ''}), {ev.time_factor:g}x, from "
                      f"{p.start_soc:g} % SOC{', repeated until Stop' if repeat else ''}. "
                      "The module switches on after the first confirmed current." + note)

    def ev_pause(self) -> Tuple[bool, str]:
        if self.ev is None or not self.ev.active:
            return True, "The EV simulator is not running."
        return True, self.ev.pause()

    def ev_resume(self) -> Tuple[bool, str]:
        if self.ev is None or not self.ev.active:
            return True, "The EV simulator is not running."
        return True, self.ev.resume()

    def ev_stop(self) -> Tuple[bool, str]:
        if self.ev is None or not self.ev.active:
            return True, ("The EV simulator was about to start again: cancelled."
                          if self._cancel_pending("Cancelled by the operator.") else "The EV simulator is not running.")
        self.ev.stop(soft=True)
        return True, f"EV simulator stopped. {self.ev.outcome}"

    # -- what a run needs to recover (recovery.HeldRun) --------------------------
    def reopen_can(self) -> Optional[str]:
        """Open the last CAN channel again. '' = open, text = why not, None = not wanted (the
        operator pressed Disconnect, or never connected)."""
        with self._lock:
            if not self._can_wanted or not self._can_args:
                return None
            if self.bus.connected:
                return ""
            interface, channel, addr = self._can_args
            try:
                self.bus.open(interface, _chan(channel), int(addr, 16))
                return ""
            except Exception as exc:
                return f"CAN {interface} channel {channel} could not be opened: {exc}"

    def ble_reconnect(self, stop: threading.Event) -> str:
        """Connect the charger again ('' = connected). Gives up at once when `stop` is set. Every
        BLE_RESET_AFTER failures in a row the whole BLE link is rebuilt."""
        address = self._ble_address or load_settings()["auto"].get("ble_address", "")
        if not address:
            return "The charger's BLE address is not known: connect it by hand."
        if self.ble is None or (self._ble_fails and self._ble_fails % BLE_RESET_AFTER == 0):
            self._reset_ble()
        if self.ble is None:
            return self.ble_error
        future = self.ble.connect(address)
        deadline = time.monotonic() + ble_link.ble_config.CONNECT_TIMEOUT_S + 15
        while True:
            if stop.is_set() or time.monotonic() > deadline:
                future.cancel()
                self._ble_fails += 1
                return "stopped" if stop.is_set() else f"The BLE connection to {address} timed out."
            try:
                future.result(0.1)
                self._ble_fails = 0
                return ""
            except concurrent.futures.TimeoutError as exc:
                if future.done():                      # bleak's own timeout, not ours
                    self._ble_fails += 1
                    return f"The charger {address} was not found over BLE ({exc or 'timeout'})."
            except Exception as exc:
                self._ble_fails += 1
                return ble_link.describe_error(exc, f"BLE connection to {address}") + "."

    def ble_drop(self) -> None:
        """Close a link that is connected but does not answer."""
        try:
            self.ble.disconnect().result(15)
        except Exception:
            log.debug("dropping a link that does not answer: the reconnect follows", exc_info=True)  # reviewed

    def _reset_ble(self) -> None:
        self.events.write("app", "", f"BLE: {self._ble_fails} failed connections in a row, rebuilding the BLE link.")
        old, self.ble = self.ble, None
        try:
            if old is not None:
                old.close()
            self.ble = self._ble_factory(on_state=self._ble_state)
            self.ble_error = ""
        except Exception as exc:
            self.ble_error = f"BLE unavailable: {exc}"

    # -- the session file: checkpoints, restart, repeat ---------------------------
    def _run(self) -> Any:
        """The run that is active now, or None."""
        return next((r for r in (self.test, self.auto, self.ev) if r is not None and r.active), None)

    def _begin_session(self, run: Any, raw: Dict[str, Any], session_no: int = 1) -> None:
        self._last_raw[run.session_kind] = dict(raw)
        with self._session_lock:
            self._pending = None
            self._session = {"kind": run.session_kind, "raw": dict(raw), "session_no": session_no,
                             "started": (self._session or {}).get("started", time.time()) if run.restore else time.time()}
        self.checkpoint()

    def checkpoint(self, status: str = "", run: Any = None, reason: str = "") -> None:
        """Write the session file: the run, its settings, its last committed point."""
        with self._session_lock:
            run = run or self._run()
            if self._session is None or run is None or run.session_kind != self._session["kind"]:
                return
            rec = run.recovery
            latched = rec.holding and rec.latched
            self._session.update(
                status=status or ("latched" if latched else "running"), saved_at=time.time(),
                reason=reason or (rec.fault.text if latched and rec.fault else ""), where=run.where(),
                can=list(self._can_args) if self._can_args else None, ble_address=self._ble_address,
                rl_dir=str(self.rl.dir) if self.rl is not None else self._session.get("rl_dir"),
                recorder_s=self.recorder.interval_s if self.recorder is not None and self.recorder.active else None,
                progress=run.progress())
            self.store.write(self._session)

    def checkpoint_soon(self) -> None:
        self._checkpoint_due.set()

    def run_ended(self, run: Any) -> None:
        """Called by every run, on its own thread, after the module was switched off."""
        if run is not self._run_of(run.session_kind):
            return                                     # replaced meanwhile
        text = f"{run.message} {run.outcome}".strip()
        self._note_run(run, text)
        if run.recovery.latched and (run.suspending or run.state == "aborted"):      # a latch outlives everything
            self.checkpoint("latched", run, run.recovery.fault.text)
        elif run.suspending:
            self.checkpoint("interrupted", run, text)
        elif run.state in ("complete", "done"):
            if run.session_kind == "ev" and self._session and self._session["raw"].get("repeat") is True:
                self.checkpoint("next", run, text)
                with self._session_lock:
                    self._session.update(session_no=self._session["session_no"] + 1, progress=None)
                    self.store.write(self._session)
                    self._pending = {"at": time.monotonic(), "why": "Repeat until stopped: the next session starts now."}
            else:
                self.checkpoint("finished", run, text)
        elif run.state == "stopped":
            self.checkpoint("stopped", run, text)
        else:                                          # aborted: an error inside the recovery itself
            self.checkpoint("interrupted", run, text)
            with self._session_lock:
                if self._session is not None:
                    self._pending = {"at": time.monotonic() + self.policy.retry_max_s, "why": text}

    def recover_on_start(self) -> None:
        """The app has started: was a run cut off (crash, power cut, Windows restart)?"""
        rec = self.store.read()
        if rec is None or rec.get("kind") not in KIND_NAMES:
            return
        with self._session_lock:
            self._session = rec
            self._can_args = tuple(rec["can"]) if rec.get("can") else self._can_args
            self._ble_address = rec.get("ble_address") or self._ble_address
            status, age_h = rec.get("status"), (time.time() - float(rec.get("saved_at") or 0)) / 3600
            who = KIND_NAMES[rec["kind"]]
            if status in session_store.AUTO:
                text = f"{who} was cut off ({rec.get('where')}), last saved {age_h * 60:.0f} min ago."
                if not self.policy.auto_resume_start or age_h > self.policy.resume_max_age_h:
                    rec["status"] = "stopped"
                    text += " Not resumed by itself: " + ("switched off in the settings." if not self.policy.auto_resume_start
                                                          else f"older than {self.policy.resume_max_age_h:g} h.")
                    self._close_old_session(rec, "Load_Sim stopped during the run; not resumed")
                else:
                    self._pending = {"at": time.monotonic() + self.policy.resume_delay_s, "why": text}
                    text += f" Resuming in {self.policy.resume_delay_s:g} s."
                self.events.write("app", str(rec.get("where") or ""), text)
            elif status == "latched":
                self.events.write("app", str(rec.get("where") or ""), f"{who} is still latched: {rec.get('reason')}")

    def session_resume(self) -> Tuple[bool, str]:
        """Resume the saved run: now instead of after the countdown, one the operator stopped, or
        (= the acknowledgement) one that was latched by a critical fault."""
        run = self._run()
        if run is not None and run.held:
            return run.recovery.request_resume(run)
        with self._session_lock:
            rec = self._session
            if self._run() is not None:
                return False, "A run is already active."
            if rec is None or rec.get("status") == "finished":
                return False, "There is no run to resume."
            if rec.get("status") == "latched":
                self.events.write(rec["kind"], str(rec.get("where") or ""), f"Acknowledged by the operator: {rec.get('reason')}")
            self._pending = {"at": time.monotonic(), "why": "Asked by the operator."}
        return True, (f"Resuming {KIND_NAMES[rec['kind']][4:]}: it connects the module and the charger first, then goes on "
                      "from the last saved point.")

    def session_discard(self) -> Tuple[bool, str]:
        """Don't resume: the saved run stays stopped."""
        with self._session_lock:
            if self._run() is not None:
                return False, "A run is active. Stop it instead."
            self._cancel_pending("Not resumed: cancelled by the operator.")
        return True, "Not resumed. Its data files are kept."

    def _cancel_pending(self, text: str) -> bool:
        with self._session_lock:
            had, self._pending = self._pending is not None, None
            rec = self._session
            if rec is not None and self._run() is None and rec.get("status") in (*session_store.AUTO, "latched"):
                rec["status"], rec["reason"] = "stopped", text
                self.store.write(rec)
                self.events.write(rec["kind"], str(rec.get("where") or ""), text)
                self._close_old_session(rec, text)
        return had

    def _resume_session(self) -> Tuple[bool, str]:
        """Start the saved run again from its last committed point. It begins HELD: it connects
        the module and the charger itself and only then switches ON (recovery.py)."""
        rec = self._session
        if rec is None:
            return False, "There is no run to resume."
        kind, raw = rec["kind"], dict(rec["raw"])
        with self._rl_lock:
            # its own session folder again (bus logs, events, its CSV); nothing starts without one
            why = self._continue_session(rec)
            if why:
                return False, why
            self._can_wanted = True
            if not self.bus.connected:
                self.reopen_can()                          # a failure here is retried by the held run
            if rec.get("recorder_s") and not (self.recorder is not None and self.recorder.active):
                try:
                    ok, text = self.rec_start(rec["recorder_s"])
                    if not ok:
                        self.events.write("app", "", f"The data recording could not be started again: {text}")
                except Exception as exc:
                    self.events.write("app", "", f"The data recording could not be started again: {exc}")
            start = {"test": self.test_start, "auto": self.auto_start, "ev": self.ev_start}[kind]
            return start(raw, restore=dict(rec.get("progress") or {}), session_no=int(rec.get("session_no") or 1))

    def _supervise(self) -> None:
        """Checkpoints, the restart countdown, the next session, and keeping Windows awake."""
        next_checkpoint, awake = 0.0, False
        while not self._closing.is_set():
            due = self._checkpoint_due.wait(0.25)
            try:
                run, now = self._run(), time.monotonic()
                if run is not None and (due or now >= next_checkpoint):
                    self._checkpoint_due.clear()
                    next_checkpoint = now + self.policy.checkpoint_s
                    self.checkpoint()
                elif run is None:
                    self._checkpoint_due.clear()
                with self._session_lock:
                    pending = self._pending
                    if run is None and pending is not None and now >= pending["at"] and not self._closing.is_set():
                        old = self._run_of(self._session["kind"])
                        if old is None or not old._thread.is_alive():      # its report must be finished first
                            ok, why = self._resume_session()
                            if not ok:
                                pending["at"] = time.monotonic() + self.policy.retry_max_s
                                pending["why"] = f"{why} Trying again."
                                self.events.write("app", "", f"The run could not be resumed: {why}")
                if (run is not None or pending is not None) != awake:
                    awake = not awake
                    _keep_awake(awake)
                if run is None and pending is None:
                    self._end_session_if_idle()
            except Exception:
                self.events.write("app", "", "Unexpected error in the supervisor (it goes on)", traceback.format_exc())
                self._closing.wait(1.0)
        _keep_awake(False)

    def set_recovery(self, raw: Dict[str, Any]) -> Tuple[bool, str]:
        policy = R.Policy.from_dict(raw, strict=True)
        self.policy = policy
        run = self._run()
        if run is not None:
            run.recovery.policy = policy
        save_settings("recovery", **policy.to_dict())
        return True, "Recovery settings saved; they apply at once."

    def session_snapshot(self) -> Dict[str, Any]:
        with self._session_lock:
            rec, pending = self._session, self._pending
            if rec is None:
                return {"status": "", "store_error": self.store.error}
            run = self._run()
            return {"held": run is not None and run.held, "held_why": run.recovery.fault.text if run is not None and run.held
                    and run.recovery.fault else "",
                    "raw": dict(rec.get("raw") or {}),       # the settings the run was started with
                    "status": rec.get("status", ""), "kind": rec["kind"], "name": KIND_NAMES[rec["kind"]],
                    "where": rec.get("where", ""), "reason": rec.get("reason", ""), "session_no": rec.get("session_no", 1),
                    "started": rec.get("started"), "saved_at": rec.get("saved_at"), "store_error": self.store.error,
                    "active": run is not None, "pending": pending is not None,
                    "pending_s": max(0, round(pending["at"] - time.monotonic())) if pending else 0,
                    "pending_why": pending["why"] if pending else ""}

    # -- free data recording / log folder -------------------------------------
    def rec_start(self, interval_s: Any) -> Tuple[bool, str]:
        if self.recorder is not None and self.recorder.active:
            return False, "Already recording."
        try:
            iv = float(interval_s)
        except (TypeError, ValueError):
            return False, "Interval must be a number of seconds."
        if not 0.1 <= iv <= 3600:
            return False, "Interval must be 0.1 s to 3600 s."
        with self._rl_lock:
            new = self.rl is None
            why = self._need_session(self._device(*(self._can_args or ())), "recording")
            if why:
                return False, why
            try:
                self.recorder = REC.DataRecorder(self, iv, self.session_folder(),
                                                 started=self.rl.start_time if new else None)
            except OSError as exc:
                why = f"The recording could not be started: {exc}"
                if new:
                    self._end_session("failed", reason=why)
                return False, why
        save_settings("recorder", interval_s=iv)
        return True, f"Recording every {iv:g} s to {self.recorder.csv.path}"

    def rec_stop(self) -> Tuple[bool, str]:
        if self.recorder is None or not self.recorder.active:
            return True, "Not recording."
        self.recorder.stop()
        return True, f"Recording stopped: {self.recorder.csv.total_rows} rows in {len(self.recorder.csv.paths)} file(s)."

    def pick_data_root(self) -> Tuple[bool, str]:
        """Choose the Rootline data folder (the same setting as the Rootline portal's). Not while a
        session is open: its files are being written."""
        if self.rl is not None:
            return False, "A session is open (its files are being written): Disconnect and stop the recording first."
        chosen = self.ask_folder() if self.ask_folder is not None else ""
        if not chosen:
            return False, "No folder chosen: nothing changed."
        try:
            root = rl_config.set_data_root(chosen, actor=rl_platform.windows_user())
        except RootlineError as exc:
            return False, str(exc)
        self.data_root_error = ""
        return True, f"Data folder: {root}. Sessions are saved in {root / CODE}."

    # -- the Rootline session (D6): Connect / Start recording / a resumed run, until idle ---------
    @staticmethod
    def _device(interface: str = "", channel: str = "", addr: str = "") -> str:
        """The session name's device part: the module address and the CAN channel."""
        return f"SMR{addr}-{interface}{channel}" if interface else "NA"

    def session_folder(self) -> Path:
        """The open session's folder: every data file goes in it. Raises when there is none (a run
        only starts after Connect, or a resume, which open one)."""
        s = self.rl
        if s is None:
            raise RuntimeError("No Rootline session is open: Connect first.")
        return Path(s.dir)

    def _ask(self, _parent: Any) -> str:
        return self.ask_folder() if self.ask_folder is not None else ""

    def _need_session(self, device: str, why: str, ask: bool = True) -> str:
        """The open session, or a new one. '' = ready; otherwise why not (nothing was written)."""
        with self._rl_lock:
            if self.rl is not None:
                return ""
            try:
                if ask:
                    rl_ui.require_data_root(None, ask_folder=self._ask, retry=lambda _p, _e: False)
                session = rl_session.Session.start(CODE, device, meta={"started_by": why})
            except RootlineError as exc:
                self.data_root_error = str(exc)
                return f"Not started: {exc} Nothing was written."
            except OSError as exc:
                self.data_root_error = str(exc)
                return f"Not started: the session folder could not be created ({exc}). Nothing was written."
            self._adopt(session)
            return ""

    def _adopt(self, session: Any) -> None:
        self.rl, self.last_session_dir, self.data_root_error = session, Path(session.dir), ""
        self._rl_runs = list((session.notes or {}).get("runs") or [])
        logfile.open_session(session)
        self.events.flush()                        # what happened while no session was open

    def _continue_session(self, rec: Dict[str, Any]) -> str:
        """A resumed run: its own session again (reopened), else the open one, else a new one."""
        old = rec.get("rl_dir")
        if self.rl is not None:
            if old and Path(old) != Path(self.rl.dir):
                self._note_safe("continues", {"run": rec.get("kind"), "session": Path(old).name})
            return ""
        if old and (Path(old) / "session.json").is_file():
            try:
                self._adopt(rl_session.Session.reopen(old, f"{KIND_NAMES[rec['kind']]} resumed after a restart"))
                return ""
            except (OSError, ValueError) as exc:
                self.events.write("app", "", f"The run's session {Path(old).name} could not be reopened ({exc}): "
                                             "a new session is started.")
        why = self._need_session(self._device(*(rec.get("can") or self._can_args or ())), "resume", ask=False)
        if not why and old:
            self._note_safe("continues", {"run": rec.get("kind"), "session": Path(old).name})
        return why

    def _close_old_session(self, rec: Dict[str, Any], reason: str) -> None:
        """A run that will not be resumed: its session, if a stopped Load_Sim left it running, ends."""
        old = rec.get("rl_dir")
        if old and (self.rl is None or Path(old) != Path(self.rl.dir)):
            try:
                rl_session.close_stale(old, "aborted", reason)
            except (OSError, ValueError) as exc:
                log.warning("session %s not closed: %s", old, exc)

    def _note_safe(self, key: str, value: Any) -> None:
        s = self.rl
        if s is None:
            return
        try:
            s.add_note(key, value)
        except OSError as exc:
            logfile.write_failed("session.json", exc)

    def _note_run(self, run: Any, text: str) -> None:
        """Each run that ends is listed in session.json (notes.runs)."""
        with self._rl_lock:
            if self.rl is None:
                return
            entry = {"kind": run.session_kind, "state": getattr(run, "state", ""), "result": text}
            for key in ("csv_path", "pdf_path"):
                value = getattr(run, key, "")
                if value:
                    entry[key[:-5]] = Path(value).name
            self._rl_runs.append(entry)
            self._note_safe("runs", list(self._rl_runs))

    def _session_idle(self) -> bool:
        threads = (getattr(r, "_thread", None) for r in (self.test, self.auto, self.ev) if r is not None)
        return (not self.bus.connected and self._run() is None and self._pending is None
                and not (self.recorder is not None and self.recorder.active)
                and not any(t is not None and t.is_alive() for t in threads))

    def _end_session_if_idle(self) -> None:
        """Not connected, nothing running, recording or about to resume: the session is complete."""
        if self.rl is None or not self._rl_lock.acquire(blocking=False):
            return                                     # a Connect / Record / resume is under way
        try:
            if self.rl is not None and not self._closing.is_set() and self._session_idle():
                self._end_session("completed")
        finally:
            self._rl_lock.release()

    def _end_session(self, status: str, reason: str = "") -> None:
        """completed / failed / aborted. The files are closed first; never raises (logged)."""
        with self._rl_lock:
            s = self.rl
            if s is None:
                return
            try:
                st = logfile.status()
                logfile.close_session()
                summary = {"runs": list(self._rl_runs), "writeErrors": st["write_errors"],
                           "lastError": st["last_error"], "rotatedOut": st["rotated_out"]}
                if status == "aborted":
                    s.abort(reason or "stopped")
                else:
                    if status == "failed":
                        s.mark_failed(reason or "failed")
                    s.finish("failed" if status == "failed" else "completed", summary)
            except OSError:
                log.exception("the end of session %s could not be recorded", s.dir)
            finally:
                self.rl = None                     # only now: session.json says how it ended

    def _wait_reports(self, timeout_s: float = 60.0) -> None:
        """Let a finished AC test / EV run write its PDF before the app exits (their threads
        are daemons: they would be cut off mid-file)."""
        for owner in (self.test, self.ev):
            thread = getattr(owner, "_thread", None)
            if thread is not None and thread.is_alive():
                thread.join(timeout=timeout_s)

    def suspend(self) -> None:
        """The app is closing (or Windows is): module OFF, but the run is not over. The session
        file says "interrupted", and recover_on_start() goes on with it next time."""
        self._closing.set()
        run = self._run()
        if run is not None:
            run.suspending = True
            run.stop()

    def stop_all(self) -> None:
        """Window closed, console closed, logoff, Stop in Rootline [B4-001]. Safe to call twice."""
        resumes = self._run() is not None or self._pending is not None
        for fn in (self.suspend, self._wait_reports,
                   lambda: self.recorder is not None and self.recorder.active and self.recorder.stop(),
                   self.bus.close,
                   lambda: self.ble is not None and self.ble.close()):
            try:
                fn()
            except Exception:  # each step runs even if one fails: the module OFF matters most
                log.exception("closing Load_Sim: %s failed", getattr(fn, "__name__", "a step"))
        self._end_session("aborted", "Load_Sim closed: the run is interrupted and goes on (in this session) "
                                     "when Load_Sim starts again" if resumes else "Load_Sim closed")

    # -- state --------------------------------------------------------------
    def snapshot(self, since: int, polls: bool) -> Dict[str, Any]:
        s = self.bus.snapshot()
        min_v, max_v, max_a = self.limits()
        s["limits"] = {"min_v": min_v, "max_v": max_v, "max_a": max_a}
        s["owner"] = self._owner()
        s["log"] = self.bus.log_since(int(since or 0), bool(polls))
        ble = dict(self.ble_status)
        ble["available"] = self.ble is not None
        ble["error"] = self.ble_error
        ble["address"] = self.ble.address if self.ble is not None and self.ble.connected else ""
        if self.ble is not None and not self.ble.connected and ble["state"] == "connected":
            ble["state"] = "disconnected"
        return {"bus": s, "ble": ble, "session": self.session_snapshot(),
                "auto": self.auto.snapshot() if self.auto is not None else None,
                "ev": self.ev.snapshot() if self.ev is not None else None,
                "test": self.test.snapshot() if self.test is not None else None,
                "recorder": self.recorder.snapshot() if self.recorder is not None else {"active": False},
                "logs": {**logfile.status(), "session": str(self.rl.dir) if self.rl is not None else "",
                         "last_session": str(self.last_session_dir or ""), "data_root": _data_root_text(),
                         "data_root_error": self.data_root_error}}


class Bridge:
    """What the page's JavaScript calls (window.pywebview.api.*). Every call
    answers {ok, message}; a Python error never reaches the page as a crash."""

    def __init__(self, sim: LoadSim) -> None:
        self._sim = sim

    @staticmethod
    def _wrap(fn, *args) -> Dict[str, Any]:
        try:
            ok, msg = fn(*args)
            return {"ok": ok, "message": msg}
        except Exception as exc:
            return {"ok": False, "message": str(exc) if isinstance(exc, ValueError)
                    else f"{type(exc).__name__}: {exc}"}

    def settings(self):
        return {"saved": load_settings(), "can_ok": SMR.can is not None, "data_root": _data_root_text(),
                "ble_error": self._sim.ble_error,
                "auto_limits": {"interval_ms": AL.INTERVAL_MS, "power_factor": AL.POWER_FACTOR,
                                "efficiency_pct": AL.EFFICIENCY_PCT, "aux_power_w": AL.AUX_POWER_W,
                                "current_limit_a": AL.CURRENT_LIMIT_A, "cutoff_v": AL.CUTOFF_V,
                                "trip_pct": AL.TRIP_PCT},
                "rated_commands": ble_link.RATED_COMMANDS,
                "recovery_limits": R.POLICY_LIMITS, "autostart": autostart_on()}

    def raw_log(self, since=0):
        """Raw serial bytes of the USB-CAN Analyzer, while connected on usbcan."""
        bus = getattr(self._sim.bus, "bus", None)
        if bus is None or not hasattr(bus, "raw_since"):
            return {"ok": False, "rows": [], "stats": None,
                    "message": "Raw serial bytes exist only on the usbcan interface, while connected."}
        out = bus.raw_since(int(since or 0))
        out["ok"] = True
        return json.loads(json.dumps(out))

    def state(self, since=0, polls=False):
        return json.loads(json.dumps(self._sim.snapshot(since, polls), default=str))

    # module
    def connect(self, interface, channel, addr):
        return self._wrap(self._sim.connect, str(interface), str(channel), str(addr))

    def disconnect(self):
        return self._wrap(self._sim.disconnect)

    def apply(self, volts, amps):
        try:
            v, a = float(volts), float(amps)
        except (TypeError, ValueError):
            return {"ok": False, "message": "Voltage and current must be numbers."}
        return self._wrap(self._sim.apply, v, a)

    def power(self, on):
        return self._wrap(self._sim.power, bool(on))

    def smr_options(self, sys_current, auto_switch):
        return self._wrap(self._sim.set_options, bool(sys_current), bool(auto_switch))

    def blink(self):
        return self._wrap(self._sim.blink)

    def clear_log(self):
        self._sim.bus.clear_log()
        return {"ok": True, "message": ""}

    # AC test
    def test_start(self, cfg):
        return self._wrap(self._sim.test_start, dict(cfg or {}))

    def test_stop(self):
        return self._wrap(self._sim.test_stop)

    # charger BLE + automatic load
    def ble_scan(self):
        try:
            return json.loads(json.dumps(self._sim.ble_scan()))
        except Exception as exc:
            return {"ok": False, "devices": [], "message": f"{type(exc).__name__}: {exc}"}

    def ble_connect(self, text):
        return self._wrap(self._sim.ble_connect, str(text or ""))

    def ble_disconnect(self):
        return self._wrap(self._sim.ble_disconnect)

    def auto_start(self, cfg):
        return self._wrap(self._sim.auto_start, dict(cfg or {}))

    def auto_stop(self):
        return self._wrap(self._sim.auto_stop)

    # unattended running: the saved session and the recovery settings
    def session_resume(self):
        return self._wrap(self._sim.session_resume)

    def session_discard(self):
        return self._wrap(self._sim.session_discard)

    def set_recovery(self, cfg):
        return self._wrap(self._sim.set_recovery, dict(cfg or {}))

    def set_autostart(self, on):
        return self._wrap(set_autostart, bool(on))

    # a held run (kind: test / auto / ev)
    def run_resume(self, kind):
        return self._wrap(self._sim.run_resume, str(kind))

    def run_restart(self, kind):
        return self._wrap(self._sim.run_restart, str(kind))

    def run_end(self, kind):
        return self._wrap(self._sim.run_end, str(kind))

    # EV simulator
    def ev_catalogue(self):
        cat = self._sim.ev_catalogue.to_dict()
        cat["defaults"] = {"time_factors": list(EVP.TIME_FACTORS), "rampup_modes": list(EVP.RAMPUP_MODES),
                           "soc_sources": list(ev_sim.SOC_SOURCES)}
        return json.loads(json.dumps(cat))

    def ev_reload(self, path):
        return self._wrap(self._sim.ev_reload, str(path or ""))

    def ev_detect(self):
        try:
            return json.loads(json.dumps(self._sim.ev_detect_phases()))
        except Exception as exc:
            return {"ok": False, "message": f"{type(exc).__name__}: {exc}"}

    def ev_start(self, cfg):
        return self._wrap(self._sim.ev_start, dict(cfg or {}))

    def ev_pause(self):
        return self._wrap(self._sim.ev_pause)

    def ev_resume(self):
        return self._wrap(self._sim.ev_resume)

    def ev_stop(self):
        return self._wrap(self._sim.ev_stop)

    # recording + folders
    def rec_start(self, interval_s):
        return self._wrap(self._sim.rec_start, interval_s)

    def rec_stop(self):
        return self._wrap(self._sim.rec_stop)

    def pick_data_root(self):
        return self._wrap(self._sim.pick_data_root)

    def open_session_folder(self):
        """The open session's folder, else the last one."""
        path = (self._sim.rl.dir if self._sim.rl is not None else self._sim.last_session_dir)
        if not path:
            return {"ok": False, "message": "No session yet: Connect or Start recording first."}
        return self._open(path)

    def open_data_folder(self):
        """{dataRoot}\\LOAD-SIM (every session), or the data root."""
        try:
            root = rl_paths.data_root()
        except RootlineError as exc:
            return {"ok": False, "message": str(exc)}
        return self._open(root / CODE if (root / CODE).is_dir() else root)

    @staticmethod
    def _open(path):
        try:
            rl_platform.open_folder(path)
            return {"ok": True, "message": str(path)}
        except Exception as exc:
            return {"ok": False, "message": f"{path} ({exc})"}


def _data_root_text() -> str:
    try:
        return str(rl_paths.data_root())
    except RootlineError:
        return ""


_SINGLE_INSTANCE_MUTEX = None


def _claim_single_instance() -> bool:
    """One Load_Sim per PC: two copies would fight over the same CAN channel and send the
    module conflicting commands."""
    global _SINGLE_INSTANCE_MUTEX
    if sys.platform != "win32":
        return True
    import ctypes
    k32 = ctypes.windll.kernel32
    _SINGLE_INSTANCE_MUTEX = k32.CreateMutexW(None, False, "Global\\ExicomLoadSim")
    return k32.GetLastError() != 183          # ERROR_ALREADY_EXISTS


def main() -> None:
    if not _claim_single_instance():
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, "Load_Sim is already open. Close it first.", "Load_Sim", 0x30)
        return
    import faulthandler
    import webview
    applog.setup(CODE)
    from rootline_common import ui as rl_ui
    from rootline_common import platform as rl_platform
    rl_platform.require_windows("Load_Sim (load-test jig)")  # Windows 10/11 only: a clear message elsewhere [B1-003]
    rl_ui.check_config(gui=True)  # invalid config.json: message, exit 4 [B6-001]
    try:
        move_out_of_install_folder()
    except Exception:  # an old file that can't be moved must not stop the app: logged
        log.exception("moving the old settings out of the program folder failed")
    sim = LoadSim()
    crash_file = Path(applog.log_file(CODE)).with_name(f"{CODE}_crash.log")   # native crashes, app log folder
    crash_log = open(crash_file, "a", encoding="utf-8")
    faulthandler.enable(crash_log)
    exit_once = lifecycle.install_shutdown(sim.stop_all)
    try:
        runinfo.register(CODE)
    except OSError:
        log.exception("runinfo not registered")
    threading.excepthook = lambda a: sim.events.write("app", a.thread.name if a.thread else "", "Unexpected exception in a thread",
                                                      "".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback)))
    sim.events.write("app", "", "Load_Sim started.")
    sim.recover_on_start()
    html = (HERE / "ui" / "index.html").read_text(encoding="utf-8")
    window = webview.create_window(APP_TITLE, html=html, js_api=Bridge(sim),
                                   width=1500, height=950, min_size=(1100, 640), maximized=True)

    def ask_folder() -> str:
        chosen = window.create_file_dialog(webview.FOLDER_DIALOG)
        return str(chosen[0]) if chosen else ""

    sim.ask_folder = ask_folder
    window.events.closing += lambda: exit_once("window closed")
    try:
        webview.start()
    finally:
        exit_once("exit")
        sim.events.write("app", "", "Load_Sim closed.")
        runinfo.unregister(CODE)


if __name__ == "__main__":
    main()
