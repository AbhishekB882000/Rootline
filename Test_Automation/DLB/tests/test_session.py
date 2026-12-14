import csv
import json
import tempfile
import time
import unittest
from pathlib import Path

from tests.helpers import FakeSerial, docklight_line, frame

from address_loader import AddressLoader
from command_scheduler import Command, CommandScheduler
from logger import DataLogger
from monitor_session import DATA_ROOT_NOT_SET, TX_MONITORING, TX_NOT_CONNECTED, MonitorSession
from rootline_common import config as rl_config
from rootline_common.session import Session, read_index
from rootline_common.testing import sessions, snapshot, temp_rootline
from settings_manager import SettingsManager

TOOL_DIR = Path(__file__).resolve().parents[1]

TS = "26-08-2026 12:44:05.123"


def wait_until(check, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


class SessionCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        rootline = temp_rootline(self.folder)            # config.json and data folder: never the real ones
        _cfg, self.root = rootline.__enter__()
        self.addCleanup(rootline.__exit__, None, None, None)
        self.logs = self.folder / "Logs"                 # Docklight's logs, read by Read log folder
        self.logs.mkdir()
        settings = SettingsManager(self.folder / "settings.json").load()
        settings.set("watch_folder", str(self.logs))
        self.serial = FakeSerial()
        self.session = MonitorSession(settings, self.serial, AddressLoader("missing.xlsx"))
        self.addCleanup(self.session.shutdown)
        self.packets, self.raws, self.errors, self.clears = [], [], [], []
        self.session.on_packet = self.packets.append
        self.session.on_raw = self.raws.append
        self.session.on_error = self.errors.append
        self.session.on_clear = lambda: self.clears.append(True)


class DecodeStateTest(SessionCase):
    def test_counts_and_card(self):
        self.session.feed_bytes(frame(addr=1) + frame(addr=1, good=False) + frame(addr=2), TS)
        status = self.session.status()
        self.assertEqual((status["total_pkts"], status["total_errs"], status["chargers"]), (3, 1, [1, 2]))
        self.assertEqual(status["rx_bytes"], 75)
        self.assertEqual(status["latest_ts"], TS)
        card = self.session.cards()[0]
        self.assertEqual((card["pkt_count"], card["valid"], card["errs"]), (2, 1, 1))
        self.assertEqual((card["gun_name"], card["prio_name"], card["ts"]), ("CHARGING", "PARALLEL", TS))

    def test_bad_frame_does_not_overwrite_the_card(self):
        self.session.feed_bytes(frame(addr=1, chg=30), TS)
        self.session.feed_bytes(frame(addr=1, chg=99, good=False), TS)
        self.assertEqual(self.session.cards()[0]["chg_pwr"], 30)
        self.assertEqual(len(self.packets), 1)

    def test_address_with_only_bad_frames_is_noise_without_a_card(self):
        self.session.feed_bytes(frame(addr=9, good=False), TS)
        status = self.session.status()
        self.assertEqual((status["noise"], status["chargers"]), (1, [9]))
        self.assertEqual(self.session.cards(), [])

    def test_raw_entries(self):
        self.session.feed_bytes(b"\xFF\xFF" + frame() + frame(good=False), TS)
        self.assertEqual(self.raws[0]["hex"], "FF FF")
        self.assertEqual(self.raws[0]["packet_name"], "")
        self.assertEqual(self.raws[1]["packet_name"], "DLB Status Packet")
        self.assertEqual(self.raws[1]["decoded"], "addr=1  chg=30kW  act=25.0kW  gun=CHARGING  grid_i=450  cs=OK")
        self.assertTrue(self.raws[2]["decoded"].endswith("cs=FAIL"))

    def test_clear(self):
        self.session.feed_bytes(frame(), TS)
        self.session.clear()
        status = self.session.status()
        self.assertEqual((status["total_pkts"], status["rx_bytes"], status["chargers"]), (0, 0, []))
        self.assertEqual(self.clears, [True])
        self.assertEqual(self.session.cards(), [])

    def test_status_dirty_is_taken_once(self):
        self.session.take_status_dirty()
        self.assertFalse(self.session.take_status_dirty())
        self.session.feed_bytes(frame(), TS)
        self.assertTrue(self.session.take_status_dirty())
        self.assertFalse(self.session.take_status_dirty())


class SerialTest(SessionCase):
    def test_connect_saves_settings_and_reports_failure(self):
        ok, message = self.session.connect(port="COM9", baud=9600)
        self.assertEqual((ok, message), (True, ""))
        self.assertEqual(self.session.status()["mode"], "LIVE (serial:COM9)")
        saved = json.loads((self.folder / "settings.json").read_text())
        self.assertEqual((saved["port"], saved["baud"]), ("COM9", 9600))
        self.session.disconnect()
        self.serial.fail_open = True
        self.assertEqual(self.session.connect(port="COM9"), (False, "Failed to open COM9: busy"))

    def test_invalid_port_setting(self):
        ok, message = self.session.connect(port="COM9", parity="Nope")
        self.assertFalse(ok)
        self.assertIn("parity", message)

    def test_serial_error_stops_periodic_and_reports(self):
        self.session.update_settings({"mode": "send_receive"})
        self.session.connect(port="COM9")
        cmd = self.session.add_command({"name": "Poll", "data": "AA", "interval": 60})
        self.session.start_command(cmd.id)
        self.serial.connected = False
        self.serial.error_callback("RX error: gone")
        self.assertEqual(self.errors, ["RX error: gone"])
        self.assertFalse(self.session.scheduler.is_periodic(cmd.id))

    def test_partial_frame_appears_when_the_port_closes(self):
        self.session.connect(port="COM9")
        self.serial.rx_callback(frame()[:10], TS)
        self.assertEqual(self.raws, [])
        self.session.disconnect()
        self.assertEqual(self.raws[0]["hex"], frame()[:10].hex(" ").upper())

    def test_auto_log_starts_on_connect(self):
        self.session.update_settings({"auto_log": True})
        self.session.connect(port="COM9")
        self.assertTrue(self.session.status()["logging"])

    def test_auto_connect_failure_is_reported(self):
        self.session.update_settings({"auto_connect": True})
        self.serial.fail_open = True
        self.session.startup()
        self.assertIn("Failed to open", self.errors[0])


class RealSerialThreadTest(unittest.TestCase):
    """The real SerialManager on pyserial's loop:// port: whatever is sent comes back as RX."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        rootline = temp_rootline(Path(temp.name))
        rootline.__enter__()
        self.addCleanup(rootline.__exit__, None, None, None)
        settings = SettingsManager(Path(temp.name) / "settings.json").load()
        settings.update({"watch_folder": temp.name, "mode": "send_receive"})
        self.session = MonitorSession(settings, loader=AddressLoader("missing.xlsx"))
        self.addCleanup(self.session.shutdown)

    def test_frame_sent_and_received_through_the_port(self):
        self.assertEqual(self.session.connect(port="loop://"), (True, ""))
        cmd = self.session.add_command({"name": "Frame", "data": frame(addr=8).hex(" ")})
        self.assertEqual(self.session.send_command(cmd.id), (True, ""))
        self.assertTrue(wait_until(lambda: self.session.cards()))
        self.assertEqual(self.session.cards()[0]["addr"], 8)
        stats = self.session.serial.stats()
        self.assertEqual((stats["tx_bytes"], stats["rx_bytes"]), (25, 25))
        self.session.disconnect()
        self.assertFalse(self.session.status()["connected"])

    def test_port_that_cannot_open(self):
        ok, message = self.session.connect(port="COM250")
        self.assertFalse(ok)
        self.assertIn("Failed to open COM250", message)

    def test_port_failure_while_running_is_reported(self):
        errors = []
        self.session.on_error = errors.append
        self.session.connect(port="loop://")
        self.session.serial._serial.close()  # what a pulled cable looks like to the read loop
        self.assertTrue(wait_until(lambda: errors))
        self.assertTrue(errors[0].startswith("RX error:"))
        self.assertFalse(self.session.status()["connected"])


class TxModeTest(SessionCase):
    def setUp(self):
        super().setUp()
        self.session.connect(port="COM9")
        self.cmd = self.session.add_command({"name": "Poll", "data": "AA BB", "interval": 0.02})

    def test_monitoring_mode_never_transmits(self):
        self.assertEqual(self.session.send_command(self.cmd.id), (False, TX_MONITORING))
        self.assertEqual(self.session.start_command(self.cmd.id), (False, TX_MONITORING))
        self.assertEqual(self.serial.sent, [])

    def test_send_receive_transmits_and_records(self):
        self.session.update_settings({"mode": "send_receive"})
        self.assertEqual(self.session.send_command(self.cmd.id), (True, ""))
        self.assertEqual(self.serial.sent, [b"\xAA\xBB"])
        self.assertEqual(self.session.status()["tx_count"], 1)
        self.assertEqual((self.raws[-1]["direction"], self.raws[-1]["packet_name"]), ("TX", "Poll"))

    def test_not_connected(self):
        self.session.update_settings({"mode": "send_receive"})
        self.session.disconnect()
        self.assertEqual(self.session.send_command(self.cmd.id), (False, TX_NOT_CONNECTED))

    def test_returning_to_monitoring_stops_periodic(self):
        self.session.update_settings({"mode": "send_receive"})
        self.session.start_command(self.cmd.id)
        self.assertTrue(wait_until(lambda: len(self.serial.sent) >= 2))
        self.session.update_settings({"mode": "monitoring"})
        count = len(self.serial.sent)
        time.sleep(0.1)
        self.assertLessEqual(len(self.serial.sent), count + 1)
        self.assertFalse(self.session.scheduler.is_periodic(self.cmd.id))

    def test_commands_survive_a_restart(self):
        reloaded = SettingsManager(self.folder / "settings.json").load()
        session = MonitorSession(reloaded, FakeSerial(), AddressLoader("missing.xlsx"))
        self.assertEqual([c["name"] for c in session.list_commands()], ["Poll"])


class FileReaderTest(SessionCase):
    def test_history_then_tail(self):
        (self.logs / "old.txt").write_text(docklight_line(frame(addr=1)))
        newest = self.logs / "new.txt"
        newest.write_text(docklight_line(frame(addr=2)) + docklight_line(frame(addr=3), direction="TX"))
        ok, name = self.session.watch_dir()
        self.assertEqual((ok, name in ("old.txt", "new.txt")), (True, True))
        self.assertTrue(wait_until(lambda: len(self.packets) == 2))
        self.assertEqual(sorted(p["addr"] for p in self.packets), [1, 2])
        self.assertEqual(self.raws, [], "replayed history shouldn't flood the raw view")
        self.assertTrue(self.session.status()["mode"].startswith("FILE ("))

    def test_live_tail_waits_for_a_whole_line(self):
        path = self.logs / "live.txt"
        path.write_text("")
        self.session.watch_dir()
        time.sleep(0.05)
        line = docklight_line(frame(addr=5))
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(line[:30])
            handle.flush()
            time.sleep(0.4)
            self.assertEqual(self.packets, [])
            handle.write(line[30:])
        self.assertTrue(wait_until(lambda: [p["addr"] for p in self.packets] == [5]))
        self.assertTrue(self.raws)

    def test_replay_is_not_written_to_the_log(self):
        self.session.start_log()
        own = self.session.logger.log_path()
        (self.logs / "docklight.txt").write_text(docklight_line(frame()))
        self.session.watch_dir()
        self.assertTrue(wait_until(lambda: self.packets))
        self.session.stop_log()
        self.assertNotIn("[RX]", own.read_text(encoding="utf-8"))

    def test_no_files(self):
        ok, message = self.session.watch_dir()
        self.assertFalse(ok)
        self.assertIn("No .txt files", message)

    def test_refused_while_connected(self):
        (self.logs / "a.txt").write_text(docklight_line(frame()))
        self.session.connect(port="COM9")
        self.assertFalse(self.session.watch_dir()[0])

    def test_connecting_discards_replayed_history(self):
        (self.logs / "a.txt").write_text(docklight_line(frame()))
        self.session.watch_dir()
        self.assertTrue(wait_until(lambda: self.packets))
        self.session.connect(port="COM9")
        self.assertEqual(self.session.cards(), [])
        self.assertEqual(self.session.status()["mode"], "LIVE (serial:COM9)")

    def test_startup_replays_existing_logs(self):
        (self.logs / "a.txt").write_text(docklight_line(frame(addr=4)))
        self.session.startup()
        self.assertTrue(wait_until(lambda: self.packets))


class LoggerTest(SessionCase):
    def test_txt_round_trips_through_the_reader(self):
        self.session.connect(port="COM9")
        self.session.start_log()
        path = self.session.logger.log_path()
        self.serial.rx_callback(b"\x01" + frame(addr=6), TS)
        self.session.stop_log()
        text = path.read_text(encoding="utf-8")
        self.assertEqual(path.name, f"{path.parent.name}.txt")
        self.assertRegex(path.name, r"^DLB_COM9_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}_UTC[+-]\d{4}\.txt$")
        started = json.loads((path.parent / "session.json").read_text("utf-8"))["start"]
        self.assertIn(f"started {started}", text)                              # one clock read [A3-004]
        self.assertIn("  |  DLB Status Packet  |  addr=6", text)
        self.assertIn("gun=CHARGING", text)
        self.assertEqual(self.session.logger.entry_count, 2)

        self.session.disconnect()
        self.session.clear()
        self.packets.clear()
        self.session.settings.set("watch_folder", str(path.parent))            # replay our own log
        self.session.watch_dir()
        self.assertTrue(wait_until(lambda: self.packets))
        self.assertEqual(self.packets[0]["addr"], 6)

    def test_csv(self):
        self.session.update_settings({"log_format": "CSV"})
        self.session.update_settings({"mode": "send_receive"})
        self.session.connect(port="COM9")
        self.session.start_log()
        path = self.session.logger.log_path()
        cmd = self.session.add_command({"name": "Poll", "data": "AA"})
        self.session.send_command(cmd.id)
        self.serial.rx_callback(frame(addr=6), TS)
        self.session.stop_log()
        with open(path, encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([r["Direction"] for r in rows], ["TX", "RX"])
        self.assertEqual(rows[0]["Decoded"], "{}")
        self.assertEqual(json.loads(rows[1]["Decoded"])["gun"], "CHARGING")

    def test_two_logs_in_one_second_get_different_names(self):
        logger = DataLogger()
        names = []
        for _ in range(2):
            self.assertTrue(logger.start(Session.start("DLB", "COM9"), label="x"))
            names.append(logger.log_path())
            logger.stop()
        self.assertNotEqual(*names)
        self.assertTrue(all(p.name.endswith("_x.txt") for p in names))

    def test_nothing_is_written_when_not_logging(self):
        logger = DataLogger()
        logger.log_raw(TS, "RX", b"\x01")
        self.assertEqual(logger.entry_count, 0)


class RootlineSessionTest(SessionCase):
    """One logging run = one DLB session: {dataRoot}\\DLB\\<YYYY-MM>\\<stem>\\."""

    def status_of(self, folder):
        return json.loads((folder / "session.json").read_text("utf-8"))

    def test_start_stop_completed_and_nothing_in_the_install_folder(self):
        before = snapshot(TOOL_DIR)
        self.session.connect(port="COM9")
        ok, name = self.session.start_log()
        self.assertTrue(ok, name)
        [folder] = sessions(self.root, "DLB")
        self.assertEqual(self.status_of(folder)["status"], "running")
        self.assertEqual(self.status_of(folder)["meta"]["port"], "COM9")
        self.serial.rx_callback(frame(addr=2), TS)
        self.session.stop_log()
        doc = self.status_of(folder)
        self.assertEqual((doc["status"], doc["summary"]["entries"]), ("completed", 1))
        self.assertEqual([e["status"] for e in read_index(self.root)], ["completed"])
        self.assertEqual(snapshot(TOOL_DIR), before)

    def test_disconnect_completes_and_a_lost_port_fails(self):
        self.session.connect(port="COM9")
        self.session.start_log()
        self.session.disconnect()
        self.session.connect(port="COM9")
        self.session.start_log()
        self.serial.error_callback("COM9: device removed")
        first, second = sessions(self.root, "DLB")
        self.assertEqual(self.status_of(first)["status"], "completed")
        doc = self.status_of(second)
        self.assertEqual((doc["status"], doc["summary"]["reason"]), ("failed", "COM9: device removed"))

    def test_shutdown_aborts(self):
        self.session.start_log()
        self.session.shutdown()
        [folder] = sessions(self.root, "DLB")
        self.assertEqual(self.status_of(folder)["status"], "aborted")

    def test_no_data_folder_no_log(self):
        rl_config.save({**rl_config.load(), "dataRoot": None})
        ok, message = self.session.start_log()
        self.assertFalse(ok)
        self.assertEqual(self.session.last_log_error, DATA_ROOT_NOT_SET)
        self.assertFalse(self.session.logger.is_logging)
        self.assertEqual(sessions(self.root, "DLB"), [])

    def test_write_error_shows_logging_failed_and_fails_the_session(self):
        class Broken:
            def write(self, text):
                raise OSError(28, "No space left on device")

            def flush(self):
                pass

            def close(self):
                pass

        self.session.connect(port="COM9")
        self.session.start_log()
        self.session.logger._out._fh = Broken()
        self.serial.rx_callback(frame(addr=2), TS)
        self.assertTrue(wait_until(lambda: self.session.status()["log_error"]))
        self.assertIn("LOGGING FAILED: No space left on device", self.session.status()["log_error"])
        folder = self.session.run.dir
        self.session.stop_log()
        self.assertEqual(self.status_of(folder)["status"], "failed")

    def test_label_is_added_to_the_file_name(self):
        self.session.update_settings({"log_filename": "site A"})
        self.session.start_log()
        self.assertTrue(self.session.logger.log_filename().endswith("_site-A.txt"))


class SchedulerTest(unittest.TestCase):
    def test_checksum_appended_big_endian(self):
        cmd = Command("x", data="AA BB CC 01", use_checksum=True)
        self.assertEqual(cmd.to_bytes(), bytes.fromhex("AABBCC01 0232"))

    def test_ascii(self):
        self.assertEqual(Command("x", fmt="ASCII", data="abé").to_bytes(), b"ab?")

    def test_invalid_commands_are_refused(self):
        for values in ({"name": "", "data": "AA"}, {"name": "x", "data": "ZZ"}, {"name": "x", "data": ""},
                       {"name": "x", "data": "AA", "interval": -1}, {"name": "x", "data": "AA", "interval": "soon"},
                       {"name": "x", "data": "AA", "fmt": "BIN"}):
            with self.assertRaises(ValueError, msg=str(values)):
                Command.from_dict(values)

    def test_update_restarts_a_running_command(self):
        sent = []
        scheduler = CommandScheduler(lambda data: sent.append(data) or True)
        self.addCleanup(scheduler.stop_all)
        scheduler.add(Command("x", data="01", interval=30, id="a"))
        scheduler.start_periodic("a")
        scheduler.update(Command("x", data="02", interval=0.02, id="a"))
        self.assertTrue(scheduler.is_periodic("a"))
        self.assertTrue(wait_until(lambda: sent))
        self.assertEqual(sent[0], b"\x02")

    def test_no_interval_cannot_run_periodically(self):
        scheduler = CommandScheduler(lambda data: True)
        scheduler.add(Command("x", data="01", id="a"))
        self.assertFalse(scheduler.start_periodic("a"))

    def test_stop_ends_the_chain(self):
        sent = []
        scheduler = CommandScheduler(lambda data: sent.append(data) or True)
        scheduler.add(Command("x", data="01", interval=0.01, id="a"))
        scheduler.start_periodic("a")
        self.assertTrue(wait_until(lambda: len(sent) >= 2))
        scheduler.stop_periodic("a")
        time.sleep(0.03)
        count = len(sent)
        time.sleep(0.06)
        self.assertEqual(len(sent), count)

    def test_saved_list_skips_invalid_entries(self):
        scheduler = CommandScheduler(lambda data: True)
        scheduler.from_list([{"name": "ok", "data": "01"}, {"name": "bad", "data": "XY"}, "junk"])
        self.assertEqual([c["name"] for c in scheduler.to_list()], ["ok"])


class SettingsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "settings.json"

    def test_corrupted_file_gives_defaults(self):
        self.path.write_text("{nope")
        self.assertEqual(SettingsManager(self.path).load().get("baud"), 115200)

    def test_unknown_and_invalid_keys_are_ignored_on_load(self):
        self.path.write_text(json.dumps({"baud": 9600, "new_key": 1, "parity": "Nope"}))
        settings = SettingsManager(self.path).load()
        self.assertEqual((settings.get("baud"), settings.get("parity")), (9600, "None"))
        self.assertIsNone(settings.get("new_key"))

    def test_old_settings_log_folder_becomes_the_watch_folder(self):
        self.path.write_text(json.dumps({"log_folder": "E:\\Docklight", "log_filename": "dlb_log"}))
        settings = SettingsManager(self.path).load()
        self.assertEqual(settings.watch_folder(), Path("E:\\Docklight"))
        self.assertEqual(settings.get("log_filename"), "")
        self.assertIsNone(settings.get("log_folder"))

    def test_no_watch_folder_no_fallback(self):
        self.assertIsNone(SettingsManager(self.path).load().watch_folder())

    def test_config_json_and_one_time_migration(self):
        import settings_manager
        from unittest import mock
        with temp_rootline(self.path.parent), \
                mock.patch.object(settings_manager, "OLD_SETTINGS_FILE", self.path):
            self.path.write_text(json.dumps({"baud": 9600, "log_folder": "E:\\Docklight"}))
            settings = SettingsManager().load()
            self.assertEqual((settings.get("baud"), settings.watch_folder()), (9600, Path("E:\\Docklight")))
            self.assertFalse(self.path.exists())                               # renamed *.migrated
            settings.set("baud", 19200)
            self.assertTrue(settings.save())
            self.assertEqual(rl_config.tool_settings("DLB")["baud"], 19200)


if __name__ == "__main__":
    unittest.main()
