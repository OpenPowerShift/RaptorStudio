#!/usr/bin/env python3
"""Fill the index tables of the reference guide.

``docs/command-index.adoc`` lists every window command and every ``raptor``
command, and ``docs/dialogs.adoc`` lists every dialog.  Both lists are read
from the chapters in ``docs/reference/``, so an index cannot miss an entry or
name one that has gone.  Run this after adding, renaming or rewording an
entry::

    python new_docs/tools/gen_reference_index.py

``tests/unit/test_reference_commands.py`` fails when a list is out of date.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import NamedTuple

REPO = Path(__file__).resolve().parents[2]
DOCS = REPO / "docs"
REFERENCE = DOCS / "reference"

BLOCK_RE = re.compile(
    r"^// BEGIN GENERATED (?P<key>[^\n]+)\n.*?^// END GENERATED (?P=key)$",
    re.M | re.S)

ENTRY_RE = re.compile(
    r"^\[\[(?P<anchor>[\w-]+)\]\]\n(?P<level>=+) (?P<title>[^\n]+)\n"
    r"(?P<body>.*?)(?=^\[\[|\Z)", re.M | re.S)


class Entry(NamedTuple):
    anchor: str
    title: str
    where: str
    summary: str
    chapter: str


def _summary(body: str) -> str:
    """The first sentence of an entry's prose."""
    for para in re.split(r"\n\s*\n", body):
        para = para.strip()
        if not para or para.startswith(("[", "//", "|", "=", "*See", ".")):
            continue
        text = " ".join(para.split())
        text = text.split(". ", 1)[0].rstrip(".:")
        return text.replace("|", "\\|") + "."
    return ""


def entries(path: Path, prefixes: tuple[str, ...]) -> list[Entry]:
    out = []
    text = path.read_text(encoding="utf-8")
    for m in ENTRY_RE.finditer(text):
        if not m["anchor"].startswith(prefixes):
            continue
        where = re.search(r"^Where:: (.+)$", m["body"], re.M)
        out.append(Entry(m["anchor"], m["title"], where[1] if where else "",
                         _summary(m["body"]), path.stem))
    return out


def gui_entries() -> list[Entry]:
    out = []
    for path in sorted((REFERENCE / "commands").glob("*.adoc")):
        out += entries(path, ("cmd-", "ctl-"))
    return sorted(out, key=lambda e: (e.title.casefold(), e.anchor))


def cli_entries() -> list[Entry]:
    out = []
    for path in sorted((REFERENCE / "cli").glob("*.adoc")):
        out += [e for e in entries(path, ("cli-",))
                if e.title.startswith("raptor ")]
    return sorted(out, key=lambda e: e.title)


def _table(rows: list[str], head: str, cols: str) -> str:
    return "\n".join([f'[cols="{cols}",options="header"]', "|===", head, "",
                      *rows, "|==="])


def _dialog_list() -> str:
    lines = []
    for name in DIALOG_CHAPTERS:
        text = (REFERENCE / "dialogs" / f"{name}.adoc").read_text(
            encoding="utf-8")
        found = [e for e in entries(REFERENCE / "dialogs" / f"{name}.adoc",
                                    ("dialog-",))]
        title = re.search(r"^= (.+)$", text, re.M)
        assert title is not None
        lines.append(f"{title[1]}::")
        lines.append(", ".join(f"<<{e.anchor},{e.title}>>" for e in found)
                     + ".")
    return "\n".join(lines)


#: Dialog chapters in reading order.
DIALOG_CHAPTERS = (
    "settings", "distributions-and-data", "pools-and-phases",
    "files-and-versions", "export-and-print", "studies",
    "precision-sweep-compare", "debugger", "editing-and-finding")


def blocks() -> dict[str, str]:
    gui = [f"|<<{e.anchor},{e.title}>> |{e.where} |{e.summary}"
           for e in gui_entries()]
    cli = [f"|<<{e.anchor},`{e.title}`>> |{e.summary}" for e in cli_entries()]
    return {
        "window-commands": _table(
            gui, "|Command |Where |What it does", "2,3,5"),
        "raptor-commands": _table(cli, "|Command |What it does", "2,5"),
        "dialog-list": _dialog_list(),
    }


def fill(text: str, generated: dict[str, str]) -> str:
    return BLOCK_RE.sub(
        lambda m: (f"// BEGIN GENERATED {m['key']}\n{generated[m['key']]}\n"
                   f"// END GENERATED {m['key']}"), text)


PAGES = ("command-index.adoc", "dialogs.adoc")


def main() -> int:
    generated = blocks()
    for name in PAGES:
        path = DOCS / name
        path.write_text(fill(path.read_text(encoding="utf-8"), generated),
                        encoding="utf-8")
        print("filled", path.relative_to(REPO))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
