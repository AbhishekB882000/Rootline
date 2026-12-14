"""The 'net' instrument: this PC's mobile hotspot, which the charger joins over Wi-Fi in TC_02.

Windows only: ``hotspot.ps1`` drives the Windows tethering API (the same switch as Settings >
Network > Mobile hotspot). The hotspot shares the PC's own internet connection, so the charger can
reach the RMS broker through it, and the PC is the charger's gateway at 192.168.137.1, where the
mock CSMS listens. The SSID / passphrase / band are applied only when the profile sets them;
otherwise the PC's own hotspot settings are kept and read back."""
from __future__ import annotations

import json
import logging
import os
import subprocess
from pathlib import Path
from typing import Any

from ..core.errors import EvacError, InstrumentUnavailable
from .base import Driver, register

log = logging.getLogger(__name__)
SCRIPT = Path(__file__).with_name("hotspot.ps1")
DEFAULT_IP = "192.168.137.1"            # Windows ICS always gives the hotspot this address
BANDS = {"2.4": "2.4", "2.4ghz": "2.4", "5": "5", "5ghz": "5", "auto": "auto", "": ""}


def run_script(action: str, env: dict[str, str] | None = None, timeout_s: float = 60.0) -> dict[str, Any]:
    """Run hotspot.ps1 and return its JSON. Never raises for a Windows refusal: ok=False + message."""
    full_env = {**os.environ, **(env or {})}
    try:
        out = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                              "-File", str(SCRIPT), "-Action", action], capture_output=True, timeout=timeout_s,
                             env=full_env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError:
        return {"ok": False, "error": "no_powershell", "message": "powershell.exe was not found (Windows only)"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timeout", "message": f"the hotspot did not answer within {timeout_s:g} s"}
    text = out.stdout.decode("utf-8", "replace").strip().splitlines()
    for line in reversed(text):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                break
    err = out.stderr.decode("utf-8", "replace").strip()
    return {"ok": False, "error": "bad_output", "message": (err or " ".join(text))[:300] or "no output"}


@register("net", "windows_hotspot")
class WindowsHotspot(Driver):
    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        super().__init__(run, settings)
        self.info: dict[str, Any] = {}

    def open(self) -> None:
        st = run_script("status")
        if not st.get("ok"):
            raise InstrumentUnavailable(f"PC hotspot: {st.get('message')}")
        self.info = st

    def start(self, ssid: str = "", password: str = "", band: str = "") -> dict[str, Any]:
        """Turn the hotspot on (applying the given SSID / passphrase / band first). Returns the
        status: {state, ssid, password, band, ip, clients}."""
        b = BANDS.get(str(band or "").strip().lower().replace(" ", ""), None)
        if b is None:
            raise EvacError(f"PC hotspot: band '{band}' is not 2.4, 5 or auto",
                            cause="The hotspot band in the profile (cfg.hotspot_band) is not a value Windows accepts.",
                            fix="Set cfg.hotspot_band to 2.4 (most chargers only have 2.4 GHz Wi-Fi), 5 or auto, or leave it empty.")
        if password and len(password) < 8:
            raise EvacError("PC hotspot: the passphrase is shorter than 8 characters",
                            cause="WPA2 needs a passphrase of 8 to 63 characters; Windows refuses a shorter one.",
                            fix="Set cfg.hotspot_password to 8 or more characters (Configure > Run settings).")
        env = {"EVAC_HS_SSID": ssid or "", "EVAC_HS_PASSWORD": password or "", "EVAC_HS_BAND": b}
        st = run_script("start", env, timeout_s=90)
        if not st.get("ok"):
            raise EvacError(f"PC hotspot could not be turned on: {st.get('message')}",
                            cause=_cause(st), fix=_fix(st))
        if str(st.get("state")) != "On":
            raise EvacError(f"PC hotspot is '{st.get('state')}' after the start command",
                            cause="Windows accepted the command but the hotspot did not come on: the Wi-Fi adapter is "
                                  "off, in use by Wi-Fi Direct, or does not support hosting a network on this band.",
                            fix="Turn the hotspot on once in Settings > Network & internet > Mobile hotspot to see the "
                                "reason Windows gives; check the Wi-Fi adapter is on; try cfg.hotspot_band = auto.")
        st["ip"] = st.get("ip") or DEFAULT_IP
        self.info = st
        return st

    def status(self) -> dict[str, Any]:
        st = run_script("status")
        if st.get("ok"):
            st["ip"] = st.get("ip") or DEFAULT_IP
            self.info = st
        return st

    def clients(self) -> list[dict[str, Any]]:
        return list(self.status().get("clients") or [])

    def link_ok(self) -> bool:
        return True

    def describe(self) -> str:
        st = self.info or {}
        return (f"PC hotspot: {st.get('state', '?')}, SSID '{st.get('ssid', '')}', band {st.get('band') or '?'}, "
                f"sharing '{st.get('uplink', '')}'")


def _cause(st: dict[str, Any]) -> str:
    err = st.get("error")
    if err == "no_internet":
        return "Windows shares the PC's own internet connection through the hotspot, and the PC has none right now."
    if err == "not_capable":
        return ("The PC's internet connection cannot be shared (Windows reports the hotspot as not available for it): "
                "a VPN or a metered / managed connection, or no Wi-Fi adapter that can host a network.")
    if err == "no_powershell":
        return "The hotspot is driven through Windows PowerShell, which is not available on this PC."
    return "Windows refused to start the mobile hotspot: the Wi-Fi adapter is off or busy, or the settings are invalid."


def _fix(st: dict[str, Any]) -> str:
    err = st.get("error")
    if err == "no_internet":
        return "Connect the PC to the internet (Wi-Fi or Ethernet) and run the test again; RMS also needs it."
    if err == "not_capable":
        return ("Disconnect any VPN, use a normal Wi-Fi or Ethernet connection, and check Settings > Network & internet > "
                "Mobile hotspot can be switched on by hand.")
    return ("Switch the hotspot on by hand once in Settings > Network & internet > Mobile hotspot to see Windows' reason, "
            "fix it, then run the test again.")
