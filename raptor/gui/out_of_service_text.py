"""The out-of-service notes in the window's language.

`raptor.core.fileio.out_of_service` writes them in English, and a result set
keeps the English line in its manifest. The names in it are the user's own, so
the sentence is put together here from translated parts.
"""
from __future__ import annotations

import re
from typing import Any

from raptor.core.fileio import out_of_service
from raptor.gui import i18n

_NOTE = re.compile(
    r"Out of service: (?P<listed>.+?)(?: and (?P<more>\d+) more)?\. "
    r"These results are for that what-if, not the model as built; "
    r"put them back in service to compare\.")


def _state(state: str) -> str:
    return i18n.tr("cut") if state == "cut" else i18n.tr("linked")


def note_text(note: str) -> str:
    """The line above the results; a line of another form is left as it is."""
    match = _NOTE.fullmatch(note)
    if match is None:
        return i18n.translate_source(note)
    listed = re.sub(r"\((cut|linked)\)(?=, |$)",
                    lambda m: f"({_state(m[1])})", match["listed"])
    if match["more"]:
        listed = i18n.tr("{names} and {count} more").format(
            names=listed, count=match["more"])
    return i18n.tr(
        "Out of service: {elements}. These results are for that what-if, not "
        "the model as built; put them back in service to compare."
    ).format(elements=listed)


def status_text(rbd: Any) -> str:
    """What the last status line of a run adds ("" with nothing out)."""
    outs = out_of_service.describe(rbd)
    if not outs:
        return ""
    if len(outs) == 1:
        return i18n.tr("{name} ({state}) out of service").format(
            name=outs[0]["name"], state=_state(outs[0]["state"]))
    return i18n.tr("{count} elements out of service").format(count=len(outs))
