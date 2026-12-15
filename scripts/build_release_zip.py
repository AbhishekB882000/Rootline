"""Build Rootline_vX.Y.Z.zip (P7 7.4 step 3) [B7-003].

    python scripts/build_release_zip.py --out out [--node-version 22.24.0 | --no-node]

1. ``git archive HEAD``: only tracked files; ``.gitattributes`` export-ignore leaves out the
   review papers, implementation notes, CI and test suites.
2. Adds ``dist/`` (the local portal build: run ``vite build`` first).
3. Adds a portable Node runtime: ``node-v<version>-win-x64.zip`` from nodejs.org, checked
   against the published SHASUMS256.txt, ``node.exe`` (and its LICENSE) into ``runtime/node/``.
4. Runs the content check (scripts/check_release_content.py) on the result and writes
   ``SHA256SUMS.txt`` next to it.

Everything sits in one top folder, ``Rootline_vX.Y.Z/``. Standard library only."""
from __future__ import annotations

import argparse
import hashlib
import io
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_release_content import check  # noqa: E402

NODE_DIST = "https://nodejs.org/dist"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=120) as r:  # noqa: S310 - fixed https URL
        return r.read()


def node_runtime(version: str) -> dict[str, bytes]:
    """{relative path: bytes} for runtime/node, verified against SHASUMS256.txt."""
    name = f"node-v{version}-win-x64.zip"
    sums = fetch(f"{NODE_DIST}/v{version}/SHASUMS256.txt").decode("ascii")
    expected = next((line.split()[0] for line in sums.splitlines() if line.endswith(f"  {name}")), None)
    if not expected:
        raise SystemExit(f"{name} is not listed in SHASUMS256.txt for v{version}")
    data = fetch(f"{NODE_DIST}/v{version}/{name}")
    got = sha256(data)
    if got != expected:
        raise SystemExit(f"{name}: SHA256 {got} does not match the published {expected}")
    print(f"node {version}: SHA256 verified ({got})")
    files: dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for wanted in ("node.exe", "LICENSE"):
            files[f"runtime/node/{wanted}"] = z.read(f"node-v{version}-win-x64/{wanted}")
    return files


def build(out_dir: Path, version: str, node_version: str | None) -> Path:
    dist = ROOT / "dist"
    if not (dist / "index.html").is_file():
        raise SystemExit("dist/index.html is missing: run `npx vite build` first")
    top = f"Rootline_v{version}"
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{top}.zip"
    archive = subprocess.run(["git", "archive", "--format=zip", "HEAD"], cwd=ROOT, check=True,
                             capture_output=True).stdout
    extra = node_runtime(node_version) if node_version else {}
    with zipfile.ZipFile(io.BytesIO(archive)) as src, \
            zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for info in src.infolist():
            if info.is_dir():
                continue
            if info.filename.startswith("dist/"):
                continue  # the fresh build below replaces anything tracked there
            z.writestr(f"{top}/{info.filename}", src.read(info), zipfile.ZIP_DEFLATED)
        for f in sorted(dist.rglob("*")):
            if f.is_file():
                z.write(f, f"{top}/dist/{f.relative_to(dist).as_posix()}")
        for rel, data in extra.items():
            z.writestr(f"{top}/{rel}", data)
    with zipfile.ZipFile(target) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
    if check(names, target.name):
        target.unlink()
        raise SystemExit("content check failed: the zip was deleted")
    (out_dir / "SHA256SUMS.txt").write_text(f"{sha256(target.read_bytes())}  {target.name}\n", encoding="ascii")
    print(f"{target} ({target.stat().st_size // 1024} KiB)")
    return target


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the Rootline release zip.")
    ap.add_argument("--out", default="release")
    ap.add_argument("--node-version", help="default: .nvmrc")
    ap.add_argument("--no-node", action="store_true", help="leave out the portable Node runtime (local tests)")
    args = ap.parse_args(argv)
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    node_version = None if args.no_node else (args.node_version or (ROOT / ".nvmrc").read_text(encoding="utf-8").strip())
    build(Path(args.out), version, node_version)
    return 0


if __name__ == "__main__":
    sys.exit(main())
