"""Simulated implementations of every instrument, all backed by one SimCharger (run.world).
Everything they return is SIMULATED."""
from __future__ import annotations

import math
import struct
from pathlib import Path
from typing import Any

from .. import ble_items
from ..core.errors import InstrumentUnavailable, LinkError, NotSupported, Rejected
from ..core.errors import MissingConfig as MissingConfigError
from .real_rms import RmsBase
from ..uart_parser import UartParser
from .base import Driver, register


class SimDriver(Driver):
    simulated = True
    impl = "sim"

    @property
    def w(self) -> Any:
        world = self.run.world
        if world is None:
            raise InstrumentUnavailable("no simulated charger in this run")
        return world

    def open(self) -> None:
        _ = self.w


# ----------------------------------------------------------------------------- uart
@register("uart", "sim")
class SimUart(SimDriver):
    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        super().__init__(run, settings)
        self.parser = UartParser(run.clock, on_line=lambda ln: run.publish("uart", {"i": ln.idx, "t": ln.t, "text": ln.text}))

    def open(self) -> None:
        self.w.uart_sink = lambda text, t: self.parser.feed_line(text, t)
        self.w.update()

    def connected(self) -> bool:
        return True

    @property
    def last_rx(self) -> float:
        return self.parser.last_rx

    def link_ok(self) -> bool:
        return True


# ----------------------------------------------------------------------------- ble
LIVE_CODES = {
    "0x0A": lambda w: w.dut("voltage")[0], "0x14": lambda w: w.dut("current")[0], "0x1A": lambda w: w.cp_levels()[0],
    "0x3E": lambda w: round(w.duty, 1), "0x47": lambda w: int(w.ntc_reading()), "0x52": lambda w: w.fw_version,
    "0x8A": lambda w: w.bl_version, "0x67": lambda w: w.gun_state(), "0x96": lambda w: w.ntc_reading() + 9.5,
    "0x97": lambda w: int(w.ntc_reading()) - 2, "0x01": lambda w: w.dut("energy"),
    "0x35": lambda w: w.dut("session_energy"), "0x84": lambda w: w.dut("power"), "0xCD": lambda w: w.relay_count,
    "0xDF": lambda w: int(w.rms_connected), "0x1D": lambda w: w.rated_a, "0x4F": lambda w: w.dynamic_a or w.rated_a,
    "0x4B": lambda w: w.serial_no, "0x39": lambda w: 0, "0x43": lambda w: 0.4, "0x42": lambda w: 0.4,
    "0x86": lambda w: w.dynamic_a or w.rated_a, "0xE0": lambda w: int(w.rms_enabled),
}


@register("ble", "sim")
class SimBle(SimDriver):
    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        super().__init__(run, settings)
        self.last_resp_s = 0.0

    def open(self) -> None:
        w = self.w
        if not w.flags.get("ble"):
            raise InstrumentUnavailable("this variant has no BLE")
        w.update()
        if w.booted:
            w.ble_connected = True

    def connected(self) -> bool:
        w = self.w
        w.update()
        return bool(w.ble_connected and w.mains and w.booted)

    def link_ok(self) -> bool:
        return self.connected()

    def reconnect(self) -> None:
        self.connect()

    def _traffic(self, direction: str, text: str) -> None:
        self.publish("ble", {"dir": direction, "text": text, "sim": True})

    def scan(self, name: str, timeout_s: float) -> float | None:
        w = self.w
        t0 = self.run.clock.now()
        found_after = float(w.fw["ble_scan_s"])
        while self.run.clock.now() - t0 < timeout_s:
            w.update()
            if w.booted and w.flags.get("ble") and self.run.clock.now() - t0 >= found_after:
                self._traffic("scan", f"found {name or w.serial_no}")
                return round(self.run.clock.now() - t0, 3)
            self.sleep(0.25)
        return None

    def connect(self) -> None:
        w = self.w
        end = self.run.clock.now() + 20.0
        while self.run.clock.now() < end:
            w.update()
            if w.booted and w.mains and w.flags.get("ble"):
                self.sleep(0.4)
                w.ble_connected = True
                self._traffic("link", "connected")
                return
            self.sleep(0.5)
        raise LinkError("BLE: the charger is not advertising")

    def disconnect(self) -> None:
        self.w.ble_connected = False
        self._traffic("link", "disconnected")

    def _ensure(self) -> Any:
        w = self.w
        if not self.connected():
            if w.mains and w.booted:
                self.connect()
            else:
                raise LinkError("BLE link down (charger not powered or booting)")
        t0 = self.run.clock.now()
        self.sleep(float(w.fw["ble_resp_s"]))
        self.last_resp_s = self.run.clock.now() - t0
        return w

    # ---- logical items and raw commands -------------------------------------
    def read(self, item: str) -> Any:
        w = self._ensure()
        w.update()
        name = str(item)
        value: Any
        if name.lower().startswith("0x"):
            value = self._read_code(name)
        elif name == "serial_no":
            value = w.serial_no
        elif name == "mac":
            value = w.mac
        elif name == "client_id":
            value = f"{w.serial_no}|{w.mac.replace(':', '').upper()}"
        elif name == "wifi_status":
            value = int(bool(w.wifi_up))
        elif name == "gsm_status":
            value = int(bool(w.lte_up))
        elif name == "ocpp_cpid":
            value = getattr(w, "charger_id", None) or w.serial_no
        elif name in ("ocpp_server", "ocpp_port", "ocpp_path"):
            from urllib.parse import urlparse
            u = urlparse(w.ocpp_url or "")
            value = {"ocpp_server": f"{u.scheme}://{u.hostname}" if u.hostname else "", "ocpp_port": u.port or 0,
                     "ocpp_path": (u.path or "").strip("/")}[name]
        elif name == "rms_url":
            value = getattr(w, "rms_url", "")
        elif name == "rms_port":
            value = getattr(w, "rms_port", 8883)
        elif name == "rms_enabled":
            value = int(w.rms_enabled)
        elif name == "start_mode":           # 0xAD: 0 = plug & play, 1 = start / stop
            value = 0 if w.fw.get("plug_and_play") else 1
        elif name == "rated_current":
            value = round(w.rated_a)
        elif name == "calibration":
            value = dict(w.gains)
        elif name == "live_voltage":
            value = w.dut("voltage")
        elif name == "live_current":
            value = w.dut("current")
        elif name == "live_power":
            value = w.dut("power")
        elif name == "session_energy":
            value = w.dut("session_energy")
        elif name == "total_energy":
            value = w.dut("energy")
        elif name == "session_log_last":
            value = w.sessions[-1].to_dict() if w.sessions else {}
        elif name == "alarm_log_last_n":
            value = [a for _, a in w.alarm_log[-20:]]
        elif name == "alarms":
            value = sorted(w.alarms)
        elif name == "charger_state":
            value = w.gun_state()
        elif name == "cp_state":
            value = w.cp_letter()
        elif name == "duty":
            value = round(w.duty, 2)
        elif name == "ntc":
            value = round(w.ntc_reading(), 2)
        elif name == "fw_version":
            value = w.fw_version
        elif name == "bl_version":
            value = w.bl_version
        elif name == "relay_count":
            value = w.relay_count
        elif name == "user_config":
            value = dict(w.user_config)
        elif name == "snapshot":
            value = {"serial_no": w.serial_no, "mac": w.mac, "calibration": dict(w.gains),
                     "user_config": dict(w.user_config)}
        elif name == "dlb_sanctioned":
            value = w.dlb_sanctioned if w.dlb_sanctioned is not None else 0.0
        elif name == "ocpp_url":
            value = w.ocpp_url
        elif name == "ocpp_auth_key":
            value = w.ocpp_password
        elif name == "wifi_ssid":
            value = w.wifi_ssid
        elif name == "wifi_password":
            value = w.wifi_pw
        elif name == "ip_mode":
            value = w.eth_mode
        elif name == "rms_enable":
            value = int(w.rms_enabled)
        elif name == "relay_feedback":
            value = bool(getattr(w, "relay_test", False) or w.relay)
        elif name == "ocpp_status":
            value = bool(w.cp is not None and w.cp.connected)
        elif name == "rms_online":
            value = int(bool(w.rms_connected))
        elif name == "alarm_enable_mask":
            value = int(w.alarm_enable)
        elif name == "rfid_last_uid":
            value = w.rfid_last_uid
        elif name == "ble_password":
            value = int(w.user_config.get("0x32", 1234567))
        elif name == "set_current":
            value = w.dynamic_a or w.rated_a
        else:
            spec = ble_items.items_table(self.run.profile.get("ble_items")).get(name)
            if spec and (spec.get("codes") or spec.get("code")):
                code = (spec.get("codes") or [spec.get("code")])[0]
                value = self._read_code(str(code))
            else:
                raise NotSupported(f"BLE item '{name}' is not simulated")
        self._traffic("rx", f"GET {name} -> {value}")
        return value

    def _read_code(self, cid: str) -> Any:
        w = self.w
        key = self._key(cid)
        if key in LIVE_CODES:
            return LIVE_CODES[key](w)
        if key in w.gains:
            return w.gains[key]
        if key in w.user_config:
            return w.user_config[key]
        if key not in w.registers:
            w.registers[key] = self._default(cid)
        return w.registers[key]

    @staticmethod
    def _key(cid: str) -> str:
        try:
            cmd = ble_items.command(cid)
            return cmd.id if " " in cmd.id else f"0x{cmd.code:02X}"
        except Exception:
            return cid

    def _default(self, cid: str) -> Any:
        try:
            cmd = ble_items.command(cid)
        except Exception:
            return 0
        k = ble_items.kind(cmd)
        rng = ble_items.range_of(cmd)
        if k == "float":
            if "GAIN" in cmd.name.upper():
                return 1.0
            if rng:
                return round((rng[0] + rng[1]) / 2.0, 3)
            return 10.0
        if k in ("uint32", "uint16", "uint8"):
            return int(rng[0]) if rng else 0
        if k == "ascii":
            return "SIM"
        return 0

    def _check_value(self, cid: str, value: Any) -> Any:
        try:
            cmd = ble_items.command(cid)
        except Exception:
            return value
        k = ble_items.kind(cmd)
        rng = ble_items.range_of(cmd)
        if k == "float":
            v = float(value)
            if not math.isfinite(v) or abs(v) > 1e6 or (rng and not rng[0] <= v <= rng[1]):
                raise Rejected(f"{cid}: value {value} rejected")
            return v
        if k in ("uint32", "uint16", "uint8"):
            v = int(value)
            top = {"uint8": 255, "uint16": 65535, "uint32": 1_000_000}[k]
            if v < 0 or v > top or (rng and not rng[0] <= v <= rng[1]):
                raise Rejected(f"{cid}: value {value} rejected")
            return v
        return value

    def write(self, item: str, value: Any) -> Any:
        w = self._ensure()
        w.update()
        name = str(item)
        self._traffic("tx", f"SET {name} = {value}")
        with w.lock:
            if name.lower().startswith("0x"):
                v = self._check_value(name, value)
                key = self._key(name)
                if key in ("0x04", "0x12", "0xB6"):
                    w.gains[key] = float(v)
                    w.eeprom_writes += 1
                elif key in ("0x1D", "0x34", "0xAD", "0xC2", "0xBD"):
                    w.set_user(key, v)
                elif key in ("0x4F", "0x86"):
                    if float(v) < 6.0:
                        raise Rejected(f"{name}: {v} A is below 6 A")
                    w.dynamic_a = float(v)
                    w._evaluate(w.t)
                elif key == "0xE0":
                    w.rms_enable(bool(int(v)))
                else:
                    w.registers[key] = v
                    w.eeprom_writes += 1
            elif name == "serial_no":
                w.serial_no = str(value)
                w.eeprom_writes += 1
            elif name == "mac":
                raise NotSupported("BLE item 'mac' is read-only (D-50: it belongs to the Wi-Fi/BLE module)")
            elif name == "alarm_enable_mask":
                w.alarm_enable = int(value)
                w.eeprom_writes += 1
                w._evaluate(w.t)
            elif name == "calibration":
                gains = {str(k): float(v) for k, v in dict(value).items()}
                if any(not (0.5 <= g <= 1.5) for g in gains.values()):
                    raise Rejected("calibration gain outside 0.5..1.5")
                w.gains.update(gains)
                w.eeprom_writes += 1
            elif name == "set_current":
                if float(value) < 6.0:
                    raise Rejected(f"{value} A is below 6 A")
                w.dynamic_a = float(value)
                w._evaluate(w.t)
            elif name == "dlb_sanctioned":
                w.dlb_sanctioned = float(value) if float(value) > 0 else None     # 0 = DLB off
                w.eeprom_writes += 1
                w._evaluate(w.t)
            elif name == "rms_enable":
                w.rms_enable(bool(value))
            elif name == "wifi_ssid":
                w.wifi_ssid = str(value)
            elif name == "wifi_password":
                w.wifi_pw = str(value)
                w._wifi_try(w.t)
            elif name == "ocpp_url":
                w.set_ocpp(url=str(value))
            elif name == "ocpp_cpid":
                w.charger_id = str(value)
                if w.cp is not None:
                    w.cp.cp_id = str(value)
                    w.cp.on_config()
            elif name == "rms_url":
                w.rms_url = str(value)
            elif name == "rms_port":
                if int(value) <= 0:
                    raise Rejected("RMS port 0 is rejected")
                w.rms_port = int(value)
            elif name == "ocpp_auth_key":
                w.set_ocpp(password=str(value))
            elif name == "ocpp_ca":
                w.set_ocpp(ca=value if isinstance(value, bytes) else str(value).encode())
            elif name == "ip_mode":
                w.eth_mode = str(value)
                w.eth_up = False
                w._eth_try(w.t)
            elif name == "ip_addr":
                w.eth_static = str(value)
                w.eth_up = False
                w._eth_try(w.t)
            elif name == "user_config":
                for k, v in dict(value).items():
                    w.set_user(str(k), v)
            else:
                raise NotSupported(f"BLE item '{name}' is not writable in the simulator")
        return value

    def action(self, item: str) -> None:
        w = self._ensure()
        name = str(item)
        self._traffic("tx", f"ACTION {name}")
        if name == "start":
            if not w.authorize("ble"):
                raise Rejected("BLE start refused (gun Available / Finishing / Unavailable / Booting / Fault)")
        elif name == "stop":
            with w.lock:
                w.update()
                if w.session is not None or w.authorized:
                    w.stop_session("Local")
        elif name == "start_stop":
            raise NotSupported("0x3A does nothing on the charger (D-61): use start / stop (0x3C)")
        elif name == "factory_reset":
            w.factory_reset()
        elif name == "factory_reset_full":
            raise NotSupported("the full factory reset (0x53 value 2) is never used by a test")
        elif name == "soft_reset":
            w.soft_reset("ble")
        elif name == "relay_on":
            w.relay_test = True
        elif name in ("relay_off", "relay_normal"):
            w.relay_test = False
        elif name == "rms_enable":
            w.rms_enable(True)
        elif name == "rms_disable":
            w.rms_enable(False)
        else:
            raise NotSupported(f"BLE action '{name}' is not simulated")

    def write_raw(self, item: str, payloads: list[bytes]) -> list[dict[str, Any]]:
        out = []
        for data in payloads:
            w = self._ensure()
            cmd = ble_items.command(item)
            k = ble_items.kind(cmd)
            rejected = False
            try:
                if k == "float":
                    v = struct.unpack(">f", data)[0]
                elif k == "uint8":
                    if data[:3] != b"\0\0\0":
                        raise Rejected("padding")
                    v = data[3]
                else:
                    v = int.from_bytes(data, "big")
                self._check_value(item, v)
                # a valid value: the sim applies it (the caller restores the original afterwards)
                self.write(item, v)
            except (Rejected, ValueError, OverflowError):
                rejected = True
            self._traffic("tx", f"RAW {item} {data.hex(' ').upper()} -> {'rejected' if rejected else 'accepted'}")
            out.append({"data": data.hex(" ").upper(), "rejected": rejected})
        return out

    def fota(self, path: str, drop_link_at: float | None = None, background: bool = False,
             bad_crc: bool = False) -> dict[str, Any]:
        w = self._ensure()
        w.start_fota(str(path), "ble", drop_link_at, bad_crc)
        if background:
            return {"started": True}
        end = self.run.clock.now() + float(w.fw["fota_ble_s"]) * 3 + 60
        while self.run.clock.now() < end:
            w.update()
            if not w.fota.get("active"):
                break
            if not w.ble_connected and w.mains and w.booted and w.fota.get("dropped"):
                self.sleep(2.0)
                w.ble_connected = True
                self._traffic("link", "reconnected during FOTA")
            self.sleep(1.0)
        result = dict(w.fota)
        if result.get("result") == "installed":
            # the charger reboots into the new image
            self.run.current.wait_until(lambda: w.booted, 60) if self.run.current else None
        return result

    def install_cert(self, which: str, path: str) -> dict[str, Any]:
        """RMS certificate over BLE (D-83): stored; the root CA reboots the charger."""
        w = self._ensure()
        self.sleep(2.0)
        self._traffic("tx", f"CERT {which} {Path(path).name}")
        if which == "ca":
            w.soft_reset("cert")
            self.disconnect()
            return {"which": which, "result": "rebooting", "file": Path(path).name, "bytes": 1200}
        return {"which": which, "result": "stored", "file": Path(path).name, "bytes": 1200}

    def wait_back(self, wait_s: float = 120.0) -> bool:
        ctx = self.run.current
        ok = ctx.wait_until(lambda: self.w.booted, wait_s, poll_s=1.0) if ctx else self.w.booted
        if ok:
            self.connect()
        return bool(ok)

    def fota_status(self) -> dict[str, Any]:
        self.w.update()
        return dict(self.w.fota)


# ----------------------------------------------------------------------------- meter
@register("modbus", "sim")
class SimMeter(SimDriver):
    def read(self, quantity: str) -> Any:
        self.sleep(0.05)
        value = self.w.ref(str(quantity))
        self.publish("can", {"src": "meter", "q": quantity, "v": value, "sim": True})
        return value

    def live(self) -> dict[str, Any]:
        w = self.w
        return {"voltage": w.ref("voltage"), "current": w.ref("current"), "power": w.ref("power"),
                "energy": w.ref("energy")}

    def link_ok(self) -> bool:
        return True


# ----------------------------------------------------------------------------- load
@register("load", "sim")
class SimLoad(SimDriver):
    def set_current(self, amps: float, follow: bool = False) -> None:
        self.w.load_set_current(float(amps), follow)
        self.publish("can", {"src": "load", "setpoint_a": float(amps), "follow": follow, "sim": True})

    def off(self) -> None:
        self.w.load_set_current(0.0, True)
        self.publish("can", {"src": "load", "setpoint_a": 0.0, "event": "off", "sim": True})

    def set_phases(self, n: int) -> None:
        self.w.load_phases = 3 if int(n) == 3 and self.w.install_phases == 3 else 1

    def measured(self) -> list[float]:
        return self.w.currents_true()

    def link_ok(self) -> bool:
        return True


# ----------------------------------------------------------------------------- scope
@register("scope", "sim")
class SimScope(SimDriver):
    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        super().__init__(run, settings)
        self.armed: dict[str, Any] = {}

    def measure(self, channel: str, kind: str) -> float:
        w = self.w
        w.update()
        self.sleep(0.3)
        hi, lo = w.cp_levels()
        k = str(kind)
        if k == "mean":
            v = hi if not w.pwm_on else (hi * w.duty + lo * (100 - w.duty)) / 100.0
        elif k == "top":
            v = hi
        elif k == "base":
            v = lo
        elif k == "frequency":
            v = float(w.fw["cp_freq_hz"]) if w.pwm_on else 0.0
        elif k == "duty":
            v = round(w.duty, 3) + w.rng.uniform(-0.05, 0.05) if w.pwm_on else 100.0
        elif k == "rise_10_90":
            v = float(w.fw["cp_rise_us"])
        elif k == "fall_10_90":
            v = float(w.fw["cp_fall_us"])
        else:
            raise NotSupported(f"scope measurement '{k}'")
        self.publish("scope", {"ch": channel, "kind": k, "value": v, "sim": True})
        return v

    def capture(self, folder: Path, name: str) -> Path:
        w = self.w
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.csv"
        hi, lo = w.cp_levels()
        period = 1.0 / max(float(w.fw["cp_freq_hz"]), 1.0)
        lines = ["# SIMULATED CP waveform", "time_s,cp_v"]
        for n in range(2000):
            t = n * period * 5 / 2000
            phase = (t % period) / period * 100
            lines.append(f"{t:.7f},{hi if (phase < w.duty or not w.pwm_on) else lo:.3f}")
        path.write_text("\n".join(lines), encoding="utf-8")
        return path

    def setup_cp(self) -> None:
        self.armed = {}

    def pwm_present(self) -> bool:
        w = self.w
        w.update()
        self.sleep(0.3)
        return bool(w.pwm_on and w.mains)

    def cp_snapshot(self, folder: Path, name: str) -> dict[str, Any]:
        """A synthetic 2 ms record of the simulated CP (levels, duty, 1 kHz, linear edges, noise) and
        the measurements a scope would make on it. SIMULATED."""
        from .. import waveform
        w = self.w
        w.update()
        self.sleep(0.5)
        hi, lo = w.cp_levels()
        pwm = bool(w.pwm_on and w.mains)
        freq = float(w.fw["cp_freq_hz"])
        rise_s, fall_s = float(w.fw["cp_rise_us"]) * 1e-6, float(w.fw["cp_fall_us"]) * 1e-6
        duty = max(0.0, min(100.0, float(w.duty)))
        period = 1.0 / freq
        n, span = 2000, 2e-3                    # 1 us per point: enough for the report, cheap in a fast dry run
        dt = span / n
        t0 = -span / 2
        high_s = period * duty / 100.0
        volts: list[float] = []
        for i in range(n):
            t = t0 + i * dt
            if not pwm:
                v = hi
            else:
                ph = (t - t0) % period              # the record starts on a rising edge
                if ph < rise_s:
                    v = lo + (hi - lo) * ph / rise_s
                elif ph < high_s:
                    v = hi
                elif ph < high_s + fall_s:
                    v = hi - (hi - lo) * (ph - high_s) / fall_s
                else:
                    v = lo
            volts.append(v + w.rng.gauss(0.0, 0.03))
        top, base = (hi, lo) if pwm else (hi, hi)
        values = {"top": top, "base": base, "vpp": (max(volts) - min(volts)), "mean": sum(volts) / n}
        if pwm:
            values.update(frequency=freq + w.rng.uniform(-0.2, 0.2), duty=duty + w.rng.uniform(-0.05, 0.05),
                          rise_us=float(w.fw["cp_rise_us"]), fall_us=float(w.fw["cp_fall_us"]),
                          pwidth_us=high_s * 1e6, nwidth_us=(period - high_s) * 1e6)
        csv = waveform.write_csv(folder / f"{name}.csv", t0, dt, volts,
                                 f"SIMULATED CP waveform\nEV state {w.ev}, PWM {'on' if pwm else 'off'}")
        snap = waveform.snapshot(values, t0=t0, dt=dt, volts=volts, csv=csv, simulated=True)
        self.publish("scope", {"ch": "cp", "kind": "snapshot", "name": name, "sim": True,
                               "value": {k: snap[k] for k, _l, _u in waveform.PARAMS} | {"pwm": snap["pwm"]}})
        return snap

    def arm(self, trigger: str, ch2: str = "") -> None:
        self.w.update()
        self.armed = {"t": self.w.t, "trigger": str(trigger), "ch2": str(ch2)}

    def delta(self, start: str, end: str) -> float:
        w = self.w
        w.update()
        if not self.armed:
            raise NotSupported("scope.delta before scope.arm")
        t_arm = self.armed["t"]
        edge = None
        if start == "cp_edge":
            hit = w.first("ev", t_arm)
            edge = hit[0] if hit else None
        elif start == "epo_edge":
            hit = w.first("io", t_arm, lambda v: v[0] == "epo" and v[1])
            edge = hit[0] if hit else None
        if edge is None:
            raise NotSupported(f"no trigger ({start}) after the scope was armed")
        want = end == "vout_present"
        hit = w.first("relay", edge, lambda v: bool(v) == want)
        if hit is None:
            # the relay may switch later than now: wait a little for it
            self.sleep(5.0)
            w.update()
            hit = w.first("relay", edge, lambda v: bool(v) == want)
        if hit is None:
            raise NotSupported(f"{end}: no output change after the trigger")
        return round(hit[0] - edge, 6)


# ----------------------------------------------------------------------------- ev / leak / io / mains / acsrc
@register("ev", "sim")
class SimEv(SimDriver):
    def set_state(self, state: str) -> None:
        self.w.ev_set(str(state))
        self.publish("run", {"event": "ev_state", "state": str(state), "sim": True})

    @property
    def state(self) -> str:
        return self.w.cp_letter() if self.w.ev not in ("NO_DIODE",) else "B"


@register("leak", "sim")
class SimLeak(SimDriver):
    def inject(self, kind: str, ma: float) -> None:
        self.w.leak_set(str(kind), float(ma))

    def off(self) -> None:
        self.w.leak_set("", 0.0)


@register("io", "sim")
class SimIo(SimDriver):
    def disconnect(self, what: str) -> None:
        if what == "rcd":
            self.w.io_set("rcd_disconnected", True)
        else:
            raise NotSupported(f"io.disconnect({what})")

    def restore(self) -> None:
        self.w.restore_io()

    def ntc(self, mode: str) -> None:
        self.w.io_set("ntc", str(mode))

    def aux_short(self, on: bool) -> None:
        self.w.io_set("aux_short", bool(on))

    def pe(self, state: str) -> None:
        self.w.io_set("pe_open", str(state) == "open")

    def rcd_line(self, level: str) -> None:
        self.w.io_set("rcd_line_high", str(level) == "high")

    def house_load(self, amps: float) -> None:
        self.w.io_set("house_a", float(amps))


@register("mains", "sim")
class SimMains(SimDriver):
    def cut(self) -> None:
        self.w.mains_set(False)

    def restore(self) -> None:
        self.w.mains_set(True)

    def cycle(self, off_s: float = 5.0) -> None:
        self.cut()
        self.sleep(off_s)
        self.restore()


@register("acsrc", "sim")
class SimAcsrc(SimDriver):
    def ramp(self, direction: str, until: str, step_v: float = 1.0, dwell_s: float = 2.0) -> float:
        w = self.w
        v = w.mains_v
        start_alarms = set(w.alarms)
        for _ in range(400):
            v += step_v if direction == "up" else -step_v
            w.set_mains_voltage(v)
            self.sleep(dwell_s)
            w.update()
            tripped = bool({"MAINS_HIGH", "MAINS_LOW"} & set(w.alarms))
            if until == "trip" and tripped and not ({"MAINS_HIGH", "MAINS_LOW"} & start_alarms):
                return round(v, 2)
            if until == "recover" and not tripped:
                return round(v, 2)
        raise NotSupported("the AC source ramp ended without the expected change")

    def nominal(self) -> None:
        self.w.set_mains_voltage(230.0)


# ----------------------------------------------------------------------------- prog / rms / manual
@register("prog", "sim")
class SimProg(SimDriver):
    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        super().__init__(run, settings)
        self.exit_code: int | None = None
        self.verified = False
        self.output = ""

    def _op(self, op: str, *args: str) -> int:
        self.sleep(3.0 if op != "write" else 20.0)
        res = self.w.prog_op(op, *args)
        self.exit_code = int(res.get("exit_code", 1))
        self.output = str(res.get("out", ""))
        if op == "verify":
            self.verified = bool(res.get("verified"))
        if op == "erase":
            self.verified = False
        return self.exit_code

    def erase(self) -> int:
        return self._op("erase")

    def write(self, path: str, addr: str) -> int:
        return self._op("write", str(path), str(addr))

    def verify(self) -> int:
        return self._op("verify")

    def reset(self) -> int:
        return self._op("reset")


RMS_STATUS_CODE = {"AVAILABLE": 0, "GUN_CONNECTED": 1, "PREPARING": 2, "CHARGING": 3, "FAULT": 4, "FINISHING": 5,
                   "EVSE_SUSPENDED": 6, "EV_SUSPENDED": 7, "BOOTING": 8, "UNAVAILABLE": 9}
RMS_CP_CODE = {"A": 0, "B": 1, "C": 2, "D": 3, "E": 4, "F": 5}


def _iso_wall(t: float) -> str:
    import datetime as _dt
    return _dt.datetime.fromtimestamp(t, _dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@register("rms", "sim")
class SimRms(SimDriver, RmsBase):
    """RMS in a dry run: the simulated charger's packets, built from its state when it is online."""

    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        RmsBase.__init__(self, run, settings)
        self._seen_telemetry = 0
        self.subscribed = False

    def cert_files(self) -> dict[str, Path]:
        from .. import paths as _paths
        out = {}
        for key in ("ca_path", "cert_path", "key_path"):
            p = _paths.resolve(self.settings.get(key)) or Path(f"sim_{key}.pem")
            out[key] = p
        return out

    def wait_ready(self, timeout_s: float) -> bool:
        return True

    def subscribe(self, serial: str, mac: str) -> str:
        import re as _re
        self.client_id = f"{serial}|{_re.sub(r'[:.-]', '', str(mac)).upper()}"
        self.subscribed = True
        return self.client_id

    def _pump(self) -> None:
        """Telemetry the simulated charger sent since the last look -> status packets."""
        w = self.w
        w.update()
        new = w.rms_telemetry[self._seen_telemetry:]
        self._seen_telemetry = len(w.rms_telemetry)
        if self.subscribed and w.rms_connected:
            for _t in new:
                self._emit("status")

    def device_packets(self, msg_type: str | None = None, since_t: float | None = None) -> list[dict[str, Any]]:
        self._pump()
        return RmsBase.device_packets(self, msg_type, since_t)

    def _emit(self, msg_type: str) -> None:
        w = self.w
        wall = self.run.clock.wall()
        if msg_type == "status":
            v = w.dut("voltage")
            i = w.dut("current")
            sess = w.session or (w.sessions[-1] if w.sessions else None)
            from .. import ble_items as _bi
            word = 0
            for name in w.alarms:
                bit = _bi.ALARM_BIT.get(name)
                if bit is not None:
                    word |= 1 << bit
            body = {"timestamp": _iso_wall(wall),
                    "51.1": {"51.1.1": v[0] if isinstance(v, list) else v, "51.1.5": i[0] if isinstance(i, list) else i,
                             "51.1.11": round(w.dut("energy"), 3)},
                    "51.2": {"51.2.1": int(bool(w.cp is not None and w.cp.connected)), "51.2.3": int(bool(w.wifi_up))},
                    "51.3": {"51.3.1": word & 0xFFFFFFFF, "51.3.2": word >> 32},
                    "51.4": {"51.4.1": 1, "51.4.2": {
                        "51.4.2.1": 1, "51.4.2.3": {"51.4.2.3.1": RMS_STATUS_CODE.get(w.gun_state(), 9)},
                        # as the charger: +/- PWM voltage, relay PWM duty (100 when PWM is off)
                        "51.4.2.4": round(w.cp_levels()[0], 2),
                        "51.4.2.5": round(w.cp_levels()[1], 2) if w.pwm_on else -0.85,
                        "51.4.2.6": round(w.duty, 1) if w.pwm_on else 100.0,
                        "51.4.2.7": {"51.4.2.7.1": int(w.session is not None), "51.4.2.7.2": sess.id if sess else 0,
                                     "51.4.2.7.3": round(sess.energy_kwh, 3) if sess else 0,
                                     "51.4.2.7.4": round(w.dut("energy") - (sess.energy_kwh if sess else 0), 3),
                                     "51.4.2.7.7": _iso_wall(wall) if sess else "1900-00-00T00:00:00+05:30"}}}}
        elif msg_type == "sysinfo.conf":
            body = {"timestamp": _iso_wall(wall),
                    "53.1": {"53.1.1": w.serial_no, "53.1.2": f"V{w.fw_version}", "53.1.6": f"BL_V{w.bl_version}",
                             "53.1.12": w.mac.replace(":", "")},
                    "53.2": {"53.2.2": round(w.rated_a)}}
        elif msg_type == "cfg.conf":
            from urllib.parse import urlparse as _up
            u = _up(w.ocpp_url or "")
            body = {"timestamp": _iso_wall(wall),
                    "52.3": {"52.3.1": {"52.3.1.1": u.hostname or "", "52.3.1.2": u.port or 0,
                                        "52.3.1.3": (u.path or "").strip("/")},
                             "52.3.3": {"52.3.3.1": getattr(w, "charger_id", None) or w.serial_no},
                             "52.3.4": {"52.3.4.1": int(w.rms_enabled), "52.3.4.2": getattr(w, "rms_url", ""),
                                        "52.3.4.3": getattr(w, "rms_port", 8883)}}}
        else:
            return
        import json as _json
        self._store(f"rms/dev/ac/{self.client_id}/{msg_type}", _json.dumps(body))

    def request(self, msg_type: str, payload: Any = None, wait: bool = True) -> None:
        if not self.subscribed:
            raise MissingConfigError("RMS: not subscribed yet")
        self._store(f"rms/ser/ac/{self.client_id}/{msg_type}", "{}")
        if not self.w.rms_connected:
            return
        reply = {"trig.stat": "status", "sysinfo.req": "sysinfo.conf", "cfg.req": "cfg.conf"}.get(msg_type)
        if reply:
            self._emit(reply)

    def wait_packet(self, msg_type: str | None, since_t: float, timeout_s: float) -> dict[str, Any] | None:
        ctx = self.run.current
        got: list[Any] = []

        def seen() -> bool:
            got[:] = self.device_packets(msg_type, since_t)
            return bool(got)
        if ctx is not None:
            ctx.wait_until(seen, timeout_s, poll_s=0.5)
        else:
            seen()
        return got[0] if got else None

    def wait_connected(self, timeout_s: float) -> bool:
        ctx = self.run.current
        return bool(ctx.wait_until(lambda: self.w.rms_connected, timeout_s)) if ctx else self.w.rms_connected

    def wait_telemetry(self, timeout_s: float) -> bool:
        t0 = self.run.clock.now()
        ctx = self.run.current
        return bool(ctx.wait_until(lambda: any(t >= t0 for t in self.w.rms_telemetry), timeout_s)) if ctx else False

    def fota(self, path: str) -> dict[str, Any]:
        w = self.w
        w.start_fota(str(path), "rms")
        ctx = self.run.current
        if ctx:
            ctx.wait_until(lambda: not w.fota.get("active"), float(w.fw["fota_rms_s"]) * 2 + 60)
            if w.fota.get("result") == "installed":
                ctx.wait_until(lambda: w.booted, 60)
        return dict(w.fota)


@register("manual", "sim")
class SimManual(SimDriver):
    """The 'manual' instrument in a dry run: prompts are answered by the simulated operator."""

    def enter(self, var: str, unit: str, text: str) -> float:
        ans = self.ask("enter", text, unit=unit, fields=[var])
        return float(ans.get("value"))

    def enter_table(self, var: str, fields: list[str], unit: str, text: str = "") -> dict[str, float]:
        ans = self.ask("enter_table", text or f"Enter {var}", unit=unit, fields=[str(f) for f in fields])
        return {str(k): float(v) for k, v in (ans.get("values") or {}).items()}

    def confirm(self, var: str, text: str) -> bool:
        ans = self.ask("confirm", text, fields=[var])
        return str(ans.get("action", "")).lower() in ("yes", "done", "ok", "true")

    def choose(self, var: str, text: str, options: list[str]) -> str:
        ans = self.ask("choose", text, fields=[var], options=options)
        return str(ans.get("value", options[0] if options else ""))


# ----------------------------------------------------------------------------- PC hotspot
@register("net", "sim")
class SimNet(SimDriver):
    """The PC hotspot in a dry run: the simulated charger's access point."""
    IP = "192.168.137.1"

    def start(self, ssid: str = "", password: str = "", band: str = "") -> dict[str, Any]:
        w = self.w
        ssid = ssid or "EVAC-SIM-HOTSPOT"
        password = password or "evacsim123"
        w.fw["lab_ssid"], w.fw["lab_wifi_pw"] = ssid, password
        w.ap_on = True
        return self.status() | {"ssid": ssid, "password": password}

    def status(self) -> dict[str, Any]:
        w = self.w
        return {"ok": True, "state": "On", "ssid": w.fw.get("lab_ssid") or "", "password": w.fw.get("lab_wifi_pw") or "",
                "band": "2.4", "ip": self.IP, "uplink": "sim", "clients": self.clients()}

    def clients(self) -> list[dict[str, Any]]:
        w = self.w
        w.update()
        return [{"mac": w.mac, "names": [w.serial_no]}] if w.wifi_up else []

    def describe(self) -> str:
        return "PC hotspot (simulated)"
