"""Regressions from the PR #617 code review: undo, edit guard, close, chips."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

from raptor.core.debug.breakpoints import BreakpointRuntime, BreakpointSpec
from raptor.core.debug.expr import compile_expression
from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui.breakpoint_chips import anchor_top_right
from raptor.gui.ui.main_window import MainWindow

pytestmark = pytest.mark.gui

MODEL = "tests/golden/TwoBlockRedundancy/input.rbd"


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp):
    w = MainWindow()
    w.resize(1400, 900)
    w.show()
    w._load_into_app(load_rbd(MODEL), MODEL)
    qapp.processEvents()
    yield w
    w._step_continue_state = None
    w._step_finalize_state = None
    w._run_in_progress = False
    w._dirty = False
    w._debug_dirty = False
    w.close()


def _add(win, bid, expr):
    c = compile_expression(expr, win._debug_index())
    spec = BreakpointSpec(expression=c.source, compiled=c,
                          targets=c.targets(), id=bid)
    before = win._breakpoint_snapshot()
    win._breakpoints_specs.append(spec)
    win._commit_breakpoint_change(
        before, win._breakpoint_snapshot(), "Add breakpoint")


def test_undo_applies_only_its_own_change(win, qapp):
    _add(win, "A", 'block(4).state == "Failed"')
    win._breakpoint_runtime["A"] = BreakpointRuntime(matched=3)
    _add(win, "B", "time > 5")
    win._breakpoint_runtime["A"].matched = 7
    win._watch_expressions.append("time")
    win._on_breakpoint_toggle("A", False)
    win._on_breakpoints_active(False)
    win._undo_stack.undo()
    qapp.processEvents()
    assert [s.id for s in win._breakpoints_specs] == ["A"]
    assert win._watch_expressions == ["time"]
    assert not win._breakpoints_specs[0].enabled
    assert win._breakpoints_active is False
    # Live counters are never rewound by undo.
    assert win._breakpoint_runtime["A"].matched == 7
    win._undo_stack.redo()
    assert [s.id for s in win._breakpoints_specs] == ["A", "B"]


def test_undo_is_deferred_while_continue_runs(win, qapp):
    _add(win, "A", 'block(4).state == "Failed"')
    win._step_continue_state = {"done": False}
    win._undo_stack.undo()
    assert [s.id for s in win._breakpoints_specs] == ["A"]
    win._step_continue_state = None
    win._flush_pending_breakpoint_changes()
    assert win._breakpoints_specs == []


def test_edit_guard_keeps_breakpoints_added_while_paused(
        win, qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "exec", lambda self, *a, **k: 0)
    win._on_step()
    qapp.processEvents()
    assert win._step_session is not None
    _add(win, "bp1", 'block(4).state == "Failed"')
    view = win._diagram_dock.view
    bid = min(b for b in view.blocks if b)
    view.set_block_repair_params(bid, [77.0, 0.5, 0.0])
    for _ in range(5):
        qapp.processEvents()
    assert [s.id for s in win._breakpoints_specs] == ["bp1"]
    win._step_session = None


def test_merge_import_keeps_existing_counters(win, qapp):
    _add(win, "A", 'block(4).state == "Failed"')
    win._breakpoint_runtime["A"] = BreakpointRuntime(matched=4)
    raw = {"version": 2, "breakpoints": [], "watch": ["run"]}
    win._apply_debug_import(raw, "merge")
    assert win._breakpoint_runtime["A"].matched == 4
    assert "run" in win._watch_expressions


def test_chips_follow_moved_elements(win, qapp):
    win._ribbon.select_page_index(win._debug_page_index)
    qapp.processEvents()
    c = compile_expression('block(4).state == "Failed"', win._debug_index())
    win._breakpoints_specs = [BreakpointSpec(
        expression=c.source, compiled=c, targets=c.targets(), id="A")]
    win._sync_breakpoints_panel()
    qapp.processEvents()
    view = win._diagram_dock.view
    item = view._block_items[4]
    item.setSelected(True)
    view.nudge_selection(200, 0)
    for _ in range(5):
        qapp.processEvents()
    chip = win._breakpoint_chip_items[0]
    assert chip.pos() == anchor_top_right(item)
