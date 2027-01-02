"""Export PDF and Print: gather the window's content for a report.

The layout lives in `raptor.api.report_html` (Qt-free). This module does
the parts that need the window: drawing each hierarchy level's diagram
and the current graph, and reading the result set, the event log the user
has filtered to, and the raw report text off the Results dock. Print makes
the same PDF, then sends its pages to the printer or, for "print to file",
saves it, so a printed report and an exported one are the same document.
`report_job` shows how far it has got and keeps the window alive.
"""
from __future__ import annotations

import math
import shutil
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtCore import QBuffer, QIODevice, QRectF, Qt
from PySide6.QtGui import QPainter

from raptor.api.report_html import (
    PAPERS, Figure, ReportContent, TextBlock, build_html, chosen_pages)
from raptor.api.model_record import ModelRecord, model_record
from raptor.api.report import WEAK_LINK_NOTE, attach
from raptor.api.report_plan import SECTIONS
from raptor.api.tables import RESULTS, Table, result_tables
from raptor.gui.ui.diagram_svg import draw_svg, for_pdf, level_drawer
from raptor.gui.ui.export_files import replacing
from raptor.gui.ui.report_job import ReportJob

#: Most dots per inch a page is drawn at for the printer. A printer that
#: reports 1,200 would need over 500 MB for one A4 page, and a spool file of
#: gigabytes, for text that reads the same.
PRINT_DPI = 300
#: Widest stretch of diagram (scene units) shown across one landscape page
#: with its labels still readable (about 6 pt); a longer level is cut into
#: strips that are stacked down the page.
UNITS_PER_STRIP = 1400
#: Only a level at least this many times wider than high is cut into strips;
#: a squarer one is fitted to the page whole (cutting it would break its links).
STRIP_MIN_ASPECT = 6.0
#: Most strips one level is cut into automatically.
MAX_AUTO_TILES = 12
#: Each strip repeats this much of its neighbours (scene units), so a block on
#: a cut is whole in one of them.
STRIP_OVERLAP = 90


def hierarchy_levels(win) -> list[tuple[int, str]]:
    """[(hier_id, name), ...] for every level in the model, Home first
    (id 0), from the raw HIERARCHY_DATA rows. `view.hiers` is
    level-scoped, so it cannot list every level up front."""
    rbd = getattr(win, "_rbd", None)
    levels = [(0, "Home")]
    sec = rbd.sections.get("HIERARCHY_DATA") if rbd is not None else None
    if not sec:
        return levels
    from raptor.core.fileio.typed import hier_from_row
    for row in sec.rows:
        try:
            h = hier_from_row(row)
        except (ValueError, KeyError):
            continue
        if h.id:
            levels.append((h.id, h.name or f"Hierarchy {h.id}"))
    return levels


class _Inline:
    """`ReportJob` without a window: each step is done where it is called."""

    def step(self, text: str, done: int = 0, total: int = 0) -> None:
        pass

    def in_thread(self, work: Callable[[], Any]) -> Any:
        return work()


def _render_level(v, folder: Path, hid: int, tiles: int) -> list[str]:
    """One level's diagram as file(s): one, or *tiles* strips side by side
    when it is to be printed across that many pages."""
    src = v.export_rect()
    step = src.width() / tiles
    names = []
    for i in range(tiles):
        left, right = src.left() + i * step, src.left() + (i + 1) * step
        if tiles > 1:
            left = max(left - STRIP_OVERLAP, src.left())
            right = min(right + STRIP_OVERLAP, src.right())
        name = f"diagram_{hid}_{i + 1}.svg"
        picture = QBuffer()
        picture.open(QIODevice.OpenModeFlag.WriteOnly)
        draw_svg(v, QRectF(left, src.top(), right - left, src.height()),
                 picture)
        (folder / name).write_text(
            for_pdf(picture.data().toStdString()), encoding="utf-8")
        names.append(name)
    return names


def _tiles_for(v, asked: int) -> int:
    """Strips for one level: what was asked for ("Pages across" is the
    minimum), or more when the level is a long chain whose labels would be
    too small across one page."""
    src = v.export_rect()
    aspect = src.width() / max(src.height(), 1.0)
    auto = 1
    if aspect >= STRIP_MIN_ASPECT and src.width() > UNITS_PER_STRIP:
        auto = math.ceil(src.width() / UNITS_PER_STRIP)
    return max(asked, min(auto, MAX_AUTO_TILES))


def render_diagrams(win, folder: Path, tiles: int = 1,
                    job: ReportJob | _Inline | None = None,
                    record: ModelRecord | None = None) -> list[Figure]:
    """Every hierarchy level's diagram, Home first; with the model's *record*,
    one of each kind of level. They are drawn on a view of their own: the
    window stays on its level."""
    job = job or _Inline()
    figs: list[Figure] = []
    tiles = max(1, int(tiles or 1))
    levels = (hierarchy_levels(win) if record is None else
              [(lv.id, lv.name) for lv in record.level_to_draw()])
    with level_drawer(win._diagram_dock.view) as show:
        for n, (hid, name) in enumerate(levels):
            job.step("Drawing the diagrams", n + 1, len(levels))
            view = show(hid)
            files = _render_level(view, folder, hid, _tiles_for(view, tiles))
            for i, f in enumerate(files):
                figs.append(Figure(name, f, part=i + 1, of=len(files),
                                   level=hid))
    return figs


def _render_graph(win, folder: Path) -> list[Figure]:
    """The chart over time the reader is looking at (or the first one the
    run recorded), drawn at a fixed page-friendly size."""
    page = getattr(win._results, "_charts_page", None)
    if page is None:
        return []
    from raptor.api.insight.timecharts import TIME_CHARTS
    key = page.selected_key() or ""
    if key not in TIME_CHARTS or page.missing_reason(key, whole_run=True):
        key = next((k for k in ("availability-band", "availability-through-run",
                                "capacity-band", "capacity-through-run")
                    if not page.missing_reason(k, whole_run=True)), "")
    if not key:
        return []
    spec = page._time_spec(key)
    if spec is None:
        return []
    from raptor.gui.ui.chart_widget import ChartWidget
    widget = ChartWidget()
    widget.resize(1800, 800)
    widget.set_spec(spec)
    pm = widget.grab()
    widget.deleteLater()
    if pm.isNull() or pm.width() <= 1:
        return []
    pm.save(str(folder / "graph.png"))
    return [Figure(spec.title, "graph.png")]


def _event_log(win) -> Table | None:
    headers, rows = win._results.event_log_table()
    if not rows:
        return None
    return Table("results.event_log", "Event log", RESULTS, list(headers),
                 [list(r) for r in rows],
                 text_cols=set(range(1, len(headers))))


def _raw_blocks(win) -> list[TextBlock]:
    from raptor.gui.ui.printing import collect_raw_report_sections
    where = ("The whole report: Results ▸ Raw ▸ Save, or File ▸ Export "
             "▸ Export Tables.")
    return [TextBlock(title.replace("Raw Report — ", ""), lines, where,
                      total)
            for title, lines, total in collect_raw_report_sections(win)]


def _insight(win) -> Any:
    """The Story, charts and checks from the results already on screen."""
    res = win._results
    story = (res._story_page.story()
             if hasattr(res, "_story_page") else None)
    if story is None or not getattr(res, "_report_data", None):
        return None
    from raptor.api.fixed_costs import fixed_costs_of
    from raptor.api.insight import report_section
    from raptor.api.run import _rd_to_dict
    from raptor.core.run_manifest import stats_start
    per_run = [_rd_to_dict(rd) for rd in res._report_data]
    attribution = (res._drivers_page.attribution()
                   if hasattr(res, "_drivers_page") else None)
    page = getattr(res, "_charts_page", None)
    try:
        # The Story's own charts, as the CLI's report has them, then any
        # other chart the reader opened. Taking only the opened charts
        # printed one chart, or none straight after a run.
        section = report_section.from_parts(
            story, per_run, attribution=attribution,
            cost_runs=list(getattr(page, "_cost_runs", None) or []) or None,
            stats_start=stats_start(getattr(res, "_manifest", None)),
            fixed_costs=fixed_costs_of(win._rbd),
            currency=getattr(win._rbd, "currency", None))
        if page is not None:
            from raptor.api.insight import charts as chart_data
            from raptor.api.insight.axes import currency as _currency
            have = {getattr(spec, "title", "") for spec in section.charts}
            with _currency(getattr(win._rbd, "currency", None)):
                section.charts += [chart_data.with_currency_stamp(spec)
                                   for spec in page._specs.values()
                                   if getattr(spec, "title", "") not in have]
        return section
    except Exception:  # noqa: BLE001 - the report must still print
        import logging
        logging.getLogger(__name__).exception("could not build the report story")
        return None


def _add_results(content: ReportContent, win, folder: Path,
                 job: ReportJob | _Inline | None = None) -> None:
    """The parts of the report that need a run."""
    job = job or _Inline()
    res = win._results
    job.step("Reading the results")
    bundle = res.results_bundle(model_name=content.title,
                                units=getattr(res, "_units", ""),
                                long_reports=False)
    tables = (job.in_thread(lambda: result_tables(bundle))
              if bundle is not None else [])
    content.results = tables
    # The cover's key figures, whether or not the result tables are printed.
    content.summary = next((t for t in tables if t.key == "results.summary"), None)
    from raptor.api.presentation import pooled_outages
    content.outage_rate = pooled_outages(getattr(res, "_report_data", None))
    content.notes = list(getattr(res, "_notes", []) or [])
    job.step("Drawing the charts")
    if {"summary", "charts", "checks"} & set(content.sections):
        content.insight = _insight(win)
    content.weak_link_note = WEAK_LINK_NOTE
    if "charts" in content.sections:
        content.graphs = _render_graph(win, folder)
    job.step("Reading the results")
    if "event_log" in content.sections:
        content.event_log = _event_log(win)
    if "raw" in content.sections:
        content.raw = _raw_blocks(win)
    if win._results_are_stale():
        from raptor.api.run import STALE_WARNING
        content.warnings.append(STALE_WARNING)


def gather(win, opts: dict, folder: Path,
           job: ReportJob | _Inline | None = None) -> ReportContent:
    """The report the options ask for, with images written to *folder*."""
    job = job or _Inline()
    name = opts.get("name") or "RAPTOR Studio report"
    content = ReportContent(
        title=name, sections=[s.key for s in SECTIONS if opts.get(s.key)],
        revision=opts.get("revision", ""),
        date=opts.get("date", ""),
        orientation=opts.get("orientation", "portrait"),
        paper=opts.get("paper", "A4"),
        currency=str(getattr(win._rbd, "currency", "") or ""))
    file = getattr(win, "_current_file", "") or ""
    if win._results.has_results():
        content.info = win._results.run_info(
            win._rbd, model=Path(file).stem or name, file=file)
        _add_results(content, win, folder, job)
    if win._rbd is not None:
        job.step("Reading the model")
        content.record = job.in_thread(lambda: model_record(win._rbd))
        if opts.get("model"):
            content.diagrams = render_diagrams(
                win, folder, opts.get("diagram_tiles", 1), job, content.record)
        if opts.get("attach_model"):
            content.attachment = attach(win._rbd, file or name, folder)
    return content


def _make_pdf(win, job: ReportJob, folder: Path, opts: dict,
              pages: Sequence[tuple[int, int]] | None = None) -> Path:
    """The report as a PDF in *folder*, only its *pages* if given."""
    content = gather(win, opts, folder, job)
    job.step("Writing the PDF")
    made = folder / "report.pdf"
    job.write_pdf(job.in_thread(lambda: build_html(content)), made, folder,
                  pages)
    return made


def export_pdf(win, path: str, opts: dict, *, title: str = "Export PDF",
               pages: Sequence[tuple[int, int]] | None = None) -> None:
    """File ▸ Export PDF. The file is made in a temporary folder, so one that
    is cancelled leaves nothing beside *path*. Raises `ReportCancelled`."""
    with tempfile.TemporaryDirectory(prefix="raptor_report_") as td, \
            ReportJob(win, title) as job:
        made = _make_pdf(win, job, Path(td), opts, pages)
        with replacing(path) as part:
            shutil.copyfile(made, part)


def page_ranges(printer) -> list[tuple[int, int]]:
    """The pages chosen in the print window; none chosen means all."""
    chosen = [(r.from_, r.to) for r in printer.pageRanges().toRangeList()]
    if not chosen and printer.fromPage() > 0:
        chosen = [(printer.fromPage(), printer.toPage() or printer.fromPage())]
    return chosen


def paper_of(printer) -> str:
    """The paper chosen in the print window, if the report can be laid out
    for it; else A4, which is scaled to the paper."""
    name = printer.pageLayout().pageSize().id().name
    return name if name in PAPERS else "A4"


def print_report(win, printer, opts: dict) -> None:
    """Print: the same PDF, page by page, onto *printer*. Each sheet takes
    its page's orientation (a wide table is printed landscape). Raises
    `ReportCancelled`; the printer is then told to drop the job."""
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QPageLayout
    from PySide6.QtPdf import QPdfDocument
    opts = {**opts, "paper": paper_of(printer)}
    with tempfile.TemporaryDirectory(prefix="raptor_print_") as td, \
            ReportJob(win, "Print") as job:
        doc = QPdfDocument()
        doc.load(str(_make_pdf(win, job, Path(td), opts)))

        def orient(page: int) -> None:
            points = doc.pagePointSize(page)
            printer.setPageOrientation(
                QPageLayout.Orientation.Landscape if points.width() > points.height()
                else QPageLayout.Orientation.Portrait)

        painter = QPainter()
        try:
            pages = chosen_pages(page_ranges(printer), doc.pageCount())
            dpi = min(printer.resolution(), PRINT_DPI)
            if pages:
                orient(pages[0])
            if not painter.begin(printer):
                raise OSError("the printer could not be opened")
            for n, page in enumerate(pages):
                job.step("Printing the pages", n + 1, len(pages))
                if n:
                    orient(page)
                    printer.newPage()
                points = doc.pagePointSize(page)
                image = doc.render(page, QSize(int(points.width() / 72 * dpi),
                                               int(points.height() / 72 * dpi)))
                target = printer.pageRect(printer.Unit.DevicePixel)
                fit = image.size().scaled(
                    int(target.width()), int(target.height()),
                    Qt.AspectRatioMode.KeepAspectRatio)
                painter.drawImage(QRectF(0, 0, fit.width(), fit.height()),
                                  image)
        except BaseException:
            printer.abort()
            raise
        finally:
            painter.end()
            doc.close()
