"""One-time moves out of the install folder [A1-001].

- ``migrate_settings``: an old ``<tool>_settings.json`` next to the program becomes the tool's
  section of config.json; the old file is renamed ``*.migrated``.
- ``migrate_certs``: certificates found inside the program folder are COPIED to
  ``certs_dir()\\<env>``. The originals are never deleted automatically: the user is told to.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any, Iterable

from . import audit, config, naming, paths

log = logging.getLogger("rootline.migrate")


def _inside_install(value: Any) -> bool:
    """A string that is an absolute path inside the Rootline install folder."""
    if not isinstance(value, str) or not value.strip():
        return False
    p = Path(value.strip())
    if not p.is_absolute():
        return False
    try:
        a = os.path.normcase(os.path.abspath(p))
        b = os.path.normcase(os.path.abspath(paths.install_dir()))
        return os.path.commonpath([a, b]) == b
    except ValueError:          # different drives
        return False


def _strip_install_paths(obj: Any, where: str = "") -> tuple[Any, list[str]]:
    """Drop every value that points inside the install folder (e.g. an old log folder: the data
    root replaces it). Returns (clean copy, dotted keys dropped)."""
    dropped: list[str] = []
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            key = f"{where}.{k}" if where else str(k)
            if _inside_install(v):
                dropped.append(key)
                continue
            out[k], sub = _strip_install_paths(v, key)
            dropped += sub
        return out, dropped
    if isinstance(obj, list):
        items = []
        for i, v in enumerate(obj):
            if _inside_install(v):
                dropped.append(f"{where}[{i}]")
                continue
            clean, sub = _strip_install_paths(v, f"{where}[{i}]")
            items.append(clean)
            dropped += sub
        return items, dropped
    return obj, dropped


def migrate_settings(code: str, old_file: os.PathLike[str] | str, *,
                     keys: Iterable[str] | None = None, section: str | None = None) -> dict[str, Any]:
    """Move ``old_file`` (JSON object) into ``config.json`` ``tools.<code>`` once, and return the
    tool's settings. Values already in config.json win. ``keys`` keeps only those keys; ``section``
    stores the file under that key of the tool's settings (e.g. RMS ``profiles``).

    An unreadable old file is left where it is and logged: the tool starts with its defaults."""
    old = Path(old_file)
    current = config.tool_settings(code)
    if not old.is_file():
        return current
    try:
        data = json.loads(old.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        log.warning("old settings %s could not be read (%s); left in place, defaults used", old, exc)
        return current
    if section is None and not isinstance(data, dict):
        log.warning("old settings %s are not a JSON object; left in place, defaults used", old)
        return current
    if keys is not None and isinstance(data, dict):
        wanted = set(keys)
        data = {k: v for k, v in data.items() if k in wanted}
    clean, dropped = _strip_install_paths(data)
    if section is not None:
        merged = dict(current)
        merged.setdefault(section, clean)
    else:
        merged = {**clean, **current}
    config.save_tool_settings(code, merged)
    target = naming.unique(old.with_name(old.name + ".migrated"))
    os.replace(old, target)
    log.info("settings for %s moved from %s to %s (old file renamed %s)%s", code, old, config.config_path(),
             target.name, f"; dropped install-folder paths: {', '.join(dropped)}" if dropped else "")
    audit.append("settings_migrated", tool=code, source=str(old), renamed=str(target), dropped=dropped)
    return config.tool_settings(code)


def migrate_certs(code: str, source: os.PathLike[str] | str, env: str) -> Path | None:
    """Copy the certificate folder ``source`` (inside the program folder) to ``certs_dir()\\<env>``.
    Existing files there are kept (never overwritten). Returns the destination, or None when there
    was nothing to copy. The originals stay: the log tells the user to delete them."""
    src = Path(source)
    if not src.is_dir():
        return None
    files = [p for p in src.rglob("*") if p.is_file()]
    if not files:
        return None
    dest = paths.certs_dir() / naming.safe_part(env, 40)
    copied, kept = [], []
    for f in files:
        target = dest / f.relative_to(src)
        if target.exists():
            kept.append(str(target.relative_to(dest)))
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, target)
        copied.append(str(target.relative_to(dest)))
    if copied:
        log.warning("%s: %d certificate file(s) copied from %s to %s. Delete the originals in the program "
                    "folder: certificates must not stay where the program is copied or zipped.",
                    code, len(copied), src, dest)
        audit.append("certs_copied", tool=code, source=str(src), dest=str(dest), files=len(copied))
    if kept:
        log.info("%s: %d certificate file(s) already in %s were kept", code, len(kept), dest)
    return dest
