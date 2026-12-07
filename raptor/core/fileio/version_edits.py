"""Format-neutral types for editing the versions kept inside a model file.

An `.rbdz` keeps each version's model, and optionally its results, in the
archive; an `.rbds` keeps model-only versions in its JSON document.  Both
speak the same small vocabulary here: add a version, delete one, rename or
describe one.  The format-specific writers decide what they can store.

The types live apart from either writer so the GUI, API, CLI and MCP can
queue one change without importing a format's internals.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

KIND_MANUAL = "manual"
KIND_BEFORE_RESTORE = "before_restore"
KINDS = (KIND_MANUAL, KIND_BEFORE_RESTORE)

#: Version ids are plain names in both formats: no path separators, no
#: leading dot, bounded length.
_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")


def valid_id(vid: Any) -> bool:
    return isinstance(vid, str) and bool(_ID_RE.fullmatch(vid)) \
        and ".." not in vid


def new_id(model_hash: str, used: set[str]) -> str:
    """A unique id for a version, stable in shape across the formats."""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
    vid = f"{stamp}-{model_hash[:6] or uuid.uuid4().hex[:6]}"
    n = 1
    while vid in used:
        n += 1
        vid = f"{stamp}-{model_hash[:6]}-{n}"
    return vid


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass
class NewVersion:
    """A version to add in a write.

    `model_text` and `model_doc` hold the version's model when the caller
    already has it (a version brought from elsewhere, or an edited model
    held by the API).  With neither, the writer uses the model being saved;
    with `from_disk`, the model the file holds before the write (the copy
    kept before a restore).

    The archive writer also reads `results` and `disk_results`; an `.rbds`
    version is always model-only and refuses results.
    """
    label: str = ""
    description: str = ""
    kind: str = KIND_MANUAL
    model_text: str | None = None
    model_doc: dict[str, Any] | None = None
    results: dict[str, Any] | None = None
    from_disk: bool = False
    disk_results: bool = False
    #: Keep this id/time (a version brought from elsewhere); a clash or an
    #: invalid id gets a new one.
    id: str | None = None
    saved_at: str | None = None


@dataclass
class VersionEdits:
    """Changes to a file's versions, applied by the next write."""
    add: list[NewVersion] = field(default_factory=list)
    delete: set[str] = field(default_factory=set)
    drop_results: set[str] = field(default_factory=set)
    #: Remove the results of every version (Remove Results from File).
    drop_all_results: bool = False
    labels: dict[str, str] = field(default_factory=dict)
    descriptions: dict[str, str] = field(default_factory=dict)
    #: Another archive whose versions are copied in (raw, with their
    #: results where the target supports them); a version whose id is
    #: already here is skipped.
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
