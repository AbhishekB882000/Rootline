"""The reference energy meter: the Energy Meter tool's register maps and Modbus RTU service.

Nothing Modbus-specific lives here: the JSON register maps (energy_meter/config/manufacturers),
the polling thread with validity and recovery (MeterService) and the simulated meter are the
Energy Meter tool's own. This only adapts them to the calibration engine: ``values()`` returns
the readings that are valid right now, in the meter's standard units (V, A, kW).
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from energy_meter.app import EnergyMeterApp
from energy_meter.communication.transport import SERIAL_ERROR, SIMULATOR_PORT, available_ports
from energy_meter.config import loader
from energy_meter.config.loader import MeterConfig
from energy_meter.services.meter_service import MeterError, MeterService
from energy_meter.simulator.simulated_meter import SimulatedMeter


class ReferenceMeter:
    def __init__(self, configs: list[MeterConfig] | None = None) -> None:
        self.configs = configs if configs is not None else loader.load_all()
        self.service: MeterService | None = None
        self.simulator: SimulatedMeter | None = None

    # ---- choices ---------------------------------------------------------------------
    def models(self, allow_unverified: bool = False) -> list[MeterConfig]:
        return [c for c in self.configs if c.usable or (allow_unverified and c.testable)]

    def config(self, key: str) -> MeterConfig | None:
        return next((c for c in self.configs if c.key == key), None)

    @staticmethod
    def ports() -> list[tuple[str, str]]:
        return [(p.device, p.description) for p in available_ports()]

    @staticmethod
    def serial_error() -> str:
        return SERIAL_ERROR

    # ---- connection ----------------------------------------------------------------------
    @property
    def connected(self) -> bool:
        return self.service is not None and self.service.running

    def connect(self, key: str, port: str, comm: dict[str, Any], allow_unverified: bool = False,
                sim_values: dict[str, float] | None = None) -> str:
        """'' or why not. ``sim_values`` (simulation only) are the true values of the simulated meter."""
        if self.connected:
            return "The energy meter is already connected."
        cfg = self.config(key)
        if cfg is None:
            return "Choose an energy meter model."
        try:
            communication = EnergyMeterApp.parse_comm(comm)
        except MeterError as exc:
            return str(exc)
        factory = None
        if port == SIMULATOR_PORT:
            if sim_values is None:
                return "The SIM port is only available in Simulation mode."
            self.simulator = SimulatedMeter(cfg, values=sim_values)
            factory = self.simulator.reopen
            communication = replace(communication, slave_id=cfg.communication.slave_id)
        else:
            self.simulator = None
        service = MeterService(cfg, communication, port, transport_factory=factory)
        try:
            service.start(allow_unverified=allow_unverified)
        except MeterError as exc:
            return str(exc)
        self.service = service
        return ""

    def disconnect(self) -> None:
        if self.service is not None:
            self.service.stop()

    # ---- readings --------------------------------------------------------------------------
    def supported(self) -> set[str]:
        return set(self.service.config.supported()) if self.service else set()

    def values(self) -> dict[str, float]:
        """Readings that are valid now (never stale or invalid ones)."""
        if not self.connected:
            return {}
        snap = self.service.snapshot()
        return {pid: m.value for pid, m in snap.measurements.items() if m.validity == "valid" and m.value is not None}

    def status(self) -> dict[str, Any]:
        svc = self.service
        if svc is None:
            return {"connected": False, "status": "disconnected", "message": "", "model": "", "port": "",
                    "verified": None, "simulated": False}
        snap = svc.snapshot()
        c = snap.communication
        return {"connected": svc.running, "status": c["status"], "message": svc.message,
                "model": f"{svc.config.manufacturer} {svc.config.model}", "key": svc.config.key, "port": svc.port,
                "comm": f"{c['baudrate']} {c['databits']}{c['parity']}{c['stopbits']}, slave {c['slave_id']}",
                "verified": svc.config.verified, "simulated": self.simulator is not None}


__all__ = ["ReferenceMeter", "SIMULATOR_PORT"]
