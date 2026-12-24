#!/usr/bin/env python3
"""Fill the option tables of the command-line reference.

The chapters in ``docs/reference/cli/`` are written by hand, except for the
blocks between ``// BEGIN GENERATED key`` and ``// END GENERATED key``.  Those
come from the argument parser, so a table cannot list an option that does not
exist or miss one that does.  Run this after changing a command's options::

    python new_docs/tools/gen_cli_reference.py

``tests/unit/test_reference_commands.py`` fails when a block is out of date or
a command has no block.
"""
from __future__ import annotations

import argparse
import functools
import re
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

CLI_DOCS = REPO / "docs" / "reference" / "cli"

BLOCK_RE = re.compile(
    r"^// BEGIN GENERATED (?P<key>[^\n]+)\n.*?^// END GENERATED (?P=key)$",
    re.M | re.S)

#: Option groups that several commands share: parser title prefix -> (anchor,
#: link text). They are printed once, in the conventions chapter.
SHARED_GROUPS = {
    "run control": ("cli-run-control", "Run control options"),
    "changing parameters": ("cli-changing-parameters",
                            "Options that change parameters"),
    "isolated hierarchy": ("cli-isolated",
                           "Options for one hierarchy on its own"),
}

HEAD = '[cols="2,4",options="header"]\n|==='


def _cell(text: str) -> str:
    """Plain help text as an AsciiDoc table cell."""
    text = " ".join(str(text).split())
    # A word with characters AsciiDoc would read as markup is shown as code.
    text = re.sub(r"(?<![\w`'\">])(--?[a-z][\w-]*)(?![\w`])", r"`\1`", text)
    text = text.replace("'`", "`").replace("`'", "`")
    text = re.sub(r"\{([\w-]+)\}", r"\\{\1}", text)     # not an attribute
    text = text.replace("|", "\\|").replace("<", "&lt;")
    # A list of literal values keeps its case; prose starts with a capital.
    if re.match(r"[\w-]+( ?\\\||,|: )", text):
        return text
    return text[:1].upper() + text[1:]


def _sentence(text: str) -> str:
    return text if not text or text[-1] in ".?!" else text + "."


def subparsers(parser: argparse.ArgumentParser) -> dict[str, Any]:
    for action in parser._actions:                     # noqa: SLF001
        if isinstance(getattr(action, "choices", None), dict):
            return dict(action.choices)
    return {}


def _visible(actions: list[Any]) -> list[Any]:
    return [a for a in actions
            if a.help != argparse.SUPPRESS
            and not isinstance(a, argparse._HelpAction)            # noqa: SLF001
            and not isinstance(getattr(a, "choices", None), dict)]


def _metavar(action: Any) -> str:
    if action.metavar:
        return str(action.metavar)
    if action.nargs == 0:
        return ""
    if action.choices:
        return "|".join(str(c) for c in action.choices)
    return action.dest.upper()


def _name(action: Any) -> str:
    value = _metavar(action)
    if action.option_strings:
        names = "`, `".join(action.option_strings)
        cell = f"`{names}`" + (f" `{value}`" if value else "")
    else:
        cell = f"`{value or action.dest}`"
    return cell.replace("|", "\\|").replace("{", "\\{")


def _row(action: Any) -> str:
    text = (action.help or "").replace("%(default)s", str(action.default))
    text = text.replace("%(prog)s", "raptor").replace("%%", "%")
    text = _sentence(_cell(text))
    if (action.choices and action.metavar
            and str(next(iter(action.choices))) not in text):
        text += " One of: " + ", ".join(str(c) for c in action.choices) + "."
    if action.option_strings and action.required:
        text = ("Required. " + text).strip()
    if not action.option_strings and not text:
        text = POSITIONAL.get(str(_metavar(action)), "")
    if action.nargs in ("+", "*") and not action.option_strings:
        text = (text + " You can give more than one.").strip()
    elif isinstance(action, argparse._AppendAction):              # noqa: SLF001
        if "repeat" not in text:
            text = (text + " You can repeat it.").strip()
    return f"|{_name(action)} |{text}"


#: What an unexplained positional argument is.
POSITIONAL = {
    "MODEL": "The model file (`.rbds`, `.rbdz` or `.rbd`).",
    "FILE": "The library file.",
    "PART": "The part's name or id.",
    "PATH": "The field to read, as a set path.",
    "PATH=VALUE": "The field to change and its new value, as a set path.",
    "ELEMENT": "The element's name, or a selector such as `Block:3`.",
    "TAG": "The tag's name.",
    "NEW": "The new name.",
    "OUTPUT": "The file to write.",
    "IN": "The file to read.",
    "OUT": "The file to write. Its extension decides the format.",
    "TOPIC_OR_COMMAND": "A command, or `set-paths`, `formats` or `exit-codes`.",
    "RUN-ID": "The id that `raptor run` printed.",
    "KEY": "The setting's name, as `raptor config list` prints it.",
    "VALUE": "The new value, for `set`.",
    "list|get|set|unset|path": "What to do.",
    "bash|zsh|fish": "The shell to print a script for.",
}


def _table(actions: list[Any], heading: str) -> list[str]:
    head = HEAD + f"\n|{heading} |What it does\n"
    return [head, *(_row(a) for a in actions), "|===", ""]


def shared_group(title: str | None) -> str | None:
    for prefix in SHARED_GROUPS:
        if (title or "").lower().startswith(prefix):
            return prefix
    return None


def _synopsis(prog: str, parser: argparse.ArgumentParser) -> str:
    """``raptor run [options] MODEL``: the required options and the
    arguments; the table has the rest."""
    actions = _visible(parser._actions)                # noqa: SLF001
    words = [prog]
    for a in actions:
        if a.option_strings and a.required:
            words.append(f"{a.option_strings[-1]} {_metavar(a)}")
    if any(a.option_strings and not a.required for a in actions):
        words.append("[options]")
    for a in actions:
        if a.option_strings:
            continue
        name = _metavar(a)
        if a.nargs == "+":
            name = f"{name}..."
        elif a.nargs in ("?", "*"):
            name = f"[{name}{'...' if a.nargs == '*' else ''}]"
        words.append(name)
    return " ".join(words)


def command_block(prog: str, parser: argparse.ArgumentParser) -> str:
    out = ["[source,console]", "----", _synopsis(prog, parser), "----", ""]
    args = [a for a in _visible(parser._actions)       # noqa: SLF001
            if not a.option_strings]
    if args:
        out += _table(args, "Argument")
    linked = []
    for group in parser._action_groups:                # noqa: SLF001
        actions = [a for a in _visible(group._group_actions)       # noqa: SLF001
                   if a.option_strings]
        if not actions:
            continue
        shared = shared_group(group.title)
        if shared:
            linked.append(SHARED_GROUPS[shared])
            named = [a for a in actions if "--hierarchy" in a.option_strings]
            if named:                   # the shared table leaves it out
                out += _table(named, "Option")
            continue
        out += _table(actions, "Option")
    if linked:
        out.append("It also takes these shared options: "
                   + "; ".join(f"<<{a},{t}>>" for a, t in linked) + ".")
        out.append("")
    return "\n".join(out).rstrip()


@functools.cache
def commands() -> dict[str, tuple[str, argparse.ArgumentParser]]:
    """{"run": (synopsis program, parser), "tags list": ...} for every
    command, a command with actions being replaced by its actions."""
    from raptor.cli.main import build_parser
    out: dict[str, tuple[str, argparse.ArgumentParser]] = {}
    seen: set[int] = set()
    for name, parser in subparsers(build_parser()).items():
        if id(parser) in seen:          # an alias
            continue
        seen.add(id(parser))
        if name == "mcp":
            # `raptor mcp` hands its options to the server's own parser.
            from raptor.mcp.server import _build_parser
            parser = _build_parser()
        actions = subparsers(parser)
        if not actions:
            out[name] = (f"raptor {name}", parser)
            continue
        lead = [_metavar(a) for a in _visible(parser._actions)     # noqa: SLF001
                if not a.option_strings]
        prog = " ".join(["raptor", name, *lead])
        for action, child in actions.items():
            out[f"{name} {action}"] = (f"{prog} {action}", child)
    return out


def _global_block() -> str:
    from raptor.cli.main import build_parser
    rows = [a for a in _visible(build_parser()._actions)           # noqa: SLF001
            if a.option_strings]
    return "\n".join(_table(rows, "Option")).rstrip()


def _shared_block(prefix: str) -> str:
    """The group's options. Commands that share it must agree on them."""
    for _prog, parser in commands().values():
        for group in parser._action_groups:            # noqa: SLF001
            if shared_group(group.title) == prefix:
                actions = [a for a in _visible(group._group_actions)  # noqa: SLF001
                           if a.option_strings]
                if prefix == "isolated hierarchy":
                    # `run` names the hierarchy in this group, `extract`
                    # among its own options.
                    actions = [a for a in actions
                               if "--hierarchy" not in a.option_strings]
                return "\n".join(_table(actions, "Option")).rstrip()
    raise KeyError(prefix)


def _pairs(head: str, rows: list[tuple[str, str]]) -> str:
    lines = [HEAD, head, ""]
    lines += [f"|`{k}` |{_sentence(_cell(v))}" for k, v in rows]
    return "\n".join([*lines, "|==="])


@functools.cache
def blocks() -> dict[str, str]:
    """{key: AsciiDoc} for every generated block."""
    from raptor.api.analyse import FEV_SCRIPT_ACTIONS
    from raptor.cli import exitcodes
    from raptor.cli.manpages import ENVIRONMENT
    out = {key: command_block(prog, parser)
           for key, (prog, parser) in commands().items()}
    out["global"] = _global_block()
    for prefix in SHARED_GROUPS:
        out[f"group:{prefix}"] = _shared_block(prefix)
    out["exit-codes"] = _pairs(
        "|Code |Meaning",
        [(str(c), t) for c, t in sorted(exitcodes.DESCRIPTIONS.items())])
    out["environment"] = _pairs("|Variable |What it does", list(ENVIRONMENT))
    out["fev-actions"] = _pairs("|Action |What it does",
                                list(FEV_SCRIPT_ACTIONS.items()))
    return out


def fill(text: str, generated: dict[str, str]) -> str:
    def repl(match: re.Match[str]) -> str:
        key = match.group("key")
        return (f"// BEGIN GENERATED {key}\n{generated[key]}\n"
                f"// END GENERATED {key}")
    return BLOCK_RE.sub(repl, text)


def keys_in(text: str) -> list[str]:
    return [m.group("key") for m in BLOCK_RE.finditer(text)]


def main() -> int:
    generated = blocks()
    used: set[str] = set()
    for path in sorted(CLI_DOCS.glob("*.adoc")):
        text = path.read_text(encoding="utf-8")
        used |= set(keys_in(text))
        path.write_text(fill(text, generated), encoding="utf-8")
    missing = sorted(set(generated) - used)
    if missing:
        print("no entry in docs/reference/cli for: " + ", ".join(missing),
              file=sys.stderr)
        return 1
    print(f"filled {len(used)} blocks in {CLI_DOCS.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
