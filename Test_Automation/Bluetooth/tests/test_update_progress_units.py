"""Units of the progress line in Software Update.

Runs against a private config folder (rootline_common.testing): the real %APPDATA%\\Rootline is
never touched.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402
from rootline_common import config as rl_config  # noqa: E402
from rootline_common import testing  # noqa: E402

from ble_ate import config, rootline  # noqa: E402
from ble_ate.ui import update_dialog  # noqa: E402
from ble_ate.ui.update_dialog import UpdateDialog, format_progress, format_rate, format_sizes  # noqa: E402

SENT, TOTAL = 451_800, 743_064


class FormatTest(unittest.TestCase):
    def test_sizes(self) -> None:
        self.assertEqual(format_sizes(SENT, TOTAL, "bytes"), "451,800 / 743,064 bytes")
        self.assertEqual(format_sizes(SENT, TOTAL, "KB"), "441.2 / 725.6 KB")
        self.assertEqual(format_sizes(SENT, TOTAL, "MB"), "0.43 / 0.71 MB")

    def test_rates(self) -> None:
        rate = 6144.0  # bytes per second
        self.assertEqual(format_rate(rate, "KB/s"), "6.0 KB/s")
        self.assertEqual(format_rate(rate, "kbit/s"), "49.2 kbit/s")
        self.assertEqual(format_rate(rate, "B/s"), "6,144 B/s")
        self.assertEqual(format_rate(rate, "nonsense"), "6.0 KB/s")

    def test_the_default_line_is_unchanged(self) -> None:
        self.assertEqual(config.OTA_PROGRESS_SIZE_UNIT, "bytes")
        self.assertEqual(config.OTA_PROGRESS_RATE_UNIT, "KB/s")
        self.assertEqual(format_progress(SENT, TOTAL, 73.0, "bytes", "KB/s"),
                         "451,800 / 743,064 bytes  ·  6.0 KB/s  ·  elapsed 1:13  ·  left 0:47")

    def test_other_units_keep_elapsed_and_left(self) -> None:
        self.assertEqual(format_progress(SENT, TOTAL, 73.0, "KB", "kbit/s"),
                         "441.2 / 725.6 KB  ·  49.5 kbit/s  ·  elapsed 1:13  ·  left 0:47")

    def test_nothing_sent_yet(self) -> None:
        self.assertEqual(format_progress(0, TOTAL, 0.0, "MB", "B/s"),
                         "0.00 / 0.71 MB  ·  0 B/s  ·  elapsed 0:00  ·  left 0:00")


class DialogUnitsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._rl = testing.temp_rootline(self._tmp.name)
        self._rl.__enter__()

    def tearDown(self) -> None:
        self._rl.__exit__(None, None, None)
        self._tmp.cleanup()

    def test_defaults_come_from_config(self) -> None:
        dialog = UpdateDialog()
        self.assertEqual((dialog.size_unit, dialog.rate_unit), ("bytes", "KB/s"))
        with mock.patch.multiple(config, OTA_PROGRESS_SIZE_UNIT="MB", OTA_PROGRESS_RATE_UNIT="kbit/s"):
            dialog = UpdateDialog()
        self.assertEqual((dialog.size_unit, dialog.rate_unit), ("MB", "kbit/s"))

    def test_a_change_redraws_the_line_and_is_saved_per_window(self) -> None:
        dialog = UpdateDialog()
        dialog.on_started(TOTAL, 248)
        # The speed clock starts at the first data packet (progress 0), not at Start: the 20 s of
        # mode / arm / handshake must not count.
        with mock.patch.object(update_dialog.time, "monotonic", return_value=dialog._started_at + 20.0):
            dialog.on_progress(0, TOTAL)
        with mock.patch.object(update_dialog.time, "monotonic", return_value=dialog._started_at + 93.0):
            dialog.on_progress(SENT, TOTAL)
        self.assertEqual(dialog._rate.text(),
                         "451,800 / 743,064 bytes  ·  6.0 KB/s  ·  elapsed 1:13  ·  left 0:47")
        dialog._size_unit.setCurrentIndex(dialog._size_unit.findData("KB"))
        dialog._rate_unit.setCurrentIndex(dialog._rate_unit.findData("kbit/s"))
        self.assertEqual(dialog._rate.text(),
                         "441.2 / 725.6 KB  ·  49.5 kbit/s  ·  elapsed 1:13  ·  left 0:47")
        saved = rl_config.tool_settings(rootline.CODE)
        self.assertEqual(saved["software_update_units"], {"size": "KB", "rate": "kbit/s"})
        reopened = UpdateDialog()
        self.assertEqual((reopened.size_unit, reopened.rate_unit), ("KB", "kbit/s"))

    def test_a_bad_saved_value_falls_back_to_config(self) -> None:
        rootline.save_settings("software_update_units", {"size": "GB", "rate": 5})
        dialog = UpdateDialog()
        self.assertEqual((dialog.size_unit, dialog.rate_unit), ("bytes", "KB/s"))

    def test_before_a_transfer_the_line_is_not_redrawn(self) -> None:
        dialog = UpdateDialog()
        dialog.on_started(TOTAL, 248)
        before = dialog._rate.text()
        dialog._size_unit.setCurrentIndex(dialog._size_unit.findData("MB"))
        self.assertEqual(dialog._rate.text(), before)


if __name__ == "__main__":
    unittest.main()
