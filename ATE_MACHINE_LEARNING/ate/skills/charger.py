"""Skills that talk to the charger: BLE, CMS (OCPP), RMS (MQTT) and RFID.

Commands that change something (start, stop, reset, set mode) are sent once.
If the reply is lost they are NOT sent again: the real state cannot be read
safely at this layer, so the brain checks the outcome (current, boot line,
mode after reboot) and decides (spec section 6, rule 5).
"""

from __future__ import annotations

from typing import Any

from ..connections import LinkError
from .base import Observation, Sent, Skill, SkillUnavailable, Watch


BLE_HEADER = b"\x10\xac"


def ble_frames(data: bytes) -> list[bytes]:
    """Split a reply into 10AC frames: several notifies may arrive in one read.

    Same rule as Bluetooth/ble_ate/ble_app/decode.py frames_of."""
    if data[:2] != BLE_HEADER:
        return [data] if data else []
    out, i = [], 0
    while i < len(data):
        nxt = data.find(BLE_HEADER, i + 8)
        if nxt < 0 or len(data) - i <= 8:
            out.append(data[i:])
            break
        out.append(data[i:nxt])
        i = nxt
    return out


def ascii_of_reply(reply_hex: str) -> str | None:
    """Hex reply -> ASCII text: each frame's bytes after its 4-byte header, joined,
    printable characters only (Bluetooth decode.py join_ascii, md section 8).
    None when the reply is not hex or holds no printable text."""
    try:
        data = bytes.fromhex(reply_hex)
    except ValueError:
        return None
    frames = ble_frames(data)
    body = b"".join(f[4:] for f in frames) if data[:2] == BLE_HEADER else data
    text = "".join(chr(b) for b in body if 0x20 <= b <= 0x7E).strip()
    return text or None


class BleSkills(Skill):
    link_name = "ble"

    def __init__(self, bench: Any, cfg: dict[str, Any]) -> None:
        super().__init__(bench, cfg)
        self.ble = cfg["ble"]
        self.items = self.ble["items"]

    # ---- identification (spec section 4) -------------------------------------------
    def read_sw_version(self) -> Observation:
        return self._read_item("sw_version")

    def read_mac(self) -> Observation:
        return self._read_item("mac")

    def read_gun_state(self) -> Observation:
        return self._read_item("gun_state")

    def read_part_number(self) -> Observation:
        frame = self.ble["part_number_get"]
        reply = self.link.read("part number", lambda: self.device.exchange(frame))
        text = ascii_of_reply(str(reply))
        if not text:
            note = f"part number not readable as ASCII: raw reply {reply!r}"
            return self.observe("part number", None, note)
        return self.observe("part number", text, note=f"raw reply {reply}")

    # ---- mode (spec section 5.1) ----------------------------------------------------
    def read_mode(self) -> Observation:
        """0 = plug and charge, 1 = start/stop, None = mode unknown (never guessed)."""
        frame = self.ble["read_mode"]
        reply = str(self.link.read("read mode", lambda: self.device.exchange(frame)))
        mode = self.ble["mode_replies"].get(reply.lower())
        note = "" if mode is not None else f"mode unknown: reply {reply!r}"
        return self.observe("mode", mode, note)

    def wait_mode_reply(
        self, since_t: float, limit_s: float, poll_s: float = 0.2
    ) -> Watch:
        """After a reboot: repeat until a valid reply to the read-mode frame.

        BLE is down while the charger boots, so a failed attempt here is expected
        and recorded in the journal; it is not a lost link. Each attempt has its
        own time limit, so the wait is bounded."""

        def attempt() -> int | None:
            try:
                if not self.link.usable and not self.link.health_check().ok:
                    return None
                return self.read_mode().value
            except LinkError:
                return None

        return self.watch(
            "valid reply to read mode",
            attempt,
            lambda v: v is not None,
            since_t,
            limit_s,
            poll_s,
        )

    def set_mode(self, mode: int) -> Sent:
        """Takes effect only after a reboot. The reply is not judged (spec 11)."""
        frame = self.ble["set_mode"][str(mode)]
        reply = self.link.command(
            f"set mode {mode}", lambda: self.device.exchange(frame), confirm=None
        )
        return self.sent(
            "set_mode",
            "ble",
            None,
            reply,
            note="reply not judged; read the mode after a reboot",
        )

    # ---- start / stop / reset (spec section 5.2) ----------------------------
    def start(self) -> Sent:
        return self._action("start", "an acknowledged start does not prove charging")

    def stop(self) -> Sent:
        return self._action("stop")

    def reset(self) -> Sent:
        return self._action("reset", "an acknowledged reset does not prove a reboot")

    def _action(self, name: str, note: str = "") -> Sent:
        item = self.items[name]
        self.link.command(name, lambda: self.device.action(item), confirm=None)
        return self.sent(name, "ble", True, note=note)

    def _read_item(self, name: str) -> Observation:
        item = self.items[name]
        value = self.link.read(name, lambda: self.device.read_item(item))
        return self.observe(name, value)


class CmsSkills(Skill):
    """OCPP 1.6 through the CSMS, with the payloads EVAC csms_steps.py builds."""

    link_name = "cms"

    def start(self) -> Sent:
        cms = self.cfg["cms"]
        payload = {"idTag": cms["id_tag"], "connectorId": cms["connector_id"]}
        return self._send("start", "RemoteStartTransaction", payload)

    def stop(self) -> Sent:
        tx = self.link.read("active transaction", self.device.active_transaction)
        if tx is None:
            return self.sent(
                "stop",
                "cms",
                False,
                note="no active transaction: nothing to stop, not sent",
            )
        return self._send("stop", "RemoteStopTransaction", {"transactionId": int(tx)})

    def reset(self) -> Sent:
        return self._send("reset", "Reset", {"type": self.cfg["cms"]["reset_type"]})

    def _send(self, name: str, action: str, payload: dict[str, Any]) -> Sent:
        reply = self.link.command(
            name, lambda: self.device.send(action, payload), confirm=None
        )
        status = (reply or {}).get("status")
        return self.sent(
            name, "cms", status == "Accepted", reply, note=f"{action} {payload}"
        )


class RmsSkills(Skill):
    """RMS over MQTT: reset only. RMS has no start or stop message."""

    link_name = "rms"

    def reset(self) -> Sent:
        ctrl_type = int(self.cfg["rms"]["reset_ctrl_type"])
        reply = self.link.command(
            "reset", lambda: self.device.control(ctrl_type), confirm=None
        )
        result = (reply or {}).get("result")
        return self.sent(
            "reset", "rms", result == 0, reply, note=f"ctrl.req type {ctrl_type}"
        )


class RfidSkills(Skill):
    """Planned: needs the RFID card fixture and a script for the reader."""

    link_name = "rfid"

    def start(self) -> Sent:
        raise SkillUnavailable("rfid start: planned, waiting for the card fixture")
