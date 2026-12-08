"""The 2026-12-08 GUI polish sweep: one regression test per behaviour.

Each test names the user-visible failure it locks in, so a later
simplification that reintroduces one is caught here rather than in a
manual pass.
"""
from __future__ import annotations

import itertools
import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from raptor.api import build  # noqa: E402
from raptor.api.annotations import place_annotation  # noqa: E402
from raptor.core.fileio.rbd import load_rbd  # noqa: E402
from raptor.gui.ui import settings  # noqa: E402
from raptor.gui.ui.diagram import DiagramView  # noqa: E402
from raptor.gui.ui.main_window import MainWindow  # noqa: E402
from raptor.gui.ui.select_elements import SelectElementsDialog  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
TWO_BLOCKS = ROOT / "tests" / "golden" / "TwoBlockRedundancy" / "input.rbd"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp):
    settings.set_value("startup/show_start_page", False)
    w = MainWindow()
    w._load_into_app(load_rbd(str(TWO_BLOCKS)), str(TWO_BLOCKS))
    QApplication.processEvents()
    yield w
    w._dirty = False
    w.close()


@pytest.fixture
def view(win):
    return win._diagram_dock.view


def _spec(n: int = 6) -> dict:
    return {
        "name": "Chain",
        "blocks": [{"name": f"B{i}"} for i in range(n)],
        "nodes": [{"id": 1, "name": "Start", "type": "start"},
                  {"id": 2, "name": "End", "type": "end"}],
        "links": ([{"from": "Start", "to": "B0"}]
                  + [{"from": f"B{i}", "to": f"B{i + 1}"}
                     for i in range(n - 1)]
                  + [{"from": f"B{n - 1}", "to": "End"}]),
        "system": {"term_condition": 100, "num_runs": 1},
    }


def _chain_view(n: int = 6) -> DiagramView:
    v = DiagramView()
    v.load_rbd(build.build_from_spec(_spec(n), auto_layout=False))
    return v


def test_seed_option_reads_fixed_raptor_7(win):
    assert win._run_panel._seed_mode.itemText(0) == "Fixed (Raptor 7)"


def test_explorer_rows_carry_their_kind_icon(win):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QTreeWidgetItemIterator
    explorer = win._explorer
    seen = {}
    it = QTreeWidgetItemIterator(explorer._tree)
    while it.value() is not None:
        item = it.value()
        role = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(role, str) and ":" in role:
            seen.setdefault(role.split(":", 1)[0], item.icon(0).isNull())
        it += 1
    assert seen, "the explorer listed no elements"
    assert not any(seen.values()), f"missing icons: {seen}"


def test_recent_file_copy_actions_reach_the_clipboard(win):
    QApplication.clipboard().clear()
    win._copy_recent_file_path(str(TWO_BLOCKS))
    assert QApplication.clipboard().text() == str(TWO_BLOCKS)
    QApplication.clipboard().clear()
    win._copy_recent_folder_path(str(TWO_BLOCKS))
    assert QApplication.clipboard().text() == str(TWO_BLOCKS.parent)


def test_copy_path_commands_are_in_the_command_palette_table():
    from raptor.gui.command_table import COMMANDS
    ids = {spec.id for spec in COMMANDS}
    assert {"file.copy_path", "file.copy_folder"} <= ids


def test_select_elements_shows_a_tick_list_and_returns_ticked_rows(qapp):
    elements = [
        {"kind": "block", "id": 1, "name": "Pump_A", "parent": 0},
        {"kind": "block", "id": 2, "name": "Pump_B", "parent": 0},
        {"kind": "event", "id": 3, "name": "Storm", "parent": 0},
    ]
    dlg = SelectElementsDialog(None, elements, [])
    assert dlg.list.topLevelItemCount() == 3
    assert {m["id"] for m in dlg.selected()} == {1, 2, 3}
    from PySide6.QtCore import Qt
    dlg.list.topLevelItem(1).setCheckState(0, Qt.CheckState.Unchecked)
    assert {m["id"] for m in dlg.selected()} == {1, 3}
    assert dlg.width() >= 560


def test_single_selection_auto_layouts_the_whole_level(view):
    seen = []
    view.status_message_sink = seen.append
    bid = next(b for b in view.blocks if b != 0)
    view._block_items[bid].setSelected(True)
    view.auto_layout()
    QApplication.processEvents()
    assert not any("only the 1 selected" in message for message in seen)
    assert any("only the" not in message for message in seen) or not seen


def test_duplicate_moves_one_block_step_not_one_model_hundred(view):
    bid = next(b for b in view.blocks if b != 0)
    old = view.blocks[bid]
    old_xy = (old.x_position, old.y_position)
    view._block_items[bid].setSelected(True)
    view.duplicate_selection()
    QApplication.processEvents()
    new = next(block for new_id, block in view.blocks.items()
               if new_id not in (0, bid)
               and abs(block.x_position - old_xy[0]) < 20
               and abs(block.y_position - old_xy[1]) < 20)
    dx = new.x_position - old_xy[0]
    dy = old_xy[1] - new.y_position
    assert dx > 0 and dy > 0
    assert dx / 1.25 == pytest.approx(round(dx / 1.25), abs=1e-6)
    assert dy / 1.25 == pytest.approx(round(dy / 1.25), abs=1e-6)


def test_auto_layout_wraps_a_long_flow_into_bands():
    v = _chain_view(20)
    v.auto_layout()
    QApplication.processEvents()
    points = [(item.scenePos().x(), item.scenePos().y())
              for item in v._block_items.values()]
    assert len(set(points)) == len(points), "two blocks share a position"
    rows = {round(y) for _x, y in points}
    assert len(rows) > 1, "a 20-step flow stayed on one row"


def test_auto_layout_undo_restores_route_points_in_route_order():
    v = _chain_view(4)
    link = next(item for item in v._links if item._link_num)
    points = [(link._p0.x(), link._p0.y()),
              (link._p0.x(), link._p0.y() + 40.0),
              (link._p0.x() + 30.0, link._p0.y() + 40.0)]
    for i, (x, y) in enumerate(points):
        entry = {"kind": "route_grip", "id": 100 + i, "parent": 0,
                 "link": link._link_num, "x": x, "y": y, "active": True}
        v._stack.push(__import__(
            "raptor.gui.ui.diagram_commands",
            fromlist=["RouteGripCmd"]).RouteGripCmd(v, entry, add=True))
    QApplication.processEvents()
    before = [(link.path().elementAt(i).x, link.path().elementAt(i).y)
              for i in range(link.path().elementCount())]
    v.auto_layout()
    QApplication.processEvents()
    v._stack.undo()
    QApplication.processEvents()
    link = next(item for item in v._links
                if item._link_num == link._link_num)
    after = [(link.path().elementAt(i).x, link.path().elementAt(i).y)
             for i in range(link.path().elementCount())]
    assert after == before


def test_shape_caption_is_clickable_while_unselected(qapp):
    from raptor.gui.ui.diagram_annotations import _AnnoRect
    item = _AnnoRect(1, 0, {"text": "Caption", "w": 120, "h": 70},
                     None, 0, 0, 120, 70)
    QApplication.processEvents()
    centre = item._caption_box().center()
    assert item.shape().contains(centre)
    assert not item.isSelected()


def test_deleting_a_block_deletes_its_anchored_annotation(win, view):
    bid = next(b for b in view.blocks if b != 0)
    place_annotation(win._rbd, kind="text", text="note",
                     adjacent_to=f"block:{bid}")
    win._load_into_app(win._rbd, str(TWO_BLOCKS))
    QApplication.processEvents()
    view = win._diagram_dock.view
    assert view.annotations
    view._block_items[bid].setSelected(True)
    view.delete_selected()
    QApplication.processEvents()
    assert not view.annotations
    view._stack.undo()
    QApplication.processEvents()
    assert view.annotations


def test_rebuild_keeps_the_users_zoom(view):
    view.set_zoom_percent(180)
    QApplication.processEvents()
    before = view.transform().m11()
    view._rebuild_scene(keep_view=True)
    QApplication.processEvents()
    assert view.transform().m11() == pytest.approx(before)


def test_ribbon_coverage_counts_sub_pixel_outages_as_their_share():
    from raptor.gui.ui.chart_widget import _ribbon_coverage
    # 100 columns over 100 years: a 0.1-year outage is 0.1 % of a column,
    # not a whole red pixel (which used to make the row look down).
    cov = _ribbon_coverage([[50.0, 50.1]], 100, 0.0, 100.0)
    assert sum(cov) == pytest.approx(0.1)
    assert max(cov) < 0.2


def test_collapse_includes_the_join_that_closes_two_outgoing_links(
        qapp, monkeypatch):
    from raptor.gui.ui import msgbox
    warnings: list[str] = []
    monkeypatch.setattr(msgbox, "warning",
                        lambda _p, _t, text, *a, **k: warnings.append(text))
    spec = {
        "name": "SplitJoin",
        "blocks": [{"name": "A"}, {"name": "B"}],
        "nodes": [{"id": 1, "name": "Start", "type": "start"},
                  {"id": 2, "name": "Split"},
                  {"id": 3, "name": "Join"},
                  {"id": 4, "name": "End", "type": "end"}],
        "links": [{"from": "Start", "to": "Split"},
                  {"from": "Split", "to": "A"},
                  {"from": "Split", "to": "B"},
                  {"from": "A", "to": "Join"},
                  {"from": "B", "to": "Join"},
                  {"from": "Join", "to": "End"}],
        "system": {"term_condition": 100, "num_runs": 1},
    }
    v = DiagramView()
    v.load_rbd(build.build_from_spec(spec, auto_layout=False))
    by_name = {b.name: bid for bid, b in v.blocks.items()}
    for name in ("A", "B"):
        v._block_items[by_name[name]].setSelected(True)
    node_names = {n.node_name: nid for nid, n in v.nodes.items()}
    v._node_items[node_names["Split"]].setSelected(True)
    hid = v.collapse_selection()
    assert hid is not None, warnings

def test_dragging_a_routing_point_stays_orthogonal(qapp):
    from PySide6.QtCore import QPointF
    v = _chain_view(4)
    link = next(item for item in v._links if item._link_num)
    start, end = link._p0, link._p3
    mid = QPointF((start.x() + end.x()) / 2.0,
                  (start.y() + end.y()) / 2.0)
    grip = v.insert_routing_node(link._link_num,
                                 *v.scene_to_model(mid))
    assert grip is not None
    grip.setPos(grip.pos().x(), grip.pos().y() + 40.0)
    QApplication.processEvents()
    path = link.path()
    points = [(path.elementAt(i).x, path.elementAt(i).y)
              for i in range(path.elementCount())]
    # A dog-leg is a right-angled detour; the old route turned the whole
    # link into a diagonal through the grip.
    assert len(points) > 2
    for a, b in itertools.pairwise(points):
        assert abs(a[0] - b[0]) < 0.5 or abs(a[1] - b[1]) < 0.5, (a, b)


def test_new_hierarchy_wraps_the_selection_and_undoes(win, view, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    monkeypatch.setattr(QInputDialog, "getText",
                        staticmethod(lambda *a, **k: ("Grouped", True)))
    bid = next(b for b in view.blocks if b != 0)
    view._block_items[bid].setSelected(True)
    hid = view._new_hierarchy_for_selection()
    assert hid in view.hiers and view.hiers[hid].name == "Grouped"
    row = next(r for r in win._rbd.sections["BLOCK_DATA"].rows
               if int(float(r.get("ID", 0))) == bid)
    assert int(float(row.get("ParentId", 0))) == hid
    view._stack.undo()
    QApplication.processEvents()
    row = next(r for r in win._rbd.sections["BLOCK_DATA"].rows
               if int(float(r.get("ID", 0))) == bid)
    assert int(float(row.get("ParentId", 0))) == 0


def test_single_selection_tooltip_and_status_say_whole_level(
        win, view, monkeypatch):
    bid = next(b for b in view.blocks if b != 0)
    view._scene.clearSelection()
    view._block_items[bid].setSelected(True)
    win._sync_auto_layout_tooltip()
    tip = win._auto_layout_action.toolTip()
    assert "single selected element" in tip
    assert "whole level" in tip

    messages = []
    monkeypatch.setattr(win._statusbar, "showMessage",
                        lambda message, *a, **k: messages.append(message))
    win._auto_layout()
    arranging = next(m for m in messages if "arranging" in m)
    assert "1 selected" not in arranging
    _selected, total = view.layout_selection_count()
    assert total > 1


def _hier_view(note_on: str) -> DiagramView:
    """H1 (holding A) feeds C, with a note anchored to `note_on`."""
    rbd = build.build_from_spec({
        "blocks": [{"name": "A", "id": 10, "parent": 1},
                   {"name": "C", "id": 11}],
        "hierarchies": [{"id": 1, "name": "H1", "in_id": 2, "out_id": 3,
                         "level": 1}],
        "nodes": [{"id": 1, "name": "Start", "type": 1},
                  {"id": 2, "name": "in1", "type": 4, "parent": 1},
                  {"id": 3, "name": "out1", "type": 5, "parent": 1},
                  {"id": 6, "name": "End", "type": 3}],
        "links": [{"from": "Start", "to": "H1"},
                  {"from": "in1", "to": "A", "pID": 1},
                  {"from": "A", "to": "out1", "pID": 1},
                  {"from": "H1", "to": "C"}, {"from": "C", "to": "End"}],
        "system": {"term_condition": 100, "num_runs": 1},
    })
    place_annotation(rbd, kind="text", text="note", adjacent_to=note_on)
    v = DiagramView()
    v.load_rbd(rbd)
    return v


def test_deleting_a_hierarchy_deletes_its_anchored_annotation(qapp):
    v = _hier_view("Hier:1")
    v._hier_items[1].setSelected(True)
    v.delete_selected()
    QApplication.processEvents()
    assert not v.annotations


def test_deleting_a_note_deletes_a_note_anchored_to_it(qapp):
    v = _hier_view("Block:11")
    base = int(v.annotations[0]["id"])
    place_annotation(v._rbd_ref, kind="text", text="on note",
                     adjacent_to=f"Annotation:{base}")
    v.load_rbd(v._rbd_ref, keep_history=True)
    assert len(v.annotations) == 2
    v._anno_items[base].setSelected(True)
    v.delete_selected()
    QApplication.processEvents()
    assert not v.annotations


def test_a_hierarchy_kept_by_a_mixed_delete_keeps_its_note(qapp):
    """A selection with a block and an oval deletes the block only; the
    oval survives, so the note anchored to it must stay too."""
    v = _hier_view("Hier:1")
    v._hier_items[1].setSelected(True)
    v._block_items[11].setSelected(True)
    v.delete_selected()
    QApplication.processEvents()
    assert 1 in v.hiers and 11 not in v.blocks
    assert [a.get("text") for a in v.annotations] == ["note"]


def test_deleting_several_route_points_undoes_in_route_order():
    """Removing points shifts the later ones' list index; undo must still
    put the zig-zag back in its original order, in one step."""
    from raptor.gui.ui.diagram_commands import RouteGripCmd
    v = _chain_view(4)
    link = next(item for item in v._links if item._link_num)
    p = link._p0
    for i, (x, y) in enumerate([(p.x(), p.y()), (p.x(), p.y() + 40.0),
                                (p.x() + 30.0, p.y() + 40.0)]):
        v._stack.push(RouteGripCmd(v, {
            "kind": "route_grip", "id": 100 + i, "parent": 0,
            "link": link._link_num, "x": x, "y": y, "active": True},
            add=True))
    v._scene.clearSelection()
    for grip in list(link._grips):
        grip.setSelected(True)
    v.delete_selected()
    assert not link._grips
    v._stack.undo()
    QApplication.processEvents()
    assert [g._entry_id for g in link._grips] == [100, 101, 102]
    assert [a["id"] for a in v._rbd_ref.link_grips] == [100, 101, 102]
