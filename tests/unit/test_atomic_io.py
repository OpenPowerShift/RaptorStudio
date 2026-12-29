"""Atomic file replacement (#739): `raptor.core.atomic_io`, and the core
writers that go through it."""
from __future__ import annotations

import os
import stat
import sys
import threading
from pathlib import Path

import pytest

from raptor.core import atomic_io, history
from raptor.core.atomic_io import atomic_write, atomic_write_text, new_file_mode
from raptor.core.fileio import awb
from raptor.core.fileio.block_library import export_library
from raptor.core.fileio.rbd import load_rbd, render_rbd, save_rbd

MODEL = Path(__file__).resolve().parents[1] / "golden" / "IsolateDeps" / "input.rbd"
posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions and links")


def _save_model(path: Path) -> None:
    save_rbd(load_rbd(str(MODEL)), str(path))


def _export(path: Path) -> None:
    export_library(str(path), [{"name": "Pump", "row": {}}])


WRITERS = {
    "m.rbd": _save_model,
    "m.awb": lambda path: awb.write_awb(path, {}),
    "lib.rbl": _export,
    "lib.json": _export,
}


@pytest.fixture
def failing_disk(monkeypatch):
    def fail(_fd):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(atomic_io.os, "fsync", fail)


@pytest.mark.parametrize("name", sorted(WRITERS))
def test_a_failed_save_keeps_the_old_file(tmp_path, failing_disk, name):
    path = tmp_path / name
    path.write_bytes(b"the old file")
    with pytest.raises(OSError, match="No space left"):
        WRITERS[name](path)
    assert path.read_bytes() == b"the old file"
    assert os.listdir(tmp_path) == [name]


def test_a_failed_sidecar_keeps_the_old_one(tmp_path, failing_disk):
    model = load_rbd(str(MODEL))
    side = awb.sidecar_path(tmp_path / "m.awb")
    side.write_bytes(b"old")
    (tmp_path / "m.awb").write_bytes(b"awb")
    with pytest.raises(OSError, match="No space left"):
        awb.write_sidecar(tmp_path / "m.awb", model)
    assert side.read_bytes() == b"old"
    assert sorted(os.listdir(tmp_path)) == sorted(["m.awb", side.name])


@posix
@pytest.mark.parametrize("name", sorted(WRITERS))
def test_a_save_keeps_the_mode_and_the_link(tmp_path, name):
    real = tmp_path / f"real-{name}"
    real.write_bytes(b"old")
    real.chmod(0o640)
    link = tmp_path / name
    link.symlink_to(real.name)
    WRITERS[name](link)
    assert link.is_symlink()
    assert real.read_bytes() != b"old"
    assert stat.S_IMODE(real.stat().st_mode) == 0o640


@posix
def test_a_new_file_gets_the_usual_mode(tmp_path):
    usual, ours = tmp_path / "usual", tmp_path / "sub" / "ours"
    usual.write_bytes(b"")
    atomic_write(ours, b"x")
    assert ours.stat().st_mode == usual.stat().st_mode
    assert stat.S_IMODE(ours.stat().st_mode) == new_file_mode()


@posix
def test_a_write_protected_file_is_not_replaced(tmp_path):
    path = tmp_path / "m.rbd"
    path.write_bytes(b"old")
    path.chmod(0o444)
    if os.access(path, os.W_OK):
        pytest.skip("this user can write any file")
    with pytest.raises(PermissionError):
        _save_model(path)
    assert path.read_bytes() == b"old"


@posix
def test_a_pipe_is_written_not_replaced(tmp_path):
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)
    got: list[bytes] = []
    reader = threading.Thread(target=lambda: got.append(pipe.read_bytes()), daemon=True)
    reader.start()
    atomic_write(pipe, b"data")
    reader.join(10)
    assert got == [b"data"]
    assert stat.S_ISFIFO(pipe.stat().st_mode)


@pytest.mark.parametrize("newline", [None, "", "\n", "\r\n"])
@pytest.mark.parametrize("encoding", ["utf-8", "latin-1", "utf-16"])
def test_text_is_the_bytes_open_would_write(tmp_path, newline, encoding):
    text = "a\nb\r\né\n"
    plain, ours = tmp_path / "plain", tmp_path / "ours"
    with open(plain, "w", encoding=encoding, newline=newline) as f:
        f.write(text)
    atomic_write_text(ours, text, encoding=encoding, newline=newline)
    assert ours.read_bytes() == plain.read_bytes()


def test_text_the_encoding_cannot_hold_leaves_the_file(tmp_path):
    path = tmp_path / "t"
    path.write_bytes(b"old")
    with pytest.raises(UnicodeEncodeError):
        atomic_write_text(path, "\u0394", encoding="latin-1")
    assert path.read_bytes() == b"old"


def test_a_model_is_saved_as_its_rendered_text(tmp_path):
    path = tmp_path / MODEL.name
    _save_model(path)
    rbd = load_rbd(str(MODEL))
    with open(path, encoding="latin-1") as f:
        assert f.read() == render_rbd(rbd)


def test_the_old_name_still_works():
    assert history._atomic_write is atomic_write
