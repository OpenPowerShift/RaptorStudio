"""Legacy-grid layout normalization for .rbd export.

The Raptor 7 canvas is 120x80 DISPLAY grid units (GridObj in
 vertical + 81 horizontal lines), y increasing UPWARD,
and the file stores every coordinate as display*1.25 (OpenFile does
`DisplayAt(x/1.25)`). Every Raptor 7 fixture's positions are exact
multiples of 1.25 -- elements sit ON grid lines, one row typically at
y stored 90-95 (display 72-76, the band every view window looks at,
since views anchor at xOrigin=0/yOrigin=80 and zoom the top band).

Models authored in THIS app (.rbds) carry arbitrary fractional
coordinates on their own canvas transform; exported verbatim they
render in Raptor 7 as a fraction-of-a-grid-square cluster with
overlapping boxes. This module re-lays such a model out on the REAL grid:

- per container (home + each hierarchy), longest-path layering from the
  container's entry node, columns 2.5 stored units apart, rows 2.5 apart
  and even about their split and merge nodes, hanging from y=92.5, all on
  the 1.25 grid (`layered_rows`);
- view zooms derived from each level's own span (matching the real
  files' convention: zoom ~= visible display width, e.g. UniformProbe
  zoom 24 for a ~21-unit model, Hierarchy1-7 zoom 101 for ~93);
- every view origin pinned to the Raptor 7 files' 0/80.

Never touches a file that is already legacy-clean: the gate (see
`needs_legacy_normalization`) requires BOTH a mostly-off-grid element
set AND off-grid spacing finer than the grid itself, so Raptor 7 fixtures
(even mildly off-grid ones like Capacity1's single 3.333 coordinate)
pass through untouched and stay byte-stable round trips.
"""
from __future__ import annotations

from typing import Any
import contextlib
import contextvars
import logging
import math
import itertools

log = logging.getLogger(__name__)

#: stored units per legacy display grid line (OpenFile: displayAt(x/1.25))
GRID = 1.25
#: column pitch between topological layers, stored units (Raptor 7 files:
#: adjacent blocks/nodes 1.25-2.5 apart; 2.5 keeps icons clear)
LAYER_PITCH = 2.5
#: column pitch between two columns that hold only nodes, stored units.
#: The fixed grid uses one pitch for nodes and blocks: 1.25 put two long
#: "x_of_n" node labels on top of each other (HospitalPower).
NODE_PITCH = 2.5
#: row pitch within a column, stored units. 1.25 (90 px) overlaps a
#: block's two label lines (the drawn box is taller than its 46 px body);
#: 2.5 (180 px) is the fixed grid's safe row.
ROW_PITCH = 2.5
#: centre line every level's content hangs from, stored units (real
#: single-row files: 90.0-93.75; display 72-75, inside the view band)
ROW_CENTRE = 92.5
#: first grid line content may occupy (Raptor 7 files start at 1.25)
FIRST_X = 1.25
#: Raptor's canvas in stored units: 120 x 80 display units x 1.25. A drag
#: clamps an element to display x <= 119 and y in 1..80 (IDisplay.mod),
#: and OpenFile does not clamp at all, so anything outside lands off the
#: grid. Rows stop one grid line below the top border.
X_MAX = 148.75
Y_MAX = 98.75
Y_MIN = 1.25
#: view-window anchoring (Raptor 7 files: every xOrigin/yOrigin is 0/80)
VIEW_ORIGIN_X = 0.0
VIEW_ORIGIN_Y = 80.0
#: view zoom limits (SetWorld clamps the canvas at 120 display units)
ZOOM_MIN, ZOOM_MAX = 8.0, 120.0
#: zoom padding beyond a level's own span, display units
ZOOM_PAD = 5.0

#: above this off-grid fraction the file is considered authored off-grid
OFF_GRID_FRAC = 0.25
#: below this min spacing the layout is crammed finer than the grid
#: itself (Raptor 7 fixtures' worst min spacing is exactly 1.25)
CRAMPED_PITCH = 1.24

_POSITIONED_SECTIONS = ("BLOCK_DATA", "NODE_DATA", "EVENT_DATA",
                        "HIERARCHY_DATA")

_PARENT_COL = {"BLOCK_DATA": "ParentId", "NODE_DATA": "parent",
               "EVENT_DATA": "ParentId", "HIERARCHY_DATA": "Parent"}


#: Set while something that is not a layout edit is saving a model (applying
#: run options, say): the save-time gate in `normalize_legacy_layout` then
#: leaves positions alone. A deliberate layout (`force=True`) is unaffected.
_SAVE_GATE_OFF: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "raptor_layout_save_gate_off", default=False)


@contextlib.contextmanager
def no_layout_on_save():
    """Saves inside this block never re-lay a model out on their own.

    The gate exists to repair hand-authored crammed layouts when a file is
    saved or exported. Applying `-n`, `--length` or `--set` before a run is
    not that, and running the layout there made `raptor run` spend minutes
    moving blocks in the workspace copy of a large model and drop its frozen
    view transform."""
    token = _SAVE_GATE_OFF.set(True)
    try:
        yield
    finally:
        _SAVE_GATE_OFF.reset(token)


def _snap(v: float) -> float:
    return round(v / GRID) * GRID


# ---------------------------------------------------------------------
# shared layered-layout engine (used by .rbds/.rbd save AND the GUI's
# Auto Layout button so both produce IDENTICAL coordinates)
# ---------------------------------------------------------------------

#: drawn half-extents per element kind, stored units, for a caller that
#: gives no `sizes`
_HALF = {"block": (0.9, 0.45), "hier": (1.3, 0.6),
         "event": (0.7, 0.35), "node": (0.45, 0.45)}


def _whole_steps(pitch: float, least: float) -> float:
    """`pitch` as a whole number of grid steps, and never below `least`: a
    pitch that is not a multiple of the grid makes the gaps alternate (3.75,
    3.75, 5.0 ...) once positions are on it."""
    steps = round(pitch / GRID)
    while steps * GRID < least - 1e-9:
        steps += 1
    return steps * GRID


def layout_container_positions(members, edges, entries, pins=frozenset(),  # noqa: C901, PLR0912, PLR0915
                               *, report: dict | None = None,
                               sizes=None, scale: float | None = None,
                               direction: str = "LR",
                               max_columns: int | None = None,
                               spacing: float = 1.0,
                               auto_compact: bool = False,
                               hubs=frozenset()):
    """Layered layout for ONE container.

    members: iterable of hashable keys ("kind", id); edges: (a, b)
    successor pairs; entries: keys where flow starts; pins: keys where it
    ends (with the entries, they are markers rather than series elements).
    Returns {key: (x, y)} on the 1.25 grid.

    `hubs` holds the ids of the nodes that the loads of a fault-isolation
    pattern feed (`patterns.hubs`): a drawing that is one such line gets a
    shape of its own.

    `layered_rows` chooses the columns and rows; this function turns them
    into coordinates: how wide each column is, where a long flow is broken
    into rows (*bands*), and where separate drawings go. The layout does
    not depend on how the links are drawn, so it holds for every link
    style.

    A parallel group stays in one column while the canvas has the room. A
    larger one is folded into two columns whose rows interleave, so a link
    to or from the far column passes between two elements of the near one
    and no element stands behind another.

    A long flow is broken only where a single link crosses the break, so a
    parallel group is never parted from its split or merge node; only the
    edge of Raptor's canvas can force another break.

    `sizes` optionally maps a member key to its actual `(half_width,
    half_height)` in MODEL units (the GUI passes exact font metrics, the
    API passes the shared estimate). Columns are then pitched by those
    widths instead of the fixed `_HALF` boxes; a long name or a wide
    hierarchy oval can no longer overlap its neighbour. `scale` is the
    scene's pixels-per-model-unit, used only to convert the scene pixel
    minimum gaps into model units.

    `direction` is `"LR"`, `"RL"`, `"TB"` or `"BT"`. `max_columns` breaks
    a flow into another band after that many series elements, instead of
    waiting for Raptor's canvas width. Entry and pin markers (Start/End,
    a hierarchy's In/Out) do not count: they are endpoints, not part of
    the constrained series path.

    `spacing` scales every inter-element gap and band gap. 1.0 is the
    nominal drawing; smaller values compact, larger values open it up.

    `auto_compact` (GUI Auto Layout) picks a band width from the number of
    series layers instead of waiting for Raptor's 120-unit canvas: on a
    long single flow that canvas fits every column, so the layout drew one
    very wide row and the view had to zoom out until the blocks were
    unreadable. The heuristic keeps the picture roughly 2.5 columns wide
    per band (about a screen's aspect) and still snakes the bands, so the
    hand-over stays a short link. An explicit `max_columns` always wins.

    `report["outside_world"]` is counted up when the level cannot be drawn
    inside Raptor's canvas."""
    from .layered_rows import (
        assign_layers, assign_rows, bands, connected_parts, even_breaks,
        single_link_cuts, tapped_line,
    )
    from .view_transform import NODE_NARROW_HALF_PX

    if direction not in ("LR", "RL", "TB", "BT"):
        raise ValueError(f"unknown layout direction {direction!r}")
    if max_columns is not None and max_columns < 1:
        raise ValueError("max_columns must be at least 1")
    try:
        spacing = float(spacing)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("spacing must be a positive number") from None
    if not math.isfinite(spacing) or spacing <= 0.0:
        raise ValueError("spacing must be a positive number")
    # The fixed grid is the floor: a smaller user factor may tighten gaps
    # inside a column but cannot shrink the pitch below one label envelope.
    pitch = max(1.0, spacing)
    row_pitch = ROW_PITCH * pitch
    layer_pitch = LAYER_PITCH * pitch
    node_pitch = NODE_PITCH * pitch
    ordered = sorted(set(members))         # deterministic (ids are unique)
    if not ordered:
        return {}
    known = set(ordered)
    after: dict = {}
    fed_by: dict = {}
    for a, b in edges:
        if a in known and b in known and a != b:
            after.setdefault(a, set()).add(b)
            fed_by.setdefault(b, set()).add(a)
    # Sets of ("kind", id) keys iterate in string-hash order, which
    # changes from one run of Python to the next (PYTHONHASHSEED); sort
    # them so the same model always gets the same layout.
    succ = {k: sorted(v) for k, v in after.items()}
    pred = {k: sorted(v) for k, v in fed_by.items()}
    entry_keys = sorted(set(entries) & known)
    markers = set(entry_keys) | (set(pins) & known)

    # The flow axis runs along the direction of reading (x for LR/RL, y
    # for TB/BT); the cross axis is the one rows spread on. Everything
    # below is computed in those two axes and only turned into scene
    # coordinates at the very end, so a top-to-bottom layout breaks and
    # spaces by the same rules as a left-to-right one.
    horizontal = direction in ("LR", "RL")
    flow_i = 0 if horizontal else 1
    cross_i = 1 - flow_i
    px_per_unit = float(scale) if scale and scale > 0 else 64.0
    size_map = sizes or {}

    def box_of(k) -> tuple[float, float]:
        kind = k[0] if isinstance(k, tuple) else "block"
        hw, hh = size_map.get(k) or _HALF.get(kind, _HALF["block"])
        return float(hw), float(hh)

    boxes = {k: box_of(k) for k in ordered}
    flow_lo, flow_hi = ((FIRST_X, X_MAX) if horizontal
                        else (Y_MIN + FIRST_X, Y_MAX - FIRST_X))
    cross_lo, cross_hi = (Y_MIN, Y_MAX) if horizontal else (FIRST_X, X_MAX)
    room = cross_hi - cross_lo

    # Rows spread along the cross axis, one pitch for the whole level. It
    # is charged on the elements' DRAWN cross extent: a long name makes a
    # block wide, and in a TB layout blocks sit side by side, so a fixed
    # 2.5-unit pitch would overlap them.
    widest = max(b[cross_i] for b in boxes.values())
    least_row = max(ROW_PITCH, 2.0 * widest + 0.6 * 42.0 * spacing / px_per_unit)
    row_step = _whole_steps(
        max(row_pitch, 2.0 * widest + 42.0 * spacing / px_per_unit), least_row)
    lane_step = _whole_steps(row_step / 2.0, row_step / 2.0)

    #: Bands of every part, top to bottom: {key: (flow, cross)} from the
    #: band's own zero, with the extent each needs on the cross axis.
    stack: list[tuple[dict, float, float, float]] = []

    def add_part(part: list) -> None:
        tapped = tapped_line(part, succ, pred, entry_keys, hubs) if hubs else None
        layer: dict
        row: dict
        lanes: dict
        by_layer: list
        forward: Any
        if tapped:
            # The line in one row, and the node its loads feed a row above
            # and past its end: their links share that row, like a bus.
            line, hub, rest = tapped
            layer = {k: i for i, k in enumerate(line)}
            layer[hub] = len(line)
            layer.update((k, len(line) + 1 + i) for i, k in enumerate(rest))
            row = {k: 0.0 for k in line} | {k: -row_step for k in (hub, *rest)}
            n_layers = len(line) + 1 + len(rest)
            by_layer = [[[k for k in part if layer[k] == i]] for i in range(n_layers)]
            lanes = {(hub, i): -row_step
                     for i in range(min(layer[k] for k in pred[hub]), n_layers)}
            forward = []
        else:
            layer, forward = assign_layers(part, succ, pred, entry_keys)
            n_layers = max(layer.values()) + 1
            by_layer, row, lanes = assign_rows(
                layer, forward, grid=GRID, row_step=row_step, lane_step=lane_step,
                room=room)
        columns = [[k for column in side for k in column] for side in by_layer]
        members_of = [column for side in by_layer for column in side]
        #: The first column of each layer: a folded layer has several.
        first_col = [0, *itertools.accumulate(len(side) for side in by_layer)]
        # Extent of each column along the flow axis, in model units.
        half = [max((boxes[k][flow_i] for k in col), default=0.0)
                for col in members_of]
        #: Largest half-extent on EITHER axis per column, to tell a column of
        #: plain nodes from one holding blocks or ovals. Judging it by the flow
        #: axis alone only worked left-to-right: top-to-bottom the flow extent
        #: is a height, a 46 px block's 23 px half-height looked as narrow as a
        #: node, and every block row got the node gap.
        big = [max((max(boxes[k]) for k in col), default=0.0)
               for col in members_of]
        at = [0.0]
        for c in range(1, len(members_of)):
            # Narrow (a plain node with a short label) is measured in pixels:
            # comparing model units against the 18 px node radius charged a
            # 120x scene's node columns as narrow and put them 1.25 units
            # apart, which the transform then had to inflate the scale for.
            # The transform's `_column_pitch_scale` uses the same limit, so
            # the two never charge different gaps for the same columns.
            narrow = (max(big[c - 1], big[c]) * px_per_unit
                      <= NODE_NARROW_HALF_PX + 1e-9)
            gap = (30.0 if narrow else 42.0) * spacing / px_per_unit
            floor = node_pitch if narrow else layer_pitch
            both = half[c - 1] + half[c]
            # Never give up more than 40% of the clearance to the rounding.
            at.append(at[-1] + _whole_steps(max(floor, both + gap),
                                            max(floor, both + 0.6 * gap)))

        def width(first: int, last: int) -> float:
            return at[first_col[last + 1] - 1] - at[first_col[first]]

        counted = [any(k not in markers for k in column) for column in columns]
        first_counted = counted.index(True) if any(counted) else n_layers
        # A marker-only layer (Start/End/In/Out) never starts a new band: it
        # belongs with the series elements around it.
        cuts = {i for i in single_link_cuts(layer, forward)
                if counted[i] and i > first_counted}
        limit = max_columns
        tail = 0
        if limit is None and auto_compact and horizontal and n_layers > 8:
            # Enough columns to show the series without one very wide row,
            # at roughly a screen's 2.5:1 aspect once the bands stack. The
            # rows a parallel group takes count too: a 9-layer, 3-row flow
            # is already about 3:1 on one band.
            values = [*row.values(), *lanes.values()]
            rows = (max(values) - min(values)) / row_step + 1.0
            target = math.ceil(math.sqrt(2.5 * n_layers * rows))
            if target < n_layers:
                limit, tail = target, 2
        if tapped:
            # Break after a load, into rows of much the same length, with
            # the end of the drawing past the longest of them. Two rows to a
            # band: a short line stays in one piece, and a vertical one
            # stands its bands side by side.
            most = max_columns or (
                math.ceil(math.sqrt((10.0 if horizontal else 2.8) * n_layers))
                if auto_compact and n_layers > 12 else n_layers)
            after_end = at[-1] - at[len(line) - 1]
            breaks = even_breaks(
                len(line), {layer[k] + 1 for k in pred[hub] if k != line[-1]}, most,
                lambda first, last: (width(first, last) + after_end
                                     <= flow_hi - flow_lo + 1e-9))
        else:
            breaks = bands(
                n_layers, cuts,
                lambda first, last: width(first, last) <= flow_hi - flow_lo + 1e-9,
                lambda first, last: (limit is not None
                                     and sum(counted[first:last + 1]) > limit),
                tail=tail, even=max_columns is None)

        # An automatic break turns a plain series round, so the link from a
        # full band's end to the next one's start stays short. A band with
        # parallel elements runs the usual way: read backwards, a split and
        # its merge are easily taken for each other. An explicit
        # `max_columns` keeps the requested direction in every band, and so
        # does a vertical flow, whose links always leave by the downstream
        # edge; the link then returns along the gap between the bands.
        turns = horizontal and max_columns is None
        start, sign = 0.0, 1.0
        ends = [*breaks, n_layers]
        for b, (first, end) in enumerate(zip([0, *breaks], ends, strict=True)):
            plain = all(len(column) == 1 for column in columns[first:end]) \
                and not any(first <= i < end for _t, i in lanes)
            before, sign = sign, 1.0
            if turns and plain and b and before > 0.0:
                sign = -1.0
            elif before > 0.0:
                start = 0.0
            inside = [k for column in columns[first:end] for k in column]
            zero = row[columns[first][0]]
            here = {}
            for c in range(first_col[first], first_col[end]):
                for k in members_of[c]:
                    here[k] = (start + sign * (at[c] - at[first_col[first]]),
                               row[k] - zero)
            if tapped and end == n_layers:
                longest = max(width(i, j - 1) for i, j in itertools.pairwise(
                    [0, *breaks, len(line)]))
                for k in (hub, *rest):
                    here[k] = (here[k][0] + longest - width(first, len(line) - 1),
                               here[k][1])
            used = [row[k] - zero for k in inside]
            used += [r - zero for (_t, i), r in lanes.items() if first <= i < end]
            stack.append((here, min(used), max(used),
                          band_gap if b else part_gap))
            start += sign * width(first, end - 1)

    # Bands need a clear row between them, separate drawings a little more.
    band_gap = _whole_steps(row_step + 2.0 * widest, row_step)
    part_gap = band_gap + lane_step
    parts = connected_parts(ordered, succ, pred, entry_keys)
    single = [p[0] for p in parts[1:] if len(p) == 1 and p[0] not in markers]
    for part in parts:
        if not (len(part) == 1 and part[0] in single):
            add_part(part)
    if single:
        # Elements with no links at all: rows of their own, under the rest.
        step = _whole_steps(
            max(layer_pitch, 2.0 * max(boxes[k][flow_i] for k in single)
                + 42.0 * spacing / px_per_unit), LAYER_PITCH)
        span = max((f for here, *_ in stack for f, _c in here.values()), default=0.0)
        per_row = max(8, int(span // step) + 1)
        per_row = min(per_row, int((flow_hi - flow_lo) // step) + 1)
        for j in range(0, len(single), per_row):
            stack.append(({k: (i * step, 0.0)
                           for i, k in enumerate(single[j:j + per_row])},
                          0.0, 0.0, part_gap))

    def zeros(tight: bool) -> list[float]:
        """Each band's zero row, counted from the first one's."""
        out = [0.0]
        for (_h, _l, high, _g), (_h2, low, _hi, gap) in itertools.pairwise(stack):
            out.append(out[-1] + high - low + (min(gap, row_step) if tight else gap))
        return out

    zero_at = zeros(tight=False)
    span = zero_at[-1] + stack[-1][2] - stack[0][1]
    if span > room + 1e-9:
        # Tighten to one plain row between bands before giving up.
        zero_at = zeros(tight=True)
        span = zero_at[-1] + stack[-1][2] - stack[0][1]
    lowest = stack[0][1]
    if horizontal:
        # Rows run downwards and stored y increases upwards. Raise or lower
        # the first centre line so that the whole stack is on the canvas.
        first_row = min(ROW_CENTRE, cross_hi + lowest)
        first_row = min(max(first_row, cross_lo + lowest + span),
                        cross_hi + lowest) if span <= room + 1e-9 else first_row
    else:
        # Bands sit side by side, centred across the canvas width.
        first_row = _snap(cross_lo + max(0.0, room - span) / 2.0) - lowest

    pos: dict = {}
    for (here, _lo, _hi, _gap), zero in zip(stack, zero_at, strict=True):
        for k, (along, across) in here.items():
            if horizontal:
                x = flow_lo + along
                x = X_MAX + FIRST_X - x if direction == "RL" else x
                y = first_row - zero - across
            else:
                y = flow_hi - along
                y = flow_lo + flow_hi - y if direction == "BT" else y
                x = first_row + zero + across
            pos[k] = (_snap(x), _snap(y))
    if any(not (FIRST_X - 1e-9 <= x <= X_MAX + 1e-9
                and Y_MIN - 1e-9 <= y <= Y_MAX + 1e-9) for x, y in pos.values()):
        # The level cannot be drawn inside Raptor's 150 x 100 canvas at this
        # pitch. Nothing can fix that without overlapping elements, so
        # report it for the caller/log.
        if report is not None:
            report["outside_world"] = report.get("outside_world", 0) + 1
        log.warning("layout: %d elements do not fit Raptor's 150 x 100 "
                    "canvas", len(pos))
    return pos


def _coord(row) -> tuple[float, float] | None:
    try:
        return float(row["xPos"]), float(row["yPos"])
    except (TypeError, ValueError, KeyError):
        return None


def _content_rows(f):
    """(section, row) pairs carrying real content (ID != 0 template row)."""
    out = []
    for sec in _POSITIONED_SECTIONS:
        s = f.sections.get(sec)
        if not s:
            continue
        for r in s.rows:
            if str(r.get("ID", "0")) == "0":
                continue
            out.append((sec, r))
    return out


def _min_pitch(values: list[float]) -> float:
    """Smallest gap between *distinct* coordinate values, else GRID.

    Coincident values are collapsed first: a straight series chain puts
    every element on one y, and that is normal authoring, not crowding.
    """
    unique = sorted(set(values))
    return min((b - a for a, b in itertools.pairwise(unique)), default=GRID)


def _container_is_crammed(coords: list[tuple[float, float]]) -> bool:
    """Whether one container's own elements are crammed together.

    BOTH conditions must hold so already-openable files (Raptor 7 fixtures
    with a stray fractional coordinate, or fine but unusual spacing) are
    never silently rearranged: >=25% of the container's elements off-grid
    AND its closest spacing finer than one grid line.
    """
    if not coords:
        return False
    off = sum(1 for x, y in coords
              if abs(x / GRID - round(x / GRID)) > 1e-6
              or abs(y / GRID - round(y / GRID)) > 1e-6)
    if off / len(coords) < OFF_GRID_FRAC:
        return False
    return min(_min_pitch([x for x, _ in coords]),
               _min_pitch([y for _, y in coords])) < CRAMPED_PITCH


def needs_legacy_normalization(f) -> bool:
    """True when some *container* was authored off the legacy grid badly
    enough to render crammed/overlapping in Raptor 7.

    The check is per-container, not global.  A flat model has one
    container, so this is the original test.  A model with sub-hierarchies
    has several, and their coordinates legitimately interleave -- a block
    at x=4.0 inside one oval and one at x=3.75 inside the next is normal
    authoring, not crowding.  Measuring the minimum pitch across all
    levels therefore read every hierarchical model as crammed, and the
    save path quietly re-laid-out hand-authored figures on every write
    (three of the shipped `new_docs/models` tripped it).
    """
    per_container: dict[int, list[tuple[float, float]]] = {}
    for parent, kinds in _container_children(f).items():
        for rows in kinds.values():
            bucket = per_container.setdefault(parent, [])
            for row in rows:
                coord = _coord(row)
                if coord is not None:
                    bucket.append(coord)
    # Elements are grouped by their parent hierarchy; a top-level block
    # and a block inside an oval are never crowded by each other.
    return any(_container_is_crammed(c) for c in per_container.values())


def _hier_in_out(hier_row) -> tuple[int, int]:
    try:
        return (int(float(hier_row.get("in", 0))),
                int(float(hier_row.get("out", 0))))
    except (TypeError, ValueError):
        return 0, 0


def _container_children(f):
    """parent id -> {'block'/'node'/'event'/'hier': [row, ...]}."""
    kids: dict[int, dict[str, list]] = {}
    for sec, kind in (("BLOCK_DATA", "block"), ("NODE_DATA", "node"),
                      ("EVENT_DATA", "event"), ("HIERARCHY_DATA", "hier")):
        s = f.sections.get(sec)
        if not s:
            continue
        col = _PARENT_COL[sec]
        for r in s.rows:
            if str(r.get("ID", "0")) == "0":
                continue
            try:
                pid = int(float(r.get(col, 0)))
            except (TypeError, ValueError):
                continue
            kids.setdefault(pid, {}).setdefault(kind, []).append(r)
    return kids


def _link_endpoints(f):
    """[(from_kind, from_id, to_kind, to_id)] with RBD prefixes stripped."""
    out: list[tuple[str, int, str, int]] = []
    s = f.sections.get("LINK_DATA")
    if not s:
        return out
    for r in s.rows:
        try:
            out.append((
                str(r.get("FromType", "")).replace("RBD", "", 1).lower(),
                int(float(r.get("FromID", 0))),
                str(r.get("ToType", "")).replace("RBD", "", 1).lower(),
                int(float(r.get("ToID", 0))),
            ))
        except (TypeError, ValueError):
            continue
    return out


def _place_container(children: dict[str, list], links, entries, outs,
                     id_of, report: dict | None = None, *,
                     direction: str = "LR",
                     max_columns: int | None = None,
                     spacing: float = 1.0, hubs=frozenset()) -> None:
    """Layered layout for one container; writes snapped positions back
    into the rows. `outs` (extra pinned keys, e.g. the container's own
    out node) mark where the flow ends."""
    members: dict[tuple[str, int], dict] = {}
    for kind, rows in children.items():
        for r in rows:
            members[(kind, id_of(kind, r))] = r
    if not members:
        return
    edges = []
    for fk, fid, tk, tid in links:
        a, b = (fk, fid), (tk, tid)
        if a in members and b in members and a != b:
            edges.append((a, b))
    from . import element_size

    section_of = {"block": "BLOCK_DATA", "node": "NODE_DATA",
                  "event": "EVENT_DATA", "hier": "HIERARCHY_DATA"}
    # The headless layout uses the shared estimate at the legacy reference
    # scale. The GUI overrides this with exact QFontMetricsF extents.
    sizes = {}
    for key, row in members.items():
        section = section_of.get(key[0])
        if section is None:
            continue
        col = element_size.NAME_COLUMNS.get(section, "")
        sizes[key] = (
            element_size.model_half_width(
                section, row.get(col, ""), element_size.REFERENCE_SCALE),
            element_size.model_half_height(
                section, row.get(col, ""), element_size.REFERENCE_SCALE),
        )
    pos = layout_container_positions(members.keys(), edges,
                                     entries, pins=outs, report=report, sizes=sizes,
                                     scale=element_size.REFERENCE_SCALE,
                                     direction=direction,
                                     max_columns=max_columns,
                                     spacing=spacing, hubs=hubs)
    for k, (x, y) in pos.items():
        members[k]["xPos"] = f"{x:.6f}"
        members[k]["yPos"] = f"{y:.6f}"


def _level_zoom(coords) -> float:
    if not coords:
        return 24.0
    xs = [x for x, _ in coords]
    ys = [y for _, y in coords]
    # The view is pinned at the canvas's top-left (VIEW_ORIGIN_X/Y), so it
    # must reach from there to the content's far edge, not just span the
    # content. Raptor shows 12.85/20 of the zoom vertically (ZoomFit in
    # IDisplay.mod sizes a fit the same way); measuring the height as if
    # it were the width cut the bottom rows of a tall level off.
    span_x = max(xs) / GRID - VIEW_ORIGIN_X
    span_y = (VIEW_ORIGIN_Y - min(ys) / GRID) * 20.0 / 12.85
    zoom = max(span_x, span_y) + ZOOM_PAD
    return float(min(max(round(zoom), ZOOM_MIN), ZOOM_MAX))


def repair_link_parents(f) -> int:
    """Fix LINK_DATA rows whose `pID` (owning window) disagrees with both
    endpoints' shared parent.

    Raptor 7 draws a link inside the window its `pID` names, so a
    link between two elements both parented to hierarchy 11 but tagged
    pID=0 belongs to the HOME window: inside HSB3's view the two
    elements render unconnected, and on home the link dangles off
    nothing (our GUI draws by topology, the legacy app trusts pID). When
    both endpoints resolve to the same parent, that parent IS the owning
    window; repair to it. Cross-boundary links (endpoints in different
    containers) have no inferable owner and are left alone. Safe to run
    unconditionally — consistent files change zero rows. Returns the
    number of repaired rows."""
    parent_of: dict[tuple[str, int], int] = {}
    for sec, kind in (("BLOCK_DATA", "block"), ("NODE_DATA", "node"),
                      ("EVENT_DATA", "event"), ("HIERARCHY_DATA", "hier")):
        s = f.sections.get(sec)
        if not s:
            continue
        idcol = "ID"
        for r in s.rows:
            try:
                parent_of[(kind, int(float(r[idcol])))] = \
                    int(float(r.get(_PARENT_COL[sec], 0)))
            except (TypeError, ValueError, KeyError):
                continue
    fixed = 0
    s = f.sections.get("LINK_DATA")
    if not s:
        return 0
    for r in s.rows:
        try:
            fp = parent_of.get((r["FromType"].replace("RBD", "", 1).lower(),
                                int(float(r["FromID"]))))
            tp = parent_of[(r["ToType"].replace("RBD", "", 1).lower(),
                            int(float(r["ToID"])))]
        except (TypeError, ValueError, KeyError):
            continue
        if fp is not None and fp == tp:
            pid = int(r["pID"]) if str(r.get("pID", "")).strip() else -1
            if pid != fp:
                r["pID"] = str(fp)
                fixed += 1
    if fixed:
        log.info("repair_link_parents: fixed %d link(s) whose pID "
                 "disagreed with their endpoints' shared parent", fixed)
    return fixed


def normalize_node_kofn(f) -> int:
    """Declare an explicit required-good count for multi-input nodes on
    .rbd export.

    Our `.rbds` convention stores `k=-1` on parallel/OR merge nodes
    ("at least one good path"; `typed.node_from_row` maps it to 1 at
    load). The legacy format uses the same `-1` for a DIFFERENT thing --
    "the user never opened the K-of-N dialog for this node"
   -- and it is only ever seen on nodes with
    `n=1`, where there is no K-of-N concept to declare: every real
    fixture's multi-input node carries an explicit k (Capacity1's Power
    2/3, Comm 1/2, ComplexModel's join 2/3, ...), and the real node
    dialog REJECTS anything outside 1..connectIntoNum, so Raptor 7 opens such a node as "paths connected but
    the required number was never declared".

    Coerce `k=-1` to `1` for any node with more than one incoming link
    (the same semantics our engine gives the sentinel). Single-input
    nodes keep `-1` -- the Raptor 7 reader itself converts that to
    goodPaths=1. Safe to run unconditionally:
    zero rows change on files whose multi-input nodes already declare
    k (every Raptor 7 fixture). Returns the number of rows changed."""
    incoming: dict[int, int] = {}
    s = f.sections.get("LINK_DATA")
    if s:
        for r in s.rows:
            if str(r.get("ToType", "")).replace("RBD", "", 1).lower() \
                    != "node":
                continue
            try:
                nid = int(float(r["ToID"]))
            except (TypeError, ValueError, KeyError):
                continue
            incoming[nid] = incoming.get(nid, 0) + 1
    fixed = 0
    ns = f.sections.get("NODE_DATA")
    if not ns:
        return 0
    for r in ns.rows:
        if str(r.get("k", "")).strip() != "-1":
            continue
        try:
            nid = int(float(r["ID"]))
        except (TypeError, ValueError, KeyError):
            continue
        if incoming.get(nid, 0) > 1:
            r["k"] = "1"
            fixed += 1
    if fixed:
        log.info("normalize_node_kofn: declared k=1 for %d multi-input "
                 "node(s) that carried the unspecified -1 sentinel", fixed)
    return fixed


#: Raptor 7 authored element names within 20 characters (the report
#: writers' SUBSTR(1,20,...) and the dialogs' field widths assume it).
#: Our own results reports no longer truncate (see reports.py), but the
#: legacy file format is where the cap belongs.
LEGACY_NAME_CAP = 20


def _truncate_unique(name: str, taken: set[str]) -> str:
    """`name` cut to the legacy 20-char cap; when that collides with an
    already-assigned name (or another truncated twin), append `~n`
    (n = 2, 3, ...) and re-cut so every legacy name stays unique --
    Raptor 7 keys selections by name in several dialogs, and a
    distinguisher beats a silent merge."""
    base = name[:LEGACY_NAME_CAP]
    if base not in taken:
        return base
    n = 2
    while True:
        suffix = f"~{n}"
        candidate = base[:LEGACY_NAME_CAP - len(suffix)] + suffix
        if candidate not in taken:
            return candidate
        n += 1


def cap_legacy_names(f) -> int:
    """Cap element names at the legacy 20-character limit on .rbd save
    (display-only: the .rbds keeps the full names; IDs are untouched).
    Only names that EXCEED the cap are touched -- duplicates among
    already-legal names are real data and must round-trip unchanged
    (mass rename to one name is a supported flow, IDs remain the key).
    A truncated name that lands on an already-taken string gets a `~n`
    distinguisher so every legacy name stays unique. No-op for names
    already within the cap (every Raptor 7 fixture). Returns the number of
    rows changed."""
    sections = (
        ("BLOCK_DATA", "blockName"),
        ("EVENT_DATA", "eventName"),
        ("NODE_DATA", "Name"),
        ("HIERARCHY_DATA", "hierarchyName"),
        ("COMMENTS", "Name"),
    )
    fixed = 0
    seen: set[str] = set()
    for sec_name, col in sections:
        s = f.sections.get(sec_name)
        if not s:
            continue
        for r in s.rows:
            name = r.get(col, "")
            if not name:
                continue
            if len(name) <= LEGACY_NAME_CAP:
                # Within the cap: keep verbatim (duplicates included --
                # renaming them would rewrite user data on every save).
                seen.add(name)
                continue
            new = _truncate_unique(name, seen)
            if new != name:
                fixed += 1
            r[col] = new
            seen.add(new)
    if fixed:
        log.info("cap_legacy_names: capped %d element name(s) to %d "
                 "chars (uniqueness preserved)", fixed, LEGACY_NAME_CAP)
    return fixed


def normalize_legacy_layout(f, force: bool = False,
                            report: dict | None = None, *,
                            direction: str = "LR",
                            max_columns: int | None = None,
                            spacing: float = 1.0) -> bool:
    """Re-layout an off-grid model onto the legacy grid (in place).
    Returns True when anything was moved. `force` skips the gate (an
    explicit Auto Layout pass over every container).

    `report["outside_world"]` counts the containers that do not fit
    Raptor's canvas."""
    if not force and (_SAVE_GATE_OFF.get() or not needs_legacy_normalization(f)):
        return False
    kids = _container_children(f)
    from raptor.core.patterns import hubs
    taps = hubs(f)
    links = _link_endpoints(f)

    hier_rows: dict[int, dict] = {}
    for sec, r in _content_rows(f):
        if sec == "HIERARCHY_DATA":
            try:
                hier_rows[int(float(r["ID"]))] = r
            except (TypeError, ValueError, KeyError):
                pass

    def id_of(kind, r):
        try:
            return int(float(r.get("ID", 0)))
        except (TypeError, ValueError):
            return 0

    # events hang off their parent block/hier: snapshot every positioned
    # element's coord so each event can follow its parent's delta
    before: dict[int, tuple[float, float]] = {}
    for sec, r in _content_rows(f):
        if sec in ("BLOCK_DATA", "HIERARCHY_DATA"):
            try:
                i = int(float(r["ID"]))
            except (TypeError, ValueError):
                continue
            if c := _coord(r):
                before[i] = c

    for parent in sorted(kids):
        children = kids[parent]
        if parent == 0:
            entries = [("node", id_of("node", r))
                       for r in children.get("node", [])
                       if str(r.get("Type", "")) == "1"]
            # Pin only the real terminal marker(s) to the centre line. A
            # regular node (Type 2) must not be pinned: pinning every
            # regular node would force same-layer nodes (e.g. two group
            # `*_in`/`*_out` nodes) onto identical coordinates and render
            # them stacked on top of each other.
            outs = {("node", id_of("node", r))
                    for r in children.get("node", [])
                    if str(r.get("Type", "")) in ("3", "5")}
        else:
            inh, outh = _hier_in_out(hier_rows.get(parent, {}))
            entries = [("node", inh)] if inh else []
            outs = {("node", outh)} if outh else set()
        _place_container(children, links, entries, outs, id_of, report,
                         direction=direction,
                         max_columns=max_columns, spacing=spacing, hubs=taps)

    # events follow their parent element's movement delta
    moved: dict[int, tuple[float, float]] = {}
    for sec, r in _content_rows(f):
        if sec in ("BLOCK_DATA", "HIERARCHY_DATA"):
            try:
                i = int(float(r["ID"]))
            except (TypeError, ValueError):
                continue
            if c := _coord(r):
                if i in before and before[i] != c:
                    moved[i] = (c[0] - before[i][0],
                                c[1] - before[i][1])
    for sec, r in _content_rows(f):
        if sec != "EVENT_DATA":
            continue
        try:
            pid = int(float(r.get("ParentId", 0)))
        except (TypeError, ValueError):
            continue
        d = moved.get(pid)
        if d:
            c = _coord(r)
            if c:
                r["xPos"] = f"{_snap(c[0] + d[0]):.6f}"
                r["yPos"] = f"{_snap(c[1] + d[1]):.6f}"

    # view zooms/origins: home from SYSTEM_DATA, each hierarchy from its
    # own content
    source_row = f.sections["SYSTEM_DATA"].rows[0]
    home = [c for kind in ("block", "node", "event")
            for r in kids.get(0, {}).get(kind, [])
            if (c := _coord(r)) is not None]
    source_row["zoomVal"] = f"{_level_zoom(home):.6f}"
    source_row["xOrigin"] = f"{VIEW_ORIGIN_X:.6f}"
    source_row["yOrigin"] = f"{VIEW_ORIGIN_Y:.6f}"
    for hid, children in kids.items():
        h = hier_rows.get(hid)
        if h is None:
            continue
        coords = [c for kind in ("block", "node", "event")
                  for r in children.get(kind, [])
                  if (c := _coord(r)) is not None]
        h["zoom"] = f"{_level_zoom(coords):.6f}"
        h["xOrigin"] = f"{VIEW_ORIGIN_X:.6f}"
        h["yOrigin"] = f"{VIEW_ORIGIN_Y:.6f}"
    log.info("normalize_legacy_layout: re-laid %d container(s) onto the "
             "1.25 grid", len(kids))
    return True
