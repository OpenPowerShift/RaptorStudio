"""The last PR #617 feedback round: Format, every error, percentages, state
lists, link-scoped completion, the filterable two-line completion list,
the one-line Watch editor, log-and-pause rules and default names."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from raptor.core.debug.breakpoints import (
    ACTIONS, BreakpointSpec, logs, pauses,
)
from raptor.core.debug.expr import (
    ExpressionError, compile_expression, compile_value_expression,
    evaluate_value, expression_errors, format_source, state_literal,
)
from raptor.core.debug.model_index import ModelIndex
from raptor.core.debug.refs import ElementKind, state_help, state_labels
from raptor.core.debug.store import from_dict, to_dict
from raptor.core.fileio.model_file import load_model_file
from raptor.gui.ui.breakpoint_dialog import BreakpointDialog
from raptor.gui.ui.expr_editor import ExpressionEdit, ExpressionLine
from raptor.gui.ui.main_window import MainWindow

WATER2 = "new_docs/models/Water2.rbds"       # Capacity Analysis on
HOSPITAL = "new_docs/models/HospitalPower.rbds"


@pytest.fixture(scope="module")
def water():
    return ModelIndex.from_rbd(load_model_file(WATER2))


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _close_new_windows():
    """Delete, with Qt, the parentless editors and popups a test built.

    The suite's hygiene reaps main windows and docks only; an editor left
    to the garbage collector (with its tool-tip popup, a child window) was
    torn down in the collector's order, which segfaulted CI. Only widgets
    without a parent are deleted -- a popup goes with its editor, and
    deleting it as well freed it twice."""
    from PySide6.QtCore import QEvent
    from shiboken6 import isValid
    app = QApplication.instance() or QApplication([])
    before = set(map(id, app.topLevelWidgets()))
    yield
    for widget in list(app.topLevelWidgets()):
        if id(widget) in before or not isValid(widget) \
                or widget.parent() is not None:
            continue
        # Only what these tests build on their own: Qt's shared windows
        # (the tool tip) and main windows are not ours to delete.
        from raptor.gui.ui.expr_editor import _SuggestionPopup
        if not isinstance(widget, (ExpressionEdit, _SuggestionPopup)):
            continue
        if isinstance(widget, ExpressionEdit):
            widget._auto_timer.stop()
            widget.close_popup()
        widget.close()
        widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


# ---- language -------------------------------------------------------------

def test_format_breaks_long_chains_and_indents_groups():
    src = ('entered(block("Pump_A"), [Repairing, RepHold]) and '
           '(block("Pump_B").state == Running or '
           'block("Pump_C").state == Failed) and time > 100')
    assert format_source(src) == (
        'entered(block("Pump_A"), [Repairing, RepHold])\n'
        'and (\n'
        '    block("Pump_B").state == Running\n'
        '    or block("Pump_C").state == Failed\n'
        ')\n'
        'and time > 100')
    # Short expressions stay on one line; formatting twice changes nothing.
    assert format_source('time > 5') == "time > 5"
    assert format_source(format_source(src)) == format_source(src)
    with pytest.raises(ExpressionError):
        format_source("time >")


def test_every_error_is_reported_not_only_the_first(water):
    src = ('block("Nope").state == Running and '
           'block("Nada").state == Running or zz == 1')
    errors = expression_errors(src, water)
    assert [src[e.pos:e.end] for e in errors] == [
        '"Nope"', '"Nada"', "zz"]
    assert expression_errors('block("Pump_A").state == Running',
                             water) == []
    # A syntax error stops the parse: reported alone.
    assert len(expression_errors('time > and', water)) == 1


def test_capacity_percentage_is_a_share_of_flow_generated(water):
    c = compile_expression("capacity.lost > 50%", water)
    assert c.source == "capacity.lost > 50%"
    ctx = SimpleNamespace(capacity_lost=60.0, capacity_generated=100.0)
    assert evaluate_value(c, ctx) is True
    ctx.capacity_lost = 40.0
    assert evaluate_value(c, ctx) is False
    for bad in ("time > 50%", "capacity.lost + 5% > 1", "50% > 5%"):
        with pytest.raises(ExpressionError, match="percentage"):
            compile_expression(bad, water)


def test_state_lists_bare_states_and_meanings(water):
    c = compile_expression(
        'entered(block("Pump_A"), [Repairing, RepHold])', water)
    assert c is not None
    compile_expression(
        'any_in([block("Pump_A"), block("Pump_B")], [Failed, PM])', water)
    # States are written bare unless the name would clash.
    assert state_literal("Repairing") == "Repairing"
    assert state_literal("time") == '"time"'
    # Workspace is never set, so it is not offered.
    assert "Workspace" not in [t for _l, t in state_labels(ElementKind.BLOCK)]
    meanings = {state_help("block", s) for s in
                ("Running", "Repairing", "RepHold", "Done", "PM")}
    assert len(meanings) == 5 and "" not in meanings


def test_log_and_pause_rules_round_trip(water):
    assert "log_pause" in ACTIONS
    c = compile_expression('block("Pump_A").state == Repairing', water)
    spec = BreakpointSpec(expression=c.source, compiled=c,
                          action="log_pause", message="Pump_A at {time}",
                          name="Breakpoint 1")
    assert logs(spec) and pauses(spec)
    specs, _active = from_dict(to_dict([spec]), index=water)
    assert specs[0].action == "log_pause"
    assert specs[0].message == "Pump_A at {time}"


# ---- editor ---------------------------------------------------------------

def _suggest(ed: ExpressionEdit, text: str):
    ed.setPlainText(text)
    cur = ed.textCursor()
    cur.setPosition(len(text))
    ed.setTextCursor(cur)
    return [s.label for s in ed._make_suggestions()]


def test_link_completion_is_scoped_to_real_links(qapp, water):
    ed = ExpressionEdit()
    ed.set_context(water)
    sources = _suggest(ed, "link(")
    assert sources and all(
        any(i.from_key == water.resolve_name(
            ElementKind(lbl.split("(")[0]),
            lbl.split('"')[1]).key for i in water.links.values())
        for lbl in sources)
    first = 'block("Pump_A")'
    assert _suggest(ed, f"link({first}, ") == ['node("Manifold")']
    assert _suggest(ed, f'link({first}, node("Manifold"), ') == ["0"]


def test_completion_list_filters_after_down_and_shows_two_lines(qapp,
                                                                water):
    ed = ExpressionEdit()
    ed.set_context(water)
    ed.show()
    ed.setFocus()
    QTest.keyClicks(ed, 'entered(block("Pump_A"), ')
    ed._show_suggestions(all_options=False)
    popup = ed._popup
    before = popup.list.count()
    QTest.keyClick(ed, Qt.Key.Key_Down)
    QTest.keyClicks(ed, "rephold")
    assert popup.filter_text() == "rephold"
    assert popup.list.count() < before
    labels = [popup.list.item(i).data(Qt.ItemDataRole.UserRole).label
              for i in range(popup.list.count())]
    assert labels[0] == "RepHold"
    # Typing went to the filter, not the expression.
    assert ed.toPlainText() == 'entered(block("Pump_A"), '
    # A long description wraps to a second line, not clipped at one.
    QTest.keyClick(ed, Qt.Key.Key_Escape)
    popup.set_suggestions([s for s in ed._make_suggestions()
                           if "any failure" in s.detail.lower()] or [])
    popup.resize(320, 200)
    if popup.list.count():
        assert popup.list.sizeHintForRow(0) > \
            popup.list.fontMetrics().height() * 1.6
    ed.close()


def test_format_and_wrap_tools_sit_above_the_text(qapp, water):
    ed = ExpressionEdit()
    ed.set_context(water)
    row = ed.tool_row()
    assert ed._status_badge.parent() is row
    assert ed.wrap_box.isChecked()
    ed.setPlainText('block("Pump_A").state == Running and '
                    'block("Pump_B").state == Running and '
                    'block("Pump_C").state == Running')
    ed.validate()
    assert ed.format_button.isEnabled()
    ed.format_expression()
    assert ed.toPlainText().count("\n") == 2
    ed.undo()
    assert "\n" not in ed.toPlainText()
    ed.wrap_box.setChecked(False)
    assert ed.lineWrapMode() == ed.LineWrapMode.NoWrap
    ed.setPlainText('block("X").state == Running and zz == 1')
    ed.validate()
    assert ed.status_text.text().startswith("2 problems")


def test_watch_entry_is_the_expression_editor(qapp, water):
    line = ExpressionLine()
    line.set_value_mode(True)
    line.set_context(water)
    line.setText('block("Pump_A").state')
    assert line.compiled is not None       # a value, not a condition
    got = []
    line.submitted.connect(lambda: got.append(line.text()))
    QTest.keyClick(line, Qt.Key.Key_Return)
    assert got == ['block("Pump_A").state']
    assert "\n" not in line.toPlainText()
    assert compile_value_expression("time", water) is not None


# ---- dialog and panel -----------------------------------------------------

@pytest.fixture
def win(qapp):
    w = MainWindow()
    w.resize(1400, 900)
    w.show()
    w._load_into_app(load_model_file(WATER2), WATER2)
    qapp.processEvents()
    w._dirty = False
    w._debug_dirty = False
    yield w
    w._dirty = False
    w._debug_dirty = False
    w.close()


def _dialog(win):
    dlg = BreakpointDialog(win, all_refs=win._all_element_refs(),
                           state_policy=win._block_state_policy())
    win._configure_dialog(dlg)
    return dlg


def test_default_names_count_up_and_follow_the_action(win):
    idx = win._debug_index()
    c = compile_expression("time > 1", idx)
    win._breakpoints_specs = [
        BreakpointSpec(expression=c.source, compiled=c, name="Breakpoint 1"),
        BreakpointSpec(expression=c.source, compiled=c, name="Logpoint 3"),
        BreakpointSpec(expression=c.source, compiled=c, name="Pump watch")]
    assert win._next_breakpoint_number() == 4
    # A rule the user named counts too: the next is not "Breakpoint 1" again.
    del win._breakpoints_specs[:2]
    assert win._next_breakpoint_number() == 2
    dlg = _dialog(win)
    dlg.set_default_name(4)
    assert dlg.name_edit.text() == "Breakpoint 4"
    dlg.log_radio.setChecked(True)
    assert dlg.name_edit.text() == "Logpoint 4"
    dlg.name_edit.setText("My rule")
    dlg.pause_radio.setChecked(True)
    assert dlg.name_edit.text() == "My rule"
    dlg.close()


def test_message_tab_takes_the_example_and_insert_value_menu(win, qapp):
    dlg = _dialog(win)
    dlg.show()
    dlg.log_pause_radio.setChecked(True)
    qapp.processEvents()
    assert dlg.message_edit.text() == ""
    example = dlg.message_edit.placeholderText()
    dlg.message_edit.setFocus()
    QApplication.sendEvent(dlg.message_edit, QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier))
    assert dlg.message_edit.text() == example
    values = dict(dlg._message_values())
    assert "{time}" in values.values() and "{capacity.lost}" in \
        values.values()
    dlg.close()


def test_clicking_outside_the_panel_clears_its_selection(win, qapp):
    panel = win._breakpoints_panel
    idx = win._debug_index()
    c = compile_expression("time > 1", idx)
    win._breakpoints_specs = [BreakpointSpec(
        expression=c.source, compiled=c, name="Breakpoint 1")]
    win._sync_breakpoints_panel()
    assert panel.tree.topLevelItemCount() == 1
    panel.tree.setCurrentItem(panel.tree.topLevelItem(0))
    assert panel.tree.selectedItems()
    other = QLineEdit(win)
    other.show()
    panel._on_app_focus_changed(panel.tree, other)
    assert not panel.tree.selectedItems()


# ---- review fixes ----------------------------------------------------------

def test_format_keeps_non_ascii_names_and_percent_digits(water):
    assert format_source('block("ポンプA").state == Running') == \
        'block("ポンプA").state == Running'
    c = compile_expression("capacity.lost > 12.3456789%", water)
    from raptor.core.debug.expr import render_ast
    assert render_ast(c.ast, water) == "capacity.lost > 12.3456789%"
    # Mixed and / or: the inner chain gets brackets when laid out.
    out = format_source(
        'block("Pump_A").state == Running or block("Pump_B").state == '
        'Running and block("Pump_C").state == Failed')
    assert "or (\n" in out


def test_a_state_list_is_entered_as_a_set():
    from raptor.core.debug.refs import state_matches
    kind = ElementKind.BLOCK
    assert state_matches(kind, "RepHold", "Repairing|RepHold")
    assert not state_matches(kind, "Running", "Repairing|RepHold")
    # RepHold -> Repairing moves inside the set: neither entered nor left.
    entered = (not state_matches(kind, "RepHold", "Repairing|RepHold")
               and state_matches(kind, "Repairing", "Repairing|RepHold"))
    assert not entered


def test_watch_entry_keeps_spaces_and_has_no_format(qapp, water):
    line = ExpressionLine()
    line.set_value_mode(True)
    line.set_context(water)
    line.setText('x == "a  b"\n  and y')
    assert line.text() == 'x == "a  b" and y'
    line.setText('block("Pump_A").state == Running or '
                 'block("Pump_B").state == Running or '
                 'block("Pump_C").state == Running')
    QTest.keyClick(line, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier
                   | Qt.KeyboardModifier.ShiftModifier)
    assert "\n" not in line.toPlainText()


def test_backspace_on_an_empty_filter_leaves_the_text_alone(qapp, water):
    ed = ExpressionEdit()
    ed.set_context(water)
    ed.show()
    ed.setFocus()
    QTest.keyClicks(ed, "block(")
    ed._show_suggestions(all_options=False)
    QTest.keyClick(ed, Qt.Key.Key_Down)
    QTest.keyClicks(ed, "p")
    QTest.keyClick(ed, Qt.Key.Key_Backspace)
    QTest.keyClick(ed, Qt.Key.Key_Backspace)
    assert ed.toPlainText() == "block("
    assert not ed._popup.filtering
    ed.close()


def test_completion_rows_keep_their_own_descriptions(qapp):
    from raptor.gui.ui.expr_editor import Suggestion, _SuggestionPopup
    popup = _SuggestionPopup()
    popup.resize(400, 200)
    delegate = popup.list.itemDelegate()
    for n in range(5):
        popup.set_suggestions([Suggestion(label=f"S{i}", insert=f"S{i}",
                                          detail=f"D{n}-{i}")
                               for i in range(4)])
        for i in range(4):
            sug = popup.list.item(i).data(Qt.ItemDataRole.UserRole)
            assert delegate._fitted(sug, 300)[0] == f"D{n}-{i}"


def test_state_completion_inside_a_list_and_link_kinds(qapp, water):
    ed = ExpressionEdit()
    ed.set_context(water)
    assert _suggest(ed, 'entered(block("Pump_A"), [Repairing, Re')[:2] == [
        "Repairing", "RepHold"]
    assert _suggest(ed, "link(bl") == ["block()"]


def test_terminate_after_continue_runs_keeps_the_earlier_runs(qapp):
    import time

    from raptor.core.debug.breakpoints import compile_spec_expression
    w = MainWindow()
    w.resize(1400, 900)
    w.show()
    w._load_into_app(load_model_file(WATER2), WATER2)
    qapp.processEvents()
    w._set_exp_field("trials", 4)
    idx = w._debug_index()
    spec = BreakpointSpec(expression="run == 3 and time > 100", name="R3")
    compile_spec_expression(spec, idx,
                            capacity_analysis=idx.capacity_analysis)
    w._breakpoints_specs = [spec]
    w._breakpoints_active = True
    w._persist_breakpoints(dirty=False)
    w._sync_breakpoints_panel()
    w._refresh_commands()
    w._step_continue_all_action.trigger()
    end = time.monotonic() + 60
    while w._step_continue_state is not None and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.005)
    assert w._step_session.run_index == 2
    w._terminate_action.trigger()
    end = time.monotonic() + 60
    while (w._step_session is not None
           or w._step_finalize_state is not None) and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    sel = w._results._run_selector
    assert [sel.itemText(i) for i in range(sel.count())] == [
        "Run 1", "Run 2", "Run 3"]
    w._dirty = False
    w._debug_dirty = False
    w.close()
