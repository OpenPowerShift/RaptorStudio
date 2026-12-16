"""Regressions for the PR #617 follow-ups #632-#636."""
from __future__ import annotations

import copy
import time

import pytest
from PySide6.QtWidgets import QApplication

from raptor.core.debug import store
from raptor.core.debug.advance import AdvancePolicy, advance
from raptor.core.debug.breakpoints import (
    BreakpointPlan, BreakpointSpec, entry_previous, runtime_for,
)
from raptor.core.debug.context import DebugContext
from raptor.core.debug.expr import (
    compile_expression, compile_value_expression, evaluate_expression,
    load_stored_expression, serialise_expression,
)
from raptor.core.debug.model_index import ModelIndex
from raptor.core.engine.step_session import StepSession
from raptor.core.fileio.model_file import load_model_file

HOSPITAL = "new_docs/models/HospitalPower.rbds"


def _spec(expr, idx, **kw):
    c = compile_expression(expr, idx)
    return BreakpointSpec(expression=c.source, compiled=c,
                          targets=c.targets(), **kw)


# -- #632: a reload keeps the condition as written ----------------------------

@pytest.mark.parametrize("text", [
    'node("Gens_2_of_3").status == "Bad"',
    'hier("Generator_Bank").out.status == "Bad"',
    'changed(block("Generator_1")) and   time>5',
    'link(node("Gen_Split"), block("Generator_1"), 0).state == "Down"',
])
def test_reload_keeps_the_saved_text(text):
    idx = ModelIndex.from_rbd(load_model_file(HOSPITAL))
    spec = _spec(text, idx)
    doc = store.to_dict([spec])
    specs, _active = store.from_dict(doc, index=idx)
    assert specs[0].expression == text
    assert specs[0].compiled is not None


def test_reload_renders_from_the_tree_when_the_text_is_stale():
    idx = ModelIndex.from_rbd(load_model_file(HOSPITAL))
    compiled = compile_expression('block("Generator_1").state == "Failed"',
                                  idx)
    ast, refs = serialise_expression(compiled)
    # The saved text names another element (a rename): the tree wins.
    got, issue = load_stored_expression(
        ast, refs, idx,
        source_hint='block("Generator_2").state == "Failed"')
    assert not issue and got is not None
    assert "Generator_1" in got.source
    got, issue = load_stored_expression(
        ast, refs, idx, source_hint='block("Gone").state == "Failed"')
    assert not issue and "Generator_1" in got.source


def test_invalid_rule_survives_save_and_reload():
    idx = ModelIndex.from_rbd(load_model_file(HOSPITAL))
    doc = store.to_dict([_spec('block("Generator_1").state == "Failed"',
                               idx, name="Gen 1 down")])
    broken = copy.deepcopy(doc)
    for ref in broken["breakpoints"][0]["refs"]:
        ref["id"] = 99999          # the block was deleted
    specs, _active = store.from_dict(broken, index=idx)
    assert specs[0].compiled is None and specs[0].issue
    # Saving it again keeps the stored tree, so nothing is lost.
    again = store.to_dict(specs)
    assert again["breakpoints"][0]["ast"] == broken["breakpoints"][0]["ast"]
    assert again["breakpoints"][0]["name"] == "Gen 1 down"
    specs2, _active = store.from_dict(again, index=idx)
    assert specs2[0].compiled is None and specs2[0].issue


# -- #633: the paused entry's transition is visible ---------------------------

def test_paused_entry_keeps_its_previous_states():
    rbd = load_model_file(HOSPITAL)
    idx = ModelIndex.from_rbd(rbd)
    text = 'entered(block("Generator_1"), "Repairing")'
    spec = _spec(text, idx)
    plan = BreakpointPlan.from_specs([spec])
    session = StepSession(rbd, num_runs=1)
    result = advance(session, AdvancePolicy(plan=plan,
                                            runtime=runtime_for(plan)))
    assert result.reason == "breakpoint"
    previous = entry_previous(session)
    assert previous is not None
    ctx = DebugContext(session, previous=previous, untracked_unchanged=True)
    assert evaluate_expression(spec.compiled, ctx)
    # An element no rule records reads as unchanged, not as unknown.
    other = compile_expression('changed(block("Fuel_Day_Tank"))', idx)
    assert not evaluate_expression(other, ctx)
    # Another step moves the position: the record no longer applies.
    session.step()
    assert entry_previous(session) is None


def test_watch_refs_are_recorded_each_entry():
    rbd = load_model_file(HOSPITAL)
    idx = ModelIndex.from_rbd(rbd)
    watched = compile_value_expression('block("Generator_2").state', idx)
    plan = BreakpointPlan.from_specs(
        [_spec("time > 100", idx)]).with_extra_refs(watched.targets())
    assert {r.key for r in watched.targets()} <= {
        r.key for r in plan.targets()}
    assert plan.scoped(None).extra_refs == plan.extra_refs


# -- #634: .rbd warns about every dropped debugger item -----------------------

def test_rbd_warning_lists_watches_and_groups():
    from raptor.gui.ui.file_io_mixin import _debug_items_lost_in_rbd
    assert _debug_items_lost_in_rbd(None) == []
    assert _debug_items_lost_in_rbd({"watch": ["time"]}) == [
        "1 watch expression(s)"]
    assert _debug_items_lost_in_rbd({
        "breakpoints": [{}, {}], "groups": [{}], "watch": []}) == [
        "2 breakpoint(s)", "1 breakpoint group(s)"]


# -- #635: an Any group names the member that fired ---------------------------

def test_any_group_names_the_member_that_fired():
    rbd = load_model_file(HOSPITAL)
    idx = ModelIndex.from_rbd(rbd)
    members = [
        _spec('block("Generator_1").state == "Failed"', idx,
              name="Gen 1 down", group_id="g"),
        _spec('block("Generator_2").state == "Failed"', idx,
              name="Gen 2 down", group_id="g"),
    ]
    plan = BreakpointPlan.from_specs(
        members, groups=[{"id": "g", "name": "A generator down",
                          "match": "any"}])
    result = advance(StepSession(rbd, num_runs=1),
                     AdvancePolicy(plan=plan, runtime=runtime_for(plan)))
    assert result.reason == "breakpoint"
    hit = result.hits[0]
    assert hit.name == "A generator down"
    assert hit.summary in ("Gen 1 down", "Gen 2 down",
                           "Gen 1 down, Gen 2 down")


# -- GUI -----------------------------------------------------------------------

@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def _win(path, trials):
    from raptor.gui.ui.main_window import MainWindow
    w = MainWindow()
    w.resize(1400, 900)
    w.show()
    w._load_into_app(load_model_file(path), path)
    QApplication.processEvents()
    w._set_exp_field("trials", trials)
    w._dirty = False
    return w


def _close(w):
    if w._step_continue_state is not None:
        w._discard_step_continue()
        w._wait_step_continue(10.0)
    w._run_in_progress = False
    w._dirty = False
    w._debug_dirty = False
    w.close()


def _settle(w, seconds=30.0):
    deadline = time.monotonic() + seconds
    while w._step_continue_state is not None and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    for _ in range(10):
        QApplication.processEvents()


@pytest.mark.gui
def test_evaluate_now_and_watch_see_the_pausing_transition(qapp):
    from raptor.gui.ui.breakpoint_dialog import BreakpointDialog
    w = _win(HOSPITAL, 2)
    try:
        text = 'entered(block("Generator_1"), "Repairing")'
        w._breakpoints_specs = [_spec(text, w._debug_index(), name="G1")]
        w._watch_expressions = ['changed(block("Generator_1"))']
        w._breakpoints_active = True
        w._persist_breakpoints(dirty=False)
        w._on_step_continue()
        _settle(w)
        ctx = w._evaluate_context()
        assert ctx is not None and ctx.previous is not None
        assert evaluate_expression(w._breakpoints_specs[0].compiled, ctx)
        assert w._watch_values()[0][1] == "True"
        dlg = BreakpointDialog(w, all_refs=w._all_element_refs(),
                               state_policy=w._block_state_policy())
        w._configure_dialog(dlg)
        dlg.advanced_radio.setChecked(True)
        dlg.expr_edit.setPlainText(text)
        dlg._evaluate_now()
        assert "The transition happened at this entry" in \
            dlg.evaluate_label.text()
        dlg.expr_edit.setPlainText('changed(block("Fuel_Day_Tank"))')
        dlg._evaluate_now()
        assert "cannot tell whether" in dlg.evaluate_label.text()
        dlg.close()
    finally:
        _close(w)


@pytest.mark.gui
def test_any_group_stop_note_names_the_member(qapp):
    w = _win(HOSPITAL, 2)
    try:
        idx = w._debug_index()
        w._breakpoints_specs = [
            _spec('block("Generator_1").state == "Failed"', idx,
                  name="Gen 1 down", group_id="g"),
            _spec('block("Generator_2").state == "Failed"', idx,
                  name="Gen 2 down", group_id="g"),
        ]
        w._breakpoint_groups = [{"id": "g", "name": "A generator down",
                                 "match": "any"}]
        w._breakpoints_active = True
        w._persist_breakpoints(dirty=False)
        w._on_step_continue()
        _settle(w)
        assert w._breakpoints_panel.stop_note.text() == ""
        assert "A generator down (Gen " in w.step_status_text()
    finally:
        _close(w)


# -- #636: beginner polish ------------------------------------------------------

def test_linked_and_mission_are_pointed_at_the_right_field():
    idx = ModelIndex.from_rbd(load_model_file(HOSPITAL))
    from raptor.core.debug.expr import ExpressionError
    with pytest.raises(ExpressionError, match=r"compare \.active"):
        compile_expression('entered(block("Generator_1"), "Linked")', idx)
    with pytest.raises(ExpressionError, match="system.mission"):
        compile_expression('block("Generator_1").state == "Mission"', idx)


def test_logged_time_carries_the_model_unit():
    from raptor.core.debug.breakpoints import compile_spec_log_parts
    rbd = load_model_file(HOSPITAL)
    idx = ModelIndex.from_rbd(rbd)
    spec = _spec('changed(block("Generator_1"))', idx, action="log",
                 message="at {time}; {run}")
    compile_spec_log_parts(spec, idx)
    plan = BreakpointPlan.from_specs([spec])
    session = StepSession(rbd, num_runs=1)
    advance(session, AdvancePolicy(plan=plan, runtime=runtime_for(plan),
                                   max_entries=400))
    rows = [ln.split("\t") for ln in session.logs if "\tLogpoint\t" in ln]
    assert rows
    # Unnamed: the Element column names the element, not the condition.
    assert rows[0][2] == "Generator_1"
    assert rows[0][4].endswith(" hours; 1")


def test_logpoint_rows_show_their_message_and_offer_a_filter(qapp):
    from raptor.gui.ui.live_log_panel import LiveLogPanel
    panel = LiveLogPanel()
    panel.update_session([], [
        "1.000000\tBlock\tPump\tRunning\t",
        "2.000000\tLogpoint\tPump\tLogpoint\tbroke at 2 hours",
    ], 1, 2.0)
    row = panel.tree.topLevelItem(1)
    assert row.text(3) == "broke at 2 hours" and row.text(4) == ""
    panel.offer_logpoint_filter(1)
    assert not panel.logpoint_offer.isHidden()
    panel.show_only_logpoints()
    assert panel.logpoint_offer.isHidden()
    assert panel.tree.topLevelItemCount() == 1
    panel.offer_logpoint_filter(1)      # already filtered: nothing to offer
    assert panel.logpoint_offer.isHidden()


@pytest.mark.gui
def test_pause_when_changes_gets_a_plain_name_that_follows_renames(qapp):
    w = _win(HOSPITAL, 2)
    try:
        ref = next(r for r in w._all_element_refs()
                   if r.name == "Utility_Grid")
        w._on_pause_when_changes_refs([ref])
        spec = w._breakpoints_specs[-1]
        assert spec.name == "Utility_Grid changes"
        assert spec.expression.startswith("changed(")
        w._diagram_dock.view.rename_block(ref.id, "Grid")
        for _ in range(20):
            qapp.processEvents()
        assert w._breakpoints_specs[-1].name == "Grid changes"
    finally:
        _close(w)


@pytest.mark.gui
def test_group_rows_use_the_wrapping_delegate(qapp):
    from raptor.gui.ui.breakpoints_panel import EXPR_ROLE
    w = _win(HOSPITAL, 2)
    try:
        idx = w._debug_index()
        w._breakpoints_specs = [_spec("time > 5", idx, group_id="g")]
        w._breakpoint_groups = [{"id": "g", "name": "A long group name "
                                 "that wraps in a narrow dock",
                                 "match": "any"}]
        w._persist_breakpoints(dirty=False)
        item = w._breakpoints_panel.tree.topLevelItem(0)
        assert item.data(1, EXPR_ROLE)[0].startswith("A long group name")
    finally:
        _close(w)
