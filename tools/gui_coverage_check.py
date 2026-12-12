#!/usr/bin/env python3
"""Fail when raptor/gui coverage drops below the recorded floors.

    python tools/gui_coverage_check.py gui-coverage.json

The GUI coverage workflow measures the package in eight shards, combines the
data, and calls this before uploading the report. A refactor that moves code
without moving its tests shows up as a floor failure even when the total still
looks healthy.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

FLOORS = Path(__file__).with_name("gui_coverage_floors.json")


def _pct(summary: dict) -> float:
    total = summary.get("num_statements", 0)
    return 100.0 * summary.get("covered_lines", 0) / total if total else 100.0


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: gui_coverage_check.py COVERAGE_JSON", file=sys.stderr)
        return 2
    data = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    floors = json.loads(FLOORS.read_text(encoding="utf-8"))
    files = {
        path.replace("\\", "/"): summary
        for path, entry in data.get("files", {}).items()
        if (summary := entry.get("summary")) is not None
        and path.replace("\\", "/").startswith("raptor/gui/")
    }
    got = {path: _pct(summary) for path, summary in files.items()}
    statements = sum(summary.get("num_statements", 0)
                     for summary in files.values())
    covered = sum(summary.get("covered_lines", 0)
                  for summary in files.values())
    total = 100.0 * covered / statements if statements else 100.0

    ok = True
    for path, floor in sorted(floors.get("files", {}).items()):
        value = got.get(path)
        if value is None:
            print(f"FLOOR: {path} has a floor but no coverage data")
            ok = False
        elif value + 0.05 < float(floor):
            print(f"FLOOR: {path} line coverage {value:.1f}% is below "
                  f"{float(floor):.1f}%")
            ok = False
    floor_total = float(floors.get("total", 0.0))
    if total + 0.05 < floor_total:
        print(f"FLOOR: raptor/gui line coverage {total:.1f}% is below "
              f"{floor_total:.1f}%")
        ok = False
    print(f"GUI coverage floors: {'OK' if ok else 'FAILED'} "
          f"(raptor/gui {total:.1f}%)")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
