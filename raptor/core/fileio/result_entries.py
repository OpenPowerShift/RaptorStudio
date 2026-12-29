"""The saved results a model file carries, in either container.

An `.rbdz` keeps each result file as a `results/<name>` ZIP entry; an `.rbds`
keeps the same entries under its top-level ``results`` key. Both are written
from, and read back to, the same ``{name: text}`` map, so a result set saved
in one format reopens exactly like the other:

* `entry_texts` turns the Results dock's payload (strings, line lists,
  streams, paths) into that map;
* `to_rbds_section` / `from_rbds_section` convert it to and from the `.rbds`
  form: a ``.json`` entry is stored as the JSON value it holds, any other
  entry as one string;
* `write_entries` puts the map in a folder, the shape `rbdz.extract_results`
  gives, which is what the GUI's restore reads.

Entry names go through the archive's own name check, so a hand-edited
`.rbds` cannot name a file outside the folder it is restored into.
"""
from __future__ import annotations

import bz2
import json
import os
from pathlib import Path, PureWindowsPath
from typing import Any

#: Bytes of the payload compressed to estimate an `.rbdz`'s size (see
#: `estimate_compressed`).
ESTIMATE_SAMPLE = 1024 * 1024


def entry_texts(sources: dict[str, Any] | None) -> dict[str, str]:
    """``{name: text}`` for every non-empty result source.

    A source may be a string, bytes, a path, a ``ResultStream`` or an
    iterable of lines (what `ResultsDock.archive_payload` returns); a line
    list is joined with newlines, as the archive writer streams it.
    """
    from raptor.core.fileio.rbdz import _iter_source, _safe_name
    out: dict[str, str] = {}
    for name, source in (sources or {}).items():
        clean = _safe_name(name)
        if isinstance(source, str):
            text = source
        else:
            text = b"".join(_iter_source(source)).decode("utf-8", "replace")
        if text.startswith("﻿"):
            text = text[1:]
        out[clean] = text
    return out


def name_only(name: str) -> str:
    """The file name in *name*, which may be a full path of any system."""
    path = PureWindowsPath(name)
    return path.name if path.root else name


def without_folders(texts: dict[str, str]) -> dict[str, str]:
    """The entries with the model's file name in place of its full path.

    Results saved up to 0.12.0 hold the path in `summary.json` and in the
    first line of `events.txt`; it names folders (a user, a client) on the
    computer that ran the model. An entry without a path is not changed."""
    out = dict(texts)
    try:
        summary = json.loads(out.get("summary.json", ""))
    except ValueError:
        summary = None
    if isinstance(summary, dict):
        old = str(summary.get("model_name") or "")
        if (new := name_only(old)) != old:
            out["summary.json"] = json.dumps(summary | {"model_name": new},
                                             ensure_ascii=False)
    head, newline, rest = out.get("events.txt", "").partition("\n")
    cells = head.split("\t")
    if cells[0].startswith("Event_Log") and len(cells) > 2:
        if (new := name_only(cells[2])) != cells[2]:
            cells[2] = new
            out["events.txt"] = "\t".join(cells) + newline + rest
    return out


def payload_bytes(texts: dict[str, str]) -> int:
    """Uncompressed size of the entries as UTF-8 (what an `.rbds` grows by,
    near enough: JSON escaping adds a little)."""
    return sum(len(t.encode("utf-8")) for t in texts.values())


def estimate_compressed(texts: dict[str, str]) -> int:
    """About how many bytes the entries take in an `.rbdz`.

    The first `ESTIMATE_SAMPLE` bytes of the joined entries are compressed
    with bzip2 (the `.rbdz` default) and the ratio applied to the whole.
    The result files repeat the same columns throughout, so the start is a
    fair sample; it costs well under a second however large the payload.
    """
    total = payload_bytes(texts)
    if total == 0:
        return 0
    sample = bytearray()
    for name in sorted(texts):
        sample += texts[name].encode("utf-8")
        if len(sample) >= ESTIMATE_SAMPLE:
            break
    sample = sample[:ESTIMATE_SAMPLE]
    if not sample:
        return 0
    ratio = len(bz2.compress(bytes(sample), 9)) / len(sample)
    return max(1, int(total * ratio))


def sources_payload_bytes(sources: dict[str, Any] | None) -> int:
    """Uncompressed size of the Results dock's sources (what an `.rbds`
    grows by), without holding them all in memory."""
    from raptor.core.fileio.rbdz import _expected_bytes, _iter_source
    total = 0
    for source in (sources or {}).values():
        size = _expected_bytes(source)
        total += size if size is not None else sum(
            len(chunk) for chunk in _iter_source(source))
    return total


def estimate_compressed_sources(sources: dict[str, Any] | None) -> int:
    """`estimate_compressed` for the Results dock's sources (paths,
    streams, line lists) without reading them all into memory: the size is
    each source's own where it is cheap to know, and the ratio comes from
    the first `ESTIMATE_SAMPLE` bytes."""
    from raptor.core.fileio.rbdz import _expected_bytes, _iter_source
    total = 0
    sample = bytearray()
    for name in sorted(sources or {}):
        source = (sources or {})[name]
        size = _expected_bytes(source)
        taken = 0
        for chunk in _iter_source(source):
            if len(sample) < ESTIMATE_SAMPLE:
                sample += chunk[:ESTIMATE_SAMPLE - len(sample)]
            taken += len(chunk)
            if size is not None and len(sample) >= ESTIMATE_SAMPLE:
                break
        total += size if size is not None else taken
    if not total or not sample:
        return 0
    ratio = len(bz2.compress(bytes(sample), 9)) / len(sample)
    return max(1, int(total * ratio))


def to_rbds_section(texts: dict[str, str]) -> dict[str, Any]:
    """The `.rbds` ``results`` value: ``.json`` entries as JSON values (a
    file whose text is not valid JSON stays a string), the rest as text."""
    section: dict[str, Any] = {}
    for name in sorted(texts):
        text = texts[name]
        if name.lower().endswith(".json"):
            try:
                section[name] = json.loads(text)
                continue
            except ValueError:
                pass
        section[name] = text
    return section


def from_rbds_section(section: Any) -> dict[str, str]:
    """``{name: text}`` from an `.rbds` ``results`` value.

    A JSON value is written back as compact JSON text; a string is the
    entry's text. Unsafe names and entries of the wrong shape are skipped.
    """
    from raptor.core.fileio.rbdz import RbdzError, _safe_name
    out: dict[str, str] = {}
    if not isinstance(section, dict):
        return out
    for name, value in section.items():
        try:
            clean = _safe_name(str(name))
        except RbdzError:
            continue
        if isinstance(value, str) and not clean.lower().endswith(".json"):
            out[clean] = value
        elif clean.lower().endswith(".json"):
            out[clean] = (value if isinstance(value, str)
                          else json.dumps(value, ensure_ascii=False))
    return out


def write_entries(texts: dict[str, str], destination: str | os.PathLike
                  ) -> dict[str, Path]:
    """Write each entry under *destination*; ``{name: path}``, the same
    shape `rbdz.extract_results` returns."""
    from raptor.core.fileio.rbdz import _safe_name
    target = Path(destination)
    target.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}
    for name in sorted(texts):
        clean = _safe_name(name)
        dest = target / clean
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(texts[name], encoding="utf-8", newline="")
        out[clean] = dest
    return out
