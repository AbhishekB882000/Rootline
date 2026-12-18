"""TC_02 building blocks: cross-interface comparison (evac.sync), catalogue use(), the new BLE items,
the hotspot script's JSON, and the report section built from sync.json."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))

import helpers  # noqa: E402
from evac import catalogue, sync  # noqa: E402
from evac.drivers import real_net  # noqa: E402
from evac.report import sync_view  # noqa: E402

SMAP = sync.load_map()


class Normalise(unittest.TestCase):
    def test_status_maps_every_source_to_one_name(self) -> None:
        ble = sync.normalise("status", "ble", "CHARGING", SMAP)
        self.assertEqual(sync.normalise("status", "ocpp", "Charging", SMAP), ble)
        self.assertEqual(sync.normalise("status", "rms", 3, SMAP), ble)
        self.assertEqual(sync.normalise("status", "rms", "0", SMAP), sync.normalise("status", "ocpp", "Available", SMAP))

    def test_firmware_forms_agree(self) -> None:
        a = sync.normalise("fw", "ocpp", "B:FC41.bin_2023_M:35.32.9.76_EM1:1.0.3_EM2:1.0.3", SMAP)
        self.assertEqual(a, sync.normalise("fw", "rms", "V35.32.9.76", SMAP))
        self.assertEqual(a, sync.normalise("fw", "ble", "35.32.9.76", SMAP))


class Compare(unittest.TestCase):
    SPEC = {"key": "status", "label": "Connector status", "norm": "status", "expect": ["ble", "ocpp", "rms"]}

    def test_match(self) -> None:
        r = sync.compare(self.SPEC, {"ble": "AVAILABLE", "ocpp": "Available", "rms": 0}, SMAP)
        self.assertEqual(r["result"], sync.MATCH)

    def test_mismatch_names_both_sides(self) -> None:
        r = sync.compare(self.SPEC, {"ble": "CHARGING", "ocpp": "Preparing", "rms": 3}, SMAP)
        self.assertEqual(r["result"], sync.MISMATCH)
        self.assertIn("OCPP Preparing", r["detail"])

    def test_missing_and_no_link(self) -> None:
        r = sync.compare(self.SPEC, {"ble": "AVAILABLE", "ocpp": "Available", "rms": None}, SMAP)
        self.assertEqual((r["result"], r["missing"]), (sync.MISSING, ["rms"]))
        r = sync.compare(self.SPEC, {"ble": "AVAILABLE", "ocpp": "Available", "rms": None}, SMAP, offline={"rms"})
        self.assertEqual((r["result"], r["no_link"]), (sync.NO_LINK, ["rms"]))

    def test_numeric_tolerance(self) -> None:
        spec = {"key": "v", "label": "Voltage", "norm": "num", "tol_abs": 2.0, "expect": ["ble", "rms"]}
        self.assertEqual(sync.compare(spec, {"ble": 230.0, "rms": 231.5}, SMAP)["result"], sync.MATCH)
        self.assertEqual(sync.compare(spec, {"ble": 230.0, "rms": 236}, SMAP)["result"], sync.MISMATCH)


class OcppWindow(unittest.TestCase):
    """The value for a snapshot is the reply to its TriggerMessage, not a later spontaneous status."""

    def msgs(self, *rows: tuple[float, str]) -> dict:
        return {"messages": [{"dir": "in", "type": 2, "action": "StatusNotification", "t": t,
                              "payload": {"connectorId": 1, "status": s, "errorCode": "NoError"}} for t, s in rows]}

    def test_reply_wins_over_later_change(self) -> None:
        o = self.msgs((90.0, "Preparing"), (102.9, "Available"), (103.9, "Preparing"))
        self.assertEqual(sync._ocpp_value("status", o, 102.7, 104.5), "Available")

    def test_last_before_when_no_reply(self) -> None:
        o = self.msgs((90.0, "Charging"))
        self.assertEqual(sync._ocpp_value("status", o, 100.0, 101.0), "Charging")
        self.assertIsNone(sync._ocpp_value("status", self.msgs(), 100.0, 101.0))


class UseExpansion(unittest.TestCase):
    YAML = """
    schema_version: 1
    variants:
      V1: {phases: [1], ble: true}
    instruments:
      uart: {impl: [sim]}
      ble: {impl: [sim]}
    tests:
    - {id: BASE, name: base, group: T, level: A, instruments: [ble], steps: [wait(1), wait(2)]}
    - {id: EXT, name: extends base, group: T, level: A, instruments: [uart], steps: [wait(0), use(BASE), wait(3)]}
    - {id: LOOP, name: includes itself, group: T, level: A, steps: [use(LOOP)]}
    - {id: GONE, name: unknown, group: T, level: A, steps: [use(NOPE)]}
    """

    def load(self) -> catalogue.Catalogue:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cat.yaml"
            p.write_text(textwrap.dedent(self.YAML), encoding="utf-8")
            return catalogue.load(p)

    def test_lines_and_instruments_merged(self) -> None:
        ext = self.load().by_id("EXT")
        self.assertEqual([str(s) for s in ext.steps], ["wait(0)", "wait(1)", "wait(2)", "wait(3)"])
        self.assertEqual(ext.uses, ["BASE"])
        self.assertIn("ble", ext.instruments)

    def test_cycle_and_unknown_are_errors(self) -> None:
        cat = self.load()
        self.assertTrue(any("include itself" in i.message for i in cat.by_id("LOOP").issues))
        self.assertTrue(any("no test 'NOPE'" in i.message for i in cat.by_id("GONE").issues))

    def test_live_tc02_extends_tc01(self) -> None:
        cat = catalogue.load(helpers.LIVE_CATALOGUE)
        tc1, tc2 = cat.by_id("TC_01_Start_Stop_Session"), cat.by_id("TC_02_Start_Stop_Session_Online_RMS_OCPP")
        self.assertEqual(tc2.uses, [tc1.id])
        s1, s2 = [str(s) for s in tc1.steps], [str(s) for s in tc2.steps]
        self.assertTrue(any(s2[i:i + len(s1)] == s1 for i in range(len(s2))), "TC_01's steps run unchanged inside TC_02")
        self.assertFalse(tc2.errors)


class BleItems(unittest.TestCase):
    def test_indexed_frames_commit(self) -> None:
        from evac import ble_items
        frames = ble_items.indexed_frames(0xDD, "abcdefg")
        self.assertEqual(frames[0][:5], bytes([0x10, 0xAC, 0xDD, 0x01, 0x01]))
        self.assertEqual(frames[0][5:8], b"abc")
        self.assertEqual(frames[-1][4], 0xFF)
        self.assertEqual(len(frames), 4)                       # abc, def, g, commit

    def test_d6_reads_wifi_flag(self) -> None:
        from evac import ble_items
        self.assertEqual(ble_items.decode_data("d6", bytes([0, 0, 1, 0])), 1)
        self.assertEqual(ble_items.decode_data("d6", bytes([0, 0, 0, 0])), 0)


class HotspotScript(unittest.TestCase):
    def run_with(self, stdout: bytes, stderr: bytes = b"") -> dict:
        done = subprocess.CompletedProcess([], 0, stdout=stdout, stderr=stderr)
        with mock.patch.object(real_net.subprocess, "run", return_value=done):
            return real_net.run_script("status")

    def test_last_json_line_is_the_answer(self) -> None:
        out = self.run_with(b"warming up\r\n{\"ok\": true, \"state\": \"On\", \"ip\": \"192.168.137.1\"}\r\n")
        self.assertEqual((out["ok"], out["state"]), (True, "On"))

    def test_garbage_is_a_failure_not_an_exception(self) -> None:
        out = self.run_with(b"", b"Access denied")
        self.assertFalse(out["ok"])
        self.assertIn("Access denied", out["message"])

    def test_timeout(self) -> None:
        with mock.patch.object(real_net.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 1)):
            self.assertEqual(real_net.run_script("start", timeout_s=1)["error"], "timeout")


class BenchReview20261210(unittest.TestCase):
    """The engineer's review of the bench run 20261210_143405 (EVAC_Testing_Report_with_Comments.xlsx)."""

    @staticmethod
    def status(t: float, conn: int, pos: float, neg: float, duty: float, sess: dict | None = None,
               wifi: int = 0, cell: int = 1) -> dict:
        f = {"51.1.1": 245.1, "51.1.5": 0.04, "51.1.11": 2331.93, "51.2.1": 1, "51.2.3": wifi, "51.2.4": cell,
             "51.3.1": 0, "51.3.2": 0, "51.4.2.3.1": conn, "51.4.2.4": pos, "51.4.2.5": neg, "51.4.2.6": duty,
             "timestamp": "2026-12-10T14:40:16+05:30"}
        for k, v in (sess or {}).items():
            f[f"51.4.2.7.{k}"] = v
        return {"t": t, "wall": 0, "dir": "dev", "type": "status", "fields": f}

    def data(self) -> dict:
        snaps = [
            {"n": 1, "label": "1. A", "t": 336.0, "t_end": 340.0, "rms_req_t": 336.0, "ocpp_trigger": "no_reply",
             "ref": {"ev_state": "A", "scope_duty": None, "scope_top": 11.7, "scope_base": None},
             "ble": {"charger_state": "AVAILABLE", "cp_state": "A1", "duty": 53.3, "voltage_l1": 245.0,
                     "current_l1": 0.0, "total_energy": 2331.93, "alarms": []}},
            {"n": 3, "label": "3. B PWM", "t": 409.7, "t_end": 414.0, "rms_req_t": 409.7, "ocpp_trigger": "no_reply",
             "ref": {"ev_state": "B", "scope_duty": 53.33, "scope_top": 8.7, "scope_base": -12.0},
             "ble": {"charger_state": "PREPARING", "cp_state": "B2", "duty": 53.3, "voltage_l1": 245.0,
                     "current_l1": 0.0, "total_energy": 2331.93, "alarms": []}},
        ]
        rms = [self.status(331.1, 0, 11.73, -0.85, 100.0),                  # sent before snapshot 1
               self.status(407.8, 2, 8.63, -11.9, 53.3)]                    # sent just before snapshot 3
        ocpp = [{"t": 199.6, "dir": "in", "type": 2, "action": "StartTransaction",
                 "payload": {"meterStart": 2331929, "timestamp": "2026-12-10T09:02:20Z"}, "wall": 0},
                {"t": 202.7, "dir": "in", "type": 2, "action": "StatusNotification",
                 "payload": {"connectorId": 1, "status": "Available", "errorCode": "NoError"}}]
        return {"snaps": snaps, "ocpp": {"messages": ocpp, "conn": {"connected": True}},
                "rms": {"packets": rms, "subscribed": True, "online": True, "client_id": "X|Y"},
                "events": {"ble_start_t": 395.0, "ble_stop_t": 450.0}, "connect": [], "ble": {}, "ref": {}}

    def test_rms_status_sent_before_the_snapshot_is_used(self) -> None:
        res = sync.build(self.data())
        rows = {r["key"]: r for r in res["state"][0]["rows"]}
        self.assertEqual(res["state"][0]["rms_packet_how"], "last sent")
        self.assertEqual(rows["status"]["values"]["rms"], "0")
        self.assertEqual(rows["cp"]["result"], sync.MATCH)                 # 11.73 V = A
        self.assertEqual(rows["duty"]["result"], sync.INFO)                # PWM off: not compared
        rows3 = {r["key"]: r for r in res["state"][1]["rows"]}
        self.assertEqual(rows3["duty"]["result"], sync.MATCH)              # 53.33 / 53.3 / 53.3
        self.assertEqual(rows3["cp_neg"]["result"], sync.MATCH)            # -12.0 vs -11.9

    def test_unanswered_trigger_is_no_link_not_a_stale_mismatch(self) -> None:
        res = sync.build(self.data())
        st = {r["key"]: r for r in res["state"][1]["rows"]}["status"]
        self.assertEqual(st["result"], sync.NO_LINK)                       # BLE = RMS; OCPP was down
        self.assertIn("TriggerMessage", st["detail"])
        self.assertEqual(st["values"]["ocpp"], "-")
        comm = [p for p in res["problems"] if p["kind"] == "comm"]
        self.assertEqual(len(comm), 1)
        self.assertIn("cellular", comm[0]["cause"])

    def test_replayed_transaction_is_not_this_session(self) -> None:
        res = sync.build(self.data())
        rows = {r["key"]: r for r in res["session"]}
        self.assertIn("ocpp_replayed", rows)
        self.assertNotEqual(rows["clock_ocpp"]["result"], sync.MISMATCH)   # was '-305 s'

    def test_rms_session_values_from_the_session_packet(self) -> None:
        d = self.data()
        d["rms"]["packets"].append(self.status(426.2, 3, 5.84, -11.9, 53.3,
                                               {1: 1, 2: 0, 3: 0.0, 4: 2331.93, 7: "2026-12-10T09:11:15Z"}))
        d["rms"]["packets"].append(self.status(469.7, 5, 5.99, -0.85, 100.0,
                                               {1: 0, 2: 0, 3: 0.01, 4: 2331.93, 7: "2026-12-10T09:11:15Z"}))
        rows = {r["key"]: r for r in sync.build(d)["session"]}
        self.assertEqual(rows["meter_start"]["values"]["rms"], "2332")
        self.assertEqual(rows["session_energy"]["values"]["rms"], "0.01")

    def test_session_rows_follow_the_session_mode(self) -> None:
        rows = {r["key"]: r for r in sync.build(self.data())["session"]}
        self.assertIn("BLE start", rows["session_start"]["label"])
        self.assertEqual(rows["session_start"]["values"]["ble"], "start sent")
        d = self.data()
        d["events"]["start_by"] = "plug-in"                 # cfg.session_mode plug_and_play
        rows = {r["key"]: r for r in sync.build(d)["session"]}
        self.assertIn("plug-in", rows["session_start"]["label"])
        self.assertIn("unplug", rows["session_stop"]["label"])
        self.assertEqual(rows["session_start"]["values"]["ble"], "EV plugged in")
        self.assertEqual(rows["session_stop"]["values"]["ble"], "EV unplugged")

    def test_bootloader_decoding(self) -> None:
        from evac import ble_items
        self.assertEqual(ble_items.decode_data("bl_version", bytes.fromhex("0023190E")), "35.25.0.14")
        bl = next(s for s in SMAP["identity"] if s["key"] == "bl")
        self.assertEqual(sync.compare(bl, {"ble": "35.25.0.14", "rms": "35.25.00.14"}, SMAP)["result"], sync.MATCH)

    def test_links_read_at_the_end(self) -> None:
        d = self.data()
        d["end"] = {"ble": {"wifi_status": 1, "ocpp_status": 1, "rms_online": 1}, "ocpp_alive": True}
        d["rms"]["packets"].append(self.status(500.0, 0, 11.7, -0.85, 100.0, wifi=1, cell=0))
        rows = {r["key"]: r for r in sync.build(d)["identity"]}
        for k in ("wifi_link", "ocpp_link", "rms_link"):
            self.assertEqual(rows[k]["result"], sync.MATCH, k)
            self.assertNotIn("ref", rows[k]["values"])

    def test_refused_pc_login_is_a_setup_problem_not_a_charger_failure(self) -> None:
        """Bench 2026-12-16: the broker refused EVAC's own RMS login ('Quota exceeded', same certificate as
        the charger) while the charger published fine. Not a communication failure, no RMS mismatches."""
        d = self.data()
        d["rms"] = {"packets": [], "subscribed": True, "online": False, "client_id": "X|Y"}
        d["end"] = {"ble": {"rms_online": 1}, "ocpp_alive": True}
        d["connect"] = [{"iface": "rms", "label": "RMS (charger to MQTT broker)", "ok": False, "setup": True,
                         "nature": "The broker refused this PC's MQTT client", "cause": "", "fix": ""}]
        base_comm = sync.build({**d, "connect": []})["counts"]["comm"]   # the data's own OCPP no-reply
        res = sync.build(d)
        self.assertEqual(res["counts"]["setup"], 1)
        self.assertEqual(res["counts"]["comm"], base_comm)
        rows = {r["key"]: r for r in res["identity"]}
        self.assertNotEqual(rows["rms_link"]["result"], sync.MISMATCH)   # was "BLE 1 vs RMS no"
        all_rows = res["identity"] + [r for st in res["state"] for r in st["rows"]] + res["session"]
        self.assertFalse([r["key"] for r in all_rows if r["result"] == sync.MISMATCH and "rms" in r["values"]
                          and "RMS" in (r.get("detail") or "")])
        # the same refusal without the setup mark stays a communication failure
        d["connect"][0].pop("setup")
        self.assertEqual(sync.build(d)["counts"]["comm"], base_comm + 1)


class SetupJudge(unittest.TestCase):
    """setup_ok: a test setup problem makes the judge not evaluable (ERROR), never FAIL."""

    def judge(self, value):
        from evac.core.runner import verdict_of
        from evac.steps.judges import setup_ok
        arg = SimpleNamespace(value=lambda ctx, **kw: value, src="sync_setup_problems")
        res = setup_ok(None, arg)
        res.src = "setup_ok(sync_setup_problems)"
        return res, verdict_of([res])

    def test_no_problem_passes(self) -> None:
        res, (verdict, _) = self.judge([])
        self.assertTrue(res.passed)
        self.assertEqual(str(verdict), "PASS")

    def test_problem_is_error_with_the_reason(self) -> None:
        res, (verdict, reason) = self.judge(["The broker refused this PC's MQTT client"])
        self.assertIsNone(res.passed)
        self.assertEqual(str(verdict), "ERROR")
        self.assertIn("refused this PC", res.detail)


class SimNetworkMode(unittest.TestCase):
    """cfg.net_mode 'sim': the charger stays on its SIM; the mock CSMS gets a public address."""

    def ctx(self, mode: object) -> SimpleNamespace:
        return SimpleNamespace(run=SimpleNamespace(cfg={"net_mode": mode}))

    def test_mode_names(self) -> None:
        from evac.core.errors import MissingConfig
        from evac.steps import net_steps
        for v in (None, "", "wifi", "Hotspot"):
            self.assertEqual(net_steps.net_mode(self.ctx(v)), "wifi", v)
        for v in ("sim", "SIM", "lte", "4g", "cellular"):
            self.assertEqual(net_steps.net_mode(self.ctx(v)), "sim", v)
        with self.assertRaises(MissingConfig):
            net_steps.net_mode(self.ctx("ethernet"))

    def test_advertised_url_is_given_to_the_charger(self) -> None:
        from evac.ocpp.csms import MockCsms
        srv = MockCsms(clock=None, host="127.0.0.1", port=9000, public_host="192.168.137.1")
        self.assertEqual(srv.url, "ws://192.168.137.1:9000/ocpp")
        srv.advertised_url = "wss://abc-def.trycloudflare.com/ocpp"
        self.assertEqual(srv.url, "wss://abc-def.trycloudflare.com/ocpp")

    def test_no_cloudflared_says_how_to_fix(self) -> None:
        from evac.core.errors import EvacError
        from evac.drivers import csms_driver
        drv = csms_driver.BuiltinCsms(SimpleNamespace(run_dir=None), {"port": 9000})
        with mock.patch.object(csms_driver, "find_cloudflared", return_value=None):
            with self.assertRaises(EvacError) as cm:
                drv.open_tunnel()
        self.assertIn("winget install --id Cloudflare.cloudflared", cm.exception.fix)
        self.assertIn("ocpp_public_url", cm.exception.fix)

    def test_tunnel_host_is_read_from_cloudflared(self) -> None:
        from evac.drivers import csms_driver
        line = "2026-12-10T10:00:00Z INF |  https://quiet-river-1234.trycloudflare.com                    |"
        self.assertEqual(csms_driver.TUNNEL_HOST.search(line).group(1), "quiet-river-1234.trycloudflare.com")

    def test_ocpp_lost_on_sim_is_not_the_arbiter_fault(self) -> None:
        d = BenchReview20261210().data()
        d["network"] = {"mode": "sim"}
        comm = [p for p in sync.build(d)["problems"] if p["kind"] == "comm"]
        self.assertEqual(len(comm), 1)
        self.assertNotIn("NetworkArbiter", comm[0]["cause"])
        self.assertIn("over cellular", comm[0]["cause"])

    def test_gsm_status_is_byte_d7(self) -> None:
        from evac import ble_items
        self.assertEqual(ble_items.decode_data("d7", bytes.fromhex("00000001")), 1)
        self.assertEqual(ble_items.item("gsm_status").codes[0].lower(), "0x74")

    def test_tc02_starts_with_a_reboot_then_net_prepare(self) -> None:
        tc = catalogue.load(helpers.LIVE_CATALOGUE).by_id("TC_02_Start_Stop_Session_Online_RMS_OCPP")
        self.assertEqual(str(tc.steps[0]), "ble.reboot(limits.net_reboot_wait_s)")
        self.assertEqual(tc.steps[1], "net.prepare")


class ReportSection(unittest.TestCase):
    SYNC = {
        "test": "TC_02", "client_id": "SN1|AABB", "hotspot": {"ssid": "S", "band": "2.4", "ip": "192.168.137.1"},
        "connect": [{"iface": "rms", "label": "RMS", "ok": False, "t_s": 240.0, "nature": "RMS did not connect"}],
        "config": [{"item": "rms_url", "label": "RMS URL", "written": "a", "read": "b", "ok": False}],
        "certs": [{"which": "ca", "label": "root CA", "file": "ca.txt", "bytes": 10, "result": "refused"}],
        "identity": [{"key": "serial", "label": "Serial", "values": {"ble": "SN1", "ocpp": "SN1"},
                      "expect": ["ble", "ocpp", "rms"], "result": "NO LINK", "missing": [], "no_link": ["rms"]}],
        "state": [], "session": [],
        "problems": [{"kind": "comm", "nature": "RMS did not come online.", "cause": "c", "fix": "f"}],
        "counts": {"mismatch": 0, "missing": 0, "comm": 1, "config": 1, "match": 0, "rows": 1},
    }

    def test_blocks(self) -> None:
        blocks = sync_view.tables(self.SYNC)
        titles = [b["title"] for b in blocks]
        self.assertEqual(titles[0], "Summary")
        self.assertIn("RMS certificates installed over BLE", titles)
        ident = next(b for b in blocks if b["title"] == "Identity and configuration")
        self.assertEqual(ident["rows"][0][3][0], "no link")      # RMS column
        self.assertEqual(blocks[-1]["diag"][0]["fix"], "f")

    def test_html_and_pdf_render(self) -> None:
        import json
        from evac.report.html import _sync
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "sync.json").write_text(json.dumps(self.SYNC), encoding="utf-8")
            data = sync_view.load(Path(d))
        self.assertIsNotNone(data)
        html = _sync(SimpleNamespace(sync=data))
        self.assertIn("Cross-Interface Data Sync", html)
        self.assertIn("DIFFERENT", html)
        self.assertIn("Problem 1", html)


class WaitOnlineOcpp(unittest.TestCase):
    """net.wait_online: a charger that reconnects without rebooting sends no BootNotification (bench
    2026-12-11, SIM): EVAC asks for one with TriggerMessage, and counts OCPP online if it talks."""

    class Srv:
        def __init__(self, boot_on_connect: bool, boot_on_trigger: bool) -> None:
            self.connected, self.cp_id, self.url, self.port = True, "CP1", "ws://127.0.0.1:9000/ocpp", 9000
            self.public_host, self.messages, self.sent = "127.0.0.1", [], []
            self.boot_on_trigger = boot_on_trigger
            self.t = 0.0
            self._add("StatusNotification")
            if boot_on_connect:
                self._add("BootNotification")
            self._add("Heartbeat")

        def _add(self, action: str) -> None:
            self.messages.append({"seq": len(self.messages) + 1, "t": self.t, "dir": "in", "type": 2, "action": action})

        def calls(self, action=None, since=0, direction="in"):
            return [m for m in self.messages if m["seq"] > since and m["dir"] == direction and m["type"] == 2
                    and (action is None or m["action"] == action)]

        def send(self, action, payload, timeout_s=30.0):
            self.sent.append((action, payload))
            if self.boot_on_trigger and payload.get("requestedMessage") == "BootNotification":
                self._add("BootNotification")
            return {"status": "Accepted"}

    def run_step(self, srv: "WaitOnlineOcpp.Srv") -> tuple[dict, list[str]]:
        from evac.steps import net_steps
        clock = {"t": 1.0}
        notes: list[str] = []
        ble = SimpleNamespace(read=lambda item: {"gsm_status": 1, "ocpp_status": 2, "rms_online": 1}.get(item, 0))
        rms = SimpleNamespace(device_packets=lambda since_t=0: [1], wait_packet=lambda *a: {"ok": 1},
                              request=lambda *a, **k: None, client_id="X", latest=lambda t: None)
        drivers = {"ble": ble, "csms": SimpleNamespace(server=srv), "rms": rms}

        def wait_until(pred, timeout, poll_s=1.0):
            end = clock["t"] + timeout
            while clock["t"] <= end:
                srv.t = clock["t"]
                if pred():
                    return True
                clock["t"] += poll_s
            return False
        ctx = SimpleNamespace(vars={"_sync": {"ref": {}, "ble": {}, "config": [], "connect": [], "snaps": [],
                                              "hotspot": {}, "certs": [], "certs_t": 0.0}},
                              run=SimpleNamespace(cfg={"net_mode": "sim"}), now=lambda: clock["t"],
                              drv=lambda n: drivers[n], has=lambda n: n in drivers, wait_until=wait_until,
                              log=lambda m: None, note=notes.append)
        for m in srv.messages:
            m["t"] = 1.0
        net_steps.net_wait_online(ctx)
        row = next(r for r in ctx.vars["_sync"]["connect"] if r["iface"] == "ocpp")
        return row, notes

    def test_boot_on_connect_needs_no_trigger(self) -> None:
        srv = self.Srv(boot_on_connect=True, boot_on_trigger=True)
        row, _ = self.run_step(srv)
        self.assertTrue(row["ok"])
        self.assertEqual(srv.sent, [])
        self.assertIn("BootNotification received", row["detail"])

    def test_reconnect_without_boot_triggers_one(self) -> None:
        srv = self.Srv(boot_on_connect=False, boot_on_trigger=True)
        row, _ = self.run_step(srv)
        self.assertTrue(row["ok"])
        self.assertEqual(srv.sent, [("TriggerMessage", {"requestedMessage": "BootNotification"})])
        self.assertIn("on TriggerMessage", row["detail"])

    def test_no_boot_at_all_still_online_with_note(self) -> None:
        srv = self.Srv(boot_on_connect=False, boot_on_trigger=False)
        row, notes = self.run_step(srv)
        self.assertTrue(row["ok"])
        self.assertEqual(len(srv.sent), 1)                  # asked once, not every poll
        self.assertIn("no BootNotification", row["detail"])
        self.assertTrue(any("not compared" in n for n in notes))

    def test_never_connected_fails(self) -> None:
        srv = self.Srv(boot_on_connect=False, boot_on_trigger=True)
        srv.connected, srv.messages = False, []
        row, _ = self.run_step(srv)
        self.assertFalse(row["ok"])
        self.assertEqual(srv.sent, [])


if __name__ == "__main__":
    unittest.main()
