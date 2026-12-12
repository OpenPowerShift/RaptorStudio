"""Positioned spool I/O on platforms without os.pread/os.pwrite (Windows)."""
from __future__ import annotations

import os

from raptor.core import portable_io
from raptor.core.engine.run_figures import FigureSpool, RunDetail


def _open(path):
    return os.open(path, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)


def test_positioned_roundtrip_with_and_without_native_calls(tmp_path, monkeypatch):
    path = tmp_path / "positioned.bin"
    fd = _open(path)
    try:
        for native in (True, False):
            monkeypatch.setattr(portable_io, "_HAS_PREAD", native)
            monkeypatch.setattr(portable_io, "_HAS_PWRITE", native)
            os.ftruncate(fd, 0)
            assert portable_io.pwrite(fd, b"hello", 0) == 5
            assert portable_io.pwrite(fd, b"world", 6) == 5
            assert portable_io.pread(fd, 5, 0) == b"hello"
            assert portable_io.pread(fd, 5, 6) == b"world"
            assert portable_io.pread(fd, 100, 0) == b"hello\x00world"
            assert portable_io.pread(fd, 0, 0) == b""
    finally:
        os.close(fd)


def test_figure_spool_uses_the_portable_fallback(tmp_path, monkeypatch):
    """The Windows smoke exercises this path through a real simulation."""
    monkeypatch.setattr(portable_io, "_HAS_PREAD", False)
    monkeypatch.setattr(portable_io, "_HAS_PWRITE", False)
    spool = FigureSpool(str(tmp_path))
    try:
        spool.write(RunDetail())
        assert isinstance(spool.read(0), RunDetail)
    finally:
        spool.close()
