"""SIMULATION ONLY: one simulated charger and the bench equipment around it.

Every simulated device reads and changes this shared state, so setting CP on the
IO card changes what the meter, the DSO and the load see.

Part number, software version, MAC, rating and the boot text below are MADE UP
for simulation and marked SIM. They are not real data (spec section 11).
BLE frames and items, OCPP messages and the RMS control type are only the ones
written in ATE_SPEC.md or in the existing scripts (EVAC ble_items.json,
Bluetooth commands.json, EVAC csms_steps.py, RMS automation/runner.py). The
simulator never invents others: anything it does not know gets no reply.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any

SIM_PART_NUMBER_HEX = "53494d31"  # SIM: made up ("SIM1" in ASCII)
SIM_PART_NUMBER = bytes.fromhex(SIM_PART_NUMBER_HEX).decode("ascii")
SIM_SW_VERSION = "35.32.0.0-SIM"  # SIM: 35.32 = Spin LC (spec section 4)
SIM_MAC = "SIM:00:00:00:00:01"  # SIM: made up
SIM_BOOT_LINE = "Starting Bootloader Ver: 0.0.0-SIM"  # SIM: EVAC uart_patterns shape

# BLE frames (hex, lower case) from the spec, section 5.1
READ_MODE = "10acad00"
SET_MODE_PREFIX = "10acad01000000"
MODE_REPLY_PREFIX = "10acad00000000"
# From Bluetooth/data/commands.json: "System Part Number" GET 10 AC 4D 00 00 00 00 00
PART_NUMBER_GET = "10ac4d0000000000"

# OCPP 1.6 actions the CMS skills send (as EVAC csms_steps.py builds them)
OCPP_ACTIONS = {"RemoteStartTransaction", "RemoteStopTransaction", "Reset"}
RMS_HARD_RESET = 2  # RMS automation/runner.py: HARD_RESET, the "type" of a ctrl.req

# Charger faults the simulator can show, to test the brain's judging:
FAULTS = {
    "relay_open",  # the output never turns on
    "relay_stuck",  # once on, the output stays on
    "unauthorised_start",  # start/stop mode charges without a start command
    "no_mode_save",  # the set mode is lost at reboot
    "no_boot_line",  # reboots without the boot line on UART
    "ble_start_ignored",  # BLE start is acknowledged but does nothing
}


@dataclass
class SimCharger:
    rated_a: float = 32.0  # SIM: a 7.4 kW unit (spec section 4 table)
    duty_pct: float = 53.3  # SIM: about 53 % for 32 A
    phases: int = 1
    mode: int = 0  # 0 plug and charge, 1 start/stop
    boot_delay_s: float = 0.2
    standby_a: float = 0.3  # SIM: input current with no charging
    cp: str = "12V"  # set by the IO card
    started: bool = False  # a start command was accepted (mode 1)
    suspended: bool = False  # stopped by command; cleared when CP leaves 6V
    pending_mode: int | None = None  # applied at the next boot (spec 5.1)
    booting_until: float = 0.0
    boots: int = 0
    uart_lines: list[str] = field(default_factory=list)
    transactions: dict[int, dict[str, Any]] = field(default_factory=dict)
    faults: set[str] = field(default_factory=set)
    was_on: bool = False
    lock: threading.RLock = field(default_factory=threading.RLock)

    @property
    def booted(self) -> bool:
        return time.monotonic() >= self.booting_until

    def charging(self) -> bool:
        with self.lock:
            if "relay_open" in self.faults:
                return False
            if "relay_stuck" in self.faults and self.was_on:
                return True
            on = self._should_charge()
            self.was_on = self.was_on or on
            return on

    def _should_charge(self) -> bool:
        if not self.booted or self.cp != "6V" or self.suspended:
            return False
        if self.mode == 1 and "unauthorised_start" in self.faults:
            return True
        return self.mode == 0 or self.started

    def pwm_duty(self) -> float | None:
        with self.lock:
            return self.duty_pct if self.booted and self.cp in ("9V", "6V") else None

    def gun_state(self) -> str:
        """As EVAC ble_items.GUN_STATES names them."""
        if not self.booted:
            return "BOOTING"
        if self.charging():
            return "CHARGING"
        return "AVAILABLE" if self.cp == "12V" else "GUN_CONNECTED"

    def set_cp(self, level: str) -> None:
        with self.lock:
            if level != "6V":
                self.suspended = False
            self.cp = level
            if level == "12V":
                self.started = False  # unplugged: the session ends
                self._end_transactions()

    def reset(self) -> None:
        with self.lock:
            self.booting_until = time.monotonic() + self.boot_delay_s
            self.boots += 1
            self.started = False
            self.suspended = False
            self._end_transactions()
            if self.pending_mode is not None and "no_mode_save" not in self.faults:
                self.mode = self.pending_mode
            self.pending_mode = None
            if "no_boot_line" not in self.faults:
                self.uart_lines.append(SIM_BOOT_LINE)

    def start(self, id_tag: str | None = None) -> None:
        """A start opens a transaction (the charger's own StartTransaction), so a
        CMS stop works after a BLE start too."""
        with self.lock:
            self.started = self.mode == 1
            self.suspended = False
            if not self.active_transactions():
                tx = max(self.transactions, default=0) + 1
                self.transactions[tx] = {"idTag": id_tag}

    def stop(self) -> None:
        with self.lock:
            self.started = False
            self.suspended = True
            self._end_transactions()

    # ---- BLE -------------------------------------------------------------------
    def ble(self, frame_hex: str) -> str | None:
        """Answer a raw BLE frame. None = no reply."""
        f = frame_hex.lower()
        if not self.booted:
            return None
        if f.startswith(READ_MODE) and (len(f) == 8 or f[8:] == "00000000"):
            return f"{MODE_REPLY_PREFIX}0{self.mode}"
        if f.startswith(SET_MODE_PREFIX) and f[-2:] in ("00", "01"):
            self.pending_mode = int(f[-2:])
            return f  # the real reply is not recorded yet (spec 5.1)
        if f == PART_NUMBER_GET:
            return "10ac4d00" + SIM_PART_NUMBER_HEX
        return None

    def ble_read(self, item: str) -> Any:
        """Read a named EVAC ble_items.json item. None = no reply."""
        if not self.booted:
            return None
        values = {
            "fw_version": SIM_SW_VERSION,
            "mac": SIM_MAC,
            "charger_state": self.gun_state(),
        }
        return values.get(item)

    def ble_action(self, item: str) -> bool:
        """Run a named EVAC ble_items.json action. False = no reply."""
        if not self.booted:
            return False
        actions = {"start": self.start, "stop": self.stop, "soft_reset": self.reset}
        if item not in actions:
            return False
        if not (item == "start" and "ble_start_ignored" in self.faults):
            actions[item]()
        return True  # acknowledged

    # ---- OCPP (CMS) and RMS ----------------------------------------------------------
    def ocpp(self, action: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        if not self.booted or action not in OCPP_ACTIONS:
            return None
        if action == "RemoteStartTransaction":
            return self._remote_start(payload)
        if action == "RemoteStopTransaction":
            return self._remote_stop(payload)
        self.reset()
        return {"status": "Accepted"}

    def _remote_start(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.start(payload.get("idTag"))
        return {"status": "Accepted"}

    def _remote_stop(self, payload: dict[str, Any]) -> dict[str, Any]:
        tx = payload.get("transactionId")
        if tx not in self.active_transactions():
            return {"status": "Rejected"}
        self.stop()
        return {"status": "Accepted"}

    def active_transactions(self) -> list[int]:
        with self.lock:
            return [t for t, v in self.transactions.items() if "stop" not in v]

    def _end_transactions(self) -> None:
        for tx in self.active_transactions():
            self.transactions[tx]["stop"] = True

    def rms_control(self, ctrl_type: int) -> dict[str, Any] | None:
        if not self.booted:
            return None
        if ctrl_type != RMS_HARD_RESET:
            return {"result": 4}  # RMS enums CTRL_RESULT 4 = Unsupported
        self.reset()
        return {"result": 0}  # 0 = Successful


@dataclass
class SimWorld:
    """The charger plus the station equipment (load, meters)."""

    charger: SimCharger = field(default_factory=SimCharger)
    load_kind: str = "regen"  # "regen" (CAN), "resistive" or "none" (spec section 8)
    load_set_a: float = 0.0
    resistive_a: float = 16.0  # SIM: rated current of a fixed resistive load
    mains_v: float = 230.0
    heartbeat_s: float = 0.05  # a UART status line this often

    def load_current_a(self) -> float:
        if not self.charger.charging():
            return 0.0
        drawn = {"regen": self.load_set_a, "resistive": self.resistive_a}
        return min(drawn.get(self.load_kind, 0.0), self.charger.rated_a)

    def input_current_a(self) -> list[float]:
        per_phase = round(self.charger.standby_a + self.load_current_a(), 3)
        return [per_phase] * self.charger.phases

    def input_voltage_v(self) -> list[float]:
        return [self.mains_v] * self.charger.phases
