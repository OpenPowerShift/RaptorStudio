#!/usr/bin/env python3
"""Fail when raptor/gui coverage drops below the recorded floors.

    python tools/gui_coverage_check.py gui-coverage.json

Floors are enforced per class group (main_window, diagram, inspector,
data_tables, results, charts) and for the package total, on both line and
branch coverage. A group is the union of its files, so moving methods into
a new mixin does not change what is measured -- but every file in the group
must have coverage data, which catches a mixin that is not imported by any
test.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FLOORS = Path(__file__).with_name("gui_coverage_floors.json")
TOLERANCE = 0.05
#: A mixin may only exist if a floor group measures it.
TRACKED = (
    "raptor/gui/ui/*_mixin.py",
    "raptor/gui/ui/main_window.py",
    "raptor/gui/ui/diagram.py",
    "raptor/gui/ui/ribbon_builders.py",
)


def _paths(patterns: list[str], excludes: list[str] | None = None) -> list[str]:
    files = set()
    for pattern in patterns:
        for path in ROOT.glob(pattern):
            if path.is_file():
                files.add(path.relative_to(ROOT).as_posix())
    for pattern in excludes or []:
        for path in ROOT.glob(pattern):
            if path.is_file():
                files.discard(path.relative_to(ROOT).as_posix())
    return sorted(files)


def _metrics(summaries: list[dict]) -> tuple[float, float, int]:
    statements = sum(s.get("num_statements", 0) for s in summaries)
    covered = sum(s.get("covered_lines", 0) for s in summaries)
    branches = sum(s.get("num_branches", 0) for s in summaries)
    taken = sum(s.get("num_branches", 0) - s.get("missing_branches", 0)
                for s in summaries)
    if not statements:
        return 0.0, 0.0, 0
    line = 100.0 * covered / statements
    branch = 100.0 * taken / branches if branches else 100.0
    return line, branch, statements


def _covered(data: dict) -> dict[str, dict]:
    return {
        path.replace("\\", "/"): entry["summary"]
        for path, entry in data.get("files", {}).items()
        if entry.get("summary") is not None
        and path.replace("\\", "/").startswith("raptor/gui/")
    }


def _fail(message: str) -> None:
    print(f"FLOOR: {message}")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: gui_coverage_check.py COVERAGE_JSON", file=sys.stderr)
        return 2
    data = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    floors = json.loads(FLOORS.read_text(encoding="utf-8"))
    files = _covered(data)
    ok = True
    rows: list[tuple[str, float, float, float, float]] = []
    grouped: set[str] = set()
    assigned: dict[str, str] = {}

    for name, group in floors.get("groups", {}).items():
        if float(group.get("line", 0)) <= 0 or float(group.get("branch", 0)) <= 0:
            _fail(f"group {name} has a zero floor")
            ok = False
        paths = _paths(group.get("include", []), group.get("exclude"))
        for path in paths:
            if path in assigned:
                _fail(f"{path} is in both {assigned[path]} and {name}")
                ok = False
            assigned[path] = name
        grouped.update(paths)
        if not paths:
            _fail(f"group {name} matched no files")
            ok = False
            continue
        missing = [path for path in paths if path not in files]
        for path in missing:
            _fail(f"{path} has no coverage data (group {name})")
        ok = ok and not missing
        line, branch, statements = _metrics(
            [files[path] for path in paths if path in files])
        if not statements:
            _fail(f"group {name} has no statements")
            ok = False
        rows.append((name, line, float(group.get("line", 0)),
                     branch, float(group.get("branch", 0))))
        if line + TOLERANCE < float(group.get("line", 0)):
            _fail(f"{name} line coverage {line:.1f}% is below "
                  f"{float(group['line']):.1f}%")
            ok = False
        if branch + TOLERANCE < float(group.get("branch", 0)):
            _fail(f"{name} branch coverage {branch:.1f}% is below "
                  f"{float(group['branch']):.1f}%")
            ok = False

    for path in _paths(list(TRACKED)):
        if path not in grouped:
            _fail(f"{path} is not measured by any floor group")
            ok = False

    line, branch, statements = _metrics(list(files.values()))
    if not statements:
        _fail("no raptor/gui statements in the coverage data")
        ok = False
    total = floors.get("total", {})
    rows.append(("TOTAL", line, float(total.get("line", 0)),
                 branch, float(total.get("branch", 0))))
    if line + TOLERANCE < float(total.get("line", 0)):
        _fail(f"raptor/gui line coverage {line:.1f}% is below "
              f"{float(total['line']):.1f}%")
        ok = False
    if branch + TOLERANCE < float(total.get("branch", 0)):
        _fail(f"raptor/gui branch coverage {branch:.1f}% is below "
              f"{float(total['branch']):.1f}%")
        ok = False

    print(f"{'unit':14s} {'line':>7s} {'floor':>7s} "
          f"{'branch':>7s} {'floor':>7s}")
    for name, line, line_floor, branch, branch_floor in rows:
        print(f"{name:14s} {line:6.1f}% {line_floor:6.1f}% "
              f"{branch:6.1f}% {branch_floor:6.1f}%")
    print(f"GUI coverage floors: {'OK' if ok else 'FAILED'} "
          f"(line {line:.1f}%, branch {branch:.1f}%)")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
