"""Carry a user's files over from the application's former name.

Swallowtail was called something else up to version 0.12. This is the only
module that knows that name. Nothing is written under it: it is here so that
files saved then still open, and so that folders and settings move to the new
name the first time they are needed.
"""
from __future__ import annotations

from pathlib import Path

NAME = "swallowtail"
OLD_NAME = "raptor-studio"
#: The name `QSettings` filed the preferences under.
OLD_SETTINGS_NAME = "RAPTOR Studio"
#: The prefix of the Windows file types.
OLD_PROG_ID = "RaptorStudio"


def is_format(found: object, wanted: str) -> bool:
    """Whether a file's "format" entry is `wanted`, under either name."""
    return found in (wanted, wanted.replace(NAME, OLD_NAME, 1))


def app_folder(parent: Path) -> Path:
    """This application's folder in `parent`. A folder under the old name is
    renamed first, unless there is already one under the new name. If it cannot
    be renamed it is used where it is, so nothing in it goes missing."""
    new, old = parent / NAME, parent / OLD_NAME
    if new.exists() or not old.is_dir():
        return new
    try:
        old.rename(new)
    except OSError:
        # another process may have just moved it
        return old if old.is_dir() and not new.exists() else new
    return new
