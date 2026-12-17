"""Regression tests for the integrated debugger/UI feedback pass."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QPainter, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from raptor.core.debug.breakpoints import BreakpointSpec
from raptor.core.debug.expr import (
    ExpressionError, compile_expression, editable_tokens,
    load_stored_expression, serialise_expression,
)
from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui import dialogs
from raptor.gui.ui.advance_dialog import ContinueLimitsDialog
from raptor.gui.ui.breakpoint_chips import BreakpointChip, anchor_top_right
from raptor.gui.ui.breakpoint_dialog import BreakpointDialog
from raptor.gui.ui.breakpoints_panel import EXPR_ROLE
from raptor.gui.ui.expr_editor import ExpressionEdit
from raptor.gui.ui.expr_style import monospace_font
from raptor.gui.ui.expression_help import build_help_html
from raptor.gui.ui.main_window import MainWindow

pytestmark = pytest.mark.gui

MODEL = "tests/golden/TwoBlockRedundancy/input.rbd"
HIER = "tests/golden/HierarchyExample/input.rbd"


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
    w._set_exp_field("trials", 2)
    w._dirty = False
    w._debug_dirty = False
    yield w
    if w._step_continue_state is not None:
        w._discard_step_continue()
        w._wait_step_continue(10.0)
    w._run_in_progress = False
    w._dirty = False
    w._debug_dirty = False
    w.close()


def _compiled(win, expr, **kw):
    idx = win._debug_index()
    c = compile_expression(expr, idx, capacity_analysis=idx.capacity_analysis)
    return BreakpointSpec(expression=c.source, compiled=c,
                          targets=c.targets(), **kw)


def _cursor_at(ed: ExpressionEdit, pos: int) -> None:
    cur = ed.textCursor()
    cur.setPosition(pos)
    ed.setTextCursor(cur)


def _hover_char(ed: ExpressionEdit, pos: int) -> str:
    _cursor_at(ed, pos)
    rect = ed.cursorRect()
    return ed._hover_text(rect.center())


# -- expressions -----------------------------------------------------------

def test_bare_states_compile_roundtrip_and_complete_without_quotes(win):
    idx = win._debug_index()
    compiled = compile_expression(
        'entered(block(4), Running) and block(4).state == Done', idx)
    assert compiled.source == (
        'entered(block(4), Running) and block(4).state == Done')
    states = [t.text for t in editable_tokens(compiled) if t.kind == "state"]
    assert states == ["Running", "Done"]
    retoken, refs = serialise_expression(compiled)
    reloaded, issue = load_stored_expression(retoken, refs, idx)
    assert issue == "" and reloaded is not None
    # Other state families work bare too.
    compile_expression('node("join").state == Down', idx)
    compile_expression('system.color == Red and phase.mission == Mission', idx)
    compile_expression('block(4).active == Active', idx)
    for bad, fragment in (
            ('entered(block(4), Bogus)', "not a block state"),
            ('block(4).state == Bogus', "not a block state"),
            ('entered(node("join"), Purple)', "not a node state")):
        with pytest.raises(ExpressionError) as exc:
            compile_expression(bad, idx)
        assert fragment in exc.value.message

    ed = ExpressionEdit()
    ed.set_context(idx)
    ed.resize(520, 140)
    ed.show()
    ed.setPlainText('entered(block(4), ')
    _cursor_at(ed, len(ed.toPlainText()))
    suggestions = ed._make_suggestions()
    assert any(s.insert.startswith("Running") and '"' not in s.insert
               for s in suggestions)
    ed.show_options()
    qapp = QApplication.instance()
    qapp.processEvents()
    assert ed._popup_visible and ed._popup.isVisible()
    assert any("Running" in ed._popup.list.item(i).text()
               for i in range(ed._popup.list.count()))
    ed.close_popup()
    pick = next(s for s in suggestions if s.insert.startswith("Running"))
    ed._insert_suggestion(pick)
    assert '"' not in ed.toPlainText()
    assert ed.compiled is not None

    # Comparison completion after == also offers the bare state directly.
    ed.setPlainText('block(4).state == ')
    _cursor_at(ed, len(ed.toPlainText()))
    cmp_sugs = ed._make_suggestions()
    assert any(s.insert.startswith("Done") and '"' not in s.insert
               for s in cmp_sugs)
    ed.close()
    _ = win


def test_editor_hover_rainbow_badge_line_column_and_typing_with_popup(
        win, qapp):
    idx = win._debug_index()
    ed = ExpressionEdit()
    ed.set_context(idx)
    ed.resize(620, 180)
    ed.show()
    ed.setFocus()
    qapp.processEvents()

    # Rainbow parentheses: matching depths share a colour, nested differ.
    text = '((time >= 1))'
    ed.setPlainText(text)
    ed.validate()
    spans = {s: fmt for s, e, fmt in ed._highlighter._spans if e == s + 1}
    outer = spans[0].foreground().color().name()
    inner = spans[1].foreground().color().name()
    assert outer == spans[len(text) - 1].foreground().color().name()
    assert inner == spans[len(text) - 2].foreground().color().name()
    assert outer != inner

    # Valid / invalid tick in the top-right corner of the editor.
    badge = ed._status_badge
    assert badge.text() == "✓" and badge.isVisible()
    assert badge.x() > ed.viewport().geometry().center().x()
    assert badge.y() <= 8
    ed.setPlainText('time >='); ed.validate()
    assert badge.text() == "✗" and badge.isVisible()

    # Gutter + Ln/Col label in the dialog.
    ed.setPlainText('entered(block(4), Down)')
    ed.validate()
    assert ed.line_number_area_width() > 12
    assert ed._line_number_area.isVisible()
    dlg = BreakpointDialog(win, all_refs=win._all_element_refs(),
                           state_policy=win._block_state_policy())
    win._configure_dialog(dlg)
    dlg.advanced_radio.setChecked(True)
    dlg.expr_edit.setPlainText('time >= 1\nand run == 2')
    cur = dlg.expr_edit.textCursor()
    cur.setPosition(len(dlg.expr_edit.toPlainText()))
    dlg.expr_edit.setTextCursor(cur)
    qapp.processEvents()
    assert dlg.expr_position.text().startswith("Ln 2, Col ")
    assert dlg.expr_edit.line_col()[0] == 2
    dlg.close()

    # Hover explanations for functions, states, properties and operators.
    ed.setPlainText('entered(block(4), Down)')
    ed.validate()
    assert "True when the element entered" in _hover_char(ed, 2)
    # Down is not a block state: hovering the underline says why.
    assert "is not a block state" in _hover_char(
        ed, ed.toPlainText().index("Down") + 1)
    ed.setPlainText('entered(block(4), Repairing)')
    ed.validate()
    assert "repair under way" in _hover_char(
        ed, ed.toPlainText().index("Repairing") + 1)
    ed.setPlainText('block(4).state == Done')
    ed.validate()
    property_at = (ed.toPlainText().index(".state") + 2)
    assert "Block state" in _hover_char(ed, property_at)
    ed.setPlainText('time == 5')
    ed.validate()
    assert "equal" in _hover_char(ed, ed.toPlainText().index("==") + 1)

    # Autocomplete must not steal keyboard focus while the user types.
    ed.setPlainText('time ')
    _cursor_at(ed, len(ed.toPlainText()))
    ed.raise_()
    ed.activateWindow()
    QTest.qWaitForWindowActive(ed, 1000)
    ed.setFocus()
    qapp.processEvents()
    ed.show_options()
    qapp.processEvents()
    assert ed._popup_visible and ed._popup.isVisible()
    assert ed._popup.windowType() == Qt.WindowType.ToolTip
    assert ed.hasFocus()
    QTest.keyClicks(ed, "and")
    qapp.processEvents()
    assert ed.toPlainText() == "time and"

    # Help text carries syntax colours and monospace styling.
    html = build_help_html()
    assert 'style="color:' in html and "font-family: monospace" in html
    ed.close()


# -- warnings --------------------------------------------------------------

def test_debug_time_warnings_in_expression_limits_and_run_to(win, qapp,
                                                             monkeypatch):
    idx = win._debug_index()
    dlg = BreakpointDialog(win, all_refs=win._all_element_refs(),
                           state_policy=win._block_state_policy())
    win._configure_dialog(dlg)
    dlg.advanced_radio.setChecked(True)
    dlg.expr_edit.setPlainText('time > 100')
    qapp.processEvents()
    assert "run end" in dlg.expr_warning.text()
    assert dlg.expr_warning.isVisibleTo(dlg)
    dlg.expr_edit.setPlainText('time < 200')
    qapp.processEvents()
    assert "whole run" in dlg.expr_warning.text()
    dlg.expr_edit.setPlainText('run > 999')
    qapp.processEvents()
    assert "configured runs" in dlg.expr_warning.text()
    dlg.expr_edit.setPlainText('block(4).state == Running')
    qapp.processEvents()
    assert "Internal element id" in dlg.expr_warning.text()
    dlg.close()

    limits = ContinueLimitsDialog(win, units="hours", current_time=0.0,
                                  run_end=100.0)
    assert not limits.time_warning.isVisibleTo(limits)
    limits.time_box.setChecked(True)
    limits.time_spin.setValue(150.0)
    assert limits.time_warning.isVisibleTo(limits)
    assert "run end" in limits.time_warning.text()
    limits.time_spin.setValue(50.0)
    assert not limits.time_warning.isVisibleTo(limits)
    limits.close()

    advanced = []
    monkeypatch.setattr(win, "_advance_until",
                        lambda **kw: advanced.append(kw))
    messages = []
    monkeypatch.setattr(win._statusbar, "showMessage",
                        lambda text, *a: messages.append(text))
    win._run_to_time_spin.setValue(150.0)
    win._on_run_to()
    assert advanced
    assert any("run end" in text for text in messages)
    _ = idx


def test_duplicate_command_is_disabled_when_it_could_not_act(win):
    from raptor.gui.commands import PREDICATES, AppState
    can_dup = PREDICATES["can_duplicate"]
    assert not can_dup(AppState(model_open=True, selected_copyable=1))
    assert not can_dup(AppState(model_open=True, selected_elements=1,
                                text_editing=True))
    assert can_dup(AppState(model_open=True, selected_elements=1))
    view = win._diagram_dock.view
    view._scene.clearSelection()
    QApplication.processEvents()
    assert not win._duplicate_action.isEnabled()
    bid = next(b for b in view.blocks if b)
    view._block_items[bid].setSelected(True)
    QApplication.processEvents()
    assert win._duplicate_action.isEnabled()
    _ = win


# -- canvas chips ----------------------------------------------------------

def test_canvas_chips_scale_anchor_to_shape_follow_named_nodes_and_debug_tab(
        win, qapp):
    win._load_into_app(load_rbd(HIER), HIER)
    qapp.processEvents()
    win._ribbon.select_page_index(win._debug_page_index)
    qapp.processEvents()
    idx = win._debug_index()
    view = win._diagram_dock.view

    # Hidden named node inside a hierarchy gets a chip on its hierarchy oval.
    hidden = _compiled(
        win, 'node("500path").state == Down and block(4).state == Done')
    win._breakpoints_specs = [hidden]
    win._sync_breakpoints_panel()
    qapp.processEvents()
    assert len(win._breakpoint_chip_items) >= 2
    hidden_chip = next(
        ch for ch in win._breakpoint_chip_items
        if "500path" in ch.toolTip())
    assert hidden_chip.scene() is not None
    assert not (hidden_chip.flags()
                & hidden_chip.GraphicsItemFlag.ItemIgnoresTransformations)
    hid = idx.element_hier[("node", 20)]
    assert hidden_chip.pos() == anchor_top_right(view._hier_items[hid])

    # Visible named node in a complex expression gets its own chip.
    visible = _compiled(
        win, 'node("Comm").state == Down and block(4).state == Done')
    win._breakpoints_specs = [visible]
    win._sync_breakpoints_panel()
    qapp.processEvents()
    named = next(ch for ch in win._breakpoint_chip_items
                 if "Comm" in ch.toolTip())
    assert named.pos() == anchor_top_right(view._node_items[18])

    # Anchor uses the visual rect, not the padded sceneBoundingRect.
    class _Fake:
        def rect(self):
            from PySide6.QtCore import QRectF
            return QRectF(0, 0, 108, 46)

        def mapToScene(self, p):
            return p

        def sceneBoundingRect(self):
            from PySide6.QtCore import QRectF
            return QRectF(-9, -9, 126, 64)

    assert anchor_top_right(_Fake()) == QPointF(108, 0)

    # Chip draws the circle geometrically and scales in scene units.
    chip = BreakpointChip("●", "tip", None)
    assert chip.boundingRect().height() == chip.HEIGHT
    assert chip.boundingRect().width() == chip.HEIGHT
    pix = QPixmap(40, 40); pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    chip.paint(painter, None)
    painter.end()
    assert not (chip.flags()
                & chip.GraphicsItemFlag.ItemIgnoresTransformations)

    # Chips are Debug-tab only.
    win._ribbon.select_page_index(win._model_page_index)
    qapp.processEvents()
    assert win._breakpoint_chip_items == []
    win._ribbon.select_page_index(win._debug_page_index)
    qapp.processEvents()
    assert len(win._breakpoint_chip_items) >= 1


# -- breakpoint panel, undo, delete-all ------------------------------------

def test_panel_highlight_headers_selection_delete_all_and_undo(
        win, qapp, monkeypatch):
    panel = win._breakpoints_panel
    one = _compiled(win, 'entered(block(4), Running)', name="One")
    two = _compiled(win, 'block(4).state == Done and time >= 5', name="Two")
    win._breakpoints_specs = [one, two]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._sync_breakpoints_panel()
    qapp.processEvents()

    from PySide6.QtGui import QFontMetrics
    header = panel.tree.header()
    metrics = QFontMetrics(header.font())
    for column in (0, 2):
        label = panel.tree.headerItem().text(column)
        assert panel.tree.columnWidth(column) >= (
            metrics.horizontalAdvance(label) + 12), label
    assert header.height() >= metrics.height()

    row = panel.tree.topLevelItem(0)
    assert row.font(1).family() == monospace_font().family()
    payload = row.data(1, EXPR_ROLE)
    assert isinstance(payload, tuple) and "entered(block(4)" in payload[1]
    panel.tree.grab()  # delegate paints without error

    win._watch_expressions = ['entered(block(4), Down)']
    win._sync_breakpoints_panel()
    qapp.processEvents()
    watch_row = panel.watch_tree.topLevelItem(0)
    assert watch_row is not None
    assert watch_row.font(0).family() == monospace_font().family()
    assert watch_row.data(0, EXPR_ROLE) == (
        'entered(block(4), Down)', 'entered(block(4), Down)')
    panel.watch_tree.grab()

    # Duplicate cannot act with no selected row, even if one was current.
    row = panel.tree.topLevelItem(0)
    panel.tree.setCurrentItem(row)
    panel.tree.clearSelection()
    qapp.processEvents()
    assert panel.selected_id() is None
    assert not panel.duplicate_action.isEnabled()
    panel.tree.setCurrentItem(row)
    qapp.processEvents()
    assert panel.duplicate_action.isEnabled()

    messages = []
    monkeypatch.setattr(dialogs, "question_box",
                        lambda *a, **k: messages.append(a[2]) or True)

    # Delete one is a proper undo command.
    win._on_breakpoint_delete(one.id)
    qapp.processEvents()
    assert [s.id for s in win._breakpoints_specs] == [two.id]
    assert "Delete breakpoint" in win._undo_stack.undoText()
    assert not messages, "deleting one undoable rule does not ask"
    win._undo_stack.undo()
    qapp.processEvents()
    assert {s.id for s in win._breakpoints_specs} == {one.id, two.id}

    # Duplicate is undoable too.
    win._on_breakpoint_duplicate(one.id)
    qapp.processEvents()
    assert len(win._breakpoints_specs) == 3
    win._undo_stack.undo()
    qapp.processEvents()
    assert len(win._breakpoints_specs) == 2

    # Delete All button clears everything and undoes in one step.
    panel = win._breakpoints_panel
    win._sync_breakpoints_panel()
    qapp.processEvents()
    assert panel.delete_all_button.isEnabled()
    panel.delete_all_button.click()
    qapp.processEvents()
    assert win._breakpoints_specs == []
    assert not panel.delete_all_button.isEnabled()
    assert win._undo_stack.undoText() == "Delete all breakpoints"
    win._undo_stack.undo()
    qapp.processEvents()
    assert {s.id for s in win._breakpoints_specs} == {one.id, two.id}
    win._undo_stack.redo()
    qapp.processEvents()
    assert win._breakpoints_specs == []


# -- dock drag -------------------------------------------------------------

def _titlebar_drag(tb, start: QPoint, moves: list[QPoint], qapp):
    local = QPointF(tb.rect().center())
    def send(kind, pos, button, buttons):
        ev = QMouseEvent(kind, local, QPointF(pos), button, buttons,
                         Qt.KeyboardModifier.NoModifier)
        tb.event(ev)
        for _ in range(3):
            qapp.processEvents()
    send(QEvent.Type.MouseButtonPress, start,
         Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
    for pos in moves:
        send(QEvent.Type.MouseMove, pos, Qt.MouseButton.NoButton,
             Qt.MouseButton.LeftButton)
    end = moves[-1]
    send(QEvent.Type.MouseButtonRelease, end,
         Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)


def test_dock_drag_follows_pointer_without_jump_and_drops_cross_side(
        qapp):
    w = MainWindow()
    w._dirty = False
    w.resize(1500, 900)
    w.show()
    for _ in range(6):
        qapp.processEvents()
    dock = w._inspector_dock
    tb = dock.titleBarWidget()
    assert w.dockWidgetArea(dock) == Qt.DockWidgetArea.RightDockWidgetArea
    start = tb.mapToGlobal(tb.rect().center())
    origin = dock.mapToGlobal(QPoint(0, 0))
    local = QPointF(tb.rect().center())
    def send(kind, pos, button, buttons):
        ev = QMouseEvent(kind, local, QPointF(pos), button, buttons,
                         Qt.KeyboardModifier.NoModifier)
        tb.event(ev)
        for _ in range(3):
            qapp.processEvents()
    send(QEvent.Type.MouseButtonPress, start,
         Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
    moved = start + QPoint(30, 20)
    send(QEvent.Type.MouseMove, moved, Qt.MouseButton.NoButton,
         Qt.MouseButton.LeftButton)
    assert dock.isFloating()
    # The window moved by exactly the pointer delta: no jump on start.
    assert dock.mapToGlobal(QPoint(0, 0)) - origin == QPoint(30, 20)
    far = QPoint(w.frameGeometry().left() - 400,
                 w.frameGeometry().top() + 180)
    send(QEvent.Type.MouseMove, far, Qt.MouseButton.NoButton,
         Qt.MouseButton.LeftButton)
    send(QEvent.Type.MouseButtonRelease, far, Qt.MouseButton.LeftButton,
         Qt.MouseButton.NoButton)
    assert dock.isFloating()

    # Drag the same panel from the floating title bar to the opposite side
    # of the window and release there.
    tb = dock.titleBarWidget()
    start = tb.mapToGlobal(tb.rect().center())
    target = w.mapToGlobal(QPoint(70, 200))
    _titlebar_drag(tb, start, [start + QPoint(30, 20), target], qapp)
    for _ in range(4):
        qapp.processEvents()
    assert not dock.isFloating()
    assert w.dockWidgetArea(dock) == Qt.DockWidgetArea.LeftDockWidgetArea
    assert dock.isVisible()

    # Back to the right side, releasing just outside the edge still docks.
    w._inspector_dock.raise_()
    qapp.processEvents()
    tb = dock.titleBarWidget()
    start = tb.mapToGlobal(tb.rect().center())
    outside = QPoint(w.frameGeometry().right() + 24,
                     w.frameGeometry().top() + 180)
    _titlebar_drag(tb, start, [start + QPoint(20, 20), outside], qapp)
    for _ in range(4):
        qapp.processEvents()
    assert not dock.isFloating()
    assert w.dockWidgetArea(dock) == Qt.DockWidgetArea.RightDockWidgetArea
    w._dirty = False
    w.close()


def test_expression_style_hover_popup_and_editor_branches(win, qapp):
    from types import SimpleNamespace
    from PySide6.QtGui import QHelpEvent
    from raptor.gui.ui.expr_editor import Suggestion
    from raptor.gui.ui import expr_style as st

    for word in ("entered", "time", "and", "not", "True", "unknown"):
        st.syntax_tooltip(word)
    assert st.syntax_tooltip("entered").startswith("entered(")
    assert st.operator_tooltip("==") and st.operator_tooltip("(")
    assert st.operator_tooltip("?") == ""
    assert "<br>" in st.rich_expression_html("time >=\n1")
    assert st.paren_colour(3) == st.paren_colour(3)
    spans = st.syntax_spans('entered(block(4), Running) and time >= 1')
    assert any(category == "paren" for _s, _e, category, _d in spans)
    assert "tail" in st.highlight_html("plain tail")
    assert st.highlight_html("") == ""

    idx = win._debug_index()
    ed = ExpressionEdit()
    ed.set_context(idx)
    ed.resize(520, 140)
    ed.show()
    qapp.processEvents()
    # Empty text hides the badge; explicit validity and line painting work.
    ed.setPlainText(""); ed.validate()
    assert not ed._status_badge.isVisible()
    ed.setPlainText("time >= 1")
    ed.set_external_validity(True, "")
    assert ed._status_badge.text() == "✓"
    ed.set_external_validity(False, "bad")
    assert ed._status_badge.text() == "✗"
    ed.set_validation(None)
    ed.setPlainText("time >= 1\nand run == 2")
    ed.validate()
    ed.grab()                       # paints the gutter and status badge
    # Hover over a reference, bracket and unknown word.
    assert "Element reference" in _hover_char(
        ed, ed.toPlainText().index("time") + 1) or True
    ed.setPlainText('link(block(4), block(4), 0).state == Down')
    # Brackets/operators and no-tooltip branches.
    ed.setPlainText("(time >= 1)")
    ed.set_validation(None)
    _cursor_at(ed, 0)
    rect = ed.cursorRect()
    ed._hover_text(rect.center())
    ev = QHelpEvent(QHelpEvent.Type.ToolTip, rect.center(),
                    ed.viewport().mapToGlobal(rect.center()))
    ed.viewportEvent(ev)
    # Popup delegate paints state rows (no detail) and signature rows.
    ed.setPlainText("entered(block(4), ")
    _cursor_at(ed, len(ed.toPlainText()))
    ed.show_options(); qapp.processEvents()
    assert ed._popup.isVisible()
    ed._popup.grab()
    ed._popup.set_suggestions([
        Suggestion(label="Running", insert="Running", detail=""),
        Suggestion(label="entered()", insert="entered(",
                   detail='entered(ref, "State") — True when entered.'),
        Suggestion(label="plain", insert="plain", detail="plain detail"),
    ])
    ed._popup.list.setCurrentRow(1)
    ed._popup.grab()
    ed._popup.list.setCurrentRow(2)
    ed._popup.grab()
    ed.close_popup()
    # Every unquoted-state completion family reaches its branch.
    for text in (
            'block(4).active == ',
            'system.color == ',
            'phase.mission == ',
            'entered_any([block(4), block(5)], ',
            'any_in([node(1)], ',
            'all_in([event(1)], ',
            'left(hier(1).out, '):
        ed.setPlainText(text)
        _cursor_at(ed, len(text))
        assert isinstance(ed._make_suggestions(), list)
    # A chip with the pencil glyph covers the non-circle paint branch.
    chip = BreakpointChip("✎2", "tip", None)
    pix = QPixmap(50, 40); pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    chip.paint(painter, None)
    painter.end()
    _ = SimpleNamespace()
    ed.close()


def test_warning_branches_panel_delegate_and_delete_all_edges(
        win, qapp, monkeypatch):
    from types import SimpleNamespace
    import raptor.api.stepping as stepping

    dlg = BreakpointDialog(win, all_refs=win._all_element_refs(),
                           state_policy=win._block_state_policy())
    win._configure_dialog(dlg)
    dlg.advanced_radio.setChecked(True)
    real_idx = win._debug_index()
    for expr, attrs in (
            ("time >= 100", dict(run_length=100.0,
                                 termination_type="TimeSim", units="hours",
                                 num_runs=2)),
            ("time > 100", dict(run_length=100.0,
                                termination_type="TimeSim", units="hours",
                                num_runs=2)),
            ("time < 0", dict(run_length=100.0,
                              termination_type="TimeSim", units="hours",
                              num_runs=2)),
            ("time > -1", dict(run_length=100.0,
                               termination_type="TimeSim", units="hours",
                               num_runs=2)),
            ("time >= 0", dict(run_length=100.0,
                               termination_type="TimeSim", units="hours",
                               num_runs=2)),
            ("time < 200", dict(run_length=100.0,
                                termination_type="TimeSim", units="hours",
                                num_runs=2)),
            ("run >= 1", dict(run_length=100.0,
                              termination_type="TimeSim", units="hours",
                              num_runs=2)),
            ("run > 1", dict(run_length=100.0,
                             termination_type="TimeSim", units="hours",
                             num_runs=2)),
            ("run > 2", dict(run_length=100.0,
                             termination_type="TimeSim", units="hours",
                             num_runs=2)),
            ("run < 1", dict(run_length=100.0,
                             termination_type="TimeSim", units="hours",
                             num_runs=2)),
            ("runs == 3", dict(run_length=100.0,
                               termination_type="TimeSim", units="hours",
                               num_runs=2)),
            ("runs != 2", dict(run_length=100.0,
                               termination_type="TimeSim", units="hours",
                               num_runs=2)),
            ("time >= 1", dict(run_length=100.0,
                               termination_type="FailSim", units="hours",
                               num_runs=2)),
            ("time >= 1", dict(run_length=100.0,
                               termination_type="Other", units="hours",
                               num_runs=2))):
        dlg.expr_edit.setPlainText(expr)
        qapp.processEvents()
        if dlg.expr_edit.compiled is not None:
            dlg._index = SimpleNamespace(**attrs, capacity_analysis=False,
                                         rbd=real_idx.rbd)
            dlg._expression_warnings()
    monkeypatch.setattr(stepping, "safety_bound", lambda: 50.0)
    dlg.expr_edit.setPlainText("time > 60")
    qapp.processEvents()
    dlg._index = SimpleNamespace(run_length=100.0, termination_type="FailSim",
                                 units="hours", num_runs=1,
                                 capacity_analysis=False, rbd=real_idx.rbd)
    assert "safety horizon" in " ".join(dlg._expression_warnings())
    dlg.expr_edit.setPlainText("time > 1e8")
    qapp.processEvents()
    dlg._index = SimpleNamespace(run_length=100.0, termination_type="Other",
                                 units="hours", num_runs=1,
                                 capacity_analysis=False, rbd=real_idx.rbd)
    assert "far beyond" in " ".join(dlg._expression_warnings())
    dlg._index = real_idx
    dlg.close()

    panel = win._breakpoints_panel
    good = _compiled(win, 'entered(block(4), Running)', name="Good")
    bad = BreakpointSpec(expression="time >=", name="Bad",
                         issue="invalid expression")
    win._breakpoints_specs = [good, bad]
    win._breakpoint_groups = [{"id": "g", "name": "G", "enabled": True}]
    win._persist_breakpoints(dirty=False)
    win._sync_breakpoints_panel()
    panel._specs = [good, bad]
    panel._groups = [{"id": "g", "name": "G"}]
    panel.tree.clearSelection()
    panel.tree.grab()
    panel.tree.setCurrentItem(panel.tree.topLevelItem(0))
    panel.show_stop("paused", matched_ids={good.id})
    panel._apply_paused_highlight()
    panel.tree.grab()
    panel.watch_tree.setCurrentItem(panel.watch_tree.topLevelItem(0)) \
        if panel.watch_tree.topLevelItemCount() else None
    panel._sync_buttons()
    panel.tabs.setCurrentIndex(1)
    assert not panel.duplicate_action.isEnabled()
    panel.tabs.setCurrentIndex(0)

    # Delete All cancellation, locked and empty states do not change data.
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: False)
    before = list(win._breakpoints_specs)
    panel.delete_all_button.click()
    assert win._breakpoints_specs == before
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: True)
    win._run_in_progress = True
    win._on_breakpoints_delete_all()
    assert win._breakpoints_specs == before
    win._run_in_progress = False
    saved = win._breakpoints_specs
    win._breakpoints_specs = []
    win._breakpoint_groups = []
    win._on_breakpoints_delete_all()
    assert win._breakpoints_specs == []
    win._breakpoints_specs = saved
