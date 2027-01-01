"""Run some blocks of capture_screens.py, not all 40, and split them into shards.

capture_screens.py is one long script: a preamble (the window, the patched
dialogs, the helpers), then numbered blocks ("# 77-82. ch-drivers: ..."),
then the --check epilogue. A full run takes well over an hour, and the
wind-farm blocks run 1,000-trial simulations. This tool runs only the
blocks you name, so a chapter's pictures can be recaptured on their own,
locally or in the on-demand CI job (.github/workflows/screenshots.yml),
which spreads the blocks over several runners.

A *group* is a block plus the blocks after it that open no model of their
own (block 7 works on the Turbine1 that block 6 loaded): the smallest
unit that can run without the blocks before it. Each group runs in a
window of its own: the preamble, the opening group (the start page and
the empty window, which set the docks and tabs every later block
expects), the functions and imports defined before the group, the
group, the epilogue. So a group's pictures are the same whatever else
runs, here or on another runner; a full capture_screens.py run, one
window for all 40 blocks, can differ (a block's Advisor tab stays for
the blocks after it). `--lint` checks that no group reads a
variable that only an earlier group sets.

With --check the pictures go to $RAPTOR_CAPTURE_OUT (or a temporary
folder) and are compared with the committed ones; without it they
overwrite new_docs/images.

    capture_blocks.py --list                 the groups, with their blocks
    capture_blocks.py 77-82 83-86            run the groups holding these blocks
    capture_blocks.py all --shard 2/6        run the second sixth of all groups
    capture_blocks.py 71 --check             compare instead of writing
    capture_blocks.py --plan all --shards 6  the CI matrix, as JSON

Blocks are named by their header's numbers ("77-82", or any one number in
the range, "79"). The pictures go to new_docs/images (or, with --check, to
a temporary folder that is compared with the committed pictures).
"""
from __future__ import annotations

import argparse
import ast
import builtins
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPT = os.path.join(HERE, "capture_screens.py")

_HEADER = re.compile(r"^# (\d+)(?:-(\d+))?\. ")
# A block that opens a model before its first picture starts afresh; one
# that does not works on what the block before it left on screen (block 7
# shoots the Data Tables of the Turbine1 that block 6 loaded, and only then
# opens WindFarm1).
_LOADS = re.compile(r"\b(load|load_rbd|load_rbds|_load_into_app|_open_file)\(")
_SHOTS = re.compile(r"\b(shot|_dialog_shot|_shot_\w*)\(")


def _starts_afresh(text: str) -> bool:
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    loads, shots = _LOADS.search(code), _SHOTS.search(code)
    return bool(loads) and (not shots or loads.start() < shots.start())


class Block:
    def __init__(self, first: int, last: int, start: int, title: str):
        self.first, self.last, self.start, self.title = first, last, start, title
        self.end = start                 # last line, set by `parse`

    @property
    def name(self) -> str:
        return str(self.first) if self.first == self.last else f"{self.first}-{self.last}"

    def holds(self, number: int) -> bool:
        return self.first <= number <= self.last


def parse(lines: list[str]) -> tuple[int, int, list[Block]]:
    """(end of the preamble, start of the epilogue, the blocks), as 1-based
    line numbers. A header whose one number falls inside the block before
    it ("# 34." inside "# 34-36.") is part of that block."""
    epilogue = max(i for i, line in enumerate(lines, 1) if line.startswith("if CHECK:"))
    blocks: list[Block] = []
    for number, line in enumerate(lines, 1):
        if number >= epilogue:
            break
        match = _HEADER.match(line)
        if not match:
            continue
        first = int(match.group(1))
        last = int(match.group(2) or first)
        if blocks and match.group(2) is None and blocks[-1].holds(first):
            continue
        blocks.append(Block(first, last, number, line[2:].strip()))
    for block, after in zip(blocks, blocks[1:] + [None], strict=True):
        block.end = (after.start if after else epilogue) - 1
    return blocks[0].start - 1, epilogue, blocks


def groups(lines: list[str], blocks: list[Block]) -> list[list[Block]]:
    out: list[list[Block]] = []
    for block in blocks:
        text = "".join(lines[block.start - 1:block.end])
        if out and not _starts_afresh(text):
            out[-1].append(block)
        else:
            out.append([block])
    return out


def _definitions(source: str) -> list[ast.stmt]:
    """The top-level functions, classes and imports of `source`."""
    return [node for node in ast.parse(source).body
            if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom))]


def build(lines: list[str], group: list[Block], preamble_end: int,
          epilogue: int, check: bool) -> str:
    """The script for one group: preamble, earlier definitions, its blocks,
    the epilogue."""
    return build_many(lines, [group], preamble_end, epilogue, check)


def build_many(lines: list[str], chosen: list[list[Block]], preamble_end: int,
               epilogue: int, check: bool) -> str:
    """One script for several groups, in script order, in one window: the
    preamble, the definitions made before each group, the groups, the
    epilogue. The first group should be the first of the script (the start
    page, then the empty window): it sets the docks and tabs that every
    later block takes for granted, which a lone group does not get."""
    chosen = sorted(chosen, key=lambda g: g[0].start)
    preamble = "".join(lines[:preamble_end])
    pieces = []
    done = preamble_end
    for group in chosen:
        earlier = "".join(lines[done:group[0].start - 1])
        pieces.append((earlier, "".join(lines[group[0].start - 1:group[-1].end])))
        done = group[-1].end
    helpers_parts = []
    for earlier, _body in pieces:
        try:
            defs = _definitions(earlier)
        except SyntaxError:
            defs = []
        helpers_parts.append("\n\n".join(ast.get_source_segment(earlier, node) or ""
                                          for node in defs))
    tail = "".join(lines[epilogue - 1:])
    preamble = preamble.replace(
        "ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))",
        f"ROOT = {ROOT!r}")
    if check:
        preamble = preamble.replace('CHECK = "--check" in sys.argv[1:]', "CHECK = True")
    out = preamble
    for helpers, (_earlier, body) in zip(helpers_parts, pieces, strict=True):
        out += ("\n# --- helpers defined before this group ---\n" + helpers
                + "\n\n# --- group ---\n" + body + "\n")
    return out + tail


def unresolved(script: str) -> set[str]:
    """Names the script reads at module level, or in its functions, that
    nothing in it binds: a group that leans on a variable an earlier group
    set (and so cannot run alone)."""
    tree = ast.parse(script)
    bound = set(dir(builtins)) | {"__file__", "__name__"}
    used: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            (bound if isinstance(node.ctx, (ast.Store, ast.Del)) else used).add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bound.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bound.update(node.names)
    return used - bound


def select(all_groups: list[list[Block]], names: list[str]) -> list[list[Block]]:
    if not names or names == ["all"]:
        return list(all_groups)
    chosen: list[list[Block]] = []
    for name in names:
        first = int(name.split("-")[0])
        # The exact name first: ranges can overlap ("28-31" and "30-32"), and
        # the CI matrix names every group by its first block.
        group = (next((g for g in all_groups if any(b.name == name for b in g)), None)
                 or next((g for g in all_groups if any(b.holds(first) for b in g)), None))
        if group is None:
            raise SystemExit(f"capture_blocks.py: no block {name}; see --list")
        if group not in chosen:
            chosen.append(group)
    return chosen


def shard(chosen: list[list[Block]], k: int, n: int) -> list[list[Block]]:
    """Every n-th group from the k-th, in script order: neighbouring groups
    (a chapter's heavy runs) land on different runners."""
    return [g for i, g in enumerate(chosen) if i % n == k - 1]


def _label(group: list[Block]) -> str:
    return "+".join(b.name for b in group)


def run_groups(lines: list[str], all_groups: list[list[Block]], chosen: list[list[Block]],
               preamble_end: int, epilogue: int, check: bool) -> int:
    """Run each chosen group in a window of its own; 1 if any failed."""
    # Each group runs in a window of its own, after the opening group (the
    # start page, then the empty window), which sets the docks and tabs
    # every later block takes for granted. Not one window for the shard:
    # a block leaves things behind (ch-dependency's Advisor tab stays
    # beside the Inspector), so a picture would depend on which groups
    # shared its runner.
    opening = all_groups[0]
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen",
           "PYTHONPATH": ROOT + os.pathsep + os.environ.get("PYTHONPATH", "")}
    failed = []
    for group in chosen:
        run = [group] if group is opening else [opening, group]
        script = build_many(lines, run, preamble_end, epilogue, check)
        with tempfile.TemporaryDirectory(prefix="raptor-capture-block-") as folder:
            path = os.path.join(folder, "capture_group.py")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(script)
            print(f"== {_label(group)}: {group[0].title[:70]}", flush=True)
            if subprocess.run([sys.executable, path], cwd=ROOT, env=env,
                              check=False).returncode:
                failed.append(_label(group))
    if failed:
        # with --check, a group whose pictures differ fails too
        print(f"capture_blocks.py: failed or changed: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("blocks", nargs="*", help="block numbers, or all")
    parser.add_argument("--list", action="store_true", help="show the groups and stop")
    parser.add_argument("--plan", action="store_true",
                        help="print the CI matrix for the chosen blocks as JSON")
    parser.add_argument("--shards", type=int, default=4, help="runners for --plan")
    parser.add_argument("--shard", metavar="K/N", help="run only shard K of N")
    parser.add_argument("--check", action="store_true",
                        help="compare with the committed pictures; write nothing")
    parser.add_argument("--lint", action="store_true",
                        help="check that every group can run alone, and stop")
    args = parser.parse_args(argv)

    with open(SCRIPT, encoding="utf-8") as handle:
        lines = handle.readlines()
    preamble_end, epilogue, blocks = parse(lines)
    all_groups = groups(lines, blocks)

    if args.list:
        for group in all_groups:
            print(f"{_label(group):12} {group[0].title[:70]}")
        return 0
    if args.lint:
        bad = 0
        for group in all_groups:
            missing = unresolved(build(lines, group, preamble_end, epilogue, False))
            if missing:
                bad += 1
                print(f"{_label(group)}: uses {', '.join(sorted(missing))}, "
                      "which an earlier group sets", file=sys.stderr)
        print(f"capture_blocks.py: {len(all_groups)} groups, "
              + ("each runs alone." if not bad else f"{bad} cannot run alone."))
        return 1 if bad else 0

    chosen = select(all_groups, args.blocks)
    if args.plan:
        n = max(1, min(args.shards, len(chosen)))
        print(json.dumps({"shard": [
            {"index": k, "of": n, "blocks": " ".join(_label(g).split("+")[0]
                                                     for g in shard(chosen, k, n))}
            for k in range(1, n + 1)]}))
        return 0
    if args.shard:
        k, n = (int(part) for part in args.shard.split("/"))
        chosen = shard(chosen, k, n)

    return run_groups(lines, all_groups, chosen, preamble_end, epilogue, args.check)


if __name__ == "__main__":
    sys.exit(main())
