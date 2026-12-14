"""Read Docklight .txt logs: every historical file first, then live-tail the newest."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable, List, Optional

from packet_decoder import parse_rx_line

POLL_SECONDS = 0.25


def text_logs(folder, exclude: Optional[Path] = None) -> List[Path]:
    """.txt files in the folder, oldest first. `exclude` is the file this app is writing right now."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    files = []
    for path in folder.glob("*.txt"):
        try:
            if exclude is None or path.resolve() != exclude.resolve():
                files.append((path.stat().st_mtime, path))
        except OSError:
            continue
    return [path for _, path in sorted(files, key=lambda item: (item[0], item[1].name))]


class LogFileReader:
    def __init__(
        self,
        folder,
        on_bytes: Callable[[bytes, str, bool], None],
        on_file: Callable[[str], None],
        on_history_done: Callable[[], None],
        on_new_file: Callable[[], None],
        exclude: Callable[[], Optional[Path]] = lambda: None,
    ):
        self._folder = Path(folder)
        self._on_bytes = on_bytes
        self._on_file = on_file
        self._on_history_done = on_history_done
        self._on_new_file = on_new_file
        self._exclude = exclude
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def newest(self) -> Optional[Path]:
        files = text_logs(self._folder, self._exclude())
        return files[-1] if files else None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="file-reader", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(timeout=3)

    def _run(self) -> None:
        files = text_logs(self._folder, self._exclude())
        if not files:
            return
        offset = 0
        current = files[-1]
        for path in files:
            if self._stop.is_set():
                return
            self._on_new_file()
            self._on_file(path.name)
            offset = self._read_new(path, 0, quiet=True)
        self._on_history_done()

        while not self._stop.wait(POLL_SECONDS):
            newest = self.newest()
            if newest is not None and newest != current:
                self._read_new(current, offset, quiet=False)
                current, offset = newest, 0
                self._on_new_file()
                self._on_file(current.name)
            offset = self._read_new(current, offset, quiet=False)

    def _read_new(self, path: Path, offset: int, quiet: bool) -> int:
        """Decode whole lines after `offset`; a half-written last line waits for the next read."""
        try:
            with open(path, "rb") as handle:
                if handle.seek(0, 2) < offset:
                    offset = 0  # the file was replaced or truncated
                handle.seek(offset)
                while not self._stop.is_set():
                    line = handle.readline()
                    if not line.endswith(b"\n"):
                        break
                    offset += len(line)
                    parsed = parse_rx_line(line.decode("utf-8", "replace"))
                    if parsed:
                        self._on_bytes(bytes(parsed[1]), parsed[0], quiet)
        except OSError:
            pass  # reviewed: the input file is unreadable now: the next poll tries again
        return offset
