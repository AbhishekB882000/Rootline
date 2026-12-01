"""Raw waveform files (CLAUDE.md rule 10; docs/SESSION_LOGGING_AND_REPORTS.md §3).

One ``<waveform_id>.npz`` per record: ``samples`` (float64 volts), ``raw`` (ADC codes, when the
instrument provided them) and ``meta`` (the JSON from :meth:`Waveform.metadata`). Everything is in
one file, so a single SHA-256 proves that the data a report cites has not changed.

NPZ was chosen over HDF5 to avoid a native dependency (see CLAUDE.md findings); the layout maps
one-to-one onto the HDF5 one in the docs if that is ever needed.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from oscilloscope.drivers.errors import OscilloscopeError
from oscilloscope.models.instrument import InstrumentInfo
from oscilloscope.models.settings import ChannelSettings
from oscilloscope.models.waveform import Waveform

FORMAT_VERSION = 1


class WaveformIntegrityError(OscilloscopeError):
    """The file is missing, unreadable or its hash doesn't match the one recorded in the session."""


@dataclass(frozen=True)
class StoredWaveform:
    waveform_id: str
    path: Path
    sha256: str


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def save_waveform(waveform: Waveform, folder: Path) -> StoredWaveform:
    """Write ``waveform`` atomically into ``folder`` and return its path and SHA-256."""
    folder.mkdir(parents=True, exist_ok=True)
    meta = dict(waveform.metadata(), format_version=FORMAT_VERSION)
    arrays: dict[str, np.ndarray] = {
        "samples": waveform.samples,
        "meta": np.array(json.dumps(meta, sort_keys=True)),
    }
    if waveform.raw is not None:
        arrays["raw"] = waveform.raw
    buffer = io.BytesIO()
    np.savez(buffer, **arrays)
    data = buffer.getvalue()
    path = folder / f"{waveform.waveform_id}.npz"
    tmp = path.with_suffix(".npz.tmp")
    with tmp.open("wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return StoredWaveform(waveform.waveform_id, path, hashlib.sha256(data).hexdigest())


def load_waveform(path: Path, expected_sha256: str | None = None) -> Waveform:
    """Read a stored waveform. With ``expected_sha256`` the file is verified first."""
    if not path.is_file():
        raise WaveformIntegrityError(f"Waveform file not found: {path}")
    if expected_sha256 is not None:
        actual = sha256_of(path)
        if actual != expected_sha256:
            raise WaveformIntegrityError(f"{path.name} has changed since it was recorded "
                                         f"(SHA-256 {actual[:12]}… ≠ {expected_sha256[:12]}…)")
    try:
        with np.load(path, allow_pickle=False) as npz:
            meta = json.loads(str(npz["meta"]))
            samples = np.array(npz["samples"], dtype=np.float64)
            raw = np.array(npz["raw"]) if "raw" in npz.files else None
    except (OSError, ValueError, KeyError) as exc:
        raise WaveformIntegrityError(f"Can't read {path.name}: {exc}") from exc
    if meta.get("format_version") != FORMAT_VERSION:
        raise WaveformIntegrityError(f"{path.name}: unsupported format version {meta.get('format_version')}")
    return Waveform(
        channel=meta["channel"],
        t0=float(meta["t0"]),
        dt=float(meta["dt"]),
        samples=samples,
        raw=raw,
        preamble=meta.get("preamble", {}),
        instrument=InstrumentInfo.from_dict(meta["instrument"]),
        settings=ChannelSettings.from_dict(meta["settings"]),
        origin=meta["origin"],
        acquired_at=datetime.fromisoformat(meta["acquired_at"]),
        waveform_id=meta["waveform_id"],
    )
