#!/usr/bin/env python3
"""Check that the MCP docs name only real tools, and miss none.

The tool catalogue lives in two hand-written places and one generated one:

* `docs/MCP.md`, the MCP server guide (install, concepts, task guides),
  must mention every tool the server registers, so a new tool cannot be
  added without a line of documentation;
* `new_docs/chapters/ch16-mcp.adoc`, the User Guide chapter, shows real
  tool calls in its listings (``name(arg=..., ...)``). Every call it shows
  must name a live tool, so a renamed or removed tool cannot leave a
  recipe that no longer works;
* `docs/MCP-reference.md` is generated from the live server
  (`tools/gen_mcp_reference.py`, checked by its own test).

The "N tools" figures quoted in the chapter and in the guide must match the
live count.  Nothing gated these once, and the chapter said "32 tools" in
one paragraph and "42" in another for a long time.

This is the docs-side counterpart of
`test_manual_reference_matches_live_gui`, which does the same job for the
GUI's control list in `docs/manual-reference.adoc`.

Run directly for a report, or let `tests/unit/test_docs_quality_gates.py`
call `main()`.
"""
from __future__ import annotations

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CH16 = os.path.join(ROOT, "new_docs", "chapters", "ch16-mcp.adoc")
GUIDE = os.path.join(ROOT, "docs", "MCP.md")

#: Inline code spans that start with a bare identifier, e.g. `add_block` or
#: `simulate(model_id, num_runs)`.
_TOOL_SPAN = re.compile(r"`([a-z][a-z0-9_]*)")
#: A tool call at the start of a listing line: `start_run(model_id=...`.
_CALL = re.compile(r"^\s*([a-z][a-z0-9_]*)\(")
#: "the server has 111 tools" / "111 including ..."
_COUNT = re.compile(r"\b(\d+)\s+(?:tools?\b|including\b)")

#: `render_diagram` is not registered when the server runs with
#: `--no-render`, so a page may legitimately quote either count.
_OPTIONAL_TOOLS = 1


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def chapter_text() -> str:
    return _read(CH16)


def guide_text() -> str:
    return _read(GUIDE)


def live_tool_names() -> set[str]:
    """Every tool name the MCP server registers.

    Read from the server's tool manager rather than `list_tools()`: the
    public one is async, and this check is synchronous (and is called from
    a plain pytest test, not the event loop).  Importing the tool modules
    is what registers them, so import every ``raptor.mcp.tools_*`` module
    first.  They are found, not listed: a hand-kept list missed
    `tools_library` and undercounted the server by six tools.
    """
    import importlib
    import pkgutil

    import raptor.mcp
    for info in pkgutil.iter_modules(raptor.mcp.__path__):
        if info.name.startswith("tools_"):
            importlib.import_module(f"raptor.mcp.{info.name}")
    from raptor.mcp.server import mcp
    return set(mcp._tool_manager._tools)


def mentioned_names(text: str) -> set[str]:
    """Every identifier a page starts an inline code span with.

    No attempt is made to tell a tool name from a field name: for "is this
    live tool documented?" a tool name is unambiguous, so a plain code-span
    match is exact.  The reverse direction cannot be made reliable for
    prose (a page legitimately writes `model_id` and `num_runs` in
    backticks), so it is checked only for the calls a listing shows.
    """
    return set(_TOOL_SPAN.findall(text))


def listing_calls(text: str) -> list[tuple[int, str]]:
    """``(line number, name)`` of every tool call in the chapter's listings.

    A listing is a block between two ``----`` lines; a call is a line that
    starts with ``name(``.  The chapter writes its tool calls this way and
    its results without it.
    """
    calls: list[tuple[int, str]] = []
    inside = False
    for number, line in enumerate(text.splitlines(), 1):
        if line.strip() == "----":
            inside = not inside
            continue
        if inside:
            match = _CALL.match(line)
            if match:
                calls.append((number, match.group(1)))
    return calls


def quoted_counts(text: str) -> list[int]:
    """Every "N tools" figure quoted on a page."""
    return [int(m) for m in _COUNT.findall(text)]


def main() -> int:
    live = live_tool_names()
    chapter = chapter_text()
    guide = guide_text()
    problems: list[str] = []

    undocumented = sorted(live - mentioned_names(guide))
    if undocumented:
        problems.append(
            f"{len(undocumented)} live tool(s) are not mentioned in "
            f"docs/MCP.md: {', '.join(undocumented)}")

    calls = listing_calls(chapter)
    unknown = [(n, name) for n, name in calls if name not in live]
    if unknown:
        problems.append(
            "ch16-mcp.adoc shows calls to tools the server does not have: "
            + ", ".join(f"{name} (line {n})" for n, name in unknown))
    if not calls:
        problems.append("ch16-mcp.adoc shows no tool calls; the listing "
                        "pattern `name(arg=...)` no longer matches")

    for label, text in (("ch16-mcp.adoc", chapter), ("docs/MCP.md", guide)):
        counts = quoted_counts(text)
        stale = [c for c in counts if abs(c - len(live)) > _OPTIONAL_TOOLS]
        if stale:
            problems.append(
                f"{label} quotes tool count(s) {sorted(set(stale))} but "
                f"the server registers {len(live)} "
                f"({sorted(counts)} found in the text)")

    if problems:
        print("check_tools: FAILED")
        for p in problems:
            print(f"  - {p}")
        print("  Fix the page, or document the tool in docs/MCP.md.")
        return 1

    print(f"check_tools: OK ({len(live)} live tools, all in docs/MCP.md; "
          f"{len(calls)} tool calls in ch16-mcp.adoc, all live)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
