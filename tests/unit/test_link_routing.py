"""Link routing styles: the Qt-free router, the SVG renderer and the canvas."""
from __future__ import annotations

import itertools

import pytest
from PySide6.QtWidgets import QApplication

from raptor.core import routing
from raptor.core.fileio.model_file import load_model_file
from raptor.render.svg import SvgRenderError, render_svg
import itertools


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


MODEL = "tests/golden/Hierarchy1-7/input.rbd"


def _axis_aligned(pts):
    return all(abs(a[0] - b[0]) < 1e-6 or abs(a[1] - b[1]) < 1e-6
               for a, b in itertools.pairwise(pts))


def test_orthogonal_route_has_only_right_angles():
    pts = routing.Router().route((0, 0), "right", (200, 100), "left", [])
    assert pts is not None and _axis_aligned(pts)
    assert pts[0] == (0, 0) and pts[-1] == (200, 100)


def test_orthogonal_route_steers_round_an_obstacle():
    wall = (80, -50, 120, 150)          # straddles the direct Z lane
    pts = routing.Router().route((0, 0), "right", (200, 0), "left", [wall])
    assert pts is not None and _axis_aligned(pts)
    for a, b in itertools.pairwise(pts):
        assert not routing._hits(a, b, [wall])


def test_obstacle_index_returns_only_boxes_near_the_span():
    boxes = [(0, 0, 10, 10), (1000, 1000, 1010, 1010),
             (500, 0, 510, 10)]
    index = routing.ObstacleIndex(boxes)
    near = index.near(0, 0, 20, 20, pad=0)
    assert near == [(0, 0, 10, 10)]
    assert index.near(0, 0, 20, 20, pad=600) == [
        (0, 0, 10, 10), (500, 0, 510, 10)]


def test_router_accepts_the_index_and_gives_the_same_route():
    wall = (80, -50, 120, 150)
    plain = routing.Router().route((0, 0), "right", (200, 0), "left", [wall])
    indexed = routing.Router().route(
        (0, 0), "right", (200, 0), "left",
        routing.ObstacleIndex([wall]))
    assert indexed == plain


def test_indexed_routes_never_cross_an_element_outside_the_span_window():
    """#94 review: lane candidates may leave the span window, so the
    collision test must query the full index again, not the filtered list."""
    import random
    rng = random.Random(0)
    router = routing.Router(total_s=10.0, per_route_s=1.0)
    for _ in range(50):
        p0 = (rng.uniform(-200, 200), rng.uniform(-200, 200))
        p3 = (rng.uniform(-200, 200), rng.uniform(-200, 200))
        boxes = []
        for _ in range(12):
            x, y = rng.uniform(-300, 300), rng.uniform(-300, 300)
            boxes.append((x, y, x + rng.uniform(20, 600),
                          y + rng.uniform(20, 300)))

        def real(box, p0=p0, p3=p3):
            l, t, r, b = box
            return not (l - 1 <= p0[0] <= r + 1 and t - 1 <= p0[1] <= b + 1) \
                and not (l - 1 <= p3[0] <= r + 1 and t - 1 <= p3[1] <= b + 1)
        check = [b for b in boxes if real(b)]
        route = router.route(p0, "right", p3, "left",
                             routing.ObstacleIndex(boxes))
        if route is not None:
            assert routing._clear(route, check), (p0, p3, boxes, route)


def test_a_routing_batch_shares_one_obstacle_index(qapp):
    from raptor.gui.ui import diagram_items as di
    from raptor.gui.ui.diagram import DiagramView
    from raptor.gui.ui.diagram_items import _element_boxes, routing_batch
    di.set_link_routing("orthogonal")
    try:
        view = DiagramView()
        view.set_lod_enabled(False)
        view.load_rbd(load_model_file(MODEL))
        with routing_batch(view._scene):
            first = _element_boxes(view._scene, ())
            second = _element_boxes(view._scene, ())
        assert first is second and isinstance(first, routing.ObstacleIndex)
    finally:
        di.set_link_routing("straight")


def test_unroutable_link_falls_back_to_none():
    # an element sitting right on the exit stub: no candidate can leave the port
    wall = (8, -1000, 60, 1000)
    assert routing.Router().route((0, 0), "right", (200, 50), "left", [wall]) is None


def test_budget_exhaustion_falls_back():
    r = routing.Router(per_route_s=0.02, total_s=0.0)
    assert r.route((0, 0), "right", (200, 100), "left", []) is None
    assert r.fallbacks == 1


def test_angled_has_stubs_and_a_diagonal():
    pts = routing.angled((0, 0), "right", (200, 100), "left")
    assert pts is not None and len(pts) == 4 and not _axis_aligned(pts)


@pytest.mark.parametrize("mode", routing.ROUTING_MODES)
def test_svg_renders_every_mode(mode):
    svg, meta = render_svg(load_model_file(MODEL), routing=mode)
    assert meta["routing"] == mode
    if mode == "straight":      # only the links that go round an element
        assert meta["links_routed"] < svg.count('stroke="') / 4
    assert svg.count('fill="none" stroke=') >= meta["links_routed"] and svg.count('<path d="M') - 1 == meta["links_routed"]


def test_svg_rejects_unknown_mode():
    with pytest.raises(SvgRenderError):
        render_svg(load_model_file(MODEL), routing="curvy")


def test_canvas_moving_a_block_reroutes_only_nearby_links(qapp):
    from raptor.gui.ui import diagram_items as di
    from raptor.gui.ui.diagram import DiagramView
    di.set_link_routing("orthogonal")
    try:
        view = DiagramView()
        view.set_lod_enabled(False)
        view.load_rbd(load_model_file(MODEL))
        item = next(iter(view._block_items.values()))
        affected = di.links_affected_by_moving(item)
        assert 0 < len(affected) < len(view._links) / 4
    finally:
        di.set_link_routing("straight")


def test_a_link_drops_its_detour_when_the_obstacle_moves_away(qapp):
    """A right-angle route that had to go round an element must be
    re-routed when that element moves, not just when something moves into
    the route. Otherwise the now-needless up-right-down stays on screen
    until an unrelated rebuild touches the link."""
    from raptor.gui.ui import diagram_items as di
    from raptor.gui.ui.diagram import DiagramView

    di.set_link_routing("orthogonal")
    try:
        view = DiagramView()
        view.set_lod_enabled(False)
        view.load_rbd(load_model_file(MODEL))
        link = next(
            item for item in view._links
            if item.path().elementCount() == 2
            and abs(item._p0.y() - item._p3.y()) < 1e-6
            and abs(item._p0.x() - item._p3.x()) > 12 * routing.STUB)
        x = (link._p0.x() + link._p3.x()) / 2
        y = link._p0.y()
        obstacle = di._NodeItem(999001, "TEMP", 2, x, y,
                                on_moved=view._item_moved)
        view._scene.addItem(obstacle)
        di._LINK_GEN[0] += 1            # the obstacle list cache is stale
        link._update_route()
        assert link.path().elementCount() > 2, "the obstacle was not routed round"

        obstacle.setPos(x, y + 300)     # drag it away, as the canvas does
        assert link.path().elementCount() == 2, "the detour was left behind"
    finally:
        di.set_link_routing("straight")


def test_fan_in_shares_one_lane_whatever_the_block_widths():
    # three sources of different widths feeding one target at x=300
    sources = [(0, 0, 40, 20), (0, 50, 90, 70), (0, 100, 60, 120)]
    r = routing.Router()
    lanes = set()
    for box in sources:
        p0 = (box[2], (box[1] + box[3]) / 2)
        hint = routing.fan_hint("right", "left", p0, (300, 60), [], sources)
        pts = r.route(p0, "right", (300, 60), "left", [], hint)
        assert pts is not None and _axis_aligned(pts)
        # the vertical run of the Z: the x where the route changes y
        lanes.update(a[0] for a, b in itertools.pairwise(pts) if a[0] == b[0] and a[1] != b[1])
    assert lanes == {195.0}          # midway between the widest source edge (90) and 300
