"""Where the bundled docs and tutorial models live.

A checkout keeps `docs/` and `new_docs/` beside the `raptor` package. A wheel
installs them as data files under the install scheme's data directory:
`sys.prefix` for a venv or pipx, the user base for `pip install --user`.
PyInstaller puts them in the bundle root, which is `sys.prefix` when frozen.
"""
from __future__ import annotations

import shutil
import site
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
def help_site_root() -> Path | None:
    """The offline Antora Help tree, or None when it is not installed.

    A checkout (and the local docs build) has ``new_docs/site``.  The wheel
    and installers ship the same tree as ``new_docs/help-site.zip``; extract
    it once per archive version into the system temp directory so QtWebEngine
    can follow relative ``file://`` links and load the Lunr index.
    """
    for root in candidate_roots():
        site = root / "new_docs" / "site"
        if (site / "raptor-studio" / "index.html").is_file():
            return site
        archive = root / "new_docs" / "help-site.zip"
        if not archive.is_file():
            continue
        stamp = f"{archive.stat().st_mtime_ns}-{archive.stat().st_size}"
        cache = Path(tempfile.gettempdir()) / "raptor-studio-help"
        marker = cache / ".archive"
        try:
            if ((cache / "raptor-studio" / "index.html").is_file()
                    and marker.read_text(encoding="utf-8") == stamp):
                return cache
        except OSError:
            pass
        shutil.rmtree(cache, ignore_errors=True)
        cache.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(cache)
        marker.write_text(stamp, encoding="utf-8")
        return cache
    return None
