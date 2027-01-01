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
from raptor.api.report_plan import USE_CASES, chosen_sections
from raptor.core.atomic_io import atomic_write, atomic_write_text

#: The sections when none are asked for: the use case offered first.
DEFAULT_SECTIONS = USE_CASES[0].sections


class ReportError(ValueError):
    """The report cannot be written (unknown suffix, missing run)."""


def report_content(workspace: Any, run_id: str, *, title: str | None = None,
                   sections: tuple[str, ...] = DEFAULT_SECTIONS,
                   image_dir: Path | None = None,
                   inline_images: bool = False,
                   attach_model: bool = False) -> ReportContent:
    """The report for stored run `run_id`, with the sections of
    `raptor.api.report_plan` (or a use case's name) that are asked for.
    `attach_model` puts the model file in the report.

    Images are written into `image_dir` (for a PDF) or, with
    `inline_images`, embedded as data URIs (a single-file HTML report).
    """
    from raptor.api.insight import report_section
    from raptor.api.presentation import pooled_outages, run_info
    from raptor.api.run import run_dir
    from raptor.api.run_tables import bundle_from_run, read_per_run, read_summary
    from raptor.api.model_record import model_record
    from raptor.api.tables import result_tables

    try:
        chosen = chosen_sections(sections)
    except ValueError as exc:
        raise ReportError(str(exc)) from exc
    summary = read_summary(run_dir(workspace, run_id), run_id)
    model_id = summary.get("model_id")
    rbd = workspace.get(model_id).rbd if model_id else None
    name = str(summary.get("model_name") or "model")
    content = ReportContent(title=title or name, sections=chosen)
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
                                manifest=_manifest(workspace, run_id, summary))
        content.record = model_record(rbd)
        if "model" in chosen:
            content.diagrams = _diagrams(rbd, content.record, image_dir,
                                         inline_images)
        if attach_model:
            content.attachment = attach(rbd, name, image_dir)
    # The cover's key figures come with every report, whether or not the
    # result tables are printed: the reader's first page answers first.
    bundle = bundle_from_run(workspace, run_id)
    tables = result_tables(bundle)
    content.summary = next((t for t in tables if t.key == "results.summary"), None)
    content.outage_rate = pooled_outages(read_per_run(run_dir(workspace, run_id), run_id))
    content.results = tables
    content.event_log = next(
        (t for t in tables if t.key == "results.event_log"), None)
    content.weak_link_note = WEAK_LINK_NOTE
    if {"summary", "charts", "checks"} & set(chosen):
        content.insight = report_section.from_run(workspace, run_id, rbd=rbd)
    return content


WEAK_LINK_NOTE = (
    "Weak link analysis was off for these results. Turn it on and run again "
    "to see each element's own availability.")


def _manifest(workspace: Any, run_id: str, summary: dict) -> dict[str, Any]:
    """What identifies the run: its stored manifest's seed and hashes."""
    out = {k: summary[k] for k in ("model_hash", "digest", "seed_strategy")
           if summary.get(k)}
    stored = summary.get("manifest")
    if isinstance(stored, dict):
        out = {**stored, **out}
    out["analyses"] = summary.get("analyses") or []
    if "seed" in summary:
        seed = int(summary["seed"] or 0)
        out.setdefault("seed_strategy",
                       f"seed {seed}; choose Seed ▸ Number {seed} to repeat "
                       "this run" if seed else
                       "Raptor 7 seed table, fixed: the same file gives the "
                       "same run again")
    return out


def attach(rbd: Any, name: str, folder: Path | None) -> str:
    """Write the model into the report's *folder*, for the PDF to carry; the
    file's name. Saved versions and results stay out of it."""
    from raptor.api.table_export import safe_stem
    from raptor.core.fileio.rbds import render_rbds
    if folder is None:
        raise ReportError("only a PDF can carry the model file")
    file = f"{safe_stem(name)}.rbds"
    (folder / file).write_text(render_rbds(rbd), encoding="utf-8")
    return file


#: The report's figure slot (`report_html`: a landscape A4 page less its
#: margins, diagrams at most 105 mm tall), in CSS px (96 per inch).
_SLOT_W_PX = (297 - 32) / 25.4 * 96
_SLOT_H_PX = 105 / 25.4 * 96


def _legibility_note(meta: dict[str, Any]) -> str:
    """The same rule as `render_diagram` (labels ~8 scene units tall,
    legible from 7 px), applied to the size the drawing prints at."""
    w, h = float(meta.get("width") or 1), float(meta.get("height") or 1)
    px_per_unit = min(1.0, _SLOT_W_PX / max(w, 1.0), _SLOT_H_PX / max(h, 1.0))
    effective_label_px = round(8.0 * px_per_unit, 1)
    if effective_label_px >= 7.0:
        return ""
    points = effective_label_px * 72 / 96
    return (f"The labels of this level print at about {points:.1f} pt. Zoom in "
            "to read them: the drawing stays sharp.")


def _diagrams(rbd: Any, record: Any, image_dir: Path | None,
              inline: bool) -> list[Figure]:
    """A diagram of every level that is not built like an earlier one, each
    with a note when it prints too small to read."""
    from raptor.render.svg import render_svg
    figures = []
    for level in record.level_to_draw():
        svg, meta = render_svg(rbd, level=level.id)
        if inline or image_dir is None:
            data = base64.b64encode(svg.encode("utf-8")).decode("ascii")
            src = f"data:image/svg+xml;base64,{data}"
        else:
            src = f"diagram_{level.id}.svg"
            (image_dir / src).write_text(svg, encoding="utf-8")
        figures.append(Figure(level.name, src, _legibility_note(meta),
                              level=level.id))
    return figures


def write_report(workspace: Any, run_id: str, path: str | Path, *,
                 title: str | None = None,
                 sections: tuple[str, ...] = DEFAULT_SECTIONS,
                 attach_model: bool = False) -> Path:
    """Write the report of stored run `run_id` to `path`: `.pdf` or `.html`
    (one self-contained file).  `attach_model` puts the model file inside the
    PDF.  Returns the path written."""
    out = Path(path)
    suffix = out.suffix.lower()
    if suffix not in (".pdf", ".html", ".htm"):
        raise ReportError(f"{out.name}: a report is .pdf or .html")
    if attach_model and suffix != ".pdf":
        raise ReportError("only a PDF can carry the model file")
    if suffix == ".pdf":
        with tempfile.TemporaryDirectory(prefix="raptor_report_") as td:
            folder = Path(td)
            document = build_html(report_content(
                workspace, run_id, title=title, sections=sections,
                image_dir=folder, attach_model=attach_model))
            made = folder / "report.pdf"
            write_pdf(document, made, folder)
            atomic_write(out, made.read_bytes())
    else:
        atomic_write_text(out, build_html(report_content(
            workspace, run_id, title=title, sections=sections,
            inline_images=True)))
    return out
