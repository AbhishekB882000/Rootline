"""The simulated engineer for dry runs: answers every prompt and performs the physical action
the prompt asks for on the SimCharger (heat gun, EPO, phase loss, RFID taps...). Readings it
types are plausible bench values. Everything is SIMULATED."""
from __future__ import annotations

import logging
import re
from typing import Any

log = logging.getLogger(__name__)


class SimOperator:
    def __init__(self, run: Any) -> None:
        self.run = run
        self.answered = 0

    @property
    def w(self) -> Any:
        return self.run.world

    def sleep(self, s: float) -> None:
        ctx = self.run.current
        if ctx is not None:
            ctx.sleep(s)
        else:
            self.run.clock.sleep(s)

    def __call__(self, prompt: Any) -> dict[str, Any]:
        self.answered += 1
        try:
            if prompt.kind == "prompt":
                self._act(prompt.text)
                return {"action": "done"}
            if prompt.kind == "enter":
                return {"action": "done", "value": self._reading(prompt.fields[0] if prompt.fields else "", prompt.text)}
            if prompt.kind == "enter_table":
                return {"action": "done", "values": {f: self._table_value(f) for f in prompt.fields}}
            if prompt.kind == "confirm":
                return {"action": "yes"}
            if prompt.kind == "choose":
                return {"action": "done", "value": prompt.options[0] if prompt.options else ""}
        except Exception:                       # the operator must never break the run
            log.exception("sim operator")
        return {"action": "done"}

    # ------------------------------------------------------------------ actions
    def _act(self, text: str) -> None:
        w = self.w
        if w is None:
            return
        t = text.lower()
        cfg = self.run.cfg
        if "keep heating" in t:
            w.io_set("heat_until_stop", True)
        elif "heat gun" in t:
            w.io_set("heat_rate", 0.2)
        elif "open one phase" in t:
            w.io_set("phase_loss", True)
        elif "close l2" in t:
            w.io_set("phase_loss", False)
        elif "press epo" in t:
            w.io_set("epo", True)
        elif "release epo" in t:
            w.io_set("epo", False)
        elif "disconnect em4m" in t:
            w.io_set("dlb_meter_ok", False)
        elif "twice quickly" in t:
            uid = str(cfg.get("rfid_valid_uid", ""))
            w.rfid_tap(uid)
            self.sleep(0.5)
            w.rfid_tap(uid)
        elif "invalid card" in t:
            w.rfid_tap(str(cfg.get("rfid_invalid_uid") or "DEADBEEF0000"))
        elif "valid card" in t:
            w.rfid_tap(str(cfg.get("rfid_valid_uid", "")))
        elif "switch the ap off" in t:
            m = re.search(r"(\d+)\s*s", t)
            w.io_set("ap_on", False)
            self.sleep(float(m.group(1)) if m else 30.0)
            w.io_set("ap_on", True)
        elif "pull the cable" in t:
            m = re.search(r"(\d+)\s*s", t)
            w.io_set("eth_cable", False)
            self.sleep(float(m.group(1)) if m else 10.0)
            w.io_set("eth_cable", True)
        elif t.startswith("disable "):
            w.io_set("disable_iface", t.split()[1].strip(".,"))
        # anything else (set-up instructions) is simply acknowledged

    # ------------------------------------------------------------------ readings
    def _reading(self, var: str, text: str) -> float:
        lim = self.run.limits
        flags = self.run.flags
        if var == "r_pp":
            nominal = lim.get("gun_pp_32a_ohm") if int(flags.get("gun_a", 32)) == 32 else lim.get("gun_pp_20a_ohm")
            return round(float(nominal or 220) * 1.01, 2)
        table = {"r_pe": 0.045, "r_cp": 0.32, "r_iso": 480.0, "r_ins": 250.0, "leak": 1.2, "r_bond": 0.038,
                 "i_touch": 0.6, "v_trip": 265.0, "v_recover": 259.0}
        if var in table:
            return table[var]
        if var == "t_ref" and self.w is not None:
            return round(self.w.ntc_reading() - 0.4, 2)
        return 0.0

    def _table_value(self, field: str) -> float:
        if field in ("L1", "L2", "L3", "N"):
            return 0.04
        nominal = (self.run.cfg.get("rail_nominal") or {}).get(field)
        return round(float(nominal) * 1.005, 4) if nominal is not None else 0.0
