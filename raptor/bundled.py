"""Where the bundled docs and tutorial models live.

A checkout keeps `docs/` and `new_docs/` beside the `raptor` package. A wheel
installs them as data files under the install scheme's data directory:
`sys.prefix` for a venv or pipx, the user base for `pip install --user`.
PyInstaller puts them in the bundle root, which is `sys.prefix` when frozen.
"""
from __future__ import annotations

import os
import shutil
import site
import stat
import sys
import tempfile
import zipfile
from functools import cache
from pathlib import Path

_CHECKOUT = Path(__file__).resolve().parent.parent


def candidate_roots() -> list[Path]:
    """Every directory that may hold `docs/` and `new_docs/`, nearest first."""
    roots = [_CHECKOUT, Path(sys.prefix)]
    user_base = getattr(site, "USER_BASE", None)
    if user_base:
        roots.append(Path(user_base))
    out: list[Path] = []
    for root in roots:
        resolved = root.resolve()
        if resolved not in out:
            out.append(resolved)
    return out


@cache
def data_root() -> Path:
    """The first candidate root that holds the tutorial book chapters (falls
    back to the checkout root, so a missing install reports clean
    not-found errors rather than crashing)."""
    for root in candidate_roots():
        if (root / "new_docs" / "chapters").is_dir():
            return root
    return _CHECKOUT


@cache
def manual_pdf() -> Path | None:
    """The bundled RAPTOR Studio PDF manual, or None when not installed.

    The wheel installs it under the data directory, PyInstaller under the
    bundle root.  A source checkout finds it after
    ``python tools/build_manual_pdf.py``.
    """
    for root in candidate_roots():
        for relative in ("manual/raptor-studio-manual.pdf",
                         "manual/raptor-studio-manual-unstable.pdf",
                         "new_docs/manual/raptor-studio-manual.pdf",
                         "docs/raptor-studio-manual.pdf"):
            path = root / relative
            if path.is_file():
                return path
    return None


@cache
def help_site_root() -> Path | None:
    """The offline Antora Help tree, or None when it is not installed.

    A checkout (and the local docs build) has ``new_docs/site``.  The wheel
    and installers ship the same tree as ``new_docs/help-site.zip``; extract
    it once per archive version into a private folder of the user's so
    QtWebEngine can follow relative ``file://`` links and load the Lunr index.
    """
    for root in candidate_roots():
        site = root / "new_docs" / "site"
        if (site / "raptor-studio" / "index.html").is_file():
            return site
        archive = root / "new_docs" / "help-site.zip"
        if not archive.is_file():
            continue
        try:
            return _extract_help_site(archive)
        except (OSError, RuntimeError, zipfile.BadZipFile):
            # An unwritable or missing home folder, a cache owned by another
            # user, a damaged archive: report the bundle as missing rather
            # than breaking the import of the Help viewer.
            continue
    return None


def _private_help_dir() -> Path:
    """The user's own folder for the unpacked Help, mode 0700. Never the
    shared temporary folder: another user could put their pages there first.
    Raises `PermissionError` when, on POSIX, the folder is a link or is not
    owned by this user."""
    from raptor.core.state_dir import state_dir
    folder = state_dir("help")
    if os.name == "posix":
        info = os.lstat(folder)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
            raise PermissionError(f"{folder} does not belong to this user")
        os.chmod(folder, 0o700)
    return folder


def _extract_help_site(archive: Path) -> Path:
    """Extract *archive* into a private per-user folder, atomically per
    version."""
    stamp = f"{archive.stat().st_mtime_ns}-{archive.stat().st_size}"
    folder = _private_help_dir()
    cache = folder / "site"
    marker = cache / ".archive"
    try:
        if ((cache / "raptor-studio" / "index.html").is_file()
                and marker.read_text(encoding="utf-8") == stamp):
            return cache
    except OSError:
        pass
    # Extract beside the cache and swap it in, so a second instance never
    # sees a half-written tree.
    staging = Path(tempfile.mkdtemp(prefix="site-", dir=folder))
    try:
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(staging)
        (staging / ".archive").write_text(stamp, encoding="utf-8")
        shutil.rmtree(cache, ignore_errors=True)
        try:
            staging.rename(cache)
        except OSError:
            # Another instance won the swap; use its tree if complete.
            if (cache / "raptor-studio" / "index.html").is_file():
                return cache
            raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return cache
