"""Writing the files a user exports: whole, or not at all.

A file written in place is truncated first, so a full disk or a crash part
way destroys the copy the user already had. Everything here writes beside
the target and puts the result in its place only once it is complete.
"""
from __future__ import annotations

import os
import stat
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from PySide6.QtCore import QIODevice, QSaveFile

from raptor.core.atomic_io import new_file_mode
from raptor.gui.ui import msgbox


@contextmanager
def replacing(path: str | os.PathLike) -> Iterator[str]:
    """The path of a new file beside `path`, with the same extension, for a
    writer that needs a path. It replaces `path` when the block ends, and is
    removed, leaving `path` as it was, when the block raises."""
    target = Path(os.path.realpath(path))       # through a link, not over it
    handle, part = tempfile.mkstemp(prefix=".raptor-", suffix=target.suffix,
                                    dir=target.parent)
    os.close(handle)
    try:
        yield part
        try:
            mode = stat.S_IMODE(target.stat().st_mode) & 0o777
        except OSError:
            mode = new_file_mode()
        with open(part, "rb+") as written:
            os.fsync(written.fileno())
        os.chmod(part, mode)
        os.replace(part, target)
    except BaseException:
        try:
            os.unlink(part)
        except OSError:
            pass
        raise


@contextmanager
def qt_file(path: str | os.PathLike) -> Iterator[QSaveFile]:
    """`path` as a device for a Qt writer, committed when the block ends.
    Raises OSError when it cannot be opened, or when anything written to it
    failed: Qt's writers report neither themselves."""
    device = QSaveFile(os.fspath(path))
    if not device.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(device.errorString())
    try:
        yield device
    except BaseException:
        device.cancelWriting()
        device.commit()                         # removes the part file
        raise
    if not device.commit():
        raise OSError(device.errorString())


def write_text(path: str | os.PathLike, text: str, *,
               encoding: str = "utf-8", newline: str | None = None) -> None:
    """Write `text` in place of `path`; `encoding` and `newline` are those
    of `open`. Unlike `atomic_write_text`, a folder that does not exist is
    an error, not made: the user mistyped it."""
    with replacing(path) as part, \
            open(part, "w", encoding=encoding, newline=newline) as handle:
        handle.write(text)


def try_export(parent: Any, path: str | os.PathLike,
               write: Callable[[], object]) -> bool:
    """Run `write`; False, with the reason shown to the user, when `path`
    could not be written."""
    try:
        write()
    except (OSError, ValueError) as exc:    # ValueError: not in the encoding
        msgbox.critical(parent, "Export Failed",
                        f"Could not write {path}:\n{exc}")
        return False
    return True
