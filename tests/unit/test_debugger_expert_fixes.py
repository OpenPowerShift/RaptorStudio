"""Regressions from the PR #617 expert and beginner user-test passes."""
from __future__ import annotations

import time

import pytest
from PySide6.QtWidgets import QApplication

from raptor.api import stepping
from raptor.core.debug.advance import AdvancePolicy, advance
from raptor.core.debug.breakpoints import (
    BreakpointPlan, BreakpointSpec, compile_spec_log_parts,
    refreshed_log_message, runtime_for,
)
from raptor.core.debug.context import DebugContext
from raptor.core.debug.expr import ExpressionError, compile_expression
from raptor.core.debug.model_index import ModelIndex
from raptor.core.engine.step_session import StepSession
from raptor.core.fileio.model_file import load_model_file

HOSPITAL = "new_docs/models/HospitalPower.rbds"
WATER1 = "new_docs/models/Water1.rbds"
WATER2 = "new_docs/models/Water2.rbds"


def _spec(expr, idx, **kw):
    c = compile_expression(expr, idx)
    spec = BreakpointSpec(expression=c.source, compiled=c,
                          targets=c.targets(), **kw)
    if kw.get("action") == "log":
        compile_spec_log_parts(spec, idx)
    return spec


def test_capacity_lost_is_flow_generated_minus_flow():
    rbd = load_model_file(WATER1)
    session = StepSession(rbd, num_runs=1)
    seen = []
    for _ in range(12):
        ctx = DebugContext(session)
        seen.append((round(session.time, 2), ctx.capacity_lost,
                     ctx.system_color))
        if not session.step():
            break
    # Nothing is lost before the first flow analysis or while healthy...
    assert all(lost == 0.0 for _t, lost, colour in seen if colour == "Green")
    # ...and the pump failure at t = 301.02 loses 70 of the 180 generated.
    assert any(lost == 70.0 and colour == "Yellow"
               for _t, lost, colour in seen)
    recs = list(stepping.trace(load_model_file(WATER1),
                               break_on="capacity.lost > 0"))
    assert recs[-1]["breakpoint"] and recs[-1]["time"] > 300


def test_back_to_back_transitions_all_fire_on_rising_edge():
    rbd = load_model_file(HOSPITAL)
    idx = ModelIndex.from_rbd(rbd)
    counts = {}
    for timing in ("entry", "instant"):
        spec = _spec('changed(block("Generator_2"))', idx, timing=timing,
                     action="log", message="{time}")
        plan = BreakpointPlan.from_specs([spec])
        runtime = runtime_for(plan)
        advance(StepSession(rbd, num_runs=1),
                AdvancePolicy(plan=plan, runtime=runtime))
        counts[timing] = runtime[spec.id].matched
    level = _spec('changed(block("Generator_2"))', idx, fire_on="level",
                  action="log", message="{time}")
    plan = BreakpointPlan.from_specs([level])
    runtime = runtime_for(plan)
    advance(StepSession(rbd, num_runs=1),
            AdvancePolicy(plan=plan, runtime=runtime))
    assert counts["entry"] == counts["instant"] == runtime[level.id].matched
    assert counts["entry"] == 25


def test_not_changed_keeps_rising_edge_semantics():
    rbd = load_model_file(HOSPITAL)
    idx = ModelIndex.from_rbd(rbd)
    spec = _spec('not changed(block("Generator_2"))', idx, action="log",
                 message="{time}")
    plan = BreakpointPlan.from_specs([spec])
    runtime = runtime_for(plan)
    session = StepSession(rbd, num_runs=1)
    advance(session, AdvancePolicy(plan=plan, runtime=runtime,
                                   max_entries=400))
    # Fires when it becomes true again after each change, not every entry.
    assert 0 < runtime[spec.id].matched < 100


def test_evaluation_errors_are_reported_once(capsys):
    rbd = load_model_file(HOSPITAL)
    idx = ModelIndex.from_rbd(rbd)
    spec = _spec("time / (run - 1) > 5", idx)
    plan = BreakpointPlan.from_specs([spec])
    runtime = runtime_for(plan)
    result = advance(StepSession(rbd, num_runs=1),
                     AdvancePolicy(plan=plan, runtime=runtime,
                                   max_entries=50))
    assert len(result.errors) == 1 and "division by zero" in result.errors[0]
    assert runtime[spec.id].error == "division by zero"
    recs = list(stepping.trace(load_model_file(HOSPITAL), events=3,
                               break_on="time / (run - 1) > 5"))
    assert sum(len(r.get("errors", ())) for r in recs) == 1


def test_failing_placeholder_keeps_the_others():
    rbd = load_model_file(HOSPITAL)
    idx = ModelIndex.from_rbd(rbd)
    spec = _spec("time > 0", idx, action="log",
                 message="ratio={time / (run - 1)} run={run}")
    plan = BreakpointPlan.from_specs([spec])
    session = StepSession(rbd, num_runs=1)
    advance(session, AdvancePolicy(plan=plan, runtime=runtime_for(plan),
                                   max_entries=500))
    out = [line for line in session.logs if "\tLogpoint\t" in line]
    assert out and "⚠ division by zero" in out[0] and "run=1" in out[0]


def test_log_message_follows_a_rename():
    rbd = load_model_file(HOSPITAL)
    idx = ModelIndex.from_rbd(rbd)
    spec = _spec("time > 0", idx, action="log",
                 message='grid {block("Utility_Grid").state} at {time}')
    section = rbd.section("BLOCK_DATA")
    for row in section.rows:
        if row.get("blockName") == "Utility_Grid":
            row["blockName"] = "Grid"
    new_idx = ModelIndex.from_rbd(rbd)
    from raptor.core.debug.store import load_log_parts
    parts, issue = load_log_parts(spec.log_stored, new_idx)
    assert not issue
    assert refreshed_log_message(spec.message, parts, new_idx) == \
        'grid {block("Grid").state} at {time}'


def test_cli_marks_the_breakpoint_stop():
    recs = list(stepping.trace(load_model_file(HOSPITAL),
                               break_on="time >= 1000"))
    assert recs[-1]["breakpoint"] == "time >= 1000"
    assert all("breakpoint" not in r for r in recs[:-1])


@pytest.mark.parametrize(("text", "hint"), [
    ("Pump_A == Failed", 'block("Pump_A")'),
    ("time > 1 && run == 1", "'and'"),
    ("time > 1 || run == 1", "'or'"),
    ("time >= 1.5.2", "expected a name"),
])
def test_beginner_error_hints(text, hint):
    idx = ModelIndex.from_rbd(load_model_file(WATER2))
    with pytest.raises(ExpressionError) as exc:
        compile_expression(text, idx)
    assert hint in exc.value.message
    assert "IDENT" not in exc.value.message


def test_system_colour_spelling_is_accepted():
    idx = ModelIndex.from_rbd(load_model_file(WATER2))
    assert compile_expression('system.colour == "Red"', idx)


# -- GUI -------------------------------------------------------------------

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
def test_watch_follows_a_rename(qapp):
    w = _win(HOSPITAL, 2)
    try:
        w._breakpoints_specs = [_spec("time > 0", w._debug_index())]
        w._watch_expressions = ['block("Utility_Grid").state']
        w._persist_breakpoints(dirty=False)
        w._debug_index()
        w._diagram_dock.view.rename_block(1, "Grid")
        for _ in range(20):
            qapp.processEvents()
        assert w._watch_expressions == ['block("Grid").state']
    finally:
        _close(w)


@pytest.mark.gui
def test_last_run_end_says_no_breakpoint_fired(qapp):
    w = _win(HOSPITAL, 2)
    try:
        w._breakpoints_specs = [_spec("time > 100000", w._debug_index(),
                                      name="never")]
        w._breakpoints_active = True
        w._persist_breakpoints(dirty=False)
        w._ensure_step_session()
        w._on_step_jump()
        qapp.processEvents()
        w._on_step_continue()
        _settle(w)
        for _ in range(100):
            qapp.processEvents()
            time.sleep(0.01)
        assert "No breakpoint fired" in \
            w._breakpoints_panel.stop_note.text()
    finally:
        _close(w)


@pytest.mark.gui
def test_breakpoint_stop_is_named_in_the_status_bar(qapp):
    w = _win(HOSPITAL, 2)
    try:
        w._breakpoints_specs = [_spec('system.color == "Yellow"',
                                      w._debug_index(), name="Yellow")]
        w._breakpoints_active = True
        w._persist_breakpoints(dirty=False)
        w._on_step_continue()
        _settle(w)
        assert w._statusbar.currentMessage().startswith("Breakpoint: Yellow")
    finally:
        _close(w)


@pytest.mark.gui
def test_run_scope_is_capped_at_the_trial_count(qapp):
    from raptor.gui.ui.breakpoint_dialog import BreakpointDialog
    w = _win(WATER2, 3)
    try:
        dlg = BreakpointDialog(w, all_refs=w._all_element_refs(),
                               state_policy=w._block_state_policy())
        w._configure_dialog(dlg)
        dlg.run_from_spin.setValue(50)
        assert dlg.run_from_spin.value() == 3
        dlg.close()
    finally:
        _close(w)
