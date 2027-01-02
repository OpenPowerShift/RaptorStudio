"""The Patterns dialog, its undo step and its layout in every language (#759)."""
from __future__ import annotations

import copy
from itertools import pairwise

import pytest

pytest.importorskip("PySide6")

from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QCheckBox, QComboBox, QCompleter, QDialog, QLabel,
    QLineEdit, QMessageBox, QRadioButton, QScrollArea)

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


def _edit(d, name):
    """The distribution field whose accessible name starts with `name`."""
    return next(e for e in d.laws.findChildren(QLineEdit)
                if e.accessibleName().startswith(name) and e.isVisibleTo(d))


def _enter(d, name, text):
    edit = _edit(d, name)
    edit.setText(text)
    edit.editingFinished.emit()


def _choose(d, name, data):
    QApplication.processEvents()
    combo = next(c for c in d.laws.findChildren(QComboBox, name) if c.isVisibleTo(d))
    combo.setCurrentIndex(combo.findData(data))
    combo.activated.emit(combo.currentIndex())
    for _ in range(3):
        QApplication.processEvents()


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
    _enter(d, "Repair Mean", "12")
    assert {m.repair.params[0] for m in d.answers.members} == {"12"}
    assert {m.repair.params[1] for m in d.answers.members} != {"0"}   # only the mean


def test_a_rate_can_be_entered_for_failure_and_repair(dialog):
    rbd = build_new_model()
    rbd.rates = [{"name": "Fix", "value": 0.02}]
    d = dialog(rbd)
    d.show()
    d.choose_kind(COMMON_CAUSE)
    for which in ("life", "repair"):
        if which == "repair":
            _choose(d, "PatternLaw_repair", 4)
        _choose(d, f"PatternEnter_{which}", True)
    _enter(d, "Fail ", "0.0002")
    _enter(d, "Repair ", "@Fix")
    first = d.answers.members[0]
    assert float(first.life.params[0]) == pytest.approx(5000)
    assert first.repair.params[0] == "1/@Fix"
    for _ in range(3):
        QApplication.processEvents()
    assert _edit(d, "Repair ").text() == "@Fix"
    d._replan()
    assert d.plan is not None


def test_every_distribution_of_the_inspector_is_offered(dialog):
    from raptor.core.distro_rules import OFFERED
    d = dialog()
    d.choose_kind(FAULT_ISOLATION)
    combo = d.laws.findChild(QComboBox, "PatternLaw_life")
    assert {combo.itemData(i) for i in range(combo.count())} == \
        set(OFFERED["failure"]) - {16, 18}


def test_maintenance_uses_the_inspectors_rows(dialog):
    d = dialog()
    d.show()
    d.choose_kind(FAULT_ISOLATION)
    d.laws.findChild(QCheckBox, "PatternPM").click()
    QApplication.processEvents()
    every = d.laws.findChild(QLineEdit, "PatternPM_pm_every")
    every.setText("700")
    every.editingFinished.emit()
    _choose(d, "PatternLaw_pm_time", 14)
    m = d.answers.members[0]
    assert m.pm and m.pm_every == "700" and m.pm_time.code == 14
    d._replan()
    assert d.plan is not None


def test_saved_rates_complete_after_an_at_sign(dialog):
    rbd = build_new_model()
    rbd.rates = [{"name": "Switching", "value": 3.0}]
    d = dialog(rbd)
    d.choose_kind(FAULT_ISOLATION)
    edits = [*d.fields.values(), d.flow, *d.laws.findChildren(QLineEdit)]
    assert all(e.findChild(QCompleter) for e in edits if not e.isReadOnly())
    edit = d.fields["isolate"]
    edit.setText("@Sw")
    edit.textEdited.emit("@Sw")
    edit.findChild(QCompleter).activated.emit("@Switching")
    assert d.answers.isolate == "@Switching"


def test_names_for_new_blocks(dialog):
    d = dialog()
    d.choose_kind(FAULT_ISOLATION)
    _type(d.names["block_prefix"], "Pipe")
    _type(d.names["node_prefix"], "Tap")
    d._replan()
    assert d.table.item(0, 0).text() == "Pipe_1"
    assert "Tap_1" in {r["Name"] for r in d.plan.model.sections["NODE_DATA"].rows}


def test_more_runs_shows_how_far_it_is(dialog):
    d = dialog()
    d.choose_kind(FAULT_ISOLATION)
    d._run = run = object()
    d._run_progress(run, 42)
    assert "42" in d.more.text()
    d._run_progress(object(), 99)            # an older run
    assert "42" in d.more.text()
    d._run = None
    d._show_quick()
    assert d.more.text() == "More Runs"


def test_the_node_is_half_way_between_its_blocks(dialog, monkeypatch):
    from raptor.gui.ui.pattern_diagram import PatternDiagram
    boxes, nodes = [], []
    box, circle = PatternDiagram._box, PatternDiagram._round
    monkeypatch.setattr(PatternDiagram, "_box", lambda s, p, r, c, st: (
        boxes.append(r), box(s, p, r, c, st))[1])
    monkeypatch.setattr(PatternDiagram, "_round", lambda s, p, x, *a: (
        nodes.append(x), circle(s, p, x, *a))[1])
    d = dialog()
    d.choose_kind(FAULT_ISOLATION)
    d.diagram.grab()
    for (left, right), node in zip(pairwise(boxes[:4]), nodes):
        assert node - left.right() == pytest.approx(right.left() - node)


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


def test_the_canvas_shows_what_is_part_of_a_pattern(main_window, qapp):
    from raptor.gui.ui.pattern_marks import PatternMark
    win, view = main_window, main_window._diagram_dock.view

    def marked(items):
        return {k for k, item in items.items()
                if any(isinstance(c, PatternMark) for c in item.childItems())}
    assert view._pattern_bar is None
    plan = P.plan(win._rbd, P.new_answers(FAULT_ISOLATION, 3))
    win._place_plan(plan, new=True)
    level = int(plan.anchor.split(":")[1])
    assert marked(view._hier_items) == {level} and not view._pattern_bar.isVisible()
    view.enter_level(level)
    assert marked(view._block_items) == set(plan.record["members"])
    assert marked(view._hier_items) == {plan.record["isolation"]}
    assert view._pattern_bar.isVisible() and "Fault isolation" in view._pattern_bar.text()
    opened = []
    win._open_pattern_dialog = opened.append
    view._pattern_bar.click()
    assert opened == [plan.anchor]
    win._undo_stack.undo()
    assert not view._pattern_bar.isVisible() and not marked(view._hier_items)


@pytest.mark.parametrize("direction", ["LR", "RL", "TB", "BT"])
def test_auto_layout_keeps_the_shared_row(main_window, qapp, direction):
    """In the default, straight link style too."""
    win, view = main_window, main_window._diagram_dock.view
    plan = P.plan(win._rbd, P.new_answers(FAULT_ISOLATION, 24))
    win._place_plan(plan, new=True)
    view.enter_level(int(plan.anchor.split(":")[1]))
    view.auto_layout(direction=direction)
    buses = [k for k in view._links if (getattr(k._from, "_node_id", 0), getattr(
        k._to, "_node_id", 0)) in view._scene.bus_links]
    assert len(buses) == 24
    for link in buses:
        path = link.path()
        points = [path.elementAt(i) for i in range(path.elementCount())]
        assert len(points) >= 4
        for a, b in pairwise(points):
            assert abs(a.x - b.x) < 0.5 or abs(a.y - b.y) < 0.5


def test_the_missing_help_box_can_be_closed_from_a_dialog(main_window, qapp, monkeypatch):
    """It belonged to the main window, which a dialog blocks."""
    from PySide6.QtCore import Qt
    monkeypatch.setattr(main_window, "_show_help_viewer", lambda *a: None)
    dlg = QDialog(main_window)
    dlg.setWindowModality(Qt.WindowModality.WindowModal)
    dlg.show()
    qapp.processEvents()
    main_window._open_doc("topics/no-such-page")
    box = next(b for b in qapp.topLevelWidgets()
               if isinstance(b, QMessageBox) and b.isVisible())
    assert box.parent() is dlg
    box.close()
    dlg.close()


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
