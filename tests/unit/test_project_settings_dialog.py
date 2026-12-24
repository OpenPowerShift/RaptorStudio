"""Project Settings as a dialog, run length and trials with one editor, and
Preferences with one home per setting (user testing 2026-11-29: G16, G23,
G24, G29).

* G23 -- Project Settings is a dialog with OK / Cancel / Help. OK applies
  every change as one undo step; Cancel discards them.
* G24 -- the Run panel is the only editor of run length and trials; Project
  Settings shows them read-only with a way to the Run panel.
* G29 -- the Simulate ribbon keeps Run; its Trials box is a read-out.
* G16 -- each Preferences setting has one home (a model's value under This
  model, the new-model default under Advanced), and the Developer section is
  hidden until "Show developer options" is ticked.
"""
from __future__ import annotations

import os
from collections import Counter

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from raptor.gui.ui import help_targets
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QCheckBox,
                               QComboBox, QDialog, QFormLayout, QLabel,
                               QLineEdit, QPushButton, QSpinBox)

from raptor.core.fileio.model_file import load_model_file
from raptor.core.fileio.rbd import load_rbd

pytestmark = pytest.mark.gui

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FIXTURE = os.path.join(REPO, "tests", "golden", "TwoBlockRedundancy", "input.rbd")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp):
    from raptor.gui.ui.main_window import MainWindow
    w = MainWindow()
    w._load_into_app(load_rbd(FIXTURE), FIXTURE)
    qapp.processEvents()
    yield w
    w._dirty = False
    w.close()


def _row(w) -> dict:
    return w._rbd.sections["SYSTEM_DATA"].rows[0]


def _system_comment(w) -> str:
    for r in w._rbd.sections["COMMENTS"].rows:
        if r.get("Type") == "System":
            return r.get("Comment", "")
    return ""


def _run_dialog(monkeypatch, w, act, result=QDialog.DialogCode.Accepted):
    """Open Project Settings through the GUI command, let *act* work on the
    dialog, then close it with *result* (no real modal exec)."""
    seen: dict = {}

    def fake_exec(dlg):
        QApplication.processEvents()
        seen["dialog"] = dlg
        out = act(dlg) if act else None
        if out is not None:
            return out
        return result
    monkeypatch.setattr(QDialog, "exec", fake_exec)
    w._open_project_settings()
    QApplication.processEvents()
    return seen


def _units_box(dlg) -> QComboBox:
    return next(c for c in dlg.findChildren(QComboBox)
                if c.accessibleName() == "Time units")


def _comment_box(dlg) -> QLineEdit:
    return next(e for e in dlg.findChildren(QLineEdit)
                if e.accessibleName() == "System comment")


def _display_unit_box(dlg) -> QComboBox:
    return next(c for c in dlg.findChildren(QComboBox)
                if c.accessibleName() == "Display unit")


def _currency_box(dlg) -> QComboBox:
    return next(c for c in dlg.findChildren(QComboBox)
                if c.accessibleName() == "Currency")


def _edit(dlg) -> None:
    _units_box(dlg).setCurrentText("days")
    _display_unit_box(dlg).setCurrentText("years")
    _currency_box(dlg).setCurrentText("€")
    _comment_box(dlg).setText("edited in the dialog")
    spin = next(s for s in dlg.findChildren(QSpinBox)
                if s.accessibleName() == "System stream A")
    spin.setValue(spin.value() + 1)


# ---- G23: a dialog with OK / Cancel / Help ---------------------------------

def test_project_settings_is_a_dialog_with_ok_cancel_and_help(win, monkeypatch):
    seen = _run_dialog(monkeypatch, win, None,
                       QDialog.DialogCode.Rejected)
    dlg = seen["dialog"]
    assert dlg.windowTitle() == "Project Settings"
    texts = {b.text() for b in dlg.findChildren(QPushButton)}
    assert {"OK", "Cancel", "Help"} <= texts
    # It is not a mode of the Inspector: opening it leaves the Inspector
    # as it was.
    assert win._inspector.current_target() is None


def test_the_explorer_entry_opens_the_dialog(win, monkeypatch):
    titles = []

    def fake_exec(dlg):
        titles.append(dlg.windowTitle())
        return QDialog.DialogCode.Rejected
    monkeypatch.setattr(QDialog, "exec", fake_exec)
    win._on_explorer_sysconfig_selected()
    assert titles == ["Project Settings"]
    assert win._inspector.current_target() is None


def test_help_opens_the_project_settings_section(win, monkeypatch):
    opened = []
    monkeypatch.setattr(win, "_open_doc", lambda *a: opened.append(a),
                        raising=False)

    def press_help(dlg):
        help_btn = next(b for b in dlg.findChildren(QPushButton)
                        if b.text() == "Help")
        help_btn.click()
    _run_dialog(monkeypatch, win, press_help, QDialog.DialogCode.Rejected)
    assert opened == [(help_targets.DIALOG_SETTINGS, "dialog-project-settings")]


def test_cancel_discards_every_change(win, monkeypatch):
    before = dict(_row(win))
    comment = _system_comment(win)
    before_du = getattr(win._rbd, "display_unit", None)
    before_currency = win._rbd.currency
    index = win._undo_stack.index()
    _run_dialog(monkeypatch, win, _edit, QDialog.DialogCode.Rejected)
    assert dict(_row(win)) == before
    assert _system_comment(win) == comment
    assert getattr(win._rbd, "display_unit", None) == before_du
    assert win._rbd.currency == before_currency
    assert win._undo_stack.index() == index
    assert win._dirty is False


def test_ok_unchanged_adds_no_undo_step(win, monkeypatch):
    before = dict(_row(win))
    index = win._undo_stack.index()
    _run_dialog(monkeypatch, win, None)
    assert dict(_row(win)) == before
    assert win._undo_stack.index() == index
    assert win._dirty is False


def test_ok_applies_as_one_undo_step_and_marks_dirty(win, monkeypatch):
    before = dict(_row(win))
    comment = _system_comment(win)
    before_du = getattr(win._rbd, "display_unit", None)
    before_currency = win._rbd.currency
    index = win._undo_stack.index()
    _run_dialog(monkeypatch, win, _edit)
    assert _row(win)["units"] == "days"
    assert getattr(win._rbd, "display_unit", None) == "years"
    assert win._rbd.currency == "€"
    assert _system_comment(win) == "edited in the dialog"
    assert _row(win)["SysStreamsArray"] != before["SysStreamsArray"]
    assert win._undo_stack.index() == index + 1
    assert win._undo_stack.undoText() == "System settings"
    assert win._dirty is True
    win._undo_stack.undo()
    QApplication.processEvents()
    assert _row(win)["units"] == before["units"]
    assert _row(win)["SysStreamsArray"] == before["SysStreamsArray"]
    assert getattr(win._rbd, "display_unit", None) == before_du
    assert win._rbd.currency == before_currency
    assert _system_comment(win) == comment
    win._undo_stack.redo()
    QApplication.processEvents()
    assert _row(win)["units"] == "days"
    assert getattr(win._rbd, "display_unit", None) == "years"
    assert win._rbd.currency == "€"
    assert _system_comment(win) == "edited in the dialog"


def test_display_and_currency_only_edit_is_one_undo_step(win, monkeypatch):
    before_du = getattr(win._rbd, "display_unit", None)
    before_currency = win._rbd.currency
    index = win._undo_stack.index()

    def edit(dlg):
        _display_unit_box(dlg).setCurrentText("years")
        _currency_box(dlg).setCurrentText("€")

    _run_dialog(monkeypatch, win, edit)
    assert win._rbd.display_unit == "years"
    assert win._rbd.currency == "€"
    assert win._undo_stack.index() == index + 1
    assert win._undo_stack.undoText() == "System settings"
    assert win._dirty is True
    win._undo_stack.undo()
    QApplication.processEvents()
    assert getattr(win._rbd, "display_unit", None) == before_du
    assert win._rbd.currency == before_currency
    win._undo_stack.redo()
    QApplication.processEvents()
    assert win._rbd.display_unit == "years"
    assert win._rbd.currency == "€"


def test_ok_changes_are_saved_in_the_file(win, monkeypatch, tmp_path):
    _run_dialog(monkeypatch, win, _edit)
    path = str(tmp_path / "saved.rbds")
    assert win._write_model(path)
    again = load_model_file(path)
    row = again.sections["SYSTEM_DATA"].rows[0]
    assert row["units"] == "days"
    assert getattr(again, "display_unit", None) == "years"
    assert again.currency == "€"
    assert any(r.get("Type") == "System"
               and r.get("Comment") == "edited in the dialog"
               for r in again.sections["COMMENTS"].rows)


# ---- G24: run length and trials are read-only outside the Run panel ---------

def test_run_length_and_trials_are_read_only_in_project_settings(
        win, monkeypatch):
    seen: dict = {}

    def look(dlg):
        seen["values"] = {
            lab.accessibleName(): lab.text()
            for lab in dlg.findChildren(QLabel)
            if lab.objectName() == "ProjectSettingsRunValue"}
        seen["editors"] = [
            w.accessibleName() for w in dlg.findChildren(QAbstractSpinBox)]
        seen["notes"] = " ".join(lab.text() for lab in dlg.findChildren(QLabel))
    _run_dialog(monkeypatch, win, look, QDialog.DialogCode.Rejected)
    row = _row(win)
    assert seen["values"]["Trials"] == f"{int(float(row['NumRuns'])):,}"
    assert seen["values"]["Run length"].startswith(
        f"{float(row['TermCondition']):g}")
    assert {"Stop at", "Statistics start"} <= set(seen["values"])
    # Every number box left is a random-stream number.
    assert all(n.startswith("System stream") for n in seen["editors"])
    assert "Set in the Run panel" in seen["notes"]


def test_open_run_panel_keeps_changes_and_shows_the_panel(win, monkeypatch):
    shown = []
    monkeypatch.setattr(win, "_show_run_panel", lambda: shown.append(True))

    def edit_then_go(dlg):
        _units_box(dlg).setCurrentText("days")
        next(b for b in dlg.findChildren(QPushButton)
             if b.text() == "Open Run Panel").click()
        return dlg.result()
    _run_dialog(monkeypatch, win, edit_then_go)
    assert shown == [True]
    assert _row(win)["units"] == "days"


def test_a_run_panel_edit_does_not_switch_the_inspector(win, qapp):
    """A Run panel edit leaves the Inspector on the element it shows (the
    Inspector used to have a Project Settings page it could switch to)."""
    view = win._diagram_dock.view
    bid = next(b for b in view.blocks if b != 0)
    win._inspector.show_block(bid, view.blocks)
    win._run_panel._trials.setValue(win._run_panel._trials.value() + 3)
    win._run_panel._trials.editingFinished.emit()
    qapp.processEvents()
    assert win._inspector.current_target() == ("block", bid)


# ---- G29: the ribbon has no trials editor ------------------------------------

def test_the_ribbon_trials_box_is_a_read_out(win):
    trials_boxes = [s for s in win._ribbon.findChildren(QAbstractSpinBox)
                    if s.accessibleName() == "Trials"]
    assert trials_boxes == [win._run_count_spin]
    box = win._run_count_spin
    assert box.isReadOnly()
    assert box.buttonSymbols() == QAbstractSpinBox.ButtonSymbols.NoButtons
    assert box.focusPolicy() == box.focusPolicy().NoFocus


# ---- G16: Preferences, one home per setting, Developer gated ---------------

def _prefs(win, monkeypatch, act, result=QDialog.DialogCode.Rejected):
    seen: dict = {}

    def fake_exec(dlg):
        QApplication.processEvents()
        from raptor.gui.ui.dialogs import _SectionPages
        tabs = dlg.findChild(_SectionPages)
        seen["tabs"] = tabs
        seen["names"] = [tabs.tabText(i) for i in range(tabs.count())]
        act(dlg, tabs, seen)
        return result
    monkeypatch.setattr(QDialog, "exec", fake_exec)
    win._show_preferences()
    return seen


def _labels(page) -> list[str]:
    out = []
    for form in page.findChildren(QFormLayout):
        for i in range(form.rowCount()):
            item = form.itemAt(i, QFormLayout.ItemRole.LabelRole)
            if item is not None and item.widget() is not None:
                text = item.widget().text().strip()
                if text:
                    out.append(text)
    return out


def test_every_preference_has_one_home(win, monkeypatch):
    def look(dlg, tabs, seen):
        seen["by_section"] = {tabs.tabText(i): _labels(tabs.widget(i))
                              for i in range(tabs.count())}
    seen = _prefs(win, monkeypatch, look)
    sections = seen["by_section"]
    every = [label for labels in sections.values() for label in labels]
    assert [k for k, n in Counter(every).items() if n > 1] == []
    assert "New models" not in sections
    # New-model defaults under Advanced; model-scoped display/currency
    # settings live in Project Settings, not Preferences.
    assert {"Time units for new models:", "Starting experiment:"} <= set(
        sections["Advanced"])
    assert "This model" not in sections
    assert all("Display unit:" not in v and "Currency:" not in v
               for v in sections.values())


def test_developer_options_are_hidden_by_default(win, monkeypatch):
    def look(dlg, tabs, seen):
        dev = seen["names"].index("Developer")
        seen["hidden"] = (not tabs.widget(dev).isVisibleTo(dlg)
                          and tabs._nav.item(dev).isHidden())
        box = dlg.findChild(QCheckBox, "PreferencesShowDeveloper")
        seen["box"] = box.text(), box.isChecked()
        # The filter must not bring a gated section back.
        filt = dlg.findChild(QLineEdit, "PreferencesFilter")
        filt.setText("domain")
        filt.setText("")
        seen["after_filter"] = tabs.widget(dev).isVisibleTo(dlg)
    seen = _prefs(win, monkeypatch, look)
    assert seen["hidden"]
    assert seen["box"] == ("Show developer options", False)
    assert seen["after_filter"] is False


def test_the_check_box_reveals_the_developer_section(win, monkeypatch):
    from PySide6.QtCore import QSettings

    from raptor.gui.ui.dialogs import SHOW_DEVELOPER_KEY

    def reveal(dlg, tabs, seen):
        dev = seen["names"].index("Developer")
        dlg.findChild(QCheckBox, "PreferencesShowDeveloper").setChecked(True)
        seen["shown"] = (tabs.widget(dev).isVisibleTo(dlg)
                         and not tabs._nav.item(dev).isHidden())
    try:
        seen = _prefs(win, monkeypatch, reveal, QDialog.DialogCode.Accepted)
        assert seen["shown"]
        # Remembered for the next visit.
        assert QSettings().value(SHOW_DEVELOPER_KEY, False, type=bool)

        def look(dlg, tabs, seen):
            dev = seen["names"].index("Developer")
            seen["shown"] = tabs.widget(dev).isVisibleTo(dlg)
        assert _prefs(win, monkeypatch, look)["shown"]
    finally:
        QSettings().remove(SHOW_DEVELOPER_KEY)


def test_a_switched_on_developer_option_is_never_hidden(win, monkeypatch):
    from raptor.gui import dev_settings
    dev_settings.store({"random_draw_count": True})
    try:
        def look(dlg, tabs, seen):
            dev = seen["names"].index("Developer")
            seen["shown"] = tabs.widget(dev).isVisibleTo(dlg)
        assert _prefs(win, monkeypatch, look)["shown"]
    finally:
        dev_settings.clear()


def test_a_comment_only_change_is_one_labelled_step(win, monkeypatch):
    index = win._undo_stack.index()
    _run_dialog(monkeypatch, win,
                lambda dlg: _comment_box(dlg).setText("only the comment"))
    assert _system_comment(win) == "only the comment"
    assert win._undo_stack.index() == index + 1
    assert win._undo_stack.undoText() == "System settings"
    assert win._dirty is True


# ---- moved from the Inspector's old Project Settings page ------------------

def test_the_dialog_translates_and_keeps_the_models_unit_words(
        win, monkeypatch, qapp):
    """In Portuguese the dialog is translated, but the units presets are the
    model's own unit strings (what is picked is written to the file), so
    they stay in English. Was checked on the Inspector's system page."""
    from raptor.gui import i18n
    i18n.install(qapp, "pt_BR")
    try:
        seen = _run_dialog(monkeypatch, win, None,
                           QDialog.DialogCode.Rejected)
        dlg = seen["dialog"]
        assert dlg.windowTitle() == "Configurações do projeto"
        # Its accessible name is translated too, so find it by its marker.
        units = next(c for c in dlg.findChildren(QComboBox)
                     if c.property("raptor_i18n_data_items"))
        assert units.isEditable()
        assert units.property("raptor_i18n_data_items")
        assert "hours" in [units.itemText(i) for i in range(units.count())]
    finally:
        i18n.install(qapp, "en")
