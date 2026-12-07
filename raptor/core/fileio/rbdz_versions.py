"""Versions kept inside an `.rbdz` (``versions/``).

An archive can carry its own version history: each version is a model, and
optionally the result set it had, saved on purpose by the user. Keeping them
in the file means they travel with it (copy, email, network share), and each
version's results can be deleted on their own to make the file smaller.

Layout (see ``docs/RBDZ_FORMAT.md``)::

    versions/index.json                 the list of versions (metadata)
    versions/<id>/model.rbds            the version's model
    versions/<id>/results/<entry>       its results, if kept: the same entry
                                        names and payload as ``results/``

The index is the list; an entry whose ``model.rbds`` is missing is ignored,
and ``versions/<id>/`` entries the index does not name are dropped at the
next write. ``has_results`` and the sizes are read from the entries
themselves, never trusted from the index.

Every write of an archive carries its versions over unchanged: the
compressed bytes of each ``versions/`` entry are copied as they are (no
decompression or recompression), so a save does not slow down with the size
of the history, and a version's bytes and CRC never change once written.
`write_archive` does this when it writes over an existing archive;
`rewrite_versions` changes the versions of an archive without touching its
model or results (those are copied raw too).

A reader that does not know ``versions/`` ignores it: `read_archive` and
`extract_results` only look at ``model.rbds``, ``manifest.json`` and
``results/``. The entries do count toward the archive's 10,000-entry and
4 GiB caps, and a write that would pass them is refused.
"""
from __future__ import annotations

import atexit
import hashlib
import json
import os
import re
import shutil
import struct
import tempfile
import uuid
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from raptor.core.fileio import rbdz as _z
from raptor.core.history import (
    Snapshot, clean_description, clean_label, format_bytes)

VERSIONS_DIR = "versions/"
INDEX_NAME = VERSIONS_DIR + "index.json"
INDEX_FORMAT = "raptor-studio-versions"
INDEX_VERSION = 1
VERSION_MODEL = "model.rbds"
VERSION_RESULTS = "results/"

KIND_MANUAL = "manual"
KIND_BEFORE_RESTORE = "before_restore"
KINDS = (KIND_MANUAL, KIND_BEFORE_RESTORE)
#: Automatic "Before restore" versions kept per file (oldest dropped). One
#: the user labelled or described is theirs and is never dropped.
MAX_BEFORE_RESTORE = 10
#: The index is small metadata; a huge one is malformed.
MAX_INDEX_BYTES = 8 * 1024 * 1024
#: Above this the History dialog and `list_versions` call the file large.
SOFT_LIMIT_BYTES = 1024 * 1024 * 1024

_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
_LOCAL_HEADER = struct.Struct("<4s2B4HL2L2H")
_LOCAL_SIGNATURE = b"PK\x03\x04"
#: ZIP general-purpose flags: encrypted, and "sizes in a data descriptor".
_FLAG_ENCRYPTED = 0x01
_FLAG_DATA_DESCRIPTOR = 0x08
_ZIP64_LIMIT = (1 << 31) - 1


# ---------------------------------------------------------------------------
# what a version is
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ArchiveVersion:
    """One version as the archive holds it."""
    id: str
    saved_at: str
    kind: str = KIND_MANUAL
    label: str = ""
    description: str = ""
    #: SHA-256 of the version's ``model.rbds`` bytes.
    model_hash: str = ""
    has_results: bool = False
    #: Uncompressed bytes of the version's result entries.
    results_bytes: int = 0
    #: Uncompressed bytes of its model.
    model_bytes: int = 0
    #: Bytes the version takes in the file (compressed): model + results.
    stored_bytes: int = 0
    #: ... of which its results.
    results_stored_bytes: int = 0

    def index_entry(self) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "id": self.id, "label": self.label, "saved_at": self.saved_at,
            "kind": self.kind, "model_hash": self.model_hash,
            "has_results": self.has_results,
            "results_bytes": self.results_bytes,
        }
        if self.description:
            entry["description"] = self.description
        return entry

    def is_automatic(self) -> bool:
        return (self.kind == KIND_BEFORE_RESTORE and not self.label
                and not self.description)


@dataclass
class NewVersion:
    """A version to add in a write.

    The model is, in order: `model_text` when given; else, with `from_disk`,
    the model of the archive being replaced (``versions_from``); else the
    model this write saves. Results: with `disk_results`, the replaced
    archive's ``results/`` (copied raw); otherwise `results` (the same
    sources `write_archive` takes), or none.
    """
    label: str = ""
    description: str = ""
    kind: str = KIND_MANUAL
    model_text: str | None = None
    results: dict[str, Any] | None = None
    from_disk: bool = False
    disk_results: bool = False
    #: Keep this id/time (a version brought from elsewhere); a clash or an
    #: invalid id gets a new one.
    id: str | None = None
    saved_at: str | None = None


@dataclass
class VersionEdits:
    """Changes to an archive's versions, applied by the next write."""
    add: list[NewVersion] = field(default_factory=list)
    delete: set[str] = field(default_factory=set)
    drop_results: set[str] = field(default_factory=set)
    #: Remove the results of every version (Remove Results from File).
    drop_all_results: bool = False
    labels: dict[str, str] = field(default_factory=dict)
    descriptions: dict[str, str] = field(default_factory=dict)
    #: Another archive whose versions are copied in (raw, with their
    #: results); a version whose id is already here is skipped.
    import_from: str | None = None

    def is_empty(self) -> bool:
        return not (self.add or self.delete or self.drop_results
                    or self.drop_all_results or self.labels
                    or self.descriptions or self.import_from)

    def merged(self, other: VersionEdits | None) -> VersionEdits:
        if other is None:
            return self
        return VersionEdits(
            add=[*self.add, *other.add],
            delete=self.delete | other.delete,
            drop_results=self.drop_results | other.drop_results,
            drop_all_results=self.drop_all_results or other.drop_all_results,
            labels={**self.labels, **other.labels},
            descriptions={**self.descriptions, **other.descriptions},
            import_from=other.import_from or self.import_from)


@dataclass(frozen=True)
class ArchiveUsage:
    """What an archive's bytes are spent on (sizes in the file)."""
    file_bytes: int = 0
    versions_bytes: int = 0
    version_results_bytes: int = 0
    count: int = 0
    with_results: int = 0


def valid_id(vid: Any) -> bool:
    return isinstance(vid, str) and bool(_ID_RE.fullmatch(vid)) \
        and ".." not in vid


def _new_id(model_hash: str, used: set[str]) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
    vid = f"{stamp}-{model_hash[:6] or uuid.uuid4().hex[:6]}"
    n = 1
    while vid in used:
        n += 1
        vid = f"{stamp}-{model_hash[:6]}-{n}"
    return vid


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# reading
# ---------------------------------------------------------------------------

@dataclass
class _Group:
    model: zipfile.ZipInfo | None = None
    results: dict[str, zipfile.ZipInfo] = field(default_factory=dict)


def _groups(entries: dict[str, zipfile.ZipInfo]) -> dict[str, _Group]:
    """``versions/<id>/...`` entries by id."""
    groups: dict[str, _Group] = {}
    for name, info in entries.items():
        if not name.startswith(VERSIONS_DIR) or name == INDEX_NAME:
            continue
        vid, _, tail = name[len(VERSIONS_DIR):].partition("/")
        if not tail or not valid_id(vid):
            continue
        group = groups.setdefault(vid, _Group())
        if tail == VERSION_MODEL:
            group.model = info
        elif tail.startswith(VERSION_RESULTS) and \
                len(tail) > len(VERSION_RESULTS):
            group.results[tail[len(VERSION_RESULTS):]] = info
    return groups


def _index_rows(zf: zipfile.ZipFile, entries: dict[str, zipfile.ZipInfo]
                ) -> list[dict[str, Any]]:
    info = entries.get(INDEX_NAME)
    if info is None:
        return []
    if info.file_size > MAX_INDEX_BYTES:
        raise _z.RbdzError(
            f"the versions index is {info.file_size:,} bytes; the limit is "
            f"{MAX_INDEX_BYTES:,}")
    raw = _z._read_entry(zf, info, what=INDEX_NAME)
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _z.RbdzError("the versions index is not valid JSON") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("versions"), list):
        raise _z.RbdzError("the versions index is not a version list")
    try:
        if int(doc.get("version") or 0) > INDEX_VERSION:
            raise _z.RbdzError(
                "the versions were written by a newer RAPTOR Studio")
    except (TypeError, ValueError):
        raise _z.RbdzError("the versions index has an invalid version") \
            from None
    return [row for row in doc["versions"] if isinstance(row, dict)]


def _version_of(row: dict[str, Any], group: _Group) -> ArchiveVersion:
    assert group.model is not None
    kind = row.get("kind")
    res = group.results
    return ArchiveVersion(
        id=str(row["id"]), saved_at=str(row.get("saved_at") or ""),
        kind=kind if kind in KINDS else KIND_MANUAL,
        label=clean_label(row.get("label")),
        description=clean_description(row.get("description")),
        model_hash=str(row.get("model_hash") or ""),
        has_results=bool(res),
        results_bytes=sum(i.file_size for i in res.values()),
        model_bytes=group.model.file_size,
        stored_bytes=group.model.compress_size
        + sum(i.compress_size for i in res.values()),
        results_stored_bytes=sum(i.compress_size for i in res.values()))


def _read_versions(zf: zipfile.ZipFile, entries: dict[str, zipfile.ZipInfo]
                   ) -> tuple[list[ArchiveVersion], dict[str, _Group]]:
    """The consistent list (oldest first) and every id's entries."""
    groups = _groups(entries)
    out: list[ArchiveVersion] = []
    seen: set[str] = set()
    for row in _index_rows(zf, entries):
        vid = row.get("id")
        if not valid_id(vid) or vid in seen:
            continue
        group = groups.get(str(vid))
        if group is None or group.model is None:
            continue
        seen.add(str(vid))
        out.append(_version_of(row, group))
    out.sort(key=lambda v: (v.saved_at, v.id))
    return out, groups


@dataclass
class _Source:
    """An archive opened for reading its directory: its versions, entries
    and top-level entries (by safe name, in the file's order)."""
    path: str
    versions: list[ArchiveVersion]
    groups: dict[str, _Group]
    top: dict[str, zipfile.ZipInfo]


def _open_source(path: str | os.PathLike) -> _Source:
    try:
        with zipfile.ZipFile(path, "r") as zf:
            entries = _z._entries(zf)
            versions, groups = _read_versions(zf, entries)
    except zipfile.BadZipFile as exc:
        raise _z.RbdzError(f"{path} is not a ZIP archive") from exc
    top = {name: info for name, info in entries.items()
           if not name.startswith(VERSIONS_DIR)}
    return _Source(str(path), versions, groups, top)


def list_versions(path: str | os.PathLike) -> list[ArchiveVersion]:
    """The archive's versions, newest first. Raises `RbdzError` when the
    archive or its versions index cannot be read."""
    return list(reversed(_open_source(path).versions))


def find_version(path: str | os.PathLike, vid: str) -> ArchiveVersion:
    for version in list_versions(path):
        if version.id == vid:
            return version
    raise KeyError(vid)


def read_version_model(path: str | os.PathLike, vid: str) -> str:
    """A version's model text."""
    with zipfile.ZipFile(path, "r") as zf:
        entries = _z._entries(zf)
        _versions, groups = _read_versions(zf, entries)
        group = groups.get(vid)
        if group is None or group.model is None:
            raise KeyError(vid)
        if group.model.file_size > _z.MAX_MODEL_BYTES:
            raise _z.RbdzError("the version's model is too large")
        raw = _z._read_entry(zf, group.model, what=f"version {vid}")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise _z.RbdzError(f"version {vid} is not UTF-8 text") from exc


def extract_version_results(path: str | os.PathLike, vid: str,
                            destination: str | os.PathLike, *,
                            progress: Callable[[int, int | None], None] | None = None
                            ) -> dict[str, Path]:
    """Extract one version's results into *destination*; ``{name: path}``,
    the shape `rbdz.extract_results` gives (so the GUI restores them the
    same way). Empty when the version has none.

    ``progress(done, total)`` reports uncompressed result bytes streamed,
    like `rbdz.extract_results`; it is called on the reading thread."""
    out: dict[str, Path] = {}
    target = Path(destination)
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "r") as zf:
        entries = _z._entries(zf)
        _versions, groups = _read_versions(zf, entries)
        group = groups.get(vid)
        if group is None or group.model is None:
            raise KeyError(vid)
        _z._check_unpacked(group.results.values(), _z.MAX_UNCOMPRESSED_BYTES)
        tracker = _z._Progress(
            progress, None,
            sum(info.file_size for info in group.results.values()))
        for key in sorted(group.results):
            dest = target / key
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(group.results[key]) as src, open(dest, "wb") as dst:
                while True:
                    try:
                        chunk = src.read(_z._CHUNK)
                    except _z._READ_ERRORS as exc:
                        raise _z.RbdzError(
                            f"result file {key!r} of version {vid} could not "
                            f"be read ({exc})") from exc
                    if not chunk:
                        break
                    dst.write(chunk)
                    tracker.step(len(chunk))
            out[key] = dest
        tracker.finish()
    return out


def usage(path: str | os.PathLike) -> ArchiveUsage:
    """The file's size and how much of it is versions and their results."""
    try:
        size = os.stat(path).st_size
        versions = list_versions(path)
    except (OSError, _z.RbdzError):
        return ArchiveUsage(file_bytes=0)
    return ArchiveUsage(
        file_bytes=size,
        versions_bytes=sum(v.stored_bytes for v in versions),
        version_results_bytes=sum(v.results_stored_bytes for v in versions),
        count=len(versions),
        with_results=sum(1 for v in versions if v.has_results))


def model_digest(path: str | os.PathLike) -> str:
    """SHA-256 of the archive's own ``model.rbds`` (what a version made from
    it records as `model_hash`); "" when unreadable."""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            entries = _z._entries(zf)
            info = entries.get(_z.MODEL_NAME)
            if info is None or info.file_size > _z.MAX_MODEL_BYTES:
                return ""
            return hashlib.sha256(
                _z._read_entry(zf, info, what=_z.MODEL_NAME)).hexdigest()
    except (OSError, zipfile.BadZipFile, _z.RbdzError):
        return ""


def has_versions(path: str | os.PathLike) -> bool:
    try:
        return bool(list_versions(path))
    except (OSError, _z.RbdzError):
        return False


# ---------------------------------------------------------------------------
# writing: raw copies and the plan
# ---------------------------------------------------------------------------

def _data_offset(fh: Any, info: zipfile.ZipInfo) -> int:
    fh.seek(info.header_offset)
    header = fh.read(_LOCAL_HEADER.size)
    if len(header) != _LOCAL_HEADER.size:
        raise _z.RbdzError(f"{info.filename}: truncated entry header")
    fields = _LOCAL_HEADER.unpack(header)
    if fields[0] != _LOCAL_SIGNATURE:
        raise _z.RbdzError(f"{info.filename}: bad entry header")
    return info.header_offset + _LOCAL_HEADER.size + fields[10] + fields[11]


def _copy_raw(dst: zipfile.ZipFile, name: str, fh: Any,
              info: zipfile.ZipInfo, tracker: Any) -> zipfile.ZipInfo:
    """Append *info*'s compressed bytes to *dst* as entry *name*, unchanged.

    The standard library has no public raw copy, so this writes the local
    header itself and registers the entry the way `ZipFile` does after a
    write (`filelist`, `NameToInfo`, `start_dir`); the central directory is
    then written by `ZipFile.close` as usual. The data, CRC and sizes are
    the source's, so the reader's CRC check still covers the copy.
    """
    if info.flag_bits & _FLAG_ENCRYPTED:
        raise _z.RbdzError(f"{info.filename}: encrypted entries are not "
                           "supported")
    zf: Any = dst          # the private members below are not in the stubs
    if zf._writing:                        # pragma: no cover - our own use
        raise _z.RbdzError("the archive has an open write handle")
    new = zipfile.ZipInfo(name, date_time=info.date_time)
    new.compress_type = info.compress_type
    new.external_attr = info.external_attr or (0o644 << 16)
    # Keep the compressor's own flag (LZMA's end marker); the sizes go in
    # the header, never a trailing descriptor.
    new.flag_bits = info.flag_bits & ~_FLAG_DATA_DESCRIPTOR & ~0x800
    new.CRC = info.CRC
    new.compress_size = info.compress_size
    new.file_size = info.file_size
    zip64 = (info.file_size > _ZIP64_LIMIT
             or info.compress_size > _ZIP64_LIMIT)
    start = _data_offset(fh, info)
    out = zf.fp
    out.seek(zf.start_dir)
    new.header_offset = out.tell()
    zf._writecheck(new)
    zf._didModify = True
    out.write(new.FileHeader(zip64))
    fh.seek(start)
    left = info.compress_size
    while left > 0:
        chunk = fh.read(min(_z._CHUNK, left))
        if not chunk:
            raise _z.RbdzError(f"{info.filename}: truncated entry")
        out.write(chunk)
        left -= len(chunk)
        tracker.step(len(chunk))
    zf.start_dir = out.tell()
    zf.filelist.append(new)
    zf.NameToInfo[new.filename] = new
    return new


@dataclass
class _Item:
    """One entry to write: copied raw from (path, info), or written from
    a source `rbdz._write_entry` accepts."""
    name: str
    raw: tuple[str, zipfile.ZipInfo] | None = None
    source: Any = None

    def expected(self) -> int | None:
        if self.raw is not None:
            return self.raw[1].compress_size
        return _z._expected_bytes(self.source)


@dataclass
class _Planned:
    meta: ArchiveVersion
    model: _Item
    results: list[_Item]


@dataclass
class VersionPlan:
    """The versions a write puts in the archive, resolved to entries."""
    versions: list[_Planned] = field(default_factory=list)
    #: Ids that were added by this write (for the caller's messages).
    added: list[str] = field(default_factory=list)

    def expected(self) -> list[int | None]:
        out: list[int | None] = []
        for p in self.versions:
            out.append(p.model.expected())
            out += [item.expected() for item in p.results]
        return out


def _raw(source: _Source, info: zipfile.ZipInfo) -> tuple[str, zipfile.ZipInfo]:
    return (source.path, info)


def _read_text_raw(path: str, info: zipfile.ZipInfo) -> bytes:
    with zipfile.ZipFile(path, "r") as zf:
        return _z._read_entry(zf, info, what=info.filename)


def _prefix(vid: str) -> str:
    return f"{VERSIONS_DIR}{vid}/"


def _carry(source: _Source, version: ArchiveVersion, *, results: bool,
           vid: str | None = None) -> _Planned:
    group = source.groups[version.id]
    assert group.model is not None
    vid = vid or version.id
    meta = version if vid == version.id else replace(version, id=vid)
    items = [_Item(_prefix(vid) + VERSION_RESULTS + name,
                   raw=_raw(source, group.results[name]))
             for name in sorted(group.results)] if results else []
    if not results:
        meta = replace(meta, has_results=False, results_bytes=0,
                       results_stored_bytes=0)
    return _Planned(meta, _Item(_prefix(vid) + VERSION_MODEL,
                                raw=_raw(source, group.model)), items)


def plan_versions(*, carry: _Source | None, edits: VersionEdits | None,
                  own_model: _Item, disk: _Source | None) -> VersionPlan:
    """Resolve *edits* against the versions carried from *carry*.

    *own_model* is the entry of the model this write saves (a version with
    no model text of its own takes it; its results are always explicit,
    see `NewVersion`); *disk* is
    the archive being replaced (``from_disk`` versions copy its top level).
    """
    edits = edits or VersionEdits()
    plan = VersionPlan()
    used: set[str] = set()
    if carry is not None:
        _plan_carried(plan, carry, edits, used, imported=False)
    if edits.import_from:
        _plan_carried(plan, _open_source(edits.import_from), edits, used,
                      imported=True)
    for new in edits.add:
        planned = _plan_new(new, used, own_model, disk)
        if edits.drop_all_results and planned.results:
            planned = replace(planned, results=[], meta=replace(
                planned.meta, has_results=False))
        plan.versions.append(planned)
        used.add(planned.meta.id)
        plan.added.append(planned.meta.id)
    for p in plan.versions:
        vid = p.meta.id
        if vid in edits.labels:
            p.meta = replace(p.meta, label=clean_label(edits.labels[vid]))
        if vid in edits.descriptions:
            p.meta = replace(p.meta, description=clean_description(
                edits.descriptions[vid]))
    _cap_before_restore(plan)
    return plan


def _plan_carried(plan: VersionPlan, source: _Source, edits: VersionEdits,
                  used: set[str], *, imported: bool) -> None:
    """Carry *source*'s versions into *plan* (raw), less deletions."""
    for version in source.versions:
        if version.id in edits.delete or version.id in used:
            continue
        keep_results = not (edits.drop_all_results
                            or (not imported
                                and version.id in edits.drop_results))
        plan.versions.append(_carry(source, version, results=keep_results))
        used.add(version.id)
        if imported:
            plan.added.append(version.id)


def _plan_new(new: NewVersion, used: set[str], own_model: _Item,
              disk: _Source | None) -> _Planned:
    kind = new.kind if new.kind in KINDS else KIND_MANUAL
    results: dict[str, _Item] = {}
    if new.model_text is not None:
        data = new.model_text.encode("utf-8")
        if not data.strip():
            raise _z.RbdzError("a version's model is empty")
        model = _Item("", source=data)
        model_hash = hashlib.sha256(data).hexdigest()
    elif new.from_disk:
        if disk is None or _z.MODEL_NAME not in disk.top:
            raise _z.RbdzError("there is no saved file to keep as a version")
        info = disk.top[_z.MODEL_NAME]
        model = _Item("", raw=_raw(disk, info))
        model_hash = hashlib.sha256(
            _read_text_raw(disk.path, info)).hexdigest()
    else:
        model = _Item("", raw=own_model.raw, source=own_model.source)
        model_hash = (hashlib.sha256(own_model.source).hexdigest()
                      if isinstance(own_model.source, bytes) else
                      hashlib.sha256(_read_text_raw(*own_model.raw)).hexdigest()
                      if own_model.raw is not None else "")
    if new.disk_results and disk is not None:
        results = {name[len(_z.RESULTS_DIR):]: _Item("", raw=_raw(disk, info))
                   for name, info in disk.top.items()
                   if name.startswith(_z.RESULTS_DIR)
                   and len(name) > len(_z.RESULTS_DIR)}
    elif new.results:
        for name, source in _z._normalise_results(new.results).items():
            results[name] = _Item("", source=source)
    vid = new.id if (new.id is not None and valid_id(new.id)
                     and new.id not in used) else _new_id(model_hash, used)
    meta = ArchiveVersion(
        id=vid, saved_at=new.saved_at or _now(), kind=kind,
        label=clean_label(new.label),
        description=clean_description(new.description),
        model_hash=model_hash, has_results=bool(results))
    model.name = _prefix(vid) + VERSION_MODEL
    items = []
    for name in sorted(results):
        item = results[name]
        item.name = _prefix(vid) + VERSION_RESULTS + name
        items.append(item)
    return _Planned(meta, model, items)


def _cap_before_restore(plan: VersionPlan) -> None:
    automatic = sorted((p for p in plan.versions if p.meta.is_automatic()),
                       key=lambda p: (p.meta.saved_at, p.meta.id),
                       reverse=True)
    drop = {id(p) for p in automatic[MAX_BEFORE_RESTORE:]}
    if drop:
        plan.versions = [p for p in plan.versions if id(p) not in drop]
        plan.added = [vid for vid in plan.added
                      if any(p.meta.id == vid for p in plan.versions)]


def emit_versions(zf: zipfile.ZipFile, plan: VersionPlan, profile: int,
                  tracker: Any) -> list[ArchiveVersion]:
    """Write the planned versions and the index into *zf*; the versions as
    written (oldest first)."""
    if not plan.versions:
        return []
    handles: dict[str, Any] = {}
    written: list[ArchiveVersion] = []
    try:
        for p in sorted(plan.versions,
                        key=lambda q: (q.meta.saved_at, q.meta.id)):
            model = _write_item(zf, p.model, profile, tracker, handles)
            res = [_write_item(zf, item, profile, tracker, handles)
                   for item in p.results]
            written.append(replace(
                p.meta, has_results=bool(res),
                results_bytes=sum(i.file_size for i in res),
                model_bytes=model.file_size,
                stored_bytes=model.compress_size
                + sum(i.compress_size for i in res),
                results_stored_bytes=sum(i.compress_size for i in res)))
    finally:
        for fh in handles.values():
            fh.close()
    doc = {"format": INDEX_FORMAT, "version": INDEX_VERSION,
           "versions": [v.index_entry() for v in written]}
    zf.writestr(_z._entry_info(INDEX_NAME, zipfile.ZIP_DEFLATED),
                json.dumps(doc, indent=1, sort_keys=True) + "\n")
    return written


def _write_item(zf: zipfile.ZipFile, item: _Item, profile: int, tracker: Any,
                handles: dict[str, Any]) -> zipfile.ZipInfo:
    if item.raw is not None:
        path, info = item.raw
        fh = handles.get(path)
        if fh is None:
            fh = handles[path] = open(path, "rb")  # noqa: SIM115 - closed by the caller
        return _copy_raw(zf, item.name, fh, info, tracker)
    return _z._write_entry(zf, item.name, item.source, profile, tracker)


def check_caps(zf: zipfile.ZipFile, *, pending: int = 1) -> None:
    """Refuse an archive its own reader would refuse: more entries than
    `MAX_ENTRIES` (counting *pending* still to write) or more than
    `MAX_UNCOMPRESSED_BYTES` unpacked."""
    infos = zf.infolist()
    if len(infos) + pending > _z.MAX_ENTRIES:
        raise _z.RbdzError(
            f"the file would hold {len(infos) + pending:,} entries; the "
            f"limit is {_z.MAX_ENTRIES:,}. Delete versions or their results "
            "to make room.")
    total = sum(i.file_size for i in infos)
    if total > _z.MAX_UNCOMPRESSED_BYTES:
        raise _z.RbdzError(
            f"the file would unpack to {total / (1024 ** 3):.1f} GB; the "
            f"limit is {_z.MAX_UNCOMPRESSED_BYTES / (1024 ** 3):.1f} GB. "
            "Delete versions or their results to make room.")


#: `write_archive`'s default for ``versions_from``: the file being written
#: over, when it is an archive.
SAME_FILE: Any = _z.SAME_FILE


def source_for_write(target: Path, versions_from: Any
                     ) -> _Source | None:
    """The archive whose versions a write carries over, or None.

    ``SAME_FILE`` means *target* itself: nothing when it does not exist or
    is not a ZIP at all (there is nothing to keep), but an archive whose
    versions cannot be read stops the save rather than lose them.
    """
    path = target if versions_from is SAME_FILE else versions_from
    if path is None:
        return None
    path = Path(path)
    if not path.is_file():
        if versions_from is SAME_FILE:
            return None
        raise _z.RbdzError(f"{path} does not exist")
    if versions_from is SAME_FILE and not zipfile.is_zipfile(path):
        return None
    try:
        return _open_source(path)
    except _z.RbdzError as exc:
        raise _z.RbdzError(
            f"the versions saved in {path.name} could not be read ({exc}); "
            "the file was not saved. Use Save As to write a new file "
            "without them.") from exc


def plan_for_write(target: Path, versions_from: Any,
                   edits: VersionEdits | None, model_bytes: bytes
                   ) -> VersionPlan | None:
    """`write_archive`'s versions: None when it writes none."""
    carry = source_for_write(target, versions_from)
    if carry is None and edits is None:
        return None
    return plan_versions(carry=carry, edits=edits,
                         own_model=_Item(_z.MODEL_NAME, source=model_bytes),
                         disk=carry)


# ---------------------------------------------------------------------------
# rewriting an archive's versions in place
# ---------------------------------------------------------------------------

def _replace_atomic(target: Path, write: Callable[[zipfile.ZipFile], None]
                    ) -> None:
    tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.part")
    try:
        try:
            mode = os.stat(target).st_mode & 0o777
        except OSError:
            mode = None
        with zipfile.ZipFile(tmp, "w", allowZip64=True) as zf:
            write(zf)
        if mode is not None:
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _top_model(source: _Source) -> _Item:
    if _z.MODEL_NAME not in source.top:
        raise _z.RbdzError(f"not a RAPTOR Studio archive: no {_z.MODEL_NAME}")
    return _Item(_z.MODEL_NAME, raw=_raw(source, source.top[_z.MODEL_NAME]))


def _profile(source: _Source) -> int:
    try:
        with zipfile.ZipFile(source.path) as zf:
            manifest = _z._read_manifest(zf, _z._entries(zf))
    except (zipfile.BadZipFile, _z.RbdzError, OSError):
        manifest = {}
    return _z.COMPRESSION_PROFILES.get(
        str(manifest.get("compression") or ""),
        _z.COMPRESSION_PROFILES[_z.DEFAULT_COMPRESSION])


class _Quiet:
    """A tracker that only counts (no progress callback)."""

    def __init__(self, progress: Any = None, total: int | None = None):
        self.inner = _z._Progress(progress, None, total)

    def step(self, n: int) -> None:
        self.inner.step(n)

    def check_abort(self) -> None:
        pass

    def finish(self) -> None:
        self.inner.finish()


def rewrite_versions(path: str | os.PathLike, edits: VersionEdits, *,
                     progress: Callable[[int, int | None], None] | None
                     = None) -> VersionPlan:
    """Apply *edits* to the archive's versions; its model, results,
    manifest and any other entries are copied as they are (raw).

    A version with no model text of its own (and every ``from_disk`` one)
    takes the archive's own model, and with ``disk_results`` its results.
    The file is replaced atomically. Returns the plan (``added`` names the
    new ids).
    """
    target = Path(path)
    source = _open_source(target)
    plan = plan_versions(carry=source, edits=edits,
                         own_model=_top_model(source), disk=source)
    top = [(name, info) for name, info in source.top.items()
           if name != _z.MANIFEST_NAME]
    manifest = source.top.get(_z.MANIFEST_NAME)
    known = [info.compress_size for _n, info in top] + plan.expected()
    total = None if any(n is None for n in known) else sum(
        n for n in known if n is not None)
    tracker = _Quiet(progress, total)
    profile = _profile(source)

    def write(zf: zipfile.ZipFile) -> None:
        with open(source.path, "rb") as fh:
            for name, info in sorted(top, key=lambda t: t[1].header_offset):
                _copy_raw(zf, name, fh, info, tracker)
        emit_versions(zf, plan, profile, tracker)
        check_caps(zf, pending=1 if manifest is not None else 0)
        if manifest is not None:
            with open(source.path, "rb") as fh:
                _copy_raw(zf, _z.MANIFEST_NAME, fh, manifest, tracker)

    _replace_atomic(target, write)
    tracker.finish()
    return plan


def results_meta(summary: dict[str, Any]) -> dict[str, Any]:
    """The manifest's ``results`` block from a run's ``summary.json``."""
    return {key: summary.get(key) for key in
            ("run_id", "model_hash", "num_runs", "units", "run_at",
             "model_name") if summary.get(key) is not None}


def _version_archive(source: _Source, vid: str, target: Path, *,
                     edits: VersionEdits | None, carry: bool) -> None:
    """Write *vid* of *source* as the top level of an archive at *target*:
    its model and results (raw), a fresh manifest, and (with *carry*) the
    source's versions plus *edits*."""
    group = source.groups.get(vid)
    if group is None or group.model is None:
        raise KeyError(vid)
    model_info = group.model
    model_raw = _read_text_raw(source.path, model_info)
    summary: dict[str, Any] = {}
    if "summary.json" in group.results:
        try:
            loaded = json.loads(_read_text_raw(
                source.path, group.results["summary.json"]).decode("utf-8"))
            summary = loaded if isinstance(loaded, dict) else {}
        except (ValueError, _z.RbdzError):
            summary = {}
    try:
        with zipfile.ZipFile(source.path) as zf:
            old_manifest = _z._read_manifest(zf, _z._entries(zf))
    except (zipfile.BadZipFile, _z.RbdzError):
        old_manifest = {}
    plan = plan_versions(carry=source, edits=edits,
                         own_model=_top_model(source),
                         disk=source) if carry else VersionPlan()
    tracker = _Quiet()
    profile = _profile(source)

    def write(zf: zipfile.ZipFile) -> None:
        sizes: dict[str, int] = {}
        with open(source.path, "rb") as fh:
            _copy_raw(zf, _z.MODEL_NAME, fh, model_info, tracker)
            for name in sorted(group.results):
                info = _copy_raw(zf, _z.RESULTS_DIR + name, fh,
                                 group.results[name], tracker)
                sizes[name] = info.file_size
        emit_versions(zf, plan, profile, tracker)
        check_caps(zf)
        doc = {k: v for k, v in old_manifest.items()
               if k not in ("results", "files", "model")}
        doc.update({"format": _z.FORMAT_ID, "version": _z.VERSION,
                    "created": datetime.now().isoformat(timespec="seconds")})
        doc.setdefault("generator", _generator())
        doc.setdefault("compression", _z.DEFAULT_COMPRESSION)
        doc["model"] = {**(old_manifest.get("model") or {}),
                        "name": _z.MODEL_NAME, "bytes": len(model_raw),
                        "sha256": hashlib.sha256(model_raw).hexdigest()}
        if sizes:
            doc["results"] = {**results_meta(summary),
                              "files": {k: {"bytes": v}
                                        for k, v in sizes.items()}}
            doc["save_results"] = True
        doc["files"] = {_z.MODEL_NAME: {"bytes": len(model_raw)},
                        **{_z.RESULTS_DIR + k: {"bytes": v}
                           for k, v in sizes.items()},
                        _z.MANIFEST_NAME: {}}
        zf.writestr(_z._entry_info(_z.MANIFEST_NAME, zipfile.ZIP_DEFLATED),
                    json.dumps(doc, indent=1, sort_keys=True) + "\n")

    _replace_atomic(target, write)


def _generator() -> str:
    try:
        from raptor import __version__ as v
        return f"RAPTOR Studio {v}"
    except Exception:                 # pragma: no cover - metadata only
        return "RAPTOR Studio"


def restore_in_place(path: str | os.PathLike, vid: str) -> None:
    """Make version *vid* the archive's model and results.

    The file as it was is kept first as a "Before restore" version (its
    model, and its results when it holds any). Every version is kept.
    """
    source = _open_source(path)
    holds = any(n.startswith(_z.RESULTS_DIR) for n in source.top)
    edits = VersionEdits(add=[NewVersion(
        kind=KIND_BEFORE_RESTORE, from_disk=True, disk_results=holds)])
    _version_archive(source, vid, Path(path), edits=edits, carry=True)


def export_version(path: str | os.PathLike, vid: str,
                   target: str | os.PathLike) -> Path:
    """Write version *vid* to a new file: an `.rbdz` with its model and
    results (no versions), anything else as the model text."""
    out = Path(target)
    if out.suffix.lower() == ".rbdz":
        _version_archive(_open_source(path), vid, out, edits=None,
                         carry=False)
        return out
    from raptor.core.history import _atomic_write
    _atomic_write(out, read_version_model(path, vid).encode("utf-8"))
    return out


# ---------------------------------------------------------------------------
# the store the History dialog, CLI and MCP use for an .rbdz
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ArchiveSnapshot(Snapshot):
    """A version kept inside an `.rbdz`, shaped like a history `Snapshot`.

    `path` is a private copy of the version's model as an `.rbds` (written
    on first read), so code that opens a version by path works unchanged.
    `bytes` is what the version takes in the file.
    """
    kind: str = KIND_MANUAL
    has_results: bool = False
    results_bytes: int = 0
    results_stored_bytes: int = 0
    in_file: bool = True


_REASONS = {KIND_MANUAL: "manual", KIND_BEFORE_RESTORE: "before restore"}
_cache_root: Path | None = None


def _cache() -> Path:
    global _cache_root
    if _cache_root is None or not _cache_root.is_dir():
        _cache_root = Path(tempfile.mkdtemp(prefix="raptor_versions_"))
        atexit.register(shutil.rmtree, str(_cache_root), True)
    return _cache_root


def _materialise(path: Path, version: ArchiveVersion) -> Path:
    key = hashlib.sha256(os.path.normcase(str(path.resolve()))
                         .encode("utf-8")).hexdigest()[:12]
    folder = _cache() / key / f"{version.id}-{version.model_hash[:12]}"
    out = folder / (path.stem + ".rbds")
    if not out.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        text = read_version_model(path, version.id)
        tmp = folder / f".{uuid.uuid4().hex}.part"
        tmp.write_text(text, encoding="utf-8", newline="")
        os.replace(tmp, out)
    return out


def to_snapshot(path: str | os.PathLike, version: ArchiveVersion
                ) -> ArchiveSnapshot:
    file = Path(path)
    return ArchiveSnapshot(
        id=version.id, file=str(file), created=version.saved_at,
        reason=_REASONS.get(version.kind, "manual"), label=version.label,
        bytes=version.stored_bytes, sha256=version.model_hash,
        path=_materialise(file, version), description=version.description,
        kind=version.kind, has_results=version.has_results,
        results_bytes=version.results_bytes,
        results_stored_bytes=version.results_stored_bytes)


def _model_text_of(path: Path) -> str:
    """Model text of a stored history file of any format, as `.rbds`."""
    suffix = path.suffix.lower()
    if suffix == ".rbds":
        return path.read_text(encoding="utf-8-sig")
    if suffix == ".rbdz" or zipfile.is_zipfile(path):
        return _z.read_archive(path, with_results=False).model_text
    from raptor.core.fileio.model_file import load_model_file
    from raptor.core.fileio.rbds import render_for_save
    return render_for_save(load_model_file(str(path)))


def new_version_from_snapshot(shot: Snapshot) -> NewVersion:
    """A state-dir history version as an in-file one (model only)."""
    return NewVersion(
        label=shot.label, description=shot.description,
        kind=(KIND_BEFORE_RESTORE if shot.reason == "before restore"
              else KIND_MANUAL),
        model_text=_model_text_of(Path(shot.path)), id=shot.id,
        saved_at=shot.created)


class ArchiveHistory:
    """`HistoryStore`'s interface over the versions inside `.rbdz` files.

    Reads are of the file as it is on disk. Every change rewrites the
    archive (its model and results copied raw), atomically.
    """

    max_bytes = SOFT_LIMIT_BYTES
    keeps_results = True

    def snapshots(self, file: str | os.PathLike) -> list[ArchiveSnapshot]:
        from raptor.core.history import HistoryError
        path = Path(file)
        if not path.is_file():
            return []
        try:
            return [to_snapshot(path, v) for v in list_versions(path)]
        except (OSError, _z.RbdzError) as exc:
            raise HistoryError(f"the versions in {path.name} could not be "
                               f"read: {exc}") from exc

    def snapshot(self, file: str | os.PathLike, snapshot_id: str
                 ) -> ArchiveSnapshot | None:
        return next((s for s in self.snapshots(file) if s.id == snapshot_id),
                    None)

    def usage(self, file: str | os.PathLike) -> int:
        return usage(file).versions_bytes

    def results_note_pending(self, _file: Any) -> bool:
        return False

    def clear_results_note(self, _file: Any) -> None:
        return None

    def _apply(self, file: str | os.PathLike, edits: VersionEdits,
               progress: Any = None) -> VersionPlan:
        from raptor.core.history import HistoryError
        try:
            return rewrite_versions(file, edits, progress=progress)
        except (OSError, _z.RbdzError) as exc:
            raise HistoryError(str(exc)) from exc

    def _has(self, file: str | os.PathLike, snapshot_id: str) -> bool:
        return any(s.id == snapshot_id for s in self.snapshots(file))

    def set_label(self, file: str | os.PathLike, snapshot_id: str,
                  label: str) -> bool:
        if not self._has(file, snapshot_id):
            return False
        self._apply(file, VersionEdits(labels={snapshot_id: label}))
        return True

    def set_description(self, file: str | os.PathLike, snapshot_id: str,
                        text: str) -> bool:
        if not self._has(file, snapshot_id):
            return False
        self._apply(file, VersionEdits(descriptions={snapshot_id: text}))
        return True

    def discard(self, file: str | os.PathLike, snapshot_id: str) -> bool:
        if not self._has(file, snapshot_id):
            return False
        self._apply(file, VersionEdits(delete={snapshot_id}))
        return True

    def discard_results(self, file: str | os.PathLike,
                        snapshot_id: str) -> bool:
        shot = self.snapshot(file, snapshot_id)
        if shot is None or not shot.has_results:
            return False
        self._apply(file, VersionEdits(drop_results={snapshot_id}))
        return True

    def record(self, file: str | os.PathLike, *, reason: str = "manual",
               label: str = "", data: bytes | None = None,
               description: str = "", progress: Any = None,
               suffix: str | None = None,
               include_results: bool = False) -> ArchiveSnapshot | None:
        """Add a version: the archive's own model (or the model in *data*:
        `.rbds` text with ``suffix=".rbds"``, else an archive's bytes), and
        with *include_results* the results the file holds.

        Like `HistoryStore.record`, an unchanged model (same model, and
        results only if the newest has them) names the newest version
        instead of adding one when that adds to it, and returns None when
        there is nothing to add.
        """
        from raptor.core.history import HistoryError
        path = Path(file)
        text: str | None = None
        if data is not None:
            import io
            if (suffix or "").lower() == ".rbds" or not zipfile.is_zipfile(
                    io.BytesIO(data)):
                text = data.decode("utf-8-sig")
            else:
                with zipfile.ZipFile(io.BytesIO(data)) as zf:
                    entries = _z._entries(zf)
                    if _z.MODEL_NAME not in entries:
                        raise HistoryError("the data is not a model archive")
                    text = _z._read_entry(zf, entries[_z.MODEL_NAME],
                                          what=_z.MODEL_NAME).decode(
                                              "utf-8-sig")
        digest = (hashlib.sha256(text.encode("utf-8")).hexdigest()
                  if text is not None else model_digest(path))
        holds = _z.has_result_entries(path)
        with_results = bool(include_results and holds)
        label, description = clean_label(label), clean_description(description)
        existing = self.snapshots(path)
        latest = existing[0] if existing else None
        if (latest is not None and latest.sha256 == digest
                and latest.has_results == with_results and not with_results):
            clash = ((label and latest.label and latest.label != label)
                     or (description and latest.description
                         and latest.description != description))
            if not clash:
                new_label = label or latest.label
                new_desc = description or latest.description
                if (new_label, new_desc) == (latest.label, latest.description):
                    return None
                self._apply(path, VersionEdits(
                    labels={latest.id: new_label},
                    descriptions={latest.id: new_desc}))
                return self.snapshot(path, latest.id)
        kind = (KIND_BEFORE_RESTORE if reason == "before restore"
                else KIND_MANUAL)
        plan = self._apply(path, VersionEdits(add=[NewVersion(
            label=label, description=description, kind=kind,
            model_text=text, from_disk=text is None,
            disk_results=with_results)]), progress=progress)
        return self.snapshot(path, plan.added[0]) if plan.added else None

    def read(self, snapshot: Snapshot) -> bytes:
        from raptor.core.history import HistoryError
        try:
            return read_version_model(snapshot.file, snapshot.id).encode(
                "utf-8")
        except (OSError, KeyError, _z.RbdzError) as exc:
            raise HistoryError(
                f"version {snapshot.id} is no longer available") from exc

    def restore(self, snapshot: Snapshot, target: str | os.PathLike | None
                = None) -> Path:
        """Into the archive itself (target None or the file: the version
        becomes its model and results, the file as it was kept first as a
        "Before restore" version), or written to another file."""
        from raptor.core.history import HistoryError
        file = Path(snapshot.file)
        payload = self.read(snapshot)
        if snapshot.sha256 and hashlib.sha256(payload).hexdigest() \
                != snapshot.sha256:
            raise HistoryError(
                f"version {snapshot.id} is damaged (checksum mismatch); "
                "the target was not changed")
        try:
            if target is None or Path(target).resolve() == file.resolve():
                restore_in_place(file, snapshot.id)
                return file
            return export_version(file, snapshot.id, target)
        except (KeyError, _z.RbdzError) as exc:
            raise HistoryError(str(exc)) from exc

    def import_versions(self, file: str | os.PathLike,
                        snapshots: Iterable[Snapshot]) -> int:
        """Add state-dir history versions (model only); an id already in
        the file is skipped. How many were added."""
        have = {s.id for s in self.snapshots(file)}
        add = [new_version_from_snapshot(s) for s in snapshots
               if s.id not in have]
        if not add:
            return 0
        return len(self._apply(file, VersionEdits(add=add)).added)

    def copy_from(self, src: str | os.PathLike,
                  dst: str | os.PathLike) -> int:
        """Copy *src*'s in-file versions (with their results) into *dst*."""
        if Path(src).resolve() == Path(dst).resolve():
            return 0
        return len(self._apply(dst, VersionEdits(import_from=str(src))).added)


def size_text(n: int) -> str:
    return format_bytes(n)
