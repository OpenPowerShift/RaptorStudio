"""Versions kept inside an `.rbdz` (`raptor.core.fileio.rbdz_versions`)."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from raptor.core.fileio import rbdz
from raptor.core.fileio import rbdz_versions as rv

DC1 = Path(__file__).resolve().parents[2] / "new_docs/models/DC1.rbds"
RESULTS = {"summary.json": json.dumps({"num_runs": 7, "run_id": "r1"}),
           "events.txt": "Begin_Run_1\n" + "x 1 2 3\n" * 3000}


def _model() -> str:
    return DC1.read_text(encoding="utf-8")


def _archive(tmp_path: Path, name: str = "plant.rbdz", *,
             results: dict | None = None) -> Path:
    path = tmp_path / name
    rbdz.write_archive(path, _model(), results=results,
                       created="2026-01-01T00:00:00")
    return path


def _raw_entries(path: Path, prefix: str = rv.VERSIONS_DIR
                 ) -> dict[str, tuple[int, int, bytes]]:
    """``name -> (CRC, compressed size, compressed bytes)`` read straight
    from the file, not through the decompressor."""
    out = {}
    with zipfile.ZipFile(path) as zf, open(path, "rb") as fh:
        for info in zf.infolist():
            if not info.filename.startswith(prefix) or \
                    info.filename == rv.INDEX_NAME:
                continue
            start = rv._data_offset(fh, info)
            fh.seek(start)
            out[info.filename] = (info.CRC, info.compress_size,
                                  fh.read(info.compress_size))
    return out


def _names(path: Path) -> list[str]:
    with zipfile.ZipFile(path) as zf:
        return [i.filename for i in zf.infolist()]


# -- adding and listing ------------------------------------------------------

def test_a_version_keeps_the_model_and_optionally_the_results(tmp_path):
    path = _archive(tmp_path, results=RESULTS)
    store = rv.ArchiveHistory()
    with_results = store.record(path, label="base", description="why",
                                include_results=True)
    model_only = store.record(path, label="slim")
    assert with_results is not None and model_only is not None
    versions = rv.list_versions(path)
    assert [v.label for v in versions] == ["slim", "base"]   # newest first
    slim, base = versions
    assert base.has_results and base.description == "why"
    assert base.results_bytes == sum(len(t.encode()) for t in RESULTS.values())
    assert 0 < base.results_stored_bytes < base.results_bytes
    assert not slim.has_results and slim.results_bytes == 0
    assert base.model_hash == rv.model_digest(path) == slim.model_hash
    assert rv.read_version_model(path, base.id) == _model()
    names = _names(path)
    assert f"versions/{base.id}/model.rbds" in names
    assert f"versions/{base.id}/results/events.txt" in names
    assert not any(n.startswith(f"versions/{slim.id}/results/")
                   for n in names)
    with zipfile.ZipFile(path) as zf:
        index = json.loads(zf.read(rv.INDEX_NAME))
    assert index["format"] == rv.INDEX_FORMAT
    row = next(r for r in index["versions"] if r["id"] == base.id)
    assert {k: row[k] for k in ("label", "kind", "has_results",
                                 "results_bytes", "model_hash")} == {
        "label": "base", "kind": "manual", "has_results": True,
        "results_bytes": base.results_bytes, "model_hash": base.model_hash}
    assert row["saved_at"]
    # The snapshot view: a private .rbds copy that opens as a model.
    shot = store.snapshot(path, base.id)
    assert shot is not None and shot.path.suffix == ".rbds"
    assert shot.path.read_text(encoding="utf-8") == _model()
    assert shot.has_results and shot.reason == "manual"


def test_an_unchanged_model_names_the_newest_instead_of_adding(tmp_path):
    path = _archive(tmp_path)
    store = rv.ArchiveHistory()
    first = store.record(path)
    assert first is not None
    assert store.record(path) is None                # nothing new
    named = store.record(path, label="base")
    assert named is not None and named.id == first.id
    other = store.record(path, label="other")         # a different label
    assert other is not None and other.id != first.id
    assert len(rv.list_versions(path)) == 2


def test_version_results_extract_like_the_files_own(tmp_path):
    path = _archive(tmp_path, results=RESULTS)
    shot = rv.ArchiveHistory().record(path, include_results=True)
    assert shot is not None
    seen: list[tuple[int, int | None]] = []
    files = rv.extract_version_results(
        path, shot.id, tmp_path / "out",
        progress=lambda done, total: seen.append((done, total)))
    assert sorted(files) == sorted(RESULTS)
    assert files["events.txt"].read_text() == RESULTS["events.txt"]
    assert seen and seen[-1][0] == seen[-1][1]


# -- carried over by saves ---------------------------------------------------

def test_a_save_carries_the_versions_over_byte_for_byte(tmp_path):
    path = _archive(tmp_path, results=RESULTS)
    store = rv.ArchiveHistory()
    store.record(path, label="a", include_results=True)
    store.record(path, label="b")
    before = _raw_entries(path)
    with zipfile.ZipFile(path) as zf:
        index_before = zf.read(rv.INDEX_NAME)
    assert len(before) == 1 + len(RESULTS) + 1
    # An ordinary save of an edited model, without results.
    rbdz.write_archive(path, _model() + "\n", created="2026-02-02T00:00:00")
    assert _raw_entries(path) == before
    with zipfile.ZipFile(path) as zf:
        assert zf.read(rv.INDEX_NAME) == index_before
        assert zf.testzip() is None
    assert rbdz.read_archive(path).results == {}
    assert [v.label for v in rv.list_versions(path)] == ["b", "a"]


def test_save_as_over_another_file_does_not_keep_its_versions(tmp_path):
    path = _archive(tmp_path)
    rv.ArchiveHistory().record(path, label="old")
    rbdz.write_archive(path, _model(), versions_from=None)
    assert rv.list_versions(path) == []
    assert not any(n.startswith(rv.VERSIONS_DIR) for n in _names(path))


def test_an_archive_without_versions_is_written_as_before(tmp_path):
    """No versions: no `versions/` entry, no index, and the same bytes as a
    write that carries nothing (the pre-versions writer's output)."""
    a = _archive(tmp_path, "a.rbdz", results=RESULTS)
    rbdz.write_archive(a, _model(), results=RESULTS,
                       created="2026-01-01T00:00:00")     # over itself
    b = tmp_path / "b.rbdz"
    rbdz.write_archive(b, _model(), results=RESULTS,
                       created="2026-01-01T00:00:00", versions_from=None)
    assert a.read_bytes() == b.read_bytes()
    assert _names(a) == ["model.rbds", "results/events.txt",
                         "results/summary.json", "manifest.json"]
    with zipfile.ZipFile(a) as zf:
        manifest = json.loads(zf.read("manifest.json"))
    assert not any("version" in k and k != "version" for k in manifest)


def test_readers_ignore_the_versions(tmp_path):
    path = _archive(tmp_path)
    plain = rbdz.read_archive(path)
    shot = rv.ArchiveHistory().record(path, include_results=False)
    assert shot is not None
    # Results kept only with a version are not the file's own results.
    rbdz.write_archive(path, _model(), version_edits=rv.VersionEdits(add=[
        rv.NewVersion(label="r", results=RESULTS)]),
        created="2026-01-01T00:00:00")
    again = rbdz.read_archive(path)
    assert again.model_text == plain.model_text and again.results == {}
    assert not rbdz.has_result_entries(path) and rbdz.results_size(path) == 0
    files, _ = rbdz.extract_results(path, tmp_path / "x")
    assert files == {}
    assert rbdz.load_model(path) is not None


# -- deleting ----------------------------------------------------------------

def test_delete_a_version_and_a_versions_results(tmp_path):
    path = _archive(tmp_path, results=RESULTS)
    store = rv.ArchiveHistory()
    a = store.record(path, label="a", include_results=True)
    b = store.record(path, label="b", include_results=True,
                     description="second")
    c = store.record(path, label="c")
    assert a and b and c
    top_before = _raw_entries(path, prefix="")
    size_before = path.stat().st_size
    assert store.discard_results(path, a.id)
    versions = {v.id: v for v in rv.list_versions(path)}
    assert not versions[a.id].has_results and versions[b.id].has_results
    assert path.stat().st_size < size_before
    # Everything else is untouched, byte for byte.
    after = _raw_entries(path, prefix="")
    kept = {k: v for k, v in top_before.items()
            if not k.startswith(f"versions/{a.id}/results/")}
    assert after == kept
    assert not store.discard_results(path, c.id)       # it has none
    assert store.discard(path, b.id)
    assert [v.label for v in rv.list_versions(path)] == ["c", "a"]
    assert not any(n.startswith(f"versions/{b.id}/") for n in _names(path))
    assert not store.discard(path, "nope")
    assert rbdz.read_archive(path).results.keys() == RESULTS.keys()


def test_labels_and_descriptions_change_only_the_index(tmp_path):
    path = _archive(tmp_path, results=RESULTS)
    store = rv.ArchiveHistory()
    shot = store.record(path, include_results=True)
    assert shot is not None
    entries = _raw_entries(path, prefix="")
    assert store.set_label(path, shot.id, "  named  ")
    assert store.set_description(path, shot.id, "a *note*")
    version = rv.list_versions(path)[0]
    assert (version.label, version.description) == ("named", "a *note*")
    assert _raw_entries(path, prefix="") == entries


def test_drop_all_results_keeps_the_models(tmp_path):
    path = _archive(tmp_path, results=RESULTS)
    store = rv.ArchiveHistory()
    store.record(path, label="a", include_results=True)
    store.record(path, label="b", include_results=True, description="x")
    rv.rewrite_versions(path, rv.VersionEdits(drop_all_results=True))
    assert [v.has_results for v in rv.list_versions(path)] == [False, False]
    assert rv.usage(path).version_results_bytes == 0
    assert rbdz.has_result_entries(path)           # the file's own stay


# -- restore -----------------------------------------------------------------

def test_restore_in_place_keeps_the_file_as_it_was_first(tmp_path):
    path = _archive(tmp_path, results=RESULTS)
    store = rv.ArchiveHistory()
    old = store.record(path, label="old", include_results=True)
    assert old is not None
    edited = _model().replace('"', '"', 1) + "\n"
    rbdz.write_archive(path, edited, created="2026-03-03T00:00:00")
    assert not rbdz.has_result_entries(path)
    store.restore(old)
    restored = rbdz.read_archive(path)
    assert restored.model_text == _model()
    assert restored.results.keys() == RESULTS.keys()
    assert restored.manifest["results"]["num_runs"] == 7
    assert restored.manifest["model"]["sha256"] == old.sha256
    versions = rv.list_versions(path)
    before = [v for v in versions if v.kind == rv.KIND_BEFORE_RESTORE]
    assert len(before) == 1 and not before[0].has_results
    assert rv.read_version_model(path, before[0].id) == edited
    assert any(v.id == old.id and v.has_results for v in versions)


def test_export_a_version_to_another_file(tmp_path):
    path = _archive(tmp_path, results=RESULTS)
    shot = rv.ArchiveHistory().record(path, include_results=True)
    assert shot is not None
    out = rv.export_version(path, shot.id, tmp_path / "copy.rbdz")
    copy = rbdz.read_archive(out)
    assert copy.model_text == _model() and copy.results.keys() == \
        RESULTS.keys()
    assert rv.list_versions(out) == []
    text = rv.export_version(path, shot.id, tmp_path / "copy.rbds")
    assert text.read_text(encoding="utf-8") == _model()


def test_before_restore_versions_are_capped(tmp_path):
    path = _archive(tmp_path)
    edits = rv.VersionEdits(add=[
        rv.NewVersion(kind=rv.KIND_BEFORE_RESTORE, from_disk=True,
                      saved_at=f"2026-01-01T00:00:{i:02d}+00:00")
        for i in range(rv.MAX_BEFORE_RESTORE + 3)])
    edits.add.append(rv.NewVersion(kind=rv.KIND_BEFORE_RESTORE,
                                   from_disk=True, label="keep me",
                                   saved_at="2025-01-01T00:00:00+00:00"))
    rv.rewrite_versions(path, edits)
    versions = rv.list_versions(path)
    auto = [v for v in versions if v.is_automatic()]
    assert len(auto) == rv.MAX_BEFORE_RESTORE
    assert min(v.saved_at for v in auto).endswith("00:00:03+00:00")
    assert any(v.label == "keep me" for v in versions)
    # One more drops the oldest automatic one.
    rv.rewrite_versions(path, rv.VersionEdits(add=[rv.NewVersion(
        kind=rv.KIND_BEFORE_RESTORE, from_disk=True)]))
    auto = [v for v in rv.list_versions(path) if v.is_automatic()]
    assert len(auto) == rv.MAX_BEFORE_RESTORE
    assert min(v.saved_at for v in auto).endswith("00:00:04+00:00")


# -- consistency and caps ----------------------------------------------------

def _with_extra(path: Path, extra: dict[str, bytes], index: dict) -> None:
    """Append entries and replace the index (by rewriting the zip)."""
    with zipfile.ZipFile(path) as zf:
        items = [(i.filename, zf.read(i)) for i in zf.infolist()
                 if i.filename != rv.INDEX_NAME]
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in items:
            zf.writestr(name, data)
        for name, data in extra.items():
            zf.writestr(name, data)
        zf.writestr(rv.INDEX_NAME, json.dumps(index))


def test_record_data_does_not_nest_in_file_history(tmp_path):
    from raptor.api import history
    source = tmp_path / "plant.rbds"
    source.write_text(_model(), encoding="utf-8")
    history.record(source, label="inside")
    archive = _archive(tmp_path)
    shot = rv.ArchiveHistory().record(
        archive, label="copy", data=source.read_bytes(), suffix=".rbds")
    assert shot is not None
    stored = json.loads(rv.read_version_model(archive, shot.id))
    assert "versions" not in stored and "results" not in stored


def test_the_index_and_the_entries_must_agree(tmp_path):
    path = _archive(tmp_path)
    shot = rv.ArchiveHistory().record(path, label="real")
    assert shot is not None
    rows = [{"id": shot.id, "label": "real", "saved_at": shot.created,
             "kind": "manual", "has_results": True},      # wrong: none
            {"id": shot.id, "label": "dup", "saved_at": "x"},
            {"id": "gone", "label": "no model", "saved_at": "y"},
            {"id": "../evil", "label": "bad id", "saved_at": "z"},
            "not a row"]
    _with_extra(path, {"versions/orphan/model.rbds": b"{}"},
                {"format": rv.INDEX_FORMAT, "version": 1, "versions": rows})
    versions = rv.list_versions(path)
    assert [(v.id, v.label, v.has_results) for v in versions] == [
        (shot.id, "real", False)]
    # The next write keeps only what the index and the entries agree on.
    rbdz.write_archive(path, _model(), created="2026-01-01T00:00:00")
    names = _names(path)
    assert "versions/orphan/model.rbds" not in names
    assert [v.id for v in rv.list_versions(path)] == [shot.id]


def test_an_unreadable_index_stops_the_save_and_keeps_the_file(tmp_path):
    path = _archive(tmp_path)
    rv.ArchiveHistory().record(path, label="real")
    with zipfile.ZipFile(path) as zf:
        items = [(i.filename, zf.read(i)) for i in zf.infolist()]
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in items:
            zf.writestr(name, b"{not json" if name == rv.INDEX_NAME else data)
    before = path.read_bytes()
    with pytest.raises(rbdz.RbdzError, match="could not be read"):
        rbdz.write_archive(path, _model())
    assert path.read_bytes() == before
    assert not list(tmp_path.glob("*.part"))
    # The model itself still opens.
    assert rbdz.read_archive(path, with_results=False).model_text == _model()


def test_versions_count_toward_the_entry_cap(tmp_path, monkeypatch):
    path = _archive(tmp_path, results=RESULTS)
    store = rv.ArchiveHistory()
    store.record(path, include_results=True)
    before = path.read_bytes()
    n = len(_names(path))
    monkeypatch.setattr(rbdz, "MAX_ENTRIES", n + 2)
    with pytest.raises(Exception, match="entries"):
        store.record(path, label="more", include_results=True)
    assert path.read_bytes() == before
    with pytest.raises(rbdz.RbdzError, match="entries"):
        rbdz.write_archive(path, _model(), results=RESULTS,
                           version_edits=rv.VersionEdits(add=[
                               rv.NewVersion(results=RESULTS)]))
    assert path.read_bytes() == before
    assert not list(tmp_path.glob(".*.part"))


def test_versions_count_toward_the_size_cap(tmp_path, monkeypatch):
    path = _archive(tmp_path, results=RESULTS)
    store = rv.ArchiveHistory()
    store.record(path, include_results=True)
    before = path.read_bytes()
    total = sum(i.file_size for i in zipfile.ZipFile(path).infolist())
    monkeypatch.setattr(rbdz, "MAX_UNCOMPRESSED_BYTES", total + 100)
    with pytest.raises(Exception, match="GB"):
        store.record(path, label="more", include_results=True)
    assert path.read_bytes() == before


# -- across files and formats ------------------------------------------------

def test_copy_versions_between_archives_keeps_their_results(tmp_path):
    src = _archive(tmp_path, "a.rbdz", results=RESULTS)
    store = rv.ArchiveHistory()
    shot = store.record(src, label="a", include_results=True)
    assert shot is not None
    dst = _archive(tmp_path, "b.rbdz")
    assert store.copy_from(src, dst) == 1
    assert store.copy_from(src, dst) == 0                 # idempotent
    copied = rv.list_versions(dst)
    assert [(v.id, v.label, v.has_results) for v in copied] == [
        (shot.id, "a", True)]
    src_raw = {k.split("/", 2)[2]: v for k, v in _raw_entries(src).items()}
    dst_raw = {k.split("/", 2)[2]: v for k, v in _raw_entries(dst).items()}
    assert src_raw == dst_raw
