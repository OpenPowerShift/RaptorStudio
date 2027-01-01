"""Print and Export PDF on a large model (#892): the window stays on its
level and alive, the work can be cancelled, a printed file is the report's
own PDF, and no long report is copied into memory."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QIODevice, QTimer
from PySide6.QtGui import QPageLayout, QPageRanges, QPageSize
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import QApplication, QProgressDialog

from raptor.api.report_html import NoSuchPages, chosen_pages
from raptor.api.tables import LineRows, ResultsBundle, result_tables
from raptor.core.fileio.model_file import load_model_file
from raptor.core.fileio.rbdz import ArchivedLines
from raptor.core.result_streams import ResultStream
from raptor.gui.ui import diagram_svg, printing, report_job, report_pdf
from raptor.gui.ui.main_window import MainWindow
from raptor.gui.ui.report_job import ReportCancelled, ReportJob

MODEL = (Path(__file__).resolve().parents[2] / "new_docs" / "models"
         / "SolarFarm1.rbds")
OPTS = {"model": True, "inputs": True, "name": "x", "revision": "1", "date": "2026"}


@pytest.fixture()
def win():
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    window._load_into_app(load_model_file(str(MODEL)), str(MODEL))
    app.processEvents()
    return window


def _pages(path) -> int:
    doc = QPdfDocument()
    doc.load(str(path))
    try:
        return doc.pageCount()
    finally:
        doc.close()


# ------------------------------------------------------------- the window

def test_the_window_stays_on_its_level_while_the_diagrams_are_drawn(
        win, tmp_path):
    view = win._diagram_dock.view
    level = next(iter(view.hiers))
    view.enter_level(level)
    items, moves = dict(view._block_items), []
    view.level_changed.connect(moves.append)
    try:
        figures = report_pdf.render_diagrams(win, tmp_path)
    finally:
        view.level_changed.disconnect(moves.append)
    assert len({f.file.split("_")[1] for f in figures}) == len(
        report_pdf.hierarchy_levels(win))
    assert moves == [] and view._current_parent == level
    assert view._block_items == items           # not rebuilt either
    view.go_home()


def test_the_drawn_copy_shows_what_the_canvas_shows(win):
    view = win._diagram_dock.view
    some = next(iter(view._block_items), None) or next(iter(view._node_items))
    kind = "block" if some in view._block_items else "node"
    view.set_tag_view({f"{kind}:{some}"})
    try:
        want = {k: i.opacity() for k, i in view._node_items.items()}
        with diagram_svg.level_drawer(view) as show:
            copy = show(0)
            assert copy is not view
            assert {k: i.opacity()
                    for k, i in copy._node_items.items()} == want
        assert min(want.values()) < 1.0
    finally:
        view.set_tag_view(None)


def test_the_window_repaints_while_the_pdf_is_written(win, tmp_path):
    beats = []
    timer = QTimer()
    timer.timeout.connect(lambda: beats.append(1))
    timer.start(20)
    with ReportJob(win, "Export PDF") as job:
        job.write_pdf("<p>x</p>", tmp_path / "x.pdf", tmp_path)
    timer.stop()
    assert len(beats) > 5
    assert _pages(tmp_path / "x.pdf") == 1


def test_work_off_the_gui_thread_gives_back_its_result_or_its_error(win):
    def broken():
        raise KeyError("gone")
    with ReportJob(win, "Print") as job:
        assert job.in_thread(lambda: 7) == 7
        with pytest.raises(KeyError):
            job.in_thread(broken)


def test_a_pdf_that_cannot_be_written_says_why(win, tmp_path):
    with ReportJob(win, "Export PDF") as job, pytest.raises(OSError) as error:
        job.write_pdf("<p>x</p>", tmp_path / "no" / "x.pdf", tmp_path)
    assert "No such file" in str(error.value)


# ----------------------------------------------------------------- cancel

def _cancel_at(monkeypatch, text: str) -> None:
    step = ReportJob.step

    def stepped(self, now, done=0, total=0):
        if now == text:
            self._dialog.cancel()
        step(self, now, done, total)
    monkeypatch.setattr(ReportJob, "step", stepped)


@pytest.mark.parametrize("at", ["Drawing the diagrams", "Writing the PDF"])
def test_cancel_leaves_no_file_and_keeps_the_old_one(
        win, tmp_path, monkeypatch, at):
    target = tmp_path / "report.pdf"
    target.write_bytes(b"old")
    _cancel_at(monkeypatch, at)
    with pytest.raises(ReportCancelled):
        report_pdf.export_pdf(win, str(target), OPTS)
    assert [p.name for p in tmp_path.iterdir()] == ["report.pdf"]
    assert target.read_bytes() == b"old"
    assert not [d for d in win.findChildren(QProgressDialog) if d.isVisible()]


def test_cancel_stops_the_process_that_writes_the_pdf(
        win, tmp_path, monkeypatch):
    import multiprocessing
    with ReportJob(win, "Export PDF") as job:
        QTimer.singleShot(100, job._dialog.cancel)
        with pytest.raises(ReportCancelled):
            job.write_pdf("<p>x</p>" * 20000, tmp_path / "x.pdf", tmp_path)
    assert not [p for p in multiprocessing.active_children()
                if p.name == "report-pdf"]


def test_a_cancelled_export_is_reported_in_the_status_bar(
        win, tmp_path, monkeypatch):
    monkeypatch.setattr(printing, "_prompt_export_options",
                        lambda *_a, **_k: dict(OPTS))
    _cancel_at(monkeypatch, "Drawing the diagrams")
    win._export_pdf(path=str(tmp_path / "r.pdf"))
    assert win._statusbar.currentMessage() == "PDF export cancelled"
    assert win._export_in_progress is False
    assert list(tmp_path.iterdir()) == []


# ------------------------------------------------------------------ print

def _print_to(win, monkeypatch, target: Path, ranges: str = "",
              paper=QPageSize.PageSizeId.A4) -> None:
    monkeypatch.setattr(printing, "_prompt_export_options",
                        lambda *_a, **_k: dict(OPTS))

    def accept(dialog):
        dialog.printer().setOutputFileName(str(target))
        dialog.printer().setPageSize(QPageSize(paper))
        if ranges:
            dialog.printer().setPageRanges(QPageRanges.fromString(ranges))
        return QPrintDialog.DialogCode.Accepted
    monkeypatch.setattr(QPrintDialog, "exec", accept)
    printing.open_print_dialog(win)


def test_print_to_file_saves_the_reports_own_pdf(win, tmp_path, monkeypatch):
    monkeypatch.setattr(report_pdf, "print_report",
                        lambda *_a: pytest.fail("drawn page by page"))
    target = tmp_path / "printed.pdf"
    _print_to(win, monkeypatch, target)
    doc = QPdfDocument()
    doc.load(str(target))
    assert "WeasyPrint" in doc.metaData(QPdfDocument.MetaDataField.Producer)
    doc.close()
    assert win._statusbar.currentMessage() == "PDF saved: printed.pdf"
    assert [p.name for p in tmp_path.iterdir()] == ["printed.pdf"]


def test_print_to_file_follows_the_page_range_and_the_paper(
        win, tmp_path, monkeypatch):
    target = tmp_path / "printed.pdf"
    _print_to(win, monkeypatch, target, "1,3-4", QPageSize.PageSizeId.Letter)
    doc = QPdfDocument()
    doc.load(str(target))
    size = doc.pagePointSize(0)
    assert doc.pageCount() == 3
    assert (round(size.width()), round(size.height())) == (612, 792)
    doc.close()


def test_a_range_past_the_end_is_an_error_not_an_empty_file(
        win, tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr("raptor.gui.ui.export_files.msgbox.critical",
                        lambda _w, _t, text: shown.append(text))
    _print_to(win, monkeypatch, tmp_path / "p.pdf", "900-901")
    assert "none is in the page range" in shown[0]
    assert list(tmp_path.iterdir()) == []


def test_chosen_pages():
    assert chosen_pages(None, 3) == [0, 1, 2]
    assert chosen_pages([(2, 2), (4, 9)], 5) == [1, 3, 4]
    with pytest.raises(NoSuchPages):
        chosen_pages([(6, 7)], 5)


class _Printer(QPrinter):
    sheets = 1
    aborted = False

    def newPage(self):  # noqa: N802 - Qt name
        self.sheets += 1
        return super().newPage()

    def abort(self):
        self.aborted = True
        return super().abort()


def _printer(path: Path) -> _Printer:
    printer = _Printer(QPrinter.PrinterMode.HighResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setOutputFileName(str(path))
    printer.setPageOrientation(QPageLayout.Orientation.Portrait)
    return printer


def test_a_printer_gets_the_pages_asked_for_at_a_bounded_size(
        win, tmp_path, monkeypatch):
    sizes = []
    render = QPdfDocument.render

    def sized(self, page, size):
        sizes.append((page, size.width(), size.height()))
        return render(self, page, size)
    monkeypatch.setattr(QPdfDocument, "render", sized)
    printer = _printer(tmp_path / "sheets.pdf")
    assert printer.resolution() > report_pdf.PRINT_DPI
    printer.setPageRanges(QPageRanges.fromString("2-3"))
    report_pdf.print_report(win, printer, OPTS)
    assert printer.sheets == 2 and [s[0] for s in sizes] == [1, 2]
    # A4 at 300 dpi: 35 MB a page, not 550
    assert max(max(s[1:]) for s in sizes) <= 3510


def test_cancel_while_printing_drops_the_print_job(
        win, tmp_path, monkeypatch):
    _cancel_at(monkeypatch, "Printing the pages")
    printer = _printer(tmp_path / "sheets.pdf")
    with pytest.raises(ReportCancelled):
        report_pdf.print_report(win, printer, OPTS)
    assert printer.aborted


# --------------------------------------------------------------- pictures

def test_a_diagram_in_the_report_is_lines_and_text_at_its_own_size(
        win, tmp_path):
    figures = report_pdf.render_diagrams(win, tmp_path)
    svg = (tmp_path / figures[0].file).read_text(encoding="utf-8")
    assert "<text" in svg and "textLength=" in svg
    assert "<image" not in svg
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    view = win._diagram_dock.view
    diagram_svg.draw_svg(view, view.export_rect(), buffer)
    # 8 pt text is 8 * 96 / 72 units high on the canvas; Qt's 72 dpi wrote 8
    assert 'font-size="10.6667"' in buffer.data().toStdString()


def test_a_note_taller_than_its_box_draws_only_whole_lines():
    from PySide6.QtWidgets import QGraphicsScene
    from raptor.gui.ui.diagram_annotations import _AnnoText
    QApplication.instance() or QApplication([])
    scene = QGraphicsScene()
    text = "word " * 100

    def note(height: float) -> _AnnoText:
        item = _AnnoText(1, 0, {"text": text, "font_size": 12}, None,
                         0.0, 0.0, text, 120.0, height)
        scene.addItem(item)
        return item
    cut = note(60.0)
    assert cut._text_is_clipped()
    line = cut.document().begin().layout().lineAt(0).height()
    shown = cut._whole_lines().height()
    assert 0 < shown < cut._inner_box().height()
    lines = (shown + 1) / line
    assert lines == pytest.approx(round(lines), abs=0.05)
    whole = note(4000.0)
    assert whole._whole_lines() == whole._inner_box()


# ----------------------------------------------------------------- memory

def test_a_long_cost_report_stays_in_its_file(tmp_path, monkeypatch):
    path = tmp_path / "cost.txt"
    path.write_text("a\nb\nc\n", encoding="utf-8")
    monkeypatch.setattr(ArchivedLines, "read_all_lines",
                        lambda _s: pytest.fail("read into memory"))
    table = next(t for t in result_tables(
        ResultsBundle(cost_lines=ArchivedLines(path)))
        if t.key == "results.interim_cost")
    assert isinstance(table.rows, LineRows)
    assert len(table.rows) == 3
    assert list(table.rows) == [["a"], ["b"], ["c"]]
    assert table.rows[1:] == [["b"], ["c"]] and table.rows[-1] == ["c"]
    assert table.rows[::-1] == [["c"], ["b"], ["a"]]
    with pytest.raises(IndexError):
        table.rows[3]
    from raptor.api.table_export import _write_workbooks
    written = _write_workbooks([table], tmp_path, "m", None, [],
                               model_name="m", text_beside=True)
    assert written[0].read_text(encoding="utf-8") == "a\nb\nc\n"


def test_a_stream_is_read_line_by_line(monkeypatch):
    stream = ResultStream("cost")
    stream.extend(["x", "y"])
    monkeypatch.setattr(ResultStream, "read_all_lines",
                        lambda _s: pytest.fail("read into memory"))
    assert list(stream) == ["x", "y"]
    os.unlink(stream.path)
    assert list(stream) == []


def test_the_report_asks_for_no_long_report(win, monkeypatch):
    results = win._results
    monkeypatch.setattr(results, "has_results", lambda: True)
    monkeypatch.setattr(results, "_cost_lines", ["line"])
    monkeypatch.setattr(results, "_eor_lines", ["line"])
    short = results.results_bundle(long_reports=False)
    assert not (short.cost_lines or short.end_of_run_lines
                or short.capacity_lines or short.event_logs)
    assert results.results_bundle().cost_lines == ["line"]


def test_how_often_a_waiting_job_looks():
    assert report_job._POLL_MS <= 100      # Cancel answers at once
