"""Crash-recovery copies on disk: their names, and who owns them.

Every copy is named after the process that wrote it,
``unsaved_recovery-<session>-<window>.rbds``, and that process holds a lock
on ``unsaved_recovery-<session>.lock`` for as long as it runs. The system
drops the lock when the process ends, however it ends, so a copy whose lock
is free was left by a crash (or answered "Not now"). No process ID or age is
compared, so a reused ID or a wrong clock cannot mislead it.

Releases up to 0.12 wrote ``unsaved_recovery.rbds`` and
``unsaved_recovery-<window>.rbds`` with no lock; those are offered too.
"""
from __future__ import annotations

import atexit
import os
import re
import sys
import uuid
from pathlib import Path
from typing import IO

_COPY = re.compile(r"unsaved_recovery-([0-9a-f]{32})-\d+\.rbds")
_LOCK = re.compile(r"unsaved_recovery-([0-9a-f]{32})\.lock")

#: This process's session per folder: its name and its open, locked file
#: (None where the folder's file system cannot lock).
_SESSIONS: dict[Path, tuple[str, IO[bytes] | None]] = {}


def _lock(handle: IO[bytes]) -> None:
    """Take the file's lock or raise at once. A lock another process holds
    is a `BlockingIOError` or `PermissionError`."""
    if sys.platform == "win32":
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        # `lockf`, not `flock`: a forked worker process must not inherit
        # the lock and keep it after a crash of the application.
        import fcntl
        fcntl.lockf(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _lock_path(folder: Path, session: str) -> Path:
    return (folder / f"unsaved_recovery-{session}.rbds").with_suffix(".lock")


def _session(folder: Path) -> str:
    """This process's session name in `folder`, locked on first use."""
    if folder in _SESSIONS:
        return _SESSIONS[folder][0]
    while True:
        session = uuid.uuid4().hex
        path = _lock_path(folder, session)
        handle: IO[bytes] | None = None
        try:
            handle = open(path, "a+b")      # noqa: SIM115 - held until exit
            _lock(handle)
            if os.path.samestat(os.fstat(handle.fileno()), path.stat()):
                break
        except (BlockingIOError, PermissionError, FileNotFoundError):
            if handle is None:
                break           # the folder is not writable
        except OSError:
            break               # no locks here: work without one
        # Another launch tidied the new file away before it was locked.
        handle.close()
    _SESSIONS[folder] = (session, handle)
    return session


def _is_running(folder: Path, session: str) -> bool:
    """Whether the process that owns `session` still runs."""
    if any(session == mine for mine, _handle in _SESSIONS.values()):
        # Never probe our own: closing the file again would drop the lock.
        return True
    try:
        with open(_lock_path(folder, session), "r+b") as handle:
            _lock(handle)
    except (BlockingIOError, PermissionError):
        return True
    except OSError:
        return False
    return False


def copy_path(folder: Path, window: int) -> Path:
    """Where window number `window` of this process keeps its copy."""
    return folder / f"unsaved_recovery-{_session(folder)}-{window}.rbds"


def leftover_copies(folder: Path) -> list[Path]:
    """The copies no running process owns, newest first. Lock files of
    ended processes that left no copy are removed."""
    kept: dict[Path, float] = {}
    owners: dict[str, bool] = {}
    for path in folder.glob("unsaved_recovery*.rbds"):
        match = _COPY.fullmatch(path.name)
        if match:
            session = match[1]
            if session not in owners:
                owners[session] = _is_running(folder, session)
            if owners[session]:
                continue
        try:
            kept[path] = path.stat().st_mtime
        except OSError:
            continue            # its owner has just removed it
    for path in folder.glob("unsaved_recovery-*.lock"):
        match = _LOCK.fullmatch(path.name)
        if match and match[1] not in owners \
                and not _is_running(folder, match[1]):
            _remove(path)
    return sorted(kept, key=lambda p: (-kept[p], p.name))


def adopt(copy: Path, own: Path) -> None:
    """Make a leftover copy the recovery copy of the window that opened it,
    so it is kept, and offered again after another crash, until that window
    is saved or discarded. If it cannot be moved it stays as it was."""
    if own.exists():
        return
    try:
        os.replace(copy, own)
    except OSError:
        pass


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


@atexit.register
def _release() -> None:
    """Drop this process's locks and their files at a normal exit."""
    for folder, (session, handle) in _SESSIONS.items():
        if handle is not None:
            handle.close()
            _remove(_lock_path(folder, session))
    _SESSIONS.clear()
