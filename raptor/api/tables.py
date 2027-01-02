"""The model's tables and a run's result tables, as plain data.

This is the one place that decides WHAT a "table" is, for both the GUI's
Export Tables dialog and the MCP server's ``list_tables`` / ``get_table`` /
``export_tables`` tools, so the two can never disagree about a table's
columns or contents. Nothing here imports Qt.

Two groups, as in Raptor 7's Save.TXT picker:

* **Inputs** -- the model's own data, one table per kind of element (blocks,
  nodes, events, hierarchies, links) and per pool/trigger/phase list, plus
  the system settings. Taken straight from the model's rows, so nothing the
  file holds is left out; blocks also get a short, readable summary table
  because the file has ~90 block columns.
* **Results** -- what a run produced: every section of its Final Results
  report, the per-run figures, capacity samples, and (optional, since they
  are long) the event log, the End-of-Run report and the interim cost
  report.

Cells hold what the model file holds (text such as ``"12.500000"``) or, for
computed tables, numbers. Writers decide presentation: the spreadsheet turns
numeric-looking cells into real numbers, TXT/CSV keep the text as written.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from itertools import islice
from typing import Any

from raptor.core.engine.report_rows import ElementLine, element_of

INPUTS = "Inputs"
RESULTS = "Results"

Cell = Any          # str | int | float | None


class UnknownTable(KeyError):
    """A table key that does not exist for this model/run."""

    def __str__(self) -> str:            # KeyError would quote the message
        return str(self.args[0]) if self.args else "unknown table"


@dataclass
class Table:
    key: str                       # stable id: "inputs.blocks", "results.summary"
    title: str                     # what a person sees: "Blocks", "Summary"
    group: str                     # INPUTS | RESULTS
    headers: list[str]
    rows: Sequence[list[Cell]]
    notes: list[str] = field(default_factory=list)
    #: Column indexes that must stay text even when a cell looks numeric
    #: (names, comments): a block called "12" is not the number 12.
    text_cols: set[int] = field(default_factory=set)
    #: The section a result table belongs to ("Summary", "Cost", "Weak
    #: link"), for grouping on screen and in a report. Empty for inputs.
    section: str = ""

    def to_dict(self, limit: int | None = None,
                offset: int = 0) -> dict[str, Any]:
        rows = self.rows[offset:] if limit is None else \
            self.rows[offset:offset + limit]
        return {"key": self.key, "title": self.title, "group": self.group,
                "headers": self.headers, "rows": rows,
                "total_rows": len(self.rows), "notes": self.notes}


class LineRows(Sequence):
    """The rows of a text report that stays in its file: one `[line]` each,
    read as they are asked for. An interim cost report can hold 16 million
    lines; as a list of lists that took 4 GB, only to offer it for export."""

    def __init__(self, lines: Any) -> None:
        self._lines = lines

    @property
    def path(self) -> str:
        """The report's own file."""
        return str(self._lines.path)

    def __len__(self) -> int:
        return len(self._lines)

    def __iter__(self) -> Iterator[list[Cell]]:
        return ([line] for line in self._lines)

    def __getitem__(self, at: Any) -> Any:
        if isinstance(at, slice):
            start, stop, step = at.indices(len(self))
            if step < 0:
                return list(self)[at]
            return list(islice(iter(self), start, stop, step))
        index = at + len(self) if at < 0 else at
        for row in islice(iter(self), max(index, 0), None):
            if index >= 0:
                return row
        raise IndexError(at)


@dataclass
class TableInfo:
    """A catalogue entry: what can be exported, and whether it can be now."""
    key: str
    title: str
    group: str
    rows: int = 0
    available: bool = True
    #: Why it cannot be exported yet ("run a simulation first").
    reason: str = ""
    #: Ticked by default in the picker (long tables are not).
    default: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "title": self.title, "group": self.group,
                "rows": self.rows, "available": self.available,
                "reason": self.reason, "default": self.default}


@dataclass
class ResultsBundle:
    """Everything a run produced that the result tables are built from.

    Plain lists, so the GUI (which holds the run in memory) and the MCP
    server (which holds it on disk) can both fill one in."""
    model_name: str = ""
    num_runs: int = 0
    units: str = ""
    final_lines: Sequence[str] = ()
    end_of_run_lines: Sequence[str] = ()
    #: One dict per run: the figures of `raptor.api.run._rd_to_dict`.
    per_run: Sequence[dict] = ()
    capacity_lines: Sequence[str] = ()
    #: A list, or the report's file as `ResultStream`/`ArchivedLines`: it can
    #: hold millions of lines, so it is read as it is written out.
    cost_lines: Any = ()
    #: The same report as running totals, one dict per run, closed at the
    #: run's end (`raptor.api.insight.cost_series`): for the yearly costs.
    cost_runs: Sequence[dict[str, Any]] = ()
    #: The model's costs a year whatever fails, by name (`api.fixed_costs`).
    fixed_costs: dict[str, float] = field(default_factory=dict)
    #: When the run's statistics start: the first counted year starts there.
    start_stats: float = 0.0
    #: One list of event lines per run.
    event_logs: Sequence[Sequence[str]] = ()
    #: `attribution.json`, when the run was made with downtime attribution.
    attribution: dict[str, Any] | None = None
    #: `raptor.api.insight.periods.period_summary(..., rows=True)`: the
    #: period-by-period (yearly) results, when the run covers whole periods.
    periods: dict[str, Any] | None = None


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

_SECTION_RE = re.compile(r"^\*{3}(.+?)\*{3}\s*$")
#: A Final Results cell: an optional `>` censoring marker, an optional
#: minus, digits with `,` thousands separators and/or a `.` decimal point
#: (including scientific notation such as `1.5e-05`), an optional `%`, or
#: `N/A` for a figure the report declined to compute. Note the exponent
#: group -- a value the report writes in exponential form is still a
#: value, and a parser that drops it silently loses a whole table row.
_VALUE_RE = re.compile(r"^>?-?[\d,.]+([eE][+-]?\d+)?%?$|^N/A$")
_STAT_HEADERS = {"minimum", "mean"}
_NAMEISH = re.compile(r"name|comment|text", re.IGNORECASE)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "table"


def _is_header(tokens: list[str]) -> bool:
    """A column-header line is >= 2 tokens, NONE of them numeric. Data rows
    always carry numbers or N/A, so this cleanly separates the two."""
    if len(tokens) < 2:
        return False
    # `%Green` (Weak Link's State_Data) is a column name too.
    return all(t.replace(".", "").replace("_", "").lstrip("%").isalpha()
               for t in tokens)


#: A single-token line naming a PART of a section rather than a table:
#: Weak Link's NODE_ANALYSIS / BLOCK_ANALYSIS / EVENT_ANALYSIS /
#: HIERARCHY_ANALYSIS. Each part repeats the same table names
#: (Availability_Data, ...), so the part has to go into the table's name.
_PART_RE = re.compile(r"^[A-Z]+_ANALYSIS$")


def _row_values(tokens: list[str], columns: list[str] | None
                ) -> tuple[str, list[str]] | None:
    """One data row's (label, values), or None if the line is not one.

    Two real shapes, told apart by the token count alone: stats tables
    (the header holds only the stat columns, so the row is label +
    len(header) values) and named-row tables (the header's first token IS
    the label column, so the row is exactly len(header) tokens).
    `columns is None` is a label-only group (Cost_Summary, Grand_Total):
    label plus a single value, with no header of its own.
    """
    if columns is None:
        return (tokens[0], tokens[1:]) if len(tokens) >= 2 else None
    if len(tokens) == len(columns) - 1 and all(
            _VALUE_RE.match(v) for v in tokens):
        # A row with no label under a header that names its own label
        # column: Capacity's `FlowLoss MinLostFlow AveLostFlow MaxLostFlow`
        # over `50.00 91.39 889.38`.
        return "", tokens
    if len(tokens) not in (len(columns), len(columns) + 1):
        return None
    label, values = tokens[0], tokens[1:]
    if not all(_VALUE_RE.match(v) or v.isalpha() for v in values):
        return None
    return label, values


def _emit_section(sections: list, title: str | None,
                  groups: list[tuple[str, list[str] | None,
                                    list[tuple[str, list[str]]]]]) -> None:
    """Emit one `***SECTION***` block as one table per group.

    A group is normalised to its own data width, so no row is shorter than
    its neighbours. `_row_values` already refuses any row WIDER than its
    header -- that is the guard against a value column with no header
    above it, which is what produced the unlabelled F..J tail on the Cost
    sheet. A section with more than one group (COST has seven plus a
    summary tail) titles each table `<SECTION> - <label>`, since they can
    no longer share one header row."""
    if title is None or not groups:
        return
    multi = len(groups) > 1
    for label, columns, rows in groups:
        if not rows:
            continue
        if (columns is not None and label == columns[0] and len(rows) == 1
                and len(rows[0][1]) == len(columns)):
            # A header with no name line above it and no label column of
            # its own (Capacity's system row): name the table by its row.
            label = rows[0][0]
        width = max(len(v) for _, v in rows)
        cols = list(columns) if columns is not None else ["Item", "Value"]
        cols += [""] * max(0, width - len(cols))
        sections.append((f"{title} - {label}" if multi else title, cols,
                         [(lb, v + [""] * (width - len(v)))
                          for lb, v in rows]))


#: The report's note that the statistics were reset part-way. Its six words
#: are as many as a stats row has columns, so the Summary table showed a
#: measure called "Stats" with the values "started", "at", "time", 87,600.
_STATS_NOTE = re.compile(r"^Stats started (at time|after) ")


def stats_note(lines: Iterable[str]) -> str:
    """The report's "Stats started at time 87600.0" line, or ""."""
    return next((line.strip() for line in lines
                 if _STATS_NOTE.match(line.strip())), "")


def _is_rule(tokens: list[str]) -> bool:
    """A rule line ("________________________________"). The engine
    separates the Cost sub-tables with them, and one took the next
    sub-table's name with it, so the sheet grew a table literally called
    "Cost - ______________..."."""
    return ((len(tokens) == 1 and set(tokens[0]) <= set("_-=~ "))
            # a sentence, not a row: `stats_note` reads it
            or _STATS_NOTE.match(" ".join(tokens)) is not None)


def _name_line(token: str, part: str | None
               ) -> tuple[str | None, str | None]:
    """``(part, pending)`` after a one-token line: a new part
    (NODE_ANALYSIS) or the name of the next table (Operating)."""
    if _PART_RE.match(token):
        return token, None
    return part, token


def _carry_element(parsed: tuple[str, list[str]], raw: str
                   ) -> tuple[str, list[str]]:
    """The row with its element (`report_rows`) on its label, if the
    report line carried one."""
    element = element_of(raw)
    if element is None:
        return parsed
    return ElementLine(parsed[0], *element), parsed[1]


def parse_final_sections(lines: Iterable[str]
                         ) -> list[tuple[str, list[str],
                                         list[tuple[str, list[str]]]]]:
    """``[(section title, [columns], [(label, [values])])]`` for the
    ``***SECTION***``-delimited tables of a Final Results report.

    **The one place this parse happens.** The Results dock's Final Results
    tab (`gui.ui.results.ResultsDock._parse_final_sections`) and this
    module's own result tables both call this function, so the GUI's table
    view and the API/MCP one cannot disagree about which rows a report
    holds. A second copy of this loop in the GUI is a bug, not a variant.

    **One `***SECTION***` is not necessarily one table.** `***COST***`
    is seven tables plus a summary tail (Operating, Sparing,
    Life_cycle_cost, Event, Hierarchy, SparePools, Resources, then
    Cost_Summary/Grand_Total), each preceded by a single-token label line.
    Treating the whole block as one table kept *accumulating* rows while
    `columns` was reassigned on every header, so the sheet ended up with
    one header row sitting over rows from every one of those tables --
    which is where "the Cost table has columns F to J unlabelled but with
    values in them" came from. Each label line starts a new group here,
    and a section holding more than one group is emitted as one table per
    group, titled ``"<SECTION> - <label>"``.

    Rows are whitespace-split with the **first** token as the label and
    every remaining token as one of that row's values. The two table
    shapes are told apart by the token count alone:

    * a stats table's header holds only the stat columns
      (``Minimum Mean Maximum St.Dev SEM``), so a row is
      label + len(columns) values -- ``Availability 0.74 0.75 ...``;
    * a named-row table has the label column IN its header
      (``blockName SpareSource MinUsed ...``), so a row is exactly
      len(columns) tokens -- ``unnamed Custom 3 3.00 3 0.00``.

    A ``>`` prefix is the report's own censoring marker (``MTBDE``/``MDT``
    rows whose runs do not all contain a downing event carry it, e.g.
    ``MTBDE(8-runs)  4.94  >21.23  >46.54  N/A  N/A``) and is kept, so
    those rows reach the table.

    A label-only group (Cost_Summary, Grand_Total) has no header of its
    own -- it is label plus one value -- so it is given the two columns
    ``Item``/``Value``. Those rows used to be dropped entirely, taking the
    Cost Grand Total with them.
    """
    sections: list[tuple[str, list[str], list[tuple[str, list[str]]]]] = []
    title: str | None = None
    #: [(label, [columns] or None, [(label, [values])])] for the section
    #: being read.
    groups: list[tuple[str, list[str] | None,
                      list[tuple[str, list[str]]]]] = []
    #: A bare label line seen since the last group ("Operating",
    #: "Cost_Summary"): it NAMES the next group rather than being one.
    pending: str | None = None
    part: str | None = None

    for raw in lines:
        line = raw.rstrip()
        m = _SECTION_RE.match(line.strip())
        if m:
            _emit_section(sections, title, groups)
            title, groups, pending, part = m.group(1).strip(), [], None, None
            continue
        tokens = line.split()
        if title is None or not tokens or _is_rule(tokens):
            continue
        if _is_header(tokens):
            # A header always begins a group: everything accumulated so
            # far belongs to the previous header, not this one.
            name = pending or tokens[0]
            groups.append((f"{part} {name}" if part else name, tokens, []))
            pending = None
            continue
        if len(tokens) == 1:
            part, pending = _name_line(tokens[0], part)
            continue
        parsed = _row_values(tokens, groups[-1][1]) if groups else None
        if parsed is None and not groups and pending is None \
                and len(tokens) == 2:
            # Label/value lines before any header (Capacity's
            # `FlowGenerated 900`, `UnitsProduced 2425841.69`).
            pending = "Totals"
        if parsed is None:
            if pending is None:
                continue
            # A labelled group that does not continue the current
            # header's shape. Cost_Summary/Grand_Total (label + one
            # value) arrive after the last real table, whose wider header
            # they would never match -- which is how the Cost Grand Total
            # ended up dropped entirely.
            groups.append((pending, None, []))
            pending = None
            parsed = _row_values(tokens, None)
            if parsed is None:
                continue
        groups[-1][2].append(_carry_element(parsed, raw))
    _emit_section(sections, title, groups)
    return sections


_SPARING_HEADERS = {
    "blockName": "Component", "SpareSource": "Spare Source",
    "MinUsed": "Min Used", "AveUsed": "Avg Used", "MaxUsed": "Max Used",
    "StDev": "Standard Deviation",
}


def _clean_number(text: str) -> str:
    """'1,234.5' -> '1234.5' so a spreadsheet can read it as a number."""
    return text.replace(",", "") if re.match(r"^-?[\d,]+(\.\d+)?$", text) \
        else text


# --------------------------------------------------------------------------
# inputs
# --------------------------------------------------------------------------

#: (section, key, title, id column or None, name column or None)
_INPUT_SECTIONS: tuple[tuple[str, str, str, str | None, str | None], ...] = (
    ("BLOCK_DATA", "blocks_all", "Blocks (file columns)", "ID", "blockName"),
    ("NODE_DATA", "nodes", "Nodes (file columns)", "ID", "Name"),
    ("EVENT_DATA", "events", "Events (file columns)", "ID", "eventName"),
    ("HIERARCHY_DATA", "hierarchies", "Hierarchies (file columns)", "ID", "hierarchyName"),
    ("SPARE_POOL_DATA", "spare_pools", "Spare Pools (file columns)", None, "PoolName"),
    ("RESOURCE_DATA", "resources", "Resources (file columns)", None, "PoolName"),
    ("TRIGGERS", "triggers", "Triggers (file columns)", None, "TriggerName"),
    ("PHASES", "phases", "Phases (file columns)", None, "PhaseName"),
    ("COMMENTS", "comments", "Comments (file columns)", None, "Name"),
)


def _real_rows(rbd: Any, section: str, id_col: str | None) -> list[dict]:
    sec = rbd.sections.get(section)
    if sec is None:
        return []
    rows = []
    for r in sec.rows:
        if id_col is not None and str(r.get(id_col, "")).strip() in (
                "0", "0.0", "0.000000"):
            continue          # the ID=0 defaults template, not an element
        rows.append(r)
    return rows


#: Parameter names as a reader expects them (`PARAM_INFO` uses identifiers).
_PARAM_WORDS = {"stdev": "standard deviation", "k": "k (shape)",
                "degrees_of_freedom": "degrees of freedom",
                "shape1": "shape 1", "shape2": "shape 2",
                "probability": "probability of success"}
#: Columns of a section that hold a distribution code.
_DIST_COLS = {"BLOCK_DATA": ("FDist", "RDist", "Pre-LDTDist", "Post-LDTDist",
                             "Dist"),
              "EVENT_DATA": ("Distro",), "TRIGGERS": ("Dist",),
              "PHASES": ("Dist",)}


def _dist_codes(rows: Iterable[dict], cols: Iterable[str]) -> list[int]:
    codes: set[int] = set()
    for r in rows:
        for c in cols:
            try:
                codes.add(int(float(r.get(c, ""))))
            except (TypeError, ValueError):
                pass
    return sorted(codes)


def param_notes(codes: Iterable[int], *, with_codes: bool = False
                ) -> list[str]:
    """Notes naming each used distribution's parameters, in slot order:
    "Weibull: 1 shape, 2 scale, 3 location". `with_codes` adds the file's
    code ("15 = Weibull") for tables that show codes, not names."""
    from raptor.api.distributions import PARAM_INFO, dist_name
    lines = []
    for code in sorted(set(codes), key=dist_name):
        names = PARAM_INFO.get(code, {}).get("params", [])
        if not names:
            continue
        if names[-1] == "...":
            what = "the values it draws from"
        else:
            what = ", ".join(f"{i} {_PARAM_WORDS.get(n, n.replace('_', ' '))}"
                             for i, n in enumerate(names, 1))
        label = f"{code} = {dist_name(code)}" if with_codes \
            else dist_name(code)
        lines.append(f"{label}: {what}.")
    if not lines:
        return []
    head = ("Distribution codes, and what parameters 1, 2 and 3 are for "
            "each:" if with_codes else
            "What the distribution parameters are, in order:")
    return [head, *lines]



def _raw_table(rbd: Any, section: str, key: str, title: str,
               id_col: str | None) -> Table | None:
    rows = _real_rows(rbd, section, id_col)
    if not rows:
        return None
    cols = list(rbd.sections[section].columns)
    dist_cols = [c for c in _DIST_COLS.get(section, ()) if c in cols]
    return Table(
        key=f"inputs.{key}", title=title, group=INPUTS, headers=cols,
        rows=[[r.get(c, "") for c in cols] for r in rows],
        notes=param_notes(_dist_codes(rows, dist_cols), with_codes=True),
        text_cols={i for i, c in enumerate(cols) if _NAMEISH.search(c)})


def _names(rbd: Any) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for kind, section, name_col in (("Block", "BLOCK_DATA", "blockName"),
                                    ("Node", "NODE_DATA", "Name"),
                                    ("Event", "EVENT_DATA", "eventName"),
                                    ("Hier", "HIERARCHY_DATA",
                                     "hierarchyName")):
        sec = rbd.sections.get(section)
        out[kind] = {str(r.get("ID", "")).strip(): r.get(name_col, "")
                     for r in (sec.rows if sec else [])}
    return out


def _links_table(rbd: Any) -> Table | None:
    rows = _real_rows(rbd, "LINK_DATA", "ID")
    if not rows:
        return None
    names = _names(rbd)

    def who(kind: str, ident: str) -> str:
        kind = kind.replace("RBD", "", 1)
        return names.get(kind, {}).get(str(ident).strip(), "")

    headers = ["ID", "From", "From Type", "From ID", "To", "To Type",
               "To ID", "Level"]
    body = [[r.get("ID", ""),
             who(r.get("FromType", ""), r.get("FromID", "")),
             r.get("FromType", ""), r.get("FromID", ""),
             who(r.get("ToType", ""), r.get("ToID", "")),
             r.get("ToType", ""), r.get("ToID", ""), r.get("pID", "")]
            for r in rows]
    return Table("inputs.links", "Links (file columns)", INPUTS, headers, body,
                 text_cols={1, 4})


def _blocks_summary(rbd: Any) -> Table | None:
    rows = _real_rows(rbd, "BLOCK_DATA", "ID")
    if not rows:
        return None
    from raptor.api.distributions import dist_name

    def dist(code: Any) -> str:
        try:
            return dist_name(int(float(code)))
        except (TypeError, ValueError):
            return str(code)

    def params(r: dict, prefix: str) -> str:
        # Only as many as the distribution takes (`#FParam`/`#RParam`): a
        # Fixed repair is "8", not "8, 0, 0".
        try:
            count = int(float(r.get(f"#{prefix}", 3)))
        except (TypeError, ValueError):
            count = 3
        vals = []
        for i in range(1, max(0, min(count, 3)) + 1):
            v = str(r.get(f"{prefix}{i}", "")).strip()
            if v:
                try:
                    vals.append(f"{float(v):g}")
                except ValueError:
                    vals.append(v)
        return ", ".join(vals)

    headers = ["ID", "Name", "Parent", "Failure Distribution",
               "Failure Parameters", "Repair Distribution",
               "Repair Parameters", "Sparing", "Spare Pool", "PM",
               "PM Frequency", "Dependency"]
    body = []
    for r in rows:
        dep_num = str(r.get("DepNum", "")).strip()
        dep = ("" if dep_num in ("", "-2", "-1", "0") else
               f"{r.get('DepType', '')} {dep_num}".strip())
        pool = r.get("SparePoolName", "")
        body.append([
            r.get("ID", ""), r.get("blockName", ""), r.get("ParentId", ""),
            dist(r.get("FDist")), params(r, "FParam"),
            dist(r.get("RDist")), params(r, "RParam"),
            r.get("SpType", ""), "" if pool == "unnamed" else pool,
            "Yes" if str(r.get("usesPM", "0")).strip() not in (
                "0", "") else "No",
            r.get("PMFreq", ""), dep])
    return Table("inputs.blocks", "Blocks", INPUTS, headers, body,
                 notes=["A readable summary; 'Blocks (file columns)' has "
                        "every column of the model file.",
                        *param_notes(_dist_codes(rows, ("FDist", "RDist")))],
                 text_cols={1, 3, 4, 5, 6, 7, 8, 11})


def _system_table(rbd: Any) -> Table | None:
    sec = rbd.sections.get("SYSTEM_DATA")
    if sec is None or not sec.rows:
        return None
    row = sec.rows[0]
    from raptor.api.presentation import humanise
    skip = {"imageString", "NotUsed"}
    return Table("inputs.system", "System Settings (file columns)", INPUTS,
                 ["Setting", "Value"],
                 [[humanise(c), row.get(c, "")] for c in sec.columns
                  if c not in skip],
                 text_cols={0})


def input_tables(rbd: Any) -> list[Table]:
    """Every input table the model has, in a fixed, sensible order."""
    out: list[Table | None] = [_system_table(rbd), _blocks_summary(rbd)]
    for section, key, title, id_col, _name in _INPUT_SECTIONS:
        out.append(_raw_table(rbd, section, key, title, id_col))
        if key == "hierarchies":
            out.append(_links_table(rbd))
    order = ["inputs.system", "inputs.blocks", "inputs.blocks_all",
             "inputs.nodes", "inputs.events", "inputs.hierarchies",
             "inputs.links", "inputs.spare_pools", "inputs.resources",
             "inputs.triggers", "inputs.phases", "inputs.comments"]
    tables = [t for t in out if t is not None]
    tables.sort(key=lambda t: order.index(t.key) if t.key in order else 99)
    return tables


# --------------------------------------------------------------------------
# results
# --------------------------------------------------------------------------

_PER_RUN_LABELS = {
    "availability": "Availability", "reliability": "Reliability",
    "conditional_reliability": "Conditional Reliability",
    "dependability": "Dependability",
    "mtbde": "MTBDE", "mdt": "MDT", "mtbm": "MTBM", "mtbmu": "MTBMu",
    "mtbms": "MTBMs", "mmt": "MMT", "mmtu": "MMTu", "mmts": "MMTs",
    "num_system_failures": "System Failures",
    "num_component_failures": "Component Failures",
    "mttff": "MTTFF", "mttff_censored": "MTTFF Censored",
    "inherent_availability": "Inherent Availability",
    "achieved_availability": "Achieved Availability",
    "operational_availability": "Operational Availability",
    "mtbf_total": "MTBF (total)", "mtbe_total": "MTBE (total)",
    "num_component_cms": "Component CMs",
    "num_component_pms": "Component PMs",
    "total_time": "Total Time", "uptime": "Uptime", "downtime": "Downtime",
    "red_corrective_time": "Corrective Red Time",
    "red_pm_time": "PM Red Time",
    "red_logistics_time": "Logistics Red Time",
    "red_done_time": "Done Red Time",
    "red_other_time": "Other Red Time",
    "green_percent": "Green %", "yellow_percent": "Yellow %",
    "red_percent": "Red %",
    # capacity analysis only
    "units_produced": "Units Produced", "mean_flow": "Mean Flow",
    "mean_capacity": "Mean Capacity",
    "capacity_weighted_availability": "Delivered Capacity Fraction",
    "lost_flow": "Lost Flow",
    # cost analysis only
    "grand_total": "Grand Total",
    "system_down_cost": "System Down Cost",
    "system_lost_flow_cost": "System Lost Flow Cost",
}


def _scalar(value: object) -> bool:
    """True for values that belong in a flat per-run table cell."""
    return value is None or isinstance(value, (int, float, str, bool))

#: Result tables that are long and rarely wanted: off by default.
_LONG = {"results.event_log", "results.end_of_run", "results.interim_cost",
         "model.drawing"}


def _section_table(title: str, columns: list[str],
                   rows: list[tuple[str, list[str]]],
                   units: str) -> Table:
    from raptor.api.presentation import (
        humanise, kind_of, section_of, table_title, with_unit)
    is_stats = {c.lower() for c in columns[:2]} == _STAT_HEADERS
    name = table_title(title)
    #: The header has no column for the row label (a stats table, or
    #: Capacity's system/node rows): every row is label + len(columns).
    own_label = bool(rows) and all(len(v) == len(columns) for _, v in rows)
    measures = is_stats or columns[:2] == ["Item", "Value"]
    if own_label:
        first = "Measure" if is_stats else (
            "Node" if "Node" in name else "")
        headers = [first] + [humanise(c) for c in columns]
        measures = measures or not first
    else:
        headers = [humanise(c) if c else "" for c in columns]

    def label_text(label: str) -> str:
        # Measures read as words, with the time unit; element names (a
        # block called "S1B1") are left exactly as the model has them.
        if label == "Totals" or label.endswith("_Totals"):
            return "Total"              # Block_Totals, SparePool_Totals
        if not measures:
            return label
        return with_unit(humanise(label), kind_of(label), units)

    body: list[list[Any]] = [
        [label_text(label)] + [_clean_number(v) for v in values]
        for label, values in rows]
    # Names are not unique: a row about an element carries its ID too.
    ids = [element_of(label) for label, _values in rows]
    if any(ids) and not measures:
        headers = headers[:1] + ["ID"] + headers[1:]
        body = [r[:1] + [e[1] if e else ""] + r[1:] for r, e in zip(body, ids)]
    if body and all(r[0] == "" for r in body):
        # Capacity's lost-flow row has no label: drop the empty column.
        headers, body = headers[1:], [r[1:] for r in body]
    return Table(f"results.{_slug(title)}", name, RESULTS, headers, body,
                 text_cols={0}, section=section_of(title))


def _per_run_label(key: str, humanise: Any) -> str:
    """A per-run column's header: its label, "MTBDE Censored" for a
    censoring flag, and words (never snake_case) for anything else."""
    if key in _PER_RUN_LABELS:
        return _PER_RUN_LABELS[key]
    if key.endswith("_censored"):
        base = key.removesuffix("_censored")
        return f"{_PER_RUN_LABELS.get(base, base.upper())} Censored"
    return " ".join(w if w.isupper() else w.capitalize()
                    for w in humanise(key).split())


def _per_run_table(per_run: Sequence[dict]) -> Table | None:
    if not per_run:
        return None
    keys = [k for k in _PER_RUN_LABELS if any(k in r for r in per_run)]
    keys += [k for k in per_run[0]
             if k not in _PER_RUN_LABELS and _scalar(per_run[0][k])]
    from raptor.api.presentation import humanise
    # A key with no label of its own still reads as words, never snake_case.
    headers = ["Run"] + [_per_run_label(k, humanise) for k in keys]
    body = [[i + 1] + [r.get(k) for k in keys] for i, r in enumerate(per_run)]
    return Table("results.per_run", "Per-Run Results", RESULTS, headers, body)


def _capacity_table(lines: Sequence[str]) -> Table | None:
    if not lines:
        return None
    from raptor.api import series as series_mod
    runs = series_mod.parse_capacity_runs("\n".join(lines))
    body = [[n, t, f, c] for n, run in enumerate(runs, 1)
            for t, f, c in zip(run["t"], run["flow"], run["capacity"])]
    if not body:
        return None
    return Table("results.capacity_samples", "Capacity Samples", RESULTS,
                 ["Run", "Time", "Flow", "Capacity"], body)


def _text_table(key: str, title: str, lines: Any,
                per_run_split: Sequence[Sequence[str]] | None = None
                ) -> Table | None:
    body: Any
    if per_run_split:
        body = [[n, line] for n, log in enumerate(per_run_split, 1)
                for line in log]
        headers = ["Run", "Line"]
        text_cols = {1}
    else:
        body = (LineRows(lines) if hasattr(lines, "read_all_lines")
                else [[line] for line in lines])
        headers = ["Line"]
        text_cols = {0}
    if not body:
        return None
    return Table(f"results.{key}", title, RESULTS, headers, body,
                 text_cols=text_cols)


#: The event log's own five fields. The engine writes each line
#: tab-separated (`raptor/core/engine/eventlog.py`:
#: ``time \t type \t name \t action \t comment``), so the split is a
#: parse, not a guess. Defined here rather than in the Qt model that
#: displays them, because this module is Qt-free by design;
#: `gui.ui.event_log_model` imports them from here so there is one copy.
EVENT_LOG_HEADERS: tuple[str, ...] = ("Time", "Type", "Element", "State",
                                     "Detail")


def parse_event_log_line(line: str) -> tuple[str, str, str, str, str]:
    """One tab-separated event-log line -> its five fields.

    Short lines keep their whole text in the first column rather than
    being dropped, so an unexpected line is still visible downstream."""
    parts = [p.strip() for p in line.split("\t")]
    if len(parts) >= 5:
        return (parts[0], parts[1], parts[2], parts[3],
                "\t".join(parts[4:]))
    if len(parts) == 4:
        return (parts[0], parts[1], parts[2], parts[3], "")
    return (line, "", "", "", "")


def spaced_detail(detail: str) -> str:
    """A log line's Detail for reading. The engine writes a block's stress
    straight after the comment, as Raptor 7 does: `Prior=StandbyStress=1`."""
    return re.sub(r"(?<=\S)(?<!Comb)(?=Stress=)", " ", detail)


def _event_log_table(per_run: Sequence[Sequence[str]]) -> Table | None:
    """The event log with one FIELD PER COLUMN.

    The engine already writes tab-separated lines and `LogLine` carries
    the five fields as attributes; the export used to drop the whole raw
    line into a single "Line" cell, so a spreadsheet saw one opaque string
    per event and nothing could be sorted, filtered or charted. The split
    itself is `EVENT_LOG_HEADERS`/`parse_event_log_line`, which live here
    rather than in the Qt model that also needs them -- `raptor.api` must
    not import PySide6.

    `Run` is prepended because the log is per run. Time is numeric so a
    spreadsheet reads it as a number; names and states stay text.
    """
    body: list[list[Any]] = []
    for n, log in enumerate(per_run, 1):
        for line in log:
            row = parse_event_log_line(line)
            # Names are not unique: the block, node or event's id too.
            element = element_of(line)
            body.append([n, row[0], row[1], row[2],
                         element[1] if element else "", row[3], row[4]])
    if not body:
        return None
    headers = list(EVENT_LOG_HEADERS)
    return Table("results.event_log", "Event Log", RESULTS,
                 ["Run", *headers[:3], "ID", *headers[3:]], body,
                 text_cols={3, 5, 6})


def result_tables(bundle: ResultsBundle) -> list[Table]:
    """Every result table the run has. Sections of the Final Results report
    come first (Summary, then the rest in the report's own order)."""
    out: list[Table] = []
    seen: set[str] = set()
    for title, columns, rows in parse_final_sections(bundle.final_lines):
        t = _section_table(title, columns, rows, bundle.units)
        if t.key in seen:
            continue
        seen.add(t.key)
        out.append(t)
    extras = [_per_run_table(bundle.per_run),
              _capacity_table(bundle.capacity_lines),
              _text_table("interim_cost", "Interim Cost Report",
                          bundle.cost_lines),
              _text_table("end_of_run", "End-of-Run Report",
                          list(bundle.end_of_run_lines)),
              _event_log_table(bundle.event_logs)]
    extras += _attribution_tables(bundle.attribution)
    extras += _period_tables(bundle.periods)
    extras += _fixed_cost_table(bundle)
    extras += _yearly_cost_tables(bundle)
    for extra in extras:
        if extra is not None and extra.key not in seen:
            seen.add(extra.key)
            out.append(extra)
    return out


def _attribution_tables(attribution: dict[str, Any] | None) -> list[Table]:
    """Downtime drivers, causes, outage durations and lost capacity, when the
    run was made with attribution.  One shape for GUI export, CLI and MCP."""
    if not attribution:
        return []
    units = str(attribution.get("units") or "")
    out: list[Table] = []
    elements = attribution.get("elements") or []
    drivers = sorted(elements, key=lambda e: (-(e["dtci"]["mean"] or 0.0),
                                              str(e.get("name", ""))))
    rows = []
    for row in drivers:
        if not (row["dtci"]["mean"] or row.get("lost_capacity")):
            continue
        lost = row.get("lost_capacity") or {}
        share = row.get("lost_capacity_share") or {}
        rows.append([
            row.get("name", ""), row["dtci"]["mean"], row["dtci"]["sem"],
            row["deci"]["mean"], row["fci"]["mean"],
            row["red_time"]["mean"], row.get("main_cause", ""),
            lost.get("mean"), lost.get("sem"), share.get("mean"),
            (row.get("lost_capacity_through_dependents") or {}).get("mean"),
        ])
    if rows:
        out.append(Table(
            "results.downtime_drivers", "Downtime drivers", RESULTS,
            ["Element", "Share of downtime", "±", "Outages started",
             "Failures", f"Down time ({units})", "Main cause",
             "Lost capacity (flow x time)", "±", "Share of lost capacity",
             "Of which via dependants"],
            rows, section="Downtime drivers",
            notes=[f"Attribution by {attribution.get('capacity', {}).get('rule', '')} split."
                   if attribution.get("capacity") else
                   "Downtime attribution; capacity attribution was not recorded."],
            text_cols={0, 6}))
    causes = attribution.get("causes") or {}
    red = (attribution.get("system") or {}).get("red_time", {}).get("mean") or 0.0
    cause_rows = [[cause, share, share * red]
                  for cause, share in sorted(causes.items(), key=lambda kv: -kv[1])]
    if cause_rows:
        from raptor.api.insight.attribution import CAUSE_LABELS
        out.append(Table(
            "results.downtime_causes", "Downtime causes", RESULTS,
            ["Cause", "Share of downtime", f"Down time ({units})"],
            [[CAUSE_LABELS.get(c, c), s, t] for c, s, t in cause_rows],
            section="Downtime drivers", text_cols={0}))
    durations = attribution.get("outage_durations") or {}
    if durations.get("count"):
        out.append(Table(
            "results.outage_durations", "Outage durations", RESULTS,
            ["Statistic", f"Duration ({units})"],
            [["P50", durations.get("p50")], ["P90", durations.get("p90")],
             ["Maximum", durations.get("max")], ["Outages", durations.get("count")]],
            section="Downtime drivers"))
    return (out + _phase_downtime_table(attribution)
            + _capacity_tables(attribution.get("capacity")))


def _phase_downtime_table(attribution: dict[str, Any]) -> list[Table]:
    """Downtime by mission phase (phased models)."""
    rows = attribution.get("phases") or []
    if not rows:
        return []
    units = str(attribution.get("units") or "")
    body = []
    for row in rows:
        driver = row["drivers"][0] if row.get("drivers") else {}
        body.append([row["name"], {True: "yes", False: "no"}.get(row.get("mission"), ""),
                     row["time"]["mean"], row["red_time"]["mean"], row["red_time"]["sem"],
                     row["availability"], row["share_of_downtime"],
                     driver.get("name", ""), driver.get("share")])
    return [Table(
        "results.phase_downtime", "Downtime by phase", RESULTS,
        ["Phase", "Mission", f"Time ({units})", f"Down time ({units})", "±",
         "Availability", "Share of downtime", "Main driver", "Driver's share"],
        body, section="Downtime drivers",
        notes=["Time and down time are means per run; availability is pooled "
               "over runs (1 - down time / time in the phase)."],
        text_cols={0, 1, 7})]


def _capacity_tables(capacity: dict[str, Any] | None) -> list[Table]:
    """Lost capacity by element and by cause (capacity attribution)."""
    if not capacity:
        return []
    out: list[Table] = []
    cap_rows = []
    for row in capacity.get("elements") or []:
        cap_rows.append([
            row.get("name", ""), row["lost_energy"]["mean"],
            row["lost_energy"]["sem"], row["share"]["mean"],
            row["through_dependents"]["mean"], row.get("standalone"),
        ])
    out.append(Table(
        "results.lost_capacity", "Lost capacity by element", RESULTS,
        ["Element", "Lost capacity (flow x time)", "±", "Share",
         "Of which via dependants", "Standalone contribution"],
        cap_rows, section="Capacity",
        notes=[f"Lost flow split by {capacity.get('rule', '')}."],
        text_cols={0}))
    from raptor.api.insight.attribution import CAUSE_LABELS
    lost = (capacity.get("lost_energy") or {}).get("mean") or 0.0
    cause_rows = []
    for cause, stat in sorted((capacity.get("causes") or {}).items(),
                              key=lambda kv: -(kv[1].get("mean") or 0.0)):
        value = stat.get("mean") or 0.0
        if value <= 0:
            continue
        cause_rows.append([CAUSE_LABELS.get(cause, cause), value, stat.get("sem"),
                           value / lost if lost else None])
    if cause_rows:
        out.append(Table(
            "results.lost_capacity_causes", "Lost capacity by cause", RESULTS,
            ["Cause", "Lost capacity (flow x time)", "±", "Share"],
            cause_rows, section="Capacity", text_cols={0}))
    return out


def _period_tables(periods: dict[str, Any] | None) -> list[Table]:
    """Issue #257: availability (and delivered capacity fraction) period
    by period -- the summary by period number and pooled, then one row per
    (run, period) for anyone who wants to do their own statistics."""
    if not periods or not (periods.get("pooled") or {}).get("n"):
        return []
    units = str(periods.get("units") or "")
    length = periods.get("length")
    capacity = periods.get("capacity") or {}
    by_cap = {row["index"]: row for row in capacity.get("by_index") or []}
    stats = ("mean", "sd", "p1", "p5", "p10", "p50", "p90", "p95", "p99", "min")
    headers = ["Period", "Runs", "Mean", "SD", "P1", "P5", "P10", "P50", "P90",
               "P95", "P99", "Min"]
    if periods.get("threshold") is not None:
        headers.append("Share below threshold")
    rows = []

    def line(label: Any, row: dict[str, Any]) -> list[Any]:
        out = [label, row.get("n")] + [row.get(s) for s in stats]
        if periods.get("threshold") is not None:
            out.append(row.get("p_below"))
        return out

    for row in periods.get("by_index") or []:
        if row.get("n"):
            rows.append(line(row["index"], row))
    rows.append(line("All (pooled)", periods["pooled"]))
    note = (f"Periods of {length:,.6g} {units}; the incomplete last period of "
            "each run is left out." if isinstance(length, (int, float)) else "")
    out = [Table("results.period_availability", "Availability by period", RESULTS,
                 headers, rows, section="Periods", notes=[note] if note else [],
                 text_cols={0})]
    if capacity.get("pooled", {}).get("n"):
        cap_rows = [line(index, row) for index, row in sorted(by_cap.items())
                    if row.get("n")]
        cap_rows.append(line("All (pooled)", capacity["pooled"]))
        out.append(Table(
            "results.period_capacity", "Delivered capacity fraction by period",
            RESULTS, headers, cap_rows, section="Periods",
            notes=["Energy delivered / (flow generated x period length)."],
            text_cols={0}))
    run_rows = periods.get("rows") or []
    if run_rows:
        has_cap = any("capacity_weighted" in r for r in run_rows)
        out.append(Table(
            "results.period_runs", "Availability by run and period", RESULTS,
            ["Run", "Period", "Availability"]
            + (["Delivered capacity fraction"] if has_cap else []),
            [[r["run"], r["period"], r["availability"]]
             + ([r.get("capacity_weighted")] if has_cap else [])
             for r in run_rows],
            section="Periods"))
    return out


def _fixed_cost_table(bundle: ResultsBundle) -> list[Table]:
    """The Grand total, the fixed yearly costs and both together (#904)."""
    if not bundle.fixed_costs:
        return []
    from raptor.api.fixed_costs import for_runs
    found = for_runs(bundle.fixed_costs, bundle.units,
                     [row.get("ending_sim_time") for row in bundle.per_run],
                     [row.get("grand_total") for row in bundle.per_run],
                     bundle.start_stats)
    if found is None:
        return []

    def line(name: str, total: float) -> list[Cell]:
        a_year = total / found.years if found.years else None
        return [name, None if a_year is None else round(a_year, 4),
                round(total, 4)]
    return [Table(
        "results.fixed_costs", "Total with fixed costs", RESULTS,
        ["Item", "A year", "Per run"],
        [line("Grand total", found.grand_total),
         *([name, amount, round(amount * found.years, 4)]
           for name, amount in found.costs.items()),
         line("Total with fixed costs", found.with_grand_total)],
        section="Cost", text_cols={0},
        notes=[f"Means over the runs, for {found.years:,.6g} counted years. "
               "The Grand total is simulated; the fixed costs are the model's "
               "own amounts a year."])]


def _yearly_cost_tables(bundle: ResultsBundle) -> list[Table]:
    """The cash flow (#904): each year's cost in each category, over the runs
    and then for each run. Needs the interim cost report, and a model that
    counts time."""
    from raptor.api.insight.cash_flow import cash_flow, interval, mean_years
    from raptor.api.insight.cost_series import CATEGORIES, CATEGORY_LABELS
    from raptor.api.insight.periods import year_length
    year = year_length(bundle.units)
    if year is None or not bundle.cost_runs:
        return []
    start = max(0.0, bundle.start_stats)
    flow = cash_flow(list(bundle.cost_runs), year, start)
    if not flow.years:
        return []
    def money(value: float) -> float:
        return round(value, 4)      # the report's own amounts have two

    labels = [CATEGORY_LABELS[key] for key in CATEGORIES]
    notes = ["In the model's currency. Nothing is discounted.",
             "Year 0 is what was bought before the first year. A length under "
             "1 is a part-year at the end of the run."]
    if start:
        notes.append(f"Year 1 starts where the statistics start, at "
                     f"{start:,.6g} {bundle.units}. Costs before that, and "
                     "the first purchases, are not counted.")
    if not flow.exact:
        notes.append(f"Approximate: some years end between two samples. Set "
                     f"Interim cost to record every "
                     f"{interval(year, start):,.10g} {bundle.units}.")
    means = mean_years(flow)
    fixed = sum(bundle.fixed_costs.values())
    more = ["Fixed costs", "Total with fixed costs"] if fixed else []

    def with_fixed(length: float, total: float) -> list[Cell]:
        return ([money(fixed * length), money(fixed * length + total)]
                if fixed else [])

    return [
        Table("results.yearly_costs", "Yearly costs", RESULTS,
              ["Year", "Length (years)", "Runs", *labels, "Total", "Total P10",
               "Total P90", *more],
              [[row["year"], row["length"], row["runs"],
                *(money(row["costs"][key]) for key in CATEGORIES),
                money(row["total"]), money(row["p10"]), money(row["p90"]),
                *with_fixed(row["length"] * row["runs"] / flow.runs,
                            row["total"])]
               for row in means],
              section="Cost",
              notes=[*notes, "Means over all the runs: a run that ended "
                             "before a year counts as 0 in it."]),
        Table("results.yearly_costs_runs", "Yearly costs by run", RESULTS,
              ["Run", "Year", "Length (years)", *labels, "Total", *more],
              [[item.run, item.year, item.length,
                *(money(item.costs[key]) for key in CATEGORIES),
                money(item.total), *with_fixed(item.length, item.total)]
               for item in flow.years],
              section="Cost", notes=notes)]


# --------------------------------------------------------------------------
# catalogue and collection
# --------------------------------------------------------------------------

def _has_results(bundle: ResultsBundle | None) -> bool:
    return bundle is not None and bool(bundle.final_lines or bundle.per_run)


def all_tables(rbd: Any, bundle: ResultsBundle | None = None) -> list[Table]:
    """Every table there is: the report's, in the report's order, then the
    model's rows as the file has them. Building them parses the
    whole result set (on a large run the event log alone is millions of
    rows), so a caller that asks more than once -- the Export Tables
    dialog, on every click -- builds them once and passes them in."""
    from raptor.api.model_record import model_record
    from raptor.api.report_plan import (
        SECTION_KEYS, in_sections, model_tables, with_refs)
    record = model_record(rbd)
    results = []
    if _has_results(bundle):
        assert bundle is not None
        results = result_tables(bundle)
    return [*in_sections([*model_tables(record, results),
                          *(with_refs(t, record) for t in results)],
                         SECTION_KEYS), *input_tables(rbd)]


def _by_default(table: Table) -> bool:
    """The file's own columns repeat what the report's tables say."""
    return table.key not in _LONG and not table.key.startswith("inputs.")


def catalogue(rbd: Any, bundle: ResultsBundle | None = None, *,
              tables: Sequence[Table] | None = None) -> list[TableInfo]:
    """What can be exported, with row counts. Result tables are listed
    (unavailable, with the reason) even before a run, so the picker shows
    what a run would add. `tables` is :func:`all_tables`, if already
    built."""
    if tables is None:
        tables = all_tables(rbd, bundle)
    infos = [TableInfo(t.key, t.title, t.group, len(t.rows),
                       default=_by_default(t))
             for t in tables]
    if not _has_results(bundle):
        infos.append(TableInfo(
            "results.summary", "Summary and other result tables", RESULTS,
            0, available=False, reason="run a simulation first"))
    elif (bundle is not None and not bundle.cost_runs
          and any(row.get("grand_total") is not None
                  for row in bundle.per_run[:1])):
        from raptor.api.insight.periods import year_length
        if year_length(bundle.units) is not None:
            infos.append(TableInfo(
                "results.yearly_costs", "Yearly costs", RESULTS, 0,
                available=False, reason="record Interim cost and run again"))
    return infos


def collect(rbd: Any, bundle: ResultsBundle | None = None,
            keys: Iterable[str] | None = None, *,
            tables: Sequence[Table] | None = None) -> list[Table]:
    """The requested tables (all defaults if `keys` is None), in catalogue
    order. Raises :class:`UnknownTable` naming the valid keys if any key
    does not exist -- silently dropping a request would hand back a
    partial export that looks complete. `tables` is :func:`all_tables`,
    if already built."""
    tables = list(tables) if tables is not None else all_tables(rbd, bundle)
    by_key = {t.key: t for t in tables}
    if keys is None:
        return [t for t in tables if _by_default(t)]
    wanted = list(dict.fromkeys(keys))
    missing = [k for k in wanted if k not in by_key]
    if missing:
        raise UnknownTable(
            f"unknown or unavailable table(s) {missing}; available: "
            f"{sorted(by_key)}")
    return [by_key[k] for k in by_key if k in set(wanted)]


def collect_sections(rbd: Any, bundle: ResultsBundle | None,
                     names: Iterable[str]) -> list[Table]:
    """The tables of a report's sections or use cases
    (`raptor.api.report_plan`), so that a workbook holds what the report of
    the same name does. ValueError for an unknown name, or when the run that
    they need is missing."""
    from raptor.api.report_plan import chosen_sections, in_sections
    chosen = chosen_sections(n.strip() for n in names if n.strip())
    found = [t for t in in_sections(all_tables(rbd, bundle), chosen)
             if t.key != "model.drawing"]
    if not found:
        raise ValueError(f"no tables in {', '.join(chosen) or 'an empty list'}"
                         + ("" if _has_results(bundle) else
                            ": run a simulation first"))
    return found


# -- find and replace over model tables (WP-1.7) ---------------------------

#: Table key -> the model section whose file rows it shows.
_TABLE_SECTIONS = {
    "inputs.blocks_all": "BLOCK_DATA",
    "inputs.nodes": "NODE_DATA",
    "inputs.events": "EVENT_DATA",
    "inputs.hierarchies": "HIERARCHY_DATA",
    "inputs.spare_pools": "SPARE_POOL_DATA",
    "inputs.resources": "RESOURCE_DATA",
    "inputs.triggers": "TRIGGERS",
    "inputs.phases": "PHASES",
    "inputs.comments": "COMMENTS",
}
_NAME_COLUMNS = {"blockName", "Name", "eventName", "hierarchyName",
                 "PoolName", "TriggerName", "PhaseName"}


def replace_in_table(rbd: Any, table_key: str, column: str, find: str,
                     replace: str, *, whole: bool = False,
                     case: bool = True,
                     row_filter: Any = None) -> list[dict[str, Any]]:
    """Find and replace one column of a model table.

    `table_key` is an input table key (`inputs.blocks_all`, `inputs.nodes`,
    ...). `column` is a file column or a header index. `whole` matches the
    whole cell; `case` is case-sensitive. `row_filter` may be a callable on
    the row or a collection of row indexes.

    Name columns are validated as a manual rename is: at most 20
    characters, no whitespace, unique in the section. If any replacement
    would break that, ValueError names the refused cells and **nothing** is
    changed. Returns `[{row, id, column, old, new}]`.
    """
    section_name = _TABLE_SECTIONS.get(table_key)
    if section_name is None:
        raise ValueError(f"{table_key!r} is not an editable model table; "
                         f"use one of {', '.join(sorted(_TABLE_SECTIONS))}")
    section = rbd.sections.get(section_name)
    if section is None:
        return []
    column = _resolve_column(section, column)
    rows = _filter_rows(section.rows, row_filter)
    changes = []
    for row in rows:
        old = str(row.get(column, ""))
        if not _matches(old, find, whole=whole, case=case):
            continue
        new = (str(replace) if whole else
               old.replace(find, replace) if case
               else _ireplace(old, find, replace))
        changes.append({"row": row, "id": row.get("ID", ""),
                        "column": column, "old": old, "new": new})
    if column in _NAME_COLUMNS and changes:
        _check_names(section, changes)
    return changes


def _resolve_column(section: Any, column: Any) -> str:
    if isinstance(column, int) or (isinstance(column, str)
                                   and column.isdigit()):
        index = int(column)
        if not 0 <= index < len(section.columns):
            raise ValueError(f"column index {index} is out of range")
        return str(section.columns[index])
    if column not in section.columns:
        raise ValueError(f"this table has no column {column!r}")
    return str(column)


def _filter_rows(rows: list[dict], row_filter: Any) -> list[dict]:
    if row_filter is None:
        return list(rows)
    out = []
    for index, row in enumerate(rows):
        allowed = (row_filter(index, row) if callable(row_filter)
                   else index in row_filter)
        if allowed:
            out.append(row)
    return out


def _matches(text: str, find: str, *, whole: bool, case: bool) -> bool:
    haystack, needle = (str(text), str(find))
    if not case:
        haystack, needle = haystack.lower(), needle.lower()
    return haystack == needle if whole else needle in haystack


def _check_names(section: Any, changes: list[dict[str, Any]]) -> None:
    """Validate a whole rename set before anything is written.

    The final names are checked together, so a swap (A->B, B->A) is allowed
    and a genuine duplicate is refused by name.
    """
    column = changes[0]["column"]
    new_by_row = {id(change["row"]): change["new"] for change in changes}
    final = [new_by_row.get(id(row), str(row.get(column, "")))
             for row in section.rows]
    refused = []
    for change in changes:
        name = str(change["new"])
        if not name or len(name) > 20 or any(ch.isspace() for ch in name):
            refused.append({"id": change["id"], "name": name,
                            "why": "must be 1-20 characters with no spaces"})
    for name in set(final):
        if name and final.count(name) > 1:
            for change in changes:
                if str(change["new"]) == name:
                    refused.append({"id": change["id"], "name": name,
                                    "why": "would duplicate another row"})
    if refused:
        raise ValueError(
            "refusing replacements that would break names: "
            + "; ".join(f"row {item['id']} -> {item['name']!r} "
                        f"({item['why']})" for item in refused))


def _ireplace(text: str, find: str, replace: str) -> str:
    """Case-insensitive literal replace, keeping the rest of the text."""
    import re
    return re.sub(re.escape(find), lambda _m: replace, text,
                  flags=re.IGNORECASE)
