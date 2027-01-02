"""A link that is not up says what failed, and the legend keys it (#587)."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

from raptor.api.build import build_from_spec
from raptor.core.engine.fev import FevSession
from raptor.core.engine.fev_causes import FevCauses
from raptor.gui.ui.diagram import DiagramView
from raptor.gui.ui.state_legend import legend_entries


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _model():
    """First -> Box -> join, with Other -> join beside it."""
    return build_from_spec({
        "name": "Path",
        "nodes": [{"id": 1, "name": "Start", "type": "start"},
                  {"id": 2, "name": "End", "type": "end"},
                  {"id": 3, "name": "split", "type": "node"},
                  {"id": 4, "name": "join", "type": "node", "k": 1},
                  {"id": 5, "name": "BoxIn", "type": "in", "parent": 100},
                  {"id": 6, "name": "BoxOut", "type": "out", "parent": 100}],
        "blocks": [{"id": 11, "name": "First"}, {"id": 12, "name": "Other"},
                   {"id": 13, "name": "Inside", "parent": 100}],
        "hierarchies": [{"id": 100, "name": "Box", "in_id": 5, "out_id": 6}],
        "links": [{"from": a, "to": b} for a, b in (
            ("Start", "split"), ("split", "First"), ("First", "BoxIn"),
            ("BoxIn", "Inside"), ("Inside", "BoxOut"), ("BoxOut", "join"),
            ("split", "Other"), ("Other", "join"), ("join", "End"))],
        "system": {"term_condition": 10, "num_runs": 1}}, auto_layout=False)


@pytest.fixture
def shown(qapp):
    rbd = _model()
    session = FevSession(rbd)
    view = DiagramView()
    view.load_rbd(rbd)
    view.set_fev_view_open(True)
    yield session, view
    view.close()
    view.deleteLater()


def _paint(session, view):
    view.update_live_states(session.model.blocks_by_id, model=session.model)


def _link(view, start, end):
    return next(i for i in view._links
                if view._name_of_item(i._from) == start
                and view._name_of_item(i._to) == end)


def test_the_link_out_of_a_working_hierarchy_names_the_failure(shown):
    session, view = shown
    session.click_block(session.block_by_name("First").id)
    _paint(session, view)
    link = _link(view, "Box", "join")
    assert "First" not in link.toolTip()
    link._say_why()
    lines = link.toolTip().split("\n")
    assert lines[0] == "Box → join — Down — failed or cut (red)"
    assert lines[-1] == "Due to First"


def test_a_link_that_is_up_keeps_its_words(shown):
    session, view = shown
    session.click_block(session.block_by_name("First").id)
    _paint(session, view)
    link = _link(view, "split", "Other")
    before = link.toolTip()
    link._say_why()
    assert link.toolTip() == before


def test_the_words_follow_the_next_state(shown):
    session, view = shown
    first = session.block_by_name("First").id
    session.click_block(first)
    _paint(session, view)
    link = _link(view, "Box", "join")
    link._say_why()
    session.click_block(first)
    _paint(session, view)
    link._say_why()
    assert "First" not in link.toolTip()


def test_the_legend_keys_a_link_only_while_one_shows_it(shown):
    session, view = shown
    _paint(session, view)
    assert "LinkDown" not in {k for k, _l, _c in legend_entries(view)}
    session.click_block(session.block_by_name("First").id)
    _paint(session, view)
    keys = {k: label for k, label, _c in legend_entries(view)}
    assert keys["LinkDown"] == "Down link"
    assert "LinkPM" not in keys


def test_every_link_reason_is_a_failure(shown):
    session, _view = shown
    session.click_block(session.block_by_name("First").id)
    session.click_block(session.block_by_name("Inside").id)
    causes = FevCauses(session.model)
    failed = {("block", session.block_by_name(n).id) for n in ("First", "Inside")}
    said = [causes.of_link(n) for n in session.model.links_by_id]
    assert any(said)
    assert all(set(found) <= failed for found in said)
