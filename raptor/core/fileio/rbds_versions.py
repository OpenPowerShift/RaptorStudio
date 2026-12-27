"""Versions kept inside an `.rbds` model document.

An `.rbds` is one JSON document, so its version history travels with it.
Each version is model-only: results belong in `.rbdz` files or in the
results a file holds, never in a model version.  Identical models are
stored once, under their SHA-256, and version entries reference them, so
naming or describing the same state twice costs no extra model bytes.

Layout (see ``docs/RBDS_FORMAT.md``)::

    "versions": {
      "format": "raptor-studio-versions",
      "version": 1,
      "models": {"<sha256>": { ...an ordinary model document... }},
      "versions": [
        {"id": "...", "saved_at": "...", "kind": "manual",
         "label": "...", "description": "...", "model_hash": "<sha256>"}
      ]
    }

The stored model is the same document a `.rbds` save writes, without
`versions`, `results` and `save_results`.  A reader that does not know the
key preserves it verbatim, so an older release cannot lose the history by
saving the file.

Every write here replaces the file atomically.  A damaged version entry is
skipped when listing; restoring one verifies its hash first.
"""
from __future__ import annotations

import atexit
import hashlib
import io
import json
import os
import shutil
import tempfile
import threading
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from raptor.core.fileio import rbds as _r
from raptor.core.fileio.version_edits import (
    KIND_BEFORE_RESTORE, KIND_MANUAL, KINDS, NewVersion, VersionEdits,
    new_id, now, valid_id)
from raptor.core.images import image_keys, used_images
from raptor.core.history import (
    DEFAULT_MAX_BYTES, HistoryError, Snapshot, _atomic_write, clean_description,
    clean_label, format_bytes)

VERSIONS_KEY = "versions"
IMAGES_KEY = "images"
INDEX_FORMAT = "raptor-studio-versions"
INDEX_VERSION = 1
MODELS_KEY = "models"
MAX_VERSIONS = 10_000
#: Automatic "Before restore" versions kept per file (oldest dropped).
MAX_BEFORE_RESTORE = 10
#: Above this the History dialog and `list_versions` call the versions large.
SOFT_LIMIT_BYTES = DEFAULT_MAX_BYTES

#: Fields that are not model content: history, saved results, the writer's
#: metadata and view-only settings.  The hash is used for the Current row,
#: which has always ignored these.
_HASH_IGNORED = frozenset({
    VERSIONS_KEY, "results", "save_results", "meta", "view",
    "view_transform", "debug"})

#: One re-entrant lock per file, so two threads editing the same
#: document cannot both read the old versions and overwrite each other.
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(path: str | os.PathLike) -> threading.RLock:
    key = os.path.normcase(str(Path(path).resolve()))
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.RLock())


# ---------------------------------------------------------------------------
# documents and hashes
# ---------------------------------------------------------------------------

def _read_document(path: str | os.PathLike) -> dict[str, Any]:
    """The parsed `.rbds` document, or `HistoryError` naming the problem."""
    file = Path(path)
    try:
        text = file.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise HistoryError(f"cannot read {file}: {exc}") from exc
    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise HistoryError(f"{file.name} is not valid JSON: {exc}") from exc
    if not isinstance(doc, dict) or doc.get("format") != _r.FORMAT_ID:
        raise HistoryError(f"{file.name} is not a RAPTOR Studio .rbds model")
    return doc


def model_doc(doc: dict[str, Any]) -> dict[str, Any]:
    """The model part of a document: no versions, results or save flag."""
    model = {key: value for key, value in doc.items()
             if key not in (VERSIONS_KEY, "results", "save_results")}
    if IMAGES_KEY in model:
        # The file's pictures include those only its versions use.
        images = used_images(model.get("annotations"), model.pop(IMAGES_KEY))
        if images:
            model[IMAGES_KEY] = images
    if model.get("version") == _r.VERSION \
            and not image_keys(model.get("annotations")):
        # A picture in an old version is no part of this model.
        model["version"] = _r.VERSION_WITHOUT_IMAGES
    return model


def _pack_images(doc: dict[str, Any], block: dict[str, Any]
                 ) -> tuple[dict[str, Any], dict[str, Any]]:
    """`doc` and `block` as they are stored: every picture once, in the
    document's own `images`, however many versions show it."""
    images = dict(used_images(doc.get("annotations"), doc.get(IMAGES_KEY)))
    models: dict[str, Any] = {}
    for name, model in (block.get(MODELS_KEY) or {}).items():
        if IMAGES_KEY in model:
            images.update(model[IMAGES_KEY])
            model = {k: v for k, v in model.items() if k != IMAGES_KEY}
        models[name] = model
    doc = {k: v for k, v in doc.items() if k != IMAGES_KEY}
    if images:
        doc[IMAGES_KEY] = {key: images[key] for key in sorted(images)}
        doc["version"] = _r.VERSION
    elif doc.get("version") == _r.VERSION \
            and not image_keys(doc.get("annotations")):
        # The last version that showed a picture may be the one just deleted.
        doc["version"] = _r.VERSION_WITHOUT_IMAGES
    return doc, {**block, MODELS_KEY: models}


def _unpack_images(model: dict[str, Any], images: Any) -> dict[str, Any]:
    """A stored version's model with its own pictures back in it."""
    if IMAGES_KEY in model:
        return model
    found = used_images(model.get("annotations"), images)
    return {**model, IMAGES_KEY: found} if found else model


def _canonical(model: dict[str, Any]) -> bytes:
    body = {key: value for key, value in model.items()
            if key not in _HASH_IGNORED}
    return json.dumps(body, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def model_hash(model: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical(model)).hexdigest()


def model_digest(path: str | os.PathLike) -> str:
    """The hash of the file's model, ignoring its history and view state.
    "" when the file cannot be read as an `.rbds` model."""
    try:
        return model_hash(model_doc(_read_document(path)))
    except (OSError, HistoryError):
        return ""


def model_text(model: dict[str, Any]) -> str:
    """A version's model as the text an `.rbds` file holds."""
    return json.dumps(model, indent=1, ensure_ascii=False)


def model_size(model: dict[str, Any]) -> int:
    return len(model_text(model).encode("utf-8"))


def _write_document(path: str | os.PathLike, doc: dict[str, Any]) -> None:
    text = json.dumps(doc, indent=1, ensure_ascii=False)
    _atomic_write(Path(path), text.encode("utf-8"))


# ---------------------------------------------------------------------------
# the versions block
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RbdsVersion:
    """One version as the `.rbds` document holds it."""
    id: str
    saved_at: str
    kind: str = KIND_MANUAL
    label: str = ""
    description: str = ""
    model_hash: str = ""
    model: dict[str, Any] | None = None

    def index_entry(self) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "id": self.id, "saved_at": self.saved_at, "kind": self.kind,
            "label": self.label, "model_hash": self.model_hash,
        }
        if self.description:
            entry["description"] = self.description
        return entry

    def is_automatic(self) -> bool:
        return (self.kind == KIND_BEFORE_RESTORE and not self.label
                and not self.description)


def _block(doc: dict[str, Any]) -> dict[str, Any]:
    raw = doc.get(VERSIONS_KEY)
    if raw is None:
        return {"format": INDEX_FORMAT, "version": INDEX_VERSION,
                MODELS_KEY: {}, "versions": []}
    if not isinstance(raw, dict):
        raise HistoryError("the versions block is not an object")
    try:
        version = int(raw.get("version") or 0)
    except (TypeError, ValueError):
        raise HistoryError("the versions block has an invalid version") \
            from None
    if version > INDEX_VERSION:
        raise HistoryError("the versions were written by a newer RAPTOR "
                           "Studio")
    models = raw.get(MODELS_KEY)
    rows = raw.get("versions")
    if models is None:
        models = {}
    if not isinstance(models, dict) or not isinstance(rows, list):
        raise HistoryError("the versions block is malformed")
    if len(rows) > MAX_VERSIONS:
        raise HistoryError(
            f"the file has {len(rows):,} versions; the limit is "
            f"{MAX_VERSIONS:,}")
    return {"format": INDEX_FORMAT, "version": INDEX_VERSION,
            MODELS_KEY: {str(k): _unpack_images(v, doc.get(IMAGES_KEY))
                         for k, v in models.items()
                         if isinstance(v, dict)},
            "versions": [dict(row) for row in rows
                         if isinstance(row, dict)]}


def _records(block: dict[str, Any]) -> list[RbdsVersion]:
    """Valid versions, oldest first.  A repeated id is ignored."""
    models = block.get(MODELS_KEY) or {}
    out: list[RbdsVersion] = []
    seen: set[str] = set()
    for row in block.get("versions", []):
        vid = row.get("id")
        digest = row.get("model_hash")
        model = models.get(str(digest)) if isinstance(digest, str) else None
        if not valid_id(vid) or not isinstance(digest, str) \
                or not isinstance(model, dict) or vid in seen:
            continue
        kind = row.get("kind")
        seen.add(str(vid))
        out.append(RbdsVersion(
            id=str(vid), saved_at=str(row.get("saved_at") or ""),
            kind=kind if kind in KINDS else KIND_MANUAL,
            label=clean_label(row.get("label")),
            description=clean_description(row.get("description")),
            model_hash=digest, model=model))
    out.sort(key=lambda v: (v.saved_at, v.id))
    return out


def _rows(block: dict[str, Any]) -> list[dict[str, Any]]:
    """The index rows that name a valid model, keeping unknown keys."""
    models = block.get(MODELS_KEY) or {}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in block.get("versions", []):
        vid = row.get("id")
        digest = row.get("model_hash")
        if not valid_id(vid) or not isinstance(digest, str) \
                or not isinstance(models.get(digest), dict) or vid in seen:
            continue
        seen.add(str(vid))
        out.append(dict(row))
    return out


def _cap_before_restore(block: dict[str, Any]) -> None:
    rows = _rows(block)
    automatic = sorted(
        (row for row in rows
         if row.get("kind") == KIND_BEFORE_RESTORE
         and not clean_label(row.get("label"))
         and not clean_description(row.get("description"))),
        key=lambda row: (str(row.get("saved_at") or ""),
                         str(row.get("id") or "")), reverse=True)
    drop = {str(row.get("id")) for row in automatic[MAX_BEFORE_RESTORE:]}
    if drop:
        block["versions"] = [row for row in block.get("versions", [])
                             if str(row.get("id")) not in drop]


def _garbage_collect(block: dict[str, Any]) -> None:
    in_use = {str(row.get("model_hash") or "")
              for row in _rows(block)}
    models = block.get(MODELS_KEY) or {}
    block[MODELS_KEY] = {name: model for name, model in models.items()
                         if name in in_use}


def _clean_block(block: dict[str, Any]) -> dict[str, Any] | None:
    """Drop unnamed models, cap automatic entries and remove empty blocks."""
    _cap_before_restore(block)
    _garbage_collect(block)
    rows = _rows(block)
    if not rows:
        return None
    block["versions"] = sorted(
        rows, key=lambda row: (str(row.get("saved_at") or ""),
                               str(row.get("id") or "")))
    block["format"] = INDEX_FORMAT
    block["version"] = INDEX_VERSION
    return block


# ---------------------------------------------------------------------------
# applying edits
# ---------------------------------------------------------------------------

def _model_from_bytes(data: bytes | str, suffix: str | None = None
                      ) -> dict[str, Any]:
    """A model document from bytes/text in any format we can read."""
    kind = (suffix or "").lower()
    raw = data.encode("utf-8") if isinstance(data, str) else data
    if kind == ".rbdz" or (kind != ".rbds" and zipfile.is_zipfile(
            io.BytesIO(raw))):
        from typing import cast
        from raptor.core.fileio import rbdz
        try:
            text = rbdz.read_archive(cast(Any, io.BytesIO(raw)),
                                     with_results=False).model_text
        except Exception as exc:  # noqa: BLE001 - one message for callers
            raise HistoryError(f"cannot read the version's archive: {exc}") \
                from exc
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HistoryError("the version's model is not UTF-8 text") \
                from exc
    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise HistoryError(f"the version's model is not valid JSON: {exc}") \
            from exc
    if not isinstance(doc, dict) or doc.get("format") != _r.FORMAT_ID:
        raise HistoryError("the version's model is not a RAPTOR Studio .rbds "
                           "document")
    return model_doc(doc)


def _model_of(path: str | os.PathLike) -> str:
    """Model text of a stored file of any format, as `.rbds`."""
    file = Path(path)
    suffix = file.suffix.lower()
    if suffix == ".rbds":
        return file.read_text(encoding="utf-8-sig")
    if suffix == ".rbdz" or zipfile.is_zipfile(file):
        from raptor.core.fileio import rbdz
        return rbdz.read_archive(file, with_results=False).model_text
    from raptor.core.fileio.model_file import load_model_file
    from raptor.core.fileio.rbds import render_for_save
    return render_for_save(load_model_file(str(file)))


def new_version_from_snapshot(shot: Snapshot) -> NewVersion:
    """A state-folder history entry as an in-file `.rbds` version."""
    model = _model_from_bytes(_model_of(shot.path), ".rbds")
    return NewVersion(
        label=shot.label, description=shot.description,
        kind=(KIND_BEFORE_RESTORE if shot.reason == "before restore"
              else KIND_MANUAL),
        model_doc=model, id=shot.id, saved_at=shot.created)


def _new_model(new: NewVersion, save_model: dict[str, Any] | None,
               file_model: dict[str, Any] | None) -> dict[str, Any]:
    if new.model_doc is not None:
        return model_doc(new.model_doc)
    if new.model_text is not None:
        return _model_from_bytes(new.model_text, ".rbds")
    if new.from_disk and file_model is not None:
        return model_doc(file_model)
    if save_model is not None:
        return model_doc(save_model)
    if file_model is not None:
        return model_doc(file_model)
    raise HistoryError("there is no model to keep as a version")


def apply_edits(doc: dict[str, Any], edits: VersionEdits | None, *,
                save_model: dict[str, Any] | None = None,
                file_model: dict[str, Any] | None = None
                ) -> dict[str, Any] | None:
    """Apply *edits* to *doc*'s versions; the new block, or None.

    `save_model` is the model this write saves (a version with no model of
    its own takes it); `file_model` is the model the file held before the
    write (the one a `from_disk` version keeps).  Either may be None when
    the caller knows there is none.
    """
    block = _block(doc)
    edits = edits or VersionEdits()
    models = dict(block.get(MODELS_KEY) or {})
    rows = _rows(block)
    have = {str(row.get("id")) for row in rows}
    for new in edits.add:
        model = _new_model(new, save_model, file_model)
        digest = model_hash(model)
        models.setdefault(digest, model)
        vid = new.id if (new.id is not None and valid_id(new.id)
                         and new.id not in have) else new_id(digest, have)
        kind = new.kind if new.kind in KINDS else KIND_MANUAL
        row: dict[str, Any] = {
            "id": vid, "saved_at": new.saved_at or now(), "kind": kind,
            "label": clean_label(new.label),
            "description": clean_description(new.description),
            "model_hash": digest,
        }
        rows.append(row)
        have.add(vid)
    rows = [row for row in rows
            if str(row.get("id")) not in edits.delete]
    for row in rows:
        vid = str(row.get("id") or "")
        if vid in edits.labels:
            row["label"] = clean_label(edits.labels[vid])
        if vid in edits.descriptions:
            row["description"] = clean_description(edits.descriptions[vid])
        if not str(row.get("description") or "").strip():
            row.pop("description", None)
    if len(rows) > MAX_VERSIONS:
        raise HistoryError(
            f"the file would hold {len(rows):,} versions; the limit is "
            f"{MAX_VERSIONS:,}. Delete versions to make room.")
    block.update({MODELS_KEY: models, "versions": rows})
    return _clean_block(block)


def _set_versions(doc: dict[str, Any], block: dict[str, Any] | None
                  ) -> dict[str, Any]:
    out = dict(doc)
    if block is None:
        out.pop(VERSIONS_KEY, None)
        block = {}
    out, packed = _pack_images(out, block)
    if block:
        out[VERSIONS_KEY] = packed
    return out


# ---------------------------------------------------------------------------
# reading
# ---------------------------------------------------------------------------

def list_versions(path: str | os.PathLike) -> list[RbdsVersion]:
    """The file's versions, newest first.  Raises `HistoryError` when the
    document or its versions block cannot be read."""
    return list(reversed(_records(_block(_read_document(path)))))


def find_version(path: str | os.PathLike, vid: str) -> RbdsVersion:
    for version in list_versions(path):
        if version.id == vid:
            return version
    raise KeyError(vid)


def read_version_model(path: str | os.PathLike, vid: str) -> str:
    version = find_version(path, vid)
    assert version.model is not None
    return model_text(version.model)


def has_versions(path: str | os.PathLike) -> bool:
    try:
        return bool(list_versions(path))
    except (OSError, HistoryError):
        return False


@dataclass(frozen=True)
class RbdsUsage:
    """What a `.rbds` file's bytes are spent on (sizes in the file)."""
    file_bytes: int = 0
    versions_bytes: int = 0
    count: int = 0
    with_results: int = 0


def usage(path: str | os.PathLike) -> RbdsUsage:
    try:
        size = os.stat(path).st_size
        block = _block(_read_document(path))
    except (OSError, HistoryError):
        return RbdsUsage()
    records = _records(block)
    models = block.get(MODELS_KEY) or {}
    used = {version.model_hash for version in records}
    return RbdsUsage(
        file_bytes=size,
        # a picture is stored once for the file, so it is no version's cost
        versions_bytes=sum(model_size({k: v for k, v in models[name].items()
                                       if k != IMAGES_KEY}) for name in used
                           if isinstance(models.get(name), dict)),
        count=len(records))


# ---------------------------------------------------------------------------
# writing
# ---------------------------------------------------------------------------

class RbdsHistory:
    """`HistoryStore`'s interface over the versions inside `.rbds` files."""

    in_file = True
    keeps_results = False
    max_bytes = SOFT_LIMIT_BYTES

    def snapshots(self, file: str | os.PathLike) -> list[Snapshot]:
        path = Path(file)
        if not path.is_file():
            return []
        try:
            return [_snapshot(path, v) for v in list_versions(path)]
        except (OSError, HistoryError) as exc:
            if isinstance(exc, HistoryError):
                raise
            raise HistoryError(f"the versions in {path.name} could not be "
                               f"read: {exc}") from exc

    def snapshot(self, file: str | os.PathLike, snapshot_id: str
                 ) -> Snapshot | None:
        return next((s for s in self.snapshots(file) if s.id == snapshot_id),
                    None)

    def usage(self, file: str | os.PathLike) -> int:
        return usage(file).versions_bytes

    def results_note_pending(self, _file: Any) -> bool:
        return False

    def clear_results_note(self, _file: Any) -> None:
        return None

    def set_label(self, file: str | os.PathLike, snapshot_id: str,
                  label: str) -> bool:
        if self.snapshot(file, snapshot_id) is None:
            return False
        rewrite_versions(file, VersionEdits(labels={snapshot_id: label}))
        return True

    def set_description(self, file: str | os.PathLike, snapshot_id: str,
                        text: str) -> bool:
        if self.snapshot(file, snapshot_id) is None:
            return False
        rewrite_versions(file, VersionEdits(
            descriptions={snapshot_id: text}))
        return True

    def discard(self, file: str | os.PathLike, snapshot_id: str) -> bool:
        if self.snapshot(file, snapshot_id) is None:
            return False
        rewrite_versions(file, VersionEdits(delete={snapshot_id}))
        return True

    def discard_results(self, _file: str | os.PathLike,
                        _snapshot_id: str) -> bool:
        return False

    def record(self, file: str | os.PathLike, *, reason: str = "manual",
               label: str = "", data: bytes | None = None,
               description: str = "", progress: Any = None,
               suffix: str | None = None,
               include_results: bool = False) -> Snapshot | None:
        with _lock_for(file):
            return self._record_locked(
                file, reason=reason, label=label, data=data,
                description=description, progress=progress, suffix=suffix,
                include_results=include_results)

    def _record_locked(self, file: str | os.PathLike, *,
                       reason: str = "manual",
                       label: str = "", data: bytes | None = None,
                       description: str = "", progress: Any = None,
                       suffix: str | None = None,
                       include_results: bool = False) -> Snapshot | None:
        if include_results:
            raise HistoryError("an .rbds version keeps the model only; "
                               "save as .rbdz to keep results with versions")
        path = Path(file)
        doc = _read_document(path)
        if data is not None:
            model = _model_from_bytes(data, suffix)
        else:
            model = model_doc(doc)
        digest = model_hash(model)
        label, description = clean_label(label), clean_description(description)
        existing = self.snapshots(path)
        latest = existing[0] if existing else None
        if latest is not None and latest.sha256 == digest:
            clash = ((label and latest.label and latest.label != label)
                     or (description and latest.description
                         and latest.description != description))
            if not clash:
                new_label = label or latest.label
                new_desc = description or latest.description
                if (new_label, new_desc) == (latest.label,
                                             latest.description):
                    return None
                rewrite_versions(path, VersionEdits(
                    labels={latest.id: new_label},
                    descriptions={latest.id: new_desc}))
                return self.snapshot(path, latest.id)
        kind = (KIND_BEFORE_RESTORE if reason == "before restore"
                else KIND_MANUAL)
        new = NewVersion(label=label, description=description, kind=kind,
                         model_doc=model)
        block = apply_edits(doc, VersionEdits(add=[new]), save_model=model,
                            file_model=model_doc(doc))
        added = [row.get("id") for row in (block or {}).get("versions", [])
                 if str(row.get("id")) not in
                 {r.get("id") for r in _rows(_block(doc))}]
        _write_document(path, _set_versions(doc, block))
        return self.snapshot(path, str(added[0])) if added else None

    def read(self, snapshot: Snapshot) -> bytes:
        # Always read the source file: the materialised snapshot path is a
        # cache the caller may have opened History with before the file was
        # edited, and restore must never trust a stale copy.
        try:
            payload = read_version_model(snapshot.file, snapshot.id).encode(
                "utf-8")
            if snapshot.sha256:
                model = _model_from_bytes(payload, ".rbds")
                if model_hash(model) != snapshot.sha256:
                    raise HistoryError(
                        f"version {snapshot.id} is damaged (checksum "
                        "mismatch)")
            return payload
        except (OSError, KeyError) as exc:
            raise HistoryError(
                f"version {snapshot.id} is no longer available") from exc

    def restore(self, snapshot: Snapshot, target: str | os.PathLike | None
                = None) -> Path:
        file = Path(snapshot.file)
        payload = self.read(snapshot)
        expected = snapshot.sha256
        if expected:
            try:
                model = _model_from_bytes(payload, ".rbds")
                damaged = model_hash(model) != expected
            except HistoryError:
                damaged = True
            if damaged:
                raise HistoryError(
                    f"version {snapshot.id} is damaged (checksum mismatch); "
                    "the target was not changed")
        if target is None or Path(target).resolve() == file.resolve():
            restore_in_place(file, snapshot.id)
            return file
        return export_version(file, snapshot.id, target)

    def import_versions(self, file: str | os.PathLike,
                        snapshots: Any) -> int:
        """Add versions brought from elsewhere, model only; an id already
        in the file is skipped.  How many were added."""
        with _lock_for(file):
            doc = _read_document(file)
            have = {row.get("id") for row in _rows(_block(doc))}
            add: list[NewVersion] = []
            for shot in snapshots:
                if shot.id in have:
                    continue
                try:
                    add.append(new_version_from_snapshot(shot))
                except (OSError, HistoryError):
                    continue
            if not add:
                return 0
            block = apply_edits(doc, VersionEdits(add=add),
                                file_model=model_doc(doc))
            before = len(_rows(_block(doc)))
            _write_document(file, _set_versions(doc, block))
            return max(0, len(_rows(_block(doc) if block is None else block))
                       - before)

    def copy_from(self, src: str | os.PathLike,
                  dst: str | os.PathLike) -> int:
        if Path(src).resolve() == Path(dst).resolve():
            return 0
        with _lock_for(dst):
            shots = list_versions(src)
            doc = _read_document(dst)
            have = {row.get("id") for row in _rows(_block(doc))}
            add = [NewVersion(
                label=version.label, description=version.description,
                kind=version.kind, model_doc=version.model, id=version.id,
                saved_at=version.saved_at)
                for version in shots if version.id not in have]
            if not add:
                return 0
            block = apply_edits(doc, VersionEdits(add=add),
                                file_model=model_doc(doc))
            _write_document(dst, _set_versions(doc, block))
            return len(add)


# ---------------------------------------------------------------------------
# writing for a save, and in-place operations
# ---------------------------------------------------------------------------

def prepare_versions(path: str | os.PathLike, edits: VersionEdits | None,
                     save_model: dict[str, Any], *,
                     versions_from: str | os.PathLike | None = None
                     ) -> dict[str, Any] | None:
    """The versions block a save of *save_model* should write.

    `versions_from` is the file whose existing versions are carried; the
    default is *path* itself.  Pass None for a new file (no history).
    """
    source: dict[str, Any] = {}
    if versions_from is not None and Path(versions_from).is_file():
        source = _read_document(versions_from)
    if edits is None and not source.get(VERSIONS_KEY):
        return None
    block = apply_edits(source, edits, save_model=save_model,
                        file_model=model_doc(source) if source else None)
    return block


def embed_versions(text: str, block: dict[str, Any] | None) -> str:
    """*text* (a model document) with *block* added as `versions`."""
    if not block or not block.get("versions"):
        return text
    if any(IMAGES_KEY in model
           for model in (block.get(MODELS_KEY) or {}).values()):
        return json.dumps(_set_versions(json.loads(text), block), indent=1,
                          ensure_ascii=False)
    body = text.rstrip()
    if not body.endswith("}"):
        raise HistoryError("not an .rbds document")
    tail = ',\n "versions": ' + json.dumps(
        block, ensure_ascii=False, indent=1)
    return body[:-1].rstrip() + tail + "\n}"


def rewrite_versions(path: str | os.PathLike, edits: VersionEdits) -> None:
    """Apply version-only *edits* to an `.rbds`, keeping its model as it is.

    The file is replaced atomically.  Used for labels, descriptions,
    deletion and an automatic "Before restore" copy.
    """
    with _lock_for(path):
        doc = _read_document(path)
        block = apply_edits(doc, edits, save_model=model_doc(doc),
                            file_model=model_doc(doc))
        _write_document(path, _set_versions(doc, block))


def restore_in_place(path: str | os.PathLike, vid: str) -> None:
    """Make version *vid* the file's model and keep the old one as an
    automatic `before_restore` version."""
    file = Path(path)
    with _lock_for(file):
        doc = _read_document(file)
        found = find_version(file, vid)
        assert found.model is not None
        current = model_doc(doc)
        block = apply_edits(
            doc, VersionEdits(add=[NewVersion(
                kind=KIND_BEFORE_RESTORE, model_doc=current)]),
            save_model=current, file_model=current)
        restored = dict(found.model)
        restored.pop(VERSIONS_KEY, None)
        restored.pop("results", None)
        restored.pop("save_results", None)
        _write_document(file, _set_versions(restored, block))


def export_version(path: str | os.PathLike, vid: str,
                   target: str | os.PathLike) -> Path:
    """Write version *vid* to *target*: an `.rbdz` when asked, else the
    model document (no versions)."""
    text = read_version_model(path, vid)
    out = Path(target)
    if out.suffix.lower() == ".rbdz":
        from raptor.core.fileio import rbdz
        rbdz.write_archive(out, text)
        return out
    _atomic_write(out, text.encode("utf-8"))
    return out


# ---------------------------------------------------------------------------
# snapshots for the History window
# ---------------------------------------------------------------------------

_REASONS = {KIND_MANUAL: "manual", KIND_BEFORE_RESTORE: "before restore"}
_cache_root: Path | None = None


def _cache() -> Path:
    global _cache_root
    if _cache_root is None or not _cache_root.is_dir():
        _cache_root = Path(tempfile.mkdtemp(prefix="raptor_rbds_versions_"))
        atexit.register(shutil.rmtree, str(_cache_root), True)
    return _cache_root


def _materialise(path: Path, version: RbdsVersion) -> Path:
    assert version.model is not None
    key = hashlib.sha256(
        os.path.normcase(str(path.resolve())).encode("utf-8")).hexdigest()[:12]
    folder = _cache() / key / version.id
    out = folder / "model.rbds"
    fresh = False
    if out.is_file():
        try:
            cached = json.loads(out.read_text(encoding="utf-8-sig"))
            fresh = isinstance(cached, dict) \
                and model_hash(cached) == version.model_hash
        except (OSError, ValueError):
            fresh = False
    if not fresh:
        folder.mkdir(parents=True, exist_ok=True)
        _atomic_write(out, model_text(version.model).encode("utf-8"))
    return out


@dataclass(frozen=True)
class RbdsSnapshot(Snapshot):
    """A version kept inside an `.rbds`, shaped like a history `Snapshot`."""
    in_file: bool = True
    has_results: bool = False
    results_bytes: int = 0
    results_stored_bytes: int = 0


def _snapshot(path: Path, version: RbdsVersion) -> RbdsSnapshot:
    assert version.model is not None
    return RbdsSnapshot(
        id=version.id, file=str(path), created=version.saved_at,
        reason=_REASONS.get(version.kind, "manual"), label=version.label,
        bytes=model_size(version.model), sha256=version.model_hash,
        path=_materialise(path, version), description=version.description)


def size_text(n: int) -> str:
    return format_bytes(n)
