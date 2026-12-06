#!/usr/bin/env python3
"""Build the offline Antora Help bundle for a local checkout.

The application's Help viewer only reads the Antora tree: a checkout needs
``new_docs/site`` and ``new_docs/help-site.zip``. CI builds the same bundle
for releases (``docs-bundle`` in ``release.yml``); this script is the local
equivalent, so a fresh checkout can run the app with Help.

Requirements: Node.js 20 or newer, npm and Pandoc on PATH. The script does
not install them; it names what is missing.

    python tools/setup_help.py           # npm ci (if needed) + build:app
    python tools/setup_help.py --check   # verify the bundle exists
    python tools/setup_help.py --force   # reinstall node_modules and rebuild
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOCS_SITE = REPO / "docs-site"
SITE = REPO / "new_docs" / "site"
ARCHIVE = REPO / "new_docs" / "help-site.zip"
INDEX = SITE / "raptor-studio" / "index.html"
NODE_MAJOR = 20


def _run(command: list[str], *, cwd: Path) -> None:
    print("+", " ".join(command), flush=True)
    result = subprocess.run(command, cwd=cwd, check=False)
    if result.returncode != 0:
        raise SystemExit(f"{command[0]} failed with exit code {result.returncode}")


def _version(command: str) -> str | None:
    found = shutil.which(command)
    if found is None:
        return None
    result = subprocess.run([found, "--version"], capture_output=True,
                            text=True, check=False)
    if result.returncode != 0:
        return None
    return (result.stdout or result.stderr).splitlines()[0].strip()


def _missing_tools() -> list[str]:
    missing: list[str] = []
    node = _version("node")
    if node is None:
        missing.append("node (Node.js 20 or newer)")
    else:
        match = re.search(r"v?(\d+)\.", node)
        if match is None or int(match.group(1)) < NODE_MAJOR:
            missing.append(f"node >= {NODE_MAJOR} (found {node})")
    if _version("npm") is None:
        missing.append("npm")
    if _version("pandoc") is None:
        missing.append("pandoc (https://pandoc.org/installing.html)")
    return missing


def _bundle() -> tuple[bool, list[str]]:
    present = [str(path.relative_to(REPO)) for path in (INDEX, ARCHIVE)
               if path.is_file()]
    missing = [str(path.relative_to(REPO)) for path in (INDEX, ARCHIVE)
               if not path.is_file()]
    return not missing, present + [f"missing: {name}" for name in missing]


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true",
                        help="verify the bundle exists; do not build")
    parser.add_argument("--force", action="store_true",
                        help="reinstall node_modules as well as rebuilding")
    args = parser.parse_args()

    ok, detail = _bundle()
    if args.check:
        for line in detail:
            print(line)
        return 0 if ok else 1

    missing = _missing_tools()
    if missing:
        print("Cannot build the Help bundle; missing:", file=sys.stderr)
        for item in missing:
            print(f"  - {item}", file=sys.stderr)
        print("\nInstall the tools above, then rerun this script.",
              file=sys.stderr)
        return 1

    if args.force or not (DOCS_SITE / "node_modules").is_dir():
        _run(["npm", "ci", "--no-audit", "--no-fund"], cwd=DOCS_SITE)
    _run(["npm", "run", "build:app"], cwd=DOCS_SITE)

    ok, detail = _bundle()
    for line in detail:
        print(line)
    if not ok:
        print("The docs build finished but the Help bundle is incomplete.",
              file=sys.stderr)
        return 1
    print("Help bundle is ready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
