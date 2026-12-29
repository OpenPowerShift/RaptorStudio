"""The model-to-canvas transform: origin, y-flip and scale.

Every model is drawn at one fixed scale, 72 px per model unit, on the
1.25 storage grid, and is marked `x_layout: "fixed-grid-1"`. Nothing about
the transform is derived from the model's own spacing, so a model cannot
reopen at a different scale after an edit.

A model that predates the fixed grid was drawn at a scale of its own: the
transform frozen on `RbdFile.view_transform`, or, for a file with none,
one derived from its closest spacing. The first `ensure` converts it
(`convert_to_fixed_grid`): positions are re-expressed in fixed-grid units
and snapped to the 1.25 grid, keeping the arrangement, and routing points
and notes (stored in canvas pixels) go with them.

The GUI's `DiagramView` and the API's annotation anchors both need exactly
this, and used to keep two hand-synchronised copies (which had already
drifted: the API copy stored a zero grid pitch). This is the one source.
No Qt.
"""
from __future__ import annotations

import itertools
import logging
import math
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from typing import Any

log = logging.getLogger("raptor.fileio.view_transform")

#: The fixed model-to-canvas scale. 2.5 model units (one column pitch) is
#: 180 px, and the label envelope is 160 px, so adjacent 20-character
#: names clear each other. Nothing in the drawing may re-derive this from
#: the model's own spacing: that feedback loop changed layouts on reopen
#: and after every bulk edit.
FIXED_SCALE = 72.0
#: The canvas top in model units: Raptor 7's 0..100 canvas. A constant
#: flip base keeps the transform independent of which element moved.
FIXED_FLIP_BASE = 100.0
#: The `.rbds` key (an `x_` extension the schema allows) and value that
#: mark a model as laid out on the fixed grid.
FIXED_GRID_KEY = "x_layout"
FIXED_GRID_VALUE = "fixed-grid-1"
#: The one model grid. Positions are stored in multiples of it (Raptor 7's
#: 1.25-unit grid); the fixed column/row pitch is two of them.
FIXED_GRID = 1.25

#: Rendered element sizes, in scene pixels; the scale must keep neighbours
#: at least MIN_ELEMENT_GAP apart at the model's closest spacing.
BLOCK_W = 108
BLOCK_H = 46
NODE_R = 18
MIN_ELEMENT_GAP = 52
#: Between two NODES a link needs room for its arrowhead only.
NODE_GAP = 40
#: Largest drawn half-width that still counts as a plain node column for
#: pitch purposes. A node symbol is 18 px, but its name label can be a
#: little wider without needing the full block gap; the layout engine uses
#: this same limit (in pixels) so the two never disagree.
NODE_NARROW_HALF_PX = 30.0
LEGACY_SCALE = 8.0

#: Half the taller of a block and a node -- the radius an element in a
#: stacked column occupies around its own centre.
HALF_ELEMENT_H = max(BLOCK_H / 2.0, float(NODE_R))

_SECTIONS = ("BLOCK_DATA", "NODE_DATA", "HIERARCHY_DATA")


@dataclass(frozen=True)
class ViewTransform:
    scale: float
    origin_x: float
    flip_base: float
    dx_min: float      # authored grid pitch in model units; 0 if not uniform
    dy_min: float

    def as_dict(self) -> dict[str, float]:
        d = asdict(self)
        return {k: float(v) for k, v in d.items()}

    # -- coordinate conversion ------------------------------------------
    # The one place the model->scene rule is written. The GUI's
    # DiagramView and the API's annotation anchors both need it; before
    # these methods each kept its own inline arithmetic (and the API copy
    # had already drifted once).

    def x_to_scene(self, x: float) -> float:
        return (x - self.origin_x) * self.scale

    def y_to_scene(self, y: float) -> float:
        # File y increases upward, Qt's scene axis down-positive.
        return (self.flip_base - y) * self.scale

    def x_to_model(self, x: float) -> float:
        return x / self.scale + self.origin_x

    def y_to_model(self, y: float) -> float:
        return self.flip_base - y / self.scale

    def to_scene(self, x: float, y: float) -> tuple[float, float]:
        return self.x_to_scene(x), self.y_to_scene(y)

    def to_model(self, x: float, y: float) -> tuple[float, float]:
        return self.x_to_model(x), self.y_to_model(y)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> ViewTransform:
        return cls(scale=float(d["scale"]), origin_x=float(d["origin_x"]),
                   flip_base=float(d["flip_base"]), dx_min=float(d["dx_min"]),
                   dy_min=float(d["dy_min"]))


def _position(row: dict) -> tuple[float, float]:
    """A row's stored x and y; raises ValueError for a NaN or infinity
    (`validate` reports it), which no scale can be derived from."""
    x, y = float(row["xPos"]), float(row["yPos"])
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError("a position must be finite")
    return x, y


def collect_positions(rbd: Any) -> tuple[list[float], list[float]]:
    """x and y of every positioned block, node and hierarchy (the ID=0
    default-template rows carry no real position)."""
    xs: list[float] = []
    ys: list[float] = []
    for name in _SECTIONS:
        sec = rbd.sections.get(name)
        if not sec:
            continue
        for r in sec.rows:
            try:
                if int(float(r.get("ID", 0))) == 0:
                    continue
            except (TypeError, ValueError, OverflowError):
                continue
            try:
                x, y = _position(r)
            except (TypeError, ValueError, KeyError):
                continue
            xs.append(x)
            ys.append(y)
    return xs, ys


#: Each section's parent-level column: elements on different hierarchy
#: levels are never on screen together.
_PARENT_COL = {"BLOCK_DATA": "ParentId", "NODE_DATA": "parent",
               "HIERARCHY_DATA": "Parent"}


def collect_levels(rbd: Any) -> dict[int, tuple[list[float], list[float]]]:
    """`collect_positions`, split by hierarchy level (the parent id)."""
    levels: dict[int, tuple[list[float], list[float]]] = {}
    for name in _SECTIONS:
        sec = rbd.sections.get(name)
        if not sec:
            continue
        for r in sec.rows:
            try:
                if int(float(r.get("ID", 0))) == 0:
                    continue
                x, y = _position(r)
                parent = int(float(r.get(_PARENT_COL[name], 0) or 0))
            except (TypeError, ValueError, KeyError, OverflowError):
                continue
            xs, ys = levels.setdefault(parent, ([], []))
            xs.append(x)
            ys.append(y)
    return levels


def _column_pitch_scale(rbd: Any, spacing: float = 1.0,
                        band_aware: bool = False) -> float:
    """The scale that keeps every pair of horizontally ADJACENT columns on
    a level clear: their widest elements' half-widths plus the gap.

    It used to charge every closest pair as two blocks (108 px each plus
    52), so a run of nodes -- a split, an In marker, a vote -- had to sit a
    full block-width apart and drew as long empty links. A node is 36 px
    across; two of them need 36 + NODE_GAP. Hierarchy ovals count as
    blocks, as before."""
    needed = 0.0
    ys: dict[int, dict[float, list[float]]] | None = \
        {} if band_aware else None
    for parent, cols in _levels_by_kind(rbd, ys).items():
        for a, b in itertools.pairwise(sorted(cols)):
            if ys is not None and not _share_a_band(ys[parent][a],
                                                    ys[parent][b]):
                continue
            ha, hb = cols[a], cols[b]
            gap = (NODE_GAP if max(ha, hb) <= NODE_NARROW_HALF_PX
                   else MIN_ELEMENT_GAP) * spacing
            needed = max(needed, (ha + hb + gap) / (b - a))
    return needed


#: Two elements whose y differ by less than this (model units) overlap in
#: height at the layout's nominal scale, so side-by-side columns of them
#: need the horizontal gap; further apart they are never neighbours.
_BAND = 1.5


def _share_a_band(ys_a: list[float], ys_b: list[float]) -> bool:
    return any(abs(ya - yb) < _BAND for ya in ys_a for yb in ys_b)


def _levels_by_kind(rbd: Any,
                    ys_out: dict[int, dict[float, list[float]]] | None = None
                    ) -> dict[int, dict[float, float]]:
    """Per level, per column x: the widest element's half-width there.

    Widths come from the shared Qt-free estimate, or from exact
    `QFontMetricsF` extents when the GUI has written `_render_extents`
    (a transient map keyed `(section, id)`). The old fixed 54/18 px
    numbers made a long block's 216 px box overlap its neighbour.
    """
    out: dict[int, dict[float, float]] = {}
    # Exact drawn extents, when the GUI has just laid the level out. The
    # default stays the fixed canvas size: changing every file's load-time
    # scale would shrink every existing diagram merely because its names
    # are longer than 14 characters.
    exact = getattr(rbd, "_render_extents", None) or {}
    for name in _SECTIONS:
        sec = rbd.sections.get(name)
        if not sec:
            continue
        hw = float(NODE_R) if name == "NODE_DATA" else BLOCK_W / 2.0
        for r in sec.rows:
            try:
                ident = int(float(r.get("ID", 0)))
                if ident == 0:
                    continue
                x, y = _position(r)
                parent = int(float(r.get(_PARENT_COL[name], 0) or 0))
            except (TypeError, ValueError, KeyError, OverflowError):
                continue
            if ys_out is not None:
                ys_out.setdefault(parent, {}).setdefault(x, []).append(y)
            width = exact.get((name, str(ident)), hw)
            if isinstance(width, (tuple, list)):
                width = width[0]
            cols = out.setdefault(parent, {})
            cols[x] = max(cols.get(x, 0.0), float(width))
    return out


def _level_min_diff(levels: dict[int, tuple[list[float], list[float]]],
                    axis: int) -> float:
    """The closest spacing on `axis` WITHIN a level. Spacing across levels
    is no constraint -- they are never drawn together -- and charging it
    blew a hierarchy up to the 300x ceiling: Van1's Engine_sub oval sits at
    x = 6.25 on the home level and Tire_FR at 6.5 inside Tires_sub, so the
    file-wide x minimum was 0.25 and a 3.5-unit link drew 1,050 px long."""
    gaps = [_min_diff(vals[axis]) for vals in levels.values()]
    return min((g for g in gaps if g > 0), default=0.0)


def _min_diff(vals: Iterable[float]) -> float:
    unique = sorted(set(vals))
    return min((b - a for a, b in itertools.pairwise(unique)), default=0.0)


#: x bucket width for "do these two elements share a column?", half the
#: layout engine's column pitch (legacy_layout.LAYER_PITCH). Mirrored
#: rather than imported to keep this module free of the layout engine.
_COLUMN_BUCKET = 1.25


def collect_columns(rbd: Any) -> list[list[float]]:
    """The positioned y values, grouped by column (x bucketed to
    `_COLUMN_BUCKET`) on each hierarchy level."""
    buckets: dict[tuple[int, int], list[float]] = {}
    for parent, (xs, ys) in collect_levels(rbd).items():
        for x, y in zip(xs, ys):
            buckets.setdefault((parent, round(x / _COLUMN_BUCKET)), []).append(y)
    return list(buckets.values())


def _column_pitch(rbd: Any) -> float:
    """The smallest vertical gap between elements that could actually
    collide -- i.e. the smallest within-a-column y gap, 0 when every
    column holds one element.

    The vertical spacing that matters is PER COLUMN. Two elements in
    different columns are already held apart horizontally by the layout
    (adjacent layers are `LAYER_PITCH` = 2.5 apart, wider than two
    block half-widths), so a y difference *between* columns is not a
    constraint -- but a global `_min_diff(ys)` treats it as one.

    That over-charge is what made Auto Layout render tiny boxes strung
    along very long links: on PWR1000_FullStation's EMERGENCY hierarchy
    the global y minimum was 1.25 (an incidental 1.25-unit offset between
    neighbouring columns, from the layout's whole-column refine shift)
    against a real 2.5 row pitch, so the scale came out 107.2 instead of
    64 -- a 268 px link between 108 px blocks, 160 px of it empty.
    """
    gaps = [_min_diff(ys) for ys in collect_columns(rbd)]
    gaps = [g for g in gaps if g > 0]
    return min(gaps, default=0.0)


def _uniform_grid_unit(vals: Sequence[float], origin: float,
                       unit: float) -> float:
    """`unit` (the smallest observed gap) if every distinct value lands on
    a multiple of it within 1 %, else 0.

    The smallest gap is not proof of a grid: a file whose positions span
    several hierarchy levels, each authored independently, can have a tiny
    gap that is an incidental clash between two unrelated levels."""
    if unit <= 0:
        return 0.0
    tol = max(unit * 0.01, 1e-6)
    for v in set(vals):
        k = round((v - origin) / unit)
        if abs((v - origin) - k * unit) > tol:
            return 0.0
    return unit


def rebase(rbd: Any, source: ViewTransform, target: ViewTransform) -> None:
    """Re-express every element position in `rbd` from `source`'s units in
    `target`'s, so the elements land at the same on-screen spacing under
    `target`. For content merged into another model (Import as hierarchy),
    whose positions were written for its own transform."""
    for name in (*_SECTIONS, "EVENT_DATA"):
        sec = rbd.sections.get(name)
        if not sec:
            continue
        for r in sec.rows:
            try:
                x, y = _position(r)
            except (TypeError, ValueError, KeyError):
                continue
            mx, my = target.to_model(*source.to_scene(x, y))
            r["xPos"], r["yPos"] = f"{mx:.6f}", f"{my:.6f}"


#: The least clear space left between two stacked elements at any spacing.
_MIN_DRAWN_GAP = 6.0


def _tallest_half_height(rbd: Any) -> float:
    """The largest drawn half-height among the elements the GUI measured
    (`_render_extents`), else the nominal one."""
    tallest = HALF_ELEMENT_H
    for ext in (getattr(rbd, "_render_extents", None) or {}).values():
        if isinstance(ext, (tuple, list)) and len(ext) > 1:
            tallest = max(tallest, float(ext[1]))
    return tallest


def _derive_dynamic(rbd: Any, spacing: float = 1.0,
                    band_aware: bool = False) -> ViewTransform:
    """Derive a transform from the positions currently in the file rows.

    `spacing` is Auto Layout's spacing factor. The scale is chosen so the
    closest pair keeps its minimum gap, and that gap is what the factor
    sets: left at the fixed 52 px, a layout built at 0.5 or 2.0 was drawn at
    the scale that restored 52 px, and the factor did nothing.

    `band_aware` (Auto Layout) charges the side-by-side gap only between
    columns that share a height band. A top-to-bottom layout puts a column
    of two beside a column of one a grid step apart in x but a whole row
    apart in y; charging those as neighbours inflated the scale to 145 and
    drew the rows 300 px apart."""
    xs, ys = collect_positions(rbd)
    origin_x = min(xs) if xs else 0.0
    flip_base = max(ys) if ys else 0.0
    levels = collect_levels(rbd)
    dx_min = _level_min_diff(levels, 0)
    dy_min = _level_min_diff(levels, 1)
    # Scale driver only (the frozen dx_min/dy_min grid pitch is reported
    # unchanged below). The vertical budget is charged on the WITHIN-A-
    # COLUMN pitch, not the global y minimum -- see `_column_pitch`.
    dy_col = _column_pitch(rbd) or dy_min
    grid_x = _uniform_grid_unit(xs, origin_x, dx_min)
    grid_y = _uniform_grid_unit(ys, flip_base, dy_min)
    needed = max(float(LEGACY_SCALE),
                 _column_pitch_scale(rbd, spacing, band_aware))
    if dy_col > 0:
        # Centre-to-centre budget for two elements ADJACENT in a column:
        # half the taller one plus the gap. The term used to be
        # `BLOCK_H + MIN_ELEMENT_GAP + NODE_R * 2` (118px + gap), which
        # is the room a block needs stacked on a block with no gap, not
        # what neighbouring rows need -- and it was charged against the
        # tightest pitch in the file, so it inflated the scale by ~1.7x
        # and every link with it (a 268 px link between 108 px blocks,
        # most of it empty: "auto layout makes the boxes tiny").
        needed = max(needed,
                     (HALF_ELEMENT_H + MIN_ELEMENT_GAP * spacing) / dy_col)
        # Whatever the spacing factor, two stacked elements must not touch:
        # a block drawn taller than the nominal 46 px (sub-labels) overlapped
        # its neighbour at factors below ~0.5, where the gap term above is
        # smaller than the extra height.
        needed = max(needed, (2.0 * _tallest_half_height(rbd)
                              + _MIN_DRAWN_GAP) / dy_col)
    # Clamp on the scene's pixel size, not the scale number: a huge scene
    # segfaults real display drivers, while a compact file can safely use a
    # much higher scale than a sprawling one. SpaceStation.rbd's 2.5-unit
    # spacing needs ~64x, so a flat cap would be too conservative. 20000 px
    # is comfortably within what drivers handle for one scene; 300x is a
    # ceiling for a near-degenerate span (two elements a hair apart).
    span = max(max(xs) - min(xs) if xs else 0.0,
               max(ys) - min(ys) if ys else 0.0, 1.0)
    ceiling = min(max(20000.0 / span, 60.0), 300.0)
    scale = max(4.0, min(min(needed, ceiling), ceiling))
    log.debug("derive: %d xy pairs, origin_x=%s flip_base=%s dx_min=%s "
              "dy_min=%s dy_col=%s grid=(%s, %s) span=%s ceiling=%s scale=%s",
              len(xs), origin_x, flip_base, dx_min, dy_min, dy_col, grid_x,
              grid_y, span, ceiling, scale)
    return ViewTransform(scale, origin_x, flip_base, grid_x, grid_y)


def frozen(rbd: Any) -> ViewTransform | None:
    """The transform already frozen on the file, if it holds a usable one."""
    vt = getattr(rbd, "view_transform", None)
    try:
        if vt and float(vt.get("scale", 0) or 0) > 0:
            return ViewTransform.from_dict(vt)
    except (KeyError, TypeError, ValueError):
        return None
    return None


def uses_fixed_grid(rbd: Any) -> bool:
    """True when the model is laid out on the fixed drawing grid."""
    extra = getattr(rbd, "rbds_extra", None)
    return isinstance(extra, dict) and \
        extra.get(FIXED_GRID_KEY) == FIXED_GRID_VALUE


def mark_fixed_grid(rbd: Any) -> None:
    """Mark the model as laid out on the fixed drawing grid."""
    extra = getattr(rbd, "rbds_extra", None)
    if not isinstance(extra, dict):
        extra = {}
        rbd.rbds_extra = extra
    extra[FIXED_GRID_KEY] = FIXED_GRID_VALUE


def fixed() -> ViewTransform:
    """The fixed canvas transform: 72 px per unit, a constant origin and
    flip base, and the 1.25 storage grid."""
    return ViewTransform(FIXED_SCALE, 0.0, FIXED_FLIP_BASE,
                         FIXED_GRID, FIXED_GRID)


def derive(rbd: Any, spacing: float = 1.0,
           band_aware: bool = False) -> ViewTransform:
    """The transform this model's positions call for, ignoring any frozen
    one and changing nothing.

    A fixed-grid model always gets `fixed()`, whatever `spacing` and
    `band_aware` say. A model that predates the fixed grid and has not been
    converted yet gets the scale derived from its own closest spacing
    (`_derive_dynamic`): the scale it is drawn at until `ensure` converts
    it."""
    if uses_fixed_grid(rbd):
        return fixed()
    return _derive_dynamic(rbd, spacing, band_aware)


#: Two scene coordinates closer than this (px) are "the same line": a
#: routing point aligned with an element's centre stays aligned with it.
_ALIGNED_PX = 0.5


def _snap(value: float, base: float = 0.0) -> float:
    return base + round((value - base) / FIXED_GRID) * FIXED_GRID


#: Element sections and the column that names each row's level.
_PARENT_COLS = {"BLOCK_DATA": "ParentId", "NODE_DATA": "parent",
                "EVENT_DATA": "ParentId", "HIERARCHY_DATA": "Parent"}

#: Per level, (scene coordinate before the snap, snap delta in px).
_Moves = dict[int, list[tuple[float, float]]]


def _convert_elements(rbd: Any, source: ViewTransform,
                      f: float) -> tuple[_Moves, _Moves]:
    """Re-express and snap every element position; the snap moves made."""
    x_moves: _Moves = {}
    y_moves: _Moves = {}
    taken: dict[int, set[tuple[float, float]]] = {}
    for name, parent_col in _PARENT_COLS.items():
        sec = rbd.sections.get(name)
        for r in (sec.rows if sec else ()):
            try:
                if int(float(r.get("ID", 0))) == 0:
                    continue          # the template row is not placed
                x, y = _position(r)
                parent = int(float(r.get(parent_col, 0) or 0))
            except (TypeError, ValueError, KeyError, OverflowError):
                continue
            mx = (x - source.origin_x) * f
            my = FIXED_FLIP_BASE - (source.flip_base - y) * f
            point = (_snap(mx), _snap(my, FIXED_FLIP_BASE))
            held = taken.setdefault(parent, set())
            if point not in held:
                held.add(point)
                x_moves.setdefault(parent, []).append(
                    (mx * FIXED_SCALE, (point[0] - mx) * FIXED_SCALE))
                y_moves.setdefault(parent, []).append(
                    ((FIXED_FLIP_BASE - my) * FIXED_SCALE,
                     (my - point[1]) * FIXED_SCALE))
                mx, my = point
            r["xPos"], r["yPos"] = f"{mx:.6f}", f"{my:.6f}"
    return x_moves, y_moves


def _follow(value: float, moves: list[tuple[float, float]]) -> float:
    """`value` moved with the element it is lined up with, if any."""
    for at, delta in moves:
        if abs(value - at) <= _ALIGNED_PX:
            return value + delta
    return value


def _convert_grips(rbd: Any, k: float, x_moves: _Moves,
                   y_moves: _Moves) -> None:
    for grip in getattr(rbd, "link_grips", None) or []:
        try:
            gx, gy = float(grip["x"]) * k, float(grip["y"]) * k
            parent = int(float(grip.get("parent", 0) or 0))
        except (TypeError, ValueError, KeyError):
            continue
        grip["x"] = round(_follow(gx, x_moves.get(parent, [])), 2)
        grip["y"] = round(_follow(gy, y_moves.get(parent, [])), 2)


def _scale_annotations(rbd: Any, k: float) -> None:
    if k == 1.0:
        return
    for entry in getattr(rbd, "annotations", None) or []:
        for key in ("x", "y", "x1", "y1", "x2", "y2"):
            if isinstance(entry.get(key), (int, float)):
                entry[key] = round(float(entry[key]) * k, 2)


def _on_grid_already(rbd: Any) -> bool:
    """Is this an unmarked model that needs no conversion?

    A `.rbd` has no place for the fixed-grid mark, so a model saved as one
    came back with its leftmost element at 0 and its top one at 100: every
    position moved. A model is left where it is when nothing says how it was
    drawn (no frozen transform, and no note or routing point in canvas
    pixels), its spacing fits the fixed scale, and every element is on a
    grid point of the canvas."""
    if (uses_fixed_grid(rbd) or frozen(rbd) is not None
            or getattr(rbd, "annotations", None)
            or getattr(rbd, "link_grips", None)):
        return False
    xs, ys = collect_positions(rbd)
    if not xs or min(xs) < 0.0 or max(ys) > FIXED_FLIP_BASE:
        return False
    if any(_snap(v) != v for v in (*xs, *ys)):
        return False
    return _derive_dynamic(rbd).scale <= FIXED_SCALE


def convert_to_fixed_grid(rbd: Any, spacing: float = 1.0,
                          band_aware: bool = False) -> ViewTransform:
    """Put a model that predates the fixed grid on it, keeping its drawing.

    The model was drawn at `source`, its frozen transform or, without one,
    the scale derived from its own spacing. Positions are re-expressed at
    the fixed scale by a factor `f = max(source.scale, 72) / 72`:

    * a model drawn at 72 px/unit or more keeps every element on the same
      canvas pixel (its units grow by `f`, so neighbours one grid step
      apart stay at least one fixed grid step apart);
    * a model drawn tighter keeps its model units and is drawn larger by
      `72 / source.scale`: shrinking its units would put neighbours closer
      than one grid step, which Raptor 7 draws overlapping.

    Each position is then snapped to the 1.25 grid unless that would put it
    on a point another element of its level already holds. Routing points
    and notes are stored in canvas pixels: they scale with the drawing, and
    a routing point lined up with an element's centre moves with that
    element's snap so the route stays straight. A model already on the
    fixed grid is left alone, marked or not (`_on_grid_already`)."""
    target = fixed()
    if _on_grid_already(rbd):
        mark_fixed_grid(rbd)
    if not uses_fixed_grid(rbd):
        source = frozen(rbd) or _derive_dynamic(rbd, spacing, band_aware)
        f = max(source.scale, FIXED_SCALE) / FIXED_SCALE
        k = f * FIXED_SCALE / source.scale          # canvas magnification
        x_moves, y_moves = _convert_elements(rbd, source, f)
        _convert_grips(rbd, k, x_moves, y_moves)
        _scale_annotations(rbd, k)
        mark_fixed_grid(rbd)
        if hasattr(rbd, "_render_extents"):
            rbd._render_extents = {}
    rbd.view_transform = target.as_dict()
    return target


def ensure(rbd: Any, spacing: float = 1.0,
           band_aware: bool = False) -> ViewTransform:
    """The model's transform: always the fixed one. The single entry point
    for both the GUI and the API.

    A model that predates the fixed grid is converted on the way
    (`convert_to_fixed_grid`); `spacing` and `band_aware` only matter for
    deriving the scale such a model was drawn at when it has none frozen."""
    return convert_to_fixed_grid(rbd, spacing, band_aware)


def refreeze_after_layout(rbd: Any, spacing: float = 1.0) -> ViewTransform:
    """The transform after an Auto Layout: the fixed one.

    A layout writes its positions at the fixed pitch, so the scale never
    follows them (a model whose elements all sat at one point used to
    freeze the floor scale and draw a fresh layout with its blocks on top
    of each other). The GUI's Auto Layout button and the MCP `auto_layout`
    tool both end here.
    """
    return ensure(rbd, spacing, band_aware=True)
