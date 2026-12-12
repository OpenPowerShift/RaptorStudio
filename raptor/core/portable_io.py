"""Positioned file I/O that also works on Windows.

Windows has no ``os.pwrite``/``os.pread``. The spool classes serialize access
to each descriptor (and the trial spool is single-threaded), so a
seek-then-read/write fallback is safe and keeps the same append/read pattern
without holding a whole spool in memory.

The fallback takes a module lock because seeking changes the descriptor's
shared file position; without it, two threads reading different runs could
interleave their seeks. On POSIX the native positioned calls are used and the
lock is not taken.
"""
from __future__ import annotations

import os
import threading

_HAS_PREAD = hasattr(os, "pread")
_HAS_PWRITE = hasattr(os, "pwrite")
_FALLBACK_LOCK = threading.Lock()


def pwrite(fd: int, data: bytes | memoryview, offset: int) -> int:
    """Write as much of ``data`` as possible at ``offset``; return the count."""
    if _HAS_PWRITE:
        return os.pwrite(fd, data, offset)
    with _FALLBACK_LOCK:
        os.lseek(fd, offset, os.SEEK_SET)
        return os.write(fd, data)


def pread(fd: int, size: int, offset: int) -> bytes:
    """Read up to ``size`` bytes at ``offset``; return what is available."""
    if not size:
        return b""
    if _HAS_PREAD:
        return os.pread(fd, size, offset)
    chunks: list[bytes] = []
    remaining = size
    with _FALLBACK_LOCK:
        os.lseek(fd, offset, os.SEEK_SET)
        while remaining:
            chunk = os.read(fd, remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    return b"".join(chunks)
