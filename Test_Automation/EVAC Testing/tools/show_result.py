"""Print the step log, judges and notes of tests in the newest (or a given) run folder.

    .venv\\Scripts\\python.exe tools\\show_result.py PWR-07 [--dir Results/...]"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

APP = Path(__file__).resolve().parent.parent


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="+")
    ap.add_argument("--dir")
    a = ap.parse_args()
    if a.dir:
        d = APP / a.dir
    else:
        d = max((p.parent for p in (APP / "Results").glob("**/results.json")), key=lambda p: p.stat().st_mtime)
    rows = json.loads((d / "results.json").read_text(encoding="utf-8"))
    print(d)
    for r in rows:
        if r["id"] not in a.ids and not any(r["id"].startswith(i + ".") for i in a.ids):
            continue
        print(f"\n## {r['id']} #{r['attempt']} {r['verdict']}  {r['reason']}  ({r['duration_s']} s)")
        for s in r["steps"]:
            print(f"   {s['t']:>9}s +{s.get('dt', 0):<8} {'ok ' if s['ok'] else 'ERR'} {'  ' * s.get('depth', 0)}{s['src']}"
                  + (f"   !! {s['error']}" if s.get("error") else ""))
        for j in r["judges"]:
            print(f"   J {j['passed']}: {j['src']} measured={j['measured']} limit={j['limit']} {j['detail']}")
        for n in r["notes"]:
            print(f"   note: {n}")
        if r.get("error"):
            print(r["error"][-2000:])


if __name__ == "__main__":
    main()
