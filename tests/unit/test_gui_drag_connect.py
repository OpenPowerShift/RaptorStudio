"""Dragging an unconnected element onto a link or a block connects it (#642).

With the Select tool, one element with no links, dropped on a link, is
spliced in series; dropped on a block it is put in parallel. The Add
tools' hover halo shows what will happen. Everything else moves as before.
"""
from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from raptor.api.build import build_from_spec
from raptor.core.fileio.builder import validate
from raptor.gui.ui.diagram import DiagramView, _BlockItem, _LinkItem


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _reset_flow():
    from raptor.gui.ui.diagram_items import set_flow_direction
    set_flow_direction("auto")
    yield
    set_flow_direction("auto")


def _chain_spec() -> dict:
    return {
        "name": "DragConnect",
        "blocks": [{"name": "A"}, {"name": "B"}],
        "nodes": [{"id": 1, "name": "Start", "type": "start"},
                  {"id": 2, "name": "End", "type": "end"}],
        "links": [{"from": "Start", "to": "A"},
                  {"from": "A", "to": "B"},
                  {"from": "B", "to": "End"}],
        "system": {"term_condition": 100, "num_runs": 1},
    }


def _view() -> DiagramView:
    view = DiagramView()
    view.load_rbd(build_from_spec(_chain_spec(), auto_layout=True))
    view.resize(1100, 800)
    view.show()
    view.messages = []
    view.status_message_sink = view.messages.append
    return view


def _block(view: DiagramView, name: str) -> _BlockItem:
    bid = next(i for i, b in view.blocks.items() if b.name == name)
    return view._block_items[bid]


def _centre(item) -> QPointF:
    return _LinkItem._true_centre(item)


def _link_between(view: DiagramView, a, b) -> _LinkItem:
    return next(link for link in view._links
                if link._from is a and link._to is b)


def _loose(view: DiagramView, kind: str = "block"):
    """An unconnected element below A, inside the visible area."""
    below = _centre(_block(view, "A")) + QPointF(0.0, 180.0)
    mx, my = view.scene_to_model(below)
    if kind == "block":
        oid = view.add_block("Loose", mx, my)
        item = view._block_items[oid]
    elif kind == "node":
        oid = view.add_node("Loose_N", mx, my)
        item = view._node_items[oid]
    elif kind == "event":
        oid = view.add_event("P=0.5", mx, my)
        item = view._event_items[oid]
    else:
        oid = view.add_hierarchy("Loose_H", mx, my)
        item = view._hier_items[oid]
    view._stack.clear()
    view._scene.clearSelection()
    return oid, item


def _link_set(view: DiagramView) -> set[tuple[str, str, str, str]]:
    return {(r["FromType"], r["FromID"], r["ToType"], r["ToID"])
            for r in view._rbd_ref.sections["LINK_DATA"].rows}


def _positions(view: DiagramView) -> dict:
    return {key: (round(it.scenePos().x(), 2), round(it.scenePos().y(), 2))
            for key, it in view._level_items().items()}


def _snapshot(view: DiagramView):
    return _positions(view), _link_set(view)


def _errors(view: DiagramView) -> set[str]:
    view.sync_model_positions()
    return {msg for msg in validate(view._rbd_ref) if msg.startswith("ERROR")}


def _assert_valid(view: DiagramView, allowed: set[str] | None = None) -> None:
    """No structural errors (beyond `allowed`, those before the drop: a new
    hierarchy is empty, and its Out marker has no link in yet)."""
    assert _errors(view) - (allowed or set()) == set()
    rows = [(r["FromType"], r["FromID"], r["ToType"], r["ToID"])
            for r in view._rbd_ref.sections["LINK_DATA"].rows]
    assert len(rows) == len(set(rows)), "duplicate links"


def _vp(view: DiagramView, scene_pos: QPointF) -> QPoint:
    return view.mapFromScene(scene_pos)


def _press(view, scene_pos: QPointF, modifier=Qt.KeyboardModifier.NoModifier):
    QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, modifier,
                     _vp(view, scene_pos))


def _move_to(view, start: QPointF, end: QPointF, steps: int = 8) -> None:
    p0, p1 = _vp(view, start), _vp(view, end)
    for s in range(1, steps + 1):
        QTest.mouseMove(view.viewport(), p0 + (p1 - p0) * s / steps)


def _release(view, scene_pos: QPointF) -> None:
    QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton,
                       Qt.KeyboardModifier.NoModifier, _vp(view, scene_pos))
    QApplication.processEvents()


def _drag(view, item, end: QPointF) -> None:
    start = _centre(item)
    _press(view, start)
    _move_to(view, start, end)
    _release(view, end)


def _link_mid(link: _LinkItem) -> QPointF:
    return link.path().pointAtPercent(0.5)


# -- series --------------------------------------------------------------------

@pytest.mark.parametrize("kind,ref,table", [
    ("block", "Block", "_block_items"),
    ("node", "Node", "_node_items"),
    ("event", "Event", "_event_items"),
    ("hier", "Hier", "_hier_items"),
])
def test_dropping_on_a_link_splices_it_in_series(qapp, kind, ref, table):
    view = _view()
    a, b = _block(view, "A"), _block(view, "B")
    oid, item = _loose(view, kind)
    counts = (len(view.blocks), len(view.events), len(view.hiers))
    errors_before = _errors(view)
    link = _link_between(view, a, b)
    b_before = b.scenePos()

    _drag(view, item, _link_mid(link))

    links = _link_set(view)
    assert ("Block", str(a._block_id), ref, str(oid)) in links
    assert (ref, str(oid), "Block", str(b._block_id)) in links
    assert ("Block", str(a._block_id), "Block", str(b._block_id)) not in links
    # The same element, not a copy.
    assert getattr(view, table)[oid] is item
    assert (len(view.blocks), len(view.events), len(view.hiers)) == counts
    # It sits on the line between A and B, and B made room.
    centre = _centre(item)
    assert _centre(a).x() < centre.x() < _centre(b).x()
    assert centre.y() == pytest.approx(_centre(a).y(), abs=1.0)
    assert b.scenePos().x() > b_before.x()
    assert any("inserted on" in m for m in view.messages)
    assert view._insert_hover_link is None and view._insert_halos == []
    _assert_valid(view, errors_before)


def test_the_dragged_block_keeps_its_name_and_settings(qapp):
    view = _view()
    a, b = _block(view, "A"), _block(view, "B")
    oid, item = _loose(view)
    block = view.blocks[oid]
    name, distro = block.name, block.fail_distro

    _drag(view, item, _link_mid(_link_between(view, a, b)))

    assert view.blocks[oid].name == name
    assert view.blocks[oid].fail_distro == distro
    assert view._block_items[oid].isSelected()


def test_hover_shows_the_halo_during_the_drag_and_clears_after(qapp):
    view = _view()
    a, b = _block(view, "A"), _block(view, "B")
    _oid, item = _loose(view)
    link = _link_between(view, a, b)
    start, end = _centre(item), _link_mid(link)

    _press(view, start)
    _move_to(view, start, end)
    assert view._insert_hover_link is link
    assert view._insert_hover_state == "allowed"
    assert link._insert_highlight == "allowed"
    assert any(m.startswith("Insert Block on") and "release to place" in m
               for m in view.messages)
    # Off the link again: the halo goes.
    empty = start + QPointF(-150.0, 120.0)
    _move_to(view, end, empty)
    assert view._insert_hover_link is None
    assert link._insert_highlight is None
    # Back on, then a drop: cleared after the release.
    _move_to(view, empty, end)
    assert view._insert_hover_link is link
    _release(view, end)
    assert view._insert_hover_link is None
    assert view._insert_halos == []
    assert link._insert_highlight is None or not link.scene()


# -- parallel ------------------------------------------------------------------

def test_dropping_on_a_block_puts_it_in_parallel(qapp):
    view = _view()
    a, b = _block(view, "A"), _block(view, "B")
    oid, item = _loose(view)
    nodes_before = set(view.nodes)

    start, end = _centre(item), _centre(a)
    _press(view, start)
    _move_to(view, start, end)
    assert view._insert_hover_link is a
    assert view._insert_hover_state == "allowed"
    assert view._insert_halo is not None
    _release(view, end)

    added = set(view.nodes) - nodes_before
    assert len(added) == 2
    split, join = sorted(added)
    links = _link_set(view)
    assert ("Node", str(split), "Block", str(oid)) in links
    assert ("Block", str(oid), "Node", str(join)) in links
    assert ("Node", str(split), "Block", str(a._block_id)) in links
    assert ("Block", str(a._block_id), "Node", str(join)) in links
    assert ("Node", str(join), "Block", str(b._block_id)) in links
    assert len(view.blocks) == 3
    assert view._block_items[oid] is item
    # Laid out as a branch beside A, not on top of it.
    assert not item.sceneBoundingRect().intersects(
        a.sceneBoundingRect())
    assert view._insert_hover_link is None and view._insert_halos == []
    _assert_valid(view)


def test_an_event_dropped_on_a_block_goes_in_parallel(qapp):
    view = _view()
    a = _block(view, "A")
    oid, item = _loose(view, "event")
    _drag(view, item, _centre(a))
    links = _link_set(view)
    assert any(r == ("Event", str(oid), "Node", r[3]) for r in links)
    assert any(r[2:] == ("Event", str(oid)) for r in links)
    _assert_valid(view)


# -- refused and empty targets ---------------------------------------------------

def test_a_refused_target_only_moves_and_says_why(qapp):
    view = _view()
    b = _block(view, "B")
    other_oid, other = _loose(view)
    # A second loose block: dropping on it is refused (it has no links).
    far = _centre(b) + QPointF(0.0, 180.0)
    mx, my = view.scene_to_model(far)
    target_id = view.add_block("Target", mx, my)
    target = view._block_items[target_id]
    view._stack.clear()
    links_before = _link_set(view)
    start, end = _centre(other), _centre(target)

    _press(view, start)
    _move_to(view, start, end)
    assert view._insert_hover_link is target
    assert view._insert_hover_state == "blocked"
    _release(view, end)

    assert _link_set(view) == links_before
    assert other.scenePos() != QPointF(start.x(), start.y())
    assert view.messages[-1].startswith(
        "Cannot add Block in parallel with Target:")
    assert view._insert_halos == []
    view._stack.undo()
    assert _centre(other) == start
    assert other_oid in view.blocks


def test_a_drop_on_empty_canvas_only_moves(qapp):
    view = _view()
    _oid, item = _loose(view)
    links_before = _link_set(view)
    start = _centre(item)
    end = start + QPointF(-120.0, 60.0)

    _drag(view, item, end)

    assert _link_set(view) == links_before
    assert _centre(item) != start
    assert view._stack.count() == 1
    view._stack.undo()
    assert _centre(item) == start


def test_a_small_drag_on_its_own_spot_does_not_rewire(qapp):
    view = _view()
    _oid, item = _loose(view)
    links_before = _link_set(view)
    start = _centre(item)
    _drag(view, item, start + QPointF(3.0, 3.0))
    assert _link_set(view) == links_before


# -- undo ------------------------------------------------------------------------

@pytest.mark.parametrize("on", ["link", "block"])
def test_one_undo_restores_positions_and_links_and_redo_reapplies(qapp, on):
    view = _view()
    a, b = _block(view, "A"), _block(view, "B")
    _oid, item = _loose(view)
    before = _snapshot(view)
    end = _link_mid(_link_between(view, a, b)) if on == "link" \
        else _centre(a)

    _drag(view, item, end)
    after = _snapshot(view)
    assert after != before
    assert view._stack.count() == 1

    view._stack.undo()
    assert _snapshot(view) == before
    view._stack.redo()
    assert _snapshot(view) == after
    _assert_valid(view)


# -- what keeps the old behaviour ------------------------------------------------

def test_a_connected_block_dragged_onto_a_link_is_not_rewired(qapp):
    view = _view()
    a, b = _block(view, "A"), _block(view, "B")
    links_before = _link_set(view)
    start_link = next(link for link in view._links if link._to is a)
    # Drag B back onto the Start -> A link.
    start = _centre(b)
    _press(view, start)
    _move_to(view, start, _link_mid(start_link))
    assert view._insert_hover_link is None
    _release(view, _link_mid(start_link))
    assert _link_set(view) == links_before


def test_a_multi_selection_drag_is_not_rewired(qapp):
    view = _view()
    a, b = _block(view, "A"), _block(view, "B")
    _oid, item = _loose(view)
    mx, my = view.scene_to_model(_centre(item) + QPointF(130.0, 0.0))
    second = view._block_items[view.add_block("Second", mx, my)]
    view._stack.clear()
    item.setSelected(True)
    second.setSelected(True)
    links_before = _link_set(view)
    start, end = _centre(item), _link_mid(_link_between(view, a, b))

    _press(view, start)
    _move_to(view, start, end)
    assert view._insert_hover_link is None
    _release(view, end)

    assert _link_set(view) == links_before


def test_the_add_tool_still_creates_a_new_element(qapp):
    view = _view()
    a, b = _block(view, "A"), _block(view, "B")
    _oid, _item = _loose(view)
    created = []
    view.element_created.connect(lambda kind, oid: created.append(oid))
    view.tool_mode = "add_block"
    blocks_before = set(view.blocks)
    view.insert_element_on_link("block", _link_between(view, a, b)._link_num)
    assert len(set(view.blocks) - blocks_before) == 1
    assert created == list(set(view.blocks) - blocks_before)


def test_a_free_node_dropped_on_a_block_only_moves(qapp):
    """A node is a junction: there is no parallel branch to make, so a
    drop on a block promises nothing and only moves the node."""
    view = _view()
    a = _block(view, "A")
    _oid, node = _loose(view, "node")
    links_before = _link_set(view)
    start, end = _centre(node), _centre(a) + QPointF(0.0, 4.0)
    _press(view, start)
    _move_to(view, start, end)
    assert view._insert_hover_link is None
    _release(view, end)
    assert _link_set(view) == links_before


def test_one_undo_takes_a_dropped_node_back_off_the_link(qapp):
    view = _view()
    a, b = _block(view, "A"), _block(view, "B")
    oid, node = _loose(view, "node")
    before = _snapshot(view)
    _drag(view, node, _link_mid(_link_between(view, a, b)))
    assert ("Node", str(oid), "Block", str(b._block_id)) in _link_set(view)
    view._stack.undo()
    assert _snapshot(view) == before
    view._stack.redo()
    assert ("Block", str(a._block_id), "Node", str(oid)) in _link_set(view)


def test_a_block_dropped_on_a_hierarchy_still_moves_into_it(qapp):
    view = _view()
    a, b = _block(view, "A"), _block(view, "B")
    hid = view.insert_element_on_link(
        "hier", _link_between(view, a, b)._link_num)
    oval = view._hier_items[hid]
    oid, item = _loose(view)
    start, end = _centre(item), _centre(oval)
    _press(view, start)
    _move_to(view, start, end)
    assert view._insert_hover_link is None
    _release(view, end)
    assert oid not in view._block_items      # now one level down
    row = next(r for r in view._rbd_ref.sections["BLOCK_DATA"].rows
               if r["ID"] == str(oid))
    assert row["ParentId"] == str(hid)


@pytest.mark.parametrize("style", ["straight", "angled", "orthogonal"])
@pytest.mark.parametrize("kind", ["block", "node", "event"])
def test_a_link_holds_still_for_the_element_dragged_onto_it(qapp, style, kind):
    """The router found a way round the dragged element, so the link moved
    out from under it and the drop did nothing."""
    from raptor.gui.ui.diagram_items import set_link_routing
    set_link_routing(style)
    view = _view()
    a, b = _block(view, "A"), _block(view, "B")
    b.setPos(b.scenePos() + QPointF(200.0, 0.0))      # room for a way round
    view.reroute_links()
    _oid, item = _loose(view, kind)
    link = _link_between(view, a, b)
    before, middle = link.path(), _link_mid(link)
    _press(view, _centre(item))
    _move_to(view, _centre(item), middle)
    assert link.path() == before
    assert view._insert_hover_link is link
    _release(view, middle)
    assert any("inserted on" in m for m in view.messages)
