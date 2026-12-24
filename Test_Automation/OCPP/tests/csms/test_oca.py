"""The OCA tests, run against a simulated charger that follows the documents, and
against one with single faults that they must find."""

import asyncio
import contextlib
import os

import pytest

from csms import files
from csms.oca import engine
from csms.oca.cases import NEEDS, TEST_CASES
from csms.oca.engine import FAIL, INCONC, PASS
from csms.oca.settings import DEFAULTS, FEATURES, OcaSettings
from csms.server import CsmsServer
from csms.state import Store
from csms.web import create_app
from tests.csms.oca_charger import Charger, Tester

CASES = {case.id: case for case in TEST_CASES}
RUNNABLE = [case.id for case in TEST_CASES if not case.blocked]
SIGNATURE = {
    "signing_certificate": "cert",
    "signature": "right",
    "bad_signature": "wrong",
}
# Real times, only much shorter than a tester would use.
FAST = {
    "heartbeat": 1,
    "meter_interval": 1,
    "clock_interval": 1,
    "connection_timeout": 1,
    "transaction_duration": 0.4,
    "deviation": 1,
    "meter_deviation": 0.45,
    "message_timeout": 3,
    "reboot_timeout": 6,
    "manual_timeout": 10,
    "reservation_s": 3,
    "tag1": "CARD-1",
    "tag2": "CARD-2",
    "upload_url": "ftp://server/logs",
    "firmware_url": "ftp://server/firmware.bin",
    "bad_firmware_url": "ftp://server/bad.bin",
    **SIGNATURE,
}


@pytest.fixture(autouse=True)
def short_charging_timeout(monkeypatch):
    monkeypatch.setattr(engine, "CHARGING_TIMEOUT_S", 3)


def features_for(case_id) -> dict:
    """The charger the case is meant for."""
    features = {key: True for key in FEATURES}
    features.update(fixed_cable=False, cable_lock=False, stops_before_power_off=False)
    for names, wanted, _ in CASES[case_id].when:
        for name in names.split("|"):
            features[name] = wanted
    return features


def quirks_for(features) -> set:
    without = {"fixed_cable": True, "local_list": False, "reservation": False}
    names = {"local_list": "no_list", "reservation": "no_reservation"}
    return {names.get(k, k) for k, v in without.items() if features[k] == v}


class Bench:
    """A CSMS, a charger and a tester."""

    def __init__(self, folder, wrong=(), features=None, connectors=1, refuse=()):
        self.store = Store(folder / "state")
        self.store.update_settings({"response_timeout": 3, "accept_any_id": True})
        self.server = CsmsServer(self.store, host="127.0.0.1", port=0)
        self.server.start()
        self.web = create_app(self.store, self.server).test_client()
        self.runner = self.store.on_frame.__self__
        self.runner.settings._values.update(FAST)
        self.runner.settings.password = "first-password-123"
        wrong = {*wrong, *quirks_for(features)} if features else wrong
        self.charger = Charger(self.server.port, connectors=connectors, wrong=wrong)
        self.tester = Tester(self.runner, self.charger, "CARD-1", "CARD-2", refuse)
        if features:
            self.runner.settings.set_features("OCA1", features)

    async def __aenter__(self):
        self.work = [
            asyncio.ensure_future(self.charger.run()),
            asyncio.ensure_future(self.tester.run()),
        ]
        await self.until(lambda: self.status(1) is not None)
        return self

    async def __aexit__(self, *error):
        self.charger.stop()
        for task in self.work:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await asyncio.to_thread(self.server.stop)

    def status(self, number):
        found = (self.store.station("OCA1") or {}).get("connectors", {})
        return found.get(str(number), {}).get("status")

    @staticmethod
    async def until(condition, timeout=10):
        for _ in range(int(timeout / 0.02)):
            if condition():
                return
            await asyncio.sleep(0.02)
        raise AssertionError("Condition never became true")

    async def run(self, *case_ids, timeout=90):
        assert (
            await asyncio.to_thread(self.runner.start, "OCA1", list(case_ids)) is None
        )
        await self.until(lambda: not self.runner.running(), timeout)
        return self.runner.results("OCA1")


def explain(case_id, result) -> str:
    lines = [f"  {s['state']:4} {s['text']}" for s in result["steps"]]
    return "\n".join([f"{case_id} {result['verdict']}: {result['reason']}", *lines])


class TestCatalogue:
    def test_every_case_of_the_document_is_there_once(self):
        assert len(TEST_CASES) == len(CASES) == 107
        assert sum(bool(case.blocked) for case in TEST_CASES) == 7

    def test_the_entries_make_sense(self):
        for case in TEST_CASES:
            assert case.certification in ("M", "C", "O", "-")
            assert set(case.needs) <= set(NEEDS), case.id
            assert all(v in DEFAULTS or v == "password" for v, _ in case.values)
            for names, wanted, why in case.when:
                assert all(name in FEATURES for name in names.split("|")) and why

    def test_cases_without_a_tester_come_first(self):
        order = sorted(TEST_CASES, key=lambda case: case.order())
        assert not order[0].needs
        assert order[-1].needs


async def test_a_charger_that_follows_the_documents_passes(tmp_path):
    """Every case that can run here, each with its own CSMS and charger."""
    # At most one case per CPU. The times are real but short (deviation 1 s);
    # 12 benches at once on a 4-core CI runner lag the event loop by more
    # than that, and a random case fails.
    limit = asyncio.Semaphore(min(12, os.cpu_count() or 4))

    async def run_case(case_id):
        folder = tmp_path / case_id
        async with Bench(folder, features=features_for(case_id)) as bench:
            return case_id, (await bench.run(case_id))[case_id]

    async def one(case_id):
        # Each case in its own thread and event loop. In one shared loop, anything
        # that held up one bench stopped every other bench's charger too: starting
        # a CSMS, waiting for its lock while it writes session files, or the first
        # send on a new connection, which Windows can hold for over a second.
        async with limit:
            return await asyncio.to_thread(asyncio.run, run_case(case_id))

    results = await asyncio.gather(*map(one, RUNNABLE))
    problems = [
        explain(case_id, result)
        for case_id, result in results
        if result["verdict"] != PASS
        or any("Putting the charger back:" in s["text"] for s in result["steps"])
    ]
    assert not problems, "\n\n".join(problems)


@pytest.mark.parametrize(
    "fault,case_id,text",
    [
        ("slow_heartbeat", "TC_001_CS", "Heartbeat"),
        ("any_card_stops", "TC_068_CS", "StopTransaction.req arrived"),
        ("wrong_reason", "TC_012_CS", "expected 'Remote'"),
        ("no_charging_status", "TC_011_1_CS", "Charging"),
        ("always_asks", "TC_007_1_CS", "already known"),
        ("keeps_cache", "TC_061_1_CS", "Authorize"),
        ("forgets_availability", "TC_013_CS", "Unavailable"),
        ("missing_key", "TC_019_CS", "ResetRetries is missing"),
        ("takes_anything", "TC_040_2_CS", "expected Rejected"),
        ("missing_measurand", "TC_070_CS", "Configured but not sent"),
        ("starts_refused", "TC_023_4_CS", "Preparing"),
        ("starts_twice", "TC_026_CS", "expected Rejected"),
        ("loses_values", "TC_036_CS", "apart, expected"),
        ("forgets_reservation", "TC_046_2_CS", "reservationId is omitted"),
        ("ignores_levels", "TC_072_CS", "Expected 0 s: 7 A"),
        ("keeps_password", "TC_073_CS", "not with the new password"),
        ("keeps_certificate", "TC_076_CS", "still listed"),
    ],
)
async def test_a_fault_is_found(tmp_path, fault, case_id, text):
    async with Bench(tmp_path, {fault}, features_for(case_id)) as bench:
        result = (await bench.run(case_id))[case_id]
    assert result["verdict"] == FAIL, explain(case_id, result)
    failures = [s["text"] for s in result["steps"] if s["state"] == "fail"]
    assert any(text in failure for failure in failures), explain(case_id, result)


class TestRun:
    async def test_a_plugged_in_car_stays_for_the_next_case(self, tmp_path):
        async with Bench(tmp_path, features=features_for("TC_012_CS")) as bench:
            results = await bench.run("TC_012_CS", "TC_028_CS", "TC_026_CS")
            assert {r["verdict"] for r in results.values()} == {PASS}
            assert bench.tester.asked == ["plug"]

    async def test_two_connectors(self, tmp_path):
        ids = ["TC_013_CS", "TC_049_CS", "TC_050_2_CS"]
        async with Bench(
            tmp_path, features=features_for("TC_049_CS"), connectors=2
        ) as bench:
            results = await bench.run(*ids)
        for case_id in ids:
            assert results[case_id]["verdict"] == PASS, explain(
                case_id, results[case_id]
            )

    async def test_settings_are_put_back(self, tmp_path):
        ids = ["TC_005_3_CS", "TC_043_CS", "TC_056_CS", "TC_075_1_CS", "TC_021_CS"]
        async with Bench(tmp_path, features=features_for("TC_043_CS")) as bench:
            before = dict(bench.charger.config)
            await bench.run(*ids)
            after = bench.charger
            assert after.config == before
            assert not (after.list or after.profiles or after.certificates or after.tx)

    async def test_the_tester_cannot_do_it(self, tmp_path):
        async with Bench(tmp_path, refuse=["plug"]) as bench:
            result = (await bench.run("TC_011_1_CS"))["TC_011_1_CS"]
        assert result["verdict"] == INCONC
        assert "couldn't do" in result["reason"]

    async def test_stop(self, tmp_path):
        async with Bench(tmp_path, features=features_for("TC_036_CS")) as bench:
            start = bench.runner.start
            assert await asyncio.to_thread(start, "OCA1", ["TC_036_CS"]) is None
            await bench.until(lambda: bench.server.blocked, 20)
            await asyncio.to_thread(bench.web.post, "/api/oca/stop", json={})
            await bench.until(lambda: not bench.runner.running(), 20)
            assert not bench.server.blocked
            result = bench.runner.results("OCA1")["TC_036_CS"]
            assert (result["verdict"], result["reason"]) == (
                INCONC,
                "Stopped by the tester",
            )

    async def test_the_password_is_not_kept(self, tmp_path):
        async with Bench(tmp_path, features=features_for("TC_073_CS")) as bench:
            result = (await bench.run("TC_073_CS"))["TC_073_CS"]
        assert result["verdict"] == PASS, explain("TC_073_CS", result)
        assert bench.charger.password == b"first-password-123"
        secret = "first-password-123"
        for path in tmp_path.rglob("*.json"):  # config.json, OCA results, sessions
            text = path.read_text(encoding="utf-8").lower()
            assert secret not in text and secret.encode().hex() not in text

    async def test_the_settings_answer_again_after_a_run(self, tmp_path):
        async with Bench(tmp_path) as bench:
            bench.store.update_settings({"unknown_tag_status": "Invalid"})
            await bench.run("TC_062_CS")
            assert bench.store.overrides("OCA1") is None


class TestWeb:
    async def test_setup_run_and_report(self, tmp_path):
        async with Bench(tmp_path) as bench:
            web = bench.web
            get = lambda path: asyncio.to_thread(web.get, path)  # noqa: E731

            async def post(path, data):
                return await asyncio.to_thread(web.post, path, json=data)

            sent = {"action": "GetConfiguration", "payload": {}}
            await post("/api/stations/OCA1/commands", sent)
            setup = (await get("/api/oca/OCA1")).get_json()
            features = {f["key"]: f for f in setup["features"]}
            assert features["smart_charging"]["value"] is True
            assert features["smart_charging"]["source"] == "read"
            assert len(setup["cases"]) == 107

            answer = await post("/api/oca/OCA1/start", {"cases": ["TC_086_CS"]})
            assert "Not ready" in answer.get_json()["error"]
            await bench.charger.ask("Authorize", {"idTag": "CARD-7"})
            answer = await post("/api/oca/OCA1/start", {"cases": ["TC_062_CS"]})
            assert answer.get_json()["ok"]
            await bench.until(lambda: not bench.runner.running())
            state = (await get("/api/oca/OCA1/state")).get_json()
            assert state["results"]["TC_062_CS"]["verdict"] == PASS
            assert state["last_tag"] == "CARD-7"
            assert (await get("/api/overview")).get_json()["oca"] is None
            page = (await get("/api/oca/OCA1/report")).get_data(as_text=True)
            assert "TC_062_CS" in page and "not a certification result" in page

    async def test_commands_wait_for_the_test(self, tmp_path):
        async with Bench(tmp_path, refuse=()) as bench:
            start = bench.runner.start
            await asyncio.to_thread(start, "OCA1", ["TC_011_2_CS"])
            answer = await asyncio.to_thread(
                bench.web.post,
                "/api/stations/OCA1/commands",
                json={"action": "Reset", "payload": {"type": "Hard"}},
            )
            assert "OCA test is running" in answer.get_json()["error"]
            again = await asyncio.to_thread(start, "OCA1", ["TC_062_CS"])
            assert again == "A test run is already going on"
            await bench.until(lambda: not bench.runner.running(), 30)

    async def test_the_report_escapes_what_the_charger_says(self, tmp_path):
        async with Bench(tmp_path) as bench:
            await bench.run("TC_062_CS")
            bad = {"vendor": "<script>alert(1)</script>", "model": "M"}
            bench.store.boot("OCA1", bad, "Accepted")
            answer = await asyncio.to_thread(bench.web.get, "/api/oca/OCA1/report")
            assert "<script>" not in answer.get_data(as_text=True)


class TestSettings:
    @pytest.mark.parametrize(
        "bad",
        [
            {"heartbeat": 1},
            {"heartbeat": "30"},
            {"deviation": True},
            {"tag1": "x" * 21},
            {"rate_unit": "kW"},
            {"password": 5},
            {"nonsense": 1},
        ],
    )
    def test_wrong_values_change_nothing(self, tmp_path, bad):
        settings = OcaSettings()
        assert settings.update({"meter_interval": 20, **bad}) == list(bad)
        assert settings.values() == DEFAULTS

    def test_saved_and_read_back(self, tmp_path):
        settings = OcaSettings()
        assert not settings.update(
            {"meter_interval": 20, "password": "secret-secret-1"}
        )
        assert settings.set_features("CP1", {"fixed_cable": True, "cache": None})
        again = OcaSettings()
        assert again.values()["meter_interval"] == 20
        assert again.password == ""
        found = {f["key"]: f for f in again.features("CP1", {})}
        assert found["fixed_cable"]["value"] and found["fixed_cable"]["source"] == "set"
        assert not settings.set_features("CP1", {"nonsense": True})

    @pytest.mark.parametrize("saved", ["", "{", [], {"values": 5, "features": 5}])
    def test_damaged_settings_give_the_defaults(self, saved):
        files.save_settings(saved, section=files.OCA_SECTION)
        assert OcaSettings().values() == DEFAULTS

    def test_a_wrong_saved_value_is_skipped(self):
        data = {"values": {"heartbeat": 0, "phases": 1}, "features": {"CP1": {"x": 1}}}
        files.save_settings(data, section=files.OCA_SECTION)
        values = OcaSettings().values()
        assert (values["heartbeat"], values["phases"]) == (30, 1)
