"""Records every WebSocket frame and points out what a tester should look at."""

from __future__ import annotations

import json
import time

MAX_MESSAGE_ID = 36  # OCPP-J limit
MAX_PENDING = 1000


class TracedConnection:
    """Wraps a WebSocket for a ChargePoint, passing frames through unchanged."""

    def __init__(self, connection, station_id: str, store):
        self._connection = connection
        self._station_id = station_id
        self._store = store
        # Requests waiting for an answer, per direction: id -> (action, time sent).
        self._pending: dict[str, dict] = {"rx": {}, "tx": {}}

    async def recv(self):
        raw = await self._connection.recv()
        self._record("rx", raw)
        return raw

    async def send(self, raw):
        # On a closing connection this raises, so nothing is logged as sent that wasn't.
        ensure_open = getattr(self._connection, "ensure_open", None)
        if ensure_open is not None:
            await ensure_open()
        self._record("tx", raw)
        await self._connection.send(raw)

    async def close(self, code: int, reason: str) -> None:
        await self._connection.close(code, reason)

    def _record(self, direction: str, raw) -> None:
        self._store.add_frame(self._station_id, self._classify(direction, raw))

    def _classify(self, direction: str, raw) -> dict:
        problem = None
        if isinstance(raw, bytes):
            problem = "Sent as a binary WebSocket frame. OCPP-J uses text frames"
            raw = raw.decode("utf-8", errors="replace")
        frame = {
            "dir": direction,
            "type": "INVALID",
            "action": "",
            "id": "",
            "raw": raw,
            "summary": "",
            "latency_ms": None,
            "problem": problem,
        }
        try:
            message = json.loads(raw)
        except ValueError:
            message = None
        if (
            not isinstance(message, list)
            or len(message) < 3
            or not isinstance(message[1], str)
        ):
            frame["problem"] = "Not a valid OCPP-J message"
            return frame

        frame["id"] = message[1]
        if message[0] == 2 and len(message) == 4:
            self._classify_call(direction, frame, message)
        elif message[0] == 3 and len(message) == 3:
            self._classify_result(direction, frame, message)
        elif message[0] == 4 and len(message) == 5:
            self._classify_error(direction, frame, message)
        else:
            frame["problem"] = "Not a valid OCPP-J message"
        return frame

    def _classify_call(self, direction, frame, message) -> None:
        frame.update(type="CALL", action=str(message[2]))
        pending = self._pending[direction]
        if len(pending) >= MAX_PENDING:
            pending.pop(next(iter(pending)))
        pending[frame["id"]] = (frame["action"], time.monotonic())
        if direction == "rx" and len(frame["id"]) > MAX_MESSAGE_ID:
            frame["problem"] = f"Message ID is longer than {MAX_MESSAGE_ID} characters"

    def _answered(self, direction, frame) -> bool:
        """Fill in the action and timing from the request this frame answers."""
        request_direction = "rx" if direction == "tx" else "tx"
        request = self._pending[request_direction].pop(frame["id"], None)
        if request is None:
            return False
        frame["action"] = request[0]
        frame["latency_ms"] = round((time.monotonic() - request[1]) * 1000)
        return True

    def _classify_result(self, direction, frame, message) -> None:
        frame["type"] = "RESULT"
        if not self._answered(direction, frame):
            frame["problem"] = "Answers a request that was never sent"
        if isinstance(message[2], dict) and isinstance(message[2].get("status"), str):
            frame["summary"] = message[2]["status"]

    def _classify_error(self, direction, frame, message) -> None:
        frame["type"] = "ERROR"
        known = self._answered(direction, frame)
        description = f"{message[2]}: {message[3]}".rstrip(": ")
        details = message[4] if isinstance(message[4], dict) else {}
        cause = details.get("cause")
        frame["summary"] = f"{description} ({cause})" if cause else description
        if direction == "tx":
            frame["problem"] = f"CSMS refused this message. {frame['summary']}"
        elif not known:
            frame["problem"] = "Answers a request that was never sent"
