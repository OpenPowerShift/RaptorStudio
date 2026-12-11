"""Opening a link that came from model or user text.

A description stored in a shared model can carry any URL, so a click is
a deliberate action: only web/mail schemes are offered, and the full
target is shown before the system handler is asked to open it.
"""
from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

#: Link schemes a click may hand to the system; anything else is refused.
SAFE_SCHEMES = ("http", "https", "mailto")


def is_safe_link(url: QUrl) -> bool:
    """True when *url* uses a scheme a description may open."""
    return url.scheme().lower() in SAFE_SCHEMES


def open_link(url: QUrl) -> bool:
    """Open a safe link externally; refuse everything else."""
    if not is_safe_link(url):
        return False
    return QDesktopServices.openUrl(url)


def confirm_open_link(parent, url: QUrl) -> bool:
    """Ask before opening *url*; refuse schemes that are not web/mail.

    The question shows the decoded target, not the Markdown label, so a
    misleading link text cannot hide where the click goes.
    """
    if not is_safe_link(url):
        return False
    from raptor.gui.ui.dialogs import question_box
    target = url.toDisplayString()
    if not question_box(
            parent, "Open link?",
            f"This description links to:\n\n{target}\n\n"
            "Open it with your system's handler?",
            yes_text="Open link", no_text="Cancel"):
        return False
    return open_link(url)
