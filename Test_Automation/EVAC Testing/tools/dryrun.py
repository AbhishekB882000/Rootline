"""End-to-end dry run with the simulated drivers.

    .venv\\Scripts\\python.exe tools\\dryrun.py                  every variant, every test
    .venv\\Scripts\\python.exe tools\\dryrun.py --variant SPIN_AIR_LC --tests PWR-01 CP-06
    .venv\\Scripts\\python.exe tools\\dryrun.py --groups OCPP

Prints the verdicts per variant and lists every FAIL / ERROR. 'code errors' are ERRORs caused by a
Python exception (a bug in this tool, not a simulated charger fault); the exit code is 1 if any.

It uses its own Rootline config in a temporary folder (the real config is never touched); the runs
are sessions in ``--out`` (a data folder, default a temporary folder): never the program folder."""
from __future__ import annotations

import argparse
import copy
import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))

#: firmware versions from docs/EVAC_Charger_Info_Sheet.xlsx (Spin Free ones are placeholders)
VARIANT_FW = {"SPIN_AIR_HC": "35.24.10.4", "SPIN_AIR_LC": "35.32.9.76", "SPIN_AIR_NAND": "35.39.4.13",
              "SPIN_AIR_GD": "35.46.0.50", "SPIN_FREE_13A": "1.0.0.13", "SPIN_FREE_16A": "1.0.0.16",
              "SPIN_FREE_32A": "1.0.0.32"}
CODE_ERRORS = ("TypeError", "AttributeError", "KeyError", "IndexError", "NameError", "ValueError", "ZeroDivisionError",
               "UnboundLocalError", "RecursionError", "internal error", "ExprError")


def profile_for(variant: str, cat) -> dict:
    from evac.profile import load_profile
    p = copy.deepcopy(load_profile("sim_dryrun"))
    p["variant"] = variant
    flags = cat.variant_flags(variant)
    fw = VARIANT_FW.get(variant, "35.0.0.1")
    p["cfg"]["expected_fw"] = fw
    p["cfg"]["fw_app_path"] = f"sim_assets/app_{fw}.bin"
    # D-48: factory reset value 3 keeps the rated current; these are the codes it returns to defaults
    p["cfg"]["factory_defaults"] = {"0x32": 1234567, "0x34": 1, "0xAD": 0, "0xC2": 0, "0xBD": 0}
    if variant.startswith("SPIN_AIR") and 3 not in (flags.get("phases") or [1]):
        p["cfg"]["temp_scheme"] = "track"                     # D-01: single-phase LC/NAND
        p.setdefault("sim", {}).setdefault("firmware", {})["temp_scheme"] = "track"
    if variant == "SPIN_AIR_HC":
        p["limits"]["temp_derate_c"] = 80                     # D-01: HC 80 C, hysteresis 15 C
        p.setdefault("sim", {}).setdefault("firmware", {}).update(derate_c=80.0, derate_hyst_c=15.0, rcd_recovery="stopped")
        p["cfg"]["rcd_recovery_policy"] = "stopped"           # D-26: HC latches on the 1st trip
    return p


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--variant", nargs="*")
    ap.add_argument("--tests", nargs="*")
    ap.add_argument("--groups", nargs="*")
    ap.add_argument("--out", help="data folder for the run sessions (default: a temporary folder)")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    from rootline_common import config as rl_config
    from rootline_common import paths as rl_paths
    tmp = Path(tempfile.mkdtemp(prefix="evac_dryrun_"))
    root = Path(args.out).resolve() if args.out else tmp / "data"
    os.environ[rl_paths.CONFIG_DIR_ENV] = str(tmp / "config")      # never the real %APPDATA%\Rootline
    rl_config.set_data_root(root, actor="EVAC dry run")
    print(f"Run sessions in {root / 'EVAC'}")
    from evac import catalogue
    from evac.core.runner import Runner
    cat = catalogue.load()
    if cat.error_count:
        for i in cat.issues:
            print(i)
        return 1
    variants = args.variant or list(cat.variants)
    total_code_errors = 0
    summary = {}
    for v in variants:
        prof = profile_for(v, cat)
        ids = None
        if args.tests or args.groups:
            ids = [t.id for t in cat.tests if (args.tests and (t.id in args.tests or t.parent in args.tests))
                   or (args.groups and t.group in args.groups)]
        t0 = time.time()
        r = Runner(cat, prof)
        try:
            r.run(ids)
        finally:
            r.shutdown()
        latest = r.store.latest()
        counts: dict[str, int] = {}
        for res in latest.values():
            counts[res.verdict.value] = counts.get(res.verdict.value, 0) + 1
        code = [res for res in latest.values() if res.verdict.value == "ERROR" and any(c in res.reason for c in CODE_ERRORS)]
        total_code_errors += len(code)
        summary[v] = {"counts": counts, "seconds": round(time.time() - t0, 1), "dir": str(r.run_dir.relative_to(root)),
                      "code_errors": len(code)}
        print(f"\n=== {v}: {counts}  ({time.time() - t0:.0f} s real)  {r.run_dir.relative_to(root)}")
        if not args.quiet:
            for res in sorted(latest.values(), key=lambda x: x.id):
                if res.verdict.value in ("FAIL", "ERROR"):
                    print(f"  {res.verdict.value:5} {res.id:18} {res.reason[:220]}")
        for res in code:
            print(f"  CODE ERROR {res.id}: {res.reason}\n{res.error[-1500:]}")
    with open(root / f"dryrun_summary_{os.getpid()}.json", "x", encoding="utf-8") as f:    # the dry run's own folder
        f.write(json.dumps(summary, indent=2))
    print("\nSUMMARY", json.dumps(summary, indent=1))
    return 1 if total_code_errors else 0


if __name__ == "__main__":
    sys.exit(main())
