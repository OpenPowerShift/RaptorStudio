"""Band hand-overs: the one rule the GUI and SVG Auto Layout share.

When Auto Layout wraps a level into bands, the link from a band's last
element to the next band's first element is a *hand-over*: it runs against
the flow, so it leaves and enters by the sides facing the gap between the
bands. The routing is computed geometrically from the element positions
(exit/entry ports plus short stubs outside those sides), never stored as
user routing points in the file.

This module decides which links are hand-overs, which sides they use and
where the route goes. It has no Qt and no model access, so the GUI canvas
(`_LinkItem`), the SVG renderer and the layout engine all share it.

A *box* is ``(cx, cy, half_w, half_h)`` in scene pixels.
"""
from __future__ import annotations

from collections.abc import Iterable

Point = tuple[float, float]
Box = tuple[float, float, float, float]

#: Distance beyond a side at which the pinning point sits, in scene pixels.
STUB = 14.0

#: How far beyond a side a routing point may sit and still count as pinning
#: that side (used by the GUI when it draws a link).
BESIDE_REACH = 30.0

#: Outward unit vector of each side.
SIDE_VECTOR: dict[str, Point] = {
    "bottom": (0.0, 1.0), "top": (0.0, -1.0),
    "right": (1.0, 0.0), "left": (-1.0, 0.0)}


def infer_flow(links: Iterable[tuple[Box, Box]]) -> str:
    """The page flow of a level that has none stored: "LR" or "RL" when
    nearly every link runs that way between separate columns, else "auto".

    A bundled example or a file from Raptor 7 is drawn left to right without
    saying so. Judged link by link, a steep one of a wide fan then met its
    block on the top edge, and a link that returns to another row turned the
    ports of the element before it round. `links` holds the boxes of each
    link's two ends. A small or mixed drawing is left to that judgement."""
    total = right = left = 0
    for (ax, _ay, aw, _ah), (bx, _by, bw, _bh) in links:
        total += 1
        right += bx - bw > ax + aw
        left += bx + bw < ax - aw
    if total < 4:
        return "auto"
    if right >= 0.8 * total:
        return "LR"
    return "RL" if left >= 0.8 * total else "auto"


def handover_sides(source: Point, target: Point, direction: str, *,
                   named_above: bool = False) -> tuple[str, str] | None:
    """The (exit, entry) sides for a hand-over from `source` to `target`
    (their centres), or None when the link is not a hand-over.

    A hand-over runs against the flow: the target is upstream of the
    source. It leaves and enters by the sides that face the gap between the
    bands: bottom to top (or top to bottom) in a horizontal flow, right to
    left (or left to right) in a vertical one. From those sides a straight
    line stays clear of both bands' blocks.

    A target whose name is written above it (`named_above`: a node) is
    entered by its upstream side instead of the top, clear of the name."""
    sx, sy = source
    tx, ty = target
    if direction in ("LR", "RL"):
        behind = tx < sx - 1.0 if direction == "LR" else tx > sx + 1.0
        # A hand-over returns to another band, so the target is behind the
        # flow and on a different cross-axis row. A same-row backwards
        # link (such as the links inside a right-to-left snaking band) or
        # a plain vertical link uses the ordinary link rules.
        if behind and abs(ty - sy) > 1.0:
            if ty < sy:
                return "top", "bottom"
            if named_above:
                return "bottom", "left" if direction == "LR" else "right"
            return "bottom", "top"
    elif direction in ("TB", "BT"):
        behind = ty < sy - 1.0 if direction == "TB" else ty > sy + 1.0
        if behind and abs(tx - sx) > 1.0:
            return ("right", "left") if tx >= sx else ("left", "right")
    return None


def side_port(box: Box, side: str) -> Point:
    """The middle of `side` on the box outline."""
    cx, cy, hw, hh = box
    dx, dy = SIDE_VECTOR[side]
    return cx + dx * hw, cy + dy * hh


def handover_points(source: Box, target: Box, direction: str,
                    stub: float = STUB, *,
                    named_above: bool = False) -> list[Point] | None:
    """The two stub points for a link from `source` to `target`, in path
    order (near the source first), or None when it is no hand-over."""
    sides = handover_sides((source[0], source[1]), (target[0], target[1]),
                           direction, named_above=named_above)
    if sides is None:
        return None
    out: list[Point] = []
    for box, side in ((source, sides[0]), (target, sides[1])):
        px, py = side_port(box, side)
        dx, dy = SIDE_VECTOR[side]
        out.append((round(px + dx * stub, 2), round(py + dy * stub, 2)))
    return out


def handover_polyline(source: Box, target: Box, direction: str,
                      stub: float = STUB, *,
                      named_above: bool = False) -> list[Point] | None:
    """The full orthogonal route for a band hand-over, from the exit port
    through the two side stubs to the entry port; None when not a hand-over.

    Computed on demand from the element boxes; it never creates or reads
    routing points, so a point the user deleted cannot come back."""
    sides = handover_sides((source[0], source[1]), (target[0], target[1]),
                           direction, named_above=named_above)
    points = handover_points(source, target, direction, stub,
                             named_above=named_above)
    if sides is None or points is None:
        return None
    p0 = side_port(source, sides[0])
    p3 = side_port(target, sides[1])
    first, second = points
    route: list[Point] = [p0, first]
    if (abs(second[0] - first[0]) > 0.5
            and abs(second[1] - first[1]) > 0.5):
        # Turn off the first stub when the target is entered from the side.
        route.append((second[0], first[1]) if sides[0] in ("top", "bottom")
                     and sides[1] in ("left", "right") else (first[0], second[1]))
    route.extend((second, p3))
    return route


def names_beside(direction: str) -> bool:
    """In a vertical page flow the links run through the place above a node,
    so its name goes to the right of it."""
    return direction in ("TB", "BT")


def side_beside(box: Box, point: Point, reach: float = BESIDE_REACH) -> str | None:
    """The side of `box` that `point` sits directly outside, else None.

    "Directly outside" is within the box's extent across that side and
    within `reach` of it, so a point a little way off an element's edge
    pins the link to that edge."""
    cx, cy, hw, hh = box
    dx, dy = point[0] - cx, point[1] - cy
    if abs(dx) <= hw and hh < dy <= hh + reach:
        return "bottom"
    if abs(dx) <= hw and -hh - reach <= dy < -hh:
        return "top"
    if abs(dy) <= hh and hw < dx <= hw + reach:
        return "right"
    if abs(dy) <= hh and -hw - reach <= dx < -hw:
        return "left"
    return None
