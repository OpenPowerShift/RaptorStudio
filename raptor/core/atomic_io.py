"""Replacing a file so that a failure cannot destroy the old one.

`atomic_write` and `atomic_write_text` write a temporary file beside the
target and rename it into place, so a full disk or a crash part-way leaves
the previous file as it was. Every save and export goes through them.
"""
from __future__ import annotations

import errno
import io
import os
import stat
import tempfile
import threading
from pathlib import Path

_umask_lock = threading.Lock()


def new_file_mode() -> int:
    """The mode a normal `open(..., "w")` would give a new file."""
    with _umask_lock:
        mask = os.umask(0)
        os.umask(mask)
    return 0o666 & ~mask


def _set_permissions(tmp: str, previous: os.stat_result | None) -> None:
    """Give the temporary file the replaced file's mode and owner, as far
    as the system allows, or a new file's mode when there was none."""
    # Preserve the owner's read/write/execute bits, including a
    # group-shared model's group permissions, but never carry
    # setuid/setgid/sticky bits onto the replacement.
    mode = (new_file_mode() if previous is None
            else stat.S_IMODE(previous.st_mode) & 0o777)
    try:
        os.chmod(tmp, mode)
    except OSError:
        pass
    if previous is None:
        return
    try:
        os.chown(tmp, previous.st_uid, previous.st_gid)
    except (AttributeError, OSError):
        pass


def _sync_folder(folder: Path) -> None:
    """Make a rename in *folder* durable, where a folder can be synced."""
    try:
        dir_fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def atomic_write(path: str | os.PathLike, data: bytes) -> None:
    """Replace *path* with *data*, all or nothing.

    A symlink is written through, not replaced; an existing file keeps its
    permissions and owner (one that is write-protected raises
    `PermissionError`), a new one gets the usual ones, and a missing folder
    is created. A target that is not a regular file (`/dev/stdout`, a
    pipe) has nothing to preserve and is written directly."""
    try:
        special = not stat.S_ISREG(os.stat(path).st_mode)
    except OSError:
        special = False
    if special:
        with open(path, "wb") as f:
            f.write(data)
        return
    # Write through a symlink rather than replacing the link itself.
    path = Path(os.path.realpath(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        previous = path.stat()
    except OSError:
        previous = None
    if previous is not None and not os.access(path, os.W_OK):
        # A rename would replace a write-protected file without a word.
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path))
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".part",
                               dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        _set_permissions(tmp, previous)
        os.replace(tmp, path)
        _sync_folder(path.parent)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_text(path: str | os.PathLike, text: str, *,
                      encoding: str = "utf-8",
                      newline: str | None = None) -> None:
    """`atomic_write` for text. `newline` means what it does to `open`: None
    writes the platform's line ending for each `\\n`, `""` writes the text
    as it is. Text the encoding cannot hold raises `UnicodeEncodeError`
    with the file untouched."""
    buffer = io.BytesIO()
    with io.TextIOWrapper(buffer, encoding=encoding, newline=newline) as f:
        f.write(text)
        f.flush()
        data = buffer.getvalue()
    atomic_write(path, data)
