"""The backtrace of a native crash, kept on disk.

A crash inside Qt's C++ code ends the process with no Python exception.
`faulthandler` can still write where each thread was, but only to one file,
and a program started from a desktop icon has no terminal to show it in. So
each session has a file of its own in the state folder, ``crashes``:

- a normal exit removes it;
- a crash leaves it, with the backtrace after a short heading;
- a session that was killed leaves the heading alone. The next start removes
  that, and all but the last few backtraces.

It holds versions and code locations: no model content, and no name of a
model. Nothing is sent anywhere.
"""
from __future__ import annotations

import atexit
import datetime
import faulthandler
import os
import platform
import sys
from pathlib import Path
from typing import IO

#: Backtraces kept from earlier sessions.
KEEP = 5

#: The line between the heading and what `faulthandler` writes.
_END_OF_HEADING = "---\n"


def folder(create: bool = True) -> Path:
    from raptor.core.state_dir import state_dir
    return state_dir("crashes", create=create)


def _hold(handle: IO[str]) -> None:
    """Mark the file as in use until this process ends. Windows refuses to
    delete an open file, so nothing is needed there."""
    if sys.platform != "win32":
        import fcntl
        fcntl.lockf(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _in_use(path: Path) -> bool:
    if sys.platform == "win32":
        return False            # the delete fails instead
    import fcntl
    try:
        with open(path, "r+b") as handle:
            fcntl.lockf(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return True             # held, or not ours to judge
    return False


def has_backtrace(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return bool(text.partition(_END_OF_HEADING)[2].strip())


def tidy(where: Path) -> None:
    """Remove what ended sessions left: every file with no backtrace, and
    all but the newest `KEEP` of the others."""
    kept = 0
    # the names start with the time, so this is newest first
    for path in sorted(where.glob("crash-*.log"), reverse=True):
        if path.is_symlink() or _in_use(path):
            continue
        if has_backtrace(path):
            kept += 1
            if kept <= KEEP:
                continue
        try:
            path.unlink()
        except OSError:
            pass


def start() -> Path:
    """Send a native crash of this process to a file of its own, and return
    its path. Raises `OSError` when the file cannot be made."""
    from raptor import __version__
    where = folder()
    tidy(where)
    now = datetime.datetime.now()
    # Joined, not f-strings: those are collected for translation, and neither
    # the name nor the heading is text of the interface.
    path = where / "-".join(
        ("crash", now.strftime("%Y%m%d-%H%M%S"), str(os.getpid()) + ".log"))
    handle = open(path, "x", encoding="utf-8")  # noqa: SIM115 - faulthandler writes to it until exit
    try:
        _hold(handle)
    except OSError:
        pass                    # no locks on this file system
    handle.writelines((
        "RAPTOR Studio ", __version__, "\n",
        "Python ", platform.python_version(), ", ", platform.platform(), "\n",
        "Started ", now.isoformat(timespec="seconds"), "\n",
        _END_OF_HEADING))
    handle.flush()
    faulthandler.enable(file=handle, all_threads=True)
    atexit.register(finish, path, handle, os.getpid())
    return path


def finish(path: Path, handle: IO[str], owner: int) -> None:
    """A normal exit: remove this session's file. Qt is still to be taken
    down, so a crash there goes to the terminal when there is one."""
    if os.getpid() != owner or handle.closed:
        return                  # a forked worker, or already done
    faulthandler.disable()
    if sys.stderr is not None:
        try:
            faulthandler.enable(all_threads=True)
        except (RuntimeError, OSError, ValueError):
            pass
    handle.close()
    if not has_backtrace(path):     # a worker process may have crashed
        try:
            path.unlink()
        except OSError:
            pass
