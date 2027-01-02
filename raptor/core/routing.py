"""Orthogonal (right-angled) link routing -- deliberately simple.

Given the two ports of a link, the side each leaves/enters by, and the
boxes of the other elements, find a polyline made only of horizontal and
vertical segments that stays clear of those boxes. It never moves an
element and it is not a general router:

* it tries a short, fixed list of candidate shapes (straight, L, Z and a
  five-segment detour) whose bends lie on a handful of "lanes" -- the
  midpoint between the ports and the edges of nearby boxes -- and takes the
  first-best one that hits nothing;
* if none of those is clear it searches the lines beside the nearby elements
  (`_way_round`), within a fixed amount of work;
* if that finds nothing, or the time budget is spent, it returns ``None`` and the
  caller draws its ordinary straight line. A link is never left unrouted.

Qt-free, so the GUI canvas and the SVG renderer share it.
"""
from __future__ import annotations

import heapq
import itertools
import time
from bisect import bisect_left, bisect_right
from collections.abc import Hashable, Iterable, Sequence
from dataclasses import dataclass, field

Point = tuple[float, float]
Rect = tuple[float, float, float, float]       # left, top, right, bottom

#: The link styles. "straight" is port to port; "angled" leaves and enters
#: along the port's normal for a short stub and runs straight between the
#: stubs; "orthogonal" is right angles only, clear of other elements.
ROUTING_MODES = ("straight", "angled", "orthogonal")

#: Outward unit vector of each side of an element.
OUT = {"left": (-1.0, 0.0), "right": (1.0, 0.0),
       "top": (0.0, -1.0), "bottom": (0.0, 1.0)}

STUB = 14.0          # distance a link runs straight out of a port
CLEARANCE = 8.0      # gap kept between a link and an element's box
MAX_LANES = 10       # lane coordinates tried per axis (nearest first)
TRACK = 12.0         # distance between two fans' lanes in one gap
SIDE_STEP = 6.0      # how far a detour keeps from the middle of a gap
SEARCH_PAD = 300.0   # how far round a link's span `_way_round` looks
SEARCH_STEPS = 8000  # places it tries before it gives up
BEND_COST = 100.0    # how much longer a way it takes to save one bend


class ObstacleIndex:
    """A grid index over element boxes, built once per redraw.

    `Router._search` used to rebuild and scan every element box for every
    link, so a full redraw was O(links × elements) before the route deadline
    even ran. The index stores each box in the grid cells it overlaps and
    answers a span query with only the boxes near that span.
    """

    #: Bigger than the largest ordinary element; a box spans at most a few
    #: cells, while a 10k-element drawing still gets a useful bucketing.
    CELL = 256.0

    def __init__(self, boxes: Sequence[Rect], cell: float | None = None):
        self.boxes = list(boxes)
        self.cell = float(cell or self.CELL)
        self._cells: dict[tuple[int, int], list[int]] = {}
        for i, (l, t, r, b) in enumerate(self.boxes):
            for cx in range(int(l // self.cell), int(r // self.cell) + 1):
                for cy in range(int(t // self.cell), int(b // self.cell) + 1):
                    self._cells.setdefault((cx, cy), []).append(i)

    def near(self, left: float, top: float, right: float,
             bottom: float, pad: float = 200.0) -> list[Rect]:
        """Boxes that can matter for a route spanning the given rectangle.

        A little `pad` keeps the lane candidates around the span, matching
        the old "near the link's span" filter. A box is returned once even
        when it overlaps several cells."""
        xlo, xhi = sorted((left, right))
        ylo, yhi = sorted((top, bottom))
        xlo, xhi, ylo, yhi = (xlo - pad, xhi + pad,
                              ylo - pad, yhi + pad)
        seen: set[int] = set()
        out: list[Rect] = []
        for cx in range(int(xlo // self.cell), int(xhi // self.cell) + 1):
            for cy in range(int(ylo // self.cell), int(yhi // self.cell) + 1):
                for i in self._cells.get((cx, cy), ()):
                    if i in seen:
                        continue
                    seen.add(i)
                    box = self.boxes[i]
                    if (box[2] > xlo and box[0] < xhi
                            and box[3] > ylo and box[1] < yhi):
                        out.append(box)
        return out


def _hits(a: Point, b: Point, boxes: Sequence[Rect]) -> bool:
    """Does the axis-aligned segment a-b cross the interior of any box?"""
    x0, x1 = (a[0], b[0]) if a[0] <= b[0] else (b[0], a[0])
    y0, y1 = (a[1], b[1]) if a[1] <= b[1] else (b[1], a[1])
    for left, top, right, bottom in boxes:
        if x1 > left and x0 < right and y1 > top and y0 < bottom:
            return True
    return False


def _tidy(pts: list[Point]) -> list[Point] | None:
    """Drop repeated and collinear points. None if the route doubles back
    on itself (a 180-degree turn), which reads as a glitch, not a route."""
    out: list[Point] = []
    for p in pts:
        if out and abs(p[0] - out[-1][0]) < 1e-6 and abs(p[1] - out[-1][1]) < 1e-6:
            continue
        out.append(p)
    i = 1
    while i < len(out) - 1:
        a, b, c = out[i - 1], out[i], out[i + 1]
        d1 = (b[0] - a[0], b[1] - a[1])
        d2 = (c[0] - b[0], c[1] - b[1])
        cross = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(cross) < 1e-6:
            if d1[0] * d2[0] + d1[1] * d2[1] < 0:
                return None
            del out[i]
        else:
            i += 1
    return out if len(out) >= 2 else None


def _length(pts: list[Point]) -> float:
    return sum(abs(b[0] - a[0]) + abs(b[1] - a[1]) for a, b in itertools.pairwise(pts))


def _clear(pts: list[Point], boxes: Sequence[Rect]) -> bool:
    return all(not _hits(a, b, boxes) for a, b in itertools.pairwise(pts))


def _clear_indexed(pts: list[Point], index: ObstacleIndex,
                   p0: Point, p3: Point) -> bool:
    """Collision check against the full model, queried per route span.

    Lane candidates may sit outside the original span (a wide nearby box
    contributes a far edge), so the span-filtered set used for lane choice
    is not enough for correctness: ask the index again for every box near
    the candidate route's own bounding box.
    """
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    boxes = [(l - CLEARANCE / 2, t - CLEARANCE / 2,
              r + CLEARANCE / 2, b + CLEARANCE / 2)
             for l, t, r, b in index.near(min(xs), min(ys), max(xs), max(ys),
                                          pad=CLEARANCE)
             if not (l - 1 <= p0[0] <= r + 1 and t - 1 <= p0[1] <= b + 1)
             and not (l - 1 <= p3[0] <= r + 1 and t - 1 <= p3[1] <= b + 1)]
    return _clear(pts, boxes)


def _lanes(mid: float, lo: float, hi: float, edges: list[float]) -> list[float]:
    """Candidate coordinates for a bend: the midpoint first, then box edges
    (pushed out by the clearance) nearest the midpoint."""
    cand = {round(mid, 1)}
    for e in edges:
        cand.add(round(e - CLEARANCE, 1))
        cand.add(round(e + CLEARANCE, 1))
    ordered = sorted(cand, key=lambda v: abs(v - mid))
    return ordered[:MAX_LANES]


def _way_round(s0: Point, s3: Point, boxes: Sequence[Rect]) -> list[Point] | None:
    """The best right-angled way from `s0` to `s3` that keeps off `boxes`
    (already grown by the clearance), over the lines that run beside them:
    a link past several stages needs more bends than the fixed shapes have.
    None when there is no way, or not within `SEARCH_STEPS`."""
    half = CLEARANCE / 2
    xs = sorted({s0[0], s3[0], *(v for b in boxes for v in (b[0] - half, b[2] + half))})
    ys = sorted({s0[1], s3[1], *(v for b in boxes for v in (b[1] - half, b[3] + half))})
    # The steps between neighbouring lines that a box is in the way of.
    shut: set[tuple[int, int, int]] = set()
    for l, t, r, b in boxes:
        x_in = range(bisect_right(xs, l), bisect_left(xs, r))
        y_in = range(bisect_right(ys, t), bisect_left(ys, b))
        across = range(max(0, bisect_right(xs, l) - 1), min(len(xs) - 1, bisect_left(xs, r)))
        down = range(max(0, bisect_right(ys, t) - 1), min(len(ys) - 1, bisect_left(ys, b)))
        shut.update((i, j, 0) for i in across for j in y_in)
        shut.update((i, j, 1) for i in x_in for j in down)
    start = (bisect_left(xs, s0[0]), bisect_left(ys, s0[1]))
    end = (bisect_left(xs, s3[0]), bisect_left(ys, s3[1]))
    # A state is a crossing of two lines and the way it was reached:
    # 0 along x, 1 along y, 2 the start.
    first = (*start, 2)
    paid: dict[tuple[int, int, int], float] = {first: 0.0}
    came: dict[tuple[int, int, int], tuple[int, int, int]] = {}
    todo = [(0.0, first)]
    done: set[tuple[int, int, int]] = set()
    while todo and len(done) < SEARCH_STEPS:
        _guess, here = heapq.heappop(todo)
        if here in done:
            continue
        done.add(here)
        i, j, way = here
        if (i, j) == end:
            out = [(xs[i], ys[j])]
            while here in came:
                here = came[here]
                out.append((xs[here[0]], ys[here[1]]))
            return out[::-1]
        for i2, j2, turn, gate in ((i - 1, j, 0, (i - 1, j, 0)), (i + 1, j, 0, (i, j, 0)),
                                   (i, j - 1, 1, (i, j - 1, 1)), (i, j + 1, 1, (i, j, 1))):
            if not (0 <= i2 < len(xs) and 0 <= j2 < len(ys)) or gate in shut:
                continue
            cost = (paid[here] + abs(xs[i2] - xs[i]) + abs(ys[j2] - ys[j])
                    + (BEND_COST if way not in (turn, 2) else 0.0))
            there = (i2, j2, turn)
            if cost < paid.get(there, float("inf")):
                paid[there] = cost
                came[there] = here
                left = abs(xs[i2] - s3[0]) + abs(ys[j2] - s3[1])
                heapq.heappush(todo, (cost + left, there))
    return None


class Router:
    """Orthogonal router with a time budget.

    ``per_route_s`` caps one link; ``window_s`` / ``total_s`` cap the sum over
    a burst (a full redraw of a big model): once ``total_s`` is spent inside
    one ``window_s`` every further link falls back to a straight line until
    the window rolls over, so a slow layout can never freeze the canvas."""

    def __init__(self, per_route_s: float = 0.02, total_s: float = 0.4,
                 window_s: float = 1.0):
        self.per_route_s = per_route_s
        self.total_s = total_s
        self.window_s = window_s
        self._window_start = 0.0
        self._spent = 0.0
        self.fallbacks = 0            # links drawn straight (any reason)

    def start_burst(self) -> None:
        """A new redraw: it has the whole budget, whatever was drawn just
        before it. (Placing the elements of a large layout used the budget
        up, and the finished drawing came out in straight lines.)"""
        self._window_start, self._spent = time.monotonic(), 0.0

    def route(self, p0: Point, exit_side: str, p3: Point, entry_side: str,
              obstacles: Sequence[Rect] | ObstacleIndex,
              hint: tuple[str, float] | None = None,
              side_step: float = 0.0) -> list[Point] | None:
        """The polyline p0..p3 (including both ports), or None to fall back.

        `obstacles` may be a plain sequence (one link) or an
        :class:`ObstacleIndex` built once for a redraw; the index narrows
        the candidates to the link's span before any box is inspected.
        `hint` is a preferred bend lane `("x" | "y", coordinate)` -- see
        `fan_hint` -- tried before the router's own choice. `side_step`
        moves a detour that runs along the flow off the middle of the gap it
        uses (see `detour_side_step`)."""
        t0 = time.monotonic()
        if t0 - self._window_start > self.window_s:
            self._window_start, self._spent = t0, 0.0
        if self._spent >= self.total_s:
            self.fallbacks += 1
            return None
        index = obstacles if isinstance(obstacles, ObstacleIndex) else None
        # Pad past the lane filter's own reach (200 around the stub-extended
        # span, on boxes inflated by CLEARANCE/2) so `_search` sees exactly
        # the boxes the linear scan did.
        boxes = (index.near(p0[0], p0[1], p3[0], p3[1],
                            pad=200.0 + STUB + CLEARANCE)
                 if index is not None else obstacles)
        try:
            result = self._search(p0, exit_side, p3, entry_side, boxes,
                                  t0 + self.per_route_s, hint, index=index,
                                  side_step=side_step)
            if result is None:
                result = self._search_wide(p0, exit_side, p3, entry_side,
                                           obstacles)
        finally:
            self._spent += time.monotonic() - t0
        if result is None:
            self.fallbacks += 1
        return result

    @staticmethod
    def _search_wide(p0: Point, exit_side: str, p3: Point, entry_side: str,
                     obstacles: Sequence[Rect] | ObstacleIndex) -> list[Point] | None:
        """`_way_round` between the two stubs, over the elements near them."""
        d0, d3 = OUT[exit_side], OUT[entry_side]
        s0 = (p0[0] + d0[0] * STUB, p0[1] + d0[1] * STUB)
        s3 = (p3[0] + d3[0] * STUB, p3[1] + d3[1] * STUB)
        near = (obstacles.near(*s0, *s3, pad=SEARCH_PAD)
                if isinstance(obstacles, ObstacleIndex) else obstacles)
        half = CLEARANCE / 2
        boxes = [(l - half, t - half, r + half, b + half) for l, t, r, b in near]
        way = _way_round(s0, s3, boxes)
        return _tidy([p0, *way, p3]) if way is not None else None

    def _search(self, p0, exit_side, p3, entry_side, obstacles, deadline,
                hint=None, index=None, side_step=0.0):
        d0, d3 = OUT[exit_side], OUT[entry_side]
        s0 = (p0[0] + d0[0] * STUB, p0[1] + d0[1] * STUB)
        s3 = (p3[0] + d3[0] * STUB, p3[1] + d3[1] * STUB)
        boxes = [(l - CLEARANCE / 2, t - CLEARANCE / 2, r + CLEARANCE / 2, b + CLEARANCE / 2)
                 for l, t, r, b in obstacles
                 # the two linked elements are not obstacles: their own
                 # outline is where the ports sit
                 if not (l - 1 <= p0[0] <= r + 1 and t - 1 <= p0[1] <= b + 1)
                 and not (l - 1 <= p3[0] <= r + 1 and t - 1 <= p3[1] <= b + 1)]

        # Only boxes near the link's span matter for lane choice.
        xlo, xhi = sorted((s0[0], s3[0]))
        ylo, yhi = sorted((s0[1], s3[1]))
        near = [b for b in boxes
                if b[2] > xlo - 200 and b[0] < xhi + 200
                and b[3] > ylo - 200 and b[1] < yhi + 200]
        xedges = [v for b in near for v in (b[0], b[2])]
        yedges = [v for b in near for v in (b[1], b[3])]
        across = d0[0] != 0.0
        xs = _lanes((s0[0] + s3[0]) / 2 + (0.0 if across else side_step),
                    xlo, xhi, xedges)
        ys = _lanes((s0[1] + s3[1]) / 2 + (side_step if across else 0.0),
                    ylo, yhi, yedges)

        def clear(pts: list[Point]) -> bool:
            return (_clear_indexed(pts, index, p0, p3)
                    if index is not None else _clear(pts, boxes))
        if hint is not None:
            # A fan's shared lane wins whenever it is clear -- even over an
            # L shape, which has fewer bends but bends beside the block
            # rather than on the lane the rest of the fan uses.
            lane = round(hint[1], 1)
            z = ([(lane, s0[1]), (lane, s3[1])] if hint[0] == "x"
                 else [(s0[0], lane), (s3[0], lane)])
            pts = _tidy([p0, s0, *z, s3, p3])
            if pts is not None and clear(pts):
                return pts
        mids: list[list[Point]] = []
        if abs(s0[0] - s3[0]) < 1e-6 or abs(s0[1] - s3[1]) < 1e-6:
            mids.append([])                                  # already in line
        mids += [[(s0[0], s3[1])], [(s3[0], s0[1])]]         # L shapes
        mids += [[(x, s0[1]), (x, s3[1])] for x in xs]       # Z, vertical lane
        mids += [[(s0[0], y), (s3[0], y)] for y in ys]       # Z, horizontal lane
        mids += [[(x, s0[1]), (x, y), (s3[0], y)]            # detours
                 for x in xs[:4] for y in ys[:4]]

        best: tuple[float, list[Point]] | None = None
        for _i, mid in enumerate(mids):
            if time.monotonic() > deadline:
                break
            pts = _tidy([p0, s0, *mid, s3, p3])
            if pts is None or not clear(pts):
                continue
            # fewest bends, then shortest; earlier candidates win ties
            cost = len(pts) * 1000.0 + _length(pts)
            if best is None or cost < best[0]:
                best = (cost, pts)
        return best[1] if best else None


def fan_hint(exit_side: str, entry_side: str, p0: Point, p3: Point,
             targets: Sequence[Rect], sources: Sequence[Rect]) -> tuple[str, float] | None:
    """A shared bend lane for a link that is one of a fan.

    Every link out of one element (`targets`: the boxes it feeds) or into one
    element (`sources`: the boxes that feed it) should bend on the same line,
    midway between the facing edges of the two columns, rather than each at
    the midpoint of its own two ports -- which, with blocks of different
    widths, staggers the vertical runs. The larger fan decides (ties: the
    fan-out). None if the link is not part of a fan, or does not run along a
    single axis (the L shapes need no lane)."""
    if exit_side in ("left", "right") and entry_side in ("left", "right"):
        axis, i = "x", 0
    elif exit_side in ("top", "bottom") and entry_side in ("top", "bottom"):
        axis, i = "y", 1
    else:
        return None
    lo, hi = i, i + 2                  # a Rect's near and far index on this axis
    sign = OUT[exit_side][i]
    a, b = p0[i], p3[i]
    if len(targets) >= len(sources) and len(targets) > 1:
        # the nearest target edge ahead of the source
        edges = [(t[lo] if sign > 0 else t[hi]) for t in targets]
        ahead = [e for e in edges if (e - a) * sign > 0]
        return (axis, (a + min(ahead, key=lambda e: e * sign)) / 2) if ahead else None
    if len(sources) > 1:
        edges = [(s[hi] if sign > 0 else s[lo]) for s in sources]
        behind = [e for e in edges if (b - e) * sign > 0]
        return (axis, (max(behind, key=lambda e: e * sign) + b) / 2) if behind else None
    return None


def detour_side_step(targets: int, sources: int) -> float:
    """Which side of the middle of a gap a link's detour runs on: one side
    for a link that fans out of its source, the other for one that fans into
    its target. Without it the link into an element and the link out of the
    one before it ran along the same line, and read as one link between the
    two."""
    if max(targets, sources) <= 1:
        return 0.0
    return -SIDE_STEP if targets >= sources else SIDE_STEP


@dataclass(slots=True)
class Run:
    """One link as `share_gaps` needs it. `source` and `target` identify the
    two elements; `targets` and `sources` are the boxes `fan_hint` takes."""
    key: Hashable
    exit_side: str
    entry_side: str
    p0: Point
    p3: Point
    source: Hashable
    target: Hashable
    targets: Sequence[Rect]
    sources: Sequence[Rect]
    #: The drawing has a page flow of its own (Auto Layout set it).
    laid_out: bool = False
    #: The two elements lie on top of one another, as in a model whose
    #: elements have no places yet: there is nothing to go round.
    stacked: bool = False


def overlap(a: Rect, b: Rect) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


@dataclass(slots=True)
class _Net:
    """The links that bend on one line: a fan, or a single link."""
    axis: str
    lane: float
    reach: float                 # how far the lane may move either way
    flow: float                  # +1 when the links run up the axis, else -1
    keys: list[Hashable] = field(default_factory=list)
    enter: list[float] = field(default_factory=list)
    leave: list[float] = field(default_factory=list)
    enter_at: set[int] = field(default_factory=set)
    leave_at: set[int] = field(default_factory=set)

    def span(self) -> tuple[float, float]:
        ends = (*self.enter, *self.leave)
        return min(ends), max(ends)


def _before_cost(a: _Net, b: _Net) -> float:
    """What it costs to put `a`'s line upstream of `b`'s: a crossing for
    each branch that has to pass the other's line, and far more for two
    branches that would run along one another."""
    (alo, ahi), (blo, bhi) = a.span(), b.span()
    cost = sum(1.0 for v in a.leave if blo < v < bhi)
    cost += sum(1.0 for v in b.enter if alo < v < ahi)
    return cost + 1000.0 * sum(1.0 for v in a.leave for w in b.enter
                               if abs(v - w) < 2.0)


def share_gaps(runs: Iterable[Run]) -> dict[Hashable, tuple[str, float] | None]:
    """The bend lane of every link of a drawing (`Router.route`'s `hint`).

    A fan bends on one line (`fan_hint`). Two fans between the same two
    columns had the same line, so nothing showed which branch belonged to
    which. Fans that would meet get a line each, `TRACK` apart, in the order
    that crosses least."""
    nets: dict[Hashable, _Net] = {}
    out: dict[Hashable, tuple[str, float] | None] = {}
    known: dict[Hashable, tuple[str, float] | None] = {}
    for run in runs:
        fan_out = len(run.targets) >= len(run.sources) and len(run.targets) > 1
        fan_in = not fan_out and len(run.sources) > 1
        net_key: Hashable = (("out", run.source, run.exit_side, run.entry_side)
                             if fan_out else
                             ("in", run.target, run.exit_side, run.entry_side)
                             if fan_in else ("one", run.key))
        if net_key not in known:
            known[net_key] = fan_hint(run.exit_side, run.entry_side, run.p0,
                                      run.p3, run.targets, run.sources)
        hint = known[net_key]
        out[run.key] = hint
        horizontal = {run.exit_side, run.entry_side} == {"left", "right"}
        if not horizontal and {run.exit_side, run.entry_side} != {"top", "bottom"}:
            continue
        i = 0 if horizontal else 1
        a, b = run.p0[i], run.p3[i]
        if (b - a) * OUT[run.exit_side][i] <= 2 * STUB:
            continue                     # runs back: the router's business
        if hint is None and abs(run.p0[1 - i] - run.p3[1 - i]) < 1.0:
            continue                     # a level link has no bend
        lane = hint[1] if hint is not None else (a + b) / 2
        net = nets.get(net_key)
        if net is None:
            near = b if fan_in else a
            net = nets[net_key] = _Net("x" if horizontal else "y", lane,
                                       max(0.0, abs(lane - near) - STUB),
                                       OUT[run.exit_side][i])
        net.keys.append(run.key)
        net.enter.append(run.p0[1 - i])
        net.leave.append(run.p3[1 - i])
        net.enter_at.add(round(run.p0[1 - i]))
        net.leave_at.add(round(run.p3[1 - i]))

    # Lines are ordered along the flow, so links that run the other way (a
    # row that turns back) are a gap of their own.
    ordered = sorted(nets.values(),
                     key=lambda n: (n.axis, n.flow, n.lane, n.span()))
    for _axis, group in itertools.groupby(ordered, key=lambda n: (n.axis, n.flow)):
        for gap in _meeting(list(group)):
            _spread(gap, out)
    return out


def _meeting(nets: list[_Net], close: bool = False) -> list[list[_Net]]:
    """The groups of nets whose lines would touch, directly or through
    another, and of those further apart where one has a branch out on the
    level another comes in on (not with `close`). `nets` is in lane order."""
    parent = list(range(len(nets)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(nets):
        alo, ahi = a.span()
        for j in range(i + 1, len(nets)):
            b = nets[j]
            apart = b.lane - a.lane
            if apart >= max(TRACK, a.reach + b.reach):
                break
            blo, bhi = b.span()
            touch = blo <= ahi + 2.0 and alo <= bhi + 2.0
            first, second = (a, b) if a.flow > 0 else (b, a)
            if touch and (apart < TRACK or (
                    not close and first.leave_at & second.enter_at)):
                parent[root(j)] = root(i)
    groups: dict[int, list[_Net]] = {}
    for i, net in enumerate(nets):
        groups.setdefault(root(i), []).append(net)
    return [g for g in groups.values() if len(g) > 1]


def _tracks(nets: Sequence[_Net]) -> list[int]:
    """Which line of the gap each net is on, in the order given. Nets that
    do not meet can share one."""
    track: list[int] = []
    for i, net in enumerate(nets):
        lo, hi = net.span()
        met = [track[j] for j in range(i)
               if nets[j].span()[0] <= hi + 2.0 and lo <= nets[j].span()[1] + 2.0]
        track.append(max(met) + 1 if met else 0)
    return track


def _spread(nets: list[_Net], out: dict[Hashable, tuple[str, float] | None],
            close: bool = False) -> None:
    """Give each net of one group its own lane."""
    nets.sort(key=lambda n: (n.span(), n.lane))
    for _pass in range(min(len(nets), 12)):
        swapped = False
        for i in range(len(nets) - 1):
            if _before_cost(nets[i + 1], nets[i]) < _before_cost(nets[i], nets[i + 1]):
                nets[i], nets[i + 1] = nets[i + 1], nets[i]
                swapped = True
        if not swapped:
            break
    track = _tracks(nets)
    last = max(track)
    if not last:
        return
    middle = sum(n.lane for n in nets) / len(nets)
    flow = nets[0].flow
    step = min(TRACK, 2.0 * min(n.reach for n in nets) / last)
    if not close and any(abs(middle + flow * (t - last / 2.0) * step - n.lane) > max(n.reach, TRACK)
           for n, t in zip(nets, track, strict=True)):
        # Too far apart for one gap: only those that touch.
        for part in _meeting(sorted(nets, key=lambda n: n.lane), close=True):
            _spread(part, out, close=True)
        return
    for net, t in zip(nets, track, strict=True):
        lane = middle + flow * (t - last / 2.0) * step
        for key in net.keys:
            out[key] = (net.axis, round(lane, 1))


def runs_through(points: Sequence[Point], obstacles: ObstacleIndex) -> bool:
    """Does a drawn link (its ports first and last) go through an element
    other than its own two?"""
    p0, p3 = points[0], points[-1]

    def own(box: Rect) -> bool:
        l, t, r, b = box
        return any(l - 1 <= p[0] <= r + 1 and t - 1 <= p[1] <= b + 1
                   for p in (p0, p3))

    for a, b in itertools.pairwise(points):
        for box in obstacles.near(a[0], a[1], b[0], b[1], pad=0.0):
            if not own(box) and _clips(a, b, box):
                return True
    return False


def _clips(a: Point, b: Point, box: Rect, inset: float = 3.0) -> bool:
    """Does the segment a-b, at any angle, pass through the box? Grazing its
    outline does not count."""
    left, top, right, bottom = (box[0] + inset, box[1] + inset,
                                box[2] - inset, box[3] - inset)
    if left >= right or top >= bottom:
        return False
    t0, t1 = 0.0, 1.0
    dx, dy = b[0] - a[0], b[1] - a[1]
    for p, q in ((-dx, a[0] - left), (dx, right - a[0]),
                 (-dy, a[1] - top), (dy, bottom - a[1])):
        if p == 0:
            if q < 0:
                return False
        elif p < 0:
            t0 = max(t0, q / p)
        else:
            t1 = min(t1, q / p)
    return t0 < t1


def _between_bands(p0: Point, side: str, p3: Point, entry: str,
                   obstacles: ObstacleIndex) -> list[Point] | None:
    """A link back to another band, run along the middle of the widest gap
    between the two bands: clear of their elements, names and links. None
    when nothing is free between the ports."""
    i = 1 if side in ("top", "bottom") else 0
    lo, hi = sorted((p0[i], p3[i]))
    if hi - lo < 2 * STUB or abs(p0[1 - i] - p3[1 - i]) < 1.0:
        return None
    taken = sorted((box[i], box[i + 2])
                   for box in obstacles.near(p0[0], p0[1], p3[0], p3[1], pad=0.0))
    best, at = (0.0, 0.0), lo
    for near, far in (*taken, (hi, hi)):
        best = max(best, (min(near, hi) - at, at))
        at = max(at, far)
    width, start = best
    if width < 2 * CLEARANCE:
        return None
    lane = round(start + width / 2.0, 1)
    if i:
        x = p3[0] + OUT[entry][0] * STUB     # beside it, when entered sideways
        route = [p0, (p0[0], lane), (x, lane)]
        route += [(x, p3[1]), p3] if x != p3[0] else [p3]
    else:
        route = [p0, (lane, p0[1]), (lane, p3[1]), p3]
    return None if runs_through(route, obstacles) else route


def _beside(run: Run, obstacles: ObstacleIndex) -> list[Point] | None:
    """A slanted link past other elements, drawn level beside them and
    slanted only in the last gap (or the first).

    Auto Layout keeps the row of such a link free. A straight line from end
    to end leaves that row and cuts through the group next to it. None when
    nothing lies between the two ends, or neither row is free."""
    p0, p3 = run.p0, run.p3
    if {run.exit_side, run.entry_side} == {"left", "right"}:
        i = 0
    elif {run.exit_side, run.entry_side} == {"top", "bottom"}:
        i = 1
    else:
        return None
    sign = OUT[run.exit_side][i]
    if (p3[i] - p0[i]) * sign <= 4 * STUB or abs(p3[1 - i] - p0[1 - i]) < 1.0:
        return None
    lo, hi = sorted((p0[i], p3[i]))
    between = [box for box in obstacles.near(*p0, *p3, pad=0.0)
               if box[i] > lo + 1 and box[i + 2] < hi - 1]
    if not between:
        return None
    near = min(box[i] for box in between) - CLEARANCE
    far = max(box[i + 2] for box in between) + CLEARANCE
    first, last = (near, far) if sign > 0 else (far, near)
    ways = [(last, p0), (first, p3)]
    if len(run.targets) > 1 and len(run.sources) <= 1:
        ways.reverse()
    for at, level in ways:
        if not lo + STUB <= at <= hi - STUB:
            continue
        bend = (at, level[1]) if i == 0 else (level[0], at)
        points = [p0, bend, p3]
        if not runs_through(points, obstacles):
            return points
    return None


def draw_link(mode: str, router: Router, run: Run, obstacles: ObstacleIndex,
              hint: tuple[str, float] | None,
              handover: list[Point] | None = None) -> list[Point] | None:
    """The points a link is drawn through, or None for a plain straight line
    between its ports.

    In every style a link goes round an element that is not one of its own:
    drawn through it, the element reads as part of the link's path. A
    straight or angled link that would is drawn with right angles instead.
    `handover` is the simple route of a link back to another band
    (`band_handover`); it is used when the router finds nothing better."""
    step = detour_side_step(len(run.targets), len(run.sources))

    def routed(lane: tuple[str, float] | None) -> list[Point] | None:
        return router.route(run.p0, run.exit_side, run.p3, run.entry_side,
                            obstacles, lane, step)

    if handover is not None:
        across = _between_bands(run.p0, run.exit_side, run.p3, run.entry_side,
                                obstacles)
        if across is not None or not runs_through(handover, obstacles):
            return across or handover
        return routed(None) or handover
    if mode == "orthogonal":
        return routed(hint)
    if run.stacked:
        return None
    points = _beside(run, obstacles) if run.laid_out else None
    if points is None and mode == "angled":
        points = angled(run.p0, run.exit_side, run.p3, run.entry_side)
    if runs_through(points or [run.p0, run.p3], obstacles):
        return routed(hint) or points
    return points


def bus_route(load: Rect, hub: Rect, last: Rect, flow: str,
              obstacles: ObstacleIndex) -> list[Point] | None:
    """The way from one load of a fault-isolation line to the node that all
    its loads feed: out of the load, up to the row of that node, and along it.

    The links share that row as a bus, whatever the link style: drawn
    slanted, each crossed the sections after its load. A load in an earlier
    band uses the same row of its own band, then a shared drop to the node.
    `last` is the line's last load. None when elements have been moved so
    that there is no such way."""
    def middle(r: Rect) -> Point:
        return (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
    at, to, end = middle(load), middle(hub), middle(last)
    if flow not in ("LR", "RL", "TB", "BT"):
        flow = ("LR" if abs(to[0] - at[0]) >= abs(to[1] - at[1]) else "TB")
    i = 0 if flow in ("LR", "RL") else 1
    sign = 1.0 if flow in ("LR", "TB") else -1.0
    out = load[i + 2] if sign > 0 else load[i]
    into = hub[i] if sign > 0 else hub[i + 2]
    turn, drop = out + sign * STUB, into - sign * STUB
    level = at[1 - i] + to[1 - i] - end[1 - i]
    if (drop - turn) * sign < 0 or abs(level - at[1 - i]) < 1.0:
        return None
    points = [(out, at[1 - i]), (turn, at[1 - i]), (turn, level)]
    if abs(level - to[1 - i]) >= 1.0:
        points += [(drop, level), (drop, to[1 - i])]
    points.append((into, to[1 - i]))
    if i:
        points = [(b, a) for a, b in points]
    return None if runs_through(points, obstacles) else points


def angled(p0: Point, exit_side: str, p3: Point, entry_side: str) -> list[Point] | None:
    """Port, short stub, straight run, short stub, port. None when the stubs
    would point back at each other (the target is behind the source), where
    a plain straight line reads better."""
    d0, d3 = OUT[exit_side], OUT[entry_side]
    s0 = (p0[0] + d0[0] * STUB, p0[1] + d0[1] * STUB)
    s3 = (p3[0] + d3[0] * STUB, p3[1] + d3[1] * STUB)
    pts = _tidy([p0, s0, s3, p3])
    return pts if pts is not None and len(pts) > 2 else None


def path_d(points: Sequence[Point]) -> str:
    """SVG path data for a polyline."""
    return "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in points)
