"""SimCharger: a discrete-event model of an EVAC charger and its test bench, for dry runs.

All sim drivers (uart, ble, modbus, load, scope, ev, leak, io, mains, acsrc, rms, prog) read and
drive this one object, so they agree with each other. State changes are scheduled at exact
virtual times (relay close 0.8 s after state C, RCD trip 1.2 s after 6 mA DC...), and the
history keeps those times, so timing measurements are exact even at 1000x speed.

Behaviour parameters ("the simulated firmware") come from the profile's ``sim.firmware``
section, falling back to ``FIRMWARE_DEFAULTS``. Nothing here is a test limit."""
from __future__ import annotations

import heapq
import itertools
import logging
import math
import random
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)

# The simulated firmware follows the firmware team's answers (docs/validation.md, 2026-11-30): log
# lines, state names, alarm classes and latching, the two temperature schemes, the overcurrent rule,
# the RCD filter / recovery, DLB 0 A on meter loss, EPO disabled by default. So the dry run predicts
# the FAILs the documented behaviour causes (docs/FIRMWARE_ALIGNMENT.md).
FIRMWARE_DEFAULTS: dict[str, Any] = {
    "fw_version": "35.39.4.13", "bl_version": "35.42.2.1", "wifi_fw": "FC41DAAR03A06.bin_202302071736",
    "boot_time_s": 6.5, "rsr_poweron": "0x0C000000 POWERON PIN BROWNOUT", "rsr_soft": "0x01000000 SOFTWARE",
    "relay_close_s": 0.8, "relay_open_ms": 35.0, "pwm_update_s": 0.15, "ev_response_s": 0.6,
    "oc_trip_s": 3.0, "critical_open_s": 3.0,
    "rcd_dc_trip_s": 1.2, "rcd_dc_high_trip_s": 0.08, "rcd_ac_trip_ms": 40.0,
    "rcd_dc_trip_ma": 6.0, "rcd_dc_high_ma": 60.0, "rcd_ac_trip_ma": 30.0,
    "rcd_filter_s": 0.4, "rcd_open_s": 0.05, "rcd_recovery": "resumed", "rcd_recovery_s": 120.0,
    "temp_scheme": "ntc", "derate_c": 70.0, "derate_hyst_c": 5.0, "derate_hold_s": 60.0, "cutoff_after_s": 600.0,
    "track_t_limit_c": 95.0, "track_interval_s": 60.0, "ntc_invalid_s": 120.0, "ambient_c": 32.0,
    "ov_v": 265.0, "ov_recover_v": 255.0, "uv_v": 90.0, "uv_recover_v": 100.0,
    "dlb_meter_timeout_s": 10.0, "epo_open_ms": 20.0, "epo_enabled": False, "phase_loss": "resumed",
    "phase_fail_s": 5.0, "power_restore": "resumed", "state_d": "charging",
    "v_gain_err": 0.004, "i_gain_err": 0.006, "p_gain_err": 0.008, "e_gain_err": 0.005,
    "ble_scan_s": 2.5, "ble_resp_s": 0.12, "wifi_connect_s": 6.0, "wifi_fail_s": 10.0,
    "eth_dhcp_s": 4.0, "lte_attach_s": 25.0, "failover_s": 15.0,
    "rms_connect_s": 12.0, "rms_telemetry_s": 30.0, "fota_ble_s": 120.0, "fota_rms_s": 180.0,
    "lab_ssid": None, "lab_wifi_pw": None, "eth_ip": "192.168.10.77",
    "iccid": "89910271000412345678", "vendor_id": "Exicom", "rfid_holdoff_s": 10.0,
    "cp_freq_hz": 1000.4, "cp_rise_us": 1.1, "cp_fall_us": 1.3,
    "ntc_open_c": -45.0, "ntc_short_c": 155.0,
    # D-12: "Before PWM starts (DC +9 V)": the CP oscillates only once a start is authorised, and
    # goes back to DC when the session is stopped (TC_01_Start_Stop_Session relies on it)
    "pwm_after_auth": True,
    # cfg.session_mode plug_and_play: the charger is always authorised, so plugging the EV in (B / C / D)
    # starts the session and the PWM by itself; unplugging (A) ends it
    "plug_and_play": False,
}

#: alarms that stay until a restart (D-23 'Latches', plus PWM_FAULT / TEMPERATURE_HIGH which nothing clears)
LATCHED = {"OUTPUT_CURRENT_HIGH", "EARTH_DETECT", "PWM_FAULT", "TEMPERATURE_HIGH", "WELD_DETECTION_FAULT",
           "SD_CARD_FAULT"}

PHASE_V = 230.0
GAIN_CODES = {"v": "0x04", "i": "0x12", "p": "0xB6"}


@dataclass(order=True)
class _Ev:
    t: float
    seq: int
    fn: Callable[[float], None] = field(compare=False)


@dataclass
class SessionRec:
    id: int
    start_t: float
    method: str = ""
    id_tag: str = ""
    stop_t: float | None = None
    reason: str = ""
    energy_kwh: float = 0.0
    closed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "start": round(self.start_t, 3), "stop": None if self.stop_t is None else round(self.stop_t, 3),
                "method": self.method, "id_tag": self.id_tag, "reason": self.reason,
                "energy_kwh": round(self.energy_kwh, 4), "closed": self.closed}


class SimCharger:
    def __init__(self, clock: Any, flags: dict[str, Any], cfg: dict[str, Any] | None = None,
                 firmware: dict[str, Any] | None = None, bus: Any = None, seed: int = 7) -> None:
        self.clock = clock
        self.flags = dict(flags)
        self.cfg = dict(cfg or {})
        self.fw: dict[str, Any] = dict(FIRMWARE_DEFAULTS)
        self.fw.update({k: v for k, v in (firmware or {}).items() if v is not None})
        self.bus = bus
        self.rng = random.Random(seed)
        self.lock = threading.RLock()
        self._heap: list[_Ev] = []
        self._seq = itertools.count()
        self._tokens: dict[str, int] = {}
        self.t = clock.now()
        self.uart_sink: Callable[[str, float], None] | None = None
        self.history: list[tuple[float, str, Any]] = []
        self.install_phases = 3 if 3 in (flags.get("phases") or [1]) else 1
        self.load_phases = self.install_phases
        self.i_max = float(flags.get("i_max_a", 32))
        # identity, configuration
        self.fw_version = str(self.cfg.get("expected_fw") or self.fw["fw_version"])
        self.bl_version = str(self.cfg.get("expected_bl") or self.fw["bl_version"])
        self.app_present = True
        self.serial_no = "SIMSN000001"
        self.mac = "3C:1A:CC:26:06:1D"
        self.gains: dict[str, float] = {"0x04": 1.0, "0x12": 1.0, "0xB6": 1.0}
        self.user_config: dict[str, Any] = self.factory_defaults()
        self.rated_a = float(self.user_config.get("0x1D", self.i_max))
        self.dynamic_a: float | None = None
        self.eeprom_writes = 93
        self.relay_count = 180
        self.registers: dict[str, Any] = {}
        # bench / physical state
        self.mains = True
        self.mains_v = PHASE_V
        self.booted = False
        self.boot_gen = 0
        self.boot_reason = "poweron"
        self.ev = "A"
        self.authorized = False
        self.auth_method = ""
        self.available = True
        self.relay = False
        self.relay_target = False
        self.load_set = 0.0
        self.load_follow = True
        self.load_target = 0.0
        self.drawn = 0.0
        self.offered = 0.0
        self.pwm_on = False
        self.duty = 100.0
        self.alarms: dict[str, float] = {}           # active alarm -> time raised
        self.alarm_log: list[tuple[float, str]] = []
        self.leak_kind = ""
        self.leak_ma = 0.0
        self.rcd_disconnected = False
        self.rcd_line_high = False
        self.ntc_mode = "normal"
        self.aux_short = False
        self.pe_open = False
        self.epo = False
        self.phase_loss = False
        self.house_a = 0.0
        self.dlb_sanctioned: float | None = self.i_max if flags.get("dlb") else None
        self.dlb_meter_ok = True
        self.heat_rate = 0.0                          # heat gun, degC per s
        self.heat_until_stop = False
        self.ntc = float(self.fw["ambient_c"])
        self.i_allowed = self.i_max
        self.temp_stopped = False
        self.temp_cap: float | None = None
        self._over_since: float | None = None
        self._cap_hot_since: float | None = None
        self._below_since: float | None = None
        self._track_next: float | None = None
        self._track_low = 0
        self._ntc_bad_since: float | None = None
        self._ntc_failsafe = False
        self.rcd_trips = 0                              # RCD trips in the current session (D-26)
        self.rcd_resume_at: float | None = None
        self._rcd_latched = False
        self.dlb_lost_t: float | None = None
        self._phase_lost_t: float | None = None
        self.rfid_last_uid = ""
        # D-23 factory default: everything enabled except these bits (EPO = 14 is OFF, F2)
        off = {9, 10, 11, 14, 15, 25, 26, 27, 28, 29, 30, 31, 46, 47, 49, 51, 53}
        if self.fw.get("epo_enabled"):
            off.discard(14)
        self.alarm_enable = sum(1 << b for b in range(58) if b not in off)
        self.energy_true_kwh = 1234.5
        self.energy_dut_kwh = 1234.5
        self.session: SessionRec | None = None
        self.sessions: list[SessionRec] = []
        self.session_ids = itertools.count(1)
        self.ocpp_limit: float | None = None
        self.rfid_last = (-1e9, "")
        self.rfid_uids: list[tuple[float, str]] = []
        # network
        self.wifi_ssid = ""
        self.wifi_pw = ""
        self.wifi_up = False
        self.ap_on = True
        self.eth_mode = "dhcp"
        self.eth_static = ""
        self.eth_cable = True
        self.eth_up = False
        self.lte_up = False
        self.disabled_ifaces: set[str] = set()
        self.ocpp_url = ""
        self.ocpp_password = ""
        self.ca_pem = b""
        self.cp: Any = None                           # SimChargePoint (OCPP)
        self.rms_enabled = False
        self.rms_connected = False
        self.rms_telemetry: list[float] = []
        self.fota: dict[str, Any] = {"active": False, "progress": 0, "result": "", "target": ""}
        self.ble_connected = False
        self.ble_link_ok = True
        self.prog_state = {"erased": False, "written": {}, "verified": False}
        self.house_note = ""
        self._schedule(self.t, lambda t: self._power_on(t, "poweron"))

    # ================================================================= scheduling core
    def _schedule(self, t: float, fn: Callable[[float], None]) -> None:
        heapq.heappush(self._heap, _Ev(t, next(self._seq), fn))

    def _token(self, name: str) -> int:
        self._tokens[name] = self._tokens.get(name, 0) + 1
        return self._tokens[name]

    def _valid(self, name: str, tok: int) -> bool:
        return self._tokens.get(name) == tok

    def update(self, now: float | None = None) -> None:
        with self.lock:
            now = self.clock.now() if now is None else now
            while self._heap and self._heap[0].t <= now:
                ev = heapq.heappop(self._heap)
                self._integrate(max(ev.t, self.t))
                try:
                    ev.fn(max(ev.t, self.t))
                except Exception:                       # the model must never kill the pump
                    log.exception("sim event failed")
            self._integrate(now)

    def _note(self, t: float, kind: str, value: Any = None) -> None:
        self.history.append((t, kind, value))
        if len(self.history) > 200000:
            del self.history[:50000]

    def _uart(self, t: float, text: str) -> None:
        if self.uart_sink is not None and self.mains:
            try:
                self.uart_sink(text, t)
            except Exception:
                log.exception("uart sink failed")

    def _later(self, t: float, delay: float, text: str, gen: int | None = None) -> None:
        g = self.boot_gen if gen is None else gen

        def emit(tt: float) -> None:
            if self.mains and self.boot_gen == g:
                self._uart(tt, text)
        self._schedule(t + delay, emit)

    def last(self, kind: str, after: float = -1e18) -> tuple[float, Any] | None:
        for t, k, v in reversed(self.history):
            if t < after:
                break
            if k == kind:
                return t, v
        return None

    def first(self, kind: str, after: float, predicate: Callable[[Any], bool] | None = None) -> tuple[float, Any] | None:
        for t, k, v in self.history:
            if t >= after and k == kind and (predicate is None or predicate(v)):
                return t, v
        return None

    # ================================================================= continuous model
    def _integrate(self, t: float) -> None:
        if t <= self.t:
            return
        while self.t < t:
            dt = min(1.0, t - self.t)
            self._step_thermal(dt)
            self.t += dt
            p_true = self.power_true()
            if p_true > 0:
                e = p_true * dt / 3600000.0
                self.energy_true_kwh += e
                self.energy_dut_kwh += e * (1 + self.fw["e_gain_err"]) * self.gains.get("0xB6", 1.0)
                if self.session is not None:
                    self.session.energy_kwh += e * (1 + self.fw["e_gain_err"]) * self.gains.get("0xB6", 1.0)
            self._thermal_logic(self.t)

    def _step_thermal(self, dt: float) -> None:
        amb = float(self.fw["ambient_c"])
        if self.heat_until_stop:
            # the engineer keeps the heat gun on the NTC just above the derate point until the cut-off
            target = float(self.fw["derate_c"]) + 8.0 if str(self.fw["temp_scheme"]) != "track" else 88.0
            self.ntc += max(-0.5, min(0.25, target - self.ntc)) * dt
            return
        heat = self.heat_rate + 6e-5 * (self.drawn if self.relay else 0.0) ** 2   # ~+18 C at 32 A steady state
        cool = (self.ntc - amb) / 300.0
        self.ntc += (heat - cool) * dt
        self.ntc = max(-40.0, min(self.ntc, 120.0))

    def ntc_reading(self) -> float:
        if self.ntc_mode == "open":
            return float(self.fw["ntc_open_c"])
        if self.ntc_mode == "short":
            return float(self.fw["ntc_short_c"])
        return self.ntc

    @staticmethod
    def track_allowed(ntc: float, t_limit: float, rated: float) -> float:
        """D-04: floor(sqrt((T_limit - NTC - A - C*(clamp(NTC,55,69) - 60)) / K)), A 8.8, K 0.0442, C -0.1525."""
        n_c = min(max(ntc, 55.0), 69.0)
        arg = (t_limit - ntc - 8.8 + 0.1525 * (n_c - 60.0)) / 0.0442
        return min(float(rated), float(math.floor(math.sqrt(arg)))) if arg > 0 else 0.0

    def _temp_cutoff(self, t: float, line: str) -> None:
        self.temp_stopped = True                       # latched until restart (D-02)
        self._uart(t, line)
        self._raise_alarm(t, "TEMPERATURE_HIGH")
        if self.heat_until_stop:
            self.heat_rate = 0.0
            self.heat_until_stop = False

    def _thermal_logic(self, t: float) -> None:
        if not self.booted or self.temp_stopped:
            if self.temp_stopped:
                self.i_allowed = 0.0
            return
        before = self.i_allowed
        n = self.ntc_reading()
        if str(self.fw["temp_scheme"]) == "track":
            self._track_logic(t, n)
        else:
            self._ntc_logic(t, n)
        if abs(before - self.i_allowed) >= 0.5 or self.temp_stopped:
            self._evaluate(t)

    def _ntc_logic(self, t: float, n: float) -> None:
        """LC/NAND three-phase and HC (D-01..D-03): NTC >= threshold for 1 min -> 16 A; still hot for
        10 more minutes -> cut-off (latched); below threshold - hysteresis for 1 min -> cap removed.
        No NTC open/short check (D-15)."""
        thr, hold = float(self.fw["derate_c"]), float(self.fw["derate_hold_s"])
        hot = n >= thr
        self._over_since = (self._over_since or t) if hot else None
        if self.temp_cap is None:
            if self._over_since is not None and t - self._over_since >= hold:
                self.temp_cap = 16.0
                self._cap_hot_since = t
                self._uart(t, "TEMP_DERATE :  High temperature sustained: derated to 16A")
        else:
            self._cap_hot_since = (self._cap_hot_since or t) if hot else None
            if self._cap_hot_since is not None and t - self._cap_hot_since >= float(self.fw["cutoff_after_s"]):
                self._temp_cutoff(t, "TEMP_DERATE :  High temperature sustained at/below 16A: charging cut-off "
                                     "(latched, restart required)")
                return
            cool = n < thr - float(self.fw["derate_hyst_c"])
            self._below_since = (self._below_since or t) if cool else None
            if self._below_since is not None and t - self._below_since >= hold:
                self.temp_cap = None
                self._uart(t, "TEMP_DERATE :  Temperature recovered: rated current restored")
        self.i_allowed = self.temp_cap if self.temp_cap is not None else self.i_max

    def _track_logic(self, t: float, n: float) -> None:
        """LC/NAND single-phase (D-01..D-05): one decision per update interval while a session runs;
        allowed < 16 A on two updates in a row -> cut-off (latched). NTC invalid 2 min -> 16 A cap."""
        if not -40.0 <= n <= 150.0:
            self._ntc_bad_since = self._ntc_bad_since or t
            if t - self._ntc_bad_since >= float(self.fw["ntc_invalid_s"]) and not self._ntc_failsafe:
                self._ntc_failsafe = True
                self._uart(t, "TRACK_DERATE :  NTC invalid for 2 min: fail-safe current cap 16 A")
            if self._ntc_failsafe:
                self.i_allowed = min(self.i_max, 16.0)
            return
        self._ntc_bad_since = None
        self._ntc_failsafe = False
        if not (self.relay or self.authorized):
            self._track_next = None
            self._track_low = 0
            return
        if self._track_next is not None and t < self._track_next:
            return
        self._track_next = t + float(self.fw["track_interval_s"])
        t_lim = float(self.fw["track_t_limit_c"])
        new = self.track_allowed(n, t_lim, self.i_max)
        self._track_low = self._track_low + 1 if new < 16.0 else 0
        if self._track_low >= 2:
            self._temp_cutoff(t, "TRACK_DERATE :  Allowed current below floor for two updates: charging cut-off "
                                 "(latched, restart required)")
            return
        if new != self.i_allowed:
            kind = "DERATE" if new < self.i_allowed else "RECOVERY"
            i = self.drawn if self.relay else 0.0
            self._uart(t, f"TRACK_DERATE :  {kind} {self.i_allowed:g}->{new:g} A ntc={n:.2f} I_RPH={i:.2f} "
                          f"Rated={self.rated_a:.1f} track={n + 8.8:.2f} pred={n + 8.8:.2f} "
                          f"band={t_lim - 5:g}..{t_lim:g} I_allowed={new:g}")
            self.i_allowed = new

    def power_true(self) -> float:
        return self.drawn * self.mains_v * self.load_phases if self.relay else 0.0

    # ================================================================= boot / power
    def _power_on(self, t: float, reason: str) -> None:
        self.boot_gen += 1
        g = self.boot_gen
        self.boot_reason = reason
        self.booted = False
        self.ble_connected = False
        rsr = self.fw["rsr_poweron"] if reason == "poweron" else self.fw["rsr_soft"]
        if not self.app_present:
            self._later(t, 0.05, f"--- Starting Bootloader Ver: {self.bl_version} ---", g)
            self._later(t, 0.4, "No valid application found", g)
            return
        L = self._later
        L(t, 0.05, "", g)
        L(t, 0.06, f"--- Starting Bootloader Ver: {self.bl_version} ---", g)
        L(t, 0.08, "NAND init OK.", g)
        L(t, 0.10, "LittleFS mounted successfully.", g)
        if self.fota.get("pending_install"):
            self._later(t, 0.2, "Firmware download detected - installing", g)
        L(t, 0.9, "#exicom:[*******LightSpinAir_SIM*******", g)
        L(t, 0.91, "#exicom:[Compiled: Nov 19 2026 15:33:47", g)
        L(t, 0.92, f"BOOT: reset cause RSR={rsr}", g)
        L(t, 1.2, f"EEPROM_WRITE_COUNT: {self.eeprom_writes} ", g)
        L(t, 1.21, "#exicom:[Module Initialization :  NAND Flash initialization Successful", g)
        L(t, 1.215, "#exicom:[Nand Falsh File Initialization :  Debug Log File Initialization Successful", g)
        L(t, 1.22, "#exicom:[NAND File Initialization :  Alarm Log File OK", g)
        L(t, 1.23, "#exicom:[NAND Fi", g)            # a split line, as the real log has
        L(t, 1.235, "le Initialization :  Session Log File OK", g)
        L(t, 1.24, "#exicom:[NAND File Initialization :  Session Counter File OK", g)
        L(t, 1.5, f"SOFTWARE DETAILS:  :  CURRENT SOFTWARE VERSION: {self.fw_version}", g)
        if self.flags.get("rfid"):
            L(t, 1.51, "#exicom:[Module Initialization :  [Initializing RFID USART]", g)
        if self.flags.get("lte"):
            L(t, 1.52, "#exicom:[Module Initialization :  Initializing Modem USART", g)
        L(t, 1.53, "#exicom:[Module Initialization :  Reading All EEPROM Values", g)
        L(t, 2.0, f"Relay Switching Count: :  Relay Switching Count: {self.relay_count}", g)
        if self.flags.get("wifi") or self.flags.get("ble"):
            L(t, 3.0, "#exicom:[WorldNetworkCommTask Receive:  :  +QWLMAC:3c:1a:cc:26:06:1d", g)
            L(t, 3.1, "#exicom:[WorldNetworkCommTask Receive:  :  +QBLEADDR:3c:1a:cc:25:de:ef", g)
            L(t, 3.2, f"WiFi/BLE Module Firmware Version :  {self.fw['wifi_fw']}", g)
        L(t, 4.0, "Active RCMU Trip Time (2nd check) using command in ms :- 500", g)
        L(t, 4.01, "Active RCMU Trip Time using card serial no. in ms :- 400", g)
        L(t, 4.1, "#exicom:[Module Initialization :  BLE Module initialization Successful", g)
        L(t, 4.2, "#exicom:[Module Initialization :  Initializing EM1 USART", g)
        if self.flags.get("ethernet"):
            L(t, 4.3, "#exicom:[Initializing DP83825..., !!:o( ", g)
        boot = float(self.fw["boot_time_s"])
        self._schedule(t + boot, lambda tt: self._booted(tt, g))

    def _booted(self, t: float, gen: int) -> None:
        if gen != self.boot_gen or not self.mains:
            return
        self.booted = True
        self._uart(t, "#exicom:[Entering Task  :  Main_App")
        self._note(t, "main_app", gen)
        # a restart clears every alarm (the latched ones included); live faults are raised again below
        self.alarms.clear()
        self.temp_stopped = False
        self.temp_cap = None
        self._over_since = self._cap_hot_since = self._below_since = None
        self._track_next, self._track_low = None, 0
        self.rcd_trips, self.rcd_resume_at, self._rcd_latched = 0, None, False
        self.i_allowed = self.i_max
        # close a session left open by a power loss; D-24: restart it with the same start source
        if self.session is not None and not self.session.closed:
            self._end_session(t, "PowerLoss")
            if self.fw["power_restore"] == "resumed" and self.ev == "C" and self.auth_method in ("ble", "rfid", "wifi", "restore"):
                self.authorized = True
                via = {"ble": "Bluetooth", "rfid": "RFID"}.get(self.auth_method, "WIFI")
                self._uart(t, f"Gun 1 Parameter :  Restoring Charging, started via {via}")
            else:
                self.authorized = False
        if self.rcd_disconnected:
            self._raise_alarm(t, "EARTH_LEAKGE")          # D-14: self-test failed, until restart
        self._schedule_track(t, gen)
        self._net_boot(t, gen)
        self._evaluate(t, force_state_log=True)

    def _schedule_track(self, t: float, gen: int) -> None:
        if str(self.fw["temp_scheme"]) != "track":         # TRACK_TEMP lines: single-phase LC/NAND only
            return

        def tick(tt: float) -> None:
            if gen != self.boot_gen or not self.booted:
                return
            self._uart(tt, f"TRACK_TEMP :  ntc={self.ntc_reading():.2f} I_RPH={self.drawn if self.relay else 0.0:.2f} "
                           f"Rated={self.rated_a:.1f} Ttrk={self.ntc_reading() + 9.5:.2f} Ttrk_f={self.ntc_reading() + 9.5:.2f} "
                           f"I_allowed={self.i_allowed:.2f}")
            self._note(tt, "track", (self.ntc_reading(), self.i_allowed, self.drawn if self.relay else 0.0))
            self._schedule(tt + 5.0, tick)
        self._schedule(t + 1.0, tick)

    def _power_off(self, t: float) -> None:
        self._note(t, "power_off")
        self._printed = (None, None, None)
        self.booted = False
        self.boot_gen += 1
        self.ble_connected = False
        self.wifi_up = self.eth_up = self.lte_up = False
        self.rms_connected = False
        if self.relay:
            self._set_relay(t, False)
        self.relay_target = False                     # nothing is driven while unpowered
        self._token("relay")
        self.pwm_on = False
        self.authorized = self.authorized and self.fw["power_restore"] == "resumed"
        if self.cp is not None:
            self.cp.on_power(False)
        if self.fota.get("active"):
            self.fota.update({"active": False, "result": "interrupted"})

    def mains_set(self, on: bool) -> None:
        with self.lock:
            self.update()
            t = self.t
            if on == self.mains:
                return
            self.mains = on
            if on:
                self._note(t, "power_on")
                self._power_on(t, "poweron")
            else:
                self._power_off(t)

    def soft_reset(self, reason: str = "soft") -> None:
        with self.lock:
            self.update()
            t = self.t
            self._power_off(t)
            self._schedule(t + 0.5, lambda tt: self._power_on(tt, reason) if self.mains else None)

    # ================================================================= alarms
    def alarm_enabled(self, name: str) -> bool:
        from ..ble_items import ALARM_BIT
        bit = ALARM_BIT.get(name)
        return bit is None or bool(self.alarm_enable >> bit & 1)

    def _raise_alarm(self, t: float, name: str) -> None:
        if name in self.alarms or not self.alarm_enabled(name):
            return
        self.alarms[name] = t
        self.alarm_log.append((t, name))
        self._uart(t, f"Alarm SET Name :  {name}")
        self._note(t, "alarm", name)
        if self.cp is not None:
            self.cp.on_status()
        self._evaluate(t)

    def _clear_alarm(self, t: float, name: str, force: bool = False) -> None:
        if (name in LATCHED or (name == "EARTH_LEAKGE" and self._rcd_latched)) and not force:
            return                                    # stays until a restart
        if self.alarms.pop(name, None) is not None:
            self._uart(t, f"Alarm CLEAR Name :  {name}")
            self._note(t, "alarm_clear", name)
            self._evaluate(t)

    BLOCKING = {"EARTH_LEAKGE", "OUTPUT_CURRENT_HIGH", "TEMPERATURE_HIGH", "WELD_DETECTION_FAULT",
                "EARTH_DETECT", "EMERGENCY_DETECT", "PWM_FAULT", "MAINS_HIGH", "MAINS_LOW", "MAINS_YPH_FAIL",
                "MAINS_RPH_FAIL", "MAINS_BPH_FAIL", "CHARGER_ZERO_CURRENT"}

    def blocking_alarm(self) -> bool:
        return any(a in self.BLOCKING for a in self.alarms)

    # ================================================================= control logic
    def offered_now(self) -> float:
        lim = min(self.i_max, self.rated_a)
        if self.dynamic_a is not None:
            lim = min(lim, self.dynamic_a)
        if self.ocpp_limit is not None:
            lim = min(lim, self.ocpp_limit)
        if self.flags.get("dlb") and self.dlb_sanctioned is not None and self.dlb_meter_ok:
            dl = self.dlb_sanctioned - self.house_a
            lim = min(lim, dl if dl >= 6.0 else 0.0)
        if self.temp_stopped or self.rcd_resume_at is not None:
            return 0.0
        lim = min(lim, self.i_allowed)
        return lim if lim >= 6.0 else 0.0

    def _schedule_check(self, t: float, delay: float) -> None:
        self._schedule(t + delay, lambda tt: self._evaluate(tt))

    def _evaluate(self, t: float, force_state_log: bool = False) -> None:
        if not self.mains:
            return
        b = self.booted
        # D-11 / D-12: state E, or a missing diode while the PWM oscillates -> PWM_FAULT (until restart)
        if b and (self.ev == "E" or (self.ev == "NO_DIODE" and self.authorized)) and "PWM_FAULT" not in self.alarms:
            self._raise_alarm(t, "PWM_FAULT")
            return
        if b and self.pe_open and "EARTH_DETECT" not in self.alarms and (self.authorized or self.ev in ("B", "C")):
            self._raise_alarm(t, "EARTH_DETECT")
            return
        if b and self.rcd_line_high and self.relay and "EARTH_LEAKGE" not in self.alarms:
            self._rcd_trip(t)                         # D-26: LC/NAND only look while CHARGING
            return
        if b and self.epo and "EMERGENCY_DETECT" not in self.alarms and self.alarm_enabled("EMERGENCY_DETECT"):
            self.authorized = False                   # D-28: the session stops; a new start is needed
            self._raise_alarm(t, "EMERGENCY_DETECT")
            return
        if b and not self.epo and "EMERGENCY_DETECT" in self.alarms:
            self._clear_alarm(t, "EMERGENCY_DETECT")
            return
        # D-20 / D-27: a lost phase -> MAINS_YPH_FAIL after 5 s, pause; clears 1 s after it returns
        if b and self.phase_loss and self.install_phases == 3 and "MAINS_YPH_FAIL" not in self.alarms:
            self._phase_lost_t = self._phase_lost_t or t
            if t - self._phase_lost_t >= float(self.fw["phase_fail_s"]):
                self._raise_alarm(t, "MAINS_YPH_FAIL")
                return
            self._schedule_check(t, float(self.fw["phase_fail_s"]) - (t - self._phase_lost_t) + 0.01)
        if not self.phase_loss:
            self._phase_lost_t = None
            if b and "MAINS_YPH_FAIL" in self.alarms and self.fw["phase_loss"] == "resumed":
                self._clear_alarm(t, "MAINS_YPH_FAIL")
                return
        # D-08: DLB meter silent 10 s -> set-point 0 A, CHARGER_ZERO_CURRENT, pause until it answers
        if b and self.flags.get("dlb") and self.dlb_sanctioned is not None and not self.dlb_meter_ok:
            self.dlb_lost_t = self.dlb_lost_t or t
            if t - self.dlb_lost_t >= float(self.fw["dlb_meter_timeout_s"]):
                if "CHARGER_ZERO_CURRENT" not in self.alarms:
                    self._raise_alarm(t, "CHARGER_ZERO_CURRENT")
                    return
            else:
                self._schedule_check(t, float(self.fw["dlb_meter_timeout_s"]) - (t - self.dlb_lost_t) + 0.01)
        elif self.dlb_meter_ok:
            self.dlb_lost_t = None
            if "CHARGER_ZERO_CURRENT" in self.alarms:
                self._clear_alarm(t, "CHARGER_ZERO_CURRENT")
                return
        self.offered = self.offered_now()
        plugged = self.ev in ("B", "C", "D")
        self.pwm_on = bool(self.booted and plugged and self.available and self.offered >= 6.0 and not self.blocking_alarm()
                           and (self.authorized or not self.fw.get("pwm_after_auth")))
        new_duty = (self.offered / 0.6) if self.pwm_on else 100.0
        if abs(new_duty - self.duty) > 1e-6:
            self.duty = new_duty
            self._note(t + float(self.fw["pwm_update_s"]), "duty", round(new_duty, 3))
        allow_d = self.fw["state_d"] == "charging"
        want = bool(self.booted and (self.ev == "C" or (self.ev == "D" and allow_d)) and self.authorized
                    and self.pwm_on and not self.blocking_alarm() and not self.phase_loss)
        if want != self.relay_target:
            self.relay_target = want
            tok = self._token("relay")
            if want:
                delay = float(self.fw["relay_close_s"])
            elif "EARTH_LEAKGE" in self.alarms or self.rcd_resume_at is not None:
                delay = float(self.fw["rcd_open_s"])                  # D-26: PWM off, relays 50 ms later
            elif self.alarms:
                delay = float(self.fw["critical_open_s"])             # D-23: an alarm opens the relays 3 s later
            else:
                delay = float(self.fw["relay_open_ms"]) / 1000.0
            self._schedule(t + delay, lambda tt, k=tok, w=want: self._set_relay(tt, w) if self._valid("relay", k) else None)
        self._update_load_target(t)
        self._log_state(t, force_state_log)

    def _log_state(self, t: float, force: bool = False) -> None:
        """Print 'Gun PWM State' / 'Gun State' whenever they differ from what was last printed."""
        if not self.booted:
            return
        printed = getattr(self, "_printed", (None, None, None))
        pwm = (self.cp_letter(), 2 if self.pwm_on else 1)
        gun = self.gun_state()
        changed = False
        if pwm != printed[:2] or force:
            self._uart(t, f"Gun 1 Parameter :  Gun PWM State -> STATE_{pwm[0]}{pwm[1]}")
            changed = True
        if gun != printed[2] or force:
            self._uart(t, f"Gun 1 Parameter :  Gun State -> {gun}")
            changed = True
        self._printed = (pwm[0], pwm[1], gun)
        if changed:
            self._note(t, "state", (pwm[0], gun))
            if self.cp is not None:
                self.cp.on_status()

    def _set_relay(self, t: float, on: bool) -> None:
        if on == self.relay:
            return
        self.relay = on
        self._note(t, "relay", on)
        self.relay_count += 1                        # D-38: +1 on every close and every open
        if not on and self.aux_short and self.flags.get("weld_detect") and self.booted:
            # D-16: checked ~3 s after the relays open; the feedback disagrees -> weld (latched)
            self._schedule(t + 3.0, lambda tt: self._raise_alarm(tt, "WELD_DETECTION_FAULT")
                           if self.aux_short and not self.relay else None)
        if on:
            if self.session is None:
                self._start_session(t)
            if self.load_follow:
                self.load_target = min(self.load_set, self.offered) if self.offered >= 6.0 else 0.0
            self.drawn = self.load_target
            self._note(t, "current", self.drawn)
        else:
            self.drawn = 0.0
            self._note(t, "current", 0.0)
        self._check_protection(t)
        self._log_state(t)
        if self.cp is not None:
            self.cp.on_status()

    def _update_load_target(self, t: float) -> None:
        target = self.load_set
        if self.load_follow:
            target = min(target, self.offered) if self.offered >= 6.0 else 0.0
        if abs(target - self.load_target) < 1e-9:
            return
        tok = self._token("load")
        delay = float(self.fw["ev_response_s"]) if self.load_follow else 0.2

        def apply(tt: float, k: int = tok, v: float = target) -> None:
            if not self._valid("load", k):
                return
            self.load_target = v
            if self.relay:
                self.drawn = v
                self._note(tt, "current", v)
                self._check_protection(tt)
        self._schedule(t + delay, apply)

    def oc_limit(self) -> float:
        """D-09: from the present set-point: < 6 A -> 16 A; 6-15.9 A -> x 1.3; >= 16 A -> x 1.1."""
        sp = self.offered if self.offered > 0 else self.rated_a
        if sp < 6.0:
            return 16.0
        return sp * 1.3 if sp < 16.0 else sp * 1.10

    def _check_protection(self, t: float) -> None:
        # D-09 (LC/NAND): L1 compared in whole amps, I >= limit
        lim = self.oc_limit()
        tok_name = "oc"
        if self.relay and int(self.drawn) >= int(lim):
            if not hasattr(self, "_oc_pending") or not self._oc_pending:
                self._oc_pending = True
                tok = self._token(tok_name)
                self._schedule(t + float(self.fw["oc_trip_s"]),
                               lambda tt, k=tok: self._oc_trip(tt) if self._valid(tok_name, k) else None)
        else:
            if getattr(self, "_oc_pending", False):
                self._oc_pending = False
                self._token(tok_name)
        # RCD
        self._check_rcd(t)

    def _oc_trip(self, t: float) -> None:
        self._oc_pending = False
        self._note(t, "trip", "oc")
        self._raise_alarm(t, "OUTPUT_CURRENT_HIGH")

    def _check_rcd(self, t: float) -> None:
        if not self.relay or not self.leak_kind or self.rcd_disconnected or "EARTH_LEAKGE" in self.alarms:
            return
        fw = self.fw
        if self.leak_kind == "dc":
            if self.leak_ma >= fw["rcd_dc_high_ma"]:
                delay = fw["rcd_dc_high_trip_s"]
            elif self.leak_ma >= fw["rcd_dc_trip_ma"]:
                delay = fw["rcd_dc_trip_s"]
            else:
                return
        else:
            if self.leak_ma >= fw["rcd_ac_trip_ma"]:
                delay = fw["rcd_ac_trip_ms"] / 1000.0
            else:
                return
        tok = self._token("rcd")
        # D-26: the module decides the trip; the firmware then wants the feedback high for 400 / 2000 ms
        delay = float(delay) + float(fw["rcd_filter_s"])
        self._schedule(t + delay, lambda tt, k=tok: self._rcd_trip(tt) if self._valid("rcd", k) and self.leak_kind else None)

    def _rcd_trip(self, t: float) -> None:
        """D-26 (LC/NAND): 1st trip in a session -> pause, 2 min cool-down, resume by itself; 2nd trip ->
        latched until restart. rcd_recovery 'stopped' (HC): latched on the 1st trip."""
        self._note(t, "trip", "rcd")
        self.rcd_trips += 1
        if self.fw["rcd_recovery"] == "resumed" and self.rcd_trips == 1:
            self.rcd_resume_at = t + float(self.fw["rcd_recovery_s"])

            def resume(tt: float, gen: int = self.boot_gen) -> None:
                if gen != self.boot_gen or self.rcd_resume_at is None:
                    return
                self.rcd_resume_at = None
                if not self.leak_kind and not self.rcd_line_high:
                    self._clear_alarm(tt, "EARTH_LEAKGE", force=True)
                self._evaluate(tt)
            self._schedule(self.rcd_resume_at, resume)
        else:
            self._rcd_latched = True
        self._raise_alarm(t, "EARTH_LEAKGE")

    # ================================================================= sessions
    def _start_session(self, t: float) -> None:
        self.session = SessionRec(next(self.session_ids), t, self.auth_method, getattr(self, "id_tag", ""))
        self._note(t, "session_start", self.session.id)
        if self.cp is not None:
            self.cp.on_session_start(self.session)

    def _end_session(self, t: float, reason: str) -> None:
        s = self.session
        if s is None:
            return
        s.stop_t = t
        s.reason = reason
        s.closed = True
        self.sessions.append(s)
        self.session = None
        if self.rcd_resume_at is None:
            self.rcd_trips = 0                        # D-26: the retry count resets when the session ends
        self._uart(t, "Gun 1 Parameter :  Billing the Session")       # D-73: no energy / reason on the UART
        self._note(t, "session_end", s.to_dict())
        if self.cp is not None:
            self.cp.on_session_end(s)

    def stop_session(self, reason: str) -> None:
        with self.lock:
            self.update()
            t = self.t
            self.authorized = False
            if self.session is not None and self.mains:
                self._end_session(t, reason)
            self._evaluate(t)

    def authorize(self, method: str, id_tag: str = "") -> bool:
        with self.lock:
            self.update()
            if not self.booted or not self.available:
                return False
            if self.cp is not None and not self.cp.allow_start(id_tag or method, method):
                self._note(self.t, "auth_refused", id_tag or method)
                return False
            if self.blocking_alarm() and method == "ble":
                return False                          # D-61: 0x3C is refused while the gun is in FAULT
            self.authorized = True
            self.auth_method = method
            self.id_tag = id_tag
            self._evaluate(self.t)
            return True

    # ================================================================= bench inputs
    def ev_set(self, state: str) -> None:
        with self.lock:
            self.update()
            t = self.t
            old, self.ev = self.ev, state
            self._note(t, "ev", state)
            if state == "A" and old != "A":
                if self.session is not None:
                    self._end_session(t, "EVDisconnected")
                self.authorized = False
                # latched alarms (OUTPUT_CURRENT_HIGH, WELD, EARTH_DETECT, PWM_FAULT...) stay until a restart
            if state in ("B", "C", "NO_DIODE") and old == "A" and (
                    self.fw.get("plug_and_play")
                    or (self.user_config.get("0xAD", 0) == 0 and self.flags.get("ble") is False)):
                # plug & play firmware, or Spin Free (no command path): plug and charge
                self.authorized = True
                self.auth_method = "plug"
            self._evaluate(t)

    def load_set_current(self, amps: float, follow: bool) -> None:
        with self.lock:
            self.update()
            self.load_set = max(0.0, float(amps))
            self.load_follow = bool(follow)
            self._note(self.t, "load_set", (self.load_set, follow))
            self._update_load_target(self.t)

    def leak_set(self, kind: str, ma: float) -> None:
        with self.lock:
            self.update()
            self.leak_kind, self.leak_ma = kind, float(ma)
            self._note(self.t, "leak", (kind, ma))
            if kind:
                self._check_rcd(self.t)
            else:
                self._token("rcd")                    # recovery follows _rcd_trip (2 min cool-down or latched)

    def io_set(self, name: str, value: Any) -> None:
        with self.lock:
            self.update()
            t = self.t
            self._note(t, "io", (name, value))
            if name == "rcd_disconnected":
                self.rcd_disconnected = bool(value)
            elif name == "ntc":
                self.ntc_mode = str(value)
            elif name == "aux_short":
                self.aux_short = bool(value)
            elif name == "pe_open":
                self.pe_open = bool(value)          # EARTH_DETECT stays latched until the EV is unplugged
            elif name == "rcd_line_high":
                self.rcd_line_high = bool(value)
            elif name == "house_a":
                self.house_a = float(value)
            elif name == "epo":
                self.epo = bool(value)
            elif name == "phase_loss":
                self.phase_loss = bool(value)
            elif name == "dlb_meter_ok":
                self.dlb_meter_ok = bool(value)
            elif name == "heat_rate":
                self.heat_rate = float(value)
            elif name == "heat_until_stop":
                self.heat_until_stop = bool(value)
                self.heat_rate = 0.25 if value else 0.0
            elif name == "ap_on":
                self.ap_on = bool(value)
                self._net_change(t)
            elif name == "eth_cable":
                self.eth_cable = bool(value)
                self._net_change(t)
            elif name == "disable_iface":
                self.disabled_ifaces.add(str(value))
                self._net_change(t)
            elif name == "enable_ifaces":
                self.disabled_ifaces.clear()
                self._net_change(t)
            elif name == "rfid_tap":
                self.rfid_tap(str(value))
                return
            self._evaluate(t)

    def restore_io(self) -> None:
        with self.lock:
            self.update()
            self.rcd_disconnected = False
            self.ntc_mode = "normal"
            self.aux_short = False
            self.pe_open = False
            self.rcd_line_high = False
            self.epo = False
            self.phase_loss = False
            self.house_a = 0.0
            self.dlb_meter_ok = True
            self.heat_rate = 0.0
            self.heat_until_stop = False
            if not self.ap_on or not self.eth_cable or self.disabled_ifaces:
                self.ap_on, self.eth_cable = True, True
                self.disabled_ifaces.clear()
                self._net_change(self.t)
            # latched alarms stay until a restart; the others clear through _evaluate
            self._evaluate(self.t)

    def set_mains_voltage(self, volts: float) -> None:
        with self.lock:
            self.update()
            t = self.t
            self.mains_v = float(volts)
            v = int(volts)                            # D-06: integer volts, trip above 265 / below 90
            if v > self.fw["ov_v"] and "MAINS_HIGH" not in self.alarms:
                self._raise_alarm(t, "MAINS_HIGH")
            elif v < self.fw["ov_recover_v"] and "MAINS_HIGH" in self.alarms:
                self._clear_alarm(t, "MAINS_HIGH")
            if 20 < v < self.fw["uv_v"] and "MAINS_LOW" not in self.alarms:
                self._raise_alarm(t, "MAINS_LOW")
            elif v > self.fw["uv_recover_v"] and "MAINS_LOW" in self.alarms:
                self._clear_alarm(t, "MAINS_LOW")
            self._evaluate(t)

    def rfid_tap(self, uid: str) -> None:
        with self.lock:
            self.update()
            t = self.t
            last_t, last_uid = self.rfid_last
            if not self.flags.get("rfid") or not self.booted:
                return
            # D-72: no line carries the UID; BLE 0x5F returns the last scanned one
            self.rfid_uids.append((t, uid))
            if last_uid == uid and t - last_t < float(self.fw["rfid_holdoff_s"]):
                self._uart(t, "RFID :  TAG_HOLD active -> ignoring tap")
                self._note(t, "rfid_hold", uid)
                return
            self._uart(t, "RFID :  Scan NEW=1 START=0 PREP=0 CMD=0")
            self.rfid_last_uid = uid.upper()
            self.rfid_last = (t, uid)
            listed = self.cp is not None and self.cp.local_list.get(uid) == "Accepted"
            valid = uid.upper() == str(self.cfg.get("rfid_valid_uid", "")).upper() or listed
            if self.session is not None and valid:
                self.stop_session("Local")
                return
            if valid:
                ok = self.authorize("rfid", uid)
                self._note(t, "rfid_start" if ok else "rfid_refused", uid)
                self._uart(t, "RFID :  Auth OK=1" if ok else "RFID :  REJECTED: not authorised")
            else:
                self._uart(t, "RFID :  REJECTED: unknown card")
                self._note(t, "rfid_refused", uid)
            hold_gen = self.boot_gen
            self._schedule(t + float(self.fw["rfid_holdoff_s"]),
                           lambda tt: self._uart(tt, "RFID :  TAG_HOLD expired -> resuming poll") if hold_gen == self.boot_gen else None)

    # ================================================================= readings
    def cp_letter(self) -> str:
        if self.ev == "NO_DIODE":
            return "B"
        return self.ev if self.ev in ("A", "B", "C", "D", "E") else "F"

    def gun_state(self) -> str:
        if not self.booted:
            return "BOOTING"
        if self.blocking_alarm():
            return "FAULT"
        if self.ev == "A":
            return "AVAILABLE"
        if self.relay or (self.relay_target and self.ev == "C"):
            return "CHARGING"
        if self.authorized and (self.alarms or self.offered < 6.0) and self.ev == "C":
            return "EVSE_SUSPENDED"
        if self.authorized:
            return "PREPARING"
        return "GUN_CONNECTED"

    def cp_levels(self) -> tuple[float, float]:
        """(top, base) of the CP waveform in volts."""
        if not self.mains:
            return 0.0, 0.0
        hi = {"A": 12.0, "B": 9.0, "C": 6.0, "D": 3.0, "E": 0.0, "NO_DIODE": 9.0}.get(self.ev, 12.0)
        hi += self.rng.uniform(-0.05, 0.05)
        if self.ev == "E":
            return 0.0, 0.0
        if self.pwm_on:
            lo = -11.9 + self.rng.uniform(-0.05, 0.05) if self.ev != "NO_DIODE" else -hi
            return hi, lo
        return hi, hi

    def phase_list(self, value: float) -> list[float]:
        n = self.install_phases
        return [value] * n

    def currents_true(self) -> list[float]:
        i = self.drawn if self.relay else 0.0
        if self.install_phases == 1:
            return [i]
        if self.load_phases == 1:
            return [i, 0.0, 0.0]
        return [i, i, i]

    def voltages_true(self) -> list[float]:
        v = self.mains_v if self.mains else 0.0
        out = [v] * self.install_phases
        if self.phase_loss and len(out) == 3:
            out[1] = 0.0
        return out

    def dut(self, quantity: str) -> Any:
        """What the charger's own metering reports (BLE)."""
        self.update()
        if quantity == "voltage":
            g = self.gains.get("0x04", 1.0) * (1 + self.fw["v_gain_err"])
            return [round(v * g, 3) for v in self.voltages_true()]
        if quantity == "current":
            g = self.gains.get("0x12", 1.0) * (1 + self.fw["i_gain_err"])
            return [round(i * g + (0.01 if i > 0 else 0.0), 4) for i in self.currents_true()]
        if quantity == "power":
            g = self.gains.get("0xB6", 1.0) * (1 + self.fw["p_gain_err"])
            return round(sum(v * i for v, i in zip(self.voltages_true(), self.currents_true())) * g, 2)
        if quantity == "session_energy":
            # D-54: the current / last session, 10 Wh steps, reset when a new session starts
            s = self.session or (self.sessions[-1] if self.sessions else None)
            return math.floor((s.energy_kwh if s else 0.0) * 100) / 100.0
        if quantity == "energy":
            return round(self.energy_dut_kwh, 5)
        raise KeyError(quantity)

    def ref(self, quantity: str) -> Any:
        """What the reference meter (Selec EM4M) reads."""
        self.update()
        k = 1.0005
        if quantity == "voltage":
            return [round(v * k, 3) for v in self.voltages_true()]
        if quantity == "current":
            return [round(i * k, 4) for i in self.currents_true()]
        if quantity == "power":
            return round(sum(v * i for v, i in zip(self.voltages_true(), self.currents_true())) * k, 2)
        if quantity == "energy":
            return round(self.energy_true_kwh * k, 5)
        if quantity == "frequency":
            return 50.0
        raise KeyError(quantity)

    def charging(self) -> bool:
        self.update()
        return self.relay and self.drawn > 0.5

    # ================================================================= configuration over BLE
    def factory_defaults(self) -> dict[str, Any]:
        fd = self.cfg.get("factory_defaults")
        if isinstance(fd, dict) and fd:
            return {str(k): v for k, v in fd.items()}
        return {"0x32": 1234567, "0x34": 1, "0xAD": 0, "0xC2": 0, "0xBD": 0}

    def set_user(self, code: str, value: Any, persistent: bool = True) -> None:
        self.user_config[code] = value
        if code == "0x1D":
            self.rated_a = float(value)
        if persistent:
            self.eeprom_writes += 1
        self._evaluate(self.t)

    def factory_reset(self) -> None:
        with self.lock:
            self.user_config = self.factory_defaults()
            self.rated_a = float(self.user_config.get("0x1D", self.i_max))
            self.dynamic_a = None
            self.eeprom_writes += 1
        self.soft_reset("factory_reset")

    # ================================================================= network / OCPP / RMS
    def _net_boot(self, t: float, gen: int) -> None:
        if self.flags.get("lte"):
            self._later(t, 1.0, "Receiving modem data :  :  MODEM PRESENT", gen)
            self._later(t, 1.2, "#exicom:[WorldNetworkCommTask Receive:  :  +CPIN: READY", gen)
            self._later(t, 1.4, f"#exicom:[WorldNetworkCommTask Receive:  :  +QCCID: {self.fw['iccid']}", gen)
            self._later(t, 1.45, "#exicom:[Rx modem data  :  CCID Verified", gen)

            def lte(tt: float) -> None:
                if gen == self.boot_gen and self.booted:
                    self.lte_up = True
                    self._uart(tt, "#exicom:[WorldNetworkCommTask Receive:  :  +CREG: 0,1")
                    self._uart(tt, "PPP UP, IP = 10.64.12.7  Active interface -> ppp0")
                    self._note(tt, "lte_registered")
                    self._net_change(tt)
            self._schedule(t + float(self.fw["lte_attach_s"]), lte)
        self._wifi_try(t)
        self._eth_try(t)
        if self.rms_enabled:
            self._rms_schedule(t)

    def _wifi_try(self, t: float) -> None:
        if not self.flags.get("wifi") or not self.wifi_ssid or not self.booted:
            return
        gen = self.boot_gen
        tok = self._token("wifi")
        good = (self.ap_on and "wifi" not in self.disabled_ifaces and self.wifi_ssid == self.lab_ssid()
                and self.wifi_pw == self.lab_pw())

        def result(tt: float, k: int = tok) -> None:
            if gen != self.boot_gen or not self._valid("wifi", k):
                return
            if good and self.ap_on and "wifi" not in self.disabled_ifaces:
                self.wifi_up = True
                self._uart(tt, "#exicom:[WorldNetworkCommTask Receive:  :  +QSTASTAT:WLAN_CONNECTED")
                self._uart(tt, "#exicom:[WorldNetworkCommTask Receive:  :  +QSTASTAT:GOT_IP")
                self._note(tt, "wifi_connected")
            else:
                self.wifi_up = False
                self._uart(tt, "#exicom:[WorldNetworkCommTask Receive:  :  +QSTASTAT:CONNECT_FAILED")
                self._note(tt, "wifi_failed")
                # the Wi-Fi module keeps retrying while an SSID is configured
                self._schedule(tt + 10.0, lambda t2, k2=k: self._wifi_try(t2) if self._valid("wifi", k2) and not self.wifi_up else None)
            self._net_change(tt)
        self._schedule(t + float(self.fw["wifi_connect_s"] if good else self.fw["wifi_fail_s"]), result)

    def lab_ssid(self) -> str:
        return str(self.fw.get("lab_ssid") or self.cfg.get("ssid") or "")

    def lab_pw(self) -> str:
        return str(self.fw.get("lab_wifi_pw") or self.cfg.get("wifi_pw") or "")

    def _eth_try(self, t: float) -> None:
        if not self.flags.get("ethernet") or not self.booted:
            return
        gen = self.boot_gen
        tok = self._token("eth")

        def up(tt: float, k: int = tok) -> None:
            if gen != self.boot_gen or not self._valid("eth", k) or not self.eth_cable or "ethernet" in self.disabled_ifaces:
                return
            self.eth_up = True
            ip = self.eth_static if self.eth_mode == "static" and self.eth_static else self.fw["eth_ip"]
            self._uart(tt, f"ETH IP confirmed: {ip}")
            self._note(tt, "eth_ip", ip)
            self._net_change(tt)
        self._schedule(t + float(self.fw["eth_dhcp_s"]), up)

    def _net_change(self, t: float) -> None:
        if self.wifi_up and (not self.ap_on or "wifi" in self.disabled_ifaces):
            self.wifi_up = False
            self._uart(t, "#exicom:[WorldNetworkCommTask Receive:  :  +QSTASTAT:WLAN_DISCONNECTED")
            self._note(t, "wifi_lost")
            tok = self._token("wifi_retry")

            def retry(tt: float, k: int = tok) -> None:
                if self._valid("wifi_retry", k) and not self.wifi_up:
                    if self.ap_on and "wifi" not in self.disabled_ifaces:
                        self._wifi_try(tt)
                    else:
                        self._schedule(tt + 5.0, retry)
            self._schedule(t + 5.0, retry)
        if self.eth_up and (not self.eth_cable or "ethernet" in self.disabled_ifaces):
            self.eth_up = False
            self._note(t, "eth_lost")
        if not self.eth_up and self.eth_cable and "ethernet" not in self.disabled_ifaces and self.flags.get("ethernet") \
                and self.booted and not self.last("eth_pending", t - 1):
            self._note(t, "eth_pending")
            self._eth_try(t)
        if self.lte_up and "lte" in self.disabled_ifaces:
            self.lte_up = False
        if not self.lte_up and "lte" not in self.disabled_ifaces and self.flags.get("lte") and self.booted \
                and self.last("lte_registered") is not None:
            self.lte_up = True
        iface = self.active_interface()
        if iface != getattr(self, "_iface", None):
            names = {"ethernet": "eth0", "wifi": "wifi0", "lte": "ppp0(gsm)", "": "none"}
            self._uart(t, f"NetworkArbiter: active bearer {names.get(getattr(self, '_iface', None) or '', 'none')} -> "
                          f"{names.get(iface, 'none')}")
        if self.cp is not None:
            if iface != getattr(self, "_iface", None) and getattr(self, "_iface", None):
                self.cp.on_config()            # the route changed: the socket drops, the CP reconnects
            self.cp.on_network()
        self._iface = iface

    def active_interface(self) -> str:
        order = [str(x) for x in (self.cfg.get("interface_priority") or ["ethernet", "wifi", "lte"])]
        up = {"ethernet": self.eth_up, "wifi": self.wifi_up, "lte": self.lte_up}
        for name in order:
            if up.get(name) and name not in self.disabled_ifaces:
                return name
        return ""

    def network_up(self) -> bool:
        return bool(self.active_interface())

    def set_ocpp(self, url: str | None = None, password: str | None = None, ca: bytes | None = None) -> None:
        with self.lock:
            if url is not None:
                self.ocpp_url = url
            if password is not None:
                self.ocpp_password = password
            if ca is not None:
                self.ca_pem = ca
            if self.cp is None and self.ocpp_url and self.flags.get("ocpp"):
                from .charge_point import SimChargePoint
                self.cp = SimChargePoint(self)
                self.cp.start()
            elif self.cp is not None:
                self.cp.on_config()

    def rms_enable(self, on: bool) -> None:
        with self.lock:
            self.update()
            t = self.t
            self.rms_enabled = bool(on)
            self.eeprom_writes += 1
            if not on:
                self.rms_connected = False
                return
            self._rms_schedule(t)

    def _rms_schedule(self, t: float) -> None:
        """RMS connects rms_connect_s after it is enabled, or after a boot with RMS enabled."""
        with self.lock:
            gen = self.boot_gen

            def connect(tt: float) -> None:
                if gen != self.boot_gen or not self.rms_enabled:
                    return
                if not self.network_up():
                    self._schedule(tt + 5.0, connect)
                    return
                self.rms_connected = True
                self._uart(tt, "MQTT: RMS connected")
                self._note(tt, "rms_connected")

                def telemetry(t2: float) -> None:
                    if gen == self.boot_gen and self.rms_connected:
                        self.rms_telemetry.append(t2)
                        self._note(t2, "rms_telemetry")
                        self._schedule(t2 + float(self.fw["rms_telemetry_s"]), telemetry)
                self._schedule(tt + 5.0, telemetry)
            self._schedule(t + float(self.fw["rms_connect_s"]), connect)

    # ================================================================= firmware update
    @staticmethod
    def file_info(path: str | Path | None) -> dict[str, Any]:
        """Sim firmware files: 'EVACSIM GOOD <version>' or 'EVACSIM CORRUPT'. Real images: treated
        as good, version from the file name."""
        info = {"exists": False, "good": False, "version": "", "short": False}
        if not path:
            return info
        p = Path(str(path))
        if "://" in str(path):                         # ftp://user:pw@host/dir/<name>: the sim's own copy
            from .. import paths
            p = paths.APP_DIR / "sim_assets" / str(path).rstrip("/").rsplit("/", 1)[-1]
        try:
            head = p.read_bytes()[:64]
        except OSError:
            return info
        info["exists"] = True
        text = head.decode("ascii", "replace")
        if text.startswith("EVACSIM GOOD"):
            info.update(good=True, version=text.split()[2] if len(text.split()) > 2 else "")
        elif text.startswith("EVACSIM CORRUPT"):
            info.update(good=False)
        elif text.startswith("EVACSIM SHORT"):
            info.update(good=False, short=True)
        else:
            m = re.search(r"(\d+\.\d+\.\d+\.\d+)", p.name)
            info.update(good=True, version=m.group(1) if m else "")
        return info

    def start_fota(self, path: str, via: str, drop_link_at: float | None = None, bad_crc: bool = False) -> None:
        """D-83 (BLE: CRC-32 over the padded file, EE EE on a mismatch) / D-84 (RMS over FTP: only the
        size is checked, F3). A dropped BLE link aborts the transfer and the old firmware stays; the
        driver then sends a fresh update (recovered)."""
        with self.lock:
            self.update()
            t = self.t
            info = self.file_info(path)
            dur = float(self.fw["fota_ble_s"] if via == "ble" else self.fw["fota_rms_s"])
            gen = self.boot_gen
            # BLE refuses on a CRC mismatch; FTP only refuses a short file (a same-size corrupt file is flashed, F3)
            good = info.get("good", False) and not bad_crc if via == "ble" else not info.get("short", False)
            self.fota = {"active": True, "progress": 0, "result": "", "via": via, "target": info.get("version", ""),
                         "good": good, "exists": info.get("exists", False), "started": t, "bad_crc": bad_crc,
                         "dropped": False, "recovered": False, "old_version": self.fw_version}
            if not info.get("exists"):
                self.fota.update(active=False, result="file_missing")
                return
            for pct in range(10, 101, 10):
                def prog(tt: float, p: int = pct) -> None:
                    if gen != self.boot_gen or not self.fota.get("active"):
                        return
                    self.fota["progress"] = p
                    self._uart(tt, f"[BLE-DL] {p * 10} blocks" if via == "ble" else f"#exicom:[Read (248 bytes)... :o)")
                    if drop_link_at is not None and p >= drop_link_at and not self.fota["dropped"]:
                        # the link drops: the charger aborts (EE AA) and stays on the old firmware;
                        # the fresh update the driver sends then completes
                        self.fota["dropped"] = True
                        self.ble_connected = False
                        self._note(tt, "ble_drop")
                        self.fota["recovered"] = True
                    if p == 100:
                        self._fota_done(tt)
                self._schedule(t + dur * pct / 100.0, prog)

    def _fota_done(self, t: float) -> None:
        f = self.fota
        f["active"] = False
        if not f.get("good"):
            f["result"] = "refused"
            if f.get("via") == "ble":
                self._uart(t, "CRC Verification Fail - 0x1234ABCD")
                self._uart(t, "Expected CRC - 0xEDCB5432")
            else:
                self._uart(t, "FTP :  Incomplete_file_deleted  :O)")
            self._note(t, "fota_refused")
            return
        f["result"] = "installed"
        self._uart(t, "CRC Verification Pass - 0x1234ABCD" if f.get("via") == "ble" else "download Complete:  :  FTP download Complete:  :o)")
        self._note(t, "fota_installed", f.get("target"))
        if f.get("target"):
            self.fw_version = str(f["target"])
        self.soft_reset("fota")

    # ================================================================= programmer
    def prog_op(self, op: str, path: str = "", addr: str = "") -> dict[str, Any]:
        with self.lock:
            self.update()
            st = self.prog_state
            if op == "erase":
                st.update(erased=True, written={}, verified=False)
                self.app_present = False
                return {"exit_code": 0, "out": "Mass erase successfully achieved"}
            if op == "write":
                info = self.file_info(path)
                if not info["exists"]:
                    return {"exit_code": 1, "out": f"Error: file not found {path}"}
                st["written"][str(addr)] = info
                return {"exit_code": 0, "out": f"Download verified successfully ({path})"}
            if op == "verify":
                st["verified"] = bool(st["written"])
                return {"exit_code": 0 if st["verified"] else 1, "verified": st["verified"]}
            if op == "reset":
                versions = [i.get("version") for i in st["written"].values() if i.get("version")]
                if st["written"]:
                    self.app_present = True
                    if versions:
                        self.fw_version = versions[-1]
                self.soft_reset("prog")
                return {"exit_code": 0}
            return {"exit_code": 1, "out": f"unknown op {op}"}
