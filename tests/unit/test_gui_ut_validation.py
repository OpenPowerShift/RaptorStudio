"""User-testing findings (2026-11-29 GUI report): validation that says why,
gating that matches the state, and dialogs that keep one copy of their state.

G1 paste placement, G6/G32 Save As and Export defaults, G7/G38 Mean format and
unit, G17 Add Block with no model, G30/G31 refusals explained and summaries
from accepted values, G34 phase rename, G37 trigger Repeats, G39 one dialog per
table, G43 File list enablement, G47 Compare with one model.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDoubleSpinBox, QFormLayout, QSpinBox, QWidget)

pytestmark = pytest.mark.gui

ROOT = Path(__file__).resolve().parents[2]
MODEL = str(ROOT / "tests/golden/TwoBlockRedundancy/input.rbd")
PHASED = str(ROOT / "tests/data/phase_editing/input.rbd")


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def _window(qapp, path=MODEL, as_file=True):
    from raptor.core.fileio.rbd import load_rbd
    from raptor.gui.ui.main_window import MainWindow
    w = MainWindow()
    w.resize(1400, 900)
    w.show()
    if path is not None:
        w._load_into_app(load_rbd(path), path if as_file else None)
    return w


@pytest.fixture
def win(qapp):
    w = _window(qapp)
    yield w
    w._dirty = False
    w.close()


# ---------------------------------------------------------------- G37

def _trigger(repeats: str) -> dict:
    return {"TriggerName": "Storm", "IDnum": "0", "Repeats": repeats,
            "InitUsed": "0.0", "Dist": "19", "Param1": "10", "Param2": "0",
            "Param3": "0"}


@pytest.mark.parametrize("value, refused", [
    ("0", False), ("1", False), ("-1", True), ("2", True)])
def test_trigger_repeats_is_zero_or_one(value, refused):
    """Raptor 7 saves Repeats as 0/1 and reads `= 1` as "repeats": -1 or 2
    were stored and then simply fired once."""
    from raptor.core.input_rules import dialog_row_violations
    rules = {v.key[0] for v in dialog_row_violations("TRIGGERS", _trigger(value))}
    assert ("trigger.repeats" in rules) is refused


def test_trigger_dialog_repeats_is_a_check_box(win):
    from raptor.gui.ui.pool_dialogs import _EntityDialog
    dlg = _EntityDialog(win, "TRIGGERS")
    dlg._add_entity()
    try:
        box = dlg._editors["Repeats"]
        assert isinstance(box, QCheckBox)
        box.setChecked(False)
        assert dlg._form_row["Repeats"] == "0"
    finally:
        dlg.reject()


# ---------------------------------------------------------------- G31

@pytest.mark.parametrize("section, col, words", [
    ("SPARE_POOL_DATA", "Stock", "-1 spare"),
    ("RESOURCE_DATA", "NumIn", "-1 resource")])
def test_pool_summary_never_describes_a_refused_value(win, section, col, words):
    from raptor.gui.ui.pool_dialogs import _EntityDialog
    dlg = _EntityDialog(win, section)
    dlg._add_entity()
    try:
        spin = dlg._editors[col]
        assert isinstance(spin, QSpinBox)
        spin.setValue(3)
        assert "3 " in dlg._plain_note.text()
        dlg._apply_edits()                          # 3 is now the accepted value
        spin = dlg._editors[col]
        spin.setValue(-1)
        assert dlg._form_row[col] == "-1"          # still in the buffer
        assert words not in dlg._plain_note.text()
        assert "3 " in dlg._plain_note.text()      # the last accepted value
    finally:
        dlg.reject()


# ---------------------------------------------------------------- G30

def test_a_refused_spin_box_value_says_why(qapp):
    from raptor.gui.ui.inspector_common import explain_spin_refusals
    host = QWidget()
    form = QFormLayout(host)
    spin = QDoubleSpinBox()
    spin.setRange(0.0, 100.0)
    spin.setDecimals(4)
    spin.setAccessibleName("Standby stress")
    form.addRow("Standby stress:", spin)
    said: list[str] = []
    explain_spin_refusals(host, said.append)
    explain_spin_refusals(host, said.append)      # wired once only
    host.show()
    spin.lineEdit().selectAll()
    QTest.keyClicks(spin, "-1")
    QTest.keyClick(spin, Qt.Key.Key_Return)
    assert spin.value() == 0.0
    assert said == ["Standby stress must be between 0 and 100"]
    spin.lineEdit().selectAll()
    QTest.keyClicks(spin, "5")
    QTest.keyClick(spin, Qt.Key.Key_Return)
    assert spin.value() == 5.0 and len(said) == 1
    host.close()


def test_inspector_standby_stress_refusal_reaches_the_status_bar(win):
    view = win._diagram_dock.view
    bid = next(iter(view.blocks))
    win._inspector.show_block(bid, view.blocks)
    win._inspector.ensure_all_tabs_built()
    spin = next(s for s in win._inspector.findChildren(QDoubleSpinBox)
                if s.accessibleName() == "Standby stress")
    spin.lineEdit().selectAll()
    QTest.keyClicks(spin, "-1")
    QTest.keyClick(spin, Qt.Key.Key_Return)
    assert "Standby stress must be between 0 and 100" in \
        win._statusbar.currentMessage()


def test_data_tables_refused_weibull_shape_says_why(win):
    view = win._diagram_dock.view
    bid = next(iter(view.blocks))
    view.change_block_dist(bid, "F", 15)                    # Weibull
    said: list[str] = []
    win._data_tables.validation_failed.connect(said.append)
    before = list(view.blocks[bid].fail_values)
    assert not win._data_tables._set_param_one(bid, "F", 0, 0.0)   # shape
    assert list(view.blocks[bid].fail_values) == before
    assert said and "shape" in said[-1].lower()


# ---------------------------------------------------------------- G34

def test_renaming_a_phase_renames_its_grid_column_and_the_model(qapp):
    from raptor.gui.ui.phasing_dialog import PhasingDialog
    w = _window(qapp, PHASED, as_file=False)
    try:
        dlg = PhasingDialog(w)
        old = dlg._phases[0]["PhaseName"]
        dlg._define.item(0, 0).setText("Summer")
        names = [r["PhaseName"] for r in w._rbd.sections["PHASES"].rows]
        assert names[0] == "Summer"
        for t in dlg._tables.values():
            assert t.horizontalHeaderItem(2).text() == "Summer"
        w._diagram_dock.view._stack.undo()
        assert w._rbd.sections["PHASES"].rows[0]["PhaseName"] == old
        dlg.reject()
    finally:
        w._dirty = False
        w.close()


# ---------------------------------------------------------------- G39

def test_a_table_dialog_opens_once(win, monkeypatch):
    from raptor.gui.ui import modality, pool_dialogs
    built: list = []
    real = pool_dialogs._EntityDialog

    class Counting(real):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            built.append(self)

    raised: list = []

    def fake_exec(dlg):
        dlg.show()
        monkeypatch.setattr(dlg, "raise_", lambda: raised.append(dlg))
        pool_dialogs.open_pool_dialog(win, "RESOURCE_DATA")  # the second open
        dlg.hide()
        return 0
    monkeypatch.setattr(pool_dialogs, "_EntityDialog", Counting)
    monkeypatch.setattr(modality, "exec_dialog", fake_exec)
    pool_dialogs.open_pool_dialog(win, "RESOURCE_DATA")
    assert len(built) == 1 and raised == built
    pool_dialogs.open_pool_dialog(win, "RESOURCE_DATA")   # closed: opens anew
    assert len(built) == 2


# ---------------------------------------------------------------- G43

def test_every_model_dependent_file_entry_needs_a_model():
    """The File list greys what needs a model by one rule: no entry other
    than New, Open and Quit may be enabled with no model open."""
    import dataclasses
    from raptor.gui.command_table import BACKSTAGE, COMMANDS
    from raptor.gui.commands import PREDICATES, AppState
    specs = {c.id: c for c in COMMANDS}
    no_model = AppState(model_open=False)
    # Every other input as permissive as it can be: only model_open may
    # decide.
    for f in dataclasses.fields(AppState):
        if f.type in (bool, "bool") and f.name != "model_open":
            no_model = dataclasses.replace(no_model, **{f.name: True})
    free = {"file.new", "file.open", "file.quit"}
    for cid in dict(BACKSTAGE)["File"]:
        rule = specs[cid].enabled_when
        if cid in free:
            continue
        assert rule is not None, cid
        assert not PREDICATES[rule](no_model), (cid, rule)


# ---------------------------------------------------------------- G47

def test_compare_waits_for_a_second_model(win, qapp):
    d = win._open_compare_dialog()
    try:
        assert not d._run_btn.isEnabled()
        assert not d._whats_diff.isEnabled()
        assert d._empty.isVisibleTo(d) and not d._table.isVisibleTo(d)
        d.add_paths([PHASED])
        assert d._run_btn.isEnabled()
        d._remove_selected()
        d._list.setCurrentRow(1)
        d._remove_selected()
        assert not d._run_btn.isEnabled()
    finally:
        d.close()


# ---------------------------------------------------------------- G17

def test_add_block_with_no_model_draws_nothing(win):
    view = win._diagram_dock.view
    win._commands.action("model.add_block").setChecked(True)
    win._dirty = False
    win._close_current_file()
    QApplication.processEvents()
    assert win._rbd is None
    assert view.tool_mode == "select"                 # Close disarms it
    assert not win._commands.action("model.add_block").isChecked()
    view.tool_mode = "add_block"                      # however it got armed
    view.show()
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton,
                     pos=QPoint(200, 200))
    from raptor.gui.ui.diagram_item_core import _BlockItem
    assert not [i for i in view.scene().items() if isinstance(i, _BlockItem)]
    assert view.tool_mode == "select"
    assert win._statusbar.currentMessage() == "Open or create a model first"


# ---------------------------------------------------------------- G1

def test_paste_lands_clear_selected_and_reported(win, monkeypatch):
    from PySide6.QtGui import QCursor
    view = win._diagram_dock.view
    monkeypatch.setattr(QCursor, "pos", staticmethod(lambda: QPoint(-5000, -5000)))
    bid = next(iter(view.blocks))
    view._scene.clearSelection()
    view._block_items[bid].setSelected(True)
    assert view.copy_selection() == 1
    before = set(view._block_items)
    assert view.paste() == 1
    new = set(view._block_items) - before
    assert len(new) == 1
    item = view._block_items[new.pop()]
    assert item.isSelected()
    others = [it for items in (view._block_items, view._node_items,
                               view._event_items) for it in items.values()
              if it is not item]
    assert not any(item.sceneBoundingRect().intersects(o.sceneBoundingRect())
                   for o in others)
    assert win._statusbar.currentMessage() == "Pasted 1 element."


# ---------------------------------------------------------------- G6/G32

def test_save_as_keeps_the_legacy_format_and_names(win, monkeypatch):
    seen: list[str] = []

    class Fake:
        def selectFile(self, path):
            seen.append(path)

        def exec(self):
            return 0

        def selectedFiles(self):
            return []

    titles: list[str] = []

    def make(caption, mode):
        titles.append(caption)
        return Fake()
    monkeypatch.setattr(win, "_make_file_dialog", make)
    assert not win._save_file_as()
    assert seen == [str(Path(MODEL).with_suffix(".rbd"))]
    assert titles == ["Save Model As"]
    assert win._default_save_path(".pdf") == str(Path(MODEL).with_suffix(".pdf"))


def test_an_example_proposes_its_own_name(qapp):
    w = _window(qapp, None)
    try:
        w._open_example("HospitalPower.rbds")
        assert w._current_file is None
        assert Path(w._untitled_save_path()).name == "HospitalPower.rbds"
        pdf = w._default_save_path(".pdf")
        assert os.path.isabs(pdf) and Path(pdf).name == "HospitalPower.pdf"
    finally:
        w._dirty = False
        w.close()


# ---------------------------------------------------------------- G7/G38

def test_mean_is_thousands_separated_with_the_unit_once(qapp):
    from raptor.gui.ui.distro_editor import DistroEditor
    ed = DistroEditor(8, [328500.0, 1000.0, 0.0], use="Failure",
                      units="hours")
    mean, sd = ed._stats_labels
    assert mean.text() == "328,500" and sd.text() == "1,000"
    form = mean.parentWidget().layout()
    assert form.labelForField(mean).text() == "Mean (hours):"
