"""What a reader sees after Auto Layout, in every direction and link style.

Each drawing is checked for the faults of #854: a link through an element
it does not belong to, two unrelated links on one line, and elements on top
of each other.
"""
from __future__ import annotations

import itertools
from pathlib import Path

import pytest

from raptor.core import routing
from raptor.core.routing import ObstacleIndex, Router, Run, draw_link, share_gaps

ROOT = Path(__file__).resolve().parents[2]
#: The models that showed the faults, and the level that did.
MODELS = [
    ("new_docs/models/SolarFarmString.rbds", 101),
    ("new_docs/models/Airliner2FC3.rbds", 0),
    ("new_docs/models/AirlinerMission.rbds", 0),
    ("new_docs/models/FeederRing.rbds", 0),
    ("new_docs/models/Gauge3Mast.rbds", 0),
    ("new_docs/models/Hospital4AB.rbds", 0),
    ("new_docs/models/WindFarm6.rbds", 0),
    ("tests/data/models/Dependence2.rbd", 0),
    ("tests/data/models/Phasing1.rbd", 0),
]


def _segments(link):
    path = link.path()
    points = [(path.elementAt(i).x, path.elementAt(i).y)
              for i in range(path.elementCount())]
    return [(a, b) for a, b in itertools.pairwise(points)
            if abs(a[0] - b[0]) + abs(a[1] - b[1]) > 0.5]


def _shared_length(first, second) -> float:
    """How far two segments run along one another."""
    (a, b), (c, d) = first, second
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = (dx * dx + dy * dy) ** 0.5
    dx, dy = dx / length, dy / length
    if any(abs((q[0] - a[0]) * dy - (q[1] - a[1]) * dx) > 1.5 for q in (c, d)):
        return 0.0
    lo, hi = sorted((q[0] - a[0]) * dx + (q[1] - a[1]) * dy for q in (c, d))
    return max(0.0, min(length, hi) - max(0.0, lo))


def _faults(view) -> list[str]:
    from raptor.gui.ui.diagram_link_items import _element_box
    items = [*view._block_items.values(), *view._node_items.values(),
             *view._event_items.values(), *view._hier_items.values()]
    boxes = {id(i): _element_box(i) for i in items}
    out = []
    drawn = [(link, _segments(link)) for link in view._links]
    for link, segments in drawn:
        for key, box in boxes.items():
            if key not in (id(link._from), id(link._to)) and any(
                    routing._clips(a, b, box) for a, b in segments):
                out.append(f"link {link._link_num} runs through an element")
    for (a, ours), (b, theirs) in itertools.combinations(drawn, 2):
        if a._from is not b._from and a._to is not b._to and sum(
                _shared_length(s, t) for s in ours for t in theirs) > 6.0:
            out.append(f"links {a._link_num} and {b._link_num} share a line")
    for p, q in itertools.combinations(boxes.values(), 2):
        if p[0] < q[2] - 1 and q[0] < p[2] - 1 and p[1] < q[3] - 1 and q[1] < p[3] - 1:
            out.append("two elements overlap")
    return out


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def restored():
    from raptor.gui.ui.diagram_items import set_flow_direction, set_link_routing
    yield
    set_link_routing("straight")
    set_flow_direction("auto")


@pytest.mark.gui
@pytest.mark.parametrize("model,level", MODELS,
                         ids=[Path(m).stem for m, _level in MODELS])
def test_auto_layout_draws_every_link_apart(qapp, restored, model, level):
    from raptor.core.fileio.model_file import load_model_file
    from raptor.gui.ui.diagram import DiagramView
    from raptor.gui.ui.diagram_items import set_link_routing
    view = DiagramView()
    view.set_lod_enabled(False)
    view.load_rbd(load_model_file(ROOT / model))
    if level:
        view.enter_level(level)
    for direction in ("LR", "RL", "TB", "BT"):
        view._scene.clearSelection()
        view.auto_layout(direction=direction)
        for style in routing.ROUTING_MODES:
            set_link_routing(style)
            view.reroute_links()
            assert _faults(view) == [], (direction, style)


@pytest.mark.gui
def test_a_wide_fan_enters_every_branch_from_the_same_side(qapp, restored):
    """The outer inverters of SolarFarmString were entered from above and
    below, on a second line beside the fan's own."""
    from raptor.core.fileio.model_file import load_model_file
    from raptor.gui.ui.diagram import DiagramView
    from raptor.gui.ui.diagram_items import set_link_routing
    set_link_routing("orthogonal")
    view = DiagramView()
    view.set_lod_enabled(False)
    view.load_rbd(load_model_file(ROOT / MODELS[0][0]))
    view.enter_level(101)
    view.auto_layout(direction="LR")
    fan = max((
        [link for link in view._links if link._from is item]
        for item in view._node_items.values()), key=len)
    assert len(fan) == 20
    assert len({link._to.scenePos().x() for link in fan}) == 1
    bends = set()
    for link in fan:
        a, b = _segments(link)[-1]
        assert a[1] == b[1] and a[0] < b[0], "enters from the left"
        bends |= {round(p[0]) for p, q in _segments(link) if p[0] == q[0]}
    assert len(bends) == 1, "one line for the whole fan"


def _run(key, source, target, p0, p3, targets, sources):
    near, far = (p0[0] - 100, 0.0, p0[0], 46.0), (p3[0], 0.0, p3[0] + 100, 46.0)
    return Run(key, "right", "left", p0, p3, source, target,
               [far] * targets, [near] * sources)


def test_two_fans_in_one_gap_get_a_line_each():
    # a -> (x, y) and b -> (y, z), all between the same two columns
    runs = [_run(1, "a", "x", (0, 0), (100, 0), 2, 1),
            _run(2, "a", "y", (0, 0), (100, 60), 2, 2),
            _run(3, "b", "y", (0, 50), (100, 60), 2, 2),
            _run(4, "b", "z", (0, 50), (100, 120), 2, 1)]
    lanes = share_gaps(runs)
    assert lanes[1] == lanes[2] and lanes[3] == lanes[4]
    assert abs(lanes[1][1] - lanes[3][1]) == routing.TRACK
    # On its own, a fan stays in the middle of the gap.
    alone = share_gaps(runs[:2])
    assert alone[1] == alone[2] == ("x", 50.0)


@pytest.mark.parametrize("mode", ["straight", "angled"])
def test_a_link_goes_round_an_element_in_its_way(mode):
    run = _run(1, "a", "b", (0, 0), (400, 0), 1, 1)
    clear = ObstacleIndex([(150, 100, 250, 146)])
    blocked = ObstacleIndex([(150, -23, 250, 23)])
    route = draw_link(mode, Router(), run, clear, None)
    assert route is None or not routing.runs_through(route, clear)
    route = draw_link(mode, Router(), run, blocked, None)
    assert route is not None and not routing.runs_through(route, blocked)
    assert all(a[0] == b[0] or a[1] == b[1] for a, b in itertools.pairwise(route))


def test_the_link_to_the_next_row_runs_between_the_rows():
    """It ran along the top edge of the row it goes to, through the names
    and the links into that row's upper branches."""
    row = [(x, y - 23, x + 100, y + 23) for y in (0, 300) for x in (0, 200, 400)]
    run = Run(1, "bottom", "top", (450, 23), (50, 277), "a", "b", [row[3]], [row[2]])
    route = draw_link("straight", Router(), run, ObstacleIndex(row), None,
                      [(450, 23), (450, 263), (50, 263), (50, 277)])
    assert route == [(450, 23), (450, 150.0), (50, 150.0), (50, 277)]


@pytest.mark.gui
def test_a_level_with_no_stored_direction_is_read_from_its_links(qapp, restored):
    """The bundled examples store no page direction. The link back to the
    next row turned Flight_Controls round: its input went over the top of it
    and in at the far side."""
    from raptor.core.fileio.model_file import load_model_file
    from raptor.gui.ui.diagram import DiagramView
    from raptor.gui.ui.diagram_items import flow_direction
    from raptor.gui.ui.diagram_link_items import _element_box
    view = DiagramView()
    view.set_lod_enabled(False)
    for name in ("AirlinerMission", "WindFarm6"):
        view.load_rbd(load_model_file(ROOT / f"new_docs/models/{name}.rbds"))
        assert flow_direction() == "auto", "the file's own setting is kept"
        for link in view._links:
            a, b = _element_box(link._from), _element_box(link._to)
            if a[2] < b[0]:
                assert abs(link._p0.x() - a[2]) < 2, link._link_num
                assert abs(link._p3.x() - b[0]) < 2, link._link_num


@pytest.mark.gui
def test_a_straight_link_steps_round_a_block_dropped_on_it_and_back(qapp, restored):
    from raptor.api.build import build_from_spec
    from raptor.gui.ui.diagram import DiagramView
    view = DiagramView()
    view.set_lod_enabled(False)
    view.load_rbd(build_from_spec({
        "name": "x",
        "blocks": [{"name": "A", "x": 5, "y": 90}, {"name": "B", "x": 20, "y": 90},
                   {"name": "Loose", "x": 12.5, "y": 80}],
        "nodes": [{"name": "Start", "type": "start", "x": 1.25, "y": 90},
                  {"name": "End", "type": "end", "x": 25, "y": 90}],
        "links": [{"from": "Start", "to": "A"}, {"from": "A", "to": "B"},
                  {"from": "B", "to": "End"}],
        "system": {"term_condition": 100, "num_runs": 1}}, auto_layout=False))
    ids = {b.name: view._block_items[i] for i, b in view.blocks.items()}
    link = next(li for li in view._links if li._from is ids["A"])
    loose = ids["Loose"]
    assert link.path().elementCount() == 2
    away, middle = loose.pos(), (link._p0.x() + link._p3.x()) / 2 - 54
    loose.setPos(middle, link._p0.y() - 23)
    assert link.path().elementCount() > 2, "the link runs through the block"
    loose.setPos(away)
    assert link.path().elementCount() == 2, "the detour was left behind"
