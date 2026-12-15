"""Build Rootline-Setup-<version>.exe, the one-click agent installer, from the release zip.

    python scripts/build_installer.py --zip release/Rootline_vX.Y.Z.zip --out release

1. Unzips the release zip (scripts/build_release_zip.py: agent, tools, local portal, portable Node).
2. Downloads the python.org Python 3.12 installer and checks it against the SHA256 pinned below
   and, on Windows, its Authenticode signature (Python Software Foundation).
3. Runs Inno Setup (ISCC.exe) on installer/Rootline.iss and adds the installer's SHA256 to
   SHA256SUMS.txt next to it.

Needs Inno Setup 6 (ISCC.exe on PATH or in its default folders). Standard library only."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# The last Python 3.12 release with a Windows installer (3.12 gets source-only security fixes now).
# The tools need 3.12 with tkinter, which the embeddable and NuGet builds leave out.
PYTHON_VERSION = "3.12.10"
PYTHON_URL = f"https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-amd64.exe"
PYTHON_SHA256 = "67b5635e80ea51072b87941312d00ec8927c4db9ba18938f7ad2d27b328b95fb"
PYTHON_SIGNER = "Python Software Foundation"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def python_installer(cache: Path) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    exe = cache / f"python-{PYTHON_VERSION}-amd64.exe"
    if not exe.is_file() or sha256(exe) != PYTHON_SHA256:
        with urllib.request.urlopen(PYTHON_URL, timeout=300) as r:  # noqa: S310 - fixed https URL
            exe.write_bytes(r.read())
    got = sha256(exe)
    if got != PYTHON_SHA256:
        raise SystemExit(f"{exe.name}: SHA256 {got} is not the pinned {PYTHON_SHA256}")
    if os.name == "nt":
        ps = (f"$s = Get-AuthenticodeSignature -LiteralPath '{exe}'; "
              "Write-Output ($s.Status.ToString() + '|' + $s.SignerCertificate.Subject)")
        # Windows PowerShell started from PowerShell 7 (a GitHub `shell: pwsh` step) inherits its
        # PSModulePath and then fails to load PowerShell 7's Microsoft.PowerShell.Security module.
        env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
                           capture_output=True, text=True, env=env)
        if r.returncode != 0:
            raise SystemExit(f"{exe.name}: the signature check failed to run: {(r.stderr or r.stdout).strip()[:800]}")
        out = r.stdout.strip()
        status, _, subject = out.partition("|")
        if status != "Valid" or f"O={PYTHON_SIGNER}" not in subject:
            raise SystemExit(f"{exe.name}: signature is {status} ({subject}), expected a valid {PYTHON_SIGNER} signature")
    print(f"python {PYTHON_VERSION}: SHA256 verified ({got})")
    return exe


def find_iscc(given: Path | None = None) -> Path:
    if given:
        if not given.is_file():
            raise SystemExit(f"ISCC.exe not found at {given}")
        return given
    found = shutil.which("ISCC") or shutil.which("iscc")
    candidates = [Path(found)] if found else []
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
        if base:
            candidates.append(Path(base) / "Inno Setup 6" / "ISCC.exe")
    for c in candidates:
        if c.is_file():
            return c
    raise SystemExit("Inno Setup 6 (ISCC.exe) not found: install it from https://jrsoftware.org/isinfo.php")


def numeric_version(version: str) -> str:
    """1.0.0-rc.1 -> 1.0.0.0 (Windows file versions are four numbers)."""
    nums = [int(n) for n in re.findall(r"\d+", version.split("-", 1)[0])][:3]
    return ".".join(str(n) for n in (nums + [0, 0, 0])[:3]) + ".0"


def hosted_url() -> str:
    defaults = json.loads((ROOT / "agent" / "defaults.json").read_text(encoding="utf-8"))
    url = defaults.get("hostedOrigin")
    if not isinstance(url, str) or not url.startswith("https://"):
        raise SystemExit("agent/defaults.json has no https hostedOrigin: the installer opens that portal")
    return url


def build(zip_path: Path, out_dir: Path, cache: Path, iscc_path: Path | None = None) -> Path:
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    out_dir.mkdir(parents=True, exist_ok=True)
    py = python_installer(cache)
    iscc = find_iscc(iscc_path)
    print(f"Inno Setup: {iscc}")
    with tempfile.TemporaryDirectory(prefix="rootline-setup-") as tmp:
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(tmp)
        tops = [p for p in Path(tmp).iterdir() if p.is_dir()]
        if len(tops) != 1 or not (tops[0] / "agent" / "agent.mjs").is_file():
            raise SystemExit(f"{zip_path} is not a Rootline release zip (one top folder with agent/agent.mjs)")
        src = tops[0]
        if not (src / "runtime" / "node" / "node.exe").is_file():
            raise SystemExit(f"{zip_path} has no runtime/node/node.exe: build it without --no-node")
        cmd = [str(iscc), "/Q",
               f"/DAppVersion={version}", f"/DNumVersion={numeric_version(version)}",
               f"/DSourceDir={src}", f"/DPythonExe={py}", f"/DHostedUrl={hosted_url()}",
               f"/DOutputDir={out_dir.resolve()}", str(ROOT / "installer" / "Rootline.iss")]
        subprocess.run(cmd, check=True)
    exe = out_dir / f"Rootline-Setup-{version}.exe"
    if not exe.is_file():
        raise SystemExit(f"Inno Setup did not write {exe}")
    sums = out_dir / "SHA256SUMS.txt"
    lines = [ln for ln in (sums.read_text(encoding="ascii").splitlines() if sums.is_file() else []) if not ln.endswith(f"  {exe.name}")]
    lines.append(f"{sha256(exe)}  {exe.name}")
    sums.write_text("\n".join(lines) + "\n", encoding="ascii")
    print(f"{exe} ({exe.stat().st_size // (1024 * 1024)} MiB)")
    return exe


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the Rootline agent installer from the release zip.")
    ap.add_argument("--zip", required=True, type=Path, help="Rootline_vX.Y.Z.zip from build_release_zip.py")
    ap.add_argument("--out", default="release", type=Path)
    ap.add_argument("--cache", default=Path(tempfile.gettempdir()) / "rootline-installer-cache", type=Path,
                    help="where the Python installer is kept between builds")
    ap.add_argument("--iscc", type=Path, help="ISCC.exe to use (default: PATH, then the usual Inno Setup 6 folders)")
    args = ap.parse_args(argv)
    build(args.zip, args.out, args.cache, args.iscc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
