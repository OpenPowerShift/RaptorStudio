"""Wording and in-place help from the 2026-11-29 GUI sweep (G2, G9, G15,
G18, G21, G28, G33, G36, G45 and the Part D help strings).

Every dialog is built, never exec()'d; the Help button is clicked with the
doc opener stubbed, so no viewer or browser opens.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from raptor.core.fileio.rbd import load_rbd  # noqa: E402
from raptor.gui.ui.main_window import MainWindow  # noqa: E402
from raptor.gui.ui import help_targets  # noqa: E402
from raptor.gui.ui.dialog_help import HelpButton  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
GOLD = REPO / "tests" / "golden"
RBD = REPO / "tests" / "data" / "models"
# The Help targets name Antora pages.  Validate their anchors against the
# canonical AsciiDoc sources; the test matrix does not install Node/Pandoc and
# no rendered HTML is committed.
DOC_SOURCES = {
    help_targets.MANUAL: (REPO / "docs" / "manual.adoc",),
    help_targets.DIALOGS: (REPO / "docs" / "dialogs.adoc",),
    help_targets.PANELS: (REPO / "docs" / "panels.adoc",),
    help_targets.HELP: (REPO / "docs" / "help.adoc",),
    help_targets.UI_REFERENCE: (
        REPO / "docs" / "ui-reference.adoc",
        REPO / "docs" / "manual-reference.adoc",
    ),
    help_targets.GUIDE: (REPO / "new_docs" / "chapters" / "ch00-welcome.adoc",),
    help_targets.SPARING: (REPO / "new_docs" / "chapters" / "ch07-sparing.adoc",),
    help_targets.CREWS: (REPO / "new_docs" / "chapters" / "ch-crews.adoc",),
    help_targets.PREVENTIVE: (REPO / "new_docs" / "chapters" / "ch09-preventive.adoc",),
    help_targets.PHASING: (REPO / "new_docs" / "chapters" / "ch-phasing.adoc",),
}
#: The Reference Manual's chapters: reference-dialogs/studies.html is
#: written in docs/reference/dialogs/studies.adoc.
DOC_SOURCES.update({
    page: (REPO / "docs" / "reference" / part / f"{stem}.adoc",)
    for page in vars(help_targets).values() if isinstance(page, str)
    for part, stem in re.findall(r"/reference-([\w-]+)/([\w-]+)\.html$", page)
})


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp):
    w = MainWindow()
    w._load_into_app(load_rbd(str(GOLD / "SpaceStation" / "input.rbd")), "x")
    yield w
    w._dirty = False
    w.close()
    w.deleteLater()


def _dialogs(win):
    """The six table dialogs that had no Help button (G45)."""
    from raptor.api import health
    from raptor.gui.ui.phasing_dialog import PhasingDialog
    from raptor.gui.ui.pool_dialogs import _EntityDialog
    from raptor.gui.ui.project_health_dialog import ProjectHealthDialog
    from raptor.gui.ui.rates_dialog import RatesDialog
    return {
        "Spare Pools": _EntityDialog(win, "SPARE_POOL_DATA"),
        "Resource Pools": _EntityDialog(win, "RESOURCE_DATA"),
        "Triggers": _EntityDialog(win, "TRIGGERS"),
        "Phases": PhasingDialog(win),
        "Expressions": RatesDialog(win, win._rbd, win._mark_dirty,
                             view=win._diagram_dock.view),
        "Project Health": ProjectHealthDialog(win, health.report(win._rbd)),
    }


def _ids(doc: str) -> set[str]:
    """Explicit anchors and Asciidoctor's generated heading IDs."""
    ids: set[str] = set()
    for path in DOC_SOURCES[doc]:
        text = path.read_text(encoding="utf-8")
        ids.update(re.findall(r"^\[\[([\w.\-]+)\]\]\s*$", text, re.M))
        for match in re.finditer(r"^=+\s+(.+)$", text, re.M):
            title = match.group(1)
            title = re.sub(r"`([^`]*)`", r"\1", title)
            title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title)
            title = re.sub(r"[*_~]", "", title)
            slug = re.sub(r"[^\w]+", "_", title.strip().lower()).strip("_")
            if slug:
                ids.add("_" + slug)
    return ids


def test_every_help_target_is_a_real_section():
    """Each mapped dialog opens a section that exists in the canonical source."""
    from raptor.gui.ui import context_help
    for title, (doc, anchor) in context_help.DIALOG_TITLES.items():
        assert anchor is None or anchor in _ids(doc), (title, doc, anchor)
    for name, (doc, anchor) in context_help.DIALOG_CLASSES.items():
        assert anchor is None or anchor in _ids(doc), (name, doc, anchor)


def test_each_table_dialog_has_a_help_button_that_opens_its_section(
        win, monkeypatch):
    from raptor.gui.ui import context_help
    opened: list[tuple[str, str | None]] = []
    monkeypatch.setattr(win, "_open_doc",
                        lambda name, anchor=None: opened.append((name, anchor)))
    for title, dlg in _dialogs(win).items():
        assert dlg.windowTitle() == title
        buttons = dlg.findChildren(HelpButton)
        assert len(buttons) == 1, title
        target = context_help.resolve_title(title)
        assert target is not None and (target[1] is None or target[1] in _ids(target[0])), title
        opened.clear()
        buttons[0].click()
        assert opened == [target], title
        dlg.deleteLater()


def test_block_defaults_and_preferences_open_their_own_sections():
    from raptor.gui.ui import context_help
    assert context_help.resolve_title(
        "New block: failure, repair and sparing") == (
            help_targets.DIALOG_SETTINGS, "dialog-new-block")
    assert context_help.resolve_title("Preferences") == (
        help_targets.DIALOG_SETTINGS, "dialog-preferences")
    # a title with a detail after the dash is looked up by its name
    assert context_help.resolve_title("Expressions — Use a Saved Expression") == (
        context_help.resolve_title("Expressions"))


# ---- G9: a number and the right plural, never "(s)" ----------------------

def test_pool_summaries_write_the_plural(win):
    from raptor.gui.ui.pool_dialogs import plain_english_summary
    one = plain_english_summary("SPARE_POOL_DATA",
                                {"PoolName": "P", "Stock": "1"}, "hours")
    two = plain_english_summary("SPARE_POOL_DATA",
                                {"PoolName": "P", "Stock": "2"}, "hours")
    assert "starts with 1 spare on hand" in one
    assert "starts with 2 spares on hand" in two
    res = plain_english_summary("RESOURCE_DATA",
                                {"PoolName": "Crew", "NumIn": "1"}, "hours")
    assert "provides 1 resource:" in res and "to acquire each" in res
    assert "(s)" not in one + two + res


def test_resource_cost_label_matches_the_summary(win):
    """G-Part D: the field and the sentence above it use one phrase."""
    from raptor.gui.ui.pool_dialogs import _SPECS
    labels = [label for label, _col, _kind in _SPECS["RESOURCE_DATA"]["fields"]]
    assert "Cost to acquire each" in labels and "Spare cost" not in labels


def test_project_health_counts_and_empty_state(qapp):
    """G9 + G36: counts with real plurals and no "(0 text)"; with no
    issues the sentence is in the list's own box."""
    from raptor.api import health
    from raptor.core.fileio.rbds import load_rbds
    from raptor.gui.ui.project_health_dialog import ProjectHealthDialog
    report = health.report(load_rbds(str(REPO / "new_docs" / "models"
                                         / "DC1.rbds")))
    assert not report.issues
    dlg = ProjectHealthDialog(None, report)
    texts = [lab.text() for lab in dlg.findChildren(QLabel)]
    counts = next(t for t in texts if "annotation" in t)
    assert "(s)" not in counts and "text)" not in counts
    assert dlg._empty.parentWidget() is dlg._list.viewport()
    assert not dlg._empty.isHidden()
    assert "No issues found" in dlg._empty.text()
    assert dlg._list.count() == 0


# ---- G2: the library's sync_counts advice never reaches the window --------

def test_count_drift_is_not_shown_in_the_window(win):
    """Header-count drift is file bookkeeping: Save re-syncs it and .rbds
    does not store the counts. It used to appear once per drifting section
    as identical "element count is out of step" warnings."""
    from raptor.gui.ui.preflight import COUNT_DRIFT_TEXT
    sec = win._rbd.sections["BLOCK_DATA"]
    key = "Blocks"
    win._rbd.counts[key] = int(win._rbd.counts.get(key) or 0) + 5
    win._model_revision = getattr(win, "_model_revision", 0) + 1
    assert sec.rows
    win._validation_issues()
    warnings = win._validation_cache[2]
    assert COUNT_DRIFT_TEXT not in warnings
    assert not any("sync_counts" in w for w in warnings)
    # The Advisor reads the same validation pass and must not surface it
    # either.
    win._model_revision += 1
    win._refresh_advisor()
    messages = [f.message for f in win._advisor_panel._findings]
    assert COUNT_DRIFT_TEXT not in messages
    assert not any("sync_counts" in m for m in messages)


def test_the_library_message_is_unchanged_for_library_callers(win):
    from raptor.api.validate import issues
    win._rbd.counts["Blocks"] = int(win._rbd.counts.get("Blocks") or 0) + 5
    assert any("sync_counts" in i.message for i in issues(win._rbd))


# ---- G18: Esc with nothing running says nothing ---------------------------

def test_escape_with_no_run_reports_no_stop(qapp):
    w = MainWindow()
    w._statusbar.clearMessage()
    w._run_action.setEnabled(False)      # no model open: Run is disabled
    assert w._handle_escape() is False
    assert "stop requested" not in w._statusbar.currentMessage()
    w.close()


# ---- G21 / G28: Debug and Arrange ribbon help -----------------------------

def test_ribbon_field_labels_explain_their_control(win):
    """Hovering the label "Max band" or "Spacing" says what it is."""
    found = {}
    for lab in win._ribbon.findChildren(QLabel, "RibbonFieldLabel"):
        found[lab.text()] = lab.toolTip()
    assert found["Max band"].startswith("Max band:")
    assert "multiplier" in found["Spacing"]
    assert found["Multi-step events"].startswith("Multi-step events:")
    assert "Breakpoints" in win._breakpoints_action.text()
    assert win._layout_spacing_spin.suffix() == " ×"
    assert win._block_phase_combo.itemText(0) == "Model (no phase)"
    assert "Follow each step" in win._focus_event_action.toolTip()
    assert "every remaining run" in win._step_finish_action.toolTip()


def test_auto_layout_reports_elements_on_the_top_level(win):
    win._auto_layout()
    msg = win._statusbar.currentMessage()
    assert msg.startswith("Auto Layout arranged ")
    assert msg.endswith(" elements on the top level")


# ---- G33: Phases names the real button and says how to start --------------

def test_phases_hint_names_ok_and_explains_the_first_phase(win):
    from raptor.gui.ui.phasing_dialog import PhasingDialog
    dlg = PhasingDialog(win)
    texts = [lab.text() for lab in dlg.findChildren(QLabel)]
    assert any("Then press OK." in t for t in texts)
    assert not any("Then Apply" in t for t in texts)
    sec = win._rbd.sections.get("PHASES")
    assert not (sec.rows if sec else [])
    assert not dlg._first_hint.isHidden()
    assert "Add at end" in dlg._first_hint.text()
    assert "Mission Yes" in dlg._first_hint.text()
    dlg._add_phase()
    assert dlg._first_hint.isHidden()
    dlg.reject()


def test_rates_value_says_what_unit_it_is_read_in(win):
    from raptor.gui.ui.rates_dialog import RatesDialog
    dlg = RatesDialog(win, win._rbd, win._mark_dirty)
    units = win._current_units()
    assert units and f"a time is in {units}" in dlg.unit_note.text()
    dlg.reject()


# ---- G38: the Triggers dialog says what each trigger does ---------------

def test_trigger_summary_says_what_fires_it_what_it_does_and_if_it_repeats(qapp):
    from raptor.gui.ui.pool_dialogs import _EntityDialog, plain_english_summary
    w = MainWindow()
    w._load_into_app(load_rbd(str(GOLD / "Phasing1" / "input.rbd")), "x")
    try:
        dlg = _EntityDialog(w, "TRIGGERS")
        dlg.listw.setCurrentRow(0)
        text = dlg._plain_note.text()
        assert text.startswith("500W-PowerString fires after a random wait (")
        assert "mean 288 hours" in text
        assert "The first wait is 264 hours shorter" in text
        assert ("Each firing sends 2 blocks for preventive maintenance "
                "(SolarP_500W, BatteriesNiCd)") in text
        assert text.endswith("It fires again after every firing, for the whole run.")
        # the Repeats flag (0/1, #417) changes the sentence live
        dlg._editors["Repeats"].setChecked(False)
        assert dlg._plain_note.text().endswith("It fires once and then stops.")
    finally:
        w._dirty = False
    fixed = plain_english_summary(
        "TRIGGERS", {"TriggerName": "T", "Dist": "19", "Param1": "100",
                     "InitUsed": "0", "Repeats": "1"}, "hours", users=[])
    assert fixed.startswith("T fires every 100 hours.")
    assert "shorter" not in fixed
    assert "No block uses it for triggered preventive maintenance" in fixed
