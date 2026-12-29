"""Layout direction and maximum-column wrapping."""
from __future__ import annotations

import itertools

from raptor.core.fileio.legacy_layout import layout_container_positions


def _chain(n: int):
    members = [("node", i) for i in range(n)]
    edges = [((("node", i)), ("node", i + 1)) for i in range(n - 1)]
    return members, edges


def test_top_to_bottom_runs_down_the_page():
    members, edges = _chain(6)
    pos = layout_container_positions(members, edges, [("node", 0)],
                                     pins={("node", 5)}, direction="TB")
    ys = [pos[k][1] for k in members]
    xs = [pos[k][0] for k in members]
    assert ys[0] > ys[-1]
    assert max(xs) - min(xs) < 1e-6


def test_right_to_left_reverses_the_flow():
    members, edges = _chain(5)
    lr = layout_container_positions(members, edges, [("node", 0)],
                                    pins={("node", 4)}, direction="LR")
    rl = layout_container_positions(members, edges, [("node", 0)],
                                    pins={("node", 4)}, direction="RL")
    assert lr[("node", 0)][0] < lr[("node", 4)][0]
    assert rl[("node", 0)][0] > rl[("node", 4)][0]


def test_max_columns_wraps_into_another_band():
    members, edges = _chain(12)
    pos = layout_container_positions(members, edges, [("node", 0)],
                                     pins={("node", 11)},
                                     max_columns=3)
    ys = {round(pos[k][1], 6) for k in members}
    assert len(ys) > 1
    # The first three layers are one band; the fourth starts a new one.
    assert pos[("node", 0)][1] != pos[("node", 4)][1]


def test_unknown_direction_is_refused():
    import pytest
    with pytest.raises(ValueError):
        layout_container_positions([("node", 0)], [], [("node", 0)],
                                   direction="sideways")


# -- wrapping and orientation regressions --------------------------------
# A top-to-bottom layout used to be produced by laying the model out
# left-to-right and then transposing the finished coordinates. With
# `max_columns` the band resets were in the transposed flow axis, so every
# band's layers collapsed onto the same few y values: nodes 1 and 2 in a
# five-node chain shared a coordinate. These pin the fix.

from raptor.core.fileio.legacy_layout import (  # noqa: E402
    FIRST_X, X_MAX, Y_MAX, Y_MIN,
)


def _on_canvas(pos, direction):
    if direction in ("LR", "RL"):
        xlo, xhi, ylo, yhi = FIRST_X, X_MAX, Y_MIN, Y_MAX
    else:
        xlo, xhi = FIRST_X, X_MAX
        ylo, yhi = Y_MIN + FIRST_X, Y_MAX - FIRST_X
    return all(xlo - 1e-9 <= x <= xhi + 1e-9
               and ylo - 1e-9 <= y <= yhi + 1e-9
               for x, y in pos.values())


def test_vertical_wrapping_keeps_every_element_distinct_and_on_canvas():
    members, edges = _chain(10)
    for direction in ("TB", "BT"):
        pos = layout_container_positions(
            members, edges, [("node", 0)], pins={("node", 9)},
            direction=direction, max_columns=3)
        assert len(set(pos.values())) == len(members), (
            f"{direction} wrapping produced duplicate coordinates")
        assert _on_canvas(pos, direction), (
            f"{direction} wrapping left the canvas: {pos}")


def test_vertical_flow_is_monotonic_within_each_band():
    members, edges = _chain(10)
    pos = layout_container_positions(members, edges, [("node", 0)],
                                     pins={("node", 9)}, direction="TB",
                                     max_columns=4)
    # A short vertical band keeps the requested flow direction; the
    # horizontal case is the one that snakes into a Z/S (see the LR test).
    band_one = [pos[("node", i)][1] for i in range(5)]
    band_two = [pos[("node", i)][1] for i in range(5, 10)]
    assert band_one == sorted(band_one, reverse=True)
    assert band_two == sorted(band_two, reverse=True)
    assert pos[("node", 4)][0] != pos[("node", 5)][0]
    # The hand-over returns to the top of the next band: the span of the
    # band's four column steps, at the fixed 2.5-unit row pitch.
    from raptor.core.fileio.legacy_layout import ROW_PITCH
    assert abs(pos[("node", 4)][1] - pos[("node", 5)][1]) <= \
        4 * ROW_PITCH + 1e-9


def test_a_narrow_node_chain_still_wraps_without_duplicates():
    members, edges = _chain(200)
    pos = layout_container_positions(members, edges, [("node", 0)],
                                     pins={("node", 199)}, max_columns=7)
    assert len(set(pos.values())) == len(members)
    assert _on_canvas(pos, "LR")


def test_many_wrapped_single_element_bands_fit_the_canvas():
    # 30 one-column bands used to run off the bottom of the canvas; the
    # band gap tightens to the one-grid minimum when it has to.
    members, edges = _chain(30)
    pos = layout_container_positions(members, edges, [("node", 0)],
                                     pins={("node", 29)}, max_columns=1)
    assert _on_canvas(pos, "LR")
    assert len(set(pos.values())) == len(members)


def test_one_element_in_every_direction_is_on_canvas():
    for direction in ("LR", "RL", "TB", "BT"):
        pos = layout_container_positions([("node", 0)], [],
                                         [("node", 0)], direction=direction)
        assert len(pos) == 1
        assert _on_canvas(pos, direction)


def test_cyclic_flow_terminates_and_cannot_create_duplicates():
    members = [("block", i) for i in range(6)]
    edges = [(members[i], members[(i + 1) % 6]) for i in range(6)]
    pos = layout_container_positions(members, edges, [members[0]],
                                     direction="TB", max_columns=2)
    assert len(pos) == len(members)
    assert len(set(pos.values())) == len(members)


def test_auto_compact_counts_parallel_rows_before_wrapping():
    """A nine-layer flow with three parallel rows already has height.

    Counting only layers wrapped this shape into a serpentine second band.
    The band cut landed after the main branch's last block, so its Comms
    hierarchy, merge node and End ran backwards below the rest of the
    diagram -- the reported GaugeUpper auto-layout result. Counting the
    widest layer keeps the flow on one band when it is no wider than the
    2.5:1 target allows.
    """
    start, split = ("node", 1), ("node", 2)
    main = [("block", i) for i in (1, 2, 3, 4)]
    hier12, merge, end = ("hier", 12), ("node", 3), ("node", 4)
    branches = [
        [("hier", 14), ("block", 11), ("hier", 15)],
        [("hier", 17), ("block", 18), ("hier", 18)],
    ]
    members = [start, split, *main, hier12, merge, end]
    for branch in branches:
        members.extend(branch)
    edges = [(start, split)]
    for branch in branches:
        edges.append((split, branch[0]))
        edges.extend(itertools.pairwise(branch))
        edges.append((branch[-1], merge))
    edges.append((split, main[0]))
    edges.extend(itertools.pairwise(main))
    edges += [(main[-1], hier12), (hier12, merge), (merge, end)]

    pos = layout_container_positions(
        members, edges, [start], pins={end}, auto_compact=True)
    assert pos[main[-1]][0] < pos[hier12][0] < pos[merge][0] < pos[end][0]
    assert pos[end][0] > pos[start][0]
    # Each branch keeps its own row through every column; only the merge
    # node moves to the centre line.
    assert len({pos[k][1] for k in (*main, hier12)}) == 1
    for branch in branches:
        assert len({pos[k][1] for k in branch}) == 1


def test_max_columns_counts_series_elements_not_parallel_branches():
    """Parallel branches are one series position, not two counted columns."""
    members = [("node", 1), ("block", 2), ("block", 3), ("block", 4),
               ("block", 5), ("node", 6)]
    edges = [(("node", 1), ("block", 2)),
             (("block", 2), ("block", 3)),
             (("block", 2), ("block", 4)),
             (("block", 3), ("block", 5)),
             (("block", 4), ("block", 5)),
             (("block", 5), ("node", 6))]
    pos = layout_container_positions(members, edges, [("node", 1)],
                                     pins={("node", 6)}, direction="LR",
                                     max_columns=2)
    # B and C are the same series position and share a column.
    assert pos[("block", 3)][0] == pos[("block", 4)][0]
    # A and the B/C pair fill the two counted positions, but D is where the
    # pair joins again: a row is never broken inside a parallel group.
    assert pos[("block", 5)][1] == pos[("block", 2)][1]
    assert pos[("block", 5)][0] > pos[("block", 3)][0]
    # With a third counted position after it, that one wraps.
    more = layout_container_positions(
        [*members, ("block", 7)],
        [*edges[:-1], (("block", 5), ("block", 7)), (("block", 7), ("node", 6))],
        [("node", 1)], pins={("node", 6)}, direction="LR", max_columns=2)
    assert more[("block", 7)][1] < more[("block", 5)][1]
    assert more[("block", 7)][0] < more[("block", 2)][0]


def test_spacing_factor_scales_gaps_without_reordering():
    members, edges = _chain(6)
    tight = layout_container_positions(members, edges, [("node", 0)],
                                       pins={("node", 5)}, direction="LR",
                                       spacing=0.5)
    nominal = layout_container_positions(members, edges, [("node", 0)],
                                         pins={("node", 5)}, direction="LR",
                                         spacing=1.0)
    open_ = layout_container_positions(members, edges, [("node", 0)],
                                       pins={("node", 5)}, direction="LR",
                                       spacing=2.0)
    tight_span = tight[("node", 5)][0] - tight[("node", 0)][0]
    nominal_span = nominal[("node", 5)][0] - nominal[("node", 0)][0]
    open_span = open_[("node", 5)][0] - open_[("node", 0)][0]
    assert tight_span <= nominal_span < open_span


def test_spacing_must_be_positive():
    import pytest
    with pytest.raises(ValueError, match="spacing"):
        layout_container_positions([("node", 0)], [], [("node", 0)],
                                   spacing=0)


def test_max_columns_must_be_positive():
    import pytest
    with pytest.raises(ValueError):
        layout_container_positions([("node", 0)], [], [("node", 0)],
                                   max_columns=0)


def test_top_to_bottom_layout_routes_ports_vertically():
    """A TB layout must use top/bottom ports, not the LR left/right ports."""
    from PySide6.QtWidgets import QApplication
    from raptor.api.build import build_from_spec
    from raptor.gui.ui.diagram import DiagramView
    from raptor.gui.ui.diagram_common import BLOCK_H, BLOCK_W
    from raptor.gui.ui.diagram_items import flow_direction, set_flow_direction
    QApplication.instance() or QApplication([])
    rbd = build_from_spec({
        "name": "TB", "blocks": [{"name": "A"}, {"name": "B"}],
        "nodes": [{"id": 1, "name": "Start", "type": "start"},
                  {"id": 2, "name": "End", "type": "end"}],
        "links": [{"from": "Start", "to": "A"}, {"from": "A", "to": "B"},
                  {"from": "B", "to": "End"}],
        "system": {"term_condition": 100, "num_runs": 1},
    }, auto_layout=False)
    view = DiagramView()
    view.load_rbd(rbd)
    try:
        view.auto_layout(direction="TB")
        assert flow_direction() == "TB"
        blocks = set(id(it) for it in view._block_items.values())
        for link in view._links:
            if id(link._from) not in blocks or id(link._to) not in blocks:
                continue
            start = link._from.mapFromScene(link._p0)
            assert abs(start.x() - BLOCK_W / 2) < 1.0, start
            assert start.y() > BLOCK_H * 0.5, start
            end = link._to.mapFromScene(link._p3)
            assert abs(end.x() - BLOCK_W / 2) < 1.0, end
            assert abs(end.y()) < 1.0, end
    finally:
        set_flow_direction("auto")


def test_left_to_right_layout_routes_ports_horizontally():
    """An LR layout must enter left and leave right, not top/bottom."""
    from PySide6.QtWidgets import QApplication
    from raptor.api.build import build_from_spec
    from raptor.gui.ui.diagram import DiagramView
    from raptor.gui.ui.diagram_common import BLOCK_H, BLOCK_W
    from raptor.gui.ui.diagram_items import set_flow_direction
    QApplication.instance() or QApplication([])
    rbd = build_from_spec({
        "name": "LR", "blocks": [{"name": "A"}, {"name": "B"}],
        "nodes": [{"id": 1, "name": "Start", "type": "start"},
                  {"id": 2, "name": "End", "type": "end"}],
        "links": [{"from": "Start", "to": "A"}, {"from": "A", "to": "B"},
                  {"from": "B", "to": "End"}],
        "system": {"term_condition": 100, "num_runs": 1},
    }, auto_layout=False)
    view = DiagramView()
    view.load_rbd(rbd)
    try:
        view.auto_layout(direction="LR")
        blocks = {id(it) for it in view._block_items.values()}
        for link in view._links:
            if id(link._from) not in blocks or id(link._to) not in blocks:
                continue
            start = link._from.mapFromScene(link._p0)
            assert abs(start.y() - BLOCK_H / 2) < 1.0, start
            assert abs(start.x() - BLOCK_W) < 1.0, start
            end = link._to.mapFromScene(link._p3)
            assert abs(end.y() - BLOCK_H / 2) < 1.0, end
            assert abs(end.x()) < 1.0, end
    finally:
        set_flow_direction("auto")


def _chain_view(name, n, direction, max_columns):
    from itertools import pairwise
    from PySide6.QtWidgets import QApplication
    from raptor.api.build import build_from_spec
    from raptor.gui.ui.diagram import DiagramView
    QApplication.instance() or QApplication([])
    seq = ["Start"] + [f"B{i}" for i in range(n)] + ["End"]
    rbd = build_from_spec({
        "name": name,
        "blocks": [{"name": f"B{i}"} for i in range(n)],
        "nodes": [{"id": 1, "name": "Start", "type": "start"},
                  {"id": 2, "name": "End", "type": "end"}],
        "links": [{"from": a, "to": b} for a, b in pairwise(seq)],
        "system": {"term_condition": 100, "num_runs": 1},
    }, auto_layout=False)
    view = DiagramView()
    view.load_rbd(rbd)
    view.auto_layout(direction=direction, max_columns=max_columns)
    return view


def _block_links(view):
    blocks = {id(it) for it in view._block_items.values()}
    return [link for link in view._links
            if id(link._from) in blocks and id(link._to) in blocks]


def _reset_flow():
    from raptor.gui.ui.diagram_items import set_flow_direction
    set_flow_direction("auto")


def _handover_links(view, direction):
    from raptor.core.fileio.band_handover import handover_sides
    out = []
    for link in _block_links(view):
        a, b = link._from.scenePos(), link._to.scenePos()
        sides = handover_sides((a.x(), a.y()), (b.x(), b.y()), direction)
        if sides is not None:
            out.append(link)
    return out


def _path_points(link):
    path = link.path()
    return [(path.elementAt(i).x, path.elementAt(i).y)
            for i in range(path.elementCount())]


def test_lr_band_handover_is_drawn_bottom_to_top_geometrically():
    """A wrapped LR band returns to the next band as one orthogonal run,
    leaving the bottom of the last block and entering the top of the first.
    The route is computed from the element positions; no routing points are
    stored in the file."""
    from raptor.gui.ui.diagram_common import BLOCK_H, BLOCK_W
    view = _chain_view("LRBand", 8, "LR", 4)
    try:
        handovers = _handover_links(view, "LR")
        assert len(handovers) == 1, "one hand-over between two bands"
        link = handovers[0]
        assert view._rbd_ref.link_grips == []
        assert view._route_grips == {}
        start = link._from.mapFromScene(link._p0)
        end = link._to.mapFromScene(link._p3)
        assert abs(start.y() - BLOCK_H) < 1.0
        assert abs(start.x() - BLOCK_W / 2) < 1.0
        assert abs(end.y()) < 1.0 and abs(end.x() - BLOCK_W / 2) < 1.0
        # stub, an orthogonal corner if the two points differ, run, stub
        assert 4 <= len(_path_points(link)) <= 6
        for a, b in itertools.pairwise(_path_points(link)):
            assert (abs(a[0] - b[0]) < 0.5
                    or abs(a[1] - b[1]) < 0.5), (a, b)
        for item in view._block_items.values():
            if item in (link._from, link._to):
                continue
            assert not link.collidesWithItem(item), item
        for other in _block_links(view):
            if other is not link:
                assert len(_path_points(other)) == 2
    finally:
        _reset_flow()


def test_vertical_band_handover_is_pinned_beside_the_bands():
    """A wrapped TB band leaves by the right side and enters the next
    band's first block by its left side."""
    from raptor.gui.ui.diagram_common import BLOCK_H, BLOCK_W
    view = _chain_view("TBBand", 6, "TB", 3)
    try:
        handovers = _handover_links(view, "TB")
        assert handovers, "wrapped bands should draw a hand-over"
        assert view._rbd_ref.link_grips == []
        for link in handovers:
            start = link._from.mapFromScene(link._p0)
            end = link._to.mapFromScene(link._p3)
            assert abs(start.x() - BLOCK_W) < 1.0
            assert abs(start.y() - BLOCK_H / 2) < 1.0
            assert abs(end.x()) < 1.0 and abs(end.y() - BLOCK_H / 2) < 1.0
            for item in view._block_items.values():
                if item in (link._from, link._to):
                    continue
                assert not link.collidesWithItem(item), item
    finally:
        _reset_flow()


def test_hand_over_routing_survives_a_reopen_without_saved_points(tmp_path):
    from raptor.core.fileio.model_file import load_model_file
    from raptor.core.fileio.rbds import save_rbds
    from raptor.gui.ui.diagram import DiagramView
    view = _chain_view("Reopen", 8, "LR", 4)
    try:
        link = _handover_links(view, "LR")[0]
        before = _path_points(link)
        path = tmp_path / "bands.rbds"
        save_rbds(view._rbd_ref, str(path))
        reopened = DiagramView()
        reopened.load_rbd(load_model_file(str(path)))
        assert reopened._rbd_ref.link_grips == []
        again = next(lk for lk in reopened._links
                     if lk._link_num == link._link_num)
        for (x0, y0), (x1, y1) in zip(before, _path_points(again)):
            assert abs(x0 - x1) < 1.0 and abs(y0 - y1) < 1.0
        assert len(_path_points(again)) == len(before)
    finally:
        _reset_flow()


def test_auto_layout_never_creates_routing_points_for_hand_overs():
    view = _chain_view("Redo", 8, "LR", 4)
    try:
        assert view._rbd_ref.link_grips == []
        view.auto_layout(direction="LR", max_columns=4)
        assert view._rbd_ref.link_grips == []
        assert view._route_grips == {}
        assert len(_handover_links(view, "LR")) == 1
        assert 4 <= len(_path_points(_handover_links(view, "LR")[0])) <= 6
    finally:
        _reset_flow()


def test_automatic_snake_wrap_uses_no_saved_routing_points():
    """Automatic wrapping's short band transitions stay geometric too."""
    view = _chain_view("Snake", 60, "LR", None)
    try:
        assert view._rbd_ref.link_grips == []
        assert view._route_grips == {}
        # The wrapped transitions are vertical straight runs down the
        # band edge, not diagonal lines across the page.
        vertical = [l for l in _block_links(view)
                    if abs(l._from.scenePos().x() - l._to.scenePos().x()) < 1.0]
        assert vertical
        for link in vertical:
            pts = _path_points(link)
            assert len(pts) == 2
            assert abs(pts[0][0] - pts[-1][0]) < 0.5
    finally:
        _reset_flow()


def test_deleted_routing_point_is_not_recreated_by_auto_layout():
    """A routing point the user deleted must not come back after Auto
    Layout, while Undo/Redo still restore/delete the user's own point."""
    from PySide6.QtCore import QPointF
    view = _chain_view("Deleted", 8, "LR", 4)
    try:
        link = _handover_links(view, "LR")[0]
        grip = view.insert_routing_node(
            link._link_num, *view._vt.to_model(*(link.line().center().x(),
                                                link.line().center().y())))
        assert grip is not None
        grip.setPos(grip.pos() + QPointF(20.0, 10.0))
        assert len(view._rbd_ref.link_grips) == 1
        view.delete_route_grip(grip)
        assert view._rbd_ref.link_grips == []
        view._stack.undo()
        assert len(view._rbd_ref.link_grips) == 1
        view._stack.redo()
        assert view._rbd_ref.link_grips == []
        view.auto_layout(direction="LR", max_columns=4)
        assert view._rbd_ref.link_grips == []
        assert view._route_grips == {}
        assert all(not l.grip_items() for l in view._links)
        # The geometric hand-over is still drawn (without removable dots).
        hs = _handover_links(view, "LR")
        assert len(hs) == 1
        assert 4 <= len(_path_points(hs[0])) <= 6
    finally:
        _reset_flow()


def test_handover_sides_follow_the_flow_direction():
    from raptor.core.fileio.band_handover import handover_sides
    behind = ((500.0, 0.0), (0.0, 120.0))
    assert handover_sides(*behind, "LR") == ("bottom", "top")
    assert handover_sides((0.0, 0.0), (80.0, 0.0), "LR") is None
    assert handover_sides((0.0, 500.0), (150.0, 0.0),
                          "TB") == ("right", "left")
    assert handover_sides(*behind, "auto") is None


def test_legacy_saved_hand_over_grips_are_discarded(tmp_path):
    """Older files saved the auto-generated hand-over points as routing
    grips. Loading drops them and the band hand-over is still drawn."""
    from raptor.core.fileio.model_file import load_model_file
    from raptor.core.fileio.rbds import save_rbds
    from raptor.gui.ui.diagram import DiagramView
    view = _chain_view("LegacyGrips", 8, "LR", 4)
    try:
        link = _handover_links(view, "LR")[0]
        view._rbd_ref.link_grips.extend([
            {"kind": "route_grip", "id": 900, "parent": 0,
             "link": link._link_num, "x": link._p0.x(),
             "y": link._p0.y() + 14.0, "active": True, "handover": True},
            {"kind": "route_grip", "id": 901, "parent": 0,
             "link": link._link_num, "x": link._p3.x(),
             "y": link._p3.y() - 14.0, "active": True, "handover": True},
        ])
        path = tmp_path / "legacy.rbds"
        save_rbds(view._rbd_ref, str(path))
        loaded = load_model_file(str(path))
        assert loaded.link_grips == []
        reopened = DiagramView()
        reopened.load_rbd(loaded)
        assert reopened._route_grips == {}
        again = next(lk for lk in reopened._links
                     if lk._link_num == link._link_num)
        assert len(_path_points(again)) == len(_path_points(link))
    finally:
        _reset_flow()


def test_flow_pitch_is_a_whole_number_of_grid_steps():
    """A pitch that is not a multiple of the grid made the gaps alternate
    (3.75, 3.75, 5.0 ...) once positions were snapped."""
    from raptor.api.build import build_from_spec
    from itertools import pairwise
    from raptor.core.fileio.legacy_layout import GRID, normalize_legacy_layout
    blocks = []
    nodes = [{"name": "Start", "type": 1, "n": 0, "out": 1},
             {"name": "End", "type": 3, "n": 1, "out": 0}]
    links = [{"from": "Start", "to": "S1"}]
    prev = "Start"
    for s in range(1, 7):
        nodes += [{"name": f"S{s}", "type": 2, "n": 1, "out": 3, "k": 1},
                  {"name": f"J{s}", "type": 2, "n": 3, "out": 1, "k": 2}]
        if s > 1:
            links.append({"from": prev, "to": f"S{s}"})
        for i in range(3):
            blocks.append({"name": f"S{s}_B{i}"})
            links += [{"from": f"S{s}", "to": f"S{s}_B{i}"},
                      {"from": f"S{s}_B{i}", "to": f"J{s}"}]
        prev = f"J{s}"
    links.append({"from": prev, "to": "End"})
    rbd = build_from_spec({"blocks": blocks, "nodes": nodes, "links": links},
                          auto_layout=False)
    normalize_legacy_layout(rbd, force=True, direction="TB")
    rows = {r.get("Name") or r.get("blockName"): r
            for r in rbd.section("BLOCK_DATA").rows
            if str(r.get("ID")) != "0"}
    ys = [float(rows[f"S{s}_B1"]["yPos"]) for s in range(1, 7)]
    gaps = {round(abs(b - a), 4) for a, b in pairwise(ys)}
    assert len(gaps) == 1, f"uneven stage pitch: {sorted(gaps)}"
    assert all(abs(g / GRID - round(g / GRID)) < 1e-6 for g in gaps)


# -- branch order (graphics user testing, Finding 15) -------------------
# Parallel branches used to be stacked bottom-up: the cross offsets grew
# with id order, and stored y increases upward, so Block1 of a k-of-N
# template was drawn at the bottom. The first-declared branch must come
# first in reading order: top of a vertical stack (LR/RL), left of a
# horizontal row (TB/BT).

import pytest  # noqa: E402


def _fan(n: int):
    start, split, vote, end = (("node", i) for i in range(1, 5))
    blocks = [("block", i) for i in range(1, n + 1)]
    edges = ([(start, split)] + [(split, b) for b in blocks]
             + [(b, vote) for b in blocks] + [(vote, end)])
    return [start, split, vote, end, *blocks], edges, start, end, blocks


@pytest.mark.parametrize("direction", ["LR", "RL"])
def test_branches_stack_top_down_in_declaration_order(direction):
    members, edges, start, end, blocks = _fan(4)
    pos = layout_container_positions(members, edges, [start], pins={end},
                                     direction=direction)
    ys = [pos[b][1] for b in blocks]       # stored y grows upward
    assert ys == sorted(ys, reverse=True) and len(set(ys)) == 4


@pytest.mark.parametrize("direction", ["TB", "BT"])
def test_branches_run_left_to_right_in_declaration_order(direction):
    members, edges, start, end, blocks = _fan(4)
    pos = layout_container_positions(members, edges, [start], pins={end},
                                     direction=direction)
    xs = [pos[b][0] for b in blocks]
    assert xs == sorted(xs) and len(set(xs)) == 4


def test_k_of_n_template_draws_block1_at_the_top():
    from raptor.api.build import template_spec
    rbd = template_spec("k_of_n", n=4, k=2)
    y = {r["blockName"]: float(r["yPos"]) for r in rbd.section("BLOCK_DATA").rows
         if str(r.get("ID")) != "0"}
    assert y["Block1"] > y["Block2"] > y["Block3"] > y["Block4"]


@pytest.mark.parametrize("routing", ["straight", "orthogonal"])
def test_a_wide_fan_meets_every_branch_on_its_flow_sides(routing):
    """Hexa1's six arms sit between a split node and a 5-of-6 node. After
    Auto Layout (an explicit left-to-right flow) the steep links to the
    outer arms used to meet those blocks on their top/bottom edges and cut
    across the neighbouring arms (with orthogonal routing, a second outer
    bus made the fan look like two groups); every arm link now enters on
    the left and leaves on the right, like the inner ones."""
    from pathlib import Path

    from PySide6.QtWidgets import QApplication
    from raptor.core.fileio.model_file import load_model_file
    from raptor.gui.ui.diagram import DiagramView
    from raptor.gui.ui.diagram_common import BLOCK_W
    from raptor.gui.ui.diagram_items import set_flow_direction
    from raptor.gui.ui.diagram_link_items import (
        link_routing, set_link_routing,
    )
    QApplication.instance() or QApplication([])
    before = link_routing()
    set_link_routing(routing)
    path = Path(__file__).resolve().parents[2] / "new_docs/models/Hexa1.rbds"
    view = DiagramView()
    view.load_rbd(load_model_file(str(path)))
    try:
        view.auto_layout(direction="LR")
        blocks = {id(it) for it in view._block_items.values()}
        checked = 0
        for link in view._links:
            if id(link._to) in blocks and id(link._from) not in blocks:
                end = link._to.mapFromScene(link._p3)
                assert abs(end.x()) < 1.0, end            # left edge
                checked += 1
            if id(link._from) in blocks and id(link._to) not in blocks:
                start = link._from.mapFromScene(link._p0)
                assert abs(start.x() - BLOCK_W) < 1.0, start  # right edge
                checked += 1
        assert checked >= 12
    finally:
        set_flow_direction("auto")
        set_link_routing(before)
