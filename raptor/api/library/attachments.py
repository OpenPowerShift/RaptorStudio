"""Library files a model has attached.

A library is a `.rbdlib` file outside the model; the model remembers which
ones it uses under ``part_libraries`` in its extra data.  The parts
themselves stay in the library (and the copies actually applied are already
kept in ``part_links``), so a model remains self-contained while a team can
share one library file between models.

Paths are absolute in the model and in the file. A Save As, an undo
snapshot or a version restore must not reinterpret a library reference
against another folder, and a shared library normally lives in one place
for every model that uses it. When the file moves, the dock shows the
library as missing and offers to locate it. A missing file is not an
error here -- the caller shows it and offers to recover it.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

#: Key in the model's `rbds_extra`; the value is a list of path strings.
ATTACH_KEY = "part_libraries"


def _extra(rbd: Any) -> dict[str, Any]:
    extra = getattr(rbd, "rbds_extra", None)
    if not isinstance(extra, dict):
        extra = {}
        rbd.rbds_extra = extra
    return extra


def attached_library_paths(rbd: Any) -> list[str]:
    """The library files this model remembers, in attachment order."""
    if rbd is None:
        return []
    rows = _extra(rbd).get(ATTACH_KEY) or []
    if isinstance(rows, dict):          # a hand-edited or future shape
        rows = rows.get("files") or []
    if not isinstance(rows, (list, tuple)):
        return []
    return [str(path).strip() for path in rows if str(path).strip()]


def set_attached_library_paths(rbd: Any, paths: list[str]) -> None:
    """Store the attachment list (empty removes the key)."""
    extra = _extra(rbd)
    clean = list(dict.fromkeys(str(path).strip() for path in paths
                               if str(path).strip()))
    if clean:
        extra[ATTACH_KEY] = clean
    else:
        extra.pop(ATTACH_KEY, None)


def resolve_library_path(stored: str, model_path: str | None) -> str:
    """A stored path as an absolute path for the given model file.

    Relative entries are relative to the model's own folder; absolute ones
    are already complete.  Returns the path unchanged when it cannot be
    resolved, so the caller can show a useful "not found" message.
    """
    path = Path(stored).expanduser()
    if path.is_absolute() or not model_path:
        return str(path.resolve())
    return str((Path(model_path).expanduser().parent / path).resolve())


def _same_path(left: str, right: str) -> bool:
    return (os.path.normcase(os.path.realpath(left))
            == os.path.normcase(os.path.realpath(right)))


def attach_library(rbd: Any, path: str) -> bool:
    """Remember `path` on `rbd`; True when the attachment list changed.

    Absolute paths keep an undo snapshot, a Save As and a version restore
    independent of the folder the model is saved in.
    """
    target = str(Path(path).expanduser().resolve())
    paths = attached_library_paths(rbd)
    if any(_same_path(resolve_library_path(item, None), target)
           for item in paths):
        return False
    set_attached_library_paths(rbd, [*paths, target])
    return True


def detach_library(rbd: Any, path: str,
                   *, model_path: str | None = None) -> bool:
    """Forget `path` on `rbd`; True when it was attached."""
    target = resolve_library_path(path, model_path)
    paths = attached_library_paths(rbd)
    kept = [item for item in paths
            if not _same_path(resolve_library_path(item, model_path), target)]
    if len(kept) == len(paths):
        return False
    set_attached_library_paths(rbd, kept)
    return True


def normalize_attached_library_paths(rbd: Any,
                                     model_path: str | None) -> None:
    """Resolve every entry to an absolute path.

    Hand-edited or older files may carry paths relative to the model;
    after this call the live model and the next save use absolute paths.
    """
    paths = attached_library_paths(rbd)
    if not paths:
        return
    set_attached_library_paths(
        rbd, [resolve_library_path(item, model_path) for item in paths])
