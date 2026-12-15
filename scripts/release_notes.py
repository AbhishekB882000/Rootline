"""Release notes from CHANGELOG.md (P7 7.4 step 2).

    python scripts/release_notes.py 1.0.0 [--latest-json PATH --url ZIP_URL] [--notes-file PATH]

Prints the CHANGELOG section of that version. --latest-json writes the agent update file
{"version", "url", "notes"} served by the hosted portal at /agent/latest.json."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def section(version: str, text: str) -> str:
    m = re.search(rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.M | re.S)
    if not m:
        raise SystemExit(f"CHANGELOG.md has no section for {version}")
    return m.group(1).strip()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("version")
    ap.add_argument("--latest-json")
    ap.add_argument("--url")
    ap.add_argument("--notes-file")
    args = ap.parse_args(argv)
    notes = section(args.version, (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
    if args.latest_json:
        if not args.url:
            ap.error("--latest-json needs --url")
        p = Path(args.latest_json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"version": args.version, "url": args.url, "notes": notes}, indent=2) + "\n",
                     encoding="utf-8")
    if args.notes_file:
        p = Path(args.notes_file)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(notes + "\n", encoding="utf-8")
    # UTF-8 whatever the console: a Windows runner's cp1252 can't print "→" and would fail the release.
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdout.write(notes + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
