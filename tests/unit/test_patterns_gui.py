"""The Patterns dialog, its undo step and its layout in every language (#759)."""
from __future__ import annotations

import copy

import pytest

pytest.importorskip("PySide6")

from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QCheckBox, QLabel, QRadioButton, QScrollArea)

from raptor.api import patterns as P
from raptor.api.patterns.answers import COMMON_CAUSE, FAULT_ISOLATION
from raptor.core.edit.new_model import build_new_model
from raptor.gui import i18n
from raptor.gui.ui.pattern_dialog import PatternDialog
from raptor.gui.ui.pattern_diagram import CAUSE

LANGUAGES = ("en", "de", "es", "ja", "pt_BR", "zh_CN")


@pytest.fixture(autouse=True)
def _no_quick_run(monkeypatch):
    """The quick simulation has its own tests; here it only costs time."""
    monkeypatch.setattr(PatternDialog, "_start_run", lambda self: None)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def main_window(qapp):
    from raptor.gui.ui.main_window import MainWindow
    w = MainWindow()
    w.show()
    w._load_into_app(build_new_model(), None)
    qapp.processEvents()
    yield w
    w._dirty = False
    w.close()
    w.deleteLater()


@pytest.fixture
def dialog(qapp):
    made = []

    def make(rbd=None, **kw):
        d = PatternDialog(None, rbd or build_new_model(), **kw)
        made.append(d)
        return d
    yield make
    for d in made:
        d.reject()
        d.deleteLater()
    qapp.processEvents()


def _type(edit, text):
    edit.setText(text)
    edit.textEdited.emit(text)


@pytest.mark.parametrize("kind", [FAULT_ISOLATION, COMMON_CAUSE])
def test_choose_change_and_place(dialog, kind):
    d = dialog()
    assert not d.place_button.isVisibleTo(d)
    d.choose_kind(kind)
    d.count.setValue(9)
    d._pick(6)
    d._replan()
    assert d.place_button.isEnabled()
    d._accept()
    assert d.result_plan is not None
    assert len(d.result_plan.model.patterns[d.result_plan.anchor]["members"]) == 9


def test_rows_change_together(dialog):
    d = dialog()
    d.choose_kind(FAULT_ISOLATION)
    d.table.selectAll()
    _type(d.repair, "12")
    assert {m.repair.params[0] for m in d.answers.members} == {"12"}


def test_a_bad_answer_says_why_and_cannot_be_placed(dialog):
    d = dialog()
    d.choose_kind(FAULT_ISOLATION)
    _type(d.fields["isolate"], "-1")
    d._replan()
    assert not d.place_button.isEnabled()
    assert d.message.text()


def test_unlike_units_show_the_beta_note(dialog):
    d = dialog()
    d.choose_kind(COMMON_CAUSE)
    d.cause_beta.setChecked(True)
    d.answers.members[1].life.params[0] = "9000"
    d._replan()
    assert "geometric mean" in d.message.text()
    assert d.place_button.isEnabled()


def test_every_section_of_200_can_be_shown(dialog):
    d = dialog()
    d.choose_kind(FAULT_ISOLATION)
    d.resize(1180, 760)
    d.count.setValue(200)
    d._replan()
    for i in (0, 1, 99, 198, 199):
        d._pick(i)
        d.diagram.grab()
        assert d.diagram.chosen == i
    for stage in d.stage_buttons:
        stage.click()
        assert d.diagram.stage == stage.property("stage")


# -- the window --------------------------------------------------------------

def _everything(rbd):
    return copy.deepcopy(({n: (list(s.columns), s.rows) for n, s in rbd.sections.items()},
                          rbd.patterns, rbd.tags, rbd.formulas))


def test_one_undo_step_restores_the_model_exactly(main_window):
    win = main_window
    before = _everything(win._rbd)
    steps = win._undo_stack.count()
    plan = P.plan(win._rbd, P.new_answers(COMMON_CAUSE))
    win._place_plan(plan, new=True)
    placed = _everything(win._rbd)
    assert placed != before and win._rbd.patterns
    assert win._undo_stack.count() == steps + 1
    win._undo_stack.undo()
    assert _everything(win._rbd) == before
    win._undo_stack.redo()
    assert _everything(win._rbd) == placed


def test_edit_pattern_opens_it_and_names_a_hand_edit(main_window, dialog):
    win = main_window
    plan = P.plan(win._rbd, P.new_answers(FAULT_ISOLATION))
    win._place_plan(plan, new=True)
    opened = []
    win._open_pattern_dialog = opened.append
    win._on_patterns()                    # the placed hierarchy is selected
    assert opened == [plan.anchor]
    d = dialog(win._rbd, anchor=plan.anchor)
    assert d.findChild(QLabel, "PatternHandEdits") is None
    record = win._rbd.patterns[plan.anchor]
    row = next(r for r in win._rbd.sections["BLOCK_DATA"].rows
               if int(r["ID"]) == record["added"][0])
    row["RParam1"] = "9.000000"
    d = dialog(win._rbd, anchor=plan.anchor)
    assert "9" in d.findChild(QLabel, "PatternHandEdits").text()


# -- languages ---------------------------------------------------------------

def _cut_off(d) -> list[str]:
    """Every visible label, button, choice or column that does not show its words."""
    bad = []
    for area in d.findChildren(QScrollArea):
        if area.isVisibleTo(d) and area.widget().width() > area.viewport().width():
            bad.append(f"slides sideways: {area.widget().width()} in "
                       f"{area.viewport().width()}")
    for w in d.findChildren(QLabel):
        if not w.isVisibleTo(d) or not w.text():
            continue
        if w.wordWrap():
            need = w.heightForWidth(w.width())
            words = [w.text()] if i18n.cjk() else w.text().split()
            longest = 0 if i18n.cjk() else max(
                map(w.fontMetrics().horizontalAdvance, words), default=0)
            if need > w.height() + 1 or longest > w.width() + 1:
                bad.append(f"label {w.text()!r}: {w.size().toTuple()}, needs {longest}, {need}")
        elif w.sizeHint().width() > w.width() + 1:
            bad.append(f"label {w.text()!r}: {w.width()} < {w.sizeHint().width()}")
    for w in d.findChildren(QAbstractButton):
        if not w.isVisibleTo(d) or not w.text() or isinstance(w, (QCheckBox, QRadioButton)):
            continue
        bold = QFont(w.font())
        bold.setBold(w.isCheckable() or bold.bold())
        m = QFontMetrics(bold)
        lines = w.text().split("\n")
        if max(map(m.horizontalAdvance, lines)) + 8 > w.width() \
                or len(lines) * m.lineSpacing() > w.height():
            bad.append(f"button {w.text()!r}: {w.size().toTuple()}")
    header = d.table.horizontalHeader()
    for n in range(header.count()):
        if header.sectionSizeHint(n) > header.sectionSize(n) + 1:
            bad.append(f"column {d.table.horizontalHeaderItem(n).text()!r}")
    return bad


@pytest.mark.parametrize("size", [(1180, 760), (1000, 640)])
@pytest.mark.parametrize("code", LANGUAGES)
def test_nothing_is_cut_off(qapp, dialog, code, size):
    from raptor.gui.resources.design_tokens import global_stylesheet
    sheet = qapp.styleSheet()
    i18n.install(qapp, code)
    qapp.setStyleSheet(global_stylesheet())
    try:
        found = {}
        for kind in (FAULT_ISOLATION, COMMON_CAUSE):
            d = dialog()
            d.show()
            d.choose_kind(kind)
            d.resize(*size)
            if kind == FAULT_ISOLATION:
                d.second_feed.setChecked(True)
                d.count.setValue(24)
            else:
                d.cause_beta.setChecked(True)
                d.answers.members[1].life.params[0] = "9000"
                d._fill_table(keep=True)
            d._replan()
            for chosen in (1, CAUSE) if kind == COMMON_CAUSE else (11,):
                d._pick(chosen)
                for _ in range(4):
                    qapp.processEvents()
                assert (d.width(), d.height()) == size, d.size()
                if bad := _cut_off(d):
                    found[kind, chosen] = bad
        assert not found
    finally:
        i18n.install(qapp, "en")
        qapp.setStyleSheet(sheet)
