#!/usr/bin/env python3
"""Say whether a diff is release-please metadata only.

    python tools/release_metadata_scope.py --base origin/main --head HEAD

A release PR changes the version in seven files but no code. The CI matrix
used to re-test that tree after every merge, even though the same tree had
already passed on `main`. This tool recognises the version-only diff so the
workflows can skip the repeat -- and, unlike a branch-name check, a PR cannot
opt out of CI just by naming its branch `release-please--...`.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tomllib

#: Every path release-please (or `tools/sync_uv_lock_version.py`) touches.
_TOOL = "tools/release_metadata_scope.py"
_MARKER = "x-release-please-version"
_MARKER_FILES = frozenset({
    "packaging/raptor-studio-mcp/pyproject.toml",
    "raptor/__init__.py",
})

_RELEASE_FILES = frozenset({
    ".release-please-manifest.json",
    "CHANGELOG.md",
    "packaging/raptor-studio-mcp/pyproject.toml",
    "pyproject.toml",
    "raptor/__init__.py",
    "server.json",
    "uv.lock",
})

_VERSION_FILES = tuple(sorted(_RELEASE_FILES - {"CHANGELOG.md"}))
_VERSION = re.compile(r'"[^"]*"')
_PIN = re.compile(
    r"^(raptor-studio\[mcp\]==)(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)(.*)$")


def _changed(base: str, head: str) -> list[str]:
    out = subprocess.check_output(
        ["git", "diff", "--name-only", "--no-renames",
         f"{base}..{head}"], text=True)
    return [line for line in out.splitlines() if line]


def _show(ref: str, path: str) -> str | None:
    try:
        return subprocess.check_output(
            ["git", "show", f"{ref}:{path}"], text=True,
            stderr=subprocess.DEVNULL)
    except subprocess.CalledProcessError:
        return None


def _scrub_versions(value):
    if isinstance(value, dict):
        return {k: ("x" if k == "version" else _scrub_versions(v))
                for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub_versions(v) for v in value]
    return value


def _scrub_pin(dep: str, project_version: str) -> str:
    """Replace a pin that names this project version; leave anything else."""
    match = _PIN.match(dep)
    if match and match.group(2) == project_version:
        return _PIN.sub(r"\1x\3", dep)
    return dep


def _normalise(path: str, text: str):
    """The parsed file with its release version replaced by a placeholder."""
    if path == "CHANGELOG.md":
        return text
    if path == "raptor/__init__.py":
        return re.sub(r'__version__ = "[^"]*"', '__version__ = "x"', text)
    if path == "server.json":
        return _scrub_versions(json.loads(text))
    if path == ".release-please-manifest.json":
        return {k: "x" for k in json.loads(text)}
    data = tomllib.loads(text)
    if path in ("pyproject.toml", "packaging/raptor-studio-mcp/pyproject.toml"):
        project_version = data["project"]["version"]
        data["project"]["version"] = "x"
        if path.startswith("packaging/"):
            # Only scrub a pin that actually names this project version. A
            # PR that bumps the version but pins something else is a
            # dependency change and must run the matrix.
            data["project"]["dependencies"] = [
                _scrub_pin(dep, project_version)
                for dep in data["project"].get("dependencies", ())
            ]
        return data
    if path == "uv.lock":
        for package in data.get("package", ()):
            if package.get("name") == "raptor-studio":
                package["version"] = "x"
        return data
    return text


def _packaging_versions(text: str) -> set[str]:
    data = tomllib.loads(text)
    versions = {data["project"]["version"]}
    for dep in data["project"].get("dependencies", ()):
        if dep.startswith("raptor-studio[mcp]=="):
            match = _PIN.match(dep)
            if match is None:
                raise ValueError(dep)
            versions.add(match.group(2))
    return versions


def _server_versions(text: str) -> set[str]:
    found: set[str] = set()

    def walk(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "version":
                    found.add(item)
                else:
                    walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(json.loads(text))
    return found


def _versions(path: str, text: str) -> set[str] | None:
    """Every version this file claims, or None if it cannot be read."""
    try:
        if path == "pyproject.toml":
            return {tomllib.loads(text)["project"]["version"]}
        if path == "packaging/raptor-studio-mcp/pyproject.toml":
            return _packaging_versions(text)
        if path == "raptor/__init__.py":
            match = re.search(r'__version__ = "([^"]+)"', text)
            return {match.group(1)} if match else None
        if path == "server.json":
            return _server_versions(text) or None
        if path == ".release-please-manifest.json":
            return {json.loads(text)["."]}
        if path == "uv.lock":
            data = tomllib.loads(text)
            return {package["version"] for package in data["package"]
                    if package.get("name") == "raptor-studio"} or None
    except (json.JSONDecodeError, tomllib.TOMLDecodeError, KeyError,
            TypeError, ValueError):
        return None
    return None


def _consistent(ref: str) -> bool:
    versions: set[str] = set()
    for path in _VERSION_FILES:
        text = _show(ref, path)
        if text is None:
            return False
        found = _versions(path, text)
        if not found:
            return False
        versions |= found
    return len(versions) == 1


def _markers_ok(path: str, text: str) -> bool:
    lines = [line for line in text.splitlines() if _MARKER in line]
    if path == "raptor/__init__.py":
        return any(line.lstrip().startswith("__version__") for line in lines)
    return (any(line.lstrip().startswith("version") for line in lines)
            and any("raptor-studio[mcp]==" in line
                    and not line.lstrip().startswith("#") for line in lines))


def is_release_only(base: str, head: str) -> bool:
    try:
        files = _changed(base, head)
    except subprocess.CalledProcessError:
        return False
    # A diff that edits the gate itself is never metadata-only; otherwise a
    # broken tool could certify its own PR.
    if (not files or _TOOL in files
            or any(path not in _RELEASE_FILES for path in files)):
        return False
    # The release version must agree across every version-bearing file. A
    # diff that bumps only the packaging project (or only its pin) is a
    # dependency change, not a release.
    if not (_consistent(base) and _consistent(head)):
        return False
    for path in files:
        if path == "CHANGELOG.md":
            continue
        old, new = _show(base, path), _show(head, path)
        if old is None or new is None:
            return False
        # The generic release-please updater only edits a line that carries
        # this marker; losing it (or moving it off the version line) would
        # silently stop future version bumps.
        if path in _MARKER_FILES and not (
                _markers_ok(path, old) and _markers_ok(path, new)):
            return False
        try:
            if _normalise(path, old) != _normalise(path, new):
                return False
        except (json.JSONDecodeError, tomllib.TOMLDecodeError, KeyError,
                TypeError, ValueError):
            return False
    return True


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", default="HEAD")
    args = parser.parse_args(argv[1:])
    try:
        only = is_release_only(args.base, args.head)
    except subprocess.CalledProcessError as exc:
        print(f"scope: cannot diff {args.base}...{args.head}: {exc}",
              file=sys.stderr)
        # A missing base must not silently skip the matrix.
        only = False
    print(f"release_only={'true' if only else 'false'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
