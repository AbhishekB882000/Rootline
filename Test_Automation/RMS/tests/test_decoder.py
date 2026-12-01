import json
from pathlib import Path

import pytest

from decoder.field_map import ALARM1_BITS, ALARM2_BITS, FIELD_MAP
from decoder.field_map_loader import build_field_map
from decoder.packet_decoder import (
    decode_packet,
    flatten_obj,
    section_for,
    sort_key,
)
from decoder.protocol import MESSAGE_TYPES, parse_topic
from decoder.validators import run_validations
from decoder.value_formatter import check_range, fmt_duration, format_value

TOPIC = "rms/dev/ac/DSPIN001|B42F03987C79/status"


class TestFlatten:
    def test_nested(self):
        assert flatten_obj({"51": {"1": {"1": 230}}}) == {"51.1.1": 230}

    def test_style_b_child_holds_its_own_path(self):
        assert flatten_obj({"51.1": {"51.1.1": 230}}) == {"51.1.1": 230}

    def test_arrays_are_indexed(self):
        assert flatten_obj({"a": [1, {"b": 2}]}) == {"a.0": 1, "a.1.b": 2}

    def test_a_similar_prefix_is_not_mistaken_for_style_b(self):
        assert flatten_obj({"51.1": {"51.10": 1}}) == {"51.1.51.10": 1}


def test_keys_sort_numerically_per_segment():
    keys = ["51.1.10", "51.1.9", "51.1.1", "abc"]
    assert sorted(keys, key=sort_key) == ["51.1.1", "51.1.9", "51.1.10", "abc"]


class TestTopic:
    def test_device_topic(self):
        info = parse_topic(TOPIC)
        assert (info.source, info.charger_type) == ("dev", "ac")
        assert (info.serial, info.mac) == ("DSPIN001", "B42F03987C79")
        assert info.direction == "Device → RMS Server"
        assert info.label == "Live Charger Status"
        assert info.known

    def test_server_topic(self):
        info = parse_topic("rms/ser/ac/A|B/trig.stat")
        assert info.direction == "RMS Server → Device"

    def test_unknown_type_keeps_its_name(self):
        info = parse_topic("rms/dev/ac/A|B/new.thing")
        assert not info.known
        assert info.msg_type == "new.thing"

    @pytest.mark.parametrize("topic", ["", "garbage", "rms/dev/ac/nomac/status", None])
    def test_unreadable_topic(self, topic):
        assert not parse_topic(topic).known

    def test_every_documented_type_is_present(self):
        assert len(MESSAGE_TYPES) == 22  # CR-02: cfg.conf appears once


class TestFormatting:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            (230, "230"),
            (230.5, "230.5"),
            (1.23456, "1.2346"),
            (2.5000, "2.5"),
            (0.0, "0"),
        ],
    )
    def test_numbers(self, raw, expected):
        assert format_value({}, raw) == (expected, False)

    def test_numeric_looking_strings_are_kept_exactly(self):
        iccid = "8991000000000000123"
        assert format_value({}, iccid)[0] == iccid
        assert format_value({}, "1.20")[0] == "1.20"

    def test_a_string_can_be_read_as_a_number_when_declared(self):
        assert format_value({"dtype": "float"}, "1.50")[0] == "1.5"
        assert format_value({"dtype": "int"}, "12")[0] == "12"

    def test_a_number_can_be_kept_as_text_when_declared(self):
        assert format_value({"dtype": "str"}, 12)[0] == "12"

    def test_enums(self):
        field = {"enum": {1: "Charging", "5": "FAULT"}}
        assert format_value(field, 1) == ("Charging", True)
        assert format_value(field, "5") == ("FAULT", True)
        assert format_value(field, 9) == ("Unknown (9)", True)
        assert format_value(field, "x") == ("Unknown (x)", True)

    def test_duration_comes_from_a_flag_not_a_key_list(self):  # CR-10
        assert format_value({"duration": True}, 3661)[0] == "01:01:01 (3661 s)"
        assert FIELD_MAP["51.4.2.7.6"]["duration"]
        assert fmt_duration(59) == "00:00:59 (59 s)"

    def test_bool_and_null(self):
        assert format_value({}, True)[0] == "true"
        assert format_value({}, None)[0] == "null"


class TestRange:
    FIELD = {"min": 180.0, "max": 280.0}

    @pytest.mark.parametrize(
        "value,expected",
        [
            (230, "ok"),
            (179.9, "oor"),
            (280.1, "oor"),
            (182, "warn"),
            (278, "warn"),
            (180, "warn"),
            ("230", "ok"),
            ("n/a", "ok"),
            (True, "ok"),
        ],
    )
    def test_values(self, value, expected):
        assert check_range(self.FIELD, value) == expected

    def test_enums_are_never_checked(self):
        assert check_range({"min": 0, "max": 1, "enum": {9: "x"}}, 9) == "ok"

    def test_no_range(self):
        assert check_range({}, 9999) == "ok"

    def test_only_one_limit(self):
        assert check_range({"min": 100}, 99) == "oor"
        assert check_range({"max": 100}, 101) == "oor"
        assert check_range({"max": 100}, 50) == "ok"

    def test_sitting_on_a_single_limit_is_not_a_warning(self):
        # An idle charger's energy and session time are all 0, against "at least 0".
        assert check_range({"min": 0}, 0) == "ok"


class TestRealPackets:
    """Shapes from real captures, with identifying values replaced."""

    @staticmethod
    def load(name):
        path = Path(__file__).parent / "fixtures" / f"{name}.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def decode(self, name, msg_type):
        topic = f"rms/dev/ac/DSPIN001|B42F03987C79/{msg_type}"
        packet = decode_packet(topic, self.load(name), dict(FIELD_MAP))
        return packet, {field["key"]: field for field in packet["fields"]}

    @pytest.mark.parametrize(
        "name,msg_type,count",
        # The workbook's 37 and 21, less the timestamp, which is envelope.
        [("status", "status", 36), ("sysinfo", "sysinfo.conf", 20)],
    )
    def test_every_key_is_named(self, name, msg_type, count):
        packet, _ = self.decode(name, msg_type)
        check = packet["validation"]
        assert check["unknown_keys"] == []
        assert check["total_raw"] == count
        assert check["lossless"] and check["fully_mapped"]

    def test_every_settings_key_is_named(self):
        packet, _ = self.decode("settings", "cfg.conf")
        assert packet["validation"]["unknown_keys"] == []
        assert packet["validation"]["lossless"]

    def test_a_real_status_packet_raises_no_false_problems(self):
        packet, _ = self.decode("status", "status")
        assert packet["errors"] == []
        assert packet["warnings"] == []

    def test_a_real_settings_packet_raises_no_false_problems(self):
        # L1 Voltage Gain is about 625000000 and isn't a phase voltage.
        packet, _ = self.decode("settings", "cfg.conf")
        assert packet["errors"] == []
        assert not any("Voltage Gain" in warning for warning in packet["warnings"])

    def test_values_read_as_the_captures_decode_them(self):
        _, status = self.decode("status", "status")
        assert status["51.4.2.3.1"]["displayed"] == "Charging"
        assert status["51.4.2.7.1"]["displayed"] == "Ongoing"
        assert status["51.4.2.7.6"]["displayed"] == "00:01:38 (98 s)"
        assert status["51.4.2.7.2"]["displayed"] == "1012799775"
        assert status["51.3.2"]["value"] == 16384
        _, sysinfo = self.decode("sysinfo", "sysinfo.conf")
        assert sysinfo["53.1.2"]["displayed"] == "V35.43.0.16"
        assert sysinfo["53.1.7"]["displayed"] == "Three Phase"
        assert sysinfo["53.1.11"]["displayed"] == "Plug and Play"
        assert sysinfo["53.5.2.1.1"]["section"] == "Per-Connector Configuration"
        _, settings = self.decode("settings", "cfg.conf")
        assert settings["52.1.5.1.1"]["name"] == "Grid Fail"
        assert settings["52.2.2.1"]["section"] == "Threshold Settings"
        assert settings["52.3.4.3"]["displayed"] == "8883"

    def test_the_reset_key_cannot_be_edited_like_a_setting(self):
        _, settings = self.decode("settings", "cfg.conf")
        assert settings["52.1.1.1"]["read_only"]
        assert settings["52.1.1.1"]["enum"][2] == "Factory Config Restore"

    def test_alarm_bits_line_up_with_their_settings(self):
        # Register 2 starts at setting 26, so the capture's bit 14 is setting 40.
        byte, bit, name = next(
            entry for entry in ALARM2_BITS if entry[0] * 8 + entry[1] == 14
        )
        assert name == "LoRa Fault"
        assert FIELD_MAP["52.1.5.2.40"]["name"] == "LoRa Module Fault"

    @pytest.mark.parametrize(
        "name, mask",
        [("Track Temp Derate", 0x00040000), ("Track Temp Recovery", 0x00080000)],
    )
    def test_track_temp_bits_match_their_register_masks(self, name, mask):
        byte, bit = next(
            entry[:2] for entry in ALARM1_BITS if entry[2] == name
        )
        assert 1 << (byte * 8 + bit) == mask


class TestDecodePacket:
    def fields(self):
        return dict(FIELD_MAP)

    def test_a_status_packet(self):
        payload = json.dumps(
            {
                "SN": "DSPIN001",
                "MAC": "B42F03987C79",
                "timestamp": "2026-11-03T14:22:31Z",
                "proto_ver": 1,
                "51": {"1": {"1": 230, "16": 7}},
            }
        )
        packet = decode_packet(TOPIC, payload, self.fields())
        assert packet["meta"]["SN"] == "DSPIN001"
        by_key = {field["key"]: field for field in packet["fields"]}
        assert set(by_key) == {"51.1.1", "51.1.16"}
        assert by_key["51.1.1"]["name"] == "L1 Phase Voltage"
        assert by_key["51.1.1"]["section"] == "System Status Parameters"
        assert by_key["51.1.16"]["confidence"] == "unknown"
        check = packet["validation"]
        assert check["total_raw"] == check["flattened"] == 2
        assert check["mapped"] == 1 and check["unknown_keys"] == ["51.1.16"]
        assert check["lossless"] and not check["fully_mapped"]
        assert packet["warnings"] == [] and packet["errors"] == []

    def test_mismatched_identity_warns(self):
        payload = {"SN": "OTHER", "MAC": "00:11:22:33:44:55", "51": {"1": {"1": 230}}}
        warnings = decode_packet(TOPIC, payload, self.fields())["warnings"]
        assert any("OTHER" in warning for warning in warnings)
        assert any("00:11:22:33:44:55" in warning for warning in warnings)

    def test_a_mac_written_with_colons_still_matches(self):
        payload = {"MAC": "B4:2F:03:98:7C:79"}
        assert decode_packet(TOPIC, payload, self.fields())["warnings"] == []

    def test_repeated_keys_are_reported(self):
        payload = {"51": {"1": {"1": 230}}, "51.1": {"51.1.1": 231}}
        packet = decode_packet(TOPIC, payload, self.fields())
        assert packet["validation"]["duplicate_keys"] == ["51.1.1"]
        assert any("Repeated" in warning for warning in packet["warnings"])

    @pytest.mark.parametrize("bad", ["not json", "", "{"])
    def test_a_payload_that_is_not_json(self, bad):
        packet = decode_packet(TOPIC, bad, self.fields())
        assert packet["errors"] == ["The payload is not valid JSON"]
        assert packet["fields"] == []

    @pytest.mark.parametrize("value", ["5", "true", "null"])
    def test_json_that_is_not_an_object(self, value):
        assert decode_packet(TOPIC, value, self.fields())["errors"]

    def test_markup_is_kept_as_plain_data(self):
        packet = decode_packet(TOPIC, {"x": "<img src=x>"}, self.fields())
        assert packet["fields"][0]["displayed"] == "<img src=x>"

    def test_overrides_name_and_range_an_unknown_key(self):
        overrides = {"51.1.16": {"displayName": "Temp", "unit": "C", "max": 50}}
        packet = decode_packet(
            TOPIC, {"51": {"1": {"16": 60}}}, self.fields(), overrides
        )
        field = packet["fields"][0]
        assert (field["name"], field["unit"], field["status"]) == ("Temp", "C", "oor")
        assert field["confidence"] == "inferred"
        assert packet["validation"]["fully_mapped"]

    def test_override_marks_read_only(self):
        overrides = {"51.1.1": {"readOnly": True}}
        packet = decode_packet(
            TOPIC, {"51": {"1": {"1": 230}}}, self.fields(), overrides
        )
        assert packet["fields"][0]["read_only"]


class TestSections:
    @pytest.mark.parametrize(
        "key,section",
        [
            ("51.1.1", "System Status Parameters"),
            ("51.4.2.7.6", "Connector 1 Data"),
            ("51.4.3.1", "Connector 2 Data"),
            ("51.9.9", "Status Parameters"),
            ("52.2.2.6", "Threshold Settings"),
            ("52.1.5.2.3", "Enable Alarms"),
            ("52.9.9", "Settings Parameters"),
            ("53.1.2", "System Information"),
            ("vendor", "Other Parameters"),
        ],
    )
    def test_assignment(self, key, section):
        assert section_for(key) == section


class TestValidators:
    def field(self, name, value, status="ok", key="1.1"):
        return {"key": key, "name": name, "value": value, "status": status}

    def messages(self, *fields, meta=None):
        return run_validations(list(fields), meta or {})

    def test_all_good(self):
        assert not self.messages(
            self.field("SIM ICCID", "89910000000000001234"),
            self.field("Modem IMEI", "123456789012345"),
            self.field("MAC Address", "B4:2F:03:98:7C:79"),
            self.field("L2 Phase Voltage", 230, key="51.1.2"),
            meta={"timestamp": "2026-11-03T14:22:31Z"},
        )

    @pytest.mark.parametrize(
        "name,value,key",
        [
            ("SIM ICCID", "123", "1.1"),
            ("Modem IMEI", "12345", "1.1"),
            ("MAC Address", "nope", "1.1"),
            ("L1 Phase Voltage", 300, "51.1.1"),
            ("L3 Phase Voltage", 100, "51.1.3"),
        ],
    )
    def test_warnings(self, name, value, key):
        issues = self.messages(self.field(name, value, key=key))
        assert [issue["severity"] for issue in issues] == ["warn"]

    @pytest.mark.parametrize("key", ["51.4.2.3.1", "51.4.3.3.1"])
    def test_connector_fault_is_an_error(self, key):
        issues = self.messages(self.field("Status", 4, key=key))
        assert issues[0]["severity"] == "error"

    def test_finishing_a_session_is_not_a_fault(self):
        assert not self.messages(self.field("Status", 5, key="51.4.2.3.1"))

    def test_a_voltage_gain_is_not_a_phase_voltage(self):
        gain = self.field("L1 Voltage Gain", 625310613, key="52.2.1.1")
        assert not self.messages(gain)

    def test_bad_timestamp(self):
        assert self.messages(meta={"timestamp": "yesterday"})[0]["key"] == "timestamp"

    def test_out_of_range_summary(self):
        issues = self.messages(self.field("Anything", 1, status="oor"))
        assert "out of range" in issues[0]["message"]


class TestFieldMapLoader:
    def workbook(self, path, key_col=10, name_col=3, unit_col=11):
        openpyxl = pytest.importorskip("openpyxl")
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = "Status(Param)"
        sheet.cell(1, key_col, "Key")
        for row, (key, name, unit) in enumerate(
            [
                ("51.1.99", "Excel Only", "V"),
                ("51.1.1", "Excel Name", "kV"),
                ("not a key", "Skipped", ""),
            ],
            2,
        ):
            sheet.cell(row, key_col, key)
            sheet.cell(row, name_col, name)
            sheet.cell(row, unit_col, unit)
        book.save(path)

    def test_without_a_workbook(self, tmp_path):
        fields, source = build_field_map(tmp_path / "tool")
        assert source is None
        assert fields["51.1.1"]["name"] == "L1 Phase Voltage"

    def test_workbook_adds_and_code_wins(self, tmp_path):
        self.workbook(tmp_path / "RMS_Packet.xlsx")
        fields, source = build_field_map(tmp_path)
        assert source.name == "RMS_Packet.xlsx"
        assert fields["51.1.99"]["name"] == "Excel Only"
        assert fields["51.1.99"]["confidence"] == "excel"
        assert fields["51.1.1"]["name"] == "L1 Phase Voltage"
        assert "not a key" not in fields

    def test_columns_counted_from_zero_also_work(self, tmp_path):
        self.workbook(tmp_path / "RMS_Packet.xlsx", 11, 4, 12)
        fields, _ = build_field_map(tmp_path)
        assert fields["51.1.99"]["unit"] == "V"

    def test_found_in_the_parent_folder(self, tmp_path):
        self.workbook(tmp_path / "RMS_Packet.xlsx")
        (tmp_path / "tool").mkdir()
        _, source = build_field_map(tmp_path / "tool")
        assert source == tmp_path / "RMS_Packet.xlsx"

    def test_a_damaged_workbook_is_survived(self, tmp_path):
        (tmp_path / "RMS_Packet.xlsx").write_text("not a workbook")
        fields, _ = build_field_map(tmp_path)
        assert "51.1.1" in fields
