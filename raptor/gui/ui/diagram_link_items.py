"""Link and route-grip items of the diagram canvas, with the flow-direction and routing settings they read."""
from __future__ import annotations

import contextlib
import weakref
from itertools import pairwise

from raptor.gui.ui.diagram_item_core import (
    _BlockItem, _NodeItem, _draw_cut_x, _snap_of, _snapped_x, _snapped_y,
)
from raptor.gui.ui.diagram_element_items import _EventItem, _HierItem
from collections.abc import Mapping
from typing import Any
from shiboken6 import isValid
from PySide6.QtCore import (
    Qt, QRectF, QPointF, QLineF,
)
from PySide6.QtGui import (
    QPen, QBrush, QColor, QPainter, QPolygonF,
)
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsEllipseItem, QGraphicsPathItem,
)
from PySide6.QtGui import QPainterPath
from raptor.core.fileio.band_handover import (
    handover_polyline, handover_sides, infer_flow, names_beside, side_beside,
)
from raptor.core.routing import (
    ROUTING_MODES, ObstacleIndex, Router, Run, bus_route, draw_link, fan_hint, overlap,
    runs_through, share_gaps,
)
from raptor.gui.resources.icons import arrow_head_len, arrow_head_points
from raptor.gui.resources.design_tokens import (
    APPENDIX_D_STATE_COLOURS, COLOUR,
)
from raptor.gui.ui.diagram_common import (  # noqa: I001
    BLOCK_H, BLOCK_W,
)


#: Preferred page-flow direction for port selection. Auto Layout sets it
#: from its chosen direction; LR is the historical default.
_FLOW = {"direction": "auto", "inferred": "auto"}


#: Paint order for a live (FEV / run / step) link, by state colour.
#: Orthogonal fans share one lane and one final segment at a node's port
#: (`routing.fan_hint`), and Qt draws equal-Z items in insertion order --
#: so a later Up link used to paint over the red segment of an earlier
#: Down link. The worst state is the one the user must see. The mapped
#: (non-Up) values sit just above the hierarchy-oval layer (-1) and below
#: the block, node and event layer (0), so a link still cannot cover
#: those elements; only which *link* wins an overlap changes. Up stays at
#: the resting -1, and selection still raises a link to 5.
_LIVE_LINK_Z = {
    QColor(APPENDIX_D_STATE_COLOURS[name]).name(): z
    for name, z in (
        ("repairing", -0.90),       # Down / Done
        ("maintenance", -0.92),     # PM
        ("idle", -0.94),            # Idle
        ("warm_standby", -0.96),    # Standby
        ("cold_standby", -0.96),
    )
}


FLOW_DIRECTIONS = ("auto", "LR", "RL", "TB", "BT")


def set_flow_direction(direction: str) -> None:
    """Set the page-flow axis used by link port selection.

    "auto" keeps the historical neighbour inference, which is what a
    hand-drawn diagram needs. Auto Layout sets an explicit LR/RL/TB/BT."""
    if direction not in FLOW_DIRECTIONS:
        raise ValueError(f"unknown flow direction {direction!r}")
    if _FLOW["direction"] != direction or _FLOW["inferred"] != "auto":
        _FLOW.update(direction=direction, inferred="auto")
        _LINK_GEN[0] += 1


def flow_direction() -> str:
    """The level's own setting: "auto" unless Auto Layout chose an axis."""
    return _FLOW["direction"]


def page_flow() -> str:
    """The axis links are drawn by: the setting, or for "auto" the one the
    drawing plainly follows (`infer_page_flow`)."""
    direction = _FLOW["direction"]
    return _FLOW["inferred"] if direction == "auto" else direction


def infer_page_flow(links) -> None:
    """Read the page flow off a level's links when it has none stored."""
    inferred = ("auto" if _FLOW["direction"] != "auto" else infer_flow(
        (_LinkItem._box(link._from), _LinkItem._box(link._to))
        for link in links))
    if _FLOW["inferred"] != inferred:
        _FLOW["inferred"] = inferred
        _LINK_GEN[0] += 1


#: Bumped whenever a link item is created or enters/leaves a scene, so the
#: per-scene link index below knows when it is stale.
_LINK_GEN = [0]


def place_node_names(nodes, elements) -> None:
    """Keep node names off the links of a vertical page flow: beside the
    node where there is room before the next element, else over its corner."""
    if not names_beside(page_flow()):
        for node in nodes:
            node.set_name_beside("")
        return
    index = ObstacleIndex([_element_box(it) for it in elements])
    for node in nodes:
        _left, top, right, bottom = _element_box(node)
        room = index.near(right + 1, top, right + 1 + node.name_width(), bottom,
                          pad=0.0)
        node.set_name_beside("corner" if room else "right")


def _links_at(item) -> tuple[list, list]:
    """(incoming, outgoing) link items of `item`.

    Routing needs an element's links constantly (its entry and exit sides
    depend on where its neighbours are). It used to find them by walking
    EVERY item in the scene and testing `isinstance` -- per element, per
    link, on every drag step -- which made moving a block on a 150-block
    model take a second. The index is built once per scene and reused until
    a link is added or removed."""
    scene = item.scene()
    if scene is None:
        return [], []
    idx = getattr(scene, "_link_index", None)
    if idx is None or idx[0] != _LINK_GEN[0]:
        table: dict[int, tuple[list, list]] = {}
        for it in scene.items():
            if isinstance(it, _LinkItem):
                table.setdefault(id(it._to), ([], []))[0].append(it)
                table.setdefault(id(it._from), ([], []))[1].append(it)
        idx = (_LINK_GEN[0], table)
        scene._link_index = idx  # type: ignore[attr-defined]
    pair = idx[1].get(id(item))
    if pair is None or not isValid(item):
        return [], []
    # A level change deletes items without necessarily telling the index;
    # never hand back a link (or an end of one) that Qt has already deleted.
    return ([link for link in pair[0] if isValid(link) and isValid(link._from)],
            [link for link in pair[1] if isValid(link) and isValid(link._to)])


#: How links are drawn: one of `raptor.core.routing.ROUTING_MODES`.
_ROUTING = {"mode": "straight"}


_ROUTER = Router()


def set_link_routing(mode: str) -> None:
    """Choose how every link on the canvas is drawn. The caller re-routes
    the links it has (`DiagramView.reroute_links`)."""
    _ROUTING["mode"] = mode if mode in ROUTING_MODES else "straight"


def link_routing() -> str:
    return _ROUTING["mode"]


#: The scene `_FLOW` and `_ROUTING` now describe (a weak reference).
_DRAWN: list = [None]


def draw_for(scene) -> None:
    """Make `_FLOW` and `_ROUTING` those of `scene`.

    Every window is in one process, and each open model has its own page
    flow and link style. The scene drawn before keeps its settings until it
    is drawn again. A scene seen for the first time starts from the current
    ones. Call this before reading or setting either for a canvas."""
    before = _DRAWN[0]() if _DRAWN[0] is not None else None
    if scene is None or scene is before:
        return
    if before is not None:
        before._link_drawing = (dict(_FLOW), dict(_ROUTING))
    kept = getattr(scene, "_link_drawing", None)
    if kept is not None:
        _FLOW.update(kept[0])
        _ROUTING.update(kept[1])
    _DRAWN[0] = weakref.ref(scene)


def _element_box(item) -> tuple[float, float, float, float]:
    """The item's outline box in scene coordinates."""
    c = _LinkItem._true_centre(item)
    hw, hh = _LinkItem._half_extents(item)
    return (c.x() - hw, c.y() - hh, c.x() + hw, c.y() + hh)



class _Batch:
    """What a burst of re-routing shares: one snapshot of every element box
    and the bend lane of every link, each made when first asked for. Without
    it each link in the batch built the same O(elements) obstacle list, so
    re-routing a 3,000-link drawing was quadratic. A batch never moves an
    element, so the snapshot holds."""

    def __init__(self, scene, lanes_of=None, live=False):
        self.scene = scene
        #: One step of a drag.
        self._live = live
        #: The links to work lanes out for: None for every one.
        self._lanes_of = lanes_of
        self._index: ObstacleIndex | None = None
        self._lanes: dict | None = None

    def index(self) -> ObstacleIndex:
        if self._index is None:
            self._index = ObstacleIndex(
                [_element_box(it) for it in self.scene.items()
                 if isinstance(it, (_BlockItem, _NodeItem, _EventItem, _HierItem))
                 and isValid(it) and not (self._live and self._loose(it))])
        return self._index

    @staticmethod
    def _loose(item) -> bool:
        """Is this an element with no links, being dragged? A link stays
        where it is for one, or it could never be dropped on the link."""
        return item.isSelected() and not any(_links_at(item))

    def lanes(self) -> dict:
        """{id(link): the lane it bends on} for right-angle links."""
        if self._lanes is None:
            links = ([] if _ROUTING["mode"] != "orthogonal"
                     else _all_links(self.scene) if self._lanes_of is None
                     else self._lanes_of)
            fans: dict = {}
            self._lanes = share_gaps(
                link._run(fans) for link in links
                if isValid(link) and link._from is not link._to
                and not link._pinned())
        return self._lanes


#: The batches in force, innermost last.
_ROUTE_BATCH: list[_Batch] = []

#: Above this many links a moved element has only the fans near it worked
#: out again, and those on its release, not at each step of a drag.
ALL_LANES_MAX_LINKS = 600


@contextlib.contextmanager
def routing_batch(scene, *, lanes_of=None, live: bool = False):
    """Route a burst of links against one obstacle snapshot. `lanes_of`
    limits which links have their fans' lanes worked out. The steps of a
    drag (`live`) share one time budget; any other burst has its own."""
    if scene is None:
        yield
        return
    draw_for(scene)
    if not live:
        _ROUTER.start_burst()
    _ROUTE_BATCH.append(_Batch(scene, lanes_of, live))
    try:
        yield
    finally:
        _ROUTE_BATCH.pop()


def _batch_for(scene) -> _Batch | None:
    return next((b for b in reversed(_ROUTE_BATCH) if b.scene is scene), None)


def _fans_near(every, links) -> list:
    """The links drawn near any of `links`, each with its whole fan."""
    rects = [link.sceneBoundingRect() for link in links if isValid(link)]
    near = [link for link in every if isValid(link)
            and any(link.sceneBoundingRect().intersects(r) for r in rects)]
    out = {}
    for link in near:
        for fan in (_links_at(link._from)[1], _links_at(link._to)[0]):
            for member in fan:
                out[id(member)] = member
    return list(out.values())


def reroute(scene, links, *, live: bool = False) -> None:
    """Re-route `links` after elements moved, and any other link whose fan
    has to bend on another line because of it. `live` is for each step of a
    drag."""
    draw_for(scene)
    links = list(links)
    every = (_all_links(scene) if scene is not None
             and _ROUTING["mode"] == "orthogonal" else [])
    if len(every) > ALL_LANES_MAX_LINKS:
        every = [] if live else _fans_near(every, links)
    with routing_batch(scene, lanes_of=every, live=live):
        done = set()
        for link in links:
            link._update_route()
            done.add(id(link))
        batch = _batch_for(scene)
        lanes = batch.lanes() if batch is not None else {}
        for link in every:
            if (id(link) not in done and id(link) in lanes and isValid(link)
                    and lanes[id(link)] != link._lane):
                link._update_route()


def _element_boxes(scene, skip) -> ObstacleIndex:
    """An obstacle index of every element's scene box, minus `skip` -- what
    an orthogonal link has to keep clear of. The element list is cached per
    scene with the link index; positions are read live. A batch snapshot is
    shared by every link in the redraw, and `Router` queries only the boxes
    near each link's span. The two linked elements need no filtering:
    `Router._search` drops any box containing a port."""
    batch = _batch_for(scene)
    if batch is not None:
        return batch.index()
    cache = getattr(scene, "_element_cache", None)
    if cache is None or cache[0] != _LINK_GEN[0]:
        cache = (_LINK_GEN[0], [it for it in scene.items()
                                if isinstance(it, (_BlockItem, _NodeItem,
                                                   _EventItem, _HierItem))])
        scene._element_cache = cache  # type: ignore[attr-defined]
    out = []
    for it in cache[1]:
        if it in skip or not isValid(it):
            continue
        out.append(_element_box(it))
    return ObstacleIndex(out)


def _all_links(scene) -> list:
    """Every link item in `scene`, cached until a link is added or removed.

    `links_affected_by_moving` runs inside an element's `itemChange`, where
    Qt's scene index can still be mid-update and `scene.items(rect)` misses
    the link items. A plain bounding-rect test over this list is exact and
    cheap enough: only the handful that overlap are re-routed."""
    cache = getattr(scene, "_link_items_cache", None)
    if cache is None or cache[0] != _LINK_GEN[0]:
        cache = (_LINK_GEN[0], [it for it in scene.items()
                                if isinstance(it, _LinkItem)])
        scene._link_items_cache = cache  # type: ignore[attr-defined]
    return cache[1]


def links_affected_by_moving(item, old_box: tuple[float, float, float, float] | None = None) -> list:
    """Every link whose drawn route can change when `item` moves: the links
    touching it, and the links touching its direct neighbours (a
    neighbour's entry/exit side depends on where its neighbours are, and
    `item` is one of them). A link also steers round other elements, so
    the links whose drawn path crosses `item`'s new or old position are
    added. Both are needed: a link
    that detoured round the element where it *was* would otherwise keep
    that now-needless dog-leg until something else re-routed it. `old_box`
    is the element's scene box before the move (``left, top, right,
    bottom``); when it is omitted the old position is not examined."""
    incoming, outgoing = _links_at(item)
    affected: dict[int, object] = {}
    scene = item.scene()
    if scene is not None:
        rects = [item.sceneBoundingRect().adjusted(-6, -6, 6, 6)]
        if old_box is not None:
            left, top, right, bottom = old_box
            rects.append(QRectF(left, top, right - left, bottom - top)
                         .adjusted(-6, -6, 6, 6))
        # A right-angle link picks its lane among all the elements near it. A
        # straight or angled one minds an element only on its own line, or
        # when it is already going round something.
        orthogonal = _ROUTING["mode"] == "orthogonal"
        # (`_element_box` may still hold the place it has just left.)
        now = item.sceneBoundingRect()
        here = ObstacleIndex([(now.left(), now.top(), now.right(), now.bottom())])
        for link in _all_links(scene):
            if (any(link.sceneBoundingRect().intersects(r) for r in rects)
                    and (orthogonal or link._detour or link._skips()
                         or runs_through(link._drawn_points(), here))):
                affected[id(link)] = link
    for link in (*incoming, *outgoing):
        affected[id(link)] = link
        for end in (link._from, link._to):
            if end is item:
                continue
            i2, o2 = _links_at(end)
            for other in (*i2, *o2):
                affected[id(other)] = other
    return list(affected.values())


class _LinkItem(QGraphicsPathItem):
    """A link: a straight line between two ports. A port is the
    **midpoint of the side** the link approaches from, computed on the
    item's real outline -- a rectangle edge, a circle's cardinal point, a
    hexagon vertex/edge midpoint or an ellipse's extreme point -- so the
    line always touches the shape (the previous centre-to-centre line
    exited the axis-aligned bounding box and floated off hexagons/ovals).

    Ports follow the page's flow: an element's incoming links enter on
    the side facing their source, and its outgoing links leave on the
    **opposite** side (in from the left -> out to the right; in from the
    top -> out the bottom), so a node never enters and leaves on the same
    side. `line()` is the drawn segment between the two ports."""

    #: True when either end is cut (out of service): drawn dashed.
    _oos_cut = False

    def __init__(self, from_item: QGraphicsItem, to_item: QGraphicsItem,
                 link_num: int | None = None, *, defer_route: bool = False):
        super().__init__()
        self._from = from_item
        self._to = to_item
        self._link_num = link_num
        self._selected = False
        self._p0 = QPointF()
        self._p3 = QPointF()
        self._head = QPolygonF()
        #: GUI-only dog-leg points dragged onto this link. They never enter
        #: the model: the link still connects the same two elements.
        self._grips: list[_RouteGripItem] = []
        #: The (exit, entry) sides last chosen to face the routing points.
        self._grip_sides: tuple[str | None, str | None] = (None, None)
        #: Drawn with right angles to get round an element, in another style.
        self._detour = False
        #: The lane it was last drawn on, of those its batch worked out.
        self._lane: tuple[str, float] | None = None
        #: Add-tool hover feedback: None, "allowed" or "blocked". Drawn as
        #: a wide translucent halo under the normal stroke so selection and
        #: live-sim colours keep their own meanings.
        self._insert_highlight: str | None = None
        _LINK_GEN[0] += 1
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setAcceptHoverEvents(True)
        self.setZValue(-1)
        self.retheme(COLOUR)
        # A whole-level rebuild creates thousands of links back to back.
        # Routing each one in the constructor made `_links_at` rebuild the
        # scene-wide link index after every single insertion (the generation
        # counter had just changed), so opening a 5,000-link model was
        # quadratic and took minutes. The batch caller builds the index once
        # after the last link and then routes them all.
        if not defer_route:
            self._update_route()

    def line(self) -> QLineF:
        """The segment between the two ports -- the drawn geometry."""
        return QLineF(self._p0, self._p3)

    def nearest_point(self, scene_pos: QPointF) -> QPointF:
        """The closest point on the link's drawn path to `scene_pos`.

        Used to seed a routing point exactly on the line, not wherever the
        right-click landed. Polyline segments are enough for straight,
        angled and right-angle links; curve control points only make the
        answer slightly conservative.
        """
        path = self.path()
        if path.elementCount() == 0:
            return scene_pos
        if path.elementCount() == 1:
            e = path.elementAt(0)
            return QPointF(e.x, e.y)
        best = scene_pos
        best_d = float("inf")
        for i in range(1, path.elementCount()):
            a, b = path.elementAt(i - 1), path.elementAt(i)
            ax, ay, bx, by = a.x, a.y, b.x, b.y
            dx, dy = bx - ax, by - ay
            denom = dx * dx + dy * dy
            if denom <= 1e-12:
                px, py = ax, ay
            else:
                t = ((scene_pos.x() - ax) * dx
                     + (scene_pos.y() - ay) * dy) / denom
                t = max(0.0, min(1.0, t))
                px, py = ax + t * dx, ay + t * dy
            d = (scene_pos.x() - px) ** 2 + (scene_pos.y() - py) ** 2
            if d < best_d:
                best_d, best = d, QPointF(px, py)
        return best

    def set_insert_highlight(self, state: str | None) -> None:
        """Add-tool hover state: None, "allowed" or "blocked"."""
        if state not in (None, "allowed", "blocked"):
            raise ValueError(f"unknown insert highlight {state!r}")
        if self._insert_highlight != state:
            self._insert_highlight = state
            self.update()

    def add_grip(self, grip) -> None:
        """Attach a draggable routing point.

        A newly added point is inactive until dragged, so the link keeps
        its exact existing path -- re-routing here could pick a slightly
        different (but valid) orthogonal route. Only an active point
        changes the drawing.
        """
        if grip not in self._grips:
            self._grips.append(grip)
        # A restore arrives in reverse order; sort by the point's place in
        # the route so the zig-zag is the one that was removed.
        self._grips.sort(key=lambda g: getattr(g, "_order", 0))
        if getattr(grip, "_active", True):
            self._update_route()

    def remove_grip(self, grip) -> None:
        if grip in self._grips:
            self._grips.remove(grip)
        self._update_route()

    def grip_items(self) -> list:
        return [g for g in self._grips if isValid(g)]

    def shape(self):
        """Wide (10px) hit area along the line -- the bare 2.5px stroke
        was practically impossible to click for selection."""
        from PySide6.QtGui import QPainterPathStroker
        stroker = QPainterPathStroker()
        stroker.setWidth(10)
        return stroker.createStroke(self.path())

    def boundingRect(self):
        # Pad past the path's own stroke so the arrowhead wings (painted
        # beyond the head endpoint) aren't left un-repainted.
        base = super().boundingRect()
        return base.adjusted(-12, -12, 12, 12)

    def _active_grips(self) -> list:
        return [g for g in self._grips if isValid(g) and getattr(g, "_active", True)]

    def _handover(self) -> list[tuple[float, float]] | None:
        """The simple route of a link back to another band, else None. It
        depends on the band gap, not on anything stored in the file."""
        if self._from is self._to:
            return None
        return handover_polyline(self._box(self._from), self._box(self._to),
                                 page_flow(),
                                 named_above=isinstance(self._to, _NodeItem))

    def _pinned(self) -> bool:
        """True when the user's routing points, or a hand-over between bands,
        decide where the link runs."""
        return bool(self._active_grips()) or self._handover() is not None

    def _ports(self) -> tuple[str, QPointF, str, QPointF]:
        """(exit side, its port, entry side, its port), with no routing
        points in play."""
        from_item, to_item = self._from, self._to
        # Ports follow the direction of THIS link. An explicit page flow
        # names the downstream edge for links that run forward, but a
        # snaking/banded Auto Layout also contains backwards and vertical
        # hand-over links: forcing those out of the downstream edge sent
        # the line round the target's whole bounding box.
        tc = self._true_centre(to_item)
        exit_side = self._exit_side(from_item, to_item)
        p0 = self._port_point(from_item, exit_side)
        # Per-link direction, NOT the element's single shared entry side.
        #
        # `_entry_side` collapsed every incoming link onto one side and
        # forced "left" for anything in a left-to-right run, so a block fed
        # from directly above AND from the left put both connections on
        # its left edge -- the incoming-from-above link then had to run
        # round the body, which is both ugly and what the crossing
        # avoidance below exists to paper over. `_side` is already
        # direction-aware and already biased towards the page-flow
        # direction (a vertical port needs the vertical component to
        # dominate by more than `_HORIZONTAL_BIAS`), so asking it per
        # link gives top-above / left-from-the-left with no special case.
        entry = self._entry_side_for(to_item, from_item)
        p3 = self._port_point(to_item, entry)
        # A link must never cut through the body of an element it connects
        # to. If the shared port would send this particular line across
        # the shape (fan-in from more than one direction), fall back to
        # the facing side. Iterate: flipping one end can change whether
        # the other end is crossed.
        for _ in range(3):
            changed = False
            if self._segment_crosses(to_item, p0, p3):
                entry = self._entry_side_for(to_item, from_item)
                p3 = self._port_point(to_item, entry)
                changed = True
            if self._segment_crosses(from_item, p0, p3):
                exit_side = self._exit_fallback_side(from_item, tc)
                p0 = self._port_point(from_item, exit_side)
                changed = True
            if not changed:
                break
        return exit_side, p0, entry, p3

    def _run(self, fans: dict | None = None,
             ports: tuple[str, QPointF, str, QPointF] | None = None) -> Run:
        """This link as the shared routing code takes it. `fans` caches the
        boxes at the far ends of an element's links."""
        exit_side, p0, entry, p3 = ports or self._ports()
        fans = {} if fans is None else fans

        def boxes(item, side: int) -> list:
            key = (id(item), side)
            if key not in fans:
                fans[key] = [
                    _element_box(link._to if side else link._from)
                    for link in _links_at(item)[side]]
            return fans[key]

        return Run(id(self), exit_side, entry, (p0.x(), p0.y()), (p3.x(), p3.y()),
                   id(self._from), id(self._to),
                   boxes(self._from, 1), boxes(self._to, 0),
                   flow_direction() != "auto",
                   overlap(_element_box(self._from), _element_box(self._to)))

    def _bus(self, scene, boxes) -> list[tuple[float, float]] | None:
        """The shared row of a fault-isolation pattern, when this is a link
        from one of its loads (`scene.bus_links`, set with the level)."""
        last = getattr(scene, "bus_links", {}).get(
            (getattr(self._from, "_node_id", 0), getattr(self._to, "_node_id", 0)))
        if last is None:
            return None
        end = next((link._from for link in _links_at(self._to)[0]
                    if getattr(link._from, "_node_id", 0) == last), None)
        return None if end is None else bus_route(
            _element_box(self._from), _element_box(self._to), _element_box(end),
            page_flow(), boxes)

    def _update_route(self):  # noqa: C901, PLR0912
        draw_for(self.scene())
        from_item, to_item = self._from, self._to
        active = [g.pos() for g in self._active_grips()]
        # User routing points always take precedence over a hand-over.
        handover = None if active else self._handover()
        route: list[tuple[float, float]] | None = None
        self._detour = False
        if active:
            # Each end leaves/enters by the side that faces its routing
            # point (with stickiness so dragging across a boundary does not
            # flicker). A routing point placed just outside a side of an end
            # element says which side the link uses. The path between the
            # points is orthogonal (see the path build below), so a dog-leg
            # no longer turns the whole link into a diagonal.
            prev_out, prev_in = self._grip_sides
            exit_side = (self._side_beside(from_item, active[0])
                         or self._sticky_side(from_item, active[0], prev_out))
            entry = (self._side_beside(to_item, active[-1])
                     or self._sticky_side(to_item, active[-1], prev_in))
            self._grip_sides = (exit_side, entry)
            p0 = self._port_point(from_item, exit_side)
            p3 = self._port_point(to_item, entry)
        else:
            self._grip_sides = (None, None)
            if handover is not None:
                p0, p3 = QPointF(*handover[0]), QPointF(*handover[-1])
                fc, tc = self._true_centre(from_item), self._true_centre(to_item)
                exit_side, entry = handover_sides(
                    (fc.x(), fc.y()), (tc.x(), tc.y()), page_flow(),
                    named_above=isinstance(to_item, _NodeItem)) or ("bottom", "top")
            else:
                exit_side, p0, entry, p3 = self._ports()
            scene = self.scene()
            if from_item is not to_item and scene is not None:
                run = self._run(ports=(exit_side, p0, entry, p3))
                batch = _batch_for(scene)
                lanes = batch.lanes() if batch is not None else {}
                if id(self) in lanes:
                    self._lane = lanes[id(self)]
                else:
                    self._lane = fan_hint(exit_side, entry, run.p0, run.p3,
                                          run.targets, run.sources)
                boxes = _element_boxes(scene, (from_item, to_item))
                route = self._bus(scene, boxes) or draw_link(
                    _ROUTING["mode"], _ROUTER, run, boxes, self._lane, handover)
                self._detour = (route is not None and _ROUTING["mode"] != "orthogonal"
                                and all(a[0] == b[0] or a[1] == b[1]
                                        for a, b in pairwise(route)))
        if route is not None:            # a bus picks its own sides
            p0, p3 = QPointF(*route[0]), QPointF(*route[-1])
        grips = active
        self.prepareGeometryChange()
        self._p0, self._p3 = p0, p3
        path = QPainterPath(p0)
        if grips:
            # Route orthogonally through the routing points: a dog-leg is
            # a right-angled detour, not a straight diagonal through the
            # grip. The final leg enters the target's port square-on, and
            # the first leaves the source's, so the ports stay put.
            pts: list[QPointF] = []
            prev = p0
            for index, point in enumerate(grips):
                # Leave a top/bottom port vertically before turning, not
                # along the block edge; later elbows use horizontal first.
                if index == 0 and exit_side in ("top", "bottom"):
                    if abs(point.y() - prev.y()) > 0.5:
                        pts.append(QPointF(prev.x(), point.y()))
                    if abs(point.x() - prev.x()) > 0.5:
                        pts.append(QPointF(point.x(), point.y()))
                else:
                    if abs(point.x() - prev.x()) > 0.5:
                        pts.append(QPointF(point.x(), prev.y()))
                    if abs(point.y() - prev.y()) > 0.5:
                        pts.append(QPointF(point.x(), point.y()))
                prev = point
            if entry in ("left", "right"):
                if abs(prev.x() - p3.x()) > 0.5:
                    pts.append(QPointF(prev.x(), p3.y()))
            elif abs(prev.y() - p3.y()) > 0.5:
                pts.append(QPointF(p3.x(), prev.y()))
            pts.append(p3)
            for point in pts:
                path.lineTo(point)
            tip_from = pts[-2] if len(pts) >= 2 else p0
        elif route is None:             # straight, or the router gave up
            tip_from = p0
            path.lineTo(p3)
        else:
            tip_from = QPointF(*route[-2])
            for x, y in route[1:]:
                path.lineTo(x, y)
        self._head = arrow_head_points(tip_from.x(), tip_from.y(),
                                       p3.x(), p3.y(), arrow_head_len(1.0))
        self.setPath(path)

    def _skips(self) -> bool:
        """True for a link of a laid-out drawing long enough to pass other
        elements: one that comes between its ends can bend it."""
        if flow_direction() == "auto":
            return False
        d = self._p3 - self._p0
        along = d.x() if flow_direction() in ("LR", "RL") else d.y()
        return abs(along) > 2 * BLOCK_W

    def _drawn_points(self) -> list[tuple[float, float]]:
        path = self.path()
        return [(path.elementAt(i).x, path.elementAt(i).y)
                for i in range(path.elementCount())] or [(0.0, 0.0)]

    @staticmethod
    def _box(item) -> tuple[float, float, float, float]:
        """(cx, cy, half_w, half_h) of an end element, scene pixels."""
        c = _LinkItem._true_centre(item)
        hw, hh = _LinkItem._half_extents(item)
        return c.x(), c.y(), hw, hh

    @staticmethod
    def _side_beside(item, point: QPointF) -> str | None:
        """The side of `item` that `point` sits directly outside (the
        shared rule in `raptor.core.fileio.band_handover`), else None."""
        return side_beside(_LinkItem._box(item), (point.x(), point.y()))

    @staticmethod
    def _true_centre(item) -> QPointF:
        """The item's real centre. A block is top-left anchored (its
        `pos()` is the corner), everything else is centre anchored. Uses
        the shape rect rather than `sceneBoundingRect()` for a node,
        whose capacity-gauge/dependency-badge padding skews the box
        centre off the circle."""
        cached = getattr(item, "_route_centre", None)
        if cached is not None:
            return cached
        if isinstance(item, _BlockItem):
            centre = item.mapToScene(item.rect().center())
        else:
            centre = item.scenePos()
        item._route_centre = centre
        return centre

    @staticmethod
    def _half_extents(item):
        """Half-width/half-height of the item's true shape -- the port
        sits at the middle of a side, so this places it on the outline."""
        if isinstance(item, _BlockItem):
            return item.rect().width() / 2.0, BLOCK_H / 2.0
        if isinstance(item, _NodeItem):
            return item._r, item._r
        if isinstance(item, _EventItem):
            return item._half_w, item._r
        if isinstance(item, _HierItem):
            return _HierItem.W / 2.0, _HierItem.H / 2.0
        r = item.sceneBoundingRect()
        return r.width() / 2.0, r.height() / 2.0

    #: Horizontal component (relative to the vertical) above which a
    #: connection is treated as entering/leaving the left/right side.
    #: The page flows left-to-right, so up to ~63 degrees off horizontal
    #: still reads as a "left/right" port -- keeping entry on the left
    #: and exit on the right for the balanced look, and reserving
    #: top/bottom for genuinely vertical connections.
    _HORIZONTAL_BIAS = 0.5
    #: The same, for round junction nodes (see `_side`).
    _NODE_HORIZONTAL_BIAS = 0.2
    #: An element whose sources are all on one side of it and targets all
    #: on the other reads as a horizontal flow even when the links are
    #: steep, as long as each is at least this far off vertical.
    _MONOTONE_MIN_SLOPE = 0.15

    @staticmethod
    def _side(item, toward: QPointF) -> str:
        """Which side of `item` faces `toward`. Prefers the horizontal
        (page-flow) sides: the vertical component has to dominate by more
        than `_HORIZONTAL_BIAS` before a top/bottom port is chosen. Not
        normalised by the item's half-extents -- doing that made a wide,
        short block "face" straight up/down and take links on its
        top/bottom edge instead of the side the flow arrives from."""
        c = _LinkItem._true_centre(item)
        dx, dy = toward.x() - c.x(), toward.y() - c.y()
        # A round junction node is where a fan of links meets; taking its
        # ports on the top or bottom for anything steeper than ~27 degrees
        # off horizontal sent one link of a fan into the top of the node
        # while the rest arrived on the left. It only uses a vertical port
        # for a link that is almost straight up or down.
        bias = (_LinkItem._NODE_HORIZONTAL_BIAS
                if isinstance(item, _NodeItem)
                else _LinkItem._HORIZONTAL_BIAS)
        if page_flow() in ("TB", "BT"):
            # A vertical page flow prefers top/bottom ports; only a
            # clearly horizontal connection takes a side port.
            if abs(dy) >= bias * abs(dx):
                return "bottom" if dy >= 0 else "top"
            return "right" if dx >= 0 else "left"
        if abs(dx) >= bias * abs(dy):
            return "right" if dx >= 0 else "left"
        return "bottom" if dy >= 0 else "top"

    #: How far past a side boundary a routing point has to be dragged
    #: before the link end changes side (a band of +-8% of the slope).
    _SIDE_STICKY = 1.08

    @staticmethod
    def _forward_side(item, other, *, entering: bool) -> str | None:
        """The page-flow side for a link between `item` and `other` that
        runs FORWARD under an explicit left-to-right (or right-to-left)
        flow, else None.

        `_side` alone picks the edge facing the other end, so in a wide
        fan (a hexacopter's six arms, or twenty inverters, between a split
        and a k-of-n node) the steep links to the outer branches met those
        blocks on their top or bottom edge and cut across the neighbouring
        branches. A link between two elements in different columns leaves by
        the downstream side and enters by the upstream one, however steep
        it is. Backwards links (snaking bands, hand-overs) and ones between
        elements above one another keep the geometric side."""
        direction = page_flow()
        if direction not in ("LR", "RL"):
            return None
        sign = 1 if direction == "LR" else -1
        left, _top, right, _bottom = _element_box(item)
        oleft, _otop, oright, _obottom = _element_box(other)
        ahead = oleft - right if sign > 0 else left - oright
        behind = left - oright if sign > 0 else oleft - right
        if entering and behind > 0:
            return "left" if sign > 0 else "right"
        if not entering and ahead > 0:
            return "right" if sign > 0 else "left"
        return None

    @staticmethod
    def _sticky_side(item, toward: QPointF, previous: str | None) -> str:
        """`_side`, but keeping `previous` while `toward` is within a small
        band of the boundary between two sides."""
        side = _LinkItem._side(item, toward)
        if previous is None or previous == side:
            return side
        c = _LinkItem._true_centre(item)
        dx, dy = toward.x() - c.x(), toward.y() - c.y()
        k = _LinkItem._SIDE_STICKY
        for fx, fy in ((k, 1 / k), (1 / k, k)):
            if _LinkItem._side(item, QPointF(c.x() + dx * fx,
                                             c.y() + dy * fy)) == previous:
                return previous
        return side

    _OPPOSITE = {"left": "right", "right": "left",
                 "top": "bottom", "bottom": "top"}

    @staticmethod
    def _port_point(item, side: str) -> QPointF:
        """Scene point at the middle of `side` on the item's outline."""
        c = _LinkItem._true_centre(item)
        hw, hh = _LinkItem._half_extents(item)
        if side == "right":
            return QPointF(c.x() + hw, c.y())
        if side == "left":
            return QPointF(c.x() - hw, c.y())
        if side == "bottom":
            return QPointF(c.x(), c.y() + hh)
        return QPointF(c.x(), c.y() - hh)

    @staticmethod
    def _point_inside(item, p: QPointF) -> bool:
        """True if scene point `p` is strictly inside `item`'s drawn
        shape (a small inset, so a point on the outline doesn't count)."""
        if isinstance(item, _BlockItem):
            return item.rect().adjusted(3, 3, -3, -3) \
                .contains(item.mapFromScene(p))
        if isinstance(item, _NodeItem):
            d = p - item.scenePos()
            return (d.x() ** 2 + d.y() ** 2) ** 0.5 < item._r - 3
        if isinstance(item, _EventItem):
            polygon = item.polygon()
            scene_poly = QPolygonF([item.mapToScene(polygon.at(i))
                                    for i in range(polygon.count())])
            return scene_poly.containsPoint(p, Qt.FillRule.OddEvenFill)
        if isinstance(item, _HierItem):
            c = item.scenePos()
            a = _HierItem.W / 2.0 - 3
            b = _HierItem.H / 2.0 - 3
            return ((p.x() - c.x()) / a) ** 2 + \
                ((p.y() - c.y()) / b) ** 2 < 1.0
        return False

    @staticmethod
    def _segment_crosses(item, a: QPointF, b: QPointF) -> bool:
        """True if the segment a-b runs through `item`'s body. Sampled
        from just past each endpoint (a port sits on the boundary, so the
        crossing that matters happens immediately after it).

        Blocks and nodes -- nearly every link end -- take a fast path: the
        item's shape is read once and the 19 samples are tested with plain
        arithmetic. The general path maps every sample through Qt, which
        was most of the cost of routing a link. Same sample points, same
        result."""
        ax, ay = a.x(), a.y()
        dx, dy = b.x() - ax, b.y() - ay
        if isinstance(item, _BlockItem):
            r = item.mapRectToScene(item.rect().adjusted(3, 3, -3, -3))
            left, top, right, bottom = r.left(), r.top(), r.right(), r.bottom()
            for i in range(1, 20):
                t = i / 20.0
                x, y = ax + dx * t, ay + dy * t
                if left <= x <= right and top <= y <= bottom:
                    return True
            return False
        if isinstance(item, _NodeItem):
            lim = item._r - 3
            if lim <= 0:
                return False
            c = item.scenePos()
            cx, cy, lim2 = c.x(), c.y(), lim * lim
            for i in range(1, 20):
                t = i / 20.0
                ox, oy = ax + dx * t - cx, ay + dy * t - cy
                if ox * ox + oy * oy < lim2:
                    return True
            return False
        for i in range(1, 20):
            t = i / 20.0
            p = QPointF(ax + dx * t, ay + dy * t)
            if _LinkItem._point_inside(item, p):
                return True
        return False

    @staticmethod
    def _majority_side(counts: dict) -> str | None:
        """The most common side in `counts`; ties prefer the horizontal
        (page-flow) sides, left before right."""
        if not counts:
            return None
        order = {"left": 0, "right": 1, "top": 2, "bottom": 3}
        return min(counts, key=lambda s: (-counts[s], order[s]))

    @staticmethod
    def _flow_horizontal(item) -> bool:
        """Whether `item` sits in the page's left-to-right run: true if any
        of its neighbours is reached more horizontally than vertically.
        Such an element takes its ports on the left/right (enter left,
        exit right) even when some inputs arrive from below, which is what
        keeps a join/split visually balanced."""
        direction = page_flow()
        if direction in ("LR", "RL"):
            return True
        if direction in ("TB", "BT"):
            return False
        # Auto: infer from the item's neighbours. The answer depends on the
        # item's LINKS, so a plain cache went stale whenever a link was
        # constructed after an earlier route (`_LinkItem.__init__` routes
        # immediately): the first link made the element look like a pure
        # vertical chain and every later route reused that answer. Key it
        # on the scene's link-generation counter, which is bumped on every
        # link construction, every link entering/leaving a scene, and a
        # flow-direction change.
        gen = _LINK_GEN[0]
        if getattr(item, "_route_horizontal_gen", None) == gen \
                and getattr(item, "_route_horizontal", None) is not None:
            return item._route_horizontal
        if item.scene() is None:
            return True
        c = _LinkItem._true_centre(item)
        incoming, outgoing = _links_at(item)
        for it in (*incoming, *outgoing):
            other = it._to if it._from is item else it._from
            oc = _LinkItem._true_centre(other)
            dx, dy = oc.x() - c.x(), oc.y() - c.y()
            if abs(dx) >= _LinkItem._HORIZONTAL_BIAS * abs(dy):
                item._route_horizontal = True
                item._route_horizontal_gen = gen
                return True
        result = _LinkItem._runs_across(item, c, incoming, outgoing)
        item._route_horizontal = result
        item._route_horizontal_gen = gen
        return result

    @staticmethod
    def _runs_across(item, c: QPointF, incoming, outgoing) -> bool:
        """Every source on one side of `item` and every target on the
        other (by x), each clearly off vertical: the flow runs across it
        even though the links are steep. A block fed from a node low on its
        left and feeding one low on its right is such an element -- both
        its links used to land on its bottom edge."""
        if not incoming or not outgoing:
            return False
        slope = _LinkItem._MONOTONE_MIN_SLOPE
        sides = set()
        for links, sign in ((incoming, -1), (outgoing, 1)):
            for it in links:
                other = it._from if links is incoming else it._to
                oc = _LinkItem._true_centre(other)
                dx, dy = oc.x() - c.x(), oc.y() - c.y()
                if abs(dx) < slope * abs(dy) or dx == 0:
                    return False
                sides.add(sign * (1 if dx > 0 else -1))
        return len(sides) == 1          # all +1 (L->R) or all -1 (R->L)

    @staticmethod
    def _exit_fallback_side(item, toward: QPointF) -> str:
        """The side to leave `item` from when the flow-direction exit would
        run the line through its own body: the side facing the target --
        unless that is the side the flow ENTERS on, in which case an element
        would take its input and its output on the same edge. Then use the
        perpendicular side facing the target (bottom or top)."""
        side = _LinkItem._side(item, toward)
        if _LinkItem._flow_horizontal(item):
            entry = _LinkItem._entry_side(item)
            if side == entry and side in ("left", "right"):
                c = _LinkItem._true_centre(item)
                return "bottom" if toward.y() >= c.y() else "top"
        elif page_flow() in ("TB", "BT"):
            entry = _LinkItem._entry_side(item)
            if side == entry and side in ("top", "bottom"):
                c = _LinkItem._true_centre(item)
                return "right" if toward.x() >= c.x() else "left"
        return side

    @staticmethod
    def _flow_sign(item) -> int:
        """Which way the flow runs through `item` along the page: +1 for
        left-to-right, -1 for right-to-left.

        Decided by where its neighbours are: sources to the left and
        targets to the right (or the reverse) vote for their direction, in
        proportion to how far away they are. Everything used to assume
        left-to-right, so an element in a chain that runs the other way
        (after a Flip Horizontal, or a snaking layout) got its input on the
        wrong side and its line cut through its own body."""
        gen = _LINK_GEN[0]
        cached = getattr(item, "_route_flow_sign", None)
        if cached is not None and getattr(item, "_route_flow_sign_gen", None) == gen:
            return cached
        c = _LinkItem._true_centre(item)
        incoming, outgoing = _links_at(item)
        total = 0.0
        if page_flow() in ("TB", "BT"):
            for it in incoming:
                total += c.y() - _LinkItem._true_centre(it._from).y()
            for it in outgoing:
                total += _LinkItem._true_centre(it._to).y() - c.y()
            # Scene y is down-positive, so TB is +1 and BT is -1.
            if page_flow() == "BT":
                total = -total
        else:
            for it in incoming:
                total += c.x() - _LinkItem._true_centre(it._from).x()
            for it in outgoing:
                total += _LinkItem._true_centre(it._to).x() - c.x()
        result = -1 if total < 0 else 1
        item._route_flow_sign = result
        item._route_flow_sign_gen = gen
        return result

    @classmethod
    def _entry_side_for(cls, item, other) -> str:  # noqa: C901
        """The side an INCOMING link from the element `other` should use.

        `_side` is the pure geometric answer; this adds the one rule that
        keeps the result readable: on an element that flows
        left-to-right, an incoming link may use `left` or `top` only.

        * `right` is a backwards arrow, and
        * `bottom` runs the line UP into the block, which fights the
          reading direction and can clip the body,

        so both fall back to `left`. `top` is deliberately NOT remapped: a
        link dropping in from directly above is an arrow pointing INTO the
        block, which reads cleanly and does not contradict a left-to-right
        flow. That is the case this exists for -- previously every input
        collapsed onto a single shared side, so a block fed from above and
        from the left drew both connections on its left edge.

        Single-sourced on purpose: the crossing-avoidance loop in
        `_update_route` recomputes the entry side when a line would cut
        through the body, and if that path used the raw `_side` it would
        silently undo this rule in exactly the case the rule exists for.

        An explicit LR/RL flow is per-link geometric for the same reason
        as `_exit_side`: a snaking band runs right-to-left, and a band
        hand-over can be vertical. Always entering from the page's
        upstream edge sent those links round the element's far side.
        """
        direction = page_flow()
        toward = cls._true_centre(other)
        if direction in ("TB", "BT"):
            # A fixed page flow is a constraint, not a hint: every element
            # enters on its upstream edge. Using the item-local sign here
            # made a band hand-over (target placed above its source) enter
            # from the bottom, which reads as a backwards arrow.
            return "top" if direction == "TB" else "bottom"
        if direction in ("LR", "RL"):
            return (cls._forward_side(item, other, entering=True)
                    or cls._side(item, toward))
        side = cls._side(item, toward)
        if cls._flow_horizontal(item):
            if cls._flow_sign(item) > 0:
                if side in ("right", "bottom"):
                    return "left"
            elif side in ("left", "bottom"):     # right-to-left: mirror
                return "right"
        elif page_flow() in ("TB", "BT"):
            if cls._flow_sign(item) > 0:         # top-to-bottom
                if side in ("bottom", "right"):
                    return "top"
            elif side in ("top", "left"):        # bottom-to-top: mirror
                return "bottom"
        return side

    @staticmethod
    def _entry_side(item):
        """The single side *all* of `item`'s incoming links enter on, or
        None if it has none. On a left-to-right element that's the left
        side; a vertical-chain element takes the majority side of its
        sources. One port for every input."""
        if item.scene() is None:
            return None
        gen = _LINK_GEN[0]
        cached = getattr(item, "_route_entry_side", None)
        if cached is not None and getattr(item, "_route_entry_side_gen", None) == gen:
            return cached
        counts: dict[str, int] = {}
        for it in _links_at(item)[0]:
            s = _LinkItem._side(item, _LinkItem._true_centre(it._from))
            counts[s] = counts.get(s, 0) + 1
        direction = page_flow()
        if not counts:
            result = None
        elif direction in ("TB", "BT"):
            result = "top" if direction == "TB" else "bottom"
        elif direction in ("LR", "RL"):
            result = "left" if direction == "LR" else "right"
        elif _LinkItem._flow_horizontal(item):
            result = "left" if _LinkItem._flow_sign(item) > 0 else "right"
        elif page_flow() in ("TB", "BT"):
            result = "top" if _LinkItem._flow_sign(item) > 0 else "bottom"
        else:
            result = _LinkItem._majority_side(counts)
        item._route_entry_side = result
        item._route_entry_side_gen = gen
        return result

    @staticmethod
    def _exit_side(item, other=None) -> str:
        """The side an outgoing link leaves `item` from.

        With an explicit page flow the downstream edge (bottom for TB,
        right for LR, and their mirrors) is the shared exit for forward
        links. For an explicit LR/RL flow, `other` (the target element)
        makes the choice per link: a snaking/banded layout also has
        backwards and vertical hand-over links, and forcing those out of
        the downstream edge drew them around the target's far side. A TB
        band never snakes, so its explicit vertical edge stays shared.

        In auto mode it follows the entry side, or the majority target
        side for a source with no inputs.
        """
        direction = page_flow()
        if other is not None and direction in ("LR", "RL"):
            return (_LinkItem._forward_side(item, other, entering=False)
                    or _LinkItem._side(item, _LinkItem._true_centre(other)))
        gen = _LINK_GEN[0]
        cached = getattr(item, "_route_exit_side", None)
        if cached is not None and getattr(item, "_route_exit_side_gen", None) == gen:
            return cached
        if direction in ("TB", "BT"):
            result = "bottom" if direction == "TB" else "top"
        elif direction in ("LR", "RL"):
            result = "right" if direction == "LR" else "left"
        else:
            entry = _LinkItem._entry_side(item)
            if _LinkItem._flow_horizontal(item):
                result = "right" if _LinkItem._flow_sign(item) > 0 else "left"
            elif entry is not None:
                result = _LinkItem._OPPOSITE[entry]
            else:
                counts: dict[str, int] = {}
                for it in _links_at(item)[1]:
                    s = _LinkItem._side(item, _LinkItem._true_centre(it._to))
                    counts[s] = counts.get(s, 0) + 1
                result = _LinkItem._majority_side(counts) or "right"
        item._route_exit_side = result
        item._route_exit_side_gen = gen
        return result

    @staticmethod
    def _anchor_geom(item):
        """(rect, centre, radius) used by the Connect-click nearest-edge
        fallback and the dependency hover line. For a round node marker,
        `centre`/`radius` come directly from the item's own
        `scenePos()`/`_r`, not `sceneBoundingRect()` -- the capacity-gauge
        and dependency-badge boundingRect() overrides reserve asymmetric
        padding, which shifts sceneBoundingRect().center() off the true
        centre. Everything else (blocks/events/hiers) uses its own box
        rect/centre."""
        if isinstance(item, _NodeItem):
            centre = item.scenePos()
            r = item._r
            return (QRectF(centre.x() - r, centre.y() - r, r * 2, r * 2),
                   centre, r)
        rect = item.sceneBoundingRect()
        return rect, rect.center(), None

    #: A result layer's stroke width (the flow through it), or None for
    #: the themed width; kept across a retheme (selection, theme flip).
    _flow_width: float | None = None

    #: Z while a live state colour is painted; -1 is the resting layer.
    #: A class default so `retheme` and `itemChange` are safe even before
    #: `set_live_fill` first runs on an instance.
    _live_z: float = -1.0
    _live_active: bool = False
    _live_colour: str | None = None

    def retheme(self, c: Mapping[str, Any]):
        self._live_active = False
        # Forget the state colour too: `set_live_fill` skips a colour it
        # thinks is already painted, so a stale one left the item plain
        # when the same colour came back (Weak Link off and on again).
        self._live_colour = None
        self._live_z = -1.0
        if not self.isSelected():
            self.setZValue(-1.0)
        self.setPen(QPen(QColor(c["highlight"] if self.isSelected()
                                else c["muted"]), self._stroke_width()))

    def set_flow_width(self, width: float | None, tooltip: str = "") -> None:
        """Draw the link `width` pixels wide (a result layer's flow), or
        back at the themed width when None."""
        if width == self._flow_width:
            return
        self._flow_width = width
        self.setToolTip(tooltip if width is not None else "")
        self.prepareGeometryChange()
        # A paused Failure Effects View paints its state colours once, so
        # they must survive the flow layer going on or off (#585).
        live = self._live_colour if self._live_active else None
        self.retheme(COLOUR)
        if live is not None:
            self.set_live_fill(live)

    def _stroke_width(self) -> float:
        """The flow layer's width when it is on, else the themed one."""
        if self._flow_width is not None:
            return self._flow_width + (0.5 if self.isSelected() else 0.0)
        return 3 if self.isSelected() else 2.5

    def _say_why(self) -> None:
        """Under the pointer, a link that is not up names its ends and what
        failed (`DiagramView.live_link_tip`) until the next live colours."""
        if self.toolTip() != getattr(self, "_live_tip", None):
            return                      # said already, or not the live view
        scene = self.scene()
        view = next(iter(scene.views()), None) if scene is not None else None
        tip = getattr(view, "live_link_tip", lambda _item: None)(self)
        if tip:
            self.setToolTip(tip)

    def hoverEnterEvent(self, event):
        self._say_why()
        super().hoverEnterEvent(event)

    def hoverMoveEvent(self, event):
        self._say_why()                 # the state can change under it
        super().hoverMoveEvent(event)

    def set_live_fill(self, colour_hex: str, tooltip: str | None = None):
        """Solid state colour during the live simulation view -- a link
        has no fill (it's a stroke), only a pen, so "fill" here just
        means the line's own colour. See `_BlockItem.set_live_fill`'s
        own docstring; `DiagramView.retheme` restores the themed pen
        afterwards, this class included.

        The colour also sets the link's paint order (`_LIVE_LINK_Z`), so
        a Down link is not hidden by an Up link it shares a fan lane and
        a final segment with."""
        name = QColor(colour_hex).name()
        if tooltip:
            self._live_tip = tooltip
        if getattr(self, "_live_colour", None) == name:
            if tooltip:
                self.setToolTip(tooltip)
            return
        self._live_colour = name
        self._live_z = _LIVE_LINK_Z.get(name, -1.0)
        if not self.isSelected():
            self.setZValue(self._live_z)
        self.setPen(QPen(QColor(colour_hex), self._stroke_width()))
        self._live_active = True
        if tooltip:
            self.setToolTip(tooltip)

    def itemChange(self, change, value):
        if change in (QGraphicsItem.GraphicsItemChange.ItemSceneChange,
                      QGraphicsItem.GraphicsItemChange.ItemSceneHasChanged):
            _LINK_GEN[0] += 1          # the scene's link index is stale
        if change == QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
            # Repaint with the selection pen while selected. NB: geometry
            # must not change here -- only the pen. During the live
            # Simulation View the pen is the running state colour, so
            # don't snap it back to the themed one (same guard as
            # `_BlockItem.itemChange`). Deselecting restores the live
            # state's own stack, not the resting -1.
            self.setZValue(5 if value else self._live_z)
            if not getattr(self, "_live_active", False):
                self.retheme(COLOUR)
        return super().itemChange(change, value)

    def paint(self, painter: QPainter, option, widget=None):
        if self._insert_highlight:
            # A wide translucent halo under the normal stroke. It follows
            # the whole orthogonal/dog-leg path, not a straight endpoint
            # line, so the hover feedback matches what will actually split.
            colour = (COLOUR["accent"] if self._insert_highlight == "allowed"
                      else COLOUR["failed"])
            painter.save()
            pen = QPen(QColor(colour), max(8.0, self.pen().widthF() + 7.0))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setOpacity(0.32)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(self.path())
            painter.restore()
        pen = self.pen()
        if self._oos_cut:              # an end is cut (out of service)
            pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(QBrush())
        painter.drawPath(self.path())
        # The head is worked out when the route is (`_update_route`), not on
        # every repaint: a pan or a zoom repaints every link.
        # Filled, in the link's own colour: the shaft's no-fill brush was
        # still in force for the polygon, so the head came out as a bare
        # triangle outline -- hard to read at 2.5px against the canvas.
        # `NoPen` for the head so the stroke does not fatten it and eat
        # the point.
        painter.setBrush(QBrush(pen.color()))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon(self._head)
        # A Cut element shows its cut on the connections at its boundary,
        # never as a badge over the element/block text.
        path = self.path()
        if path.length() > 0:
            if getattr(self._from, "_link_cut", None) == "cut":
                _draw_cut_x(painter, path.pointAtPercent(0.06))
            if getattr(self._to, "_link_cut", None) == "cut":
                _draw_cut_x(painter, path.pointAtPercent(0.94))


class _RouteGripItem(QGraphicsEllipseItem):
    """A draggable dog-leg point on a link.

    Deliberately *not* a model node: it has no id in `NODE_DATA`, no
    properties dialog and no effect on EFPA, capacity or dependency
    resolution. It is stored only as a `.rbds` annotation so the drawing
    can round-trip; a legacy `.rbd` save drops it with the rest of the
    annotation layer.
    """

    #: Drawn radius in screen pixels. The item ignores the view zoom, so the
    #: handle stays this size however far a large model is zoomed out
    #: (scene units made it 2 px across at 25%).
    RADIUS = 5.0
    #: Hit-test radius, wider than the drawn dot so it is easy to grab.
    HIT_RADIUS = 9.0

    def __init__(self, link: _LinkItem, point: QPointF, *, entry_id: int,
                 active: bool = True, order: int = 0):
        r = self.RADIUS
        super().__init__(-r, -r, 2 * r, 2 * r)
        self._link = link
        self._entry_id = int(entry_id)
        #: Where this point sits in the link's zig-zag. Undo restores the
        #: points in reverse, so insertion order alone reversed the route.
        self._order = int(order)
        #: A freshly inserted point sits on the unchanged link until the
        #: user actually drags it. Saved points start active so reopening
        #: a drawing keeps the dog-leg.
        self._active = bool(active)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
        self.setZValue(6)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.setToolTip("Drag to route this link")
        self.setBrush(QBrush(QColor(COLOUR["surface"])))
        self.setPen(QPen(QColor(COLOUR["accent"]), 1.5))
        # Construction places the item; that is not a user drag.
        self._initialising = True
        self.setPos(point)
        self._initialising = False
        if self.parentItem() is None:
            self.setParentItem(link)

    def shape(self):
        path = QPainterPath()
        h = self.HIT_RADIUS
        path.addEllipse(-h, -h, 2 * h, 2 * h)
        return path

    def boundingRect(self):
        h = self.HIT_RADIUS + 1.0
        return QRectF(-h, -h, 2 * h, 2 * h)

    def paint(self, painter, option, widget=None):
        """Draw the dot at a size that reads against the elements.

        The item ignores the view transform so its *hit area* stays
        grabbable at any zoom, but that also kept the dot at a fixed ten
        pixels while the whole diagram shrank: zoomed out, a routing point
        loomed larger than the blocks it routes between. Shrink the drawn
        dot with the zoom below the nominal scale (the hit area is
        unchanged)."""
        view = self.scene().views()[0] if self.scene() is not None \
            and self.scene().views() else None
        scale = abs(view.transform().m11()) if view is not None else 1.0
        factor = max(0.4, min(1.0, scale / 0.6))
        if factor >= 0.999:
            super().paint(painter, option, widget)
            return
        painter.save()
        painter.scale(factor, factor)
        super().paint(painter, option, widget)
        painter.restore()

    def itemChange(self, change, value):
        if (change == QGraphicsItem.GraphicsItemChange.ItemPositionChange
                and not getattr(self, "_initialising", False)):
            snap = _snap_of(self)
            return QPointF(_snapped_x(value.x(), snap),
                           _snapped_y(value.y(), snap))
        if (change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged
                and not getattr(self, "_initialising", False)):
            link = getattr(self, "_link", None)
            if link is not None and isValid(link):
                if not self._active:
                    self._active = True
                link._update_route()
                scene = link.scene()
                view = scene.views()[0] if scene is not None and scene.views() else None
                if view is not None and view._rbd_ref is not None:
                    for entry in getattr(view._rbd_ref, "link_grips", []):
                        if int(entry.get("id", 0)) == self._entry_id:
                            entry["x"] = round(self.pos().x(), 2)
                            entry["y"] = round(self.pos().y(), 2)
                            entry["active"] = True
                            break
                    view._user_arranged = True
                if view is not None and hasattr(view, "_layout_generation"):
                    # The link's route changed: the minimap draws routes.
                    view._layout_generation += 1
        return super().itemChange(change, value)
