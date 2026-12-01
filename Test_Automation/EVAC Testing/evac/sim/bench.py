"""Dry-run bench: the SimCharger, a pump thread that advances it, the simulated operator, and the
simulated firmware files the profile refers to."""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

from .. import paths
from .operator import SimOperator
from .world import SimCharger

log = logging.getLogger(__name__)

SIM_ASSETS = paths.APP_DIR / "sim_assets"


def make_assets(cfg: dict[str, Any]) -> None:
    """Create the simulated firmware images named in the profile (if missing)."""
    good_v = None
    for key in ("fw_good", "fw_app_path", "fw_bootloader_path", "fw_corrupt"):
        p = paths.resolve(cfg.get(key))
        if p is None or p.exists():
            continue
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            if key == "fw_corrupt":
                p.write_bytes(b"EVACSIM CORRUPT image\n" + b"\xff" * 4096)
            else:
                import re
                m = re.search(r"(\d+\.\d+\.\d+\.\d+)", p.name)
                good_v = m.group(1) if m else "0.0.0.1"
                p.write_bytes(f"EVACSIM GOOD {good_v} SIMULATED image\n".encode() + b"\x00" * 4096)
        except OSError as exc:
            log.warning("sim asset %s: %s", p, exc)
    # ftp:// URLs (D-86): the sim serves its own copy by file name; fw_short_url is a truncated image
    for key in ("fw_good_url", "fw_short_url"):
        url = str(cfg.get(key) or "")
        if "://" not in url:
            continue
        p = SIM_ASSETS / url.rstrip("/").rsplit("/", 1)[-1]
        if p.exists():
            continue
        try:
            SIM_ASSETS.mkdir(parents=True, exist_ok=True)
            if key == "fw_short_url":
                p.write_bytes(b"EVACSIM SHORT truncated image\n")
            else:
                import re
                m = re.search(r"(\d+\.\d+\.\d+\.\d+)", p.name)
                p.write_bytes(f"EVACSIM GOOD {m.group(1) if m else '0.0.0.1'} SIMULATED image\n".encode() + b"\x00" * 4096)
        except OSError as exc:
            log.warning("sim asset %s: %s", p, exc)


class SimBench:
    def __init__(self, run: Any) -> None:
        self.run = run
        sim = run.profile.get("sim") or {}
        make_assets(run.cfg)
        self.world = SimCharger(run.clock, run.flags, run.cfg, sim.get("firmware"), run.bus,
                                seed=int(sim.get("seed", 7)))
        run.world = self.world
        self.operator = SimOperator(run)
        run.prompts.operator = self.operator
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._pump, name="sim-pump", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _pump(self) -> None:
        while not self._stop.is_set():
            try:
                self.world.update()
            except Exception:
                log.exception("sim pump")
            time.sleep(0.002)

    def stop(self) -> None:
        self._stop.set()
        cp = self.world.cp
        if cp is not None:
            cp.shutdown()
