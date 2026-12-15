"""Focused coverage for the debugger editor, builder, groups, help and chips."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QPoint
from PySide6.QtGui import QKeyEvent, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QApplication, QGraphicsScene, QGraphicsSceneMouseEvent, QWidget,
)

from raptor.core.debug.breakpoints import BreakpointSpec
from raptor.core.debug.expr import ExpressionError
from raptor.core.debug.model_index import ModelIndex
from raptor.core.debug.refs import ElementKind
from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui import expr_editor
from raptor.gui.ui.breakpoint_chips import (
    BreakpointChip, anchor_link_midpoint, anchor_top_right,
)
from raptor.gui.ui.expr_builder import (
    ExpressionBuilderPane, _as_kind, ref_call,
)
from raptor.gui.ui.expr_editor import (
    ExpressionEdit, Suggestion, _SuggestionPopup, state_colour,
    state_swatch_icon,
)
from raptor.gui.ui.expression_help import (
    ExpressionHelpDialog, show_expression_help,
)
from raptor.gui.ui.group_dialog import GroupDialog, _safe_int

pytestmark = pytest.mark.gui
MODEL = "tests/golden/TwoBlockRedundancy/input.rbd"
HIER = "tests/golden/HierarchyExample/input.rbd"
PHASED = "tests/golden/Phasing1/input.rbd"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def idx():
    return ModelIndex.from_rbd(load_rbd(MODEL))


@pytest.fixture(scope="module")
def hier_idx():
    return ModelIndex.from_rbd(load_rbd(HIER))


@pytest.fixture(scope="module")
def phased_idx():
    return ModelIndex.from_rbd(load_rbd(PHASED))


def _key(key, text="", modifiers=Qt.KeyboardModifier.NoModifier):
    return QKeyEvent(QEvent.Type.KeyPress, key, modifiers, text)


# ---- editor / highlighting / popup ---------------------------------------

def test_state_colours_and_swatches_cover_every_family(qapp):
    assert state_colour("block", "Running")
    assert state_colour("block", "Failed")
    assert state_colour("hier", "AllUp")
    assert state_colour("node", "Down")
    assert state_colour("event", "Failure")
    assert state_colour("link", "LinkDown")
    assert state_colour("colour", "Red")
    assert state_colour("active", "Active")
    assert state_colour("mission", "Mission")
    assert state_colour("unknown", "x") is None
    assert not state_swatch_icon("block", "Failed").isNull()
    assert not state_swatch_icon("block", "Running").isNull()
    # Unknown family falls back to muted without failing.
    assert not state_swatch_icon("unknown", "x").isNull()


def test_state_token_and_chip_colours_meet_wcag(qapp):
    from raptor.gui.resources.design_tokens import (
        DARK_COLOUR, HIGH_CONTRAST_DARK, HIGH_CONTRAST_LIGHT, LIGHT_COLOUR,
    )
    from raptor.gui.ui.contrast import contrast_ratio
    from raptor.gui.ui.expr_editor import accessible_state_highlight
    themes = (LIGHT_COLOUR, DARK_COLOUR, HIGH_CONTRAST_LIGHT,
              HIGH_CONTRAST_DARK)
    families = {
        "block": ("Running", "Repairing", "RepHold", "Done", "Idle",
                  "Standby", "PM", "PMhold", "Failed"),
        "node": ("AllUp", "Down", "Degraded", "NodeIdle", "NodePM",
                 "NodeStandby"),
        "event": ("Armed", "Success", "Failure"),
        "colour": ("Green", "Yellow", "Red", "Done"),
        "active": ("Active", "Cut", "Linked"),
        "mission": ("Mission", "NonMission"),
    }
    for colours in themes:
        for family, tokens in families.items():
            for token in tokens:
                base = state_colour(family, token)
                bg, fg = accessible_state_highlight(
                    base, colours["surface"])
                assert contrast_ratio(bg, fg.name()) >= 7.0, (
                    family, token, bg, fg.name())
        # Interactive chips keep a 3:1 boundary against the canvas and
        # 4.5:1 label/focus ink in every variant and theme.
        for kwargs in ({}, {"dimmed": True}, {"warn": True},
                       {"log_only": True}):
            fill = BreakpointChip.fill_colour(colours, **kwargs).name()
            assert contrast_ratio(fill, colours["canvas"]) >= 3.0, kwargs
            ink = expr_editor.readable_text_colour(fill).name()
            assert contrast_ratio(fill, ink) >= 4.5, kwargs


def test_suggestion_popup_keyboard_and_empty_pick(qapp):
    p = _SuggestionPopup()
    picked = []
    p.chosen.connect(picked.append)
    s1 = Suggestion("block()", "block(", "signature — summary",
                    swatch_family="block", swatch_token="Running")
    s2 = Suggestion("time", "time")
    p.set_suggestions([s1, s2])
    assert p.list.count() == 2
    p.keyPressEvent(_key(Qt.Key.Key_Down))
    p.keyPressEvent(_key(Qt.Key.Key_Up))
    p.keyPressEvent(_key(Qt.Key.Key_Return))
    assert picked and picked[-1].label == "block()"
    # Empty selection is ignored, not fatal.
    p.list.clear()
    p._pick()
    # Esc closes; Down/Up on empty and another key still accept cleanly.
    p.keyPressEvent(_key(Qt.Key.Key_Down))
    p.keyPressEvent(_key(Qt.Key.Key_Up))
    p.keyPressEvent(_key(Qt.Key.Key_Escape))
    p.keyPressEvent(_key(Qt.Key.Key_A, "a"))
    # Empty suggestions hide the popup and reset visible state.
    p.set_suggestions([])
    p.show()
    p.set_suggestions([])
    p.hide()


def test_expression_edit_validation_error_focus_and_events(qapp, idx, monkeypatch):
    parent = QWidget()
    ed = ExpressionEdit(parent)
    # No index: suggests nothing, validates empty.
    assert ed._make_suggestions() == []
    ed.validate()
    assert ed.compiled is None
    assert ed.validation_error is not None
    assert ed.expression() == ""
    ed.set_validation(ExpressionError("boom", 1, 3))
    ed.set_expression('block(4).state == "Running"')
    assert ed.expression() == 'block(4).state == "Running"'
    ed.set_context(idx, False)
    assert ed.compiled is not None
    ed.jump_to_error()          # no error: no-op
    ed.set_expression('block(4).state == "Bogus"')
    assert ed.validation_error is not None
    ed.jump_to_error()
    assert ed.textCursor().position() >= 0
    ed.set_validation(None)
    assert ed.validation_error is None
    # RecursionError from the compiler becomes a friendly validation error.
    monkeypatch.setattr(expr_editor, "compile_expression",
                        lambda *a, **k: (_ for _ in ()).throw(RecursionError()))
    ed.set_plain_text = None
    ed.setPlainText("time >= 0")
    assert "nested too deeply" in ed._error.message
    monkeypatch.undo()
    # F1 via event() override and keyPressEvent; help requested.
    help_seen, tokens_seen = [], []
    ed.help_requested.connect(lambda: help_seen.append(1))
    ed.token_clicked.connect(tokens_seen.append)
    assert ed.event(_key(Qt.Key.Key_F1))
    ed.keyPressEvent(_key(Qt.Key.Key_F1))
    assert len(help_seen) == 2
    ed.set_context(idx, False)
    ed.setPlainText("sys")
    cur = ed.textCursor()
    cur.movePosition(cur.MoveOperation.End)
    ed.setTextCursor(cur)
    ed.show_completion()
    assert ed._popup_visible
    # Typing while the popup is open filters it; Esc closes it.
    ed._on_text_changed()
    ed.keyPressEvent(_key(Qt.Key.Key_Escape))
    assert not ed._popup_visible
    # Ctrl+Space and ? open the popup; '?' inside a string does not.
    ed.setPlainText("")
    ed.keyPressEvent(_key(Qt.Key.Key_Space, " ",
                          Qt.KeyboardModifier.ControlModifier))
    assert ed._popup_visible
    ed.close_popup()
    ed.keyPressEvent(_key(Qt.Key.Key_Question, "?"))
    assert ed._popup_visible
    ed.close_popup()
    ed.setPlainText('block("')
    cur = ed.textCursor()
    cur.movePosition(cur.MoveOperation.End)
    ed.setTextCursor(cur)
    ed.keyPressEvent(_key(Qt.Key.Key_Question, "?"))
    assert not ed._popup_visible
    # Auto-complete triggers after dot, paren, quote and identifier.
    monkeypatch.setattr(ed, "hasFocus", lambda: True)
    for text in ("block(4).", "block(", 'block("', "sys"):
        ed.close_popup()
        ed.setPlainText(text)
        cur = ed.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        ed.setTextCursor(cur)
        ed._auto_complete()
    # Inserting a construct ending in "(" reopens argument completion.
    ed.close_popup()
    ed.setPlainText("block(")
    cur = ed.textCursor()
    cur.movePosition(cur.MoveOperation.End)
    ed.setTextCursor(cur)
    ed._insert_suggestion(Suggestion(
        label="block()", insert="block(", replace_start=0, replace_end=6))
    assert ed._popup_visible
    ed.close_popup()
    parent.close()


def test_expression_edit_completion_branches_and_tokens(qapp, idx, monkeypatch):
    ed = ExpressionEdit()
    ed.set_context(idx, False)
    # State families: active, hier in/out, colour, mission, entered, any.
    for text in (
            'block(4).active == "',
            'hier(1).out.status == "',
            'hier(1).in.status == "',
            'hier(1).status == "',
            'system.color == "',
            'phase.mission == "',
            'entered(block(4), "',
            'node(1).state == "',
            'event(1).state == "',
            'link(block(4), block(4), 0).state == "',
            'entered_any([block(4), node(1)], "',
            'any_in([node(1)], "',
            'all_in([event(1)], "'):
        ed.setPlainText(text)
        cur = ed.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        ed.setTextCursor(cur)
        assert isinstance(ed._make_suggestions(), list)
    # Constructor arg assist for each constructor and duplicate labels.
    for text in ("block(", "node(", "hier(", "resource(", "spare_pool("):
        ed.setPlainText(text)
        cur = ed.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        ed.setTextCursor(cur)
        ed._make_suggestions()
    ed.setPlainText("block(")
    cur = ed.textCursor()
    cur.movePosition(cur.MoveOperation.End)
    ed.setTextCursor(cur)
    assert ed._make_suggestions()
    # Dot properties: system, phase, hierarchy in/out, hierarchy fields,
    # node flow capacity on/off, partial property names.
    for text in ("system.", "phase.", "hier(1).", "hier(1).out.",
                 "node(1).", "block(4).st", "system.co"):
        ed.setPlainText(text)
        cur = ed.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        ed.setTextCursor(cur)
        ed._make_suggestions()
    ed.set_context(idx, True)
    ed.setPlainText("node(1).")
    cur = ed.textCursor()
    cur.movePosition(cur.MoveOperation.End)
    ed.setTextCursor(cur)
    ed._make_suggestions()
    # All-options fallback and an identifier that matches nothing.
    ed.setPlainText("zzzz")
    cur = ed.textCursor()
    cur.movePosition(cur.MoveOperation.End)
    ed.setTextCursor(cur)
    assert ed._make_suggestions(all_options=True)
    # Within a string, existing closing quote/paren suppresses suffix.
    ed.setPlainText('block("Pump")')
    cur = ed.textCursor()
    cur.setPosition(7)
    ed.setTextCursor(cur)
    ed._make_suggestions()
    # Click just after a token and click on empty space.
    ed.setPlainText('block(4).state == "Running"')
    assert ed._token_at(0) is not None
    assert ed._token_at(1000) is None
    assert ed._token_at(3) is not None
    ed.set_expression('block(4).state == "Running"')
    tok = ed._tokens[0]
    ed.select_token(tok)
    assert ed.textCursor().selectionStart() == tok.start
    # Mouse press/release on a token emits token_clicked; dragging does not.
    from PySide6.QtTest import QTest
    ed.resize(400, 100)
    ed.show()
    cursor = ed.textCursor()
    cursor.setPosition(tok.start + 1)
    ed.setTextCursor(cursor)
    rect = ed.cursorRect()
    QTest.mousePress(ed.viewport(), Qt.MouseButton.LeftButton,
                     pos=rect.center())
    QTest.mouseRelease(ed.viewport(), Qt.MouseButton.LeftButton,
                       pos=rect.center())
    QTest.mouseClick(ed.viewport(), Qt.MouseButton.RightButton,
                     pos=rect.center())
    ed._press_pos = QPoint(0, 0)
    QTest.mouseRelease(ed.viewport(), Qt.MouseButton.LeftButton,
                       pos=rect.center())
    ed.close()


# ---- builder --------------------------------------------------------------

def test_builder_every_subject_values_and_signals(qapp, idx, phased_idx):
    p = ExpressionBuilderPane()
    fields, conditions, help_seen = [], [], []
    p.insert_field.connect(fields.append)
    p.insert_condition.connect(conditions.append)
    p.help_requested.connect(lambda: help_seen.append(1))
    p.help_button.click()
    assert help_seen
    # No index: no field expression; emit is a no-op.
    p._emit_field()
    p._emit_condition()
    assert p._field_expr() is None
    p.set_context(idx, False)
    p.set_context(phased_idx, True)
    # Walk every subject and every field; cycle value types/operators.
    for i in range(p.subject_combo.count()):
        p.subject_combo.setCurrentIndex(i)
        for j in range(p.field_combo.count()):
            p.field_combo.setCurrentIndex(j)
            p._refresh_value()
            expr = p._field_expr()
            if expr:
                p._emit_field()
                p._emit_condition()
        p.target_combo.setCurrentIndex(
            min(1, p.target_combo.count() - 1))
        p._refresh_fields()
    assert fields and conditions
    # _value_literal variants: integer, float, invalid, text, state fallback.
    p._type = "number"
    p.number_edit.setText("42")
    assert p._value_literal() == "42"
    p.number_edit.setText("4.5")
    assert p._value_literal() == "4.5"
    p.number_edit.setText("bad")
    assert p._value_literal() == "0"
    p._type = "text"
    p.text_value.setText("hi")
    assert p._value_literal() == '"hi"'
    p._type = "state"
    p.combo_value.clear()
    p.combo_value.addItem("Running")
    assert p._value_literal() == '"Running"'
    # Empty/unknown state and no-target conditions.
    p.combo_value.clear()
    p._value_literal()
    p.subject_combo.setCurrentIndex(
        p.subject_combo.findData(ElementKind.RESOURCE))
    p.target_combo.clear()
    assert p._field_expr() is None
    p._emit_condition()
    # Capacity subject fields depend on capacity analysis.
    p.set_context(phased_idx, False)
    p.subject_combo.setCurrentIndex(p.subject_combo.findData("capacity"))
    assert p.field_combo.count() == 0
    p.set_context(phased_idx, True)
    p.subject_combo.setCurrentIndex(p.subject_combo.findData("capacity"))
    assert p.field_combo.count() > 0
    # Time / run fields work without a target; _current out of range.
    for key in ("time", "run", "runs", "event_count"):
        p.subject_combo.setCurrentIndex(p.subject_combo.findData(key))
        assert p._field_expr() is not None
    p._field_specs = []
    p.field_combo.clear()
    assert p._current()["type"] == "text"
    # _as_kind and ref_call special cases.
    assert _as_kind("bogus") is None
    assert _as_kind("phase") is None
    link = next(iter(phased_idx.links.values())).ref
    assert ref_call(link, phased_idx).startswith("link(")
    incomplete = SimpleNamespace(kind=ElementKind.LINK, from_ref=None,
                                 to_ref=None, label=lambda: "L", name="L")
    assert ref_call(incomplete, phased_idx) == 'link("L")'
    res = phased_idx.resources[0]
    assert ref_call(res, phased_idx).startswith("resource(")
    phase = phased_idx.phases[0]
    assert ref_call(phase, phased_idx) == f"phase.index == {phase.id}"
    # Internal in/out nodes compile through the hierarchy ref when present.
    h = next(iter(phased_idx.kind_refs(ElementKind.HIER)))
    fake_node = SimpleNamespace(
        kind=ElementKind.NODE, id=123, key=("node", 123),
        label=lambda: "N", name="N")
    phased_idx.node_types[123] = 4
    phased_idx.element_hier[("node", 123)] = h.id
    info = phased_idx.hiers.get(h.id, {})
    info["in_id"] = 123
    assert ref_call(fake_node, phased_idx).endswith(".in")
    info["in_id"] = 0
    assert ref_call(fake_node, phased_idx).endswith(".out")
    p.close()


# ---- group dialog ---------------------------------------------------------

def test_group_dialog_all_run_modes_policies_and_safe_int(qapp):
    assert _safe_int(True, 9, 0, 10) == 9
    assert _safe_int(float("nan"), 4, 0, 10) == 4
    assert _safe_int("bad", 5, 0, 10) == 5
    assert _safe_int(99, 5, 0, 10) == 10
    specs = [BreakpointSpec(id="a", name="A"), BreakpointSpec(id="b", name="B")]
    parent = QWidget()
    for runs, rf, rt, expect in (
            ("all", None, None, (None, None)),
            ("only", 2, 2, (2, 2)),
            ("from", 2, None, (2, None)),
            ("upto", None, 3, (None, 3)),
            ("range", 2, 3, (2, 3))):
        group = {"id": "g", "name": "G", "enabled": False,
                 "match": "any", "fire_on": "level", "timing": "instant",
                 "ignore_first": 2, "every_n": 3,
                 "run_from": rf, "run_to": rt}
        dlg = GroupDialog(parent, specs=specs, selected_ids={"a"},
                          group=group)
        assert dlg.windowTitle() == "Edit group"
        assert dlg.match_combo.currentData() == "any"
        assert dlg.fire_combo.currentData() == "level"
        assert dlg.timing_combo.currentData() == "instant"
        assert dlg.enabled_box.isChecked() is False
        dlg.runs_combo.setCurrentIndex(dlg.runs_combo.findData(runs))
        dlg._runs_sync()
        dlg._accept()
        res = dlg.result_group()
        assert res is not None and (res["run_from"], res["run_to"]) == expect
        assert res["ignore_first"] == 2 and res["every_n"] == 3
        assert res["member_ids"] == ["a"]
        assert not dlg.error.text()
        dlg.close()
    # A group with invalid enum/run values falls back to safe defaults.
    bad = GroupDialog(parent, specs=specs, selected_ids=set(),
                      group={"id": "g", "match": "bogus",
                             "fire_on": "bogus", "timing": "bogus",
                             "ignore_first": "nan", "every_n": "bad",
                             "run_from": float("inf"), "run_to": "x"})
    assert bad.match_combo.currentData() == "all"
    assert bad.fire_combo.currentData() == "rising_edge"
    assert bad.timing_combo.currentData() == "entry"
    bad.member_list.item(1).setCheckState(Qt.CheckState.Checked)
    bad._accept()
    assert bad.result_group()["member_ids"] == ["b"]
    bad.close()
    parent.close()


# ---- expression help ------------------------------------------------------

def test_expression_help_anchor_search_and_show(qapp, monkeypatch):
    parent = QWidget()
    dlg = ExpressionHelpDialog(parent, anchor="functions")
    assert dlg.search_status.text() == ""
    dlg._find_next("   ")
    assert dlg.search_status.text() == ""
    dlg._find_next("entered")
    assert dlg.search_status.text() == ""
    dlg._find_next("entered")
    assert dlg.search_status.text() == ""
    dlg.search_edit.setText("zzzz-no-such-text")
    assert "No matches" in dlg.search_status.text()
    dlg.close()
    parent.close()
    from raptor.gui.ui import modality
    seen = []
    monkeypatch.setattr(modality, "exec_dialog",
                        lambda d: seen.append(d))
    show_expression_help(None)
    assert len(seen) == 1


# ---- breakpoint chips -----------------------------------------------------

def test_breakpoint_chip_paint_clicks_keys_and_anchors(qapp, monkeypatch):
    scene = QGraphicsScene()
    clicked = []
    for kwargs in ({}, {"dimmed": True}, {"warn": True},
                   {"log_only": True}):
        chip = BreakpointChip("●2", "tip", lambda c=clicked: c.append(1),
                              **kwargs)
        scene.addItem(chip)
        pix = QPixmap(60, 40)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        chip.paint(painter, None)
        painter.end()
        monkeypatch.setattr(chip, "hasFocus", lambda: True)
        painter = QPainter(pix)
        chip.paint(painter, None)
        painter.end()
        # Left click and keyboard activation; right click/key pass through.
        ev = QGraphicsSceneMouseEvent(QEvent.Type.GraphicsSceneMousePress)
        ev.setButton(Qt.MouseButton.LeftButton)
        chip.mousePressEvent(ev)
        ev2 = QGraphicsSceneMouseEvent(QEvent.Type.GraphicsSceneMousePress)
        ev2.setButton(Qt.MouseButton.RightButton)
        chip.mousePressEvent(ev2)
        chip.keyPressEvent(_key(Qt.Key.Key_Return))
        chip.keyPressEvent(_key(Qt.Key.Key_Space))
        chip.keyPressEvent(_key(Qt.Key.Key_A, "a"))
        scene.removeItem(chip)
    assert len(clicked) >= 8
    # Chip with no callback does nothing on activation.
    plain = BreakpointChip("x", "t", None)
    ev = QGraphicsSceneMouseEvent(QEvent.Type.GraphicsSceneMousePress)
    ev.setButton(Qt.MouseButton.LeftButton)
    plain.mousePressEvent(ev)
    plain.keyPressEvent(_key(Qt.Key.Key_Return))
    # Anchors: normal and fallback paths.
    path = QPainterPath()
    path.moveTo(0, 0)
    path.lineTo(10, 0)
    fake = SimpleNamespace(
        path=lambda: path,
        mapToScene=lambda p: p,
        sceneBoundingRect=lambda: QRectF(0, 0, 10, 10))
    assert isinstance(anchor_link_midpoint(fake), QPointF)
    assert anchor_top_right(fake) == QPointF(10, 0)
    broken = SimpleNamespace(
        path=lambda: (_ for _ in ()).throw(RuntimeError()),
        sceneBoundingRect=lambda: QRectF(0, 0, 10, 10))
    assert anchor_link_midpoint(broken) == QPointF(5, 5)
