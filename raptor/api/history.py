"""Public API for version history (see `raptor.core.history`).

An `.rbdz` keeps its versions inside the file (`raptor.core.fileio.
rbdz_versions`); every other format keeps them in the per-user history
folder. Each function here picks the right store from the path, so the
desktop application, the CLI and the MCP server see the same versions.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from raptor.core.history import HistoryStore, Snapshot, default_store


def in_file(path: str | Path | None) -> bool:
    """True when *path*'s versions live inside it (an `.rbdz`)."""
    return bool(path) and Path(str(path)).suffix.lower() == ".rbdz"


def archive_store() -> Any:
    """The store over the versions inside `.rbdz` files."""
    from raptor.core.fileio.rbdz_versions import ArchiveHistory
    return ArchiveHistory()


def store_for(path: str | Path) -> Any:
    """The store that holds *path*'s versions."""
    return archive_store() if in_file(path) else default_store()


def store() -> HistoryStore:
    return default_store()


def record(path: str | Path, *, reason: str = "save", label: str = "",
           data: bytes | None = None,
           description: str = "",
           suffix: str | None = None,
           include_results: bool = False) -> Snapshot | None:
    """Save a version of *path*. *include_results* (an `.rbdz` only) keeps
    the results the file holds with the version."""
    if in_file(path):
        return archive_store().record(
            path, reason=reason, label=label, data=data,
            description=description, suffix=suffix,
            include_results=include_results)
    return default_store().record(path, reason=reason, label=label, data=data,
                                  description=description, suffix=suffix)


def copy_history(src: str | Path, dst: str | Path) -> int:
    """Copy *src*'s versions to *dst* (Save As to a new name or format).

    Between two `.rbdz` files the versions keep their results. Into an
    `.rbdz` from another format they are added to the file (*dst* must
    exist). From an `.rbdz` to another format they go to the history
    folder as models only: that format cannot hold results.
    """
    if in_file(src) and in_file(dst):
        return archive_store().copy_from(src, dst)
    if in_file(dst):
        return archive_store().import_versions(
            dst, list(reversed(default_store().snapshots(src))))
    if in_file(src):
        return export_to_store(src, dst)
    return default_store().copy_history(src, dst)


def export_to_store(src: str | Path, dst: str | Path) -> int:
    """Copy an `.rbdz`'s in-file versions to *dst*'s history folder, model
    only; how many were added (an id already there is skipped)."""
    shots = archive_store().snapshots(src)
    items = [{"id": s.id, "created": s.created, "reason": s.reason,
              "label": s.label, "description": s.description,
              "data": Path(s.path).read_bytes(), "suffix": ".rbds"}
             for s in reversed(shots)]
    return default_store().add_copies(dst, items, copied_from=str(src))


def shares_history(a: str | Path, b: str | Path) -> bool:
    """True when *a* and *b* name one history (the same file, resolved)."""
    return HistoryStore._key(a) == HistoryStore._key(b)


def snapshots(path: str | Path) -> list[Snapshot]:
    return store_for(path).snapshots(path)


def usage(path: str | Path) -> int:
    """Bytes the model's versions occupy (shared files counted once; for
    an `.rbdz`, the bytes its versions take inside the file)."""
    return store_for(path).usage(path)


def soft_limit(path: str | Path | None = None) -> int:
    """The size above which a model's history is reported as large."""
    if path is not None and in_file(path):
        return archive_store().max_bytes
    return default_store().max_bytes


def digest(path: str | Path) -> str:
    """The digest the newest version of *path* has when it matches the
    file (an `.rbdz`: its model; otherwise `content_digest`)."""
    if in_file(path):
        from raptor.core.fileio.rbdz_versions import model_digest
        return model_digest(path)
    from raptor.core.history import content_digest
    return content_digest(path)


def restore(path: str | Path, snapshot_id: str,
            target: str | Path | None = None) -> Path:
    store_ = store_for(path)
    found = store_.snapshot(path, snapshot_id)
    if found is None:
        raise FileNotFoundError(f"snapshot {snapshot_id!r} not found")
    return store_.restore(found, target)


def discard(path: str | Path, snapshot_id: str) -> bool:
    return store_for(path).discard(path, snapshot_id)


def discard_results(path: str | Path, snapshot_id: str) -> bool:
    """Delete one in-file version's results (an `.rbdz` only)."""
    if not in_file(path):
        return False
    return archive_store().discard_results(path, snapshot_id)


def set_label(path: str | Path, snapshot_id: str, label: str) -> bool:
    return store_for(path).set_label(path, snapshot_id, label)


def set_description(path: str | Path, snapshot_id: str, text: str) -> bool:
    """Set or clear a version's Markdown description (metadata only)."""
    return store_for(path).set_description(path, snapshot_id, text)
