"""Opening a link that came from model or user text.

A description stored in a shared model can carry any URL, so a click is
a deliberate action: only web/mail schemes are offered, and the full
target is shown before the system handler is asked to open it.
"""
from __future__ import annotations

import textwrap
from typing import Any

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QTextBrowser

from raptor.gui.i18n import tr

#: Link schemes a click may hand to the system; anything else is refused.
SAFE_SCHEMES = ("http", "https", "mailto")

#: Directionality controls can make one host render as another.
_BIDI = dict.fromkeys(map(ord, "\u202a\u202b\u202c\u202d\u202e"
                                "\u2066\u2067\u2068\u2069\u200e\u200f"), None)


class OfflineBrowser(QTextBrowser):
    """A Markdown viewer that never fetches anything (images included).

    Descriptions are model data: a local ``file:`` image must not be read
    just because a shared model named it.
    """

    def loadResource(self, type: int, name: QUrl | str) -> Any:  # noqa: A002
        return None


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
        from raptor.gui.ui import msgbox
        msgbox.warning(
            parent, "Link not opened",
            "Only http, https and mailto links can be opened.")
        return False
    from raptor.gui.ui.dialogs import question_box
    # A long signed/redirect URL must not make the box wider than the
    # screen: wrap it so the distinguishing tail stays visible. The host
    # is named separately so userinfo cannot disguise it.
    clean = url.toDisplayString().translate(_BIDI)
    target = "\n".join(textwrap.wrap(clean, 76))
    host = ("\n\n" + tr("Host:") + " " + url.host()) if url.host() else ""
    message = (tr("This description links to:") + "\n\n" + target
               + host + "\n\n" + tr("Open it with your system's handler?"))
    if not question_box(
            parent, "Open link?", message,
            yes_text=tr("Open link"), no_text=tr("Cancel"), icons=False):
        return False
    if not open_link(url):
        from raptor.gui.ui import msgbox
        msgbox.warning(parent, "Link not opened",
                       tr("Could not open:") + "\n\n" + target)
        return False
    return True
