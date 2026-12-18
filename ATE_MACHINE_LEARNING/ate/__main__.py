"""EV charger ATE, command line. Everything here runs on SIMULATED devices.

python -m ate health
    Health check of every link.
python -m ate run [--mode 0|1] [--load regen|resistive|none] [--fault NAME] [--seed N]
    A whole run of TC01-TC13 against the simulated station. The report is
    saved in runs/<time>/ (report.txt, report.json, connections.jsonl).
python -m ate partnumber add PART_NUMBER RATING_KW MODEL [--note TEXT]
python -m ate partnumber list
    The part number table (data/ate.sqlite). Entered once per type.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from .brain import Database, run_ate
from .connections import Bench, load
from .sim import SimWorld, make_devices
from .sim.world import FAULTS, SIM_PART_NUMBER

ROOT = Path(__file__).resolve().parents[1]
LIMITS = ROOT / "settings" / "limits.json"


def _run_dir(prefix: str) -> Path:
    settings = load()
    return ROOT / settings.log_dir / datetime.now().strftime(f"{prefix}_%Y%m%d_%H%M%S")


def health(_: argparse.Namespace) -> int:
    settings = load()
    run_dir = _run_dir("health")
    devices = make_devices(SimWorld(), list(settings.links))
    with Bench(settings, devices, run_dir) as bench:
        results = bench.health_all()
    for name, h in results.items():
        link = settings.links[name]
        status = "OK  " if h.ok else ("OFF " if not link.enabled else "FAIL")
        detail = repr(h.reply) if h.ok else f"{h.error} (side: {h.side})"
        sys.stdout.write(
            f"{status} {name:<10} {link.bus:<6} {h.seconds:6.3f} s  {detail}\n"
        )
    sys.stdout.write(f"journal: {run_dir / 'connections.jsonl'}\n")
    enabled = [h for n, h in results.items() if settings.links[n].enabled]
    return 0 if all(h.ok for h in enabled) else 1


def simulated_run(args: argparse.Namespace) -> int:
    """A simulated run uses its own database with one SIMULATED part number."""
    from .skills import Skills

    settings = load()
    limits = json.loads(LIMITS.read_text(encoding="utf-8"))
    run_dir = _run_dir("sim_run")
    db = Database(ROOT / settings.log_dir / "sim_ate.sqlite")
    db.add_part_number(
        SIM_PART_NUMBER,
        "7.4",
        "Spin LC",
        simulated=True,
        note="SIMULATION ONLY: made-up part number",
    )
    world = SimWorld(load_kind=args.load)
    world.charger.mode = args.mode
    world.charger.faults = set(args.fault or [])
    devices = make_devices(world, list(settings.links))
    with Bench(settings, devices, run_dir) as bench:
        run = run_ate(bench, Skills(bench), db, limits, seed=args.seed, simulated=True)
    sys.stdout.write((run_dir / "report.txt").read_text(encoding="utf-8"))
    sys.stdout.write(f"\nreport: {run_dir}\n")
    db.close()
    return 0 if run.finished else 1


def partnumber(args: argparse.Namespace) -> int:
    limits = json.loads(LIMITS.read_text(encoding="utf-8"))
    db = Database(ROOT / limits["database"])
    if args.action == "add":
        if args.rating not in limits["ratings"]:
            sys.stderr.write(f"rating must be one of {sorted(limits['ratings'])}\n")
            return 2
        if args.model not in limits["models"].values():
            sys.stderr.write(
                f"model must be one of {sorted(limits['models'].values())}\n"
            )
            return 2
        db.add_part_number(args.part_number, args.rating, args.model, note=args.note)
    for p in db.part_numbers():
        sim = "  SIMULATED" if p.simulated else ""
        sys.stdout.write(
            f"{p.part_number}  {p.rating_kw} kW  {p.model}  {p.note}{sim}\n"
        )
    db.close()
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ate",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("health").set_defaults(fn=health)
    run = sub.add_parser("run")
    run.add_argument(
        "--mode",
        type=int,
        choices=(0, 1),
        default=0,
        help="the mode the simulated charger arrives in",
    )
    run.add_argument("--load", choices=("regen", "resistive", "none"), default="regen")
    run.add_argument(
        "--fault",
        action="append",
        choices=sorted(FAULTS),
        help="a simulated charger fault (repeat for several)",
    )
    run.add_argument("--seed", type=int, default=None)
    run.set_defaults(fn=simulated_run)
    pn = sub.add_parser("partnumber")
    pn.add_argument("action", choices=("add", "list"))
    pn.add_argument("part_number", nargs="?")
    pn.add_argument("rating", nargs="?", help="kW: 3.3, 7.4, 11 or 22")
    pn.add_argument("model", nargs="?", help="Spin LC, Spin HC, Spin NAND or Spin GD")
    pn.add_argument("--note", default="")
    pn.set_defaults(fn=partnumber)
    args = parser.parse_args(argv)
    if args.command == "partnumber" and args.action == "add" and not args.model:
        parser.error("partnumber add needs PART_NUMBER RATING_KW MODEL")
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
