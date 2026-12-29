"""Public API for version history (see `raptor.core.fileio`).

Versions always live in the model file:

- `.rbds` keeps model-only versions in its `versions` object;
- `.rbdz` keeps versions under `versions/`, and a version may keep results;
- `.rbd` cannot hold them.  New versions are refused for that format, and
  histories an older release left in the user's state folder stay readable
  and are migrated on the next save/record.

The desktop application, the CLI and the MCP server all call these
functions, so they see the same versions.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from raptor.core.fileio.version_edits import (
    KIND_BEFORE_RESTORE, KIND_MANUAL, KINDS, NewVersion, VersionEdits)
from raptor.core.history import HistoryError, HistoryStore, Snapshot, \
    default_store


def _suffix(path: str | Path | None) -> str:
    return Path(str(path)).suffix.lower() if path else ""


def in_file(path: str | Path | None) -> bool:
    """True when *path*'s versions live inside it."""
    return _suffix(path) in (".rbds", ".rbdz")


def supports_versions(path: str | Path | None) -> bool:
    """True when the format can store versions in the file."""
    return in_file(path)


def keeps_results(path: str | Path | None) -> bool:
    """True when a version of *path* may keep its results (an `.rbdz`)."""
    return _suffix(path) == ".rbdz"


def archive_store() -> Any:
    """The store over the versions inside `.rbdz` files."""
    from raptor.core.fileio.rbdz_versions import ArchiveHistory
    return ArchiveHistory()


def rbds_store() -> Any:
    """The store over the versions inside `.rbds` files."""
    from raptor.core.fileio.rbds_versions import RbdsHistory
    return RbdsHistory()


def store_for(path: str | Path) -> Any:
    """The store that holds *path*'s versions."""
    suffix = _suffix(path)
    if suffix == ".rbds":
        return rbds_store()
    if suffix == ".rbdz":
        return archive_store()
    return default_store()


def store() -> HistoryStore:
    """The legacy state-folder store (migration/tests only)."""
    return default_store()


def _require_in_file(path: str | Path) -> None:
    if not supports_versions(path):
        raise HistoryError(
            "the .rbd format cannot store versions inside the file; save "
            "the model as .rbds or .rbdz to keep versions")


def record(path: str | Path, *, reason: str = "save", label: str = "",
           data: bytes | None = None,
           description: str = "",
           suffix: str | None = None,
           include_results: bool = False) -> Snapshot | None:
    """Save a version of *path* inside the file.  *include_results* (`rbdz`
    only) keeps the results the file holds with the version."""
    _require_in_file(path)
    # An older release may still hold this file's versions on this
    # computer; move them in before the new checkpoint is added.
    migrate_legacy(path)
    if _suffix(path) == ".rbds":
        return rbds_store().record(
            path, reason=reason, label=label, data=data,
            description=description, suffix=suffix,
            include_results=include_results)
    return archive_store().record(
        path, reason=reason, label=label, data=data,
        description=description, suffix=suffix,
        include_results=include_results)


def apply(path: str | Path, edits: VersionEdits) -> None:
    """Apply version-only edits to an in-file history, atomically."""
    _require_in_file(path)
    if _suffix(path) == ".rbds":
        from raptor.core.fileio import rbds_versions
        rbds_versions.rewrite_versions(path, edits)
        return
    from raptor.core.fileio import rbdz_versions
    rbdz_versions.rewrite_versions(path, edits)


def legacy_snapshots(path: str | Path) -> list[Snapshot]:
    """Versions an older release left in the state folder for *path*."""
    try:
        return default_store().snapshots(path)
    except Exception:  # noqa: BLE001 - an unreadable old store moves nothing
        return []


def snapshot_ids(path: str | Path) -> set[str]:
    """The ids in the file's own history, without reading every model."""
    suffix = _suffix(path)
    try:
        if suffix == ".rbds":
            from raptor.core.fileio.rbds_versions import (
                list_versions as list_rbds_versions)
            return {version.id for version in list_rbds_versions(path)}
        if suffix == ".rbdz":
            from raptor.core.fileio.rbdz_versions import (
                list_versions as list_archive_versions)
            return {version.id for version in list_archive_versions(path)}
        return {shot.id for shot in default_store().snapshots(path)}
    except Exception:  # noqa: BLE001 - an unreadable history asks nothing
        return set()


def legacy_edits(path: str | Path, edits: VersionEdits | None = None
                 ) -> tuple[VersionEdits | None, list[str]]:
    """The queued edits plus the versions still left on this computer.

    Returns ``(edits, ids)``: the legacy ids are the entries the caller
    should remove after a successful write, once the file really holds
    them (an unreadable one is left where it was).
    """
    legacy = legacy_snapshots(path)
    if not legacy or not in_file(path):
        return edits, []
    inside = snapshot_ids(path)
    if _suffix(path) == ".rbds":
        from raptor.core.fileio.rbds_versions import new_version_from_snapshot
    else:
        from raptor.core.fileio.rbdz_versions import new_version_from_snapshot
    add = []
    for shot in reversed(legacy):          # oldest first
        if shot.id in inside:
            continue
        try:
            add.append(new_version_from_snapshot(shot))
        except Exception:  # noqa: BLE001 - kept where it is
            continue
    if not add:
        return edits, [shot.id for shot in legacy]
    moved = VersionEdits(add=add)
    return (moved if edits is None else edits.merged(moved),
            [shot.id for shot in legacy])


def discard_migrated(path: str | Path, ids: list[str]) -> int:
    """Delete legacy entries that the file now holds; how many went."""
    if not ids or not in_file(path):
        return 0
    inside = snapshot_ids(path)
    if not inside:
        return 0
    store_ = default_store()
    removed = 0
    for sid in ids:
        if sid not in inside:
            continue
        try:
            if store_.discard(path, sid):
                removed += 1
        except Exception:  # noqa: BLE001 - retried by the next save
            continue
    return removed


def migrate_legacy(path: str | Path) -> int:
    """Move versions left in the state folder into the file.

    The file is written first; entries that could not be read or added
    stay on the computer.  How many versions the file now holds from the
    migration.
    """
    if not in_file(path) or not Path(path).is_file():
        return 0
    edits, ids = legacy_edits(path)
    if not ids:
        return 0
    added = len([new for new in (edits.add if edits else [])])
    if added:
        apply(path, VersionEdits(add=list(edits.add) if edits else []))
    # A previous run may already have added every entry and failed before
    # cleaning the state folder; remove those confirmed in the file too.
    discard_migrated(path, ids)
    return added


def copy_history(src: str | Path, dst: str | Path) -> int:
    """Copy *src*'s versions to *dst* (Save As to a new name or format).

    `.rbds` and `.rbdz` both keep their versions in the file.  Moving `.rbdz`
    versions to an `.rbds` keeps their models only; the GUI says so before
    it writes.  An `.rbd` target cannot hold versions.  Versions an older
    release left in the state folder are brought along too.
    """
    if not Path(src).is_file() or not Path(dst).is_file():
        return 0
    src_suffix, dst_suffix = _suffix(src), _suffix(dst)
    if dst_suffix not in (".rbds", ".rbdz"):
        return 0
    target = rbds_store() if dst_suffix == ".rbds" else archive_store()
    if src_suffix == ".rbd":
        return target.import_versions(dst, legacy_snapshots(src))
    copied = 0
    if src_suffix == dst_suffix:
        copied = target.copy_from(src, dst)
    else:
        source = rbds_store() if src_suffix == ".rbds" else archive_store()
        copied = target.import_versions(dst, source.snapshots(src))
    legacy = legacy_snapshots(src)
    if legacy:
        copied += target.import_versions(dst, legacy)
    return copied


def export_to_store(src: str | Path, dst: str | Path) -> int:
    """Copy in-file versions to the legacy state store (compatibility for
    callers that still need the old store)."""
    shots = snapshots(src)
    items = [{"id": s.id, "created": s.created, "reason": s.reason,
              "label": s.label, "description": s.description,
              "data": Path(s.path).read_bytes(), "suffix": ".rbds"}
             for s in reversed(shots)]
    return default_store().add_copies(dst, items, copied_from=str(src))


def shares_history(a: str | Path, b: str | Path) -> bool:
    """True when *a* and *b* name one history."""
    return HistoryStore._key(a) == HistoryStore._key(b)


def snapshots(path: str | Path) -> list[Snapshot]:
    return store_for(path).snapshots(path)


def find_versions(path: str | Path, text: str) -> list[Snapshot]:
    """The versions *text* names: the one with that ID, or else every version
    whose ID starts with it or whose label it is (in any case)."""
    shots = snapshots(path)
    text = text.strip()
    exact = [shot for shot in shots if shot.id == text]
    if exact or not text:
        return exact
    return [shot for shot in shots
            if shot.id.startswith(text)
            or shot.label.strip().casefold() == text.casefold()]


def available_snapshots(path: str | Path) -> list[Snapshot]:
    """In-file versions plus any older state-folder entries not yet moved.

    Save As uses this so a file that has not been saved since the upgrade
    still offers its old versions.
    """
    found = list(snapshots(path))
    seen = {shot.id for shot in found}
    found.extend(shot for shot in legacy_snapshots(path)
                 if shot.id not in seen)
    return found


def usage(path: str | Path) -> int:
    """Bytes the model's versions occupy (for an `.rbdz`, in the file)."""
    return store_for(path).usage(path)


def soft_limit(path: str | Path | None = None) -> int:
    """The size above which a model's history is reported as large."""
    if path is not None and supports_versions(path):
        return store_for(path).max_bytes
    return default_store().max_bytes


def digest(path: str | Path) -> str:
    """The digest the newest version of *path* has when it matches the
    file (for an `.rbdz`, its model)."""
    if _suffix(path) == ".rbds":
        from raptor.core.fileio.rbds_versions import model_digest
        return model_digest(path)
    if _suffix(path) == ".rbdz":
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
    if _suffix(path) != ".rbdz":
        return False
    return archive_store().discard_results(path, snapshot_id)


def set_label(path: str | Path, snapshot_id: str, label: str) -> bool:
    return store_for(path).set_label(path, snapshot_id, label)


def set_description(path: str | Path, snapshot_id: str, text: str) -> bool:
    """Set or clear a version's Markdown description (metadata only)."""
    return store_for(path).set_description(path, snapshot_id, text)


__all__ = [
    "KINDS", "KIND_BEFORE_RESTORE", "KIND_MANUAL", "NewVersion",
    "VersionEdits", "apply", "archive_store", "available_snapshots",
    "copy_history", "digest",
    "discard", "discard_migrated", "discard_results", "export_to_store",
    "find_versions",
    "in_file", "keeps_results", "legacy_edits", "legacy_snapshots",
    "migrate_legacy", "rbds_store", "record", "restore", "set_description",
    "set_label", "shares_history", "snapshot_ids", "snapshots",
    "soft_limit", "store", "store_for", "supports_versions", "usage",
]
