"""Private per-user storage for the application's own state.

Shared by the GUI (recovery copies, debug log) and the API (version
history), so the lower layers do not need to import the GUI to find it.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from raptor.core.former_name import app_folder


def state_dir(*parts: str, create: bool = True) -> Path:
    """`<user state dir>/swallowtail/<parts>`, created private unless
    `create` is false."""
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA")
                    or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_STATE_HOME")
                    or Path.home() / ".local" / "state")
    folder = app_folder(base).joinpath(*parts)
    if not create:
        return folder
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "posix":
        try:
            os.chmod(folder, 0o700)
        except OSError:
            pass
    return folder
