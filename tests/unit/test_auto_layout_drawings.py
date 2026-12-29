"""What a reader sees after Auto Layout, in every direction and link style.

Each drawing is checked for the faults of #854: a link through an element
it does not belong to, two unrelated links on one line, and elements on top
of each other. `test_auto_layout_corpus.py` does the same for every model.
"""
from __future__ import annotations

import itertools
from pathlib import Path

import pytest

from raptor.core import routing
from raptor.core.routing import ObstacleIndex, Router, Run, draw_link, share_gaps
from tests.unit.layout_drawings import ROOT, measure, segments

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
    ("tests/fixtures/RedrawProbe/input.rbd", 0),
    ("tests/fixtures/hierarchy_exits/PumpStation.rbd", 0),
    ("tests/golden/Cascade/input.rbd", 0),
]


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
            counts = measure(view)
            counts.pop("cross", None)
            assert not counts, (direction, style)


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
        a, b = segments(link)[-1]
        assert a[1] == b[1] and a[0] < b[0], "enters from the left"
        bends |= {round(p[0]) for p, q in segments(link) if p[0] == q[0]}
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


def _spaced(edges, **kwargs):
    """(layer, row, lanes) of a drawing given by its links."""
    from raptor.core.fileio.layered_rows import assign_layers, assign_rows
    keys = sorted({k for edge in edges for k in edge})
    succ = {k: [b for a, b in edges if a == k] for k in keys}
    pred = {k: [a for a, b in edges if b == k] for k in keys}
    layer, forward = assign_layers(keys, succ, pred, ["s"])
    _columns, row, lanes = assign_rows(layer, forward, grid=0.5, row_step=1.0,
                                       lane_step=0.5, room=40.0)
    return layer, row, lanes


def test_a_link_past_a_group_runs_outside_it():
    """The link from `a` to the end ran through the group n1..p: all links
    into the end shared one row, and `a` was not on it."""
    layer, row, lanes = _spaced([
        ("s", "a"), ("s", "b"), ("s", "n1"), ("a", "z"), ("b", "z"),
        ("n1", "g1"), ("g1", "g2"), ("g2", "g3"), ("g3", "p"),
        ("n1", "h"), ("n1", "i"), ("h", "p"), ("i", "p"), ("p", "z")])
    group = [row[k] for k in ("g1", "g2", "g3", "h", "i")]
    for k in ("a", "b"):
        assert not min(group) <= row[k] <= max(group)
    assert layer["z"] == 6 and lanes


def test_a_chain_beside_a_link_stays_straight():
    _layer, row, _lanes = _spaced([
        ("s", "a"), ("s", "n1"), ("a", "z"), ("n1", "g1"), ("g1", "g2"),
        ("g2", "g3"), ("g3", "p"), ("n1", "h"), ("h", "p"), ("p", "z")])
    assert row["g1"] == row["g2"] == row["g3"]


def test_links_from_a_chain_into_one_element_share_a_lane():
    """The towers along a feeder each feed the export: one line, not a
    staircase of six."""
    from raptor.core.fileio.layered_rows import _first_in_series
    edges = [("s", "t1"), ("t1", "t2"), ("t2", "t3"), ("t3", "z"),
             ("t1", "z"), ("t2", "z"), ("s", "u"), ("u", "z")]
    first = _first_in_series({"s": 0, "t1": 1, "u": 1, "t2": 2, "t3": 3, "z": 4}, edges)
    assert first == {("t1", "z"): "t1", ("t2", "z"): "t1", ("u", "z"): "u"}


def test_cross_connected_stages_are_set_out_of_line():
    """Row for row, the links of 3 x 3 cross-connected elements lie on one
    another whatever lane they bend on."""
    stages = [["a1", "a2", "a3"], ["b1", "b2", "b3"], ["c1", "c2", "c3"]]
    edges = [("s", k) for k in stages[0]] + [(k, "z") for k in stages[2]]
    edges += [(x, y) for p, q in itertools.pairwise(stages) for x in p for y in q]
    _layer, row, _lanes = _spaced(edges)
    for p, q in itertools.pairwise(stages):
        assert not {row[k] for k in p} & {row[k] for k in q}


def test_a_link_past_many_elements_finds_a_way_round():
    """None of the fixed shapes is clear; the link was drawn straight,
    through everything."""
    boxes = [(200, -400, 300, 20), (350, -20, 450, 400), (500, -400, 600, 20),
             (650, -20, 750, 400)]
    route = Router().route((0, 0), "right", (900, 0), "left", ObstacleIndex(boxes))
    assert route is not None
    assert route[0] == (0, 0) and route[-1] == (900, 0)
    assert not routing.runs_through(route, ObstacleIndex(boxes))
    assert all(a[0] == b[0] or a[1] == b[1] for a, b in itertools.pairwise(route))


def test_a_new_redraw_has_its_whole_time_budget():
    router = Router(total_s=0.0)
    assert router.route((0, 0), "right", (200, 100), "left", []) is None
    router.total_s, router._spent = 0.4, 0.5
    router._window_start = float("inf")
    assert router.route((0, 0), "right", (200, 100), "left", []) is None
    router.start_burst()
    assert router.route((0, 0), "right", (200, 100), "left", []) is not None


@pytest.mark.gui
def test_auto_layout_routes_each_link_once_not_at_every_step(qapp, restored, monkeypatch):
    """Placing the elements re-routed the links around each one. On a large
    level that used up the router's time and the result was drawn straight."""
    from raptor.core.fileio.model_file import load_model_file
    from raptor.gui.ui import diagram_link_items
    from raptor.gui.ui.diagram import DiagramView
    view = DiagramView()
    view.load_rbd(load_model_file(ROOT / "new_docs/models/WindFarm6.rbds"))
    drawn = []
    once = diagram_link_items._LinkItem._update_route
    monkeypatch.setattr(diagram_link_items._LinkItem, "_update_route",
                        lambda link: (drawn.append(link), once(link))[1])
    view.auto_layout(direction="TB")
    assert len(drawn) <= 3 * len(view._links)


@pytest.mark.gui
@pytest.mark.parametrize("direction", ["LR", "TB"])
def test_links_keep_off_the_node_names(qapp, restored, direction):
    """Top to bottom, every link into a node ran through the name above it."""
    from raptor.core.fileio.model_file import load_model_file
    from raptor.gui.ui.diagram import DiagramView
    from raptor.gui.ui.diagram_items import set_link_routing
    set_link_routing("orthogonal")
    view = DiagramView()
    view.set_lod_enabled(False)
    view.load_rbd(load_model_file(ROOT / "new_docs/models/Hospital4.rbds"))
    view.auto_layout(direction=direction)
    names = []
    for node in view._node_items.values():
        box = node._name_label.sceneBoundingRect().adjusted(5, 5, -5, -5)
        names.append((box.left(), box.top(), box.right(), box.bottom()))
        assert bool(node._name_beside) == (direction == "TB")
    for link in view._links:
        for a, b in segments(link):
            assert not any(routing._clips(a, b, box, 0.0) for box in names)


def test_the_svg_keeps_node_names_off_a_vertical_flow():
    from raptor.core.fileio.model_file import load_model_file
    from raptor.render.svg import render_svg
    rbd = load_model_file(ROOT / "new_docs/models/Hospital4.rbds")
    assert 'text-anchor="start" dominant-baseline="central">start<' not in render_svg(rbd)[0]
    rbd.flow_directions = {"0": "TB"}
    assert 'text-anchor="start" dominant-baseline="central">start<' in render_svg(rbd)[0]


def test_a_slanted_link_passes_beside_a_group_not_through_it():
    group = [(200, 0, 300, 46), (200, 100, 300, 146), (400, 0, 500, 46),
             (400, 100, 500, 146)]
    run = Run(1, "right", "left", (100, 200), (700, 73), "a", "z",
              [(700, 50, 736, 96)], [(0, 177, 100, 223)] * 3, laid_out=True)
    route = draw_link("straight", Router(), run, ObstacleIndex(group), None)
    assert route == [(100, 200), (500 + routing.CLEARANCE, 200), (700, 73)]
    # A drawing the user arranged keeps its straight lines.
    run.laid_out = False
    assert draw_link("straight", Router(), run, ObstacleIndex(group[:1]), None) is None


@pytest.mark.parametrize("style", ["straight", "angled"])
def test_a_link_between_stacked_elements_draws_no_loop(style):
    """A model whose elements have no places yet has them all on one spot.
    The search for a way round drew a loop outside every pair."""
    box = (0, 0, 108, 46)
    run = Run(1, "right", "left", (108, 23), (0, 23), "a", "b", [box], [box],
              stacked=routing.overlap(box, box))
    assert draw_link(style, Router(), run, ObstacleIndex([box] * 3), None) is None
