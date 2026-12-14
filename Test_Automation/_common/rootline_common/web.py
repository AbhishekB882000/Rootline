"""Shared guard and error shape for the tools' Flask apps (EVAC, RMS, OCPP CSMS, DLB).

``local_only``: the API drives real chargers, so it answers only pages served from this PC:
Host must be 127.0.0.1/localhost (DNS rebinding), any Origin must match (other websites), and a
POST must be JSON (plain HTML form posts skip CORS) [A2-003/B5-004].
``error_response``: unexpected errors are logged with an incident id; the browser never gets a
traceback [B5-005]."""
from __future__ import annotations

import logging
import uuid
from typing import Any
from urllib.parse import urlsplit

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})


def local_only(app: Any, *, require_json_post: bool = True, exempt_paths: tuple[str, ...] = ()) -> None:
    from flask import jsonify, request

    @app.before_request
    def _local_only() -> Any:
        if urlsplit(f"//{request.host}").hostname not in LOCAL_HOSTS:
            return jsonify(ok=False, error="Forbidden"), 403
        origin = request.headers.get("Origin")
        if origin and urlsplit(origin).netloc != request.host:
            return jsonify(ok=False, error="Forbidden"), 403
        exempt = bool(exempt_paths) and request.path.startswith(exempt_paths)
        if require_json_post and request.method == "POST" and not request.is_json and not exempt:
            return jsonify(ok=False, error="Expected application/json"), 415
        return None


def error_response(exc: BaseException, log: logging.Logger) -> tuple[Any, int]:
    from flask import jsonify, request
    incident = uuid.uuid4().hex[:8]
    log.error("request %s failed (incident %s)", getattr(request, "path", "?"), incident,
              exc_info=(type(exc), exc, exc.__traceback__))
    return jsonify(ok=False, error="Unexpected error", incident=incident,
                   fix=f"Send the tool's log (incident {incident}) to the Rootline owner."), 500
