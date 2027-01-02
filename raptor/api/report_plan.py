"""What a report can hold, and the sets of it that suit a reader.

One list of sections for everything that hands results over: Print, Export
PDF, the spreadsheets, `raptor explain --report`, `raptor tables` and the MCP
server. A section is the same content in each of them, so a figure in the PDF
is found in the workbook under the same section and the same reference.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from raptor.api.tables import RESULTS, Table


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    holds: str
    needs_run: bool = False


#: Every section, in the order in which a report prints them.
SECTIONS: tuple[Section, ...] = (
    Section("summary", "Summary",
            "The answer, what drives it, and how to read the measures.", True),
    Section("charts", "Charts", "The charts of the results.", True),
    Section("basis", "Basis of the study",
            "Run settings, rates with their sources, values to confirm."),
    Section("results", "System results",
            "The system's measures, costs and flows, and what caused them.",
            True),
    Section("model", "Model by level",
            "A diagram of each level, with its elements and their results."),
    Section("inputs", "Model inputs",
            "Every input, so that the model can be built again."),
    Section("element_results", "Results for each element",
            "Long tables: a row for each element.", True),
    Section("per_run", "Results for each run", "A row for each run.", True),
    Section("checks", "Model checks", "What the model checks found.", True),
    Section("reproduce", "How to repeat the run",
            "Versions, seed, and the figures to expect.", True),
    Section("event_log", "Event log",
            "The run and the filter shown; long.", True),
    Section("raw", "Raw reports",
            "End of Run, Final Results, Interim Cost; long.", True),
)
SECTION_KEYS: tuple[str, ...] = tuple(s.key for s in SECTIONS)


@dataclass(frozen=True)
class UseCase:
    key: str
    title: str
    purpose: str
    sections: tuple[str, ...]


#: What people make a report for. The first is the one offered first.
USE_CASES: tuple[UseCase, ...] = (
    UseCase("study", "Explain the study",
            "For a reviewer: the answer, why, and every input behind it.",
            ("summary", "charts", "basis", "results", "model", "inputs",
             "checks", "reproduce")),
    UseCase("decision", "Give the answer",
            "For a manager or a client: a few pages and the charts.",
            ("summary", "charts")),
    UseCase("data", "Hand over the results",
            "For someone who does their own analysis: the numbers, with no "
            "explanation.",
            ("basis", "results", "element_results", "per_run", "reproduce")),
    UseCase("describe", "Describe the model",
            "To check the inputs, before or after a run: no results.",
            ("basis", "model", "inputs")),
    UseCase("record", "Keep a full record",
            "For the file: everything but the event log and the raw reports.",
            ("summary", "charts", "basis", "results", "model", "inputs",
             "element_results", "per_run", "checks", "reproduce")),
)
DEFAULT_USE_CASE = USE_CASES[0].key

#: The sections by the names they had before, for older scripts.
OLD_NAMES: dict[str, tuple[str, ...]] = {
    "diagram": ("model",), "story": ("summary", "charts"),
    "data_tables": ("basis", "inputs")}


def use_case(key: str) -> UseCase:
    """The use case called *key*; ValueError names the valid ones."""
    for case in USE_CASES:
        if case.key == key:
            return case
    raise ValueError(f"unknown use case {key!r} (choose from "
                     f"{', '.join(c.key for c in USE_CASES)})")


def chosen_sections(names: Iterable[str]) -> tuple[str, ...]:
    """Section keys, in report order, from a mix of section names, use cases
    and older names; ValueError names what is unknown."""
    wanted: set[str] = set()
    unknown = []
    cases = {c.key: c.sections for c in USE_CASES}
    for name in names:
        if name in SECTION_KEYS:
            wanted.add(name)
        elif name in OLD_NAMES or name in cases:
            wanted.update(OLD_NAMES.get(name) or cases[name])
        else:
            unknown.append(str(name))
    if unknown:
        raise ValueError(
            f"unknown report sections: {', '.join(sorted(unknown))} (choose "
            f"from {', '.join(SECTION_KEYS)}, or a use case: "
            f"{', '.join(cases)})")
    return tuple(k for k in SECTION_KEYS if k in wanted)


def use_case_of(sections: Iterable[str], has_results: bool = True) -> str:
    """The use case with exactly these sections, or "" for a choice of one's
    own. Without results, the sections that need a run do not count."""
    def real(keys: Iterable[str]) -> set[str]:
        return {s.key for s in SECTIONS if s.key in set(keys)
                and (has_results or not s.needs_run)}
    have = real(sections)
    return next((c.key for c in USE_CASES if have and real(c.sections) == have),
                "")


#: The tables of the model that belong to the basis, not the inputs.
_BASIS = ("model.settings", "model.rates", "model.open_items")
_PER_RUN = ("results.per_run", "results.period_runs",
            "results.capacity_samples", "results.yearly_costs_runs")
_RAW = ("results.end_of_run", "results.interim_cost")
#: First headers of a table with a row for each element.
_ELEMENT_HEADERS = ("Block", "Node", "Event", "Hierarchy", "Element")


def section_of(table: Table) -> str:
    """The section that a table belongs to, in every output; "" for a table
    of raw file columns, which is only for spreadsheets."""
    if table.key.startswith("model."):
        return "basis" if table.key in _BASIS else "inputs"
    if table.group != RESULTS:
        return ""
    if table.key == "results.event_log":
        return "event_log"
    if table.key in _RAW:
        return "raw"
    if table.key in _PER_RUN:
        return "per_run"
    if table.section == "Weak link" or (
            table.headers and table.headers[0] in _ELEMENT_HEADERS
            and table.key not in ("results.downtime_drivers",
                                  "results.lost_capacity")):
        return "element_results"
    return "results"


def in_sections(tables: Sequence[Table], sections: Iterable[str]
                ) -> list[Table]:
    """The tables of the chosen sections, in report order."""
    order = {k: i for i, k in enumerate(SECTION_KEYS)}
    wanted = set(sections)
    found = [t for t in tables if section_of(t) in wanted]
    return sorted(found, key=lambda t: order[section_of(t)])


def with_results(elements: Table, results: Sequence[Table]) -> Table:
    """The model's elements with their main results beside their inputs: a
    column for each measure that the run has. The rows are joined by the
    element's number where the result table has it, else by its name."""
    found: list[tuple[str, dict[str, Any]]] = []
    for heading, key, column in _BESIDE:
        values: dict[str, Any] = {}
        for table in results:
            if key not in table.key or column not in table.headers:
                continue
            letter = {"Block": "B", "Node": "N", "Event": "E",
                      "Hierarchy": "H"}.get(table.headers[0], "")
            at = table.headers.index(column)
            number = table.headers.index("ID") if "ID" in table.headers else -1
            for row in table.rows:
                who = f"{letter}{row[number]}" if number >= 0 and letter \
                    else f"{letter}:{row[0]}"
                values.setdefault(who, row[at])
        if values:
            found.append((heading, values))
    if not found:
        return elements
    ref, name = elements.headers.index("Ref"), elements.headers.index("Name")
    rows = []
    for row in elements.rows:
        keys = (str(row[ref]), f"{str(row[ref])[0]}:{row[name]}",
                f":{row[name]}")
        rows.append([*row, *(next((v[k] for k in keys if k in v), "")
                             for _h, v in found)])
    used = [i for i in range(len(found))
            if any(r[len(elements.headers) + i] != "" for r in rows)]
    width = len(elements.headers)
    return Table(elements.key, elements.title, elements.group,
                 [*elements.headers, *(found[i][0] for i in used)],
                 [[*r[:width], *(r[width + i] for i in used)] for r in rows],
                 notes=list(elements.notes), text_cols=set(elements.text_cols))


#: The results shown beside an element's inputs: the header, a part of the
#: key of the table that has it, and its column there.
_BESIDE = (("Availability", "_availability_data", "Mean"),
           ("Share of downtime", "results.downtime_drivers",
            "Share of downtime"),
           ("Failures", "results.downtime_drivers", "Failures"),
           ("Outages started", "results.downtime_drivers", "Outages started"),
           ("Life-cycle cost", "results.cost_life_cycle_cost", "Total"),
           ("Hierarchy cost", "results.cost_hierarchy", "Total"))


def model_tables(record: Any, results: Sequence[Table] = ()) -> list[Table]:
    """The model's tables, with the results beside the elements."""
    beside = ("model.elements", "model.levels")
    return [with_results(t, results) if t.key in beside else t
            for t in record.tables]


def with_refs(table: Table, record: Any) -> Table:
    """A result table with a row for each element, and each element's
    reference in a last column, as the model's tables have it."""
    from raptor.api.report_links import names_to_refs
    head = table.headers[0] if table.headers else ""
    if head not in _ELEMENT_HEADERS:
        return table
    letter = {"Block": "B", "Node": "N", "Event": "E",
              "Hierarchy": "H"}.get(head, "")
    refs = names_to_refs(record)
    found = [refs.get(f"{letter}:{row[0]}", "") for row in table.rows]
    if not any(found):
        return table
    return Table(table.key, table.title, table.group, [*table.headers, "Ref"],
                 [[*row, ref] for row, ref in zip(table.rows, found)],
                 notes=list(table.notes),
                 text_cols={*table.text_cols, len(table.headers)},
                 section=table.section)
