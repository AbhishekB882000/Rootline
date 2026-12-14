"""Error reporting: every problem in a result says what went wrong, why it may have happened and
what to correct, so a report can be acted on without asking the person who ran it.

A diagnosis is ``{"nature": ..., "cause": ..., "fix": ...}``:

* nature - what exactly went wrong (the measured value against the limit, the step that failed...)
* cause  - the likely reason(s), most likely first
* fix    - the correction needed to resolve it

Sources, in order: the exception itself (``EvacError(..., cause=, fix=)`` raised where the reason is
known), the rules below (the bench's known failure modes, matched on the message), and a fallback per
verdict. Observations made during a test that still ran (``TestContext.observe``) use the same shape."""
from __future__ import annotations

import re
from typing import Any

from .util import fmt

Diagnosis = dict[str, str]

#: (pattern on the reason / error text, possible cause, required rectification). {1}, {2}... = groups.
RULES: list[tuple[str, str, str]] = [
    # ---- set-up: ports, resources, addresses
    (r"(uart|modbus|ev|scope|ble)\b[^.]*?(no COM port set|choose the IO card's COM port|no VISA resource set|"
     r"set the charger's BLE address)",
     "The {1} connection is not set up in the profile, so the instrument could not be opened.",
     "Configure > Instruments: set the {1} connection (use Scan), press Test connection until it shows OK, "
     "then Save as so the profile keeps it."),
    (r"(could not open port|PermissionError|Access is denied|being used by another|is (already )?in use)",
     "The COM port is held by another program: the EV Simulator or Oscilloscope tool, a second EVAC Testing "
     "window, or a terminal (PuTTY, Tera Term).",
     "Close the other program (and every other EVAC Testing window), then run the test again."),
    (r"(pymodbus|pyvisa|bleak|pyserial) is not installed|is pymodbus installed",
     "A Python package EVAC needs is missing from its .venv.",
     "Close EVAC Testing and start EVAC_Testing.bat again: it rebuilds the .venv (needs internet)."),
    (r"(EV_Simulator|Load_Sim|RMS|Energy Meter|Bluetooth)[^.]*?(folder is missing|module .*?is not present|import failed)",
     "The {1} tool folder next to EVAC Testing is missing or broken; EVAC reuses its driver.",
     "Restore Test_Automation/{1} next to the EVAC Testing folder (same layout as the package)."),
    # ---- scope
    (r"CP trace is clipped",
     "The scope's probe setting does not match the probe (x1 / x10 switch), so the CP is scaled off the "
     "screen; or the CP channel's V/div is too small.",
     "Configure > Instruments > Oscilloscope: set Probe to match the probe's switch (1:1 or 10:1), Save as, "
     "and run again. The CP should read about +12 V at state A."),
    (r"scope: (acquisition failed|waveform read failed)|scope: :",
     "The scope did not answer in time: USB/VISA dropped, the scope is in a menu, or it waits for a trigger "
     "that never comes.",
     "Check the USB cable and that the scope shows the CP; press Run on the scope; re-run Test connection on "
     "the Oscilloscope card."),
    # ---- IO card (EV simulator)
    (r"IO card[^.]*?(did not answer|was not set|not connected|stopped answering|No response)",
     "The IO card did not answer on RS485: card not powered, RS485 A/B swapped or loose, wrong COM port or "
     "slave ID (0x70), or the EV Simulator tool holds the port.",
     "Check the card's power and RS485 wiring, close the EV Simulator tool, and press Test connection on the "
     "RS485 #1 IO card card (Configure > Instruments)."),
    (r"relays changed by themselves",
     "The IO card dropped or changed its relays without a command: a card reset or power dip, or its "
     "~15 s communication watchdog (no request reached it).",
     "Check the IO card's supply and the RS485 cable; if it repeats, report it with the time from this report."),
    (r"voltage map",
     "The EV Simulator's voltage map (which relays make 12 / 9 / 6 V) is incomplete or unreadable.",
     "Open the EV Simulator tool > Voltage map: set the relays for 12 V, 9 V and 6 V, measure the CP, tick "
     "Verified and save."),
    # ---- BLE
    (r"BLE: (charger not found|the charger is not advertising)|BLE (connect|scan) failed|BLE link down",
     "The charger was not reachable over BLE: not powered or still booting, out of range, already connected "
     "to a phone app, or the BLE address in the profile is not this charger's.",
     "Power the charger and wait for it to finish booting, disconnect any phone app, check the address on the "
     "Bluetooth card (Scan), then run again."),
    (r"BLE: no reply to ([0-9A-F ]+)",
     "The charger did not answer BLE frame {1}: it was busy (rebooting, saving), or this firmware does not "
     "support the command.",
     "Run the test again; if it repeats, check the command code against the firmware's BLE command list."),
    (r"BLE item '([^']+)' (has no command|is not in)",
     "The BLE command for '{1}' is not defined, so EVAC cannot read or write it.",
     "Add the command for '{1}' in config/ble_items.json (code and encoding from the firmware team)."),
    (r"Rejected|FF FF FF FF",
     "The charger refused the command (reply FF FF FF FF): value out of its range, wrong state, or not "
     "allowed in this firmware.",
     "Check the value sent and the charger's state at that moment (UART log); confirm with the firmware team."),
    # ---- OCPP
    (r"not connected to the mock CSMS|did not connect to the mock CSMS|BootNotification not received",
     "The charger never connected to EVAC's mock CSMS: it points at another server, has no network, or this "
     "PC's address / port is wrong or blocked by the firewall.",
     "Configure > Instruments > OCPP mock CSMS: set This PC's address (the one the charger can reach), allow "
     "the port in Windows Firewall, check the charger's network, and run again."),
    # ---- TC_02: PC hotspot, RMS broker, certificates
    (r"did not join the PC hotspot",
     "The charger did not join the hotspot: the hotspot runs on 5 GHz while the charger's Wi-Fi is 2.4 GHz "
     "only, the SSID/passphrase written over BLE was not stored, or the charger is out of range.",
     "Set cfg.hotspot_band to 2.4, check the Wi-Fi SSID / password rows under Configuration written over BLE, "
     "keep the charger close to the PC, and run again."),
    (r"PC hotspot|mobile hotspot|tethering",
     "Windows could not run the mobile hotspot: no internet connection to share (the hotspot needs an uplink), "
     "the Wi-Fi adapter cannot host a network, Wi-Fi is off, or a policy blocks the hotspot.",
     "Windows Settings > Network & internet > Mobile hotspot: check it turns on by hand with an internet "
     "connection active and Wi-Fi on; then run again. Set cfg.hotspot_ssid / hotspot_password in the profile "
     "to fix the credentials."),
    (r"MQTTX CLI not found|mqttx",
     "The MQTTX command-line client that EVAC uses to talk to the RMS broker is not installed on this PC.",
     "Install Node.js, then run: npm install -g @emqx/mqttx-cli (or the MQTTX 1.10 CLI); check that 'mqttx "
     "--version' works in a new terminal, then restart EVAC Testing."),
    (r"rms: the (\w[\w ]*) file is (not set|not found)",
     "The RMS {1} file named in the profile is missing, so the broker connection and the BLE certificate "
     "install cannot be done.",
     "Configure > Instruments > RMS: point the CA certificate, client certificate and client key at the files "
     "in Prod_RMS_Certs (for this charger's client ID), then Save as."),
    (r"RMS: not subscribed|RMS client ID could not be read",
     "EVAC subscribes to the charger's RMS topics with its client ID (serial|BLE MAC), read over BLE (0xE1); "
     "that read did not happen or returned nothing.",
     "Check the BLE connection and that the firmware supports item 0xE1; then run again."),
    (r"could not be installed over BLE|did not come back within .* after the certificates",
     "The certificate transfer over BLE failed: the charger refused the ARM frame or the CRC (wrong file, "
     "not PEM, too long for the slot), or it did not come back on BLE after its reboot.",
     "Check the file is the right PEM for this client ID; look at ble.log for the 10 AC 41 frames and the "
     "VERIFY reply (24 24 24); power-cycle the charger if BLE does not come back, then run again."),
    (r"RMS[^.]*?(did not connect|not online|no (status|telemetry|reply))",
     "The charger did not reach the RMS broker: the certificates do not match the client ID or are not "
     "installed, the broker URL/port is wrong, the hotspot has no internet uplink, or port 8883 is blocked.",
     "Check the RMS rows under Configuration written over BLE and the certificate results, that the hotspot "
     "uplink has internet, and that the client ID has certificates on the broker; then run again."),
    # ---- configuration values
    (r"cfg\.(\w+) is not set",
     "The test needs the charger value cfg.{1}, which is empty in this profile.",
     "Configure > Charger values (cfg): fill {1}, Save as, and run the test again."),
    (r"limits\.(\w+) is null",
     "The test needs the limit {1}, which has no value yet (firmware value still to be given).",
     "Configure > Limits: set {1} (from the spec or the firmware team), Save as, and run again."),
    (r"firmware file not found|no firmware file",
     "The firmware file named in the profile does not exist at that path.",
     "Configure > Charger values (cfg): correct the firmware file path, or copy the file there."),
    # ---- flow
    (r"timeout after ([\d.]+) s",
     "The test did not finish within its {1} s time-out: a step waited for something that never happened "
     "(no reply, no state change), or the test needs longer on this charger.",
     "Look at the last step in the step log and the UART log at that time to see what it waited for; if the "
     "charger is only slow, raise the test's timeout_s in the catalogue."),
    (r"SAFETY WATCHDOG: (.+)",
     "The safety watchdog stopped the run: {1}.",
     "Check the charger and the load before running again; do not raise the absolute limits to get past it."),
    (r"PromptTimeout|no answer to the prompt",
     "A manual step waited for the engineer and nobody answered in time.",
     "Run the test again and answer the prompt, or connect the instrument so no prompt is needed."),
    (r"was never measured|has no value|has no samples|has no entries|never matched",
     "A value the result needs was not produced: the step that measures it failed or was skipped earlier, "
     "or the charger never logged / sent it.",
     "Fix the first failed step in the step log; if no step failed, check that the charger sends that value "
     "(UART log, BLE log)."),
    (r"requires (\w+)|this variant has no (\w+)|not applicable",
     "The selected variant does not have the feature this test needs.",
     "Nothing to correct if the variant is right; otherwise choose the correct Variant at the top of Configure."),
    (r"planned but not built yet",
     "The instrument driver chosen in the profile does not exist yet.",
     "Configure > Instruments: choose another driver (e.g. Manual) for that instrument."),
]

_COMPILED = [(re.compile(p, re.I), c, f) for p, c, f in RULES]


def _fill(text: str, m: re.Match[str]) -> str:
    out = text
    for i, g in enumerate(m.groups(), start=1):
        out = out.replace("{" + str(i) + "}", (g or "").strip())
    return out


def from_rules(text: str) -> tuple[str, str] | None:
    for rx, cause, fix in _COMPILED:
        m = rx.search(text or "")
        if m:
            return _fill(cause, m), _fill(fix, m)
    return None


def _failed_judges(res: Any) -> list[Any]:
    return [j for j in res.judges if j.passed is False]


def diagnose(res: Any) -> Diagnosis | None:
    """The diagnosis for a FAIL / ERROR / NOT RUN result (None for PASS, SKIPPED, unselected tests)."""
    v = res.verdict.value
    reason = res.reason or ""
    if v in ("PASS", "SKIPPED") or reason in ("not selected", "") and v == "NOT RUN":
        return None
    if reason == "run stopped by the engineer":
        return {"nature": "The test was not run: the run was stopped before it.",
                "cause": "Stop was pressed during the run.",
                "fix": "Run the test again (Results > Retest)."}
    given = dict(res.diagnosis or {})
    text = " ".join([reason, *res.notes[-5:]])
    ruled = from_rules(text)

    if v == "FAIL" and any("sync_" in j.src for j in _failed_judges(res)):
        lines = [f"{j.src}: measured {fmt(j.measured)}, limit {j.limit or '-'}" for j in _failed_judges(res)]
        nature = "BLE, OCPP and RMS do not agree: " + "; ".join(lines)
        cause = ("One interface reports a stale, missing or different value, or a link did not come up. Each "
                 "problem is listed with its own cause under Cross-Interface Data Sync and in the observations.")
        fix = ("Work through the problems in the Cross-Interface Data Sync section (sync.json): fix links and "
               "configuration first, then report real data differences to firmware with the per-step tables.")
    elif v == "FAIL" and _failed_judges(res):
        lines = [f"{j.src}: measured {fmt(j.measured)}, limit {j.limit or '-'}" for j in _failed_judges(res)]
        nature = "The charger did not meet " + ("this check" if len(lines) == 1 else f"{len(lines)} checks") + ": " \
            + "; ".join(lines)
        cause = ("The charger's behaviour differs from the requirement (firmware or hardware fault), or the "
                 "limit / charger value used does not match this variant.")
        fix = ("Compare the measured value with the specification. If the charger is wrong, raise it with "
               "firmware/hardware with this report; if the limit is wrong, correct it on the Limits tab.")
    elif v == "FAIL":
        nature = reason
        cause, fix = ruled or ("The charger did not do what the step asked within the time allowed.",
                               "Check the step log and the UART log around the failed step to see what the "
                               "charger did instead; report it to firmware if it is wrong.")
    elif v == "NOT RUN":
        nature = f"The test could not start: {reason}"
        cause, fix = ruled or ("A setting or instrument the test needs is missing.",
                               "Complete the setting named above on the Configure page and run the test again.")
    else:                                                   # ERROR
        nature = reason
        cause, fix = ruled or ("EVAC could not complete the test: an instrument or link failed, or an unexpected "
                               "software error (see the error trace).",
                               "Check the instruments named above and run the test again; if it repeats, send "
                               "this report and logs/evac.log to the EVAC maintainer.")
    out = {"nature": nature, "cause": cause, "fix": fix}
    out.update({k: val for k, val in given.items() if val})   # what the code that raised it knew wins
    return out


def fill(res: Any) -> None:
    """Set res.diagnosis (kept as given where the raiser already filled it)."""
    d = diagnose(res)
    res.diagnosis = d or {}
