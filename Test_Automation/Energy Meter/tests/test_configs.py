"""Meter configuration files: the shipped maps, and the validator's refusals."""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from energy_meter.config import loader  # noqa: E402

CONFIGS = {c.key: c for c in loader.load_all()}


def reg_of(key: str, parameter: str) -> loader.Register:
    return next(r for r in CONFIGS[key].registers if r.parameter == parameter)


class ShippedConfigs(unittest.TestCase):
    def test_every_target_model_has_a_file(self) -> None:
        self.assertEqual(sorted(CONFIGS), ["carlo_gavazzi/EM112", "carlo_gavazzi/EM340", "carlo_gavazzi/EM530",
                                           "carlo_gavazzi/EM540", "selec/EM2M-1P-C-100A", "selec/EM4M-3P-C-100A",
                                           "selec/MFM376", "selec/MFM383A", "selec/MFM384-C-CU", "selec/MFM384-C-CU-MID"])

    def test_no_file_has_errors(self) -> None:
        for key, cfg in CONFIGS.items():
            self.assertEqual(cfg.errors, (), key)

    def test_only_verified_maps_are_usable(self) -> None:
        usable = sorted(k for k, c in CONFIGS.items() if c.usable)
        self.assertEqual(usable, ["carlo_gavazzi/EM112", "carlo_gavazzi/EM340", "carlo_gavazzi/EM530",
                                  "carlo_gavazzi/EM540", "selec/EM2M-1P-C-100A", "selec/MFM384-C-CU-MID"])
        for key in ("selec/MFM376", "selec/MFM383A", "selec/MFM384-C-CU", "selec/EM4M-3P-C-100A"):
            self.assertIn("not verified", CONFIGS[key].why_not_usable)
        # unverified maps with registers can be checked on hardware; empty templates can't
        self.assertTrue(CONFIGS["selec/EM4M-3P-C-100A"].testable)
        self.assertFalse(CONFIGS["selec/MFM383A"].testable)

    def test_em112_against_its_protocol(self) -> None:
        # EM100/ET100 protocol rev 2.14, Table 2.4-1
        key = "carlo_gavazzi/EM112"
        self.assertEqual([(reg_of(key, p).address, reg_of(key, p).layout.data_type, reg_of(key, p).scaling_factor)
                          for p in ("voltage_r", "current_r", "active_power", "power_factor", "frequency",
                                    "energy_active_import", "energy_active_export")],
                         [(0x00, "int32", 0.1), (0x02, "int32", 0.001), (0x04, "int32", 0.1), (0x0E, "int16", 0.001),
                          (0x0F, "int16", 0.1), (0x10, "int32", 0.1), (0x20, "int32", 0.1)])
        self.assertEqual(reg_of(key, "voltage_r").layout.word_order, "little")
        self.assertEqual(CONFIGS[key].overflow_value, 0x7FFFFFFF)

    def test_selec_em2m_and_em4m_against_their_manuals(self) -> None:
        # EM2M OP639-V03 page 2 (Float (Swapped)); EM4M-MID OP3170-V01 page 2
        em2m = "selec/EM2M-1P-C-100A"
        self.assertEqual([reg_of(em2m, p).address for p in ("energy_active_import", "active_power", "voltage_r",
                                                            "current_r", "power_factor", "frequency")],
                         [0x02, 0x0E, 0x14, 0x16, 0x18, 0x1A])
        self.assertFalse(reg_of(em2m, "active_power").unit_confirmed)       # unit not printed in the list
        self.assertTrue(reg_of(em2m, "voltage_r").unit_confirmed)
        em4m = "selec/EM4M-3P-C-100A"
        self.assertEqual(reg_of(em4m, "reactive_power_r").address, 0x1E)    # kVAr before kVA on the EM4M
        self.assertEqual(reg_of(em4m, "apparent_power_r").address, 0x24)
        self.assertEqual(reg_of(em4m, "energy_active_import").address, 0x58)
        self.assertNotIn("current_n", CONFIGS[em4m].supported())

    def test_verified_maps_name_their_source(self) -> None:
        for cfg in CONFIGS.values():
            if cfg.verified:
                self.assertTrue(cfg.verification.get("source") and cfg.verification.get("urls"), cfg.key)

    def test_spot_checks_against_the_documents(self) -> None:
        # EM530/EM540 protocol V1.9 Table 4.1 and EM300 rev 2.13 Table 2.4-1
        for key in ("carlo_gavazzi/EM540", "carlo_gavazzi/EM530", "carlo_gavazzi/EM340"):
            v = reg_of(key, "voltage_r")
            self.assertEqual((v.address, v.layout.data_type, v.layout.word_order, v.scaling_factor), (0, "int32", "little", 0.1))
            hz = reg_of(key, "frequency")
            self.assertEqual((hz.address, hz.layout.data_type, hz.scaling_factor), (0x33, "int16", 0.1))
            self.assertEqual(reg_of(key, "energy_active_export").address, 0x4E)
            self.assertEqual(CONFIGS[key].max_registers_per_read, 20)
        self.assertFalse(reg_of("carlo_gavazzi/EM340", "current_n").available)      # "only ET series and EM330"
        self.assertTrue(reg_of("carlo_gavazzi/EM540", "current_n").available)
        # Selec OP800-V01 page 5: float, 2 registers, LSB register at the lower address
        kw = reg_of("selec/MFM384-C-CU-MID", "active_power")
        self.assertEqual((kw.address, kw.layout.data_type, kw.layout.word_order, kw.unit), (0x2A, "float32", "little", "kW"))
        self.assertEqual(reg_of("selec/MFM384-C-CU-MID", "energy_active_import").address, 0x60)
        self.assertEqual(reg_of("selec/MFM384-C-CU-MID", "current_n").address, 0x7A)

    def test_documented_defaults(self) -> None:
        for cfg in CONFIGS.values():
            c = cfg.communication
            self.assertEqual((c.baudrate, c.slave_id, c.parity, c.stopbits), (9600, 1, "N", 1), cfg.key)


class Validation(unittest.TestCase):
    def setUp(self) -> None:
        self.good = json.loads(CONFIGS["carlo_gavazzi/EM540"].path.read_text(encoding="utf-8"))

    def errors(self, doc) -> str:
        return " | ".join(loader.parse(doc).errors)

    def mutate(self, **reg_changes):
        doc = copy.deepcopy(self.good)
        doc["registers"][0].update(reg_changes)
        return self.errors(doc)

    def test_good_file(self) -> None:
        self.assertEqual(self.errors(self.good), "")

    def test_missing_fields(self) -> None:
        doc = copy.deepcopy(self.good)
        del doc["limits"]
        del doc["registers"][0]["data_type"]
        e = self.errors(doc)
        self.assertIn("Missing field 'limits'", e)
        self.assertIn("lacks data_type", e)

    def test_register_problems(self) -> None:
        self.assertIn("not one of", self.mutate(data_type="int24"))
        self.assertIn("needs 2 register", self.mutate(register_count=1))
        self.assertIn("outside 0x0000-0xFFFF", self.mutate(address="0xFFFF"))
        self.assertIn("function code 6", self.mutate(function_code=6))
        self.assertIn("does not match function code", self.mutate(register_type="holding"))
        self.assertIn("'big' or 'little'", self.mutate(word_order="middle"))
        self.assertIn("non-zero", self.mutate(scaling_factor=0))
        self.assertIn("can't be converted", self.mutate(unit="kWh"))
        self.assertIn("unknown parameter", self.mutate(parameter="voltage_x"))
        self.assertIn("exceed max_registers_per_read", self.errors({**self.good, "limits": {**self.good["limits"],
                                                                                           "max_registers_per_read": 1}}))

    def test_duplicates(self) -> None:
        doc = copy.deepcopy(self.good)
        doc["registers"][1]["parameter"] = doc["registers"][0]["parameter"]
        self.assertIn("used twice", self.errors(doc))

    def test_communication_defaults(self) -> None:
        doc = copy.deepcopy(self.good)
        doc["default_communication"].update(baudrate=12345, parity="X", slave_id=0)
        e = self.errors(doc)
        self.assertIn("Baud rate 12345", e)
        self.assertIn("Parity", e)
        self.assertIn("Slave ID", e)

    def test_verified_needs_a_source(self) -> None:
        doc = copy.deepcopy(self.good)
        doc["verification"]["source"] = ""
        self.assertIn("source document", self.errors(doc))

    def test_unreadable_and_invalid_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "acme").mkdir()
            (root / "acme" / "Broken.json").write_text("{ not json", encoding="utf-8")
            (root / "acme" / "Bad.json").write_text(json.dumps({**self.good, "registers": "x"}), encoding="utf-8")
            loaded = {c.model: c for c in loader.load_all(root)}
            self.assertIn("Cannot read Broken.json", loaded["Broken"].errors[0])
            self.assertFalse(loaded["Broken"].usable)
            self.assertFalse(loaded["EM540"].usable)          # the 'Bad' file keeps its model name
            self.assertIn("'registers' must be a list", " ".join(loaded["EM540"].errors))


if __name__ == "__main__":
    unittest.main()
