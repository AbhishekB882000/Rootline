"""How many of the catalogue's tests run fully automatic, prompted or manual TODAY.

A level-A test counts as prompted today if it needs an instrument that only has a manual driver
for now (EV simulator, leakage circuit, IO board, mains switch, AC source) or has a prompt step.

    .venv\\Scripts\\python.exe tools\\automation_levels.py"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

MANUAL_TODAY = {"ev", "leak", "io", "mains", "acsrc"}


def main() -> int:
    from evac import catalogue
    from evac.core.runner import instruments_needed
    cat = catalogue.load()
    out = {"automatic": [], "prompted": [], "manual": []}
    why = {}
    for t in cat.entries:
        if t.level == "M":
            out["manual"].append(t.id)
            continue
        if t.level == "S":
            out["prompted"].append(t.id)
            continue
        calls = t.calls("steps") if not t.generate else (cat.children(t.id)[0].calls("steps") if cat.children(t.id) else [])
        names = set(instruments_needed(cat.children(t.id)[0] if t.generate and cat.children(t.id) else t))
        # run(X) sub-tests bring their own instruments
        for c in calls:
            if c.name == "run" and c.args:
                sub = cat.by_id(c.args[0].text)
                if sub is not None:
                    names |= set(instruments_needed(sub))
        if any(c.name in ("check_charging", "drive_state", "trigger") for c in calls):
            names.add("ev")
        manual = names & MANUAL_TODAY
        if manual or any(c.name == "prompt" for c in calls):
            out["prompted"].append(t.id)
            why[t.id] = ", ".join(sorted(manual)) or "prompt step"
        else:
            out["automatic"].append(t.id)
    for k, v in out.items():
        print(f"{k}: {len(v)}")
        print("   " + " ".join(v))
    print("level-A tests prompted today because of:", "; ".join(f"{k} ({v})" for k, v in why.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
