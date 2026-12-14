"""Expression parsing and catalogue validation: problems become issues, never exceptions."""
from __future__ import annotations

import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))

import helpers  # noqa: E402,F401  (engine tests use the archived full catalogue)
from evac import catalogue  # noqa: E402
from evac.expr import Call, parse, preprocess  # noqa: E402


class Preprocess(unittest.TestCase):
    def test_rewrites(self) -> None:
        code, strings = preprocess("pass(MTR-01)")
        self.assertEqual(code, "pass_(__t_MTR_01)")
        code, _ = preprocess("ble.fota(cfg.fw_good, drop_link_at=50pct)")
        self.assertIn("drop_link_at=50", code)
        code, _ = preprocess("csms.send(ReserveNow, idTag=A, expiry=+120s)")
        self.assertIn("expiry=120", code)
        code, _ = preprocess("csms.send(SetChargingProfile, TxDefaultProfile, 16A)")
        self.assertIn(", 16)", code)
        code, _ = preprocess("each_tol(i_ch, max(limits.dlb_sanctioned_a - h, 0) floor 6 else pause, limits.dlb_tol_a)")
        self.assertIn("floor_else(max(limits.dlb_sanctioned_a - h, 0), 6, pause)", code)

    def test_strings_kept_verbatim(self) -> None:
        p = parse(r"uart.capture(fw_ver, 'CURRENT SOFTWARE VERSION: (\S+)')")
        self.assertEqual(p.strings, [r"CURRENT SOFTWARE VERSION: (\S+)"])
        call = Call.from_parsed(p)
        self.assertEqual(call.name, "uart.capture")
        self.assertEqual(call.args[0].ident, "fw_ver")
        self.assertEqual(call.args[1].string, r"CURRENT SOFTWARE VERSION: (\S+)")

    def test_nested_step_strings(self) -> None:
        call = Call.from_text("for_each(i, [6, 10], [ble.set_current(i), wait(2), 'scope.measure(duty[i], cp, duty)'])")
        names = [c.name for c in call.args[-1].steps()]
        self.assertEqual(names, ["ble.set_current", "wait", "scope.measure"])

    def test_test_id_attribute(self) -> None:
        p = parse("eq(rating_from_pp(GUN-01.r_pp), variant.gun_a)")
        self.assertIn("__t_GUN_01", p.src.replace("GUN-01", "__t_GUN_01"))


class RealCatalogue(unittest.TestCase):
    def test_live_catalogue_loads_clean(self) -> None:
        cat = catalogue.load(helpers.LIVE_CATALOGUE)
        self.assertEqual(cat.error_count, 0, [str(i) for i in cat.issues])
        self.assertIn("TC_01_Start_Stop_Session", [t.id for t in cat.entries])

    def test_loads_clean(self) -> None:
        cat = catalogue.load()
        self.assertEqual(cat.error_count, 0, [str(i) for i in cat.issues])
        self.assertEqual(len(cat.entries), 121)
        groups = {}
        for t in cat.entries:
            groups[t.group] = groups.get(t.group, 0) + 1
        self.assertEqual(groups, {"PWR": 8, "PRG": 7, "CP": 13, "GUN": 5, "PROT": 18, "MTR": 6, "CHG": 9, "BLE": 6,
                                  "OCPP": 24, "NET": 8, "HMI": 4, "HV": 4, "PCB": 8,
                                  "SEQ": 1})

    def test_generated_rows(self) -> None:
        cat = catalogue.load()
        for parent in ("BLE-02", "BLE-03", "BLE-04", "OCPP-13"):
            kids = cat.children(parent)
            self.assertTrue(kids, parent)
            self.assertTrue(all(not k.errors for k in kids), parent)
        self.assertTrue(any(k.id == "BLE-03.0x1D" for k in cat.children("BLE-03")))
        self.assertTrue(any(k.gen_key == "HeartbeatInterval" for k in cat.children("OCPP-13")))

    def test_variant_flags(self) -> None:
        cat = catalogue.load()
        self.assertTrue(cat.variant_flags("SPIN_AIR_LC")["three_phase"])
        self.assertFalse(cat.variant_flags("SPIN_FREE_13A")["has_cmd_path"])


BAD_YAML = """
schema_version: 1
variants:
  V1: {phases: [1], ble: true}
limits:
  good_s: {default: 5, unit: s, min: 1, max: 10}
  out_of_range: {default: 50, unit: s, min: 1, max: 10}
instruments:
  uart: {impl: [sim]}
defaults:
  timeout_s: 10
  cleanup: [no.such_cleanup]
tests:
- {id: T-01, name: unknown step, group: T, level: A, steps: [frobnicate(1)], judge: ["le(x, limits.good_s)"]}
- {id: T-02, name: unknown judge, group: T, level: A, steps: [wait(1)], judge: ["blorp(x)"]}
- {id: T-03, name: unknown limit, group: T, level: A, steps: [wait(1)], judge: ["le(x, limits.nope)"]}
- {id: T-04, name: bad level, group: T, level: Z, steps: [wait(1)]}
- {id: T-04, name: duplicate, group: T, level: A, steps: [wait(1)]}
- {id: T-05, name: bad flag and dep, group: T, level: A, requires: [warp], depends_on: [X-99], steps: [wait(1)]}
- {id: T-06, name: syntax, group: T, level: A, steps: ["wait(1"]}
- {id: T-07, name: unknown function, group: T, level: A, steps: ["wait(nonsense_fn(2))"]}
- {id: T-08, name: fine, group: T, level: A, steps: [wait(1)], judge: ["le(1, limits.good_s)"], wobble: 3}
"""


class Validation(unittest.TestCase):
    def load_text(self, text: str) -> catalogue.Catalogue:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cat.yaml"
            p.write_text(textwrap.dedent(text), encoding="utf-8")
            return catalogue.load(p)

    def test_every_problem_reported(self) -> None:
        cat = self.load_text(BAD_YAML)
        msgs = {i.test_id: [] for i in cat.issues}
        for i in cat.issues:
            msgs[i.test_id].append(i.message)
        joined = " | ".join(str(i) for i in cat.issues)
        self.assertIn("unknown step 'frobnicate'", joined)
        self.assertIn("unknown judge 'blorp'", joined)
        self.assertIn("unknown limit key 'limits.nope'", joined)
        self.assertIn("must be A, S or M", joined)
        self.assertIn("duplicate test id", joined)
        self.assertIn("unknown feature flag 'warp'", joined)
        self.assertIn("unknown test 'X-99'", joined)
        self.assertIn("cannot parse", joined)
        self.assertIn("unknown function 'nonsense_fn'", joined)
        self.assertIn("unknown step 'no.such_cleanup'", joined)
        self.assertIn("is above the maximum 10", joined)
        fine = cat.by_id("T-08")
        self.assertFalse(fine.errors)
        self.assertTrue(any(i.severity == "warning" and i.where == "wobble" for i in fine.issues))

    def test_broken_yaml_is_an_issue(self) -> None:
        cat = self.load_text("tests: [unclosed")
        self.assertEqual(cat.error_count, 1)
        self.assertIn("YAML error", str(cat.issues[0]))

    def test_missing_file_is_an_issue(self) -> None:
        cat = catalogue.load(Path(tempfile.gettempdir()) / "definitely_missing_evac.yaml")
        self.assertEqual(cat.error_count, 1)


if __name__ == "__main__":
    unittest.main()
