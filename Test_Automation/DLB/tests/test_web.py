import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import FakeSerial, frame

import app as web
from address_loader import AddressLoader
from monitor_session import MonitorSession
from rootline_common import config as rl_config
from rootline_common.testing import sessions, temp_rootline
from settings_manager import SettingsManager

TS = "26-08-2026 12:44:05.123"


class WebCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        rootline = temp_rootline(folder)                 # config.json and data folder: never the real ones
        _cfg, self.root = rootline.__enter__()
        self.addCleanup(rootline.__exit__, None, None, None)
        settings = SettingsManager(folder / "settings.json").load()
        settings.set("watch_folder", str(folder / "Logs"))
        self.serial = FakeSerial()
        self.session = MonitorSession(settings, self.serial, AddressLoader("missing.xlsx"))
        self.addCleanup(self.session.shutdown)
        self.original = web.session
        self.addCleanup(setattr, web, "session", self.original)
        web.session = self.session
        self.session.on_packet = lambda card: web.socketio.emit("packet_update", card)
        self.session.on_raw = lambda entry: web.socketio.emit("raw_entry", entry)
        self.session.on_clear = lambda: web.socketio.emit("clear_all")
        self.client = web.app.test_client()


class PagesTest(WebCase):
    def test_pages_render(self):
        for path, marker in (("/", b"DLB Intercharger Monitor"), ("/cards", b"DLB Chargers")):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertIn(marker, response.data)
            self.assertIn(b'id="charger-card"', response.data)

    def test_socket_client_is_served_locally(self):
        response = self.client.get("/static/js/socket.io.min.js")
        self.assertEqual(response.status_code, 200)
        response.close()


class ApiTest(WebCase):
    def test_connect_and_disconnect(self):
        result = self.client.post("/api/connect", json={"port": "COM3", "baud": 115200, "databits": 8, "stopbits": "1", "parity": "None"})
        self.assertEqual(result.json, {"ok": True, "message": ""})
        self.assertTrue(self.serial.connected)
        self.assertEqual(self.client.post("/api/disconnect", json={}).json, {"ok": True})
        self.assertFalse(self.serial.connected)

    def test_connect_failure(self):
        self.serial.fail_open = True
        result = self.client.post("/api/connect", json={"port": "COM3"}).json
        self.assertFalse(result["ok"])
        self.assertIn("Failed to open COM3", result["message"])

    def test_settings(self):
        self.assertEqual(self.client.post("/api/settings", json={"baud": 9600, "auto_log": True}).json, {"ok": True})
        values = self.client.get("/api/settings").json
        self.assertEqual((values["baud"], values["auto_log"]), (9600, True))
        self.assertNotIn("commands", values)
        self.assertEqual(self.client.post("/api/settings", json={"baud": "fast"}).status_code, 400)

    def test_ports_is_a_list(self):
        self.assertIsInstance(self.client.get("/api/ports").json, list)

    def test_logging(self):
        started = self.client.post("/api/log/start", json={}).json
        self.assertTrue(started["ok"])
        self.assertRegex(started["filename"], r"^DLB_COM1_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}_UTC[+-]\d{4}\.txt$")
        [folder] = sessions(self.root, "DLB")
        self.assertEqual(started["session_dir"], str(folder))
        self.assertEqual(self.client.post("/api/log/stop", json={}).json, {"ok": True})
        self.assertEqual(json.loads((folder / "session.json").read_text("utf-8"))["status"], "completed")

    def test_logging_without_a_data_folder(self):
        rl_config.save({**rl_config.load(), "dataRoot": None})
        response = self.client.post("/api/log/start", json={})
        self.assertEqual(response.status_code, 412)
        self.assertEqual(response.json["error"], "data_root_not_set")
        self.assertIn("fix", response.json)
        self.assertFalse(self.session.logger.is_logging)
        chosen = self.root.parent / "Chosen data"
        with mock.patch("rootline_common.ui._ask_folder", lambda parent: str(chosen)):
            picked = self.client.post("/api/data-root/pick", json={}).json
        self.assertEqual(picked, {"ok": True, "data_root": str(chosen)})
        self.assertTrue(self.client.post("/api/log/start", json={}).json["ok"])
        self.assertEqual(len(sessions(chosen, "DLB")), 1)

    def test_settings_show_the_data_folder_read_only(self):
        values = self.client.get("/api/settings").json
        self.assertEqual(values["data_root"], str(self.root))
        self.assertNotIn("log_folder", values)
        self.client.post("/api/settings", json={"data_root": "C:\\elsewhere"})
        self.assertEqual(rl_config.load()["dataRoot"], str(self.root))      # only the portal changes it

    def test_shutdown_aborts_a_logging_run(self):
        self.assertTrue(self.client.post("/api/log/start", json={}).json["ok"])
        folder = self.session.run.dir
        with mock.patch.object(web, "_exited", False), mock.patch.object(web.threading, "Timer") as timer:
            self.assertEqual(self.client.post("/api/shutdown", json={}).json, {"ok": True})
        timer.assert_called_once()
        doc = json.loads((folder / "session.json").read_text("utf-8"))
        self.assertEqual((doc["status"], doc["summary"]["reason"]), ("aborted", "stopped from Rootline"))

    def test_watch_dir_without_files(self):
        result = self.client.post("/api/watch_dir", json={}).json
        self.assertFalse(result["ok"])
        self.assertIn("No .txt files", result["error"])

    def test_clear(self):
        self.session.feed_bytes(frame(), TS)
        self.assertEqual(self.client.post("/api/clear", json={}).json, {"ok": True})
        self.assertEqual(self.session.status()["total_pkts"], 0)

    def test_commands_lifecycle(self):
        created = self.client.post("/api/commands", json={"name": "Poll All", "fmt": "HEX", "data": "AA BB CC FF", "interval": 60.0}).json
        cmd_id = created["id"]
        self.assertEqual(len(cmd_id), 8)
        self.assertEqual(self.client.get("/api/commands").json[0]["name"], "Poll All")

        updated = self.client.put(f"/api/commands/{cmd_id}", json={"name": "Renamed"}).json
        self.assertEqual((updated["name"], updated["data"]), ("Renamed", "AA BB CC FF"))

        self.assertEqual(self.client.post(f"/api/commands/{cmd_id}/send", json={}).json["ok"], False)
        self.client.post("/api/settings", json={"mode": "send_receive"})
        self.assertEqual(self.client.post(f"/api/commands/{cmd_id}/send", json={}).json, {"ok": False, "error": "Not connected"})
        self.client.post("/api/connect", json={"port": "COM3"})
        self.assertEqual(self.client.post(f"/api/commands/{cmd_id}/send", json={}).json, {"ok": True})
        self.assertEqual(self.serial.sent, [bytes.fromhex("AABBCCFF")])
        self.assertEqual(self.client.post(f"/api/commands/{cmd_id}/start", json={}).json, {"ok": True})
        self.assertTrue(self.client.get("/api/commands").json[0]["periodic"])
        self.assertEqual(self.client.post(f"/api/commands/{cmd_id}/stop", json={}).json, {"ok": True})
        self.assertEqual(self.client.delete(f"/api/commands/{cmd_id}").json, {"ok": True})
        self.assertEqual(self.client.get("/api/commands").json, [])

    def test_bad_command_requests(self):
        self.assertEqual(self.client.post("/api/commands", json={"name": "x", "data": "ZZ"}).status_code, 400)
        self.assertEqual(self.client.put("/api/commands/none", json={"name": "x"}).status_code, 404)
        self.assertEqual(self.client.delete("/api/commands/none").status_code, 404)

    def test_other_sites_cannot_drive_the_api(self):
        response = self.client.post("/api/connect", json={"port": "COM3"}, headers={"Origin": "http://evil.example"})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.serial.connected)
        response = self.client.get("/api/settings", headers={"Host": "evil.example"})
        self.assertEqual(response.status_code, 403)
        same = self.client.post("/api/clear", json={}, headers={"Origin": "http://localhost"}, base_url="http://localhost")
        self.assertEqual(same.status_code, 200)
        form = self.client.post("/api/clear", data={"x": "1"})            # a plain HTML form from another site
        self.assertEqual(form.status_code, 415)


class SocketTest(WebCase):
    def test_connect_gets_status_then_cards(self):
        self.session.feed_bytes(frame(addr=1) + frame(addr=2) + frame(addr=9, good=False), TS)
        client = web.socketio.test_client(web.app)
        self.addCleanup(client.disconnect)
        events = client.get_received()
        names = [e["name"] for e in events]
        self.assertEqual(names, ["status_update", "packet_update", "packet_update"])
        status = events[0]["args"][0]
        for key in ("mode", "source", "total_pkts", "total_errs", "tx_count", "rx_bytes", "connected", "port", "baud",
                    "logging", "log_file", "addr_loader", "chargers", "first_ts", "latest_ts", "noise"):
            self.assertIn(key, status)
        self.assertEqual((status["chargers"], status["noise"]), ([1, 2, 9], 1))

    def test_live_events_and_clear(self):
        client = web.socketio.test_client(web.app)
        self.addCleanup(client.disconnect)
        client.get_received()
        self.session.feed_bytes(frame(addr=3), TS)
        self.session.clear()
        events = client.get_received()
        self.assertEqual([e["name"] for e in events], ["packet_update", "raw_entry", "clear_all"])
        card = events[0]["args"][0]
        self.assertEqual((card["addr"], card["gun_name"], card["actual_pwr"], card["cs_ok"]), (3, "CHARGING", 25.0, True))

    def test_request_status(self):
        client = web.socketio.test_client(web.app)
        self.addCleanup(client.disconnect)
        client.get_received()
        client.emit("request_status")
        self.assertEqual([e["name"] for e in client.get_received()], ["status_update"])


class WebPortFromConfig(unittest.TestCase):
    """[AUDIT B2] The web port: --port, then config.json ports.dlb, then 5000. main() stops at the
    busy-port check, so nothing is bound."""

    def port_used(self, argv, ports=None):
        with tempfile.TemporaryDirectory() as tmp, temp_rootline(tmp):
            if ports:
                cfg = rl_config.load()
                cfg["ports"].update(ports)
                rl_config.save(cfg)
            with mock.patch.object(web, "_port_free", return_value=False) as free, \
                    mock.patch.object(web, "_already_running", return_value=False):
                self.assertEqual(web.main(argv), 1)
            return free.call_args.args[0]

    def test_order(self):
        self.assertEqual(self.port_used([]), 5000)
        self.assertEqual(self.port_used([], {"dlb": 5099}), 5099)
        self.assertEqual(self.port_used(["--port", "5077"], {"dlb": 5099}), 5077)


if __name__ == "__main__":
    unittest.main()
