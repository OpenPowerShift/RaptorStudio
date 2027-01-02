"""The references of a report: what links to what, and the PDF's bookmarks.

A cell that names an element, an input set, a rate or a hierarchy links to
the place where the report describes it. A reference to something that the
chosen sections leave out is plain text (`resolve`), so no link leads
nowhere.
"""
from __future__ import annotations

import html
import re
from collections.abc import Sequence
from typing import Any

from raptor.api.model_record import exact
from raptor.api.presentation import display_rows, fmt, kind_of
from raptor.api.tables import Table

#: Columns of references, by the header.
_REFS = frozenset({"Ref", "Input set", "Built like", "Used by", "In node",
                   "Out node", "Expression", "Formula", "Calculated from", "Value"})
#: Columns that a page leaves out: a file's own names, and positions, which
#: the diagram shows. The spreadsheets have them.
_NOT_PRINTED = frozenset({"Field", "x", "y"})
_TOKEN = re.compile(r"(?<![\w@])(?:[BNEHI]\d+|@\w+)(?!\w)")
_LETTER = {"Block": "B", "Node": "N", "Event": "E", "Hierarchy": "H"}


def e(text: Any) -> str:
    return html.escape("" if text is None else str(text))


def anchor(ref: str) -> str:
    """The id of the place that describes *ref*."""
    return f"ref-{ref.lower().replace('@', 'rate-')}"


def link(ref: str, text: str | None = None) -> str:
    return f'<a href="#{anchor(ref)}">{e(ref if text is None else text)}</a>'


def link_tokens(text: str) -> str:
    """*text* with each reference in it as a link."""
    return _TOKEN.sub(lambda m: f'<a href="#{anchor(m[0])}">{m[0]}</a>',
                      e(text))


_LINK = re.compile(r'<a href="#((?:ref|level)-[^"]+)">(.*?)</a>')
_MAYBE = re.compile(r' data-ref="([^"]+)"')


def resolve(document: str) -> str:
    """Settle the links of a whole report. An element is described in the
    inputs or, in a report without them, in the listing of its level
    (`data-ref`). A link to a level without a diagram leads to the
    hierarchy's row; one to nothing at all becomes plain text."""
    ids = set(re.findall(r' id="((?:ref|level)-[^"]+)"', document))

    def place(m: re.Match) -> str:
        if m[1] in ids:
            return ""
        ids.add(m[1])
        return f' id="{m[1]}"'
    document = _MAYBE.sub(place, document)

    def settle(m: re.Match) -> str:
        if m[1] in ids:
            return m[0]
        row = m[1].replace("level-", "ref-", 1)
        return f'<a href="#{row}">{m[2]}</a>' if row in ids else m[2]
    return _LINK.sub(settle, document)


def level_link(ref: str, text: str) -> str:
    """A link to a level's diagram."""
    return f'<a href="#level-{ref.lower()}">{e(text)}</a>'


def names_to_refs(record: Any) -> dict[str, str]:
    """{"B:Pump": "B12", ":Pump": "B12"}: a result table has names. A name
    that two kinds share has no entry without its kind."""
    out: dict[str, str] = {}
    twice: set[str] = set()
    for element in (record.elements if record is not None else ()):
        out[f"{element.ref[0]}:{element.name}"] = element.ref
        bare = f":{element.name}"
        if bare in out:
            twice.add(bare)
        out[bare] = element.ref
    return {k: v for k, v in out.items() if k not in twice}


def _uniform(table: Table, header: str) -> bool:
    at = table.headers.index(header)
    return len({str(r[at]) for r in table.rows if r[at] != ""}) < 2


def _words(text: str) -> str:
    """A list of names without its brackets and quotes."""
    if re.fullmatch(r'\["\w+"(, "\w+")*\]', text):
        return re.sub(r'[\["\]]', "", text).replace("_", " ")
    return text


def printed(table: Table) -> tuple[list[str], list[list[str]], set[int], bool]:
    """``(headers, rows of HTML, left-aligned columns, has targets)`` of a
    model table. Every digit of an input is shown."""
    heads = table.headers
    hidden = {h for h in heads if h in _NOT_PRINTED
              or (h.endswith(" ref") and h[:-4] in heads)
              # the listing of each level and the input sets say it
              or (h == "Inputs" and table.key == "model.elements")
              or (h.endswith(" stream") and _uniform(table, h))
              or (h in ("Unit", "Calculated from", "Built like")
                  and not any(r[heads.index(h)] for r in table.rows))}
    keep = [i for i, h in enumerate(heads) if h not in hidden]
    rows = []
    for row in table.rows:
        cells = []
        for i in keep:
            head, value = heads[i], row[i]
            other = f"{head} ref"
            if other in hidden:
                ref = str(row[heads.index(other)])
                cells.append(
                    e(value) if not ref else
                    level_link(ref, str(value) or ref)
                    if head in ("Level", "Inside") else
                    link(ref, str(value) or ref))
            elif head == "Name" and table.key == "model.levels":
                cells.append(level_link(str(row[0]), str(value)))
            elif head in _REFS:
                cells.append(link_tokens(_words(exact(value))))
            elif head in _RESULT_HEADERS and value != "":
                cells.append(e(share(value) if head.startswith("Share")
                               else fmt(value, kind_of(head))))
            else:
                cells.append(e(exact(value)))
        rows.append(cells)
    left = {n for n, i in enumerate(keep)
            if i in table.text_cols or heads[i] == "Value"}
    return [heads[i] for i in keep], rows, left, heads[0] in ("Ref", "Expression")


_RESULT_HEADERS = frozenset({
    "Availability", "Share of downtime", "Failures", "Outages started",
    "Life-cycle cost", "Hierarchy cost"})


def share(value: Any) -> str:
    """A share of one as a percentage, to three figures."""
    if not isinstance(value, (int, float)):
        return str(value)
    return f"{100 * value:.3g} %" if abs(value) < 0.999 else f"{100 * value:.6g} %"


_SHARES = ("Share of ", "Of which via", "Driver's share")


def result_rows(table: Table, refs: dict[str, str]) -> list[list[str]]:
    """A result table's rows as HTML, each element's name linked to where
    the model's tables describe it."""
    rows = [[e(c) for c in row] for row in display_rows(table)]
    last = ""
    for i, name in enumerate(table.headers):
        # an uncertainty is in the units of the column before it
        name, last = (last if name == "±" else name), name
        if name == "Share" or name.startswith(_SHARES):
            for shown, row in zip(rows, table.rows):
                shown[i] = e("" if row[i] is None else share(row[i]))
    head = table.headers[0] if table.headers else ""
    if not refs or head not in (*_LETTER, "Element"):
        return rows
    letter = _LETTER.get(head, "")
    for shown, row in zip(rows, table.rows):
        ref = refs.get(f"{letter}:{row[0]}")
        if ref and shown:
            shown[0] = link(ref, str(row[0]))
    return rows


def grouped(rows: Sequence[Sequence[Any]], key: int, members: int
            ) -> list[tuple[Any, list[Any]]]:
    """``[(value, [member, ...])]``: rows with the same value together, in
    the order in which each value first comes."""
    out: dict[Any, list[Any]] = {}
    for row in rows:
        out.setdefault(row[key], []).append(row[members])
    return list(out.items())
