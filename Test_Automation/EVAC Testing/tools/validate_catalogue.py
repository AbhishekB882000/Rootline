"""Load and validate the catalogue; print every issue, the counts and the cfg keys profiles need.

    .venv\\Scripts\\python.exe tools\\validate_catalogue.py
Exit code 1 if there is any error."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    from evac import catalogue
    cat = catalogue.load()
    for issue in cat.issues:
        print(issue)
    gen = [t for t in cat.tests if t.parent]
    print(f"\n{len(cat.entries)} catalogue entries, {len(cat.tests)} runnable rows ({len(gen)} generated), "
          f"{cat.error_count} errors, {len(cat.issues) - cat.error_count} warnings")
    print("cfg keys:", ", ".join(cat.cfg_keys()))
    return 1 if cat.error_count else 0


if __name__ == "__main__":
    sys.exit(main())
