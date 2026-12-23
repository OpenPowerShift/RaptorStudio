#!/usr/bin/env python3
"""Keep the GUI coverage floors honest between a branch and its base.

    python tools/gui_coverage_floors_check.py --base origin/main

Fails when a floor is lowered without ALLOW_COVERAGE_DROP=1, when a file
stops being measured by any group, when a new GUI file is not grouped, when
groups overlap, or when a new group is introduced without ALLOW_NEW_GROUP=1.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path, PurePosixPath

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


def _files_at(ref: str) -> list[str]:
    out = subprocess.check_output(
        ["git", "ls-tree", "-r", "--name-only", ref, "--", "raptor/gui"],
        text=True)
    return [line for line in out.splitlines() if line.endswith(".py")]


def _match(files: list[str], patterns: list[str],
           excludes: list[str] | None = None) -> set[str]:
    matched = {
        path for path in files
        if any(PurePosixPath(path).match(pattern) for pattern in patterns)
    }
    for pattern in excludes or []:
        matched = {
            path for path in matched
            if not PurePosixPath(path).match(pattern)
        }
    return matched


def _group_sets(floors: dict, files: list[str]) -> dict[str, set[str]]:
    return {
        name: _match(files, group.get("include", []), group.get("exclude"))
        for name, group in floors.get("groups", {}).items()
    }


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


def _membership(base: dict, current: dict, base_files: list[str],
                head_files: list[str], base_ref: str, head_ref: str,
                allow_move: bool, allow_new_group: bool) -> bool:
    ok = True
    base_groups = base.get("groups", {})
    current_groups = current.get("groups", {})
    base_sets = _group_sets(base, base_files)
    current_sets = _group_sets(current, head_files)

    new_groups = set(current_groups) - set(base_groups)
    for name in sorted(new_groups):
        message = f"FLOOR: new group {name} has no reviewed baseline"
        if allow_new_group:
            print(message + " (allowed)")
        else:
            print(message)
            ok = False

    for name, base_paths in base_sets.items():
        current_paths = current_sets.get(name, set())
        for path in sorted(base_paths - current_paths):
            message = (f"FLOOR: {path} left the {name} group")
            if allow_move:
                print(message + " (allowed)")
            else:
                print(message)
                ok = False
    stopped = set().union(*base_sets.values()) - set().union(
        *current_sets.values()) if base_sets else set()
    for path in sorted(stopped):
        message = f"FLOOR: {path} is no longer measured by any group"
        if allow_move:
            print(message + " (allowed)")
        else:
            print(message)
            ok = False

    seen: dict[str, str] = {}
    for name, paths in current_sets.items():
        for path in paths:
            if path in seen:
                print(f"FLOOR: {path} is in both {seen[path]} and {name}")
                ok = False
            seen[path] = name

    added = subprocess.check_output(
        ["git", "diff", "--name-status", "--no-renames",
         f"{base_ref}..{head_ref}", "--", "raptor/gui"],
        text=True)
    for line in added.splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or parts[0] != "A":
            continue
        path = parts[1].replace("\\", "/")
        # Only code can be covered: catalogues and other data have no lines.
        if not path.endswith(".py") or path.endswith("__init__.py"):
            continue
        if path not in seen:
            print(f"FLOOR: new GUI file {path} is not covered by any group")
            ok = False
    return ok


def _current_only(current: dict, head: str, head_files: list[str],
                  base: str) -> bool:
    """Checks that need no base floors: overlaps, grouping of added files."""
    ok = True
    current_sets = _group_sets(current, head_files)
    seen: dict[str, str] = {}
    for name, paths in current_sets.items():
        for path in paths:
            if path in seen:
                print(f"FLOOR: {path} is in both {seen[path]} and {name}")
                ok = False
            seen[path] = name
    added = subprocess.check_output(
        ["git", "diff", "--name-status", "--no-renames",
         f"{base}..{head}", "--", "raptor/gui"], text=True)
    for line in added.splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or parts[0] != "A":
            continue
        path = parts[1].replace("\\", "/")
        # Only code can be covered: catalogues and other data have no lines.
        if not path.endswith(".py") or path.endswith("__init__.py"):
            continue
        if path not in seen:
            print(f"FLOOR: new GUI file {path} is not covered by any group")
            ok = False
    return ok


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", default="HEAD")
    args = parser.parse_args(argv[1:])
    current = json.loads(FLOORS.read_text(encoding="utf-8"))
    base = _base_floors(args.base)
    if base is None:
        print(f"floors: no base floors at {args.base}; "
              "checking the current groups only")
        ok = _current_only(current, args.head, _files_at(args.head), args.base)
        print("GUI floor provenance: " + ("OK" if ok else "FAILED"))
        return 0 if ok else 1
    allow_drop = os.environ.get("ALLOW_COVERAGE_DROP") == "1"
    allow_move = os.environ.get("ALLOW_COVERAGE_MOVE") == "1"
    allow_new_group = os.environ.get("ALLOW_NEW_GROUP") == "1"
    ok = _compare(base, current, allow_drop)
    ok = _membership(
        base, current, _files_at(args.base), _files_at(args.head),
        args.base, args.head, allow_move, allow_new_group) and ok
    print("GUI floor provenance: " + ("OK" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
