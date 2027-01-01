"""Print / Export PDF.

Both make one report (`report_pdf` gathers it, `raptor.api.report_html`
lays it out); Print sends its pages to the printer. Tests cover the shared
section picker, the report with every section and with none, Print, and
the diagram's "pages across"."""
from __future__ import annotations

import os
import re
from types import SimpleNamespace

import pytest
from raptor.gui.ui import filedialogs as _fdg

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QFileDialog
from PySide6.QtPrintSupport import QPrintDialog, QPrinter

from raptor.api.report_plan import SECTION_KEYS, SECTIONS, use_case
from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui.main_window import MainWindow
from raptor.gui.ui import printing
from raptor.gui.ui import report_pdf

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GOLD = os.path.join(REPO, "tests", "golden")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def w(qapp):
    win = MainWindow()
    win._load_into_app(load_rbd(os.path.join(
        GOLD, "TwoBlockRedundancy", "input.rbd")), "x")
    win._run_count_spin.setValue(1)
    win._run_simulation()
    QApplication.instance().processEvents()
    return win


def test_open_print_dialog_exists_and_completes_without_crashing(
        w, monkeypatch):
    """`open_print_dialog` reaches `report_pdf.print_report`."""
    monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.Accepted)
    monkeypatch.setattr(QPrintDialog, "exec",
                        lambda self: QPrintDialog.DialogCode.Accepted)
    captured = {}
    monkeypatch.setattr(report_pdf, "print_report",
                        lambda win, printer, opts: captured.update(opts=opts))
    printing.open_print_dialog(w)
    assert "opts" in captured, "print_report was never reached"
    assert captured["opts"]["model"] is True


def test_prompt_export_options_covers_every_result_surface(w, monkeypatch):
    """The picker offers every section of a report. After a run it starts
    with the use case "Explain the study": no long tables, no logs."""
    monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.Accepted)
    opts = printing._prompt_export_options(w, "Test")
    study = use_case("study").sections
    assert {k: opts[k] for k in SECTION_KEYS} == {
        k: k in study for k in SECTION_KEYS}
    assert opts["attach_model"] is False
    assert opts["orientation"] == "portrait"


def test_prompt_export_options_disables_run_dependent_sections_when_empty(
        qapp, monkeypatch):
    from raptor.gui.ui.main_window import MainWindow
    empty_w = MainWindow()
    empty_w._load_into_app(load_rbd(os.path.join(
        GOLD, "TwoBlockRedundancy", "input.rbd")), "x")
    # no run performed -- _report_data is empty

    captured_checks = {}

    def fake_exec(self):
        from PySide6.QtWidgets import QCheckBox
        for cb in self.findChildren(QCheckBox):
            captured_checks[cb.text()] = cb.isEnabled()
        return QDialog.Accepted
    monkeypatch.setattr(QDialog, "exec", fake_exec)
    opts = printing._prompt_export_options(empty_w, "Test")
    # the model needs no run; the rest is off, and cannot be ticked
    assert [k for k in SECTION_KEYS if opts[k]] == ["basis", "model", "inputs"]


def test_export_pdf_renders_every_section(w, tmp_path):
    opts = {**dict.fromkeys(SECTION_KEYS, True), "name": "Test", "revision": "1", "date": "2026-08-30"}
    path = tmp_path / "report.pdf"
    report_pdf.export_pdf(w, str(path), opts)
    assert path.read_bytes()[:5] == b"%PDF-"
    import tempfile
    from pathlib import Path
    from raptor.api.report_html import build_html
    with tempfile.TemporaryDirectory() as td:
        html = build_html(report_pdf.gather(w, opts, Path(td)))
    titles = re.findall(r"<h2[^>]*>([^<]+)</h2>", html)
    assert titles == ["Contents", *(s.title for s in SECTIONS)]
    assert "Availability" in html and "Run on" in html


def test_export_pdf_handles_no_results_gracefully(qapp, tmp_path):
    """Every section requested but no run performed yet -- the renderer
    must still produce a valid (mostly placeholder-text) PDF, not crash."""
    from raptor.gui.ui.main_window import MainWindow
    empty_w = MainWindow()
    empty_w._load_into_app(load_rbd(os.path.join(
        GOLD, "TwoBlockRedundancy", "input.rbd")), "x")
    opts = {**dict.fromkeys(SECTION_KEYS, True), "name": "", "revision": "", "date": ""}
    path = str(tmp_path / "empty_report.pdf")
    report_pdf.export_pdf(empty_w, path, opts)
    assert os.path.exists(path)
    assert os.path.getsize(path) > 0


def test_main_window_export_pdf_uses_shared_options_dialog(w, monkeypatch, tmp_path):
    """`_export_pdf` goes through the same options picker as Print."""
    called = {"prompted": False}

    def fake_prompt(win, title, **_kw):
        called["prompted"] = True
        return {"model": True, "name": "", "revision": "", "date": ""}
    monkeypatch.setattr(printing, "_prompt_export_options", fake_prompt)
    path = str(tmp_path / "via_ribbon.pdf")
    monkeypatch.setattr(_fdg, "getSaveFileName",
                        staticmethod(lambda *a, **kw: (path, "")))
    w._export_pdf()
    assert called["prompted"], "_export_pdf must prompt for section options"
    assert os.path.exists(path)


# ---------------------------------------------------------------------
# Print: the report's pages, one sheet each; and "Pages across".
# ---------------------------------------------------------------------

class _CountingPrinter(QPrinter):
    """A real `QPrinter` that also counts `newPage()` calls."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.new_page_calls = 0

    def newPage(self):
        self.new_page_calls += 1
        return super().newPage()


def test_print_puts_each_report_page_on_its_own_sheet(w, tmp_path):
    opts = {"model": True, "inputs": True, "diagram_tiles": 1,
            "name": "x", "revision": "1", "date": "2026"}
    pdf = tmp_path / "report.pdf"
    report_pdf.export_pdf(w, str(pdf), opts)
    from PySide6.QtPdf import QPdfDocument
    doc = QPdfDocument()
    doc.load(str(pdf))
    pages = doc.pageCount()
    doc.close()
    printer = _CountingPrinter(QPrinter.PrinterMode.ScreenResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setOutputFileName(str(tmp_path / "printed.pdf"))
    report_pdf.print_report(w, printer, opts)
    assert pages >= 3                       # cover, contents, diagram ...
    assert printer.new_page_calls + 1 == pages


def test_pages_across_splits_each_level_into_that_many_images(w, tmp_path):
    one = report_pdf.render_diagrams(w, tmp_path, tiles=1)
    three = report_pdf.render_diagrams(w, tmp_path, tiles=3)
    assert len(three) == 3 * len(one)
    assert [(f.part, f.of) for f in three[:3]] == [(1, 3), (2, 3), (3, 3)]
    assert three[0].title == one[0].title


def test_prompt_export_options_exposes_diagram_tiles(w, monkeypatch):
    """The "Pages across" spinbox must round-trip through opts."""
    from PySide6.QtWidgets import QSpinBox

    def fake_exec(self):
        for sp in self.findChildren(QSpinBox):
            sp.setValue(4)
        return QDialog.Accepted
    monkeypatch.setattr(QDialog, "exec", fake_exec)
    opts = printing._prompt_export_options(w, "Print")
    assert opts["diagram_tiles"] == 4


def test_prompt_export_options_defaults_diagram_tiles_to_one(w, monkeypatch):
    monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.Accepted)
    opts = printing._prompt_export_options(w, "Print")
    assert opts["diagram_tiles"] == 1


# ---------------------------------------------------------------------
# SVG diagram export -- the same content-rect measurement as the
# report's diagram pages, targeting a QSvgGenerator paint device. No options dialog: a diagram export has exactly one sensible
# output (the current view), unlike Print/Export PDF's section picker.
# ---------------------------------------------------------------------

def test_export_diagram_svg_writes_real_vector_content(w, monkeypatch,
                                                        tmp_path):
    path = str(tmp_path / "diagram.svg")
    monkeypatch.setattr(_fdg, "getSaveFileName",
                        staticmethod(lambda *a, **kw: (path, "")))
    w._export_diagram_svg()
    assert os.path.exists(path)
    text = open(path, encoding="utf-8").read()
    assert text.startswith("<?xml")
    assert "<svg" in text and "viewBox" in text
    assert os.path.getsize(path) > 1000   # not just an empty shell


def test_export_diagram_svg_cancel_does_not_write_a_file(w, monkeypatch,
                                                          tmp_path):
    monkeypatch.setattr(_fdg, "getSaveFileName",
                        staticmethod(lambda *a, **kw: ("", "")))
    w._export_diagram_svg()
    assert list(tmp_path.iterdir()) == []


def test_export_svg_action_enabled_after_load(w):
    assert w._export_svg_action.isEnabled()


def test_export_svg_action_disabled_before_any_model_loaded(qapp):
    empty_w = MainWindow()
    assert not empty_w._export_svg_action.isEnabled()


# ---------------------------------------------------------------------
# The title block's Project default and the model's own name. Both used
# to say "NewModel" after Save As: the window kept the chosen path in
# `_current_file` (the title-block reader looked for `_current_path`),
# and the model's `file_name` stayed at the new-model template's.
# ---------------------------------------------------------------------

def test_default_project_name_prefers_the_open_file():
    win = SimpleNamespace(_current_file="/tmp/series.rbds",
                          _current_path="/tmp/stale.rbd",
                          _rbd=SimpleNamespace(file_name="stale.rbd"))
    assert printing._default_project_name(win) == "series"


def test_default_project_name_falls_back_to_the_models_own_name():
    win = SimpleNamespace(_current_file=None,
                          _rbd=SimpleNamespace(file_name="Unit5.rbd"))
    assert printing._default_project_name(win) == "Unit5"


def test_default_project_name_is_NewModel_only_for_an_unnamed_model():
    win = SimpleNamespace(_current_file=None,
                          _rbd=SimpleNamespace(file_name=""))
    assert printing._default_project_name(win) == "NewModel"


def test_save_as_moves_the_models_name_with_the_file(qapp, tmp_path,
                                                     monkeypatch):
    """A model built as NewModel.rbd must report (and manifest) itself
    under the file it was actually saved to, without a reopen."""
    from raptor.core.run_manifest import build_manifest
    from raptor.core.edit.new_model import build_new_model

    win = MainWindow()
    win._load_into_app(build_new_model("NewModel"), None)
    qapp.processEvents()
    assert win._rbd.file_name == "NewModel.rbd"

    target = str(tmp_path / "series.rbds")
    monkeypatch.setattr(QFileDialog, "exec", lambda self: True)
    monkeypatch.setattr(QFileDialog, "selectedFiles", lambda self: [target])
    monkeypatch.setattr(win, "_remember_recent", lambda path: None)
    win._save_file_as()
    qapp.processEvents()

    assert win._current_file == target
    assert win._rbd.file_name == "series.rbds"
    assert printing._default_project_name(win) == "series"
    manifest = build_manifest(win._rbd, win._rbd.experiment or {})
    assert manifest["model_name"] == "series.rbds"



def test_the_story_section_keeps_its_charts_when_none_were_drawn(w, tmp_path):
    """Straight after a run, or after the diagram's walk through the
    hierarchy levels rebuilt the Charts page, no chart is drawn. The
    report read that empty set as "the caller chose no charts" and printed
    the Story without one."""
    w._results._charts_page._specs = {}
    content = report_pdf.gather(w, {"model": True, "charts": True,
                                    "name": "T"}, tmp_path)
    assert content.insight is not None
    assert content.insight.charts, "the Story section lost its charts"


def test_the_story_section_has_its_own_charts_and_the_ones_opened(w, tmp_path):
    """The report printed only the charts the reader had opened: one chart
    after opening one. It now has the Story's own set, as the CLI's report
    does, and adds an opened chart that the set lacks."""
    import copy
    w._results._charts_page._specs = {}
    base = report_pdf.gather(w, {"charts": True, "name": "T"}, tmp_path)
    titles = [c.title for c in base.insight.charts]
    assert len(titles) >= 3
    opened = base.insight.charts[0]
    extra = copy.copy(opened)
    extra.title = "A chart the reader opened"
    extra.provenance = dict(opened.provenance)
    w._results._charts_page._specs = {opened.title: opened, extra.title: extra}
    content = report_pdf.gather(w, {"charts": True, "name": "T"}, tmp_path)
    got = [c.title for c in content.insight.charts]
    assert got[:len(titles)] == titles
    assert got.count(opened.title) == 1
    assert got[-1] == "A chart the reader opened"


def test_a_use_case_ticks_its_sections_and_own_ticks_change_its_name(qapp):
    picker = printing.SectionPicker(has_results=True)
    use = picker.use_case
    use.setCurrentIndex(use.findData("decision"))
    assert picker.sections() == ["summary", "charts"]
    picker.checks["model"].setChecked(True)
    assert use.currentData() == ""
    picker.checks["model"].setChecked(False)
    assert use.currentData() == "decision"


def test_only_a_pdf_can_be_asked_to_carry_the_model(w, monkeypatch):
    from PySide6.QtWidgets import QCheckBox

    def tick_all(self):
        for box in self.findChildren(QCheckBox):
            box.setChecked(True)
        return QDialog.Accepted
    monkeypatch.setattr(QDialog, "exec", tick_all)
    assert printing._prompt_export_options(w, "Print")["attach_model"] is False
    assert printing._prompt_export_options(
        w, "Export PDF", can_attach=True)["attach_model"] is True


def test_the_window_and_the_command_line_make_the_same_sections(w, tmp_path):
    """One set of tables for Print, Export PDF and the spreadsheets."""
    from raptor.api.report_plan import in_sections
    from raptor.api.tables import collect_sections
    from raptor.gui.ui.tables_dialog import gather
    opts = dict.fromkeys(use_case("data").sections, True)
    content = report_pdf.gather(w, {**opts, "name": "T"}, tmp_path)
    rbd, bundle, _path, _name = gather(w)
    sheets = {t.key for t in collect_sections(rbd, bundle, ["data"])}
    printed = {t.key for t in in_sections(content.results, content.sections)}
    assert printed and printed <= sheets
    assert {k for k in sheets if k.startswith("model.")} == {
        t.key for t in in_sections(content.record.tables, content.sections)}
