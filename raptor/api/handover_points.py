"""Routing-point cleanup for Auto Layout, without Qt.

The headless counterpart of what the GUI's Auto Layout does to the drawing
layer: clear the user routing points of the levels (or links) it laid out,
because a dog-leg is tied to the old element positions. Band hand-overs are
not routing points -- both the GUI canvas and the SVG renderer draw them
geometrically from the layout positions (`raptor.core.fileio.band_handover`),
so Auto Layout never creates routing points in the file.
"""
from __future__ import annotations

from typing import Any

_LINK_KIND = {"block": "Block", "node": "Node", "event": "Event",
              "hier": "Hier", "hierarchy": "Hier"}


def _kind(value: Any) -> str:
    """A link end type ("RBDBlock", "Block", ...) as an element ref prefix."""
    text = str(value or "").strip()
    if text.startswith("RBD"):
        text = text[3:]
    return _LINK_KIND.get(text.lower(), text)


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _links_touching(link_rows, touching: set[tuple[str, int]]) -> set[int]:
    return {_int(r.get("ID")) for r in link_rows
            if (_kind(r.get("FromType")), _int(r.get("FromID"))) in touching
            or (_kind(r.get("ToType")), _int(r.get("ToID"))) in touching}


def clear_routing_points(rbd, *, levels: set[int] | None = None,
                         touching: set[tuple[str, int]] | None = None) -> int:
    """Remove user routing points in the laid-out scope; return how many.

    `levels` is the set of hierarchy levels that were laid out (0 = home),
    None for every level. `touching` is a set of ``(kind, id)`` elements
    for a selection-scoped layout: routing points on links that touch one
    are removed.
    """
    if not isinstance(getattr(rbd, "link_grips", None), list):
        rbd.link_grips = []
    sec = rbd.sections.get("LINK_DATA")
    link_rows = [r for r in (sec.rows if sec else []) if _int(r.get("ID")) > 0]
    if touching is not None:
        touched = _links_touching(link_rows, touching)
        drop = [g for g in rbd.link_grips if _int(g.get("link")) in touched]
    else:
        drop = [g for g in rbd.link_grips
                if levels is None or _int(g.get("parent")) in levels]
    dropped = {id(g) for g in drop}
    rbd.link_grips = [g for g in rbd.link_grips if id(g) not in dropped]
    return len(drop)
