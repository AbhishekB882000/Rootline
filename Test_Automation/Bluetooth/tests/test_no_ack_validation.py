"""The validation cases of 4_Validation_Python_BLE_OTA_Guide.md section 7, run with the production
mode 0 sender against the simulated charger (times x0.1). On a real charger, run
``python -m validation.ble_ota_mode0 --address ... --file ...`` instead."""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from validation.mode0_cases import CASES, FAIL, NA, PASS, Ctx, run_cases  # noqa: E402
from validation.mode0_sim import Mode0ChargerSim, SimRig  # noqa: E402

NOT_APPLICABLE = {16, 24}  # variable payload (sender uses one size), mode 1 (not part of mode 0)


class ValidationCasesTest(unittest.TestCase):
    def test_every_case_against_the_simulated_charger(self) -> None:
        lines: list[str] = []

        async def main():
            sim = Mode0ChargerSim(scale=0.1, charging=False)
            rig = SimRig(sim)
            ctx = Ctx(data=os.urandom(40_000), log=lines.append, settle_s=0)
            await rig.connect()
            try:
                results = await run_cases(rig, ctx, [n for n in CASES if n != 26])
                sim.charging = True
                ctx.charging = True
                results += await run_cases(rig, ctx, [26])
            finally:
                await sim.close()
            return results

        results = asyncio.run(main())
        by_number = {r.number: r for r in results}
        self.assertEqual(set(by_number), set(CASES))
        for number, result in by_number.items():
            with self.subTest(case=number, name=result.name):
                expected = NA if number in NOT_APPLICABLE else PASS
                self.assertEqual(result.status, expected, result.detail)
        self.assertNotIn(FAIL, {r.status for r in results}, "\n".join(lines))


if __name__ == "__main__":
    unittest.main()
