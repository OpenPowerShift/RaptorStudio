"""One-way migration to the fixed drawing grid.

Model positions are drawing state, not simulation data. Old `.rbds` files
carry arbitrary coordinates authored against a per-model derived scale;
the fixed grid stores every position on the 1.25 model grid at a fixed
2.5-unit column/row pitch, so every model draws at the same scale.

`migrate_rbd` is the offline/CLI path (the bundled examples and a user's
own file). It re-lays each hierarchy level with the shared layout engine
using the fixed 108 x 46 body and 160 px label envelope, then drops the
obsolete view transform and routing points. It does not run on every open:
a saved model keeps its positions until it is explicitly migrated, so
opening a model never silently rearranges it.
"""
from __future__ import annotations

from typing import Any

from raptor.core.fileio.view_transform import (
    ViewTransform, _derive_dynamic, derive as fixed_derive,
)

#: Marker written into `.rbds` (an `x_` key the schema allows) so a file
#: is migrated at most once.
MIGRATION_KEY = "x_layout"
MIGRATION_VALUE = "fixed-grid-1"

#: (section, parent column, layout kind)
_SECTIONS = (
    ("BLOCK_DATA", "ParentId", "block"),
    ("NODE_DATA", "parent", "node"),
    ("EVENT_DATA", "ParentId", "event"),
    ("HIERARCHY_DATA", "Parent", "hier"),
)


def _int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def _levels(rbd: Any) -> dict[int, dict[str, list[dict]]]:
    """Rows grouped by hierarchy level and kind, with a row index by id."""
    out: dict[int, dict[str, list[dict]]] = {}
    for section, parent_col, kind in _SECTIONS:
        sec = rbd.sections.get(section)
        if sec is None:
            continue
        for row in sec.rows:
            oid = _int(row.get("ID"))
            if oid <= 0:
                continue
            parent = _int(row.get(parent_col))
            out.setdefault(parent, {"block": [], "node": [], "event": [],
                                    "hier": []})[kind].append(row)
    return out


def _edges(rbd: Any, parent: int) -> list[tuple[tuple[str, int],
                                                tuple[str, int]]]:
    sec = rbd.sections.get("LINK_DATA")
    if sec is None:
        return []
    kind = {"Block": "block", "Node": "node", "Event": "event",
            "Hier": "hier"}
    out = []
    for row in sec.rows:
        if _int(row.get("pID")) != parent:
            continue
        a = kind.get(str(row.get("FromType", "")).replace("RBD", "", 1))
        b = kind.get(str(row.get("ToType", "")).replace("RBD", "", 1))
        if a is None or b is None:
            continue
        out.append(((a, _int(row.get("FromID"))),
                    (b, _int(row.get("ToID")))))
    return out


def _seeds(rbd: Any, parent: int, members: dict[str, list[dict]]
           ) -> tuple[list[tuple[str, int]], set[tuple[str, int]]]:
    nodes = {_int(r.get("ID")): r for r in members["node"]}
    if parent:
        hier = next((r for r in
                     (rbd.sections.get("HIERARCHY_DATA").rows
                      if rbd.sections.get("HIERARCHY_DATA") else ())
                     if _int(r.get("ID")) == parent), None)
        if hier is None:
            return [], set()
        return ([("node", _int(hier.get("in")))],
                {("node", _int(hier.get("out")))})
    starts = [("node", oid) for oid, row in nodes.items()
              if _int(row.get("Type")) == 1]
    pins = {("node", oid) for oid, row in nodes.items()
            if _int(row.get("Type")) in (3, 5)}
    return starts, pins


def _relayout_level(rbd: Any, parent: int, members: dict[str, list[dict]],
                    direction: str) -> int:
    from raptor.core.fileio.legacy_layout import layout_container_positions
    keys = {(kind, _int(row.get("ID")))
            for kind, rows in members.items() for row in rows}
    if not keys:
        return 0
    starts, pins = _seeds(rbd, parent, members)
    pos = layout_container_positions(
        keys, _edges(rbd, parent), starts, pins=pins,
        direction=direction, auto_compact=True)
    by_kind = {kind: {_int(r.get("ID")): r for r in rows}
               for kind, rows in members.items()}
    for key, (x, y) in pos.items():
        kind, oid = key
        row = by_kind.get(kind, {}).get(oid)
        if row is not None:
            row["xPos"], row["yPos"] = f"{x:.6f}", f"{y:.6f}"
    return len(pos)


def _migrate_annotations(rbd: Any, old_vt: ViewTransform,
                         new_vt: ViewTransform) -> None:
    """Keep note sizes proportional to the blocks.

    Their positions are handled by `follow_layout` (which knows the old
    and new transforms and re-anchors notes to their targets). Note
    geometry is stored in scene pixels, so w/h must be scaled here or a
    note shrinks relative to the blocks when the scene scale changes.
    """
    ratio = new_vt.scale / old_vt.scale if old_vt.scale else 1.0
    for entry in getattr(rbd, "annotations", None) or []:
        for key in ("w", "h"):
            try:
                entry[key] = round(float(entry.get(key, 0) or 0) * ratio, 2)
            except (TypeError, ValueError):
                pass


def migrate_rbd(rbd: Any, *, dry_run: bool = False) -> dict[str, int]:
    """Put every hierarchy level on the fixed grid, in place.

    Returns counts for the migration report. `dry_run` reports what would
    change without writing a position. The saved `view_transform` is
    dropped (the fixed transform is re-derived on the next open), routing
    points are removed (the layout invalidates them), and the migration
    marker is set.
    """
    old_vt = (ViewTransform.from_dict(rbd.view_transform)
              if getattr(rbd, "view_transform", None)
              else _derive_dynamic(rbd))
    levels = _levels(rbd)
    counts: dict[str, int] = {"levels": 0, "elements": 0}
    flow = getattr(rbd, "flow_directions", None) or {}
    for parent, members in sorted(levels.items()):
        if dry_run:
            counts["levels"] += 1
            counts["elements"] += sum(len(rows) for rows in members.values())
            continue
        direction = str(flow.get(str(parent), "LR"))
        if direction not in ("LR", "RL", "TB", "BT"):
            direction = "LR"
        counts["elements"] += _relayout_level(
            rbd, parent, members, direction)
        counts["levels"] += 1
    if dry_run:
        return counts

    new_vt = fixed_derive(rbd)
    _migrate_annotations(rbd, old_vt, new_vt)
    # The layout invalidates hand-drawn dog-legs; anchored notes follow
    # their elements, the rest keep the place they had in the model.
    rbd.link_grips = []
    from raptor.api.annotations import (
        follow_layout, make_room_for_annotations,
    )
    make_room_for_annotations(rbd)
    follow_layout(rbd, old_vt.as_dict(), direction="LR")
    rbd.view_transform = None
    extra = getattr(rbd, "rbds_extra", None)
    if not isinstance(extra, dict):
        extra = rbd.rbds_extra = {}
    extra[MIGRATION_KEY] = MIGRATION_VALUE
    if hasattr(rbd, "_render_extents"):
        rbd._render_extents = {}      # type: ignore[attr-defined]
    return counts


def is_migrated(rbd: Any) -> bool:
    extra = getattr(rbd, "rbds_extra", None) or {}
    return extra.get(MIGRATION_KEY) == MIGRATION_VALUE
