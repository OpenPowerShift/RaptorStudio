"""The Reference Manual has an entry for every command, and its facts match.

The entries are prose, written by hand in ``docs/reference/``.  These tests
hold the parts that can go stale without anyone noticing: a new command with
no entry, a shortcut or a tab that has changed, an option table that no
longer matches the parser, and an example that no longer parses.
"""
from __future__ import annotations

import functools
import importlib.util
import re
import shlex
import sys
from pathlib import Path
from types import ModuleType

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("mcp")          # its server's options are documented

from raptor.gui import command_table  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
REFERENCE = REPO / "docs" / "reference"


def _tool(name: str, folder: str = "new_docs/tools") -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        name, REPO / folder / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


gen_cli = _tool("gen_cli_reference")
gen_index = _tool("gen_reference_index")
build_content = _tool("build_content", "docs-site/tools")


def _anchor(command_id: str) -> str:
    return "cmd-" + re.sub(r"[._]", "-", command_id)


def _entries() -> dict[str, str]:
    """{anchor: heading and body} of every window command's entry."""
    out: dict[str, str] = {}
    for path in (REFERENCE / "commands").glob("*.adoc"):
        for m in gen_index.ENTRY_RE.finditer(path.read_text(encoding="utf-8")):
            assert m["anchor"] not in out, m["anchor"]
            out[m["anchor"]] = f"{m['title']}\n{m['body']}"
    return out


def test_every_window_command_has_an_entry():
    entries = _entries()
    missing = [c.id for c in command_table.COMMANDS
               if _anchor(c.id) not in entries]
    assert not missing, (
        "Add an entry in docs/reference/commands for: " + ", ".join(missing))
    known = {_anchor(c.id) for c in command_table.COMMANDS}
    gone = [a for a in entries if a.startswith("cmd-") and a not in known]
    assert not gone, "These commands no longer exist: " + ", ".join(gone)


def test_entries_state_the_label_and_the_shortcut():
    entries = _entries()
    wrong = []
    for command in command_table.COMMANDS:
        title, _, body = entries[_anchor(command.id)].partition("\n")
        label = command.text.replace("&", "")
        if title != label:
            wrong.append(f"{command.id}: titled {title!r}, shown as {label!r}")
        stated = re.search(r"^Shortcut:: (.+)$", body, re.M)
        for keys in (command.shortcut, *command.more_shortcuts):
            if keys and (stated is None or f"*{keys}*" not in stated[1]):
                wrong.append(f"{command.id}: shortcut {keys} is not stated")
    assert not wrong, "\n".join(wrong)


def test_entries_state_where_the_button_is():
    entries = _entries()
    wrong = []
    for page in command_table.LAYOUT:
        for group in page.groups:
            for item in group.items:
                command_id = getattr(item, "id", None)
                if command_id is None:
                    continue
                where = re.search(r"^Where:: (.+)$",
                                  entries[_anchor(command_id)], re.M)
                place = f"*{page.title} ▸ {group.title}*"
                if where is None or place not in where[1]:
                    wrong.append(f"{command_id}: {place}")
    assert not wrong, "Entries that do not name their place:\n" + "\n".join(wrong)


def test_every_raptor_command_has_an_up_to_date_option_table():
    generated = gen_cli.blocks()
    used: set[str] = set()
    for path in sorted((REFERENCE / "cli").glob("*.adoc")):
        text = path.read_text(encoding="utf-8")
        used |= set(gen_cli.keys_in(text))
        assert gen_cli.fill(text, generated) == text, (
            f"{path.name} is out of date: "
            "run python new_docs/tools/gen_cli_reference.py")
    assert set(generated) == used


def test_shared_option_groups_are_the_same_in_every_command():
    """The conventions chapter prints each shared group once, for all."""
    groups: dict[str, dict[str, list[str]]] = {}
    for key, (_prog, parser) in gen_cli.commands().items():
        for group in parser._action_groups:
            prefix = gen_cli.shared_group(group.title)
            if prefix:
                groups.setdefault(prefix, {})[key] = [
                    gen_cli._row(a) for a in group._group_actions
                    if "--hierarchy" not in a.option_strings]
    assert set(groups) == set(gen_cli.SHARED_GROUPS)
    for prefix, by_command in groups.items():
        rows = list(by_command.values())
        assert all(r == rows[0] for r in rows), (prefix, list(by_command))


@functools.cache
def _parser():
    from raptor.cli.main import build_parser
    return build_parser()


def _examples() -> list[str]:
    out = []
    for path in sorted((REFERENCE / "cli").glob("*.adoc")):
        text = gen_cli.BLOCK_RE.sub("", path.read_text(encoding="utf-8"))
        for block in re.findall(r"\[source,console\]\n----\n(.*?)\n----",
                                text, re.S):
            out += [line for line in block.splitlines()
                    if line.startswith("raptor ")]
    return out


@pytest.mark.parametrize("line", _examples())
def test_command_line_examples_parse(line: str):
    words = shlex.split(line.split(" > ", 1)[0])[1:]
    parser = _parser()
    if words[0] == "mcp":
        parser, words = gen_cli.commands()["mcp"][1], words[1:]
    parser.parse_args(words)              # exits on a wrong option


@pytest.mark.parametrize("name", gen_index.PAGES)
def test_the_index_lists_are_up_to_date(name: str):
    text = (REPO / "docs" / name).read_text(encoding="utf-8")
    assert gen_index.fill(text, gen_index.blocks()) == text, (
        f"docs/{name} is out of date: "
        "run python new_docs/tools/gen_reference_index.py")


def test_every_chapter_file_is_published():
    listed = {build_content.reference_source(module, stem)
              for module, stems in build_content.REFERENCE_MODULES.items()
              for stem in stems}
    found = {p.relative_to(REPO).as_posix() for p in REFERENCE.rglob("*.adoc")}
    assert found == listed
    assert set(gen_index.DIALOG_CHAPTERS) == set(
        build_content.REFERENCE_MODULES["reference-dialogs"])


def test_cross_references_inside_the_reference_resolve():
    pages = [*REFERENCE.rglob("*.adoc"), *(REPO / "docs").glob("*.adoc")]
    chapters = (REPO / "new_docs" / "chapters").glob("*.adoc")
    anchors: list[str] = []
    for path in (*pages, *chapters):
        anchors += re.findall(r"^\[\[([\w.-]+)\]\]$",
                              path.read_text(encoding="utf-8"), re.M)
    known = set(anchors)
    broken = [f"{path.name}: {target}" for path in pages
              for target in re.findall(r"<<([\w.-]+)(?:,[^>]*)?>>",
                                       path.read_text(encoding="utf-8"))
              if target not in known]
    assert not broken, "\n".join(broken)
    in_reference = [a for p in REFERENCE.rglob("*.adoc")
                    for a in re.findall(r"^\[\[([\w.-]+)\]\]$",
                                        p.read_text(encoding="utf-8"), re.M)]
    assert len(in_reference) == len(set(in_reference))
