"""[AUDIT B2] The web port: --port, then config.json ports.evac, then 5300. main() stops at the
busy-port check, so nothing is bound."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))

import helpers  # noqa: E402,F401
import evac_app  # noqa: E402
from evac import paths  # noqa: E402
from rootline_common import config as rl_config  # noqa: E402
from rootline_common.testing import temp_rootline  # noqa: E402


class WebPortFromConfig(unittest.TestCase):
    def port_used(self, argv: list[str], ports: dict[str, int] | None = None) -> int:
        with tempfile.TemporaryDirectory() as tmp, temp_rootline(tmp):
            if ports:
                cfg = rl_config.load()
                cfg["ports"].update(ports)
                rl_config.save(cfg)
            with mock.patch.object(sys, "argv", ["evac_app.py", *argv]), \
                    mock.patch.object(evac_app, "setup_logging"), \
                    mock.patch.object(paths, "move_out_of_install_folder"), \
                    mock.patch.object(evac_app, "port_taken", return_value=True) as taken:
                self.assertEqual(evac_app.main(), 1)
            return taken.call_args.args[0]

    def test_order(self) -> None:
        self.assertEqual(self.port_used([]), 5300)
        self.assertEqual(self.port_used([], {"evac": 5399}), 5399)
        self.assertEqual(self.port_used(["--port", "5377"], {"evac": 5399}), 5377)


if __name__ == "__main__":
    unittest.main()
