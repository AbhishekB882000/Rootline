"""Release and tree content check (P7 7.1 clean-tree, 7.4 step 3; 03 step 1.2) [B7-003, B5-001].

    python scripts/check_release_content.py --git          # tracked files (git ls-files)
    python scripts/check_release_content.py --zip FILE     # a release zip
    python scripts/check_release_content.py --tools        # Test_Automation/tools.json vs its schema

Fails (exit 1) on keys, certificates, per-PC settings, tool output, dependency folders and
"Copy" duplicates. Prints every offending path. Standard library only, except --tools, which
needs jsonschema (rootline_common's dependency)."""
from __future__ import annotations

import argparse
import fnmatch
import json
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent

# Folder names that are tool output or installed dependencies, never source.
BAD_DIRS = {"logs", "results", "sessions", "node_modules", ".venv", "__pycache__"}
BAD_NAMES = ["*.key", "*.pem", "*.pfx", "*.p12", "*_settings.json", "* - copy*", "copy of *", "*(copy)*", "*.env", ".env.*"]
# Allowed although they match a pattern above: shipped defaults and the env template.
ALLOWED = ["*_settings.defaults.json", ".env.example"]


def problem(path: str) -> str | None:
    parts = PurePosixPath(path.replace("\\", "/")).parts
    name = parts[-1].lower() if parts else ""
    for folder in (p.lower() for p in parts[:-1]):
        if folder in BAD_DIRS:
            return f"inside a {folder} folder"
        if folder.endswith("_certs"):
            return "inside a *_Certs folder"
    if any(fnmatch.fnmatch(name, a.lower()) for a in ALLOWED):
        return None
    for pattern in BAD_NAMES:
        if fnmatch.fnmatch(name, pattern):
            return f"matches {pattern}"
    return None


def check(paths: list[str], what: str) -> int:
    bad = [(p, why) for p in paths if (why := problem(p))]
    for p, why in bad:
        print(f"NOT ALLOWED in {what}: {p} ({why})")
    print(f"{what}: {len(paths)} files checked, {len(bad)} not allowed")
    return 1 if bad else 0


def git_files() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True).stdout
    return [p for p in out.decode("utf-8").split("\0") if p]


def zip_files(path: str) -> list[str]:
    with zipfile.ZipFile(path) as z:
        return [n for n in z.namelist() if not n.endswith("/")]


def check_tools() -> int:
    import jsonschema
    schema = json.loads((ROOT / "shared" / "tools.schema.json").read_text(encoding="utf-8"))
    data = json.loads((ROOT / "Test_Automation" / "tools.json").read_text(encoding="utf-8"))
    errors = list(jsonschema.Draft202012Validator(schema).iter_errors(data))
    for e in errors:
        print(f"tools.json: {'.'.join(str(p) for p in e.path) or '(root)'}: {e.message}")
    print(f"tools.json: {'valid' if not errors else f'{len(errors)} problems'}")
    return 1 if errors else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--git", action="store_true")
    ap.add_argument("--zip")
    ap.add_argument("--tools", action="store_true")
    args = ap.parse_args(argv)
    if not (args.git or args.zip or args.tools):
        ap.error("give --git, --zip FILE or --tools")
    rc = 0
    if args.git:
        rc |= check(git_files(), "git ls-files")
    if args.zip:
        rc |= check(zip_files(args.zip), Path(args.zip).name)
    if args.tools:
        rc |= check_tools()
    return rc


if __name__ == "__main__":
    sys.exit(main())
