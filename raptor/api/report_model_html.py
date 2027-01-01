"""The report's chapters about the model: its basis, each level with its
diagram, elements and results, and every input (`raptor.api.model_record`).
"""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Any

from raptor.api.model_record import HOME, Level, ModelRecord, exact
from raptor.api.report_links import anchor, e, grouped, link, link_tokens
from raptor.api.tables import INPUTS, Table

TableHtml = Callable[[Table], str]
#: Names shown of the elements that share one thing; the rest are counted
#: (the elements table says which set each of them uses).
MEMBERS_SHOWN = 24


def _members(refs: Sequence[str], names: dict[str, str]) -> str:
    shown = ", ".join(link(r, names.get(r, r)) for r in refs[:MEMBERS_SHOWN])
    more = len(refs) - MEMBERS_SHOWN
    return shown + (f" and {more:,} more" if more > 0 else "")


def basis(record: ModelRecord, tables: dict[str, Table],
          table_html: TableHtml, *, has_inputs: bool) -> str:
    out = [table_html(tables[k]) for k in ("model.settings", "model.rates")
           if k in tables]
    if "model.open_items" in tables:
        out.append(_open_items(record, tables["model.open_items"],
                               has_inputs))
    return "".join(out)


def _open_items(record: ModelRecord, table: Table, has_inputs: bool) -> str:
    """What is not settled, as a list of links: each text is printed once,
    with its rate or under Comments and notes."""
    names = {el.ref: el.name for el in record.elements}
    by_reason: dict[str, list[str]] = {}
    for ref, why, _text in table.rows:
        by_reason.setdefault(str(why), []).append(str(ref))
    where = ("The text of each is with the rate, or in Comments and notes."
             if has_inputs else "The text of each rate is in the table above.")
    out = [f'<div class="table-block"><h3>{e(table.title)}</h3>',
           *(f"<p>{e(n)}</p>" for n in table.notes), f"<p>{where}</p>"]
    for why, refs in by_reason.items():
        links = ", ".join(link(r, names.get(r, r))
                          for r in dict.fromkeys(refs))
        out.append(f"<h4>{e(why)} ({len(set(refs)):,})</h4><p>{links}</p>")
    return "".join(out) + "</div>"


def comment_html(text: str) -> str:
    """A comment as the Inspector shows it: the file writes ~ for the end of
    a line, and the text is Markdown with bold words and lists."""
    lines: list[str] = []
    for line in text.replace("~", "\n").splitlines():
        words = line.strip()
        if line.startswith("  ") and words and lines:
            lines[-1] += " " + words        # a long line goes on
        elif words:
            lines.append(f"• {words[2:]}" if words.startswith("- ") else words)
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>",
                  "<br>".join(e(x) for x in lines))


def inputs(record: ModelRecord, tables: dict[str, Table],
           table_html: TableHtml) -> str:
    """Every input: what an element is, then what its input set says, then
    how the elements are joined, and the defaults for the rest."""
    names = {el.ref: el.name for el in record.elements}
    out = ["<p>Together with the settings and the rates, these tables hold "
           "the whole model. An element has its input set, and the defaults "
           "for everything that the set does not name.</p>"]
    for key in ("model.levels", "model.elements"):
        if key in tables:
            out.append(table_html(tables[key]))
    if "model.inputs" in tables:
        out.append(_sets(record, tables["model.inputs"], names))
    for key in ("model.links", "model.spare_pools", "model.resources",
                "model.triggers", "model.phases"):
        if key in tables:
            out.append(table_html(tables[key]))
    if "model.notes" in tables:
        out.append(_notes(tables["model.notes"]))
    if "model.defaults" in tables:
        out.append(_defaults(tables["model.defaults"]))
    return "".join(out)


def _sets(record: ModelRecord, table: Table, names: dict[str, str]) -> str:
    users: dict[str, list[str]] = {}
    for element in record.elements:
        users.setdefault(element.input_set, []).append(element.ref)
    at = {h: i for i, h in enumerate(table.headers)}
    rows: dict[str, list[list[Any]]] = {}
    for row in table.rows:
        rows.setdefault(row[0], []).append(row)
    out = [f"<h3>{e(table.title)}</h3>",
           *(f"<p>{e(n)}</p>" for n in table.notes), '<div class="sets">']
    for name, items in rows.items():
        who = users.get(name, [])
        kind = str(items[0][at["Kind"]])
        free = [r for r in items if r[at["Value"]] == 0 and not
                r[at["Calculated from"]] and "cost" in r[at["Setting"]].lower()]
        body = [_pair(r[at["Setting"]], r[at["Value"]], r[at["Unit"]],
                      r[at["Calculated from"]]) for r in items
                if r not in free or len(free) < 3]
        if len(free) > 2:       # a dozen rows of 0 hide the costs there are
            body.append(f'<tr><th>Costs that are 0</th><td>'
                        f'{e(", ".join(r[at["Setting"]] for r in free))}'
                        "</td></tr>")
        count = f"{len(who):,} {kind.lower()}{'s' if len(who) != 1 else ''}"
        if kind == "Hierarchy" and len(who) != 1:
            count = f"{len(who):,} hierarchies"
        out.append(
            f'<div class="set" id="{anchor(name)}"><h4>{e(name)} · {count}</h4>'
            f'<p class="members">{_members(who, names)}</p>'
            f'<table class="pairs">{"".join(body)}</table></div>')
    out.append("</div>")
    return "".join(out)


def _pair(label: Any, value: Any, unit: Any, source: str = "") -> str:
    return (f"<tr><th>{e(label)}</th><td>{link_tokens(exact(value))}"
            + (f" {e(unit)}" if unit else "")
            + (f'<div class="source">{link_tokens(source)}</div>'
               if source else "") + "</td></tr>")


def _defaults(table: Table) -> str:
    rows: dict[str, list[str]] = {}
    for kind, label, value, unit, _field in table.rows:
        rows.setdefault(kind, []).append(_pair(label, value, unit))
    return (f"<h3>{e(table.title)}</h3><p>{e(table.notes[0])}</p>"
            '<div class="sets">' + "".join(
                f'<div><h4>{e(kind)}</h4><table class="pairs">'
                f'{"".join(items)}</table></div>'
                for kind, items in rows.items()) + "</div>")


def _notes(table: Table) -> str:
    """Comments and the diagram's notes, a text that many elements share
    printed once."""
    about = table.headers.index("About")
    ref, text = about + 1, table.headers.index("Text")
    pairs = [[row[text], (row[about], row[ref])] for row in table.rows]
    body = []
    for words, who in grouped(pairs, 0, 1):
        who = list(dict.fromkeys(who))
        shown = ", ".join(
            link(str(r), str(n) or str(r)) if r and r != HOME else e(n or r)
            for n, r in who[:MEMBERS_SHOWN])
        if len(who) > MEMBERS_SHOWN:
            shown += f" and {len(who) - MEMBERS_SHOWN:,} more"
        body.append(f'<tr><td class="l">{shown}</td><td class="l text">'
                    f"{comment_html(str(words))}</td></tr>")
    return (f'<div class="table-block"><h3>{e(table.title)}</h3><table '
            'class="notes"><thead><tr><th class="l">About</th><th class="l">'
            f'Text</th></tr></thead><tbody>{"".join(body)}</tbody></table></div>')


def _path(record: ModelRecord, level: Level) -> str:
    """Where a level is: Home ▸ Station_01 ▸ Inverter."""
    parents = {el.id: el.parent for el in record.elements if el.ref[0] == "H"}
    names = {lv.id: lv.name for lv in record.levels}
    steps, number, seen = [], level.id, set()
    while number and number not in seen:
        seen.add(number)
        steps.append(names.get(number, ""))
        number = parents.get(number, 0)
    return " ▸ ".join([HOME, *reversed(steps)])


def levels(record: ModelRecord, tables: dict[str, Table],
           figures: dict[int, str], table_html: TableHtml) -> str:
    """Each level: its diagram, its elements with their inputs and results,
    and the levels that are built in the same way."""
    rows = {}
    heads: dict[str, list[str]] = {}
    for key, letter in (("model.elements", "BNE"), ("model.levels", "H")):
        table = tables.get(key)
        for row in (table.rows if table else []):
            rows[row[0]] = dict(zip(table.headers, row)) if table else {}
        heads[letter] = table.headers if table else []
    results = [h for h in dict.fromkeys([*heads["BNE"], *heads["H"]])
               if h not in _NOT_RESULTS]
    out = []
    for level in record.level_to_draw():
        depth = min(level.depth, 4)
        out.append(
            '<div class="level">'
            # the levels like it lead here too
            + "".join(f'<span id="level-{lv.ref.lower()}"></span>'
                      for lv in record.like(level))
            + f'<h3 class="depth{depth}" '
            f'id="level-{level.ref.lower()}">{e(level.name)}</h3>'
            + (f'<p class="path">{e(_path(record, level))}</p>'
               if level.id else "")
            + figures.get(level.id, ""))
        found = [rows[el.ref] for el in level.elements if el.ref in rows
                 and (el.kind not in ("In", "Out", "Start", "End"))]
        if found:
            out.append(_listing("Elements", found, [
                "Ref", "Name", "Kind", "Input set", "Inputs"], results,
                table_html))
        same = [rows[lv.ref] for lv in record.like(level) if lv.ref in rows]
        if same:
            out.append(_listing(
                "Hierarchies built in the same way", same,
                ["Ref", "Name", "Inside", "Inside ref"], results, table_html))
        out.append("</div>")
    return "".join(out)


_NOT_RESULTS = frozenset({
    "Ref", "Name", "Kind", "Level", "Level ref", "Input set", "Inputs",
    "Failure stream", "Repair stream", "x", "y", "Inside", "Inside ref",
    "Holds", "Built like", "In node", "Out node"})


def _listing(title: str, rows: list[dict[str, Any]], heads: list[str],
             results: list[str], table_html: TableHtml) -> str:
    used = [*heads, *(h for h in results
                      if any(r.get(h, "") != "" for r in rows))]
    cells = [[r.get(h, r.get("Holds", "") if h == "Inputs" else
                    "Hierarchy" if h == "Kind" else "") for h in used]
             for r in rows]
    return table_html(Table("model.listing", title, INPUTS, used, cells,
                            text_cols=set(range(len(heads)))))
