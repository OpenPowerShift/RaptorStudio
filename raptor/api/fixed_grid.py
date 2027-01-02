"""One-way migration to the fixed drawing grid.

Model positions are drawing state, not simulation data. Old `.rbds` files
carry coordinates authored against a per-model derived scale; on the fixed
grid every model draws at 72 px per model unit.

`migrate_rbd` converts a model: every position is re-expressed at the fixed
scale so the drawing looks exactly as it did (the same conversion every
open applies, `view_transform.convert_to_fixed_grid`). With
`relayout=True` it instead re-lays each hierarchy level with the shared
layout engine on the 2.5-unit pitch, using the fixed 108 x 46 body and
160 px label envelope, and removes routing points the new layout
invalidates: the bundled examples and `build_from_spec` use that.
"""
from __future__ import annotations

from typing import Any

from raptor.core.fileio.view_transform import (
    FIXED_GRID_KEY, FIXED_GRID_VALUE, _derive_dynamic, fixed, frozen,
    mark_fixed_grid, uses_fixed_grid,
)

#: Marker written into `.rbds` (an `x_` key the schema allows) so a file
#: is migrated at most once.
MIGRATION_KEY = FIXED_GRID_KEY
MIGRATION_VALUE = FIXED_GRID_VALUE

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
                    direction: str, max_columns: int | None = None) -> int:
    from raptor.core.fileio.legacy_layout import layout_container_positions
    from raptor.core.patterns import hubs
    keys = {(kind, _int(row.get("ID")))
            for kind, rows in members.items() for row in rows}
    if not keys:
        return 0
    starts, pins = _seeds(rbd, parent, members)
    pos = layout_container_positions(
        keys, _edges(rbd, parent), starts, pins=pins,
        direction=direction, auto_compact=True, max_columns=max_columns,
        hubs=hubs(rbd))
    by_kind = {kind: {_int(r.get("ID")): r for r in rows}
               for kind, rows in members.items()}
    for key, (x, y) in pos.items():
        kind, oid = key
        row = by_kind.get(kind, {}).get(oid)
        if row is not None:
            row["xPos"], row["yPos"] = f"{x:.6f}", f"{y:.6f}"
    return len(pos)


def _convert(rbd: Any, *, dry_run: bool) -> dict[str, int]:
    """Convert positions to the fixed scale, keeping the arrangement."""
    by_level = _levels(rbd)
    counts = {"levels": len(by_level),
              "elements": sum(len(rows) for members in by_level.values()
                              for rows in members.values())}
    if not dry_run:
        from raptor.core.fileio.view_transform import convert_to_fixed_grid
        convert_to_fixed_grid(rbd)
        if getattr(rbd, "annotations", None):
            from raptor.api.annotations import follow_layout
            follow_layout(rbd)
    return counts


def migrate_rbd(rbd: Any, *, relayout: bool = False, dry_run: bool = False,
                force: bool = False,
                max_columns: int | None = None) -> dict[str, int]:
    """Put the model on the fixed grid, in place.

    By default the drawing is kept: positions are converted to the fixed
    scale and nothing else moves. `relayout=True` re-lays every hierarchy
    level instead; routing points are then removed (the layout invalidates
    them) and the saved `view_transform` is dropped.

    Returns counts for the migration report. `dry_run` reports what would
    change without writing a position. The migration marker is set.

    A file already carrying the marker is left alone unless `force=True`
    (only meaningful with `relayout`): running a folder twice used to treat
    the fixed transform as an "old" one and move coordinate notes again on
    every pass.

    `max_columns` (only with `relayout`) is Auto Layout's *Max band*: the
    most series elements in one band before a new band starts. None keeps
    the automatic band width.
    """
    if is_migrated(rbd) and not force:
        return {"levels": 0, "elements": 0}
    if not relayout:
        return _convert(rbd, dry_run=dry_run)
    # The scale the model was drawn at: notes placed by coordinate keep
    # their place on the canvas relative to it.
    if uses_fixed_grid(rbd):
        old_vt = fixed()
    else:
        old_vt = frozen(rbd) or _derive_dynamic(rbd)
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
            rbd, parent, members, direction, max_columns)
        counts["levels"] += 1
    if dry_run:
        return counts

    # The layout invalidates hand-drawn dog-legs; anchored notes follow
    # their elements, the rest keep the place they had in the model.
    rbd.link_grips = []
    # Marked first: the note helpers below read the transform, and an
    # unmarked model would be converted again from the new positions.
    rbd.view_transform = None
    mark_fixed_grid(rbd)
    from raptor.api.annotations import (
        follow_layout, make_room_for_annotations,
    )
    make_room_for_annotations(rbd)
    follow_layout(rbd, old_vt.as_dict(), direction="LR")
    if hasattr(rbd, "_render_extents"):
        rbd._render_extents = {}      # type: ignore[attr-defined]
    return counts


def is_migrated(rbd: Any) -> bool:
    return uses_fixed_grid(rbd)
