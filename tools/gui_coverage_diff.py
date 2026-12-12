#!/usr/bin/env python3
"""Show per-group coverage changes against the last main measurement.

    python tools/gui_coverage_diff.py main/gui-coverage.json gui-coverage.json

Informational: prints line and branch deltas for every floor group and the
package total. It does not fail the build; the floors are the gate.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import gui_coverage_check as check


def _metrics(data: dict, paths: list[str]) -> tuple[float, float] | None:
    files = check._covered(data)
    summaries = [files[path] for path in paths if path in files]
    if not summaries:
        return None
    line, branch, _statements = check._metrics(summaries)
    return line, branch


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: gui_coverage_diff.py BASE_JSON CURRENT_JSON",
              file=sys.stderr)
        return 2
    base = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    current = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
    floors = json.loads(check.FLOORS.read_text(encoding="utf-8"))
    print(f"{'unit':14s} {'line main':>9s} {'now':>7s} {'delta':>7s} "
          f"{'branch main':>11s} {'now':>7s} {'delta':>7s}")
    for name, group in floors.get("groups", {}).items():
        paths = check._paths(group.get("include", []), group.get("exclude"))
        before = _metrics(base, paths)
        after = _metrics(current, paths)
        if before is None or after is None:
            print(f"{name:14s} {'—':>9s} {'—':>7s} {'new':>7s} "
                  f"{'—':>11s} {'—':>7s} {'—':>7s}")
            continue
        print(f"{name:14s} {before[0]:8.1f}% {after[0]:6.1f}% "
              f"{after[0] - before[0]:+6.1f} "
              f"{before[1]:10.1f}% {after[1]:6.1f}% "
              f"{after[1] - before[1]:+6.1f}")
    before = _metrics(base, list(check._covered(base)))
    after = _metrics(current, list(check._covered(current)))
    if before and after:
        print(f"{'TOTAL':14s} {before[0]:8.1f}% {after[0]:6.1f}% "
              f"{after[0] - before[0]:+6.1f} "
              f"{before[1]:10.1f}% {after[1]:6.1f}% "
              f"{after[1] - before[1]:+6.1f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
