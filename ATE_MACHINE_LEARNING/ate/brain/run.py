"""The brain (layer 3): runs TC01 to TC13 in the spec's order and judges them.

Rules only. Every result comes from fixed limits in settings/limits.json, and
every check keeps its time and value. A lost link is handled by the spec's loss
rules (Bench.on_link_lost). Every way out ends in the safe state (Bench).

Run order (spec section 9):
1. TC01, TC02, TC03.
2. In the current mode, TC04, then the start test for that mode.
3. Stop tests TC08, TC09 and TC10, restarting charging before each.
4. TC12, with its reset also counting as TC11.
5. In the new mode, the start test for that mode.
6. TC13.
7. Safe state and report (on leaving the Bench).
"""

from __future__ import annotations

import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..connections import Bench, LinkError, NotConfirmed
from ..skills import Sent, Skills, SkillUnavailable, Watch
from . import report
from .chooser import Chooser
from .db import Database
from .explain import likely_causes
from .identify import Identity, identify
from .results import (
    ATE_ERROR,
    FAIL,
    NOT_TESTED,
    NOT_VERIFIED,
    PASS,
    TestResult,
    overall,
)

NO_LOAD = "start accepted, output not verified"
STOP_NO_LOAD = "stop accepted, output not verified"
SWITCH_OFF = "stopped, switch-off time not verified"


class RunStopped(Exception):
    """The run cannot go on (identification failed, a link rule ended it...)."""


class AteRun:
    def __init__(
        self,
        bench: Bench,
        skills: Skills,
        db: Database,
        limits: dict[str, Any],
        seed: int | None = None,
        simulated: bool = True,
    ) -> None:
        self.b, self.s, self.db, self.L = bench, skills, db, limits
        self.seed = seed if seed is not None else secrets.randbits(32)
        self.chooser = Chooser(skills.methods, db, self.seed)
        self.simulated = simulated
        self.run_id = db.start_run(simulated)
        self.started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.results: list[TestResult] = []
        self.identity = Identity()
        self.health: dict[str, Any] = {}
        self.warnings: list[str] = []
        self.stopped = ""
        self.finished = False
        self.load_kind = "none"
        self.expected_a: float | None = None
        self.load_on = False
        self.standby: float | None = None
        self.arrival_mode: int | None = None
        self.mode: int | None = None
        self.pwm_ok: bool | None = None
        self.pwm_present: bool | None = None
        self.pending_tc04: TestResult | None = None
        self.tc12_reset_method: str | None = None
        bench.on_save.append(self.save_report)

    # ==== run order ===================================================================
    def execute(self) -> None:
        try:
            self._run_order()
            self.finished = True
        except RunStopped as stop:
            self.stopped = str(stop)
            self.b.journal.add("run_stopped", reason=self.stopped)

    def _run_order(self) -> None:
        self._test("TC01", self.tc01)
        self._test("TC02", self.tc02)
        if self.identity.max_current_a is None:
            raise RunStopped("identification incomplete: limits are never guessed")
        self._test("TC03", self.tc03)
        if self.mode is None:
            raise RunStopped("mode unknown: the mode-dependent tests were not run")
        self._detect_load()
        self._test("TC04", self.tc04)
        self._start_tests(self.mode)
        if self.pending_tc04 is not None:
            self.pending_tc04.set(FAIL, "no PWM seen, even after a start command")
        self._test("TC08", self.tc08)
        self._test("TC09", self.tc09)
        self._test("TC10", self.tc10)
        r11 = TestResult("TC11")
        self.results.append(r11)
        self._test("TC12", lambda r12: self.tc12(r11, r12))
        if self.mode is not None and self.mode != self.arrival_mode:
            self._start_tests(self.mode)
        else:
            for test in self._start_test_ids(1 - (self.arrival_mode or 0)):
                self.results.append(
                    TestResult(test, 1 - (self.arrival_mode or 0)).set(
                        NOT_TESTED, "the mode did not change in TC12"
                    )
                )
        self._test("TC13", self.tc13)

    def _start_test_ids(self, mode: int) -> list[str]:
        return ["TC05"] if mode == 0 else ["TC06", "TC07"]

    def _start_tests(self, mode: int) -> None:
        if mode == 0:
            self._test("TC05", self.tc05, mode=0)
        else:
            self._test("TC06", self.tc06, mode=1)
            self._test("TC07", self.tc07, mode=1)

    # ==== one test, with the loss rules ===============================================
    def _test(
        self, test: str, fn: Callable[[TestResult], None], mode: int | None = None
    ) -> TestResult:
        r = TestResult(test, mode)
        self.results.append(r)
        self.b.journal.add("test_start", test=r.key)
        try:
            fn(r)
        except NotConfirmed as exc:
            r.set(NOT_TESTED, f"a command could not be confirmed: {exc}")
        except LinkError as exc:
            self._link_failed(r, exc)
        except SkillUnavailable as exc:
            r.set(NOT_TESTED, str(exc))
        finally:
            self.b.journal.add("test_result", test=r.key, result=r.result)
        self._cleanup()
        return r

    def _link_failed(self, r: TestResult, exc: LinkError) -> None:
        decision = self.b.on_link_lost(exc.link, drawing_current=self.load_on)
        r.set(decision.result, decision.message)
        if decision.ends_run:
            self.load_on = False
            raise RunStopped(decision.message)

    def _optional(
        self, r: TestResult, link: str, what: str, fn: Callable[[], Any]
    ) -> Any:
        """A check on UART or DSO: if the link is lost, the check is NOT_VERIFIED
        and the test goes on (spec section 6)."""
        try:
            return fn()
        except LinkError as exc:
            if exc.link != link:
                raise
            decision = self.b.on_link_lost(link, drawing_current=self.load_on)
            r.check(what, None, "", None, None, f"NOT_VERIFIED: {decision.message}")
            return None

    def _cleanup(self) -> None:
        try:
            self._idle()
        except LinkError as exc:
            decision = self.b.on_link_lost(exc.link, drawing_current=self.load_on)
            if decision.ends_run:
                raise RunStopped(decision.message) from exc

    # ==== station helpers =============================================================
    def _cp(self, level: str, pause: bool = True) -> float:
        """Set CP. Returns the time it was set. `pause=False` for the step whose
        response is being timed, so the ATE's own pause never counts against the
        charger's time limit."""
        self.s.io.set_cp(level)
        t = self.s.io.now()
        if pause:
            self.s.io.pause(float(self.L["cp_step_s"]))
        return t

    def _idle(self) -> None:
        if self.load_on and self.b.available("can_load"):
            self.s.load.off()
        self.load_on = False
        if self.b.available("io_card"):
            self.s.io.set_cp("12V")

    def _prepare(self, r: TestResult) -> None:
        """CP 12V, load off, standby current measured before the start (spec 11)."""
        self._idle()
        self._cp("12V")
        obs = self.s.meter.measure_standby()
        self.standby = float(obs.value)
        r.check("standby current", obs.value, "recorded", obs.t, None, obs.note)

    def _load_start(self) -> None:
        if self.load_kind == "regen" and self.expected_a:
            self.s.load.set_current(self.expected_a)
            self.load_on = True
        elif self.load_kind == "resistive":
            self.load_on = True

    def _detect_load(self) -> None:
        station = self.L["station"]
        if self.s.load.present().value:
            self.load_kind = "regen"
            self.expected_a = float(
                station.get("regen_test_current_a") or self.identity.max_current_a or 0
            )
        elif station.get("resistive_load_fitted"):
            rated = station.get("resistive_load_rated_a")
            self.load_kind = "resistive" if rated else "none"
            self.expected_a = float(rated) if rated else None
            if not rated:
                self.warnings.append(
                    "resistive_load_fitted is on, but "
                    "resistive_load_rated_a is not set: treated as no load"
                )
        else:
            self.load_kind, self.expected_a = "none", None
        self.b.journal.add("load", load_kind=self.load_kind, expected_a=self.expected_a)

    def _send(self, action: str, method: str) -> tuple[Sent | None, str]:
        """Run a method. A lost reply is recorded, never resent (spec 6, rule 5)."""
        try:
            return self.s.methods.run(action, method), ""
        except NotConfirmed as exc:
            return None, str(exc)

    # ==== current proof (spec section 8) ==============================================
    def _tol(self) -> float:
        return float(self.L["current_tolerance_pct"]) / 100.0

    def _wait_charging(self, since: float) -> Watch:
        threshold = (self.standby or 0.0) + float(self.expected_a or 0) * (
            1 - self._tol()
        )
        return self.s.meter.wait_current_at_least(
            threshold, since, float(self.L["start_limit_s"])
        )

    def _judge_start(
        self, r: TestResult, since: float, accepted: bool | None, problem: str = ""
    ) -> bool:
        """Charging proof. True if charging was proven."""
        if self.expected_a is None:
            r.set(NOT_VERIFIED if not problem else NOT_TESTED, problem or NO_LOAD)
            return False
        exp, tol, limit = self.expected_a, self._tol(), float(self.L["start_limit_s"])
        w = self._wait_charging(since)
        last = w.value_met if w.met else (w.samples[-1][1] if w.samples else None)
        r.check(
            "input current",
            last,
            f">= {exp * (1 - tol):.2f} A above standby within {limit:g} s",
            w.t_met,
            w.met,
            f"{w.seconds} s after the later of the command and CP 6V" if w.met else "",
        )
        if w.met:
            drawn = float(w.value_met) - (self.standby or 0.0)
            ok = abs(drawn - exp) <= exp * tol
            r.check(
                "current vs expected",
                round(drawn, 3),
                f"{exp:g} A +/-{tol * 100:g}%",
                w.t_met,
                ok,
            )
            note = (
                f"command reply lost ({problem}), but charging started"
                if problem
                else ""
            )
            r.set(PASS if ok else FAIL, note)
            return True
        if problem:
            r.set(
                NOT_TESTED, f"start command not delivered: {problem}; no charging seen"
            )
            return False
        if accepted is False:
            r.set(FAIL, "the charger refused the start command")
            return False
        r.set(FAIL, "no charging current")
        if self.load_kind == "resistive":
            r.notes.append("check charger relay and load wiring")
        r.causes += likely_causes(
            {
                "start_accepted": True,
                "pwm_ok": self.pwm_ok,
                "pwm_present": self.pwm_present,
                "load_fitted": True,
                "current": False,
            }
        )
        return False

    def _judge_stop(self, r: TestResult, since: float, note: str = "") -> None:
        if self.expected_a is None:
            r.set(NOT_VERIFIED, STOP_NO_LOAD)
            return
        level = (self.standby or 0.0) + float(self.L["standby_band_a"])
        limit = float(self.L["stop_limit_s"])
        w = self.s.meter.wait_current_at_most(level, since, limit)
        last = w.value_met if w.met else (w.samples[-1][1] if w.samples else None)
        r.check(
            "input current back to standby",
            last,
            f"<= {level:.2f} A within {limit:g} s",
            w.t_met,
            w.met,
            f"{w.seconds} s" if w.met else "",
        )
        if w.met:
            self.load_on = False
            r.set(PASS, note)
            return
        r.set(FAIL, "current continues after stop")
        r.causes += likely_causes({"current_after_stop": True})
        warning = f"{r.key}: current continues after stop. Possible stuck relay"
        self.warnings.append(warning)
        raise RunStopped(f"{warning}: safe state, operator warned")

    def _restart(self, r: TestResult) -> bool:
        """Charging again before a stop test (spec section 9, step 3)."""
        self._prepare(r)
        self._cp("9V")
        since = None
        if self.mode == 1:
            choice = self.chooser.choose("start", f"{r.key} restart")
            if choice.picked is None:
                r.set(NOT_TESTED, "no start method usable to restart charging")
                return False
            sent, problem = self._send("start", choice.picked)
            since = self.s.io.now()
            r.notes.append(
                f"restarted by {choice.picked}"
                + (f" (reply lost: {problem})" if problem else "")
            )
        t6 = self._cp("6V", pause=False)
        since = max(since or t6, t6)
        self._load_start()
        if self.expected_a is None:
            return True  # charging cannot be confirmed without a load
        w = self._wait_charging(since)
        if not w.met:
            r.set(NOT_TESTED, "could not restart charging before the test")
        return w.met

    # ==== TC01 to TC04 ================================================================
    def tc01(self, r: TestResult) -> None:
        self.health = self.b.health_all()
        failed = []
        for name, h in self.health.items():
            ls = self.b.settings.links[name]
            if not ls.enabled:
                continue
            r.check(
                f"{name} ({ls.bus})",
                h.reply if h.ok else h.error,
                f"real reply within {ls.health_timeout_s:g} s",
                None,
                h.ok,
                "" if h.ok else f"side: {h.side}",
            )
            if not h.ok:
                failed.append((name, ls, h))
        if not failed:
            r.set(PASS)
            return
        if any(h.side == "ate" or ls.owner == "ate" for _, ls, h in failed):
            r.set(ATE_ERROR, "a test equipment link failed")
        elif any(h.side == "charger" for _, _, h in failed):
            r.set(FAIL, "a charger link failed")
        else:
            r.set(
                NOT_VERIFIED,
                "a link failed and it is unknown which side is responsible",
            )
        for name, _, _ in failed:
            decision = self.b.on_link_lost(name)
            r.notes.append(decision.message)
            if decision.ends_run:
                raise RunStopped(decision.message)

    def tc02(self, r: TestResult) -> None:
        pn = self.s.ble.read_part_number()
        ver = self.s.ble.read_sw_version()
        mac = self.s.ble.read_mac()
        self.identity = ident = identify(
            str(pn.value), str(ver.value), str(mac.value), self.db, self.L
        )
        r.check(
            "part number",
            pn.value,
            "known in the database",
            pn.t,
            self.db.part_number(str(pn.value)) is not None,
            pn.note,
        )
        r.check(
            "software version",
            ver.value,
            "known Spin model",
            ver.t,
            ident.model_from_version is not None,
            ident.model_from_version or "",
        )
        r.check(
            "MAC",
            mac.value,
            "recorded",
            mac.t,
            None,
            "seen before" if ident.known_unit else "new unit",
        )
        if ident.simulated_entry:
            r.notes.append("SIMULATED database entry")
        if not ident.problem:
            r.check(
                "part number and version match",
                ident.model_from_part,
                f"== {ident.model_from_version}",
                ver.t,
                True,
            )
            r.set(PASS)
            return
        if ident.problem.startswith("possible wrong firmware"):
            r.set(FAIL, ident.problem)
        else:
            r.set(NOT_TESTED, ident.problem)
        ident.max_current_a = None
        raise RunStopped(ident.problem)

    def tc03(self, r: TestResult) -> None:
        obs = self.s.ble.read_mode()
        ok = obs.value in (0, 1)
        r.check(
            "mode",
            obs.value,
            "10acad0000000000 or 10acad0000000001",
            obs.t,
            ok,
            obs.note,
        )
        self.mode = self.arrival_mode = obs.value if ok else None
        r.set(PASS if ok else FAIL, "" if ok else "mode unknown")

    def tc04(self, r: TestResult) -> None:
        self._idle()
        self._cp("12V")
        t9 = self._cp("9V")
        w = self._optional(
            r,
            "dso",
            "CP PWM",
            lambda: self.s.dso.wait_pwm(t9, float(self.L["pwm_wait_s"])),
        )
        if w is None:
            r.set(NOT_VERIFIED, "PWM not measured: DSO unavailable")
            return
        if not w.met and self.mode == 1:
            self.pending_tc04 = r
            r.notes.append("no PWM before a start command: measured again in TC07")
            return
        self._judge_pwm(r, w)

    def _judge_pwm(self, r: TestResult, w: Watch) -> None:
        exp, tol = self.identity.expected_duty_pct, float(self.L["pwm_tolerance_pp"])
        self.pwm_present = w.met
        if not w.met:
            r.check("CP PWM", None, f"present within {w.limit_s:g} s", None, False)
            r.set(FAIL, "no PWM")
            r.causes += likely_causes({"start_accepted": True, "pwm_present": False})
            return
        duty = float(w.value_met)
        ok = exp is not None and abs(duty - exp) <= tol
        self.pwm_ok = ok
        r.check(
            "CP duty %",
            duty,
            f"{exp} +/-{tol:g} pp (rating {self.identity.rating_kw}"
            f" kW, {self.identity.max_current_a:g} A)",
            w.t_met,
            ok,
        )
        r.set(PASS if ok else FAIL)
        if not ok:
            r.causes += likely_causes({"pwm_matches_rating": False})

    # ==== start tests =================================================================
    def tc05(self, r: TestResult) -> None:
        """Plug and charge (mode 0): CP 12V -> 9V -> 6V, charging starts by itself."""
        self._prepare(r)
        self._cp("9V")
        t6 = self._cp("6V", pause=False)
        self._load_start()
        self._judge_start(r, t6, accepted=True)

    def tc06(self, r: TestResult) -> None:
        """Start/stop mode: CP to 6V with no start command must not charge."""
        self._prepare(r)
        self._cp("9V")
        t6 = self._cp("6V", pause=False)
        self._load_start()
        if self.expected_a is None:
            r.set(NOT_VERIFIED, "no load: an unauthorised start cannot be seen")
            return
        level = (self.standby or 0.0) + float(self.L["standby_band_a"])
        watch_s = float(self.L["no_start_watch_s"])
        w = self.s.meter.wait_current_at_least(level, t6, watch_s)
        r.check(
            "no charging current",
            w.value_met if w.met else w.samples[-1][1],
            f"stays <= {level:.2f} A for {watch_s:g} s",
            w.t_met,
            not w.met,
        )
        r.set(
            FAIL if w.met else PASS,
            "charging started without a start command" if w.met else "",
        )

    def tc07(self, r: TestResult) -> None:
        """Start/stop mode: CP 12V, 9V, start command, 6V (open item default)."""
        self._prepare(r)
        self._cp("9V")
        choice = self.chooser.choose("start", r.key)
        r.notes.append(
            f"method {choice.picked} from {choice.usable} (seed {self.seed})"
        )
        if choice.picked is None:
            r.set(NOT_TESTED, "no start method usable")
            return
        sent, problem = self._send("start", choice.picked)
        t_cmd = self.s.io.now()
        r.check(
            f"start by {choice.picked}",
            sent.accepted if sent else None,
            "accepted",
            t_cmd,
            None,
            problem or (sent.note if sent else ""),
        )
        if self.pending_tc04 is not None:
            self._resolve_tc04(t_cmd)
        t6 = self._cp("6V", pause=False)
        self._load_start()
        proven = self._judge_start(
            r, max(t_cmd, t6), sent.accepted if sent else None, problem
        )
        if not proven and self.expected_a is not None:
            self._diagnose_start(r, choice.picked)

    def _resolve_tc04(self, since: float) -> None:
        r4, self.pending_tc04 = self.pending_tc04, None
        w = self._optional(
            r4,
            "dso",
            "CP PWM after start",
            lambda: self.s.dso.wait_pwm(since, float(self.L["pwm_wait_s"])),
        )
        if w is None:
            r4.set(NOT_VERIFIED, "PWM not measured: DSO unavailable")
        else:
            self._judge_pwm(r4, w)

    def _diagnose_start(self, r: TestResult, failed: str) -> None:
        """Another method, as a separate step. It never changes the result (5.3)."""
        choice = self.chooser.choose("start", f"{r.key} diagnostic", exclude=(failed,))
        if choice.picked is None:
            return
        self._idle()
        self._cp("12V")
        self._cp("9V")
        self._send("start", choice.picked)
        since = self._cp("6V", pause=False)
        self._load_start()
        worked = self._wait_charging(since).met
        r.notes.append(
            f"diagnostic (does not change the result): start by "
            f"{choice.picked} {'worked' if worked else 'did not work'}"
        )
        r.causes += likely_causes(
            {
                "ble_start_failed": failed == "ble",
                "cms_start_worked": choice.picked == "cms" and worked,
            }
        )
        self._idle()

    # ==== stop tests ==================================================================
    def tc08(self, r: TestResult) -> None:
        if self.mode == 0:
            r.required = False
            r.set(
                NOT_TESTED,
                "run only in start/stop mode (open item default); in plug "
                "and charge mode CP stops charging (TC09)",
            )
            return
        if not self._restart(r):
            return
        choice = self.chooser.choose("stop", r.key)
        r.notes.append(
            f"method {choice.picked} from {choice.usable} (seed {self.seed})"
        )
        if choice.picked is None:
            r.set(NOT_TESTED, "no stop method usable")
            return
        sent, problem = self._send("stop", choice.picked)
        t = self.s.io.now()
        r.check(
            f"stop by {choice.picked}",
            sent.accepted if sent else None,
            "accepted",
            t,
            None,
            problem or (sent.note if sent else ""),
        )
        if problem or (sent is not None and sent.accepted is False):
            r.set(
                NOT_TESTED,
                f"stop command not delivered or refused: {problem or sent.reply}",
            )
            return
        self._judge_stop(r, t)

    def tc09(self, r: TestResult) -> None:
        if self._restart(r):
            self._judge_stop(r, self._cp("9V", pause=False), SWITCH_OFF)

    def tc10(self, r: TestResult) -> None:
        if self._restart(r):
            self._judge_stop(r, self._cp("12V", pause=False), SWITCH_OFF)

    # ==== reset and mode tests ========================================================
    def _reset(
        self, r: TestResult, purpose: str, exclude: tuple[str, ...] = ()
    ) -> dict[str, Any] | None:
        choice = self.chooser.choose("reset", purpose, exclude)
        if choice.picked is None and exclude:
            choice = self.chooser.choose("reset", purpose)
            r.notes.append(
                f"no reset method other than {exclude} usable: used {choice.picked}"
            )
        if choice.picked is None:
            r.set(NOT_TESTED, "no reset method usable")
            return None
        since = self._optional(r, "uart", "UART mark", self.s.uart.mark)
        since = since if since is not None else self.s.ble.now()
        sent, problem = self._send("reset", choice.picked)
        r.check(
            f"reset by {choice.picked}",
            sent.accepted if sent else None,
            "accepted",
            self.s.ble.now(),
            None,
            problem or (sent.note if sent else ""),
        )
        boot_s = float(self.L["boot_line_limit_s"])
        boot = self._optional(
            r, "uart", "boot line", lambda: self.s.uart.wait_for_boot(since, boot_s)
        )
        if boot is not None:
            r.check(
                "boot line",
                boot.value_met,
                f"within {boot_s:g} s",
                boot.t_met,
                boot.met,
                f"{boot.seconds} s" if boot.met else "",
            )
        after = boot.t_met if boot is not None and boot.met else since
        reply_s = float(self.L["reply_after_boot_s"])
        reply = self.s.ble.wait_mode_reply(after, reply_s)
        r.check(
            "valid reply to 10acad00",
            reply.value_met,
            f"within {reply_s:g} s of the boot line",
            reply.t_met,
            reply.met,
        )
        self._recheck_links()
        return {
            "method": choice.picked,
            "boot": None if boot is None else boot.met,
            "reply": reply.met,
            "mode": reply.value_met,
        }

    def _recheck_links(self) -> None:
        """The charger's links drop during a reboot: check them again after it."""
        for name in ("cms", "rms", "uart"):
            link = self.b.link(name)
            if link.s.enabled and not link.usable:
                link.health_check()

    def _judge_reset(
        self, r: TestResult, res: dict[str, Any], same_mode: int | None = None
    ) -> None:
        facts = {"boot_line": res["boot"], "mode_reply": res["reply"]}
        if res["boot"] is False:
            r.set(FAIL, "no boot line")
        elif not res["reply"]:
            r.set(FAIL, "no valid reply to 10acad00 after the reset")
        elif same_mode is not None and res["mode"] != same_mode:
            r.set(FAIL, f"mode changed by the reset: {same_mode} -> {res['mode']}")
        elif res["boot"] is None:
            r.set(NOT_VERIFIED, "reboot not verified: UART unavailable")
        else:
            r.set(PASS)
        if r.result == FAIL:
            r.causes += likely_causes(facts)

    def tc12(self, r11: TestResult, r12: TestResult) -> None:
        old = self.mode
        new = 1 - int(old or 0)
        try:
            self.s.ble.set_mode(new)
            r12.check("set mode", new, "reply not judged (open item)", self.s.ble.now())
        except NotConfirmed as exc:
            r12.notes.append(
                f"set mode reply lost ({exc}): confirmed by reading after the reboot"
            )
        res = self._reset(r11, "TC11/TC12 reset")
        if res is None:
            r12.set(NOT_TESTED, "no reset method usable")
            return
        self.tc12_reset_method = res["method"]
        self._judge_reset(r11, res)
        mode = res["mode"]
        r12.check("mode after reset", mode, f"== {new}", self.s.ble.now(), mode == new)
        if mode == new:
            r12.set(PASS)
        elif mode == old and res["boot"]:
            r12.set(FAIL, "reset worked, setting was not saved")
        else:
            r12.set(
                FAIL,
                "mode unknown after the reset"
                if mode is None
                else f"mode {mode} after the reset",
            )
        self.mode = mode

    def tc13(self, r: TestResult) -> None:
        wanted = self.L["delivery_mode"]
        delivery = self.arrival_mode if wanted == "arrival" else int(wanted)
        now = self.s.ble.read_mode()
        r.check("mode before restore", now.value, f"delivery mode {delivery}", now.t)
        if now.value == delivery:
            r.check("delivery mode", now.value, f"== {delivery}", now.t, True)
            r.set(PASS, "already in delivery mode: no set or reset needed")
            return
        try:
            self.s.ble.set_mode(int(delivery or 0))
        except NotConfirmed as exc:
            r.notes.append(f"set mode reply lost ({exc}): confirmed after the reboot")
        exclude = (self.tc12_reset_method,) if self.tc12_reset_method else ()
        res = self._reset(r, "TC13 reset", exclude)
        if res is None:
            return
        ok = res["mode"] == delivery
        r.check("delivery mode", res["mode"], f"== {delivery}", self.s.ble.now(), ok)
        if not ok:
            r.set(FAIL, "the delivery mode is not reported after the reset")
        elif res["boot"] is not True:
            r.set(NOT_VERIFIED, "delivery mode reported, boot line not seen")
        else:
            r.set(PASS)
        self.mode = res["mode"]

    # ==== report ======================================================================
    def planned(self) -> list[tuple[str, int | None]]:
        first = self.arrival_mode if self.arrival_mode is not None else 0
        second = 1 - first
        plan: list[tuple[str, int | None]] = [
            ("TC01", None),
            ("TC02", None),
            ("TC03", None),
            ("TC04", None),
        ]
        plan += [(t, first) for t in self._start_test_ids(first)]
        plan += [
            ("TC08", None),
            ("TC09", None),
            ("TC10", None),
            ("TC11", None),
            ("TC12", None),
        ]
        plan += [(t, second) for t in self._start_test_ids(second)]
        return plan + [("TC13", None)]

    def all_results(self) -> list[TestResult]:
        """Results so far, plus NOT_TESTED for every planned test not reached."""
        done = {(r.test, r.mode) for r in self.results}
        reason = self.stopped or ("" if self.finished else "the run ended early")
        missing = [
            TestResult(t, m).set(NOT_TESTED, f"not reached: {reason}")
            for t, m in self.planned()
            if (t, m) not in done
        ]
        safety = [
            TestResult(name, required=False).set(
                NOT_TESTED, "electrical safety test not designed yet (spec section 11)"
            )
            for name in self.L["electrical_safety_tests"]
        ]
        return self.results + missing + safety

    def save_report(self, run_dir: Path) -> None:
        results = self.all_results()
        verdict, counts = overall(results)
        if self.b.run_result == ATE_ERROR:
            verdict = "NOT PASS"
        data = report.build(self, results, verdict, counts)
        path = report.write(run_dir, data)
        self.db.end_run(
            self.run_id,
            self.identity.to_dict(),
            verdict,
            counts,
            str(path),
            [r.to_dict() for r in results],
        )


def run_ate(
    bench: Bench,
    skills: Skills,
    db: Database,
    limits: dict[str, Any],
    seed: int | None = None,
    simulated: bool = True,
) -> AteRun:
    """Run inside an open Bench. Leaving the Bench saves the report in safe state."""
    run = AteRun(bench, skills, db, limits, seed, simulated)
    run.execute()
    return run
