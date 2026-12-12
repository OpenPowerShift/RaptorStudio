"""A batch's event logs kept on disk, one run at a time.

A run's event log is one line per event, so a batch of a large model on a
long horizon writes millions of lines: about 50 MB of Python objects per run
for a 900-block model over ten years. Kept in a list for the whole batch, the
logs were the largest thing a run held in memory, and the GUI's Event Log
recording is on by default.

`EventLogStore` keeps each finished run as one compressed block in a temp
file and reads a run back only when it is asked for, so a batch holds one
run's log in memory however many runs it has. It behaves like the
`list[list[str]]` the engine used to return (`len`, indexing, iteration,
truthiness), so the readers that show or export one run at a time need no
change; the readers that want a count use `total_lines` and `has_lines`,
which never load a run.

A very long batch need not keep every run's log even on disk: `keep` stores
the first N runs in full and only counts the rest (`dropped_runs`). Every
run still feeds the downtime fold while it is live; only the later runs'
archived text is gone.

Lines come back exactly as they went in: a `LogLine` keeps its fields and
element id (the downtime attribution and the event-log tags read them).

`DroppedLogs` is the same interface for a batch that needs each run's log
only while the run is being folded (the downtime attribution) and keeps
none of them.

The temp file is removed by `close()`, or when the store is garbage
collected.
"""
from __future__ import annotations

import os
import pickle
import tempfile
import threading
import weakref
import zlib
from collections.abc import Iterable, Iterator, Sequence
from typing import Any

from raptor.core.portable_io import pread, pwrite

from raptor.core.engine.eventlog import LogLine

#: zlib level: event-log text compresses about tenfold even at the fastest
#: level, and a run is written once and read rarely.
_LEVEL = 1


def _encode(lines: Iterable[str]) -> tuple[bytes, int]:
    records: list[Any] = []
    for line in lines:
        if isinstance(line, LogLine):
            records.append((str(line), line.time, line.type, line.name,
                            line.action, line.comment, line.element))
        else:
            records.append(str(line))
    blob = zlib.compress(pickle.dumps(records, protocol=pickle.HIGHEST_PROTOCOL),
                         _LEVEL)
    return blob, len(records)


def _decode(blob: bytes) -> list[str]:
    # Only ever reads a file this process (or its own worker) wrote.
    records = pickle.loads(zlib.decompress(blob))  # noqa: S301
    return [LogLine(*r) if isinstance(r, tuple) else r for r in records]


def _remove(fd: int, path: str) -> None:
    try:
        os.close(fd)
    except OSError:
        pass
    try:
        os.remove(path)
    except OSError:
        pass


class EventLogStore(Sequence[list[str]]):
    """Each run's event log, compressed in a temp file; see the module."""

    def __init__(self, directory: str | None = None, *,
                 keep: int | None = None) -> None:
        """`keep`: store the full log for the first N runs only; None keeps
        every run. Runs past the limit still occupy their position (so run
        numbers line up) but read back empty."""
        fd, self.path = tempfile.mkstemp(prefix="raptor_event_log_",
                                         suffix=".bin", dir=directory or None)
        self._fd = fd
        self.directory = directory or None
        self.keep = None if keep is None else max(0, int(keep))
        #: (offset, bytes, lines) per run
        self._index: list[tuple[int, int, int]] = []
        self._end = 0
        self._total = 0
        self._closed = False
        # The engine appends from a worker thread while the GUI reads.
        self._lock = threading.Lock()
        self._cache: tuple[int, list[str]] | None = None
        self._finalizer = weakref.finalize(self, _remove, fd, self.path)

    # -- writing ------------------------------------------------------------
    def _write(self, blob: bytes, lines: int) -> None:
        with self._lock:
            if self._closed:
                return
            view = memoryview(blob)
            offset = self._end
            while view:
                written = pwrite(self._fd, view, self._end)
                self._end += written
                view = view[written:]
            self._index.append((offset, len(blob), lines))
            self._total += lines

    def append(self, lines: Iterable[str]) -> None:
        """Add one run's log (an empty one too: run positions are kept)."""
        if self.keep is not None and len(self._index) >= self.keep:
            with self._lock:
                if self._closed:
                    return
                self._index.append((self._end, 0, 0))
            return
        self._write(*_encode(lines))

    def extend(self, runs: Iterable[Iterable[str]]) -> None:
        for lines in runs:
            self.append(lines)

    def adopt(self, path: str, index: Sequence[tuple[int, int, int]]) -> None:
        """Append the runs of another store's file (a worker process's share
        of a parallel batch, see `detach`) without decoding them, then
        delete that file. The parent's `keep` limit still applies: a
        worker's later runs occupy their position but store nothing."""
        try:
            with open(path, "rb") as src:
                for offset, size, lines in index:
                    if self.keep is not None and len(self._index) >= self.keep:
                        with self._lock:
                            if not self._closed:
                                self._index.append((self._end, 0, 0))
                        continue
                    src.seek(offset)
                    blob = src.read(size)
                    self._write(blob, lines)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def detach(self) -> tuple[str, list[tuple[int, int, int]]]:
        """Stop owning the file and hand it over: its path and run index,
        for the parent process to `adopt`."""
        with self._lock:
            self._closed = True
            self._finalizer.detach()
            os.close(self._fd)
            return self.path, list(self._index)

    # -- reading ------------------------------------------------------------
    def __len__(self) -> int:
        return len(self._index)

    def __bool__(self) -> bool:
        return bool(self._index)

    def __getitem__(self, i):  # type: ignore[override]
        if isinstance(i, slice):
            return [self[k] for k in range(*i.indices(len(self)))]
        n = len(self._index)
        if i < 0:
            i += n
        if not 0 <= i < n:
            raise IndexError("event log run index out of range")
        cache = self._cache
        if cache is not None and cache[0] == i:
            return list(cache[1])
        with self._lock:
            if self._closed:
                return []
            offset, size, _lines = self._index[i]
            blob = pread(self._fd, size, offset) if size else b""
        lines = _decode(blob) if blob else []
        self._cache = (i, lines)
        return list(lines)

    def __iter__(self) -> Iterator[list[str]]:
        for i in range(len(self)):
            yield self[i]

    def line_count(self, i: int) -> int:
        return self._index[i][2]

    @property
    def total_lines(self) -> int:
        return self._total

    @property
    def has_lines(self) -> bool:
        return self._total > 0

    @property
    def kept_runs(self) -> int:
        """How many runs have a stored log (all of them unless `keep` is
        set)."""
        if self.keep is None:
            return len(self._index)
        return min(len(self._index), self.keep)

    @property
    def dropped_runs(self) -> int:
        """Runs whose log was only counted, not stored (see `keep`)."""
        return len(self._index) - self.kept_runs

    def size_bytes(self) -> int:
        return self._end

    def filtered(self, fn) -> EventLogStore:
        """A new store with `fn(run_lines)` applied to every run (the
        Developer event-log filter), read and written one run at a time."""
        out = EventLogStore(self.directory, keep=self.keep)
        for lines in self:
            out.append(fn(lines))
        return out

    def close(self) -> None:
        """Delete the file. Reads then return empty runs."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._cache = None
        self._finalizer()


class DroppedLogs(Sequence[list[str]]):
    """Runs counted, logs not kept: every run reads back empty."""

    def __init__(self) -> None:
        self._runs = 0

    def append(self, lines: Iterable[str]) -> None:
        self._runs += 1

    def extend(self, runs: Iterable[Iterable[str]]) -> None:
        for lines in runs:
            self.append(lines)

    def __len__(self) -> int:
        return self._runs

    def __getitem__(self, i):  # type: ignore[override]
        if isinstance(i, slice):
            return [[] for _ in range(*i.indices(self._runs))]
        if not -self._runs <= i < self._runs:
            raise IndexError("event log run index out of range")
        return []

    total_lines = 0
    has_lines = False
    kept_runs = 0

    @property
    def dropped_runs(self) -> int:
        return self._runs

    def line_count(self, i: int) -> int:
        return 0

    def close(self) -> None:
        pass


def total_lines(logs: Any) -> int:
    """Event-log lines across a batch's runs, without loading a stored run."""
    if logs is None:
        return 0
    count = getattr(logs, "total_lines", None)
    if isinstance(count, int):
        return count
    return sum(len(run) for run in logs)


def has_lines(logs: Any) -> bool:
    """Whether any run of a batch has an event-log line."""
    if not logs:
        return False
    flag = getattr(logs, "has_lines", None)
    if isinstance(flag, bool):
        return flag
    return any(bool(run) for run in logs)


def nonempty_count(logs: Any) -> int | None:
    """How many runs have lines (None when that needs a pass over the
    runs, as for a one-shot iterator)."""
    counts = getattr(logs, "line_count", None)
    if counts is not None:
        return sum(1 for i in range(len(logs)) if counts(i))
    if isinstance(logs, (list, tuple)):
        return sum(1 for run in logs if run)
    return None


def nonempty_runs(logs: Any) -> Iterator[list[str]]:
    """The runs that have lines, loaded one at a time."""
    if not logs:
        return
    counts = getattr(logs, "line_count", None)
    for i in range(len(logs)):
        if counts is not None and not counts(i):
            continue
        run = logs[i]
        if run:
            yield run


def read_detached(path: str, index: Sequence[tuple[int, int, int]]
                  ) -> Iterator[list[str]]:
    """The runs of a detached store's file (`EventLogStore.detach`), one at a
    time; the file is deleted once read (or when the reader is dropped)."""
    try:
        with open(path, "rb") as src:
            for offset, size, _lines in index:
                if not size:
                    yield []
                    continue
                src.seek(offset)
                yield _decode(src.read(size))
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
