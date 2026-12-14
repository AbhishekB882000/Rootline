"""Mock-CSMS steps for the OCPP group: start / restart / script / send / send_raw / expect /
collect / capture / change_config / go_offline / go_online / drop_socket / wait_reconnect /
record_boot_times / expect_rejected_auth / expect_tls_fail."""
from __future__ import annotations

import datetime as dt
import itertools
import logging
from typing import Any

from ..core.errors import LinkError, MissingConfig, NotMeasured, StepFailed
from ..core.registry import step
from ..expr import Arg, Symbol
from ..ocpp.csms import CALL, CALLERROR, CALLRESULT
from ..util import as_number

log = logging.getLogger(__name__)
_profile_ids = itertools.count(100)

TERMINAL = {"FirmwareStatusNotification": {"Installed", "InstallationFailed", "DownloadFailed"},
            "DiagnosticsStatusNotification": {"Uploaded", "UploadFailed"}}


def server(ctx: Any) -> Any:
    srv = ctx.drv("csms").server
    if srv is None:
        raise LinkError("the mock CSMS is not running")
    return srv


def _since(ctx: Any, action: str) -> int:
    return max(ctx.meta.get("csms_mark", 0), ctx.meta.setdefault("csms_consumed", {}).get(action, 0))


def _iso_in(ctx: Any, seconds: float) -> str:
    return dt.datetime.fromtimestamp(ctx.clock.wall() + seconds, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _expected(ctx: Any, action: str, ok: bool, payload: Any = None, detail: str = "") -> None:
    ctx.vars.setdefault("_expected", []).append({"action": action, "ok": ok, "payload": payload,
                                                 "loop": dict(ctx.bind), "detail": detail})


def _wait_connected(ctx: Any, timeout: float) -> bool:
    srv = server(ctx)
    return ctx.wait_until(lambda: srv.connected, timeout, 0.5)


# ----------------------------------------------------------------------------- server control
@step("csms.start")
def csms_start(ctx: Any, scheme: Arg | None = None, profile: Arg | None = None, password: Arg | None = None,
               cert: Arg | None = None) -> None:
    """csms.start(ws|wss, profile=0|1|2, password=..., cert=test_ca): (re)start the mock CSMS."""
    srv = server(ctx)
    pw = "" if password is None else (password.text if password.string is not None else str(password.value(ctx)))
    prof = int(as_number(profile.value(ctx))) if profile is not None else 0
    url = srv.start(scheme.text if scheme else "ws", prof, pw, cert.text if cert else "test_ca")
    ctx.vars["_csms_profile"] = prof
    ctx.log(f"mock CSMS listening: {url}")
    # every test that starts the mock CSMS needs the charger pointed at it, whatever ran before (a run
    # set-up that failed, a charger booting at the start, ws <-> wss): done once per URL in the run
    if ctx.run.ocpp_pointed_url != url and ctx.has("ble"):
        from .ble_steps import point_ocpp
        try:
            point_ocpp(ctx, url)
        except Exception as exc:
            ctx.note(f"could not point the charger at the mock CSMS ({exc})")


@step("csms.restart")
def csms_restart(ctx: Any, scheme: Arg | None = None, cert: Arg | None = None, profile: Arg | None = None) -> None:
    srv = server(ctx)
    ctx.vars["_restart_t"] = ctx.now()
    ctx.vars["_restart_seq"] = srv.last_seq()
    srv.restart(scheme.text if scheme else None, int(as_number(profile.value(ctx))) if profile else None, None,
                cert.text if cert else None)


@step("csms.script")
def csms_script(ctx: Any, action: Arg, responses: Arg) -> None:
    """csms.script(Action, reply | [reply, reply, ...]): what the CSMS answers the charger."""
    value = responses.value(ctx)
    if isinstance(value, list):
        value = [str(v) if isinstance(v, Symbol) else v for v in value]
    elif isinstance(value, Symbol):
        value = str(value)
    server(ctx).script(action.text, value)
    ctx.vars.setdefault("_scripts", {})[action.text] = value


@step("csms.go_offline")
def csms_go_offline(ctx: Any, seconds: Arg | None = None) -> None:
    """csms.go_offline(s): refuse the charger; with s, stay offline that long (checking charging)."""
    srv = server(ctx)
    srv.go_offline(None)
    ctx.vars["_offline_t"] = ctx.now()
    ctx.vars["_offline_seq"] = srv.last_seq()
    if seconds is None:
        return
    s = float(as_number(seconds.value(ctx)))
    t = ctx.run.session
    samples: list[bool] = []
    end = ctx.now() + s
    while ctx.now() < end:
        samples.append(bool(t.charging(ctx)) if t else False)
        ctx.sleep(min(10.0, max(0.0, end - ctx.now())))
    ctx.vars["charging_continued_offline"] = bool(samples) and all(samples)


@step("csms.go_online")
def csms_go_online(ctx: Any) -> None:
    srv = server(ctx)
    srv.go_online()
    ctx.vars["_online_seq"] = srv.last_seq()
    ctx.vars["_online_t"] = ctx.now()


@step("csms.drop_socket")
def csms_drop_socket(ctx: Any) -> None:
    """Close the charger's WebSocket abruptly (it should reconnect)."""
    srv = server(ctx)
    if not srv.connected:
        _wait_connected(ctx, 120)
    ctx.vars["_drop_t"] = ctx.now()
    srv.drop_socket()


@step("csms.wait_reconnect")
def csms_wait_reconnect(ctx: Any, var: Arg, timeout: Arg) -> None:
    """csms.wait_reconnect(var, s): seconds until the charger is back (after a drop or an outage)."""
    srv = server(ctx)
    t0 = ctx.vars.get("_drop_t", ctx.now())
    t = srv.wait_connected(float(as_number(timeout.value(ctx))), after=t0 + 1e-6, stop=ctx.cancel)
    if t is None:
        ctx.set(var, None)
        ctx.vars.setdefault("_reconnects", []).append(False)
        raise StepFailed("the charger did not reconnect")
    ctx.vars.setdefault("_reconnects", []).append(True)
    ctx.set(var, round(t - t0, 3))
    ctx.vars.pop("_drop_t", None)
    if ctx.world is not None:
        ctx.world.update()
        ctx.vars.setdefault("_iface_order", []).append(ctx.world.active_interface())
    elif ctx.has("uart"):
        # Firmware D-31: 'NetworkArbiter: active bearer <old> -> <new>' (eth0, wifi0, ppp0(gsm))
        p = ctx.drv("uart").parser
        rx = p.patterns.get("net_bearer")
        hit = p.search(rx, ctx.meta.get("test_mark", 0), last=True) if rx is not None else None
        if hit is not None:
            name = hit[0].group(2)
            ctx.vars.setdefault("_iface_order", []).append(
                {"eth0": "ethernet", "wifi0": "wifi", "ppp0(gsm)": "lte", "ppp0": "lte"}.get(name, name))


# ----------------------------------------------------------------------------- expectations
@step("csms.expect")
def csms_expect(ctx: Any, action: Arg, *rest: Arg) -> None:
    """csms.expect(Action, [timeout | status]): wait for the next message of that kind."""
    srv = server(ctx)
    name = str(action.value(ctx)) if action.ident in ctx.bind else action.text
    timeout = float(ctx.param("ocpp_expect_s", 120))
    want_status = None
    for r in rest:
        v = r.value(ctx)
        try:
            timeout = float(as_number(v))
        except TypeError:
            want_status = str(v)
    since = _since(ctx, name)

    def match(m: dict[str, Any]) -> bool:
        if m["dir"] != "in" or m["type"] != CALL or m.get("action") != name:
            return False
        return want_status is None or (m.get("payload") or {}).get("status") == want_status
    msg = srv.wait(match, timeout, since=since, stop=ctx.cancel)
    if msg is None:
        _expected(ctx, name, False, detail=f"not received within {timeout:g} s")
        raise StepFailed(f"{name}{' ' + want_status if want_status else ''} not received within {timeout:g} s")
    ctx.meta["csms_consumed"][name] = msg["seq"]
    payload = msg.get("payload") or {}
    _expected(ctx, name, True, payload)
    if name == "BootNotification":
        ctx.vars["boot"] = payload
    elif name == "StopTransaction":
        ctx.vars["stop"] = payload
    elif name == "StatusNotification":
        ctx.vars["status_seen"] = payload.get("status")


@step("csms.expect_rejected_auth")
def csms_expect_rejected_auth(ctx: Any) -> None:
    """After a wrong password is set: the CSMS must refuse the charger's next connection."""
    srv = server(ctx)
    before = len(srv.auth_failures)
    t = float(ctx.param("ocpp_expect_s", 120))
    ok = ctx.wait_until(lambda: len(srv.auth_failures) > before, t, 0.5)
    ctx.vars["refused_with_wrong_pw"] = bool(ok and not srv.connected)
    boots = [e for e in ctx.vars.get("_expected", []) if e["action"] == "BootNotification" and e["ok"]]
    ctx.vars["connected_with_correct_pw"] = bool(boots)


@step("csms.expect_tls_fail")
def csms_expect_tls_fail(ctx: Any) -> None:
    """After the server certificate changed to an untrusted CA: no connection may succeed."""
    srv = server(ctx)
    t0 = ctx.vars.get("_restart_t", ctx.now())
    ctx.sleep(float(ctx.param("tls_refuse_window_s", 60)))
    connected = any(t >= t0 for t in srv.connects)
    ctx.vars["refused_untrusted"] = not connected
    boots = [e for e in ctx.vars.get("_expected", []) if e["action"] == "BootNotification" and e["ok"]]
    ctx.vars["connected_trusted"] = bool(boots)


@step("csms.record_boot_times")
def csms_record_boot_times(ctx: Any) -> None:
    """Make the charger reconnect and record when each BootNotification arrives until one is Accepted."""
    srv = server(ctx)
    if not srv.connected:
        _wait_connected(ctx, 120)
    seq = srv.last_seq()
    srv.drop_socket()
    times: list[float] = []
    statuses: list[str] = []
    end = ctx.now() + float(ctx.param("boot_sequence_wait_s", 240))
    while ctx.now() < end:
        m = srv.wait(lambda x: x["dir"] == "out" and x["type"] == CALLRESULT and x.get("action") == "BootNotification",
                     max(0.0, end - ctx.now()), since=seq, stop=ctx.cancel)
        if m is None:
            break
        seq = m["seq"]
        inbound = [x for x in srv.messages if x["uid"] == m["uid"] and x["dir"] == "in"]
        times.append(inbound[0]["t"] if inbound else m["t"])
        statuses.append((m.get("payload") or {}).get("status"))
        if statuses[-1] == "Accepted":
            break
    ctx.vars["_boot_times"] = times
    ctx.vars["_boot_statuses"] = statuses


@step("csms.collect")
def csms_collect(ctx: Any, actions: Arg, limit: Arg | None = None) -> None:
    """csms.collect(Action | [Actions], n | seconds): gather messages. A small number with one
    action is a count (collect(Heartbeat, 5)); otherwise it is seconds. With no limit, the
    messages are gathered from now until the judges run."""
    srv = server(ctx)
    names = [a.text for a in actions.items()] if actions.is_list else [actions.text]
    since = srv.last_seq()
    store = ctx.vars.setdefault("_collect", {})
    if limit is None:
        for n in names:
            store.setdefault(n, []).append({"since": since, "deferred": True,
                                            "start_status": _last_status(srv, since)})
        return
    n_or_s = float(as_number(limit.value(ctx)))
    count_mode = len(names) == 1 and n_or_s <= 20
    end = ctx.now() + (n_or_s * float(ctx.param("ocpp_interval_cap_s", 3600)) if count_mode else n_or_s)
    got: list[dict[str, Any]] = []
    terminal = set().union(*(TERMINAL.get(n, set()) for n in names))
    seq = since
    while ctx.now() < end:
        m = srv.wait(lambda x: x["dir"] == "in" and x["type"] == CALL and x.get("action") in names,
                     max(0.0, end - ctx.now()), since=seq, stop=ctx.cancel)
        if m is None:
            break
        seq = m["seq"]
        got.append(m)
        if count_mode and len(got) >= int(n_or_s):
            break
        if (m.get("payload") or {}).get("status") in terminal:
            break
    for n in names:
        store.setdefault(n, []).append({"since": since, "deferred": False, "messages": [m for m in got if m["action"] == n]})
    if any(n in TERMINAL for n in names):
        ctx.vars["status"] = [(m.get("payload") or {}).get("status") for m in got]


def _last_status(srv: Any, before: int) -> str | None:
    for m in reversed(srv.messages):
        if m["seq"] <= before and m["dir"] == "in" and m.get("action") == "StatusNotification" \
                and (m.get("payload") or {}).get("connectorId") == 1:
            return (m.get("payload") or {}).get("status")
    return None


def collected(ctx: Any, action: str, index: int = -1) -> list[dict[str, Any]]:
    """Messages of one collect() call (deferred ones up to now)."""
    entries = (ctx.vars.get("_collect") or {}).get(action) or []
    if not entries:
        raise NotMeasured(f"{action} was not collected")
    e = entries[index]
    if e.get("deferred"):
        srv = server(ctx)
        return srv.calls(action, since=e["since"])
    return e.get("messages", [])


@step("csms.capture")
def csms_capture(ctx: Any, actions: Arg) -> None:
    """csms.capture([StartTransaction, StopTransaction]): the latest of each since the test began."""
    srv = server(ctx)
    since = ctx.meta.get("csms_mark", 0)
    for a in actions.items():
        name = a.text
        calls = srv.calls(name, since=since)
        if not calls:
            raise NotMeasured(f"no {name} since the test began")
        msg = calls[-1]
        payload = dict(msg.get("payload") or {})
        if name == "StartTransaction":
            reply = next((x for x in srv.messages if x["uid"] == msg["uid"] and x["dir"] == "out"), None)
            if reply is not None:
                payload["transactionId"] = (reply.get("payload") or {}).get("transactionId")
            ctx.vars["start"] = payload
        elif name == "StopTransaction":
            ctx.vars["stop"] = payload
        else:
            ctx.vars[name] = payload


@step("csms.change_config")
def csms_change_config(ctx: Any, key: Arg, value: Arg) -> None:
    """csms.change_config(Key, value): ChangeConfiguration; the status is kept per key."""
    v = value.value(ctx)
    text = ",".join(str(x) for x in v) if isinstance(v, list) else str(v)
    _remember_undo(ctx, "ChangeConfiguration", {"key": key.text, "value": text})
    res = server(ctx).send("ChangeConfiguration", {"key": key.text, "value": text})
    ctx.vars.setdefault("_cfg_status", {})[key.text] = res.get("status")
    if res.get("status") not in ("Accepted", "RebootRequired"):
        raise StepFailed(f"ChangeConfiguration {key.text}={text}: {res.get('status') or res}")


@step("csms.send_raw")
def csms_send_raw(ctx: Any, frames: Arg) -> None:
    """csms.send_raw(fuzz_frames): send malformed frames; the reply to each is kept."""
    srv = server(ctx)
    if not srv.connected:
        _wait_connected(ctx, 60)
    out = []
    for f in frames.value(ctx):
        try:
            reply = srv.send_raw(str(f), float(ctx.param("ocpp_raw_reply_s", 10)))
        except LinkError as exc:
            reply = None
            ctx.note(f"send_raw: {exc}")
            _wait_connected(ctx, 60)
        out.append({"frame": str(f), "reply_type": reply.get("type") if reply else None,
                    "reply": reply.get("raw") if reply else None})
    ctx.vars["_raw"] = out


# ----------------------------------------------------------------------------- CSMS -> charger calls
def _schedule_steps(ctx: Any) -> list[dict[str, Any]]:
    configured = ctx.run.cfg.get("smart_schedule")
    if isinstance(configured, list) and configured:
        return [{"startPeriod": int(p["startPeriod"]), "limit": float(p["limit"])} for p in configured]
    return [{"startPeriod": 0, "limit": 16.0}, {"startPeriod": 60, "limit": 8.0}, {"startPeriod": 120, "limit": 12.0}]


def _profile(purpose: str, periods: list[dict[str, Any]], tx: int | None = None) -> dict[str, Any]:
    prof = {"chargingProfileId": next(_profile_ids), "stackLevel": 0, "chargingProfilePurpose": purpose,
            "chargingProfileKind": "Relative" if purpose == "TxProfile" else "Absolute",
            "chargingSchedule": {"chargingRateUnit": "A", "chargingSchedulePeriod": periods}}
    if purpose != "TxProfile":
        prof["chargingProfileKind"] = "Relative"
    if tx is not None and purpose == "TxProfile":
        prof["transactionId"] = tx
    return prof


def current_tx(ctx: Any) -> int | None:
    srv = server(ctx)
    for tx in sorted(srv.transactions, reverse=True):
        if "stop" not in srv.transactions[tx]:
            return tx
    return None


def _num_or_text(ctx: Any, a: Arg) -> Any:
    v = a.value(ctx)
    return str(v) if isinstance(v, Symbol) else v


def build_payload(ctx: Any, action: str, args: list[Arg], kw: dict[str, Arg]) -> dict[str, Any]:
    vals = [_num_or_text(ctx, a) for a in args]
    kv = {k: _num_or_text(ctx, a) for k, a in kw.items()}
    if action == "RemoteStartTransaction":
        p: dict[str, Any] = {"idTag": str(kv.get("idTag") or ctx.cfg("id_tag", "EVACTEST")), "connectorId": 1}
        if "chargingProfile" in kv:
            lim = 10.0 if str(kv["chargingProfile"]) == "profile_10a" else float(as_number(kv["chargingProfile"]))
            p["chargingProfile"] = _profile("TxProfile", [{"startPeriod": 0, "limit": lim}])
        return p
    if action == "RemoteStopTransaction":
        tx = kv.get("transactionId")
        if tx in (None, "current"):
            tx = current_tx(ctx)
        if tx is None:
            raise StepFailed("no transaction is active")
        return {"transactionId": int(tx)}
    if action == "Reset":
        return {"type": str(kv.get("type") or (vals[0] if vals else "Soft"))}
    if action == "ChangeAvailability":
        return {"connectorId": int(kv.get("connectorId", 1)), "type": str(vals[0] if vals else kv.get("type", "Operative"))}
    if action == "GetConfiguration":
        return {"key": [str(v) for v in vals]} if vals else {}
    if action == "ChangeConfiguration":
        return {"key": str(vals[0]), "value": str(vals[1])}
    if action == "UnlockConnector":
        return {"connectorId": int(vals[0]) if vals else 1}
    if action == "TriggerMessage":
        msg = str(vals[0])
        p = {"requestedMessage": msg}
        if msg in ("StatusNotification", "MeterValues"):
            p["connectorId"] = 1
        return p
    if action == "DataTransfer":
        vendor = kv.get("vendorId", vals[0] if vals else "")
        vendor = "UnknownVendor.evac" if str(vendor) == "unknown" else str(vendor)
        # Firmware D-29: the status depends on messageId (CC_CONFIG = an 8-byte command as 16 hex chars)
        return {"vendorId": vendor, "messageId": str(kv.get("messageId") or "EVACTest"),
                "data": str(kv.get("data") or "ping")}
    if action == "SendLocalList":
        kind = str(vals[0]) if vals else "Full"
        version = int(kv.get("v", 1))
        tags = [str(ctx.cfg("id_tag", "EVACTEST"))]
        if kind == "Full":
            uid = ctx.run.cfg.get("rfid_valid_uid")
            if uid:
                tags.append(str(uid))
        else:
            tags = [str(ctx.run.cfg.get("local_list_extra_tag") or "EVACLOCAL2")]
        return {"listVersion": version, "updateType": kind,
                "localAuthorizationList": [{"idTag": t, "idTagInfo": {"status": "Accepted"}} for t in tags]}
    if action == "GetLocalListVersion":
        return {}
    if action == "ReserveNow":
        tag = str(kv.get("idTag", "A"))
        expiry = float(as_number(kv.get("expiry", 120)))
        ctx.vars["_reservation"] = {"idTag": tag, "expiry_t": ctx.now() + expiry, "id": 1}
        return {"connectorId": 1, "expiryDate": _iso_in(ctx, expiry), "idTag": tag, "reservationId": 1}
    if action == "CancelReservation":
        return {"reservationId": int((ctx.vars.get("_reservation") or {}).get("id", 1))}
    if action == "SetChargingProfile":
        purpose = str(vals[0]) if vals else "TxDefaultProfile"
        if len(vals) > 1 and str(vals[1]) == "schedule_steps":
            periods = _schedule_steps(ctx)
        else:
            lim = float(as_number(vals[1])) if len(vals) > 1 else float(ctx.run.flags.get("i_max_a", 32))
            periods = [{"startPeriod": 0, "limit": lim}]
        tx = current_tx(ctx) if purpose == "TxProfile" else None
        prof = _profile(purpose, periods, tx)
        ctx.vars.setdefault("_profiles", []).append({"purpose": purpose, "periods": periods, "t": ctx.now()})
        return {"connectorId": 0 if purpose == "ChargePointMaxProfile" else 1, "csChargingProfiles": prof}
    if action == "GetCompositeSchedule":
        return {"connectorId": 1, "duration": int(as_number(vals[0])) if vals else 3600, "chargingRateUnit": "A"}
    if action == "ClearChargingProfile":
        return {}
    if action == "UpdateFirmware":
        return {"location": str(kv.get("url") or (vals[0] if vals else "")), "retrieveDate": _iso_in(ctx, 0),
                "retries": 1}
    if action == "GetDiagnostics":
        return {"location": str(kv.get("location") or (vals[0] if vals else ""))}
    if kv:
        return dict(kv)
    raise MissingConfig(f"no payload builder for {action}")


@step("csms.send")
def csms_send(ctx: Any, action: Arg, *args: Arg, **kw: Arg) -> None:
    """csms.send(Action, ...): a CSMS -> charger call; the reply is kept for the judges."""
    srv = server(ctx)
    name = action.text
    if not srv.connected:
        _wait_connected(ctx, float(ctx.param("ocpp_expect_s", 120)))
    if name == "CancelReservation" and (ctx.vars.get("_start_by") or {}).get("A"):
        # the reservation was used by the start with idTag A: make a fresh one to cancel
        from .session_steps import stop_session, tracker
        if tracker(ctx).charging(ctx) or tracker(ctx).authorized(ctx):
            stop_session(ctx, None)
        ctx.drv("ev").set_state("A")
        ctx.sleep(2)
        srv.send("ReserveNow", {"connectorId": 1, "expiryDate": _iso_in(ctx, 300), "idTag": "A", "reservationId": 3})
        ctx.vars["_reservation"] = {"idTag": "A", "id": 3}
    payload = build_payload(ctx, name, list(args), dict(kw))
    _remember_undo(ctx, name, payload)
    res = srv.send(name, payload, float(ctx.param("ocpp_reply_s", 30)))
    replies = ctx.vars.setdefault("_replies", [])
    replies.append({"action": name, "payload": payload, "reply": res, "loop": dict(ctx.bind), "t": ctx.now()})
    status = res.get("status") if isinstance(res, dict) else None
    ctx.vars["status"] = status
    if name == "DataTransfer":
        ctx.vars["status_unknown" if payload["vendorId"].startswith("UnknownVendor") else "status_known"] = status
    elif name == "GetLocalListVersion":
        ctx.vars["version"] = res.get("listVersion")
    elif name == "GetCompositeSchedule":
        ctx.vars["_composite"] = res
    elif name == "CancelReservation":
        ctx.vars["cancel_status"] = status
    elif name == "ChangeAvailability":
        ctx.vars["availability_status"] = status
        _expected(ctx, f"ChangeAvailability {payload['type']}", status in ("Accepted", "Scheduled"), res)
    elif name == "GetConfiguration":
        ctx.vars.setdefault("_getconf", []).append(res)
    elif name == "ChangeConfiguration":
        ctx.vars.setdefault("_cfg_status", {})[payload["key"]] = status
    elif name == "ClearChargingProfile":
        ctx.vars["_cleared_t"] = ctx.now()
    elif name == "ReserveNow":
        ctx.vars["reserve_status"] = status
    elif name == "UpdateFirmware":
        if ctx.has("uart"):
            ctx.uart_mark = ctx.drv("uart").parser.mark
        ctx.run.expect_outage(900)
    elif name == "Reset":
        ctx.run.expect_outage(float(ctx.param("boot_wait_s", 60)) + 60)
    if isinstance(res, dict) and res.get("_callerror"):
        ctx.note(f"{name}: CallError {res.get('_callerror')} {res.get('description', '')}")


def _remember_undo(ctx: Any, action: str, payload: dict[str, Any]) -> None:
    """Calls that change the charger's OCPP state get a compensating call, run by the runner's
    cleanup, so one test can't leave the charger Inoperative, reserved or reconfigured."""
    undo = ctx.run.__dict__.setdefault("csms_undo", [])
    if action == "ChangeAvailability" and payload.get("type") == "Inoperative":
        undo.append(("ChangeAvailability", {"connectorId": payload.get("connectorId", 1), "type": "Operative"}))
    elif action == "ReserveNow":
        undo.append(("CancelReservation", {"reservationId": payload.get("reservationId", 1)}))
    elif action == "SetChargingProfile":
        undo.append(("ClearChargingProfile", {}))
    elif action == "ChangeConfiguration":
        key = payload.get("key")
        if key and not any(a == "ChangeConfiguration" and p.get("key") == key for a, p in undo):
            try:
                res = server(ctx).send("GetConfiguration", {"key": [key]}, float(ctx.param("ocpp_reply_s", 30)))
                for row in res.get("configurationKey") or []:
                    if row.get("key") == key and not row.get("readonly"):
                        undo.append(("ChangeConfiguration", {"key": key, "value": str(row.get("value", ""))}))
            except Exception as exc:
                ctx.note(f"could not read {key} before changing it: {exc}")


def undo_all(run: Any, srv: Any, timeout_s: float) -> list[str]:
    notes = []
    undo = run.__dict__.get("csms_undo") or []
    while undo:
        action, payload = undo.pop()
        try:
            srv.send(action, payload, timeout_s)
        except Exception as exc:
            notes.append(f"CSMS cleanup {action}: {exc}")
    return notes


def remote_start(ctx: Any, id_tag: str) -> None:
    srv = server(ctx)
    if not srv.connected:
        _wait_connected(ctx, float(ctx.param("ocpp_expect_s", 120)))
    res = srv.send("RemoteStartTransaction", {"idTag": id_tag, "connectorId": 1}, float(ctx.param("ocpp_reply_s", 30)))
    if res.get("status") != "Accepted":
        raise StepFailed(f"RemoteStartTransaction {id_tag}: {res.get('status') or res}")


def remote_stop(ctx: Any) -> None:
    """RemoteStopTransaction for the session now running: waits for its StartTransaction first
    (the charger may still be sending it), so an older transaction id is never used."""
    srv = server(ctx)
    t = ctx.run.session
    since = (t.current or {}).get("start", ctx.started) if t is not None else ctx.started
    since -= 5.0
    holder: dict[str, Any] = {}

    def started() -> bool:
        open_tx = [tx for tx, rec in srv.transactions.items() if "stop" not in rec and rec.get("t", -1e18) >= since]
        if open_tx:
            holder["tx"] = max(open_tx)
            return True
        return False
    if not ctx.wait_until(started, float(ctx.param("ocpp_expect_s", 120)), 0.5):
        raise StepFailed("remote stop: the charger never sent StartTransaction for this session")
    res = srv.send("RemoteStopTransaction", {"transactionId": holder["tx"]}, float(ctx.param("ocpp_reply_s", 30)))
    if res.get("status") != "Accepted":
        raise StepFailed(f"RemoteStopTransaction {holder['tx']}: {res.get('status') or res}")
