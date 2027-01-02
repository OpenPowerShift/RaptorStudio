"""Which column and which row each element of a diagram gets.

The layered part of Auto Layout, with no coordinates, no Qt and no model
access (`legacy_layout.layout_container_positions` turns the result into
positions). An element is any hashable, sortable key.

1. `connected_parts`: separate drawings are laid out separately.
2. `assign_layers`: the column each element is in, counted along the flow.
3. `assign_rows`: the row each element is on. A link that skips columns
   holds a *lane* (a place with no element) in each column it passes, so
   nothing is put in its way. Branches are ordered to avoid crossings,
   then rows are chosen so that chains are straight and branches sit
   evenly about the split and merge nodes they belong to.

Everything is a fixed number of passes over the graph: the same model gives
the same layout on any machine, however busy it is.
"""
from __future__ import annotations

import itertools
import math
from bisect import bisect_left, bisect_right, insort
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from typing import Any

Key = Any
Adjacency = Mapping[Key, Sequence[Key]]

#: Lanes a level may hold. A drawing with more is far past reading, and
#: its long links are left to the link router.
MAX_LANES = 20_000


def connected_parts(members: Sequence[Key], succ: Adjacency,
                    pred: Adjacency, entries: Iterable[Key]) -> list[list[Key]]:
    """The separate drawings in `members`, the one holding an entry first."""
    seen: set[Key] = set()
    parts: list[list[Key]] = []
    known = set(members)
    first = [e for e in entries if e in known]
    for root in (*first, *members):
        if root in seen:
            continue
        seen.add(root)
        part, stack = [], [root]
        while stack:
            k = stack.pop()
            part.append(k)
            for n in (*succ.get(k, ()), *pred.get(k, ())):
                if n not in seen:
                    seen.add(n)
                    stack.append(n)
        parts.append(sorted(part))
    return parts


def _forward_edges(members: Sequence[Key], succ: Adjacency, pred: Adjacency,
                   roots: Sequence[Key]) -> tuple[list[Key], dict[Key, list[Key]]]:
    """A topological order, and the successors without the links that close
    a loop."""
    forward: dict[Key, list[Key]] = {k: [] for k in members}
    state: dict[Key, int] = {}             # 1 = on the path, 2 = finished
    finished: list[Key] = []
    starts = [*roots, *(k for k in members if not pred.get(k)), *members]
    for root in starts:
        if root in state:
            continue
        state[root] = 1
        stack = [(root, iter(succ.get(root, ())))]
        while stack:
            k, following = stack[-1]
            for n in following:
                if state.get(n) == 1:
                    continue               # closes a loop
                forward[k].append(n)
                if n not in state:
                    state[n] = 1
                    stack.append((n, iter(succ.get(n, ()))))
                    break
            else:
                state[k] = 2
                finished.append(k)
                stack.pop()
    finished.reverse()
    return finished, forward


def assign_layers(members: Sequence[Key], succ: Adjacency, pred: Adjacency,
                  entries: Iterable[Key]) -> tuple[dict[Key, int], list[tuple[Key, Key]]]:
    """Each element's layer (0 = where the flow starts), and the links that
    run forward."""
    known = set(members)
    roots = sorted(e for e in set(entries) if e in known)
    order, forward = _forward_edges(members, succ, pred, roots)
    layer = dict.fromkeys(members, 0)
    reached = set(roots)
    for k in order:
        for n in forward[k]:
            layer[n] = max(layer[n], layer[k] + 1)
            if k in reached:
                reached.add(n)
    if reached:
        # Something that joins the flow part-way goes beside the place it
        # joins, not under the start.
        for k in reversed(order):
            if k not in reached and forward[k]:
                layer[k] = max(layer[k],
                               min(layer[n] for n in forward[k]) - 1)
    # Close up empty layers.
    used = {old: new for new, old in enumerate(sorted(set(layer.values())))}
    layer = {k: used[v] for k, v in layer.items()}
    return layer, [(k, n) for k in members for n in forward[k]]


class _Lane:
    """The place a link holds in a column it passes through."""
    __slots__ = ("layer", "target")

    def __init__(self, target: Key, layer: int) -> None:
        self.target, self.layer = target, layer


def _first_in_series(layer: Mapping[Key, int], edges: Sequence[tuple[Key, Key]],
                     ) -> dict[tuple[Key, Key], Key]:
    """For each link that skips columns, the first of the elements that lead
    to its source and have such a link to the same target."""
    number = {k: i for i, k in enumerate(sorted(layer, key=lambda k: (layer[k], k)))}
    reached_from = {k: 1 << i for k, i in number.items()}
    for a, b in sorted(edges, key=lambda e: number[e[0]]):
        reached_from[b] |= reached_from[a]
    skipping: dict[Key, list[Key]] = {}
    for a, b in edges:
        if layer[b] > layer[a] + 1:
            skipping.setdefault(b, []).append(a)
    out = {}
    for b, sources in skipping.items():
        firsts: list[Key] = []
        for a in sorted(sources, key=number.__getitem__):
            first = next((f for f in firsts if reached_from[a] >> number[f] & 1), None)
            if first is None:
                firsts.append(a)
            out[a, b] = a if first is None else first
    return out


def _with_lanes(layer: Mapping[Key, int], edges: Sequence[tuple[Key, Key]],
                ) -> tuple[list[list[Any]], dict[Any, list[Any]], dict[Any, list[Any]]]:
    """The elements and lanes of each layer, and their neighbours in the
    next and the previous layer. Links into one element from elements that
    follow one another (the towers along a feeder) share its lanes, as they
    share a line when they are drawn. Links from parallel branches do not:
    each runs beside its own branch, not through the group between them."""
    n_layers = max(layer.values()) + 1
    columns: list[list[Any]] = [[] for _ in range(n_layers)]
    for k in sorted(layer):
        columns[layer[k]].append(k)
    down: dict[Any, list[Any]] = {}
    up: dict[Any, list[Any]] = {}

    def join(a: Any, b: Any) -> None:
        if b not in down.setdefault(a, []):
            down[a].append(b)
            up.setdefault(b, []).append(a)

    lanes: dict[tuple[Key, Key, int], _Lane] = {}
    along = _first_in_series(layer, edges)
    hold = sum(layer[b] - layer[a] - 1 for a, b in edges) <= MAX_LANES
    for a, b in edges:
        here: Any = a
        if hold:
            for at in range(layer[a] + 1, layer[b]):
                name = (along[a, b], b, at)
                lane = lanes.get(name)
                if lane is None:
                    lane = lanes[name] = _Lane(b, at)
                    columns[at].append(lane)
                join(here, lane)
                here = lane
        elif layer[b] != layer[a] + 1:
            continue
        join(here, b)
    return columns, down, up


def _crossings(upper: Sequence[Any], lower: Sequence[Any],
               down: Mapping[Any, list[Any]]) -> int:
    at = {k: i for i, k in enumerate(lower)}
    seen: list[int] = []
    count = 0
    for k in upper:
        ends = sorted(at[n] for n in down.get(k, ()))
        for e in ends:
            count += len(seen) - bisect_right(seen, e)
        for e in ends:
            insort(seen, e)
    return count


def _first_order(columns: list[list[Any]], up: Mapping[Any, list[Any]]) -> None:
    """Order each layer by where its elements are fed from; elements fed
    from one place stay in their own (declaration) order, and a lane goes
    in the middle of them."""
    before: dict[Any, float] = {}
    for column in columns:
        groups: dict[float, list[Any]] = {}
        for k in column:
            sources = [before[p] for p in up.get(k, ()) if p in before]
            at = sum(sources) / len(sources) if sources else -1.0
            groups.setdefault(at, []).append(k)
        column.clear()
        for at in sorted(groups):
            real = [k for k in groups[at] if not isinstance(k, _Lane)]
            lanes = [k for k in groups[at] if isinstance(k, _Lane)]
            half = -(-len(real) // 2)
            column.extend((*real[:half], *lanes, *real[half:]))
        before = {k: float(i) for i, k in enumerate(column)}


def _reduce_crossings(columns: list[list[Any]], down: Mapping[Any, list[Any]],
                      up: Mapping[Any, list[Any]], passes: int = 8) -> None:
    """Barycentre sweeps, both ways; the order with the fewest crossings
    wins, and the earliest of those."""
    def total() -> int:
        return sum(_crossings(a, b, down)
                   for a, b in itertools.pairwise(columns))

    best = total()
    kept = [list(c) for c in columns]
    for turn in range(passes):
        if best == 0:
            break
        forward = turn % 2 == 0
        order = range(1, len(columns)) if forward else range(len(columns) - 2, -1, -1)
        for i in order:
            near = columns[i - 1] if forward else columns[i + 1]
            links = up if forward else down
            at = {k: j for j, k in enumerate(near)}
            here = {k: j for j, k in enumerate(columns[i])}

            def weight(k: Any, at=at, here=here, links=links) -> float:
                ends = [at[n] for n in links.get(k, ()) if n in at]
                return sum(ends) / len(ends) if ends else float(here[k])
            columns[i].sort(key=weight)
        now = total()
        if now < best:
            best, kept = now, [list(c) for c in columns]
    columns[:] = kept


def _apart(wanted: Sequence[float], weight: Sequence[float],
           gap: Sequence[float]) -> list[float]:
    """The places nearest to `wanted` (weighted least squares) that keep
    the order and at least `gap[i]` between i - 1 and i."""
    offset, run = [], 0.0
    for g in gap:
        run += g
        offset.append(run)
    blocks: list[list[float]] = []         # [value, weight, count]
    for w, m, o in zip(wanted, weight, offset, strict=True):
        blocks.append([w - o, m, 1])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            v, m2, n = blocks.pop()
            b = blocks[-1]
            b[0] = (b[0] * b[1] + v * m2) / (b[1] + m2)
            b[1] += m2
            b[2] += n
    out: list[float] = []
    for v, _m, n in blocks:
        out.extend([v] * int(n))
    return [v + o for v, o in zip(out, offset, strict=True)]


def _chains(columns: list[list[Any]], down: Mapping[Any, list[Any]],
            up: Mapping[Any, list[Any]]) -> list[list[Any]]:
    """Runs that must be drawn straight: elements one after another with
    nothing else joining or leaving, and the lanes of one link."""
    out: list[list[Any]] = []
    used: set[Any] = set()
    for column in columns:
        for k in column:
            if k in used:
                continue
            run = [k]
            while True:
                last = run[-1]
                nexts = down.get(last, [])
                follow = None
                if isinstance(last, _Lane):
                    follow = nexts[0] if isinstance(nexts[0], _Lane) else None
                elif len(nexts) == 1 and len(up[nexts[0]]) == 1:
                    follow = nexts[0]
                if follow is None or follow in used:
                    break
                used.add(follow)
                run.append(follow)
            if len(run) > 1:
                out.append(run)
    return out


def _least_gaps(groups: Sequence[Sequence[Sequence[Any]]],
                gaps: Sequence[Sequence[Sequence[float]]],
                head: Mapping[Any, Any]) -> dict[Any, dict[Any, float]]:
    """{a: {b: the least distance from a to the b after it}}, where `head`
    names the chain an element moves with."""
    after: dict[Any, dict[Any, float]] = {}
    for parts, part_gaps in zip(groups, gaps, strict=True):
        for part, gap in zip(parts, part_gaps, strict=True):
            for (a, b), g in zip(itertools.pairwise(part), gap[1:], strict=True):
                a, b = head.get(a, a), head.get(b, b)
                here = after.setdefault(a, {})
                here[b] = max(g, here.get(b, 0.0))
    return after


def _in_order(at: Iterable[Any], after: Mapping[Any, Mapping[Any, float]]) -> list[Any]:
    """`at` with every key before those it has a gap to; keys on a loop, and
    all that follow them, are left out."""
    waiting = dict.fromkeys(at, 0)
    for nexts in after.values():
        for n in nexts:
            waiting[n] += 1
    order = [k for k, n in waiting.items() if not n]
    for k in order:                        # grows as it goes
        for n in after.get(k, ()):
            waiting[n] -= 1
            if not waiting[n]:
                order.append(n)
    return order


def _hold_apart(groups: Sequence[Sequence[Sequence[Any]]],
                gaps: Sequence[Sequence[Sequence[float]]],
                chains: Sequence[Sequence[Any]], row: dict[Any, float]) -> None:
    """Give every pair of neighbours its gap with every chain still straight.

    Moving one element of a chain to make room put a bend in the chain, or
    the line of a link on the far side of the group beside it, so a chain
    moves as one. Chains that cross each other cannot all be straight; those
    are let go. Of the least moves down and the least moves up, the middle
    is taken: it keeps the gaps too."""
    whole = list(chains)
    while True:
        head = {k: chain[0] for chain in whole for k in chain}
        after = _least_gaps(groups, gaps, head)
        at = {head.get(k, k): r for k, r in row.items()}
        order = _in_order(at, after)
        if len(order) == len(at):
            break
        straight = set(order)
        kept = [chain for chain in whole if chain[0] in straight]
        whole = kept if len(kept) < len(whole) else []
    down, up = dict(at), dict(at)
    for k in order:
        for n, least in after.get(k, {}).items():
            down[n] = max(down[n], down[k] + least)
    for k in reversed(order):
        for n, least in after.get(k, {}).items():
            up[k] = min(up[k], up[n] - least)
    for k in row:
        h = head.get(k, k)
        row[k] = (down[h] + up[h]) / 2


def _knotted(upper: Sequence[Any], lower: Sequence[Any],
             down: Mapping[Any, list[Any]], up: Mapping[Any, list[Any]],
             row: Mapping[Any, float]) -> int:
    """How many elements of `upper` have links that right angles cannot keep
    apart from their neighbours' on these rows.

    An element's links bend on one line. When an element of `lower` on the
    same row is fed by others too, those must bend after it, or the two run
    along one another. Two elements that each have to come first (every
    element of one stage feeding every one of the next, row for row) cannot
    be drawn apart."""
    level = {row[k]: k for k in upper}
    first: dict[Any, set[Any]] = {}        # who has to bend before whom
    for b in lower:
        a = level.get(row[b])
        if a is None or not any(row[n] != row[a] for n in down.get(a, ())):
            continue
        for other in up.get(b, ()):
            if other is not a:
                first.setdefault(other, set()).add(a)
    left = set(first)
    while True:
        free = {k for k in left if not first[k] & left}
        if not free:
            return len(left)
        left -= free


def _step_apart(columns: Sequence[Sequence[Any]], down: Mapping[Any, list[Any]],
                up: Mapping[Any, list[Any]], row: dict[Any, float],
                step: float) -> None:
    """Move a layer, and all after it, `step` out of line with the one
    before where their links would otherwise run along one another."""
    shift, sign = 0.0, 1.0
    for i, column in enumerate(columns):
        for k in column:
            row[k] += shift
        if not i:
            continue
        now = _knotted(columns[i - 1], column, down, up, row)
        if not now:
            continue
        moved = {**{k: row[k] for k in columns[i - 1]},
                 **{k: row[k] + sign * step for k in column}}
        if _knotted(columns[i - 1], column, down, up, moved) < now:
            row.update((k, moved[k]) for k in column)
            shift, sign = shift + sign * step, -sign


def assign_rows(layer: Mapping[Key, int],  # noqa: C901
                edges: Sequence[tuple[Key, Key]], *,
                grid: float, row_step: float, lane_step: float, room: float,
                ) -> tuple[list[list[list[Key]]], dict[Key, float],
                           dict[tuple[Key, int], float]]:
    """The columns of every layer, every element's row, and the row of the
    lanes by (target, layer). Row 0 is the first element of the first
    layer; rows grow in reading order and are multiples of `grid`.

    Neighbours in a layer are `row_step` apart, or `lane_step` when one of
    them is a lane. A layer too long for `room` is folded into two columns
    `lane_step` out of line with each other; one too long even for that
    starts again from the same rows in two more."""
    columns, down, up = _with_lanes(layer, edges)
    _first_order(columns, up)
    _reduce_crossings(columns, down, up)
    chains = _chains(columns, down, up)

    groups: list[list[list[Any]]] = []
    gaps: list[list[list[float]]] = []
    side_by_side: list[list[list[Key]]] = []
    for column in columns:
        folded = len(column) > int((room + 1e-9) // row_step) + 1
        size = int((room + 1e-9) // lane_step) + 1 if folded else len(column)
        runs = [column[j:j + size] for j in range(0, len(column), size)]
        groups.append(runs)
        gaps.append([[0.0, *(lane_step if folded or isinstance(a, _Lane)
                             or isinstance(b, _Lane) else row_step
                             for a, b in itertools.pairwise(run))]
                     for run in runs])
        real = [[k for k in run if not isinstance(k, _Lane)] for run in runs]
        side_by_side.append([c for run in real
                             for c in ((run[0::2], run[1::2]) if folded else (run,))
                             if c])

    row: dict[Any, float] = {}

    def pull(a: Any, b: Any) -> float:
        # The element before a link that skips columns stays in line with
        # its neighbours; it is the lane that steps aside.
        return 0.1 if isinstance(a, _Lane) != isinstance(b, _Lane) else 1.0

    def settle(i: int, links: Sequence[Mapping[Any, list[Any]]]) -> None:
        for part, gap in zip(groups[i], gaps[i], strict=True):
            wanted, weight = [], []
            for k in part:
                ends = [(row[n], pull(k, n)) for table in links
                        for n in table.get(k, ()) if n in row]
                if ends:
                    total = sum(w for _r, w in ends)
                    wanted.append(sum(r * w for r, w in ends) / total)
                    weight.append(total)
                else:
                    wanted.append(row.get(k, 0.0))
                    weight.append(0.01)
            for k, r in zip(part, _apart(wanted, weight, gap), strict=True):
                row[k] = r

    for i in range(len(columns)):
        settle(i, (up,))
    count = sum(len(c) for c in columns)
    for turn in range(max(6, min(60, 120_000 // max(count, 1)))):
        order = range(len(columns)) if turn % 2 else range(len(columns) - 1, -1, -1)
        for i in order:
            settle(i, (up, down))
        for chain in chains:
            mean = sum(row[k] for k in chain) / len(chain)
            for k in chain:
                row[k] = mean

    # Onto the grid, relative to where the flow starts. Every gap is a whole
    # number of grid steps, so rounding cannot close one.
    _hold_apart(groups, gaps, chains, row)
    zero = row[columns[0][0]]
    for k in row:
        row[k] = math.floor((row[k] - zero) / grid + 0.5 - 1e-3) * grid
    _step_apart(columns, down, up, row, lane_step)
    lanes = {(k.target, k.layer): r for k, r in row.items() if isinstance(k, _Lane)}
    return (side_by_side, {k: r for k, r in row.items() if not isinstance(k, _Lane)}, lanes)


def tapped_line(part: Sequence[Key], succ: Mapping[Key, Sequence[Key]],
                pred: Mapping[Key, Sequence[Key]],
                entries: Sequence[Key],
                hubs: Collection[int]) -> tuple[list[Key], Key, list[Key]] | None:
    """`(line, hub, rest)` when `part` is one line of elements, two or more
    of which also feed the same node, one of `hubs` (a line with a load after
    each section), followed by nothing but a plain series; else None.

    The general layout gives each of those links a lane, so the line bent
    round them and long ones could only be broken where the canvas ended."""
    first = [k for k in part if not pred.get(k)] or [k for k in entries if k in part]
    found = [k for k in part if str(k[0]).lower() == "node" and k[1] in hubs]
    if len(first) != 1 or len(found) != 1 or len(pred.get(found[0], ())) < 2:
        return None
    hub, at = found[0], first[0]
    line: list[Key] = []
    while True:
        line.append(at)
        onward = [k for k in succ.get(at, ()) if k != hub]
        if not onward:
            break
        if len(onward) > 1 or onward[0] in line:
            return None
        at = onward[0]
    at = hub
    rest: list[Key] = []
    while succ.get(at):
        if len(succ[at]) > 1 or succ[at][0] in (hub, *line, *rest):
            return None
        at = succ[at][0]
        rest.append(at)
    if (hub in line or line[-1] not in pred[hub] or set(pred[hub]) - set(line)
            or len(line) + len(rest) + 1 != len(part)):
        return None
    return line, hub, rest


def single_link_cuts(layer: Mapping[Key, int],
                     edges: Sequence[tuple[Key, Key]]) -> set[int]:
    """The layers that only one link leads into, however far back it
    starts. A long flow can be broken before such a layer without parting
    a parallel group from its merge node."""
    n = max(layer.values()) + 1
    change = [0] * (n + 1)
    for a, b in edges:
        change[layer[a] + 1] += 1
        change[layer[b] + 1] -= 1
    out, crossing = set(), 0
    for i in range(n):
        crossing += change[i]
        if i and crossing == 1:
            out.add(i)
    return out


def even_breaks(count: int, cuts: set[int], most: int,
                fits: Callable[[int, int], bool]) -> list[int]:
    """Breaks that leave rows of much the same length, each of about `most`
    layers or fewer and no wider than the canvas where that can be done."""
    ordered = sorted(c for c in cuts if 0 < c < count)
    breaks: list[int] = []
    for rows in range(math.ceil(count / max(1, most)), len(ordered) + 2):
        breaks = sorted({min(ordered, key=lambda c: abs(c - count * r / rows))
                         for r in range(1, rows)}) if ordered else []
        ends = [0, *breaks, count]
        if all(fits(a, b - 1) for a, b in itertools.pairwise(ends)):
            break
    return breaks


def bands(count: int, cuts: set[int], fits: Callable[[int, int], bool],
          wanted: Callable[[int, int], bool], *, tail: int = 0,
          even: bool = False) -> list[int]:
    """Where to break `count` layers into rows: the first layer of each
    row after the first.

    `wanted(first, last)` says the layers first..last are more than a full
    row, `fits(first, last)` that they fit the canvas. A row is broken at a
    layer in `cuts`; anywhere else only when the canvas leaves no choice.
    A break that would leave `tail` layers or fewer is not made for looks,
    nor, with `even`, one that leaves less than half a row behind it."""
    ordered = sorted(cuts)
    breaks: list[int] = []
    first = 0
    for i in range(1, count):
        while first < i:
            forced = not fits(first, i)
            if not forced and not wanted(first, i):
                break
            j = bisect_left(ordered, first + 1)
            usable = ordered[j:bisect_right(ordered, i)]
            clean = usable[-1] if usable else None
            if clean is None and not forced:
                break
            at = clean if clean is not None else i
            if not forced and (count - at <= tail
                               or (even and 2 * (at - first) < i - first)):
                break
            breaks.append(at)
            first = at
    return breaks
