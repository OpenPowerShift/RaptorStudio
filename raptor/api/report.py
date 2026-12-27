"""The run report as a file, without the GUI.

The GUI's File > Export PDF lays the report out with
`raptor.api.report_html`; this builds the same document from a stored run so
the command line (`raptor explain --report`) and the MCP server
(`export_report`) can hand a decision maker the same pages.  Qt-free: the
diagram comes from the SVG renderer, the charts from `charts_svg`.
"""

from __future__ import annotations

import base64
import tempfile
from pathlib import Path
from typing import Any

from raptor.api.report_html import Figure, ReportContent, build_html, write_pdf
from raptor.core.atomic_io import atomic_write, atomic_write_text

#: What a report can carry, in the GUI dialog's order.
SECTIONS = ("diagram", "story", "results", "data_tables")
#: A reader's report: the answer and the picture; the tables are dozens of
#: pages on a real model, so they come on request.
DEFAULT_SECTIONS = ("diagram", "story")


class ReportError(ValueError):
    """The report cannot be written (unknown suffix, missing run)."""


def report_content(workspace: Any, run_id: str, *, title: str | None = None,
                   sections: tuple[str, ...] = DEFAULT_SECTIONS,
                   image_dir: Path | None = None,
                   inline_images: bool = False) -> ReportContent:
    """The report for stored run `run_id`.

    Images are written into `image_dir` (for a PDF) or, with
    `inline_images`, embedded as data URIs (a single-file HTML report).
    """
    from raptor.api.insight import report_section
    from raptor.api.presentation import pooled_outages, run_info
    from raptor.api.run import run_dir
    from raptor.api.run_tables import bundle_from_run, read_per_run, read_summary
    from raptor.api.tables import report_input_tables, result_tables

    unknown = set(sections) - set(SECTIONS)
    if unknown:
        raise ReportError(f"unknown report sections: {', '.join(sorted(unknown))}"
                          f" (choose from {', '.join(SECTIONS)})")
    summary = read_summary(run_dir(workspace, run_id), run_id)
    model_id = summary.get("model_id")
    rbd = workspace.get(model_id).rbd if model_id else None
    name = str(summary.get("model_name") or "model")
    content = ReportContent(title=title or name)
    from raptor.api.run import run_staleness
    staleness = run_staleness(workspace, summary, rbd=rbd) if rbd is not None else None
    if staleness is not None and staleness["warning"]:
        # the diagram and inputs below are the model as it is now
        content.warnings.append(staleness["warning"])
    from raptor.api.run_tables import run_currency
    content.currency = run_currency(workspace, run_id)
    if rbd is not None:
        content.info = run_info(rbd, model=name, runs=int(summary.get("num_runs") or 0),
                                units=str(summary.get("units") or ""),
                                manifest={"analyses": summary.get("analyses") or []})
    if "diagram" in sections and rbd is not None:
        content.diagrams = _diagrams(rbd, image_dir, inline_images)
    if "data_tables" in sections and rbd is not None:
        content.inputs = report_input_tables(rbd)
    # The cover's key figures come with every report, whether or not the
    # result tables are printed: the reader's first page answers first.
    bundle = bundle_from_run(workspace, run_id)
    tables = result_tables(bundle)
    content.summary = next((t for t in tables if t.key == "results.summary"), None)
    content.outage_rate = pooled_outages(read_per_run(run_dir(workspace, run_id), run_id))
    if "results" in sections:
        content.results = [t for t in tables
                           if t.section and t.section != "Weak link"]
        content.per_run = next((t for t in tables
                                if t.key == "results.per_run"), None)
    if "story" in sections:
        content.insight = report_section.from_run(workspace, run_id, rbd=rbd)
    return content


#: Hierarchy drawings a report carries after the top level; the rest are
#: named in a note (a large model has hundreds of hierarchies).
MAX_HIERARCHY_DIAGRAMS = 8
#: The report's figure slot (`report_html`: a landscape A4 page less its
#: margins, images at most 150 mm tall), in CSS px (96 per inch).
_SLOT_W_PX = (297 - 32) / 25.4 * 96
_SLOT_H_PX = 150 / 25.4 * 96


def _hierarchy_order(rbd: Any) -> list[tuple[int, str]]:
    """Every hierarchy as (id, name), level by level from the top, each
    level in file order."""
    from raptor.core.fileio.typed import hier_from_row
    sec = rbd.sections.get("HIERARCHY_DATA")
    children: dict[int, list[tuple[int, str]]] = {}
    for row in (sec.rows if sec is not None else []):
        if str(row.get("ID", "0")) == "0":
            continue
        h = hier_from_row(row)
        children.setdefault(h.parent_id, []).append((h.id, h.name or f"Hierarchy {h.id}"))
    order: list[tuple[int, str]] = []
    seen: set[int] = set()
    queue = [0]
    while queue:
        for hid, name in children.get(queue.pop(0), []):
            if hid not in seen:
                seen.add(hid)
                order.append((hid, name))
                queue.append(hid)
    return order


def _legibility_note(meta: dict[str, Any]) -> str:
    """The same rule as `render_diagram` (labels ~8 scene units tall,
    legible from 7 px), applied to the size the drawing prints at."""
    w, h = float(meta.get("width") or 1), float(meta.get("height") or 1)
    px_per_unit = min(1.0, _SLOT_W_PX / max(w, 1.0), _SLOT_H_PX / max(h, 1.0))
    effective_label_px = round(8.0 * px_per_unit, 1)
    if effective_label_px >= 7.0:
        return ""
    points = effective_label_px * 72 / 96
    return (f"This level is too large to print legibly on one page: its labels "
            f"come out at about {points:.1f} pt. Zoom in on part of it in the "
            "application, or with render_diagram's zoom_to.")


def _diagrams(rbd: Any, image_dir: Path | None, inline: bool) -> list[Figure]:
    """The top level and then each hierarchy's contents (up to
    `MAX_HIERARCHY_DIAGRAMS`), each with a note when it prints too small to
    read. The report used to draw the top level only, so a hierarchy's
    contents never appeared (finding 12)."""
    from raptor.render.svg import render_svg
    hierarchies = _hierarchy_order(rbd)
    levels = [(0, "Top level")] + [(hid, f"Hierarchy: {name}")
                                   for hid, name in hierarchies[:MAX_HIERARCHY_DIAGRAMS]]
    figures = []
    for level, title in levels:
        svg, meta = render_svg(rbd, level=level)
        caption = _legibility_note(meta)
        if inline or image_dir is None:
            data = base64.b64encode(svg.encode("utf-8")).decode("ascii")
            src = f"data:image/svg+xml;base64,{data}"
        else:
            src = "diagram.svg" if level == 0 else f"diagram_{level}.svg"
            (image_dir / src).write_text(svg, encoding="utf-8")
        figures.append(Figure(title, src, caption))
    left = len(hierarchies) - MAX_HIERARCHY_DIAGRAMS
    if left > 0:
        last = figures[-1]
        more = (f"{left} more hierarch{'y is' if left == 1 else 'ies are'} not drawn "
                f"here (the report draws the first {MAX_HIERARCHY_DIAGRAMS}); "
                "open them in the application or render them with render_diagram.")
        figures[-1] = Figure(last.title, last.file, f"{last.caption} {more}".strip())
    return figures


def write_report(workspace: Any, run_id: str, path: str | Path, *,
                 title: str | None = None,
                 sections: tuple[str, ...] = DEFAULT_SECTIONS,
                 ) -> Path:
    """Write the report of stored run `run_id` to `path`: `.pdf` or `.html`
    (one self-contained file).  Returns the path written."""
    out = Path(path)
    suffix = out.suffix.lower()
    if suffix not in (".pdf", ".html", ".htm"):
        raise ReportError(f"{out.name}: a report is .pdf or .html")
    if suffix == ".pdf":
        with tempfile.TemporaryDirectory(prefix="raptor_report_") as td:
            folder = Path(td)
            document = build_html(report_content(
                workspace, run_id, title=title, sections=sections,
                image_dir=folder))
            made = folder / "report.pdf"
            write_pdf(document, made, folder)
            atomic_write(out, made.read_bytes())
    else:
        atomic_write_text(out, build_html(report_content(
            workspace, run_id, title=title, sections=sections,
            inline_images=True)))
    return out
