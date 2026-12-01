"""BLE Command Function registry loader (spec Section 10, items 2, 3 and 8)."""
from __future__ import annotations

import copy
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ble_ate.command_function import registry  # noqa: E402

SPEC = ROOT / "BLE_Command_Function_Implementation_Spec.md"


def appendix_a() -> list[tuple[str, str, int]]:
    """(category_id, title, count) rows of the spec's Appendix A table."""
    text = SPEC.read_text(encoding="utf-8")
    block = text.split("## Appendix A", 1)[1].split("## Appendix B", 1)[0]
    return [(m.group(1), m.group(2).strip(), int(m.group(3)))
            for m in re.finditer(r"^\|\s*\d+\s*\|\s*(G\d\d)\s*\|\s*(.+?)\s*\|\s*(\d+)\s*\|$", block, re.M)]


class RegistryFile(unittest.TestCase):
    def setUp(self) -> None:
        self.reg = registry.load()

    def test_231_records_unique_ids(self) -> None:
        ids = [c.id for c in self.reg.commands]
        self.assertEqual(len(ids), 231)
        self.assertEqual(len(set(ids)), 231)

    @unittest.skipUnless(SPEC.is_file(), "spec file not present")
    def test_json_is_appendix_b_verbatim(self) -> None:
        spec = SPEC.read_text(encoding="utf-8")
        block = re.search(r"## Appendix B.*?```json\n(.*?)\n```", spec, re.S).group(1)
        self.assertEqual(registry.REGISTRY_FILE.read_text(encoding="utf-8"), block + "\n")

    @unittest.skipUnless(SPEC.is_file(), "spec file not present")
    def test_twenty_categories_in_appendix_a_order(self) -> None:
        expected = appendix_a()
        self.assertEqual(len(expected), 20)
        got = [(c.id, c.title, len(c.commands)) for c in self.reg.categories]
        self.assertEqual(got, expected)

    def test_every_record_in_exactly_one_category(self) -> None:
        listed = [c.id for cat in self.reg.categories for c in cat.commands]
        self.assertEqual(sorted(listed), sorted(c.id for c in self.reg.commands))

    def test_shared_codes_use_the_registry_id_as_label(self) -> None:
        labels = {c.label for c in self.reg.commands}
        self.assertEqual(len(labels), 231)
        self.assertEqual(self.reg.by_id("0x95 (D3 0x02)").label, "0x95 (D3 0x02) TRACK MODEL K (I^2 coefficient)")
        self.assertEqual(self.reg.by_code(0x95, 0x03).id, "0x95 (D3 0x02)")
        self.assertEqual(self.reg.by_code(0x0A).id, "0x0A")

    def test_counts_by_state(self) -> None:
        states = [c.ui_state for c in self.reg.commands]
        self.assertEqual((states.count("active"), states.count("echo_only"), states.count("hidden_other_model")),
                         (180, 21, 30))

    def test_null_fields_read_not_specified(self) -> None:
        command = self.reg.by_id("0x01")
        self.assertEqual(command.text("range_default"), registry.NOT_SPECIFIED)
        self.assertEqual(command.text("unit"), "Precision 100")


class SubIndices(unittest.TestCase):
    def setUp(self) -> None:
        self.reg = registry.load()

    def subs(self, cid: str) -> tuple[list[int], list[int]]:
        c = self.reg.by_id(cid)
        return [o.value for o in c.get_options], [o.value for o in c.set_options]

    def test_patterns(self) -> None:
        self.assertEqual(self.subs("0x10"), ([0x00], [0x01]))
        self.assertEqual(self.subs("0x04"), ([0x00, 0x10], [0x01, 0x02]))          # High / Low
        self.assertEqual(self.subs("0x39"), ([0x00, 0x10], []))
        self.assertEqual(self.subs("0x4B"), ([0x00, 0x10, 0x20, 0x30], [0x01, 0x11, 0x21, 0x31]))
        self.assertEqual(self.subs("0xAE"), ([0x00, 0x10], []))
        self.assertEqual(self.subs("0xCC"), ([0x00, 0x01, 0x20, 0x30], []))
        self.assertEqual(self.subs("0x63"), ([0x00], list(range(0x01, 0x11))))
        self.assertEqual(self.subs("0x61"), ([0x00], list(range(0x01, 0x09))))
        self.assertEqual(self.subs("0xD6"), ([0x00], list(range(0x01, 0x11))))
        self.assertEqual(self.subs("0x41"), ([], [0x01, 0x02, 0x03, 0x04]))
        self.assertEqual(self.subs("0x3B"), ([], [0x01]))
        self.assertEqual(self.subs("0x94 (D3 0x02)"), ([0x02], [0x03]))
        self.assertEqual(self.subs("0xAD"), ([0x00], [0x01, 0x02]))
        self.assertEqual(self.subs("0x73"), ([], []))                             # D3 not in the sheet

    def test_every_record_parses(self) -> None:
        for command in self.reg.commands:
            for option in command.get_options + command.set_options:
                self.assertTrue(0 <= option.value <= 0xFF, command.id)


class Validation(unittest.TestCase):
    def setUp(self) -> None:
        self.records = json.loads(registry.REGISTRY_FILE.read_text(encoding="utf-8"))

    def test_duplicate_id_rejected(self) -> None:
        records = copy.deepcopy(self.records)
        records[1]["id"] = records[0]["id"]
        with self.assertRaisesRegex(registry.RegistryError, "more than once"):
            registry.build(records)

    def test_wrong_count_rejected(self) -> None:
        with self.assertRaisesRegex(registry.RegistryError, "230 records"):
            registry.build(self.records[:-1])

    def test_missing_key_and_bad_values_rejected(self) -> None:
        records = copy.deepcopy(self.records)
        del records[0]["access_class"]
        records[1]["ui_state"] = "visible"
        with self.assertRaises(registry.RegistryError) as ctx:
            registry.build(records)
        self.assertIn("lacks access_class", str(ctx.exception))
        self.assertIn("unknown ui_state", str(ctx.exception))

    def test_unreadable_file(self) -> None:
        with self.assertRaises(registry.RegistryError):
            registry.load(ROOT / "does-not-exist.json")


if __name__ == "__main__":
    unittest.main()
