#!/usr/bin/env python3
"""Decide whether a diff needs the traced GUI coverage run.

    python tools/gui_coverage_scope.py --base origin/main --head HEAD

Prints ``run=true`` or ``run=false`` for a workflow output. GUI tests are
classified by their imports, exactly as tests/conftest.py marks them, so a
change to `test_inspector_i18n.py` counts even though its name does not
start with `test_gui_`.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys

#: Mirrors tests/conftest.py::_GUI_IMPORT.
_GUI_IMPORT = re.compile(
    r"^\s*(?:from|import)\s+(?:PySide6|raptor\.gui)\b", re.M)

#: Paths whose change always warrants a fresh measurement.
_ALWAYS = (
    "raptor/gui/",
    "tests/conftest.py",
    "tests/unit/conftest.py",
    "pyproject.toml",
    "uv.lock",
    ".github/actions/setup-python-qt/",
    ".github/workflows/gui-coverage.yml",
    "tools/gui_coverage",
)


def _changed(base: str, head: str) -> list[str]:
    out = subprocess.check_output(
        ["git", "diff", "--name-only", "--no-renames",
         f"{base}..{head}"], text=True)
    return [line for line in out.splitlines() if line]


def _pyproject_version_only(base: str, head: str) -> bool:
    try:
        diff = subprocess.check_output(
            ["git", "diff", "-U0", f"{base}..{head}", "--", "pyproject.toml"],
            text=True)
    except subprocess.CalledProcessError:
        return False
    changed = [
        line for line in diff.splitlines()
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    ]
    return bool(changed) and all(
        re.match(r"^[+-]\s*version\s*=", line) for line in changed)


def _source(base: str, head: str, path: str) -> str:
    for ref in (head, base):
        try:
            return subprocess.check_output(
                ["git", "show", f"{ref}:{path}"], text=True,
                stderr=subprocess.DEVNULL)
        except subprocess.CalledProcessError:
            continue
    return ""


def wants_coverage(base: str, head: str) -> bool:
    for path in _changed(base, head):
        if path == "pyproject.toml" and _pyproject_version_only(base, head):
            continue
        if any(path.startswith(prefix) for prefix in _ALWAYS):
            return True
        if path.startswith("tests/integration/") and path.endswith(".py"):
            return True
        if path.startswith("tests/unit/") and path.endswith(".py"):
            if _GUI_IMPORT.search(_source(base, head, path)):
                return True
    return False


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", default="HEAD")
    args = parser.parse_args(argv[1:])
    try:
        needed = wants_coverage(args.base, args.head)
    except subprocess.CalledProcessError as exc:
        print(f"scope: cannot diff {args.base}...{args.head}: {exc}",
              file=sys.stderr)
        # A missing base must not silently skip the gate.
        needed = True
    print(f"run={'true' if needed else 'false'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
