"""What a reader sees in a drawing, as counts, and drawings to try.

`measure` counts the faults of a level as it is drawn on the canvas. It reads
the finished link paths and element boxes, not the layout's own data, so it
does not share a mistake with the code it checks. `MODELS` are the distinct
models of the repository and `generated` makes larger, more tangled ones.
Used by `test_auto_layout_drawings.py`, `test_auto_layout_corpus.py` and
`tools/auto_layout_quality.py`.
"""
from __future__ import annotations

import hashlib
import itertools
import random
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
QUALITY = ROOT / "tests" / "data" / "auto_layout_quality.json"
DIRECTIONS = ("LR", "RL", "TB", "BT")

Point = tuple[float, float]
Box = tuple[float, float, float, float]
Segment = tuple[Point, Point]


def segments(link) -> list[Segment]:
    path = link.path()
    points = [(path.elementAt(i).x, path.elementAt(i).y)
              for i in range(path.elementCount())]
    return [(a, b) for a, b in itertools.pairwise(points)
            if abs(a[0] - b[0]) + abs(a[1] - b[1]) > 0.5]


def shared_length(first: Segment, second: Segment) -> float:
    """How far two segments run along one another."""
    (a, b), (c, d) = first, second
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = (dx * dx + dy * dy) ** 0.5
    dx, dy = dx / length, dy / length
    if any(abs((q[0] - a[0]) * dy - (q[1] - a[1]) * dx) > 1.5 for q in (c, d)):
        return 0.0
    lo, hi = sorted((q[0] - a[0]) * dx + (q[1] - a[1]) * dy for q in (c, d))
    return max(0.0, min(length, hi) - max(0.0, lo))


def cuts(segment: Segment, box: Box, inset: float = 3.0) -> bool:
    """Does the segment pass through the box, more than `inset` deep?"""
    (ax, ay), (bx, by) = segment
    start, end = 0.0, 1.0
    for a, d, lo, hi in ((ax, bx - ax, box[0] + inset, box[2] - inset),
                         (ay, by - ay, box[1] + inset, box[3] - inset)):
        if lo >= hi:
            return False
        if d == 0:
            if not lo < a < hi:
                return False
            continue
        t = sorted(((lo - a) / d, (hi - a) / d))
        start, end = max(start, t[0]), min(end, t[1])
    return end - start > 1e-6


def crosses(first: Segment, second: Segment) -> bool:
    (a, b), (c, d) = first, second

    def side(p: Point, q: Point, r: Point) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return (side(a, b, c) * side(a, b, d) < -1
            and side(c, d, a) * side(c, d, b) < -1)


def parallel_groups(count: int, links: list[tuple[int, int]],
                    ) -> list[tuple[int, int, set[int]]]:
    """(split, merge, members) of every parallel group: what lies between an
    element with several links out and the first one all of them lead to."""
    after: dict[int, set[int]] = {i: set() for i in range(count)}
    before: dict[int, set[int]] = {i: set() for i in range(count)}
    for a, b in links:
        after[a].add(b)
        before[b].add(a)
    # always[i]: the elements every way on from i passes, as a bit set.
    all_bits = (1 << count) - 1
    always = [all_bits] * count
    changed = True
    while changed:
        changed = False
        for i in range(count):
            bits = all_bits if after[i] else 0
            for n in after[i]:
                bits &= always[n]
            bits |= 1 << i
            if bits != always[i]:
                always[i], changed = bits, True
    out = []
    for split in range(count):
        if len(after[split]) < 2:
            continue
        common = always[split] & ~(1 << split)
        merge = next((i for i in range(count)
                      if common >> i & 1 and always[i] == common), None)
        if merge is None:
            continue
        members: set[int] = set()
        todo = [n for n in after[split] if n != merge]
        while todo:
            k = todo.pop()
            if k not in members and k != split:
                members.add(k)
                todo += [n for n in after[k] if n != merge]
        if len(members) > 1 and all(before[k] <= members | {split} for k in members):
            out.append((split, merge, members))
    return out


def measure(view) -> Counter:
    """The faults of the level on `view`:

    * `through`: a link through an element that is not one of its ends;
    * `shared`: two unrelated links running along one line;
    * `overlap`: two elements on top of each other;
    * `group`: a link through a parallel group it has no part in;
    * `cross`: two unrelated links that cross."""
    from raptor.gui.ui.diagram_link_items import _element_box
    items = [*view._block_items.values(), *view._node_items.values(),
             *view._event_items.values(), *view._hier_items.values()]
    boxes = [_element_box(i) for i in items]
    at = {id(item): i for i, item in enumerate(items)}
    drawn = [(at[id(link._from)], at[id(link._to)], segments(link))
             for link in view._links]
    out: Counter = Counter()
    for a, b, line in drawn:
        out["through"] += sum(any(cuts(s, box) for s in line)
                              for i, box in enumerate(boxes) if i not in (a, b))
    for (a, b, ours), (c, d, theirs) in itertools.combinations(drawn, 2):
        if a != c and b != d:
            pairs = list(itertools.product(ours, theirs))
            out["shared"] += sum(shared_length(s, t) for s, t in pairs) > 6.0
            out["cross"] += sum(crosses(s, t) for s, t in pairs)
    for p, q in itertools.combinations(boxes, 2):
        out["overlap"] += (p[0] < q[2] - 1 and q[0] < p[2] - 1
                           and p[1] < q[3] - 1 and q[1] < p[3] - 1)
    for split, merge, members in parallel_groups(len(items), [d[:2] for d in drawn]):
        inside = [boxes[i] for i in members]
        whole = (min(b[0] for b in inside), min(b[1] for b in inside),
                 max(b[2] for b in inside), max(b[3] for b in inside))
        out["group"] += sum(
            a not in members and b not in members and (a, b) != (split, merge)
            and any(cuts(s, whole, 5.0) for s in line) for a, b, line in drawn)
    return +out


def models() -> list[str]:
    """Every model file of the repository, each content once."""
    seen: set[bytes] = set()
    out = []
    for folder in ("new_docs/models", "tests/data/models", "tests/fixtures",
                   "tests/golden", "tests/ladder"):
        for path in sorted((ROOT / folder).rglob("*.rbd*")):
            if path.suffix not in (".rbd", ".rbds"):
                continue
            content = hashlib.sha256(path.read_bytes()).digest()
            if content not in seen:
                seen.add(content)
                out.append(path.relative_to(ROOT).as_posix())
    return out


class _Maker:
    """Builds the links of a made-up diagram, the same for the same seed."""

    def __init__(self, seed: int) -> None:
        self.random = random.Random(seed)
        self.blocks: list[str] = []
        self.nodes: list[str] = []
        self.links: list[tuple[str, str]] = []

    def block(self) -> str:
        self.blocks.append(f"Block_{len(self.blocks) + 1}")
        return self.blocks[-1]

    def node(self) -> str:
        self.nodes.append(f"n{len(self.nodes) + 1}")
        return self.nodes[-1]

    def link(self, a: str, b: str) -> None:
        if a != b and (a, b) not in self.links:
            self.links.append((a, b))

    def series_parallel(self, size: int, depth: int = 0) -> tuple[str, str]:
        """`size` blocks in nested series and parallel groups."""
        if size <= 1:
            only = self.block()
            return only, only
        parts = [1] * min(size, self.random.randint(2, 6 if depth % 2 else 5))
        for _ in range(size - len(parts)):
            parts[self.random.randrange(len(parts))] += 1
        if depth % 2:
            split, merge = self.node(), self.node()
            for part in parts:
                first, last = self.series_parallel(part, depth + 1)
                self.link(split, first)
                self.link(last, merge)
            return split, merge
        ends = [self.series_parallel(part, depth + 1) for part in parts]
        for (_first, last), (first, _last) in itertools.pairwise(ends):
            self.link(last, first)
        return ends[0][0], ends[-1][1]

    def bypasses(self, count: int) -> None:
        """Links from elements to others further along the flow."""
        after: dict[str, list[str]] = {}
        for a, b in self.links:
            after.setdefault(a, []).append(b)
        for _ in range(count):
            start = self.random.choice([*self.blocks, *self.nodes])
            seen: set[str] = set()
            todo = [start]
            while todo:
                for n in after.get(todo.pop(), ()):
                    if n not in seen:
                        seen.add(n)
                        todo.append(n)
            if seen:
                self.link(start, self.random.choice(sorted(seen)))

    def stages(self, count: int, wide: int, feeds: int | None) -> tuple[str, str]:
        """Stages of `wide` blocks, each feeding up to `feeds` of the next,
        or all of them."""
        split, merge = self.node(), self.node()
        before = [split]
        for stage in range(count):
            here = [self.block() for _ in range(wide)]
            for a in before:
                some = (here if feeds is None or not stage
                        else self.random.sample(here, self.random.randint(1, feeds)))
                for b in some:
                    self.link(a, b)
            for i, b in enumerate(here):
                if not any(end == b for _a, end in self.links):
                    self.link(before[i % len(before)], b)
            before = here
        for a in before:
            self.link(a, merge)
        return split, merge


#: Larger and more tangled than any model in the repository.
GENERATED = ("SeriesParallel25", "SeriesParallel60", "SeriesParallel90",
             "SeriesParallel150", "Bypass30", "Bypass60", "Bypass120",
             "Network4x4", "Network6x5", "Network8x6", "CrossStrap6x3")


def generated(name: str):
    """The made-up model `name` (one of `GENERATED`)."""
    from raptor.api.build import build_from_spec
    size = int("".join(ch for ch in name if ch.isdigit())[:3])
    make = _Maker(size)
    if name.startswith("Network"):
        columns, _x, wide = name.removeprefix("Network").partition("x")
        first, last = make.stages(int(columns), int(wide), 3)
    elif name.startswith("CrossStrap"):
        first, last = make.stages(6, 3, None)
    else:
        first, last = make.series_parallel(size)
        if name.startswith("Bypass"):
            make.bypasses(size // 10)
    make.link("Start", first)
    make.link(last, "End")
    return build_from_spec({
        "name": name,
        "blocks": [{"name": b} for b in make.blocks],
        "nodes": [{"name": "Start", "type": "start"}, {"name": "End", "type": "end"},
                  *({"name": n, "type": 2} for n in make.nodes)],
        "links": [{"from": a, "to": b} for a, b in make.links],
        "system": {"term_condition": 100, "num_runs": 1},
    }, auto_layout=False)


def drawings(name: str, directions=DIRECTIONS):
    """Lay out every level of a model each way and draw it in each style:
    yields (key, counts)."""
    from raptor.core.fileio.model_file import load_model_file
    from raptor.core.routing import ROUTING_MODES
    from raptor.gui.ui import diagram_link_items
    from raptor.gui.ui.diagram import DiagramView
    from raptor.gui.ui.diagram_items import set_flow_direction, set_link_routing
    view = DiagramView()
    view.set_lod_enabled(False)
    router = diagram_link_items._ROUTER
    budget = router.per_route_s, router.total_s
    # The clock must not decide what a slow machine is shown here.
    router.per_route_s, router.total_s = 60.0, 600.0
    try:
        view.load_rbd(generated(name) if name in GENERATED
                      else load_model_file(ROOT / name))
        for level in (0, *sorted(view.hiers)):
            if level:
                view.enter_level(level)
            if len(view._links) < 2:
                continue
            for direction in directions:
                view._scene.clearSelection()
                view.auto_layout(direction=direction)
                for style in ROUTING_MODES:
                    set_link_routing(style)
                    view.reroute_links()
                    yield f"{name}:{level}:{direction}:{style}", measure(view)
    finally:
        router.per_route_s, router.total_s = budget
        set_link_routing("straight")
        set_flow_direction("auto")
        view.deleteLater()
