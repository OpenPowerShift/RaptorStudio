#!/usr/bin/env python3
"""Keep the GUI coverage floors honest between a branch and its base.

    python tools/gui_coverage_floors_check.py --base origin/main

Fails when a floor is lowered without ALLOW_COVERAGE_DROP=1, or when a new
``raptor/gui/**`` file is not covered by any floor group (for example a new
mixin introduced by a split).
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import subprocess
import sys
from pathlib import Path

FLOORS = Path(__file__).with_name("gui_coverage_floors.json")
TOLERANCE = 0.05


def _base_floors(base: str) -> dict | None:
    try:
        text = subprocess.check_output(
            ["git", "show", f"{base}:tools/gui_coverage_floors.json"],
            text=True, stderr=subprocess.DEVNULL)
    except subprocess.CalledProcessError:
        return None
    return json.loads(text)


def _compare(base: dict, current: dict, allow_drop: bool) -> bool:
    ok = True
    for section in ("total", "groups"):
        base_values = base.get(section, {})
        current_values = current.get(section, {})
        if section == "total":
            if isinstance(base_values, (int, float)):
                base_values = {"line": float(base_values)}
            pairs = [("total", base_values, current_values)]
        else:
            pairs = [(name, values, current_values.get(name))
                     for name, values in base_values.items()]
        for name, values, now in pairs:
            if not now:
                print(f"FLOOR: {section} {name} was removed")
                ok = False
                continue
            for metric in ("line", "branch"):
                if metric not in values:
                    continue
                was = float(values[metric])
                now_value = float(now.get(metric, 0.0))
                if now_value + TOLERANCE < was:
                    message = (f"FLOOR: {section} {name} {metric} "
                               f"{now_value:.1f}% is below the base {was:.1f}%")
                    if allow_drop:
                        print(message + " (allowed)")
                    else:
                        print(message)
                        ok = False
    return ok


def _added_gui_files(base: str, head: str) -> list[str]:
    out = subprocess.check_output(
        ["git", "diff", "--diff-filter=A", "--name-only",
         f"{base}..{head}", "--", "raptor/gui"],
        text=True)
    return [line for line in out.splitlines() if line.endswith(".py")]


def _covered_by_group(path: str, floors: dict) -> bool:
    for group in floors.get("groups", {}).values():
        included = any(fnmatch.fnmatch(path, pat)
                       for pat in group.get("include", []))
        excluded = any(fnmatch.fnmatch(path, pat)
                       for pat in group.get("exclude", []))
        if included and not excluded:
            return True
    return False


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", default="HEAD")
    args = parser.parse_args(argv[1:])
    base = _base_floors(args.base)
    if base is None:
        print(f"floors: no base floors at {args.base}; skipping comparison")
        return 0
    current = json.loads(FLOORS.read_text(encoding="utf-8"))
    ok = _compare(base, current, os.environ.get("ALLOW_COVERAGE_DROP") == "1")
    for path in _added_gui_files(args.base, args.head):
        if not _covered_by_group(path, current):
            print(f"FLOOR: new GUI file {path} is not covered by any group")
            ok = False
    print("GUI floor provenance: " + ("OK" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
