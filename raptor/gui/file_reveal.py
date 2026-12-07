"""Open the platform file manager at a file.

Used by the recent-files menus. On Windows and macOS the file is
selected; on Linux the containing folder is opened (the freedesktop
FileManager1 interface that selects a file is not available in every
desktop, so asking the default opener for the folder is the reliable
fallback).
"""
from __future__ import annotations

import os
import shutil
import sys

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QProcess


def reveal_in_file_manager(path: str) -> bool:
    """Show *path* in the system file manager. False if it is gone or no
    opener could be started."""
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.exists(path):
        return False
    folder = os.path.dirname(path) or path
    if sys.platform.startswith("win"):
        return bool(QProcess.startDetached(
            "explorer.exe", [f"/select,{os.path.normpath(path)}"]))
    if sys.platform == "darwin":
        return bool(QProcess.startDetached("open", ["-R", path]))
    opener = shutil.which("xdg-open")
    if opener:
        return bool(QProcess.startDetached(opener, [folder]))
    return QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
