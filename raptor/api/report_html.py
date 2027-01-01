"""A run's report as print-ready HTML, and that HTML as a PDF.

Export PDF, Print, the command line and the MCP server all come here, so a
report is the same whichever way it is made. The caller gathers the content
(the window draws the diagrams and graphs); this module lays it out: a cover
with the key figures, a contents page, then the chosen sections of
`raptor.api.report_plan` in their order.

The tables are the ones that the spreadsheets have, with the same references
(`raptor.api.model_record`); here a reference is a link, and the sections,
levels, charts and tables are bookmarks. A table too wide for a portrait page
turns its section to landscape. Long text (the End-of-Run report, the event
log) is capped, with a note saying how much was left out and where the whole
of it is.

`weasyprint` renders the PDF. Nothing here imports Qt.
"""
from __future__ import annotations
from raptor.api.insight.axes import pct

import html
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from raptor.api import report_model_html
from raptor.api.presentation import OutageRate, RunInfo, fmt, kind_of, to_number
from raptor.api.report_links import (
    anchor, names_to_refs, printed, resolve, result_rows)
from raptor.api.report_plan import (
    SECTION_KEYS, SECTIONS, in_sections, model_tables)
from raptor.api.tables import Table

#: More columns than this and a table goes on a landscape page.
PORTRAIT_MAX_COLS = 7
#: Rows of the event log a report shows; the rest are counted, not shown.
EVENT_LOG_ROWS = 2000
#: Tables that rank every element, largest first, and how many rows of them
#: the system results show.
TOP_ONLY = ("results.downtime_drivers", "results.lost_capacity")
TOP_ROWS = 15
#: Lines of one raw report a report shows.
RAW_LINES = 1500

#: The results sections, in reading order, and what each one is.
RESULT_SECTIONS: tuple[tuple[str, str], ...] = (
    ("Summary", "The system's measures over all runs."),
    ("Logistics", "Maintenance measures and the time spent in each "
                  "health state."),
    ("Sparing", "Spares used by each block, and the stock of each spare "
                "pool."),
    ("Resources", "How many of each repair resource were available."),
    ("Cost", "Costs by block and in total, averaged over the runs."),
    ("Capacity", "Flow through the system and each node."),
    ("Weak link", "Each element's own measures, to find the ones that "
                  "limit the system."),
)

#: Key figures on the cover: (measure label prefix, card title).  The
#: cover is read by people who do not know the acronyms: plain words, with
#: the acronym kept small under the value.
_KEY_FIGURES = (("Availability", "Availability"),
                ("MTBDE", "Time between outages"),
                ("MDT", "Time down per outage"), ("Reliability", "Reliability"),
                ("System failures", "System failures"),
                ("Total cost", "Total cost"))


#: Papers the report can be laid out for (their CSS names). On another one
#: the A4 pages are scaled to fit when they are printed.
PAPERS = ("A4", "A3", "Letter", "Legal")


@dataclass
class Figure:
    """An image the caller has written into the report's folder."""
    title: str
    file: str                      # relative to the PDF's base folder
    caption: str = ""
    part: int = 1                  # strip number, when a figure is cut
    of: int = 1                    # into this many strips (read in order)
    level: int | None = None       # the hierarchy level a diagram shows


@dataclass
class TextBlock:
    """Report text shown as it is (monospaced, not reflowed)."""
    title: str
    lines: Sequence[str]
    where: str = ""                # where the full text can be had
    #: Real length of the report; `lines` may hold only its bounded head.
    total_lines: int = 0


@dataclass
class ReportContent:
    title: str
    revision: str = ""
    date: str = ""
    orientation: str = "portrait"            # the default page
    paper: str = "A4"                        # a name of `PAPERS`
    info: RunInfo | None = None
    #: The sections to print (`raptor.api.report_plan.SECTION_KEYS`).
    sections: Sequence[str] = SECTION_KEYS
    #: The model as tables (`raptor.api.model_record.ModelRecord`).
    record: Any = None
    diagrams: list[Figure] = field(default_factory=list)
    #: Every result table of the run.
    results: list[Table] = field(default_factory=list)
    #: Shown under Summary: Raptor 7's censoring/sample notes.
    notes: list[str] = field(default_factory=list)
    #: Shown with the results for each element when there was no weak link
    #: analysis.
    weak_link_note: str = ""
    graphs: list[Figure] = field(default_factory=list)
    event_log: Table | None = None
    raw: list[TextBlock] = field(default_factory=list)
    #: The model file to put in the PDF, in the report's folder ("": none).
    attachment: str = ""
    #: The Story, its charts and the model checks (`raptor.api.insight.report_section`).
    insight: Any = None
    #: The run's Summary table, for the cover's key figures when the result
    #: tables themselves are not printed.
    summary: Table | None = None
    #: Outages and working time over all runs: the cover's "time between
    #: outages" (Raptor's MTBDE is a floor when outages are rare).
    outage_rate: OutageRate | None = None
    #: Printed boxed on the cover, before anything else: what makes the
    #: whole report suspect (the model was edited after the run).
    warnings: list[str] = field(default_factory=list)
    #: The model's currency, printed on the cover's cost card ("" = "$",
    #: the charts' default) (C20).
    currency: str = ""


# --------------------------------------------------------------------------
# HTML pieces
# --------------------------------------------------------------------------

def _e(text: Any) -> str:
    return html.escape("" if text is None else str(text))


#: Most value columns one table shows on a landscape page; a wider table
#: is shown as several, each repeating the row-label column.
LANDSCAPE_MAX_COLS = 11


def _column_groups(table: Table) -> list[Table]:
    n = len(table.headers)
    if n <= LANDSCAPE_MAX_COLS + 1:
        return [table]
    groups = []
    for start in range(1, n, LANDSCAPE_MAX_COLS):
        cols = [0, *range(start, min(start + LANDSCAPE_MAX_COLS, n))]
        groups.append(Table(
            table.key, table.title, table.group,
            [table.headers[i] for i in cols],
            [[r[i] if i < len(r) else "" for i in cols] for r in table.rows],
            text_cols={k for k, i in enumerate(cols)
                       if i in table.text_cols},
            section=table.section))
    return groups


def _model_table_html(table: Table) -> str:
    """A table of the model: its rows are what the report's links lead to."""
    heads, rows, left, targets = printed(table)
    ref = heads.index("Ref") if "Ref" in heads else 0
    body = []
    for shown, row in zip(rows, table.rows):
        name = str(row[table.headers.index(heads[ref])])
        kind = "data-ref" if table.key == "model.listing" else "id"
        target = f' {kind}="{anchor(name)}"' if targets else ""
        body.append(f"<tr{target}>" + "".join(
            f'<td class="{"l" if i in left else "n"}">{c}</td>'
            for i, c in enumerate(shown)) + "</tr>")
    head = "".join(f'<th class="{"l" if i in left else "n"}">{_e(h)}</th>'
                   for i, h in enumerate(heads))
    two = table.key == "model.links" and len(heads) <= 5
    level = "h4" if table.key == "model.listing" else "h3"
    return (f'<div class="table-block"><{level}>{_e(table.title)}</{level}>'
            + "".join(f"<p>{_e(n)}</p>" for n in table.notes)
            + ('<div class="two">' if two else "<div>") +
            f'<table class="{table.key.replace(".", "-")}'
            f'{" dense" if len(heads) > 9 else ""}"><thead><tr>{head}'
            f'</tr></thead><tbody>{"".join(body)}</tbody></table></div></div>')


def _table_html(table: Table, *, caption: str | None = None,
                max_rows: int | None = None,
                refs: dict[str, str] | None = None, rest: str = "") -> str:
    """*rest* says where the rows past *max_rows* are."""
    groups = _column_groups(table)
    if len(groups) == 1:
        return _one_table_html(table, caption=caption, max_rows=max_rows,
                               refs=refs, rest=rest)
    title = table.title if caption is None else caption
    out = []
    for n, g in enumerate(groups, 1):
        label = f"{title} ({n} of {len(groups)})" if title else \
            f"Part {n} of {len(groups)}"
        out.append(_one_table_html(g, caption=label, max_rows=max_rows,
                                   notes=n == len(groups), refs=refs,
                                   rest=rest))
    return "".join(out)


def is_wide(table: Table) -> bool:
    return len(table.headers) > PORTRAIT_MAX_COLS


def _one_table_html(table: Table, *, caption: str | None = None,
                    max_rows: int | None = None, notes: bool = True,
                    refs: dict[str, str] | None = None, rest: str = "") -> str:
    rows = result_rows(table, refs or {})
    shown = rows if max_rows is None else rows[:max_rows]
    numeric = [i > 0 and i not in table.text_cols for i in
               range(len(table.headers))]
    head = "".join(f'<th class="{"n" if numeric[i] else "l"}">{_e(h)}</th>'
                   for i, h in enumerate(table.headers))
    body = []
    for row in shown:
        cells = []
        for i, c in enumerate(row):
            cls = "n" if i < len(numeric) and numeric[i] else "l"
            if c.startswith("&gt;"):
                cls += " censored"
            cells.append(f'<td class="{cls}">{c}</td>')
        body.append("<tr>" + "".join(cells) + "</tr>")
    title = table.title if caption is None else caption
    parts = ['<div class="table-block">',
             f"<h4>{_e(title)}</h4>" if title else "",
             f'<table{" class=dense" if len(table.headers) > 9 else ""}>'
             f'<thead><tr>{head}</tr></thead>'
             f'<tbody>{"".join(body)}</tbody></table>']
    if max_rows is not None and len(rows) > max_rows:
        parts.append(f'<p class="note">The first {max_rows:,} of '
                     f'{len(rows):,} rows.{_e(rest)}</p>')
    if notes:
        parts += [f'<p class="note">{_e(n)}</p>' for n in table.notes]
    parts.append("</div>")
    return "".join(parts)


def _summary_means(results: Sequence[Table]) -> dict[str, tuple[str, Any]]:
    summary = next((t for t in results if t.key == "results.summary"), None)
    if summary is None or "Mean" not in summary.headers:
        return {}
    col = summary.headers.index("Mean")
    return {str(r[0]): (str(r[0]), r[col]) for r in summary.rows
            if len(r) > col}


def _key_figures(content: ReportContent) -> str:
    tables = list(content.results) or ([content.summary] if content.summary else [])
    means = _summary_means(tables)
    story = getattr(content.insight, "story", None) or {}
    cards = [_capacity_card(story)] if story.get("capacity_verdict") else []
    censored = False
    for prefix, title in _KEY_FIGURES:
        hit = next(((lb, v) for k, (lb, v) in means.items()
                    if k.startswith(prefix)), None)
        if hit is None:
            continue
        label, value = hit
        unit = label[len(prefix):].strip(" ()")
        shown = fmt(value, kind_of(label))
        number = to_number(value)
        if kind_of(label) == "prob" and number is not None:
            # the Story and the charts say 98.77 %; the cover said 0.987654
            from raptor.api.advisor.text import fmt_avail
            share = float(number)
            shown = fmt_avail(share) if share >= 0.9999 else f"{100 * share:.6g} %"
        censored = censored or shown.startswith(">")
        under = "mean" + (f", {unit}" if unit else "")
        if title != prefix:
            under += f" ({prefix})"
        if prefix == "MTBDE" and content.outage_rate is not None:
            shown, under = _between_outages(content.outage_rate, label, unit, shown)
        if prefix == "Reliability":
            under += "; " + _reliability_note(content)
        if prefix == "Total cost" and number is not None:
            # "TOTAL COST 131,526.98" beside "$26.3k" bars (C20)
            from raptor.api.insight.axes import with_currency
            shown = with_currency(shown, content.currency or "$")
        cards.append(
            f'<div class="card"><div class="k">{_e(title)}</div>'
            f'<div class="v">{_e(shown)}</div>'
            f'<div class="u">{_e(under)}</div></div>')
    if not cards:
        return ""
    note = ('<p class="note">&gt; means at least this: some runs had no '
            "outage, so the true average is longer than the figure shown.</p>"
            if censored else "")
    return '<div class="cards">' + "".join(cards) + "</div>" + note


def _capacity_card(story: dict[str, Any]) -> str:
    """The first card of a report with a capacity target: the owner's
    measure, ahead of the availability of a system that delivers anything
    at all (#699)."""
    verdict = str(story["capacity_verdict"])
    value = verdict.removeprefix("Capacity delivered ").split(" against ")[0]
    under = verdict.split(" against ", 1)[-1].rstrip(".")
    return (f'<div class="card"><div class="k">Capacity delivered</div>'
            f'<div class="v">{_e(value)}</div>'
            f'<div class="u">against {_e(under)}</div></div>')


def _reliability_note(content: ReportContent) -> str:
    """What the cover's Reliability counts (C2: "Reliability 0 %" beside
    99.8 % availability, with no word that planned maintenance counts):
    the Story's note for it, with the reason, else the qualifier alone."""
    from raptor.api.insight.charts import RELIABILITY_QUALIFIER
    story = getattr(content.insight, "story", None) or {}
    for chip in story.get("numbers") or ():
        if chip.get("field") == "reliability" and chip.get("note"):
            note = str(chip["note"]).rstrip(".")
            return note[:1].lower() + note[1:]
    return RELIABILITY_QUALIFIER


def _between_outages(rate: OutageRate, label: str, unit: str,
                     mtbde: str) -> tuple[str, str]:
    """The cover's time between outages: working time over outages, pooled
    over the runs, with Raptor's MTBDE kept small underneath. With rare
    outages MTBDE is a per-run floor (">8,760" for one-year runs that mostly
    never went down) while the pooled rate is the figure the run found."""
    runs = f"{rate.runs:,} run{'s' if rate.runs != 1 else ''}"
    if not rate.outages:
        return "No outage", f"in {runs} (Raptor's per-run MTBDE {mtbde})"
    if rate.at_start:
        return (f"{rate.outages:,} of {runs}",
                "failed at time 0, and at no other time: there is no time "
                "between outages to quote")
    between = rate.between
    if between is None:
        shown = mtbde
    elif rate.few:
        # two figures: six would claim a precision a handful of outages
        # cannot give
        shown = f"about {float(f'{between:.2g}'):,.0f}" if between >= 100 \
            else f"about {between:.2g}"
    else:
        shown = fmt(between, kind_of(label))
    count = f"{rate.outages:,} outage{'s' if rate.outages != 1 else ''} in {runs}"
    rough = "; too few for a firm figure" if rate.few else ""
    # Raptor's MTBDE averages each run's own figure, and a run with no
    # outage only gives a floor (its length), so it reads ">372.6" beside a
    # pooled 280: say what it is rather than leave two figures to clash.
    # name both estimators: "3,912.2" over "averaged run by run: >980.49"
    # read as one figure contradicting the other
    under = (f"{unit + ', ' if unit else ''}{count}{rough}; up time over "
             f"outages, all runs pooled. Raptor's MTBDE is a different "
             f"estimate, the mean of each run's own figure: {mtbde}")
    return shown, under


def _cover_rows(content: ReportContent) -> list[tuple[str, str]]:
    """The run information, with the file's name but not its folder: a
    report goes to other people, and the folder is this computer's."""
    rows = content.info.rows() if content.info is not None else []
    return [(k, v.replace("\\", "/").rsplit("/", 1)[-1] if k == "File" else v)
            for k, v in rows]


def _cover(content: ReportContent) -> str:
    meta = " · ".join(x for x in (
        f"Revision {content.revision}" if content.revision else "",
        content.date) if x)
    parts = ['<section class="cover">',
             f'<h1 id="top">{_e(content.title)}</h1>',
             '<p class="subtitle">Reliability block diagram report</p>',
             f'<p class="meta">{_e(meta)}</p>' if meta else ""]
    parts += [f'<p class="warning">{_e(w)}</p>' for w in content.warnings]
    if content.info is not None:
        rows = "".join(f"<tr><th>{_e(k)}</th><td>{_e(v)}</td></tr>"
                       for k, v in _cover_rows(content))
        parts.append(f'<table class="info">{rows}</table>')
    parts.append(_key_figures(content))
    parts.append("</section>")
    return "".join(parts)


def _toc(chapters: Sequence[tuple[str, str]]) -> str:
    items = "".join(f'<li><a href="#{cid}">{_e(title)}</a></li>'
                    for cid, title in chapters)
    return (f'<nav class="toc"><h2 class="toc-title">Contents</h2>'
            f"<ul>{items}</ul></nav>")


def _figures(figs: Sequence[Figure]) -> str:
    """One figure per title; a figure cut into strips keeps them together
    under one caption, stacked down the page in reading order."""
    out: list[str] = []
    i = 0
    while i < len(figs):
        f = figs[i]
        if f.of <= 1:
            out.append(f'<figure><figcaption>{_e(f.title)}'
                       f'</figcaption><img src="{_e(f.file)}" '
                       f'alt="{_e(f.title)}">'
                       + (f'<p class="note">{_e(f.caption)}</p>'
                          if f.caption else "") + "</figure>")
            i += 1
            continue
        strips = figs[i:i + f.of]
        i += f.of
        body = "".join(
            f'<div class="strip"><span class="part">{s.part} of {s.of}'
            f'</span><img src="{_e(s.file)}" alt="{_e(s.title)} '
            f'({s.part} of {s.of})"></div>' for s in strips)
        out.append(
            f'<figure class="strips"><figcaption>{_e(f.title)}</figcaption>'
            f'<p class="note">Too wide for one page at a readable size: shown '
            f'in {f.of} strips, read top to bottom. Each strip repeats a '
            f'little of the one before.</p>{body}</figure>')
    return "".join(out)


def _results_html(content: ReportContent, tables: Sequence[Table],
                  refs: dict[str, str], *, top: bool = False) -> str:
    """Result tables grouped as on screen, each group with what it is. With
    *top*, a table that ranks every element shows the first of them."""
    by_section: dict[str, list[Table]] = {}
    for t in tables:
        by_section.setdefault(t.section or "Other", []).append(t)
    about = dict(RESULT_SECTIONS)
    order = [*(n for n in about if n in by_section),
             *(n for n in by_section if n not in about)]
    rest = (" All of them are in the chapter Results for each element."
            if "element_results" in content.sections else
            " The section Results for each element has all of them: this "
            "report was made without it.")
    out = []
    for name in order:
        out.append(f"<h3>{_e(name)}</h3>")
        if name in about:
            out.append(f"<p>{_e(about[name])}</p>")
        group = by_section[name]
        for t in group:
            caption = "" if len(group) == 1 and t.title == name else None
            most = TOP_ROWS if t.key in TOP_ONLY and top else None
            out.append(_table_html(t, caption=caption, refs=refs,
                                   max_rows=most, rest=rest if most else ""))
        if name == "Summary" and content.notes:
            out += [f'<p class="note">{_e(n)}</p>'
                    for n in dict.fromkeys(content.notes)]
    return "".join(out)


def _raw_html(blocks: Sequence[TextBlock]) -> str:
    out = []
    for b in blocks:
        lines = list(b.lines)
        shown = lines[:RAW_LINES]
        out.append(f'<div class="rawblock"><h3>{_e(b.title)}</h3>'
                   f'<pre class="raw">{_e(chr(10).join(shown))}</pre>')
        total = max(b.total_lines, len(lines))
        if total > RAW_LINES:
            more = f"The first {RAW_LINES:,} of {total:,} lines."
            if b.where:
                more += f" {b.where}"
            out.append(f'<p class="note">{_e(more)}</p>')
        out.append("</div>")
    return "".join(out)


def _story_html(insight: Any) -> str:  # noqa: C901, PLR0912
    story = insight.story or {}
    if not story:
        return ""
    from raptor.api.insight.story import verdict_is_headline
    head = story.get("headline") or {}
    out = ['<div class="story">']
    if head:
        out.append(f'<p class="story-headline">{_e(head.get("value_text", ""))} '
                   f'<span class="note">{_e(head.get("label", ""))}</span></p>')
        # one target, one sentence: the capacity verdict below says it all
        said_below = verdict_is_headline(story)
        if head.get("target_text") and not said_below:
            out.append(f'<p><b>{_e(head["target_text"])}</b> '
                       f'{_e(head.get("gap_text", ""))}</p>')
        if story.get("proportion") and not said_below:
            out.append(f'<p>{_e(story["proportion"])}</p>')
    if story.get("capacity_verdict"):
        out.append(f'<p>{_e(story["capacity_verdict"])}</p>')
    drivers = story.get("drivers") or []
    if drivers:
        measure = story.get("drivers_measure") or "downtime"
        out.append(f"<h3>Where the {_e(measure)} comes from</h3><ul>")
        for driver in drivers:
            out.append(f'<li>{_e(driver.get("name", ""))}: '
                       f'{pct(float(driver.get("share") or 0))}</li>')
        out.append("</ul>")
    phases = story.get("phases") or []
    if phases:
        out.append("<h3>By phase</h3><ul>")
        for item in phases:
            if not item.get("entered"):
                detail = "not entered"
            else:
                availability = item.get("availability")
                detail = ("availability n/a" if availability is None else
                          f"availability {pct(float(availability))}")
                detail += f" · {pct(float(item.get('share') or 0))} of downtime"
                if item.get("mission") is False:
                    detail += " (non-mission)"
            out.append(f'<li>{_e(item.get("name", ""))}: {_e(detail)}</li>')
        out.append("</ul>")
    hierarchies = story.get("hierarchies") or []
    if hierarchies:
        out.append("<h3>By hierarchy (share of lost capacity)</h3><ul>"
                   if hierarchies[0].get("measure") == "lost capacity"
                   else "<h3>By hierarchy</h3><ul>")
        for item in hierarchies:
            detail = (f"{int(item.get('members') or 0)} inside, "
                      f"{int(item.get('starters') or 0)} started an outage")
            if item.get("status"):
                detail = str(item["status"])
            out.append(f'<li>{_e(item.get("path") or item.get("name", ""))}: '
                       f'{pct(float(item.get("share") or 0))} · {_e(detail)}</li>')
        out.append("</ul>")
    findings = story.get("findings") or []
    if findings:
        out.append("<h3>What to look at</h3><ul>")
        for finding in findings:
            out.append(f'<li><b>{_e(finding.get("severity", ""))}</b> · '
                       f'{_e(finding.get("message", ""))}</li>')
        out.append("</ul>")
    provenance = story.get("provenance") or {}
    if provenance:
        out.append(f'<p class="note">{int(provenance.get("runs") or 0):,} runs · '
                   f'model {_e(str(provenance.get("model_hash", ""))[:8])} · '
                   f'run {_e(str(provenance.get("run_id", "")))}</p>')
    out.append("</div>")
    return "".join(out)


def _charts_html(insight: Any) -> str:
    from raptor.render.charts_svg import render
    out = []
    for i, spec in enumerate(insight.charts or ()):
        if not spec.series and not spec.annotations and not spec.facets:
            # nothing to plot: one line, not a page holding a title and
            # "nothing to show" (user testing, graphics minor observation)
            out.append(f'<p class="chart-empty"><strong>{_e(spec.title)}</strong>: '
                       f'{_e(spec.caption or "nothing to show for this run.")}</p>')
            continue
        # the SVG draws its own title, subtitle and caption; repeating them
        # around it printed each twice.  Each chart's pattern ids are its own.
        out.append(f'<div class="chart" data-title="{_e(spec.title)}">{render(spec, id_prefix=f"c{i}-")}</div>')
    return "".join(out)


def _measures_html(insight: Any) -> str:
    from raptor.api.insight import measures
    if not insight.measure_ids:
        return ""
    out = ['<h3>How to read this report</h3><dl class="measures">']
    for measure_id in insight.measure_ids:
        measure = measures.get(measure_id)
        out.append(f'<dt>{_e(measure.name)} ({_e(measure.short)})</dt>'
                   f'<dd>{_e(measure.long)}. {_e(measure.answers)} '
                   f'Formula: {_e(measure.formula)}. Clock: {_e(measure.clock)}.'
                   + (f' Beware: {_e(measure.beware)}' if measure.beware else "")
                   + "</dd>")
    out.append("</dl>")
    return "".join(out)


def _checks_html(insight: Any) -> str:
    findings = insight.findings or []
    suppressed = insight.suppressed or []
    if not findings and not suppressed:
        return ""
    out = []
    if findings:
        out.append("<h3>Model checks</h3>"
                   "<table class='checks'><thead><tr><th>Level</th>"
                   "<th>Rule</th><th>Finding</th><th>Why</th></tr></thead><tbody>")
        for finding in findings:
            # Level and Rule never wrap: the auto layout gave "R-QUA-003"
            # one character's width and broke it at the hyphen (finding 9).
            out.append(f'<tr><td class="nw">{_e(finding.get("severity", ""))}</td>'
                       f'<td class="nw">{_e(finding.get("rule", ""))}</td>'
                       f'<td>{_e(finding.get("message", ""))}</td>'
                       f'<td>{_e(finding.get("why", ""))}</td></tr>')
        out.append("</tbody></table>")
    if suppressed:
        out.append("<h3>Findings set aside</h3><ul>")
        for finding in suppressed:
            out.append(f'<li>{_e(finding.get("rule", ""))}: '
                       f'{_e(finding.get("reason", "no reason recorded"))}</li>')
        out.append("</ul>")
    return "".join(out)


def _figures_by_level(figures: Sequence[Figure]) -> dict[int, str]:
    by_level: dict[int, list[Figure]] = {}
    for f in figures:
        if f.level is not None:
            by_level.setdefault(f.level, []).append(f)
    return {k: _figures(v) for k, v in by_level.items()}


def _reproduce_html(content: ReportContent) -> str:
    """What a second run needs, and the figures it should give."""
    info = content.info
    if info is None:
        return ""
    model = (f"Open <b>{_e(content.attachment)}</b>, which is attached to this "
             "report." if content.attachment else
             "Open the model file named on the first page, or build the model "
             "from the chapters Basis of the study and Model inputs.")
    steps = [model,
             f"Set {info.runs:,} runs{', ' + _e(info.termination) + ' each' if info.termination else ''}"
             + (f", with statistics from {_e(info.stats_start)}"
                if info.stats_start else "") + ".",
             f"Random numbers: {_e(info.seed)}." if info.seed else
             "Use the random numbers of the model's settings.",
             f"Run it in {_e(info.software)}. Another version may use the "
             "random numbers in another order: the figures then agree within "
             "their standard error (SEM), not digit for digit."]
    out = ["<ol>", *(f"<li>{x}</li>" for x in steps), "</ol>"]
    if info.result_set:
        out.append(f"<p>These results are {_e(info.result_set)}. The first "
                   "code is made from the model's contents, so a model with "
                   "the same code is the same model.</p>")
    if content.summary is not None:
        out.append(_table_html(content.summary, caption="Figures to expect"))
    return "".join(out)


def _chapters(content: ReportContent
              ) -> list[tuple[str, str, str, bool]]:
    """``[(id, title, html, landscape)]`` for every chosen section that has
    something. A section is landscape as a whole when it holds a figure,
    report text or a table too wide for a portrait page, so the pages of
    one section do not turn back and forth."""
    ch: list[tuple[str, str, str, bool]] = []
    refs = names_to_refs(content.record)
    for section in SECTIONS:
        if section.key not in content.sections:
            continue
        html_text, wide = _chapter(section.key, content, refs)
        if html_text:
            ch.append((section.key, section.title, html_text, wide))
    return ch


def _chapter(key: str, content: ReportContent,
             refs: dict[str, str]) -> tuple[str, bool]:
    """``(html, landscape)`` of one section."""
    insight = content.insight
    if key == "summary" and insight is not None:
        return _story_html(insight) + _measures_html(insight), False
    if key == "charts":
        return ((_charts_html(insight) if insight is not None else "")
                + _figures(content.graphs)), True
    if key == "checks" and insight is not None:
        return _checks_html(insight), False
    if key in ("basis", "inputs", "model"):
        return _model_chapter(key, content)
    if key == "reproduce":
        return _reproduce_html(content), False
    if key == "event_log" and content.event_log is not None:
        return _table_html(content.event_log, caption="",
                           max_rows=EVENT_LOG_ROWS, refs=refs), \
            is_wide(content.event_log)
    if key == "raw" and content.raw:
        return _raw_html(content.raw), True
    if key in ("results", "element_results", "per_run"):
        return _tables_chapter(key, content, refs)
    return "", False


def _tables_chapter(key: str, content: ReportContent,
                    refs: dict[str, str]) -> tuple[str, bool]:
    tables = in_sections(content.results, [key])
    if key == "per_run":
        text = "".join(_table_html(t) for t in tables)
    else:
        if key == "element_results":    # the whole of what Results cuts
            tables = [*(t for t in content.results if t.key in TOP_ONLY
                        and len(t.rows) > TOP_ROWS), *tables]
        text = _results_html(content, tables, refs, top=key == "results")
    if key == "element_results" and content.weak_link_note and not any(
            t.section == "Weak link" for t in tables):
        text += f"<p>{_e(content.weak_link_note)}</p>"
    return text, any(is_wide(t) for t in tables)


def _model_chapter(key: str, content: ReportContent) -> tuple[str, bool]:
    record = content.record
    if record is None:
        return "", False
    tables = {t.key: t for t in model_tables(record, content.results)}
    if key == "basis":
        return report_model_html.basis(
            record, tables, _model_table_html,
            has_inputs="inputs" in content.sections), False
    if key == "inputs":
        return report_model_html.inputs(record, tables,
                                        _model_table_html), True
    return report_model_html.levels(
        record, tables, _figures_by_level(content.diagrams),
        _model_table_html), True


# --------------------------------------------------------------------------
# the document
# --------------------------------------------------------------------------

_CSS = """
@page {
  size: %(paper)s %(orientation)s;
  margin: 20mm 16mm 18mm 16mm;
  @top-left { content: string(doctitle); }
  @top-right { content: string(chapter); }
  @bottom-left { content: "RAPTOR Studio"; }
  @bottom-right { content: "Page " counter(page) " of " counter(pages); }
}
@page :first { @top-left { content: none; } @top-right { content: none; } }
@page wide { size: %(paper)s landscape; }
@page :left, :right { }
@page {
  @top-left { font-size: 7.5pt; color: #6f7c8a; }
  @top-right { font-size: 7.5pt; color: #6f7c8a; }
  @bottom-left { font-size: 7.5pt; color: #6f7c8a; }
  @bottom-right { font-size: 7.5pt; color: #6f7c8a; }
}

html { font-family: "Segoe UI", "Noto Sans", "DejaVu Sans", Arial, sans-serif;
       font-size: 9.5pt; color: #23282c; line-height: 1.35; }
h1 { string-set: doctitle content(); font-size: 26pt; color: #475569;
     margin: 0 0 2mm 0; font-weight: 600; }
h2 { string-set: chapter content(); break-before: page; font-size: 16pt;
     color: #475569; border-bottom: 2px solid #fb923c; padding-bottom: 1.5mm;
     margin: 0 0 4mm 0; font-weight: 600; }
h2.toc-title { string-set: none; break-before: auto; }
h3 { font-size: 12pt; color: #475569; margin: 6mm 0 1mm 0;
     break-after: avoid; }
h3 + p { margin: 0 0 2mm 0; color: #535e68; }
h4 { font-size: 9.5pt; color: #394046; margin: 4mm 0 1.5mm 0;
     break-after: avoid; }
p { margin: 1mm 0; }
.story-headline { font-size: 20pt; font-weight: 600; color: #23282c; }
.chart { margin: 4mm 0 6mm 0; break-inside: avoid; }
.chart svg { width: 100%%; height: auto; }
.chart-empty { margin: 2mm 0; color: #535e68; }
dl.measures dt { font-weight: 600; margin-top: 2mm; }
dl.measures dd { margin: 0 0 1mm 4mm; }
table.checks { width: 100%%; border-collapse: collapse; font-size: 8pt; }
table.checks th, table.checks td { border-bottom: 1px solid #e5e7eb;
  padding: 1mm; vertical-align: top; text-align: left; }
table.checks td.nw { white-space: nowrap; }
/* The PDF's bookmarks: sections, then levels (as deep as they are nested),
   charts and groups of tables, then single tables. */
h1 { bookmark-level: none; }
h2 { bookmark-level: 1; bookmark-state: closed; }
h3 { bookmark-level: 2; bookmark-state: closed; }
h4 { bookmark-level: 3; }
.chart { bookmark-level: 2; bookmark-label: attr(data-title); }
figcaption { bookmark-level: 2; }
.level figcaption { bookmark-level: none; display: none; }
h3.depth1 { bookmark-level: 3; } h3.depth2 { bookmark-level: 4; }
h3.depth3 { bookmark-level: 5; } h3.depth4 { bookmark-level: 6; }
.level h4, .set h4 { bookmark-level: none; }
a { color: #1d4f91; text-decoration: none; }
.level { margin-bottom: 6mm; }
.level .path { break-after: avoid; color: #6f7c8a; font-size: 8pt; margin: 0 0 2mm 0; }
.level figure { break-after: avoid; margin-bottom: 2mm; }
.level figure + figure { break-before: auto; }
table.model-links, table.model-elements { font-size: 7pt; }
.model-links td, .model-elements td { padding: 0.5mm 2mm; }
table.dense { font-size: 6.5pt; } .dense th, .dense td { padding: 0.8mm 1.2mm; }
th.n { white-space: normal; }
.model-rates th:nth-child(4) { width: 45%%; }
.two { columns: 2; column-gap: 8mm; }
.sets { columns: 2; column-gap: 8mm; }
.set { break-inside: avoid; margin-bottom: 4mm; }
.set h4 { margin: 0; } .members { font-size: 7.5pt; color: #6f7c8a; }
table.pairs { width: 100%%; }
table.pairs th { background: none; text-align: left; font-weight: 400;
  color: #535e68; border-bottom: 1px solid #edeef0; padding: 0.6mm 2mm 0.6mm 0;
  width: 46%%; vertical-align: top; }
table.pairs td { padding: 0.6mm 0; }
.source { font-size: 7pt; color: #6f7c8a; }
table.notes td.text { white-space: pre-wrap; }
table.notes td:first-child { width: 32%%; vertical-align: top; }
.note { font-size: 8pt; color: #6f7c8a; margin: 1mm 0 2mm 0; }

.cover { padding-top: 30mm; }
.warning { border: 1pt solid #b3261e; color: #b3261e; font-weight: 600;
  padding: 2mm 3mm; margin: 0 0 6mm 0; }
.subtitle { font-size: 13pt; color: #535e68; margin: 0 0 6mm 0; }
.meta { color: #6f7c8a; margin-bottom: 10mm; }
table.info { border-collapse: collapse; margin: 0 0 10mm 0; width: auto; }
table.info th { text-align: left; font-weight: 600; color: #535e68;
                padding: 1mm 8mm 1mm 0; vertical-align: top;
                background: none; border: none; }
table.info td { padding: 1mm 0; border-bottom: 1px solid #edeef0; }
table.info tr:nth-child(even) td { background: none; }
.cards { display: flex; flex-wrap: wrap; gap: 4mm; }
/* The application's light-theme metric card: canvas fill and border
   (design_tokens "canvas" #EDF2F7, "border" #D7E0E8). */
.card { border: 1px solid #d7e0e8; border-radius: 2mm;
        padding: 3mm 4mm; width: 46mm; background: #edf2f7;
        -webkit-print-color-adjust: exact; print-color-adjust: exact; }
.card .k { font-size: 8pt; color: #6f7c8a; text-transform: uppercase;
           letter-spacing: 0.04em; }
.card .v { font-size: 16pt; font-weight: 600; color: #23282c;
           font-variant-numeric: tabular-nums; }
.card .u { font-size: 7.5pt; color: #6f7c8a; }

nav.toc { break-before: page; }
nav.toc ul { list-style: none; padding: 0; margin: 4mm 0; }
nav.toc li { margin: 2mm 0; font-size: 11pt; }
nav.toc a { color: #23282c; text-decoration: none; }
nav.toc a::after { content: leader(".") target-counter(attr(href), page); }

.table-block { break-inside: auto; margin-bottom: 3mm; }
section.landscape { page: wide; }
table { border-collapse: collapse; font-size: 8pt; margin: 0;
        font-variant-numeric: tabular-nums; }
thead { display: table-header-group; }
th { background: #edeef0; color: #394046; font-weight: 600;
     border-bottom: 1px solid #95a0ad; padding: 1.2mm 2.5mm;
     vertical-align: bottom; }
td { padding: 0.9mm 2.5mm; border-bottom: 1px solid #edeef0; }
tr { break-inside: avoid; }
tbody tr:nth-child(even) td { background: #fbfbfb; }
td.n { text-align: right; white-space: nowrap; }
th.n { text-align: right; }
.l { text-align: left; }
td.censored { color: #b45309; }

figure { margin: 0 0 6mm 0; break-inside: avoid; }
figure + figure { break-before: page; }
figure.strips { break-inside: auto; }
figure.strips .strip { position: relative; break-inside: avoid;
                       margin-bottom: 3mm; }
figure.strips img { max-height: 80mm; }
.strip .part { position: absolute; right: 1mm; top: 0; font-size: 7pt;
               color: #64748b; background: #ffffff; padding: 0 1mm;
               z-index: 2; }
figcaption { font-size: 11pt; font-weight: 600; color: #475569;
             margin-bottom: 2mm; }
figure img { max-width: 100%%; max-height: 150mm; object-fit: contain;
             border: 1px solid #edeef0; }
.level figure img { max-height: 105mm; }

.rawblock + .rawblock { break-before: page; }
pre.raw { font-family: "DejaVu Sans Mono", "Cascadia Mono", Consolas,
          monospace; font-size: 6.5pt; line-height: 1.25;
          white-space: pre; overflow: hidden; background: #fbfbfb;
          border: 1px solid #edeef0; padding: 2mm; margin: 0; }

.colophon { margin-top: 10mm; padding-top: 2mm; border-top: 1px solid
            #e0e2e6; font-size: 7.5pt; color: #6f7c8a; }
"""


def _copyright_notice() -> str:
    """The colophon, with the year read when the report is built.

    That is the moment the report is printed or exported -- not when the
    application started, nor when the model was created -- so a printout
    made in a later year carries that later year."""
    year = datetime.now().year
    return (f"Made with RAPTOR Studio. Copyright © {year} OpenPowerShift.")


def build_html(content: ReportContent) -> str:
    """The whole report as one HTML document."""
    orientation = ("landscape" if content.orientation == "landscape"
                   else "portrait")
    paper = content.paper if content.paper in PAPERS else "A4"
    chapters = _chapters(content)
    body = [_cover(content)]
    if len(chapters) > 1:
        body.append(_toc([(cid, title) for cid, title, _, _ in chapters]))
    for cid, title, inner, landscape in chapters:
        cls = ' class="landscape"' if landscape else ""
        body.append(f'<section{cls}><h2 id="{cid}">{_e(title)}</h2>{inner}'
                    f"</section>")
    body.append(f'<p class="colophon">{_copyright_notice()}</p>')
    return resolve("<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            f"<title>{_e(content.title)}</title>"
            + (f'<link rel="attachment" href="{_e(content.attachment)}" '
               f'title="{_e(content.attachment)}: the model of this report">'
               if content.attachment else "") +
            f"<style>{_CSS % {'orientation': orientation, 'paper': paper}}</style>"
            "</head><body>" + "".join(body) + "</body></html>")


class NoSuchPages(ValueError):
    """The page range asked for holds no page of the report."""


def write_pdf(document: str, path: str | Path, base_dir: str | Path,
              pages: Sequence[tuple[int, int]] | None = None) -> None:
    """Render *document* to a PDF at *path*; images resolve against
    *base_dir*. *pages* keeps only those ranges of pages (first and last,
    counted from 1)."""
    import logging

    import weasyprint
    # Our own CSS carries rules for browsers printing the HTML report
    # (print-color-adjust) that WeasyPrint does not know; its warnings about
    # them only reached a command-line user's terminal as noise.
    css_log = logging.getLogger("weasyprint")
    level = css_log.level
    css_log.setLevel(logging.ERROR)
    try:
        report = weasyprint.HTML(
            string=document, base_url=str(base_dir)).render()
        if pages:
            chosen = [report.pages[i]
                      for i in chosen_pages(pages, len(report.pages))]
            report = report.copy(chosen)
        report.write_pdf(str(path))
    finally:
        css_log.setLevel(level)


def chosen_pages(pages: Sequence[tuple[int, int]] | None,
                 count: int) -> list[int]:
    """The page indexes (from 0) of a report of *count* pages that the
    ranges name, in order; every page when there is no range."""
    if not pages:
        return list(range(count))
    wanted = [i for i in range(count)
              if any(first <= i + 1 <= last for first, last in pages)]
    if not wanted:
        raise NoSuchPages(
            f"the report has {count} pages, and none is in the page range")
    return wanted


def pdf_context() -> Any:
    """How to start `write_pdf_process`: as the engine starts its workers,
    which is safe with a window's threads running."""
    import multiprocessing

    from raptor.core.engine.runner import MP_CONTEXT
    return multiprocessing.get_context(MP_CONTEXT)


def write_pdf_process(source: str, path: str, base_dir: str,
                      pages: Sequence[tuple[int, int]] | None,
                      result: Any) -> None:
    """`write_pdf` of the HTML file *source*, as the body of a process of
    its own. Sends what went wrong over the pipe *result*, or an empty text."""
    try:
        write_pdf(Path(source).read_text(encoding="utf-8"), path, base_dir,
                  pages)
        result.send("")
    except Exception as exc:  # noqa: BLE001 - reported by the caller
        result.send(str(exc) or type(exc).__name__)
    finally:
        result.close()
