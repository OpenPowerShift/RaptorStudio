"""Versions kept inside an `.rbds`, model-only and content-addressed."""
from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from raptor.api import history
from raptor.core.fileio import rbds
from raptor.core.fileio import rbds_versions as rv
from raptor.core.fileio.model_file import load_model_file
from raptor.core.fileio.version_edits import NewVersion, VersionEdits
from raptor.core.history import HistoryStore

DC1 = Path(__file__).resolve().parents[2] / "new_docs/models/DC1.rbds"


def _file(tmp_path: Path, name: str = "plant.rbds") -> Path:
    path = tmp_path / name
    path.write_text(DC1.read_text(encoding="utf-8"), encoding="utf-8")
    return path


def test_record_lists_and_dedupes_model_only_versions(tmp_path):
    path = _file(tmp_path)
    first = history.record(path, reason="manual", label="first")
    assert first is not None and first.in_file and not first.has_results
    assert history.record(path, reason="manual", label="first") is None
    second = history.record(path, reason="manual", label="second")
    assert second is not None and second.id != first.id
    shots = history.snapshots(path)
    assert [s.label for s in shots] == ["second", "first"]
    # Same model, two names: the model is stored once.
    assert history.usage(path) == shots[0].bytes
    assert history.digest(path) == shots[0].sha256
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert list(doc["versions"]["models"]) == [shots[0].sha256]
    assert "results" not in doc["versions"]["models"][shots[0].sha256]


def test_versions_never_keep_results(tmp_path):
    path = _file(tmp_path)
    try:
        history.record(path, label="no", include_results=True)
    except Exception as exc:  # noqa: BLE001 - the public refusal
        assert ".rbdz" in str(exc)
    else:                                        # pragma: no cover
        raise AssertionError("an .rbds version accepted results")


def test_label_description_and_delete_keep_the_model(tmp_path):
    path = _file(tmp_path)
    shot = history.record(path, label="one")
    before = load_model_file(path)
    assert history.set_label(path, shot.id, "renamed")
    assert history.set_description(path, shot.id, "**note**")
    renamed = history.snapshots(path)[0]
    assert (renamed.label, renamed.description) == ("renamed", "**note**")
    assert history.discard(path, shot.id)
    assert history.snapshots(path) == []
    after = load_model_file(path)
    assert after.sections["BLOCK_DATA"].rows == \
        before.sections["BLOCK_DATA"].rows


def test_restore_in_place_keeps_the_old_model_as_before_restore(tmp_path):
    path = _file(tmp_path)
    history.record(path, label="old")
    model = load_model_file(path)
    model.sections["BLOCK_DATA"].rows[1]["blockName"] = "Renamed"
    new_text = rbds.render_for_save(model)
    block = rv.prepare_versions(
        path, VersionEdits(add=[NewVersion(label="new")]),
        json.loads(new_text), versions_from=path)
    path.write_text(rv.embed_versions(new_text, block), encoding="utf-8")
    old = [s for s in history.snapshots(path) if s.label == "old"][0]
    old_name = load_model_file(old.path).sections["BLOCK_DATA"].rows[1][
        "blockName"]
    history.restore(path, old.id)
    reasons = [s.reason for s in history.snapshots(path)]
    assert reasons.count("before restore") == 1
    assert "new" in [s.label for s in history.snapshots(path)]
    assert load_model_file(path).sections["BLOCK_DATA"].rows[1]["blockName"] \
        == old_name


def test_a_save_embeds_the_new_version_and_keeps_the_old_ones(tmp_path):
    path = _file(tmp_path)
    history.record(path, label="one")
    model_text = rbds.render_for_save(load_model_file(path))
    doc = json.loads(model_text)
    block = rv.prepare_versions(
        path, VersionEdits(add=[NewVersion(label="two")]), doc,
        versions_from=path)
    path.write_text(rv.embed_versions(model_text, block), encoding="utf-8")
    assert [s.label for s in history.snapshots(path)] == ["two", "one"]
    # A save with no version changes carries the versions unchanged.
    again = rbds.render_for_save(load_model_file(path))
    block = rv.prepare_versions(path, None, json.loads(again),
                                versions_from=path)
    path.write_text(rv.embed_versions(again, block), encoding="utf-8")
    assert [s.label for s in history.snapshots(path)] == ["two", "one"]


def test_old_readers_keep_the_versions_key(tmp_path):
    path = _file(tmp_path)
    history.record(path, label="kept")
    doc = json.loads(path.read_text(encoding="utf-8"))
    # An older reader keeps unknown top-level keys in `rbds_extra`; the new
    # reader must not mistake the history for model content.
    assert "versions" in doc
    model = load_model_file(path)
    assert "versions" not in (model.rbds_extra or {})
    out = tmp_path / "copy.rbds"
    out.write_text(rbds.render_for_save(model), encoding="utf-8")
    assert "versions" not in out.read_text(encoding="utf-8")


def test_a_legacy_history_moves_into_the_file(tmp_path, monkeypatch):
    path = _file(tmp_path)
    state = HistoryStore(tmp_path / "state")
    monkeypatch.setattr(history, "default_store", lambda: state)
    first = state.record(path, reason="manual", label="from state",
                         description="old")
    moved = history.migrate_legacy(path)
    assert moved == 1
    assert state.snapshots(path) == []
    shots = history.snapshots(path)
    assert [(s.id, s.label, s.description) for s in shots] == [
        (first.id, "from state", "old")]


def test_migration_cleans_up_a_version_already_in_the_file(
        tmp_path, monkeypatch):
    from raptor.core.history import HistoryStore
    path = _file(tmp_path)
    state = HistoryStore(tmp_path / "state")
    monkeypatch.setattr(history, "default_store", lambda: state)
    shot = state.record(path, reason="manual", label="old")
    model = json.loads(rbds.render_for_save(load_model_file(path)))
    rv.rewrite_versions(path, VersionEdits(add=[NewVersion(
        label="old", id=shot.id, model_doc=model)]))
    assert history.migrate_legacy(path) == 0
    assert state.snapshots(path) == []
    assert [s.id for s in history.snapshots(path)] == [shot.id]


def test_an_ordinary_save_keeps_the_versions(tmp_path):
    path = _file(tmp_path)
    history.record(path, label="base")
    model = load_model_file(path)
    model.sections["BLOCK_DATA"].rows[1]["blockName"] = "Edited"
    rbds.save_rbds(model, str(path))
    assert [shot.label for shot in history.snapshots(path)] == ["base"]
    assert load_model_file(path).sections["BLOCK_DATA"].rows[1][
        "blockName"] == "Edited"


def test_a_tampered_version_is_refused_even_after_it_was_cached(tmp_path):
    path = _file(tmp_path)
    shot = history.record(path, label="base")
    assert shot.path.is_file()                 # materialise the cache
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["versions"]["models"][shot.sha256]["display_unit"] = "years"
    path.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    out = tmp_path / "old.rbds"
    with pytest.raises(Exception, match="damaged"):
        history.restore(path, shot.id, out)
    assert not out.exists()


def test_writing_past_the_version_limit_leaves_the_file_alone(
        tmp_path, monkeypatch):
    path = _file(tmp_path)
    history.record(path, label="one")
    before = path.read_bytes()
    monkeypatch.setattr(rv, "MAX_VERSIONS", 1)
    with pytest.raises(Exception, match="limit"):
        history.record(path, label="two")
    assert path.read_bytes() == before
    assert [shot.label for shot in history.snapshots(path)] == ["one"]


def test_two_threads_do_not_lose_each_others_versions(tmp_path):
    path = _file(tmp_path)
    barrier = threading.Barrier(2)

    def record(label: str) -> None:
        barrier.wait(5)
        history.record(path, reason="manual", label=label)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(record, ["A", "B"]))
    labels = {shot.label for shot in history.snapshots(path)}
    assert labels == {"A", "B"}


def test_an_rbd_cannot_hold_a_version(tmp_path):
    path = tmp_path / "plant.rbd"
    path.write_text("legacy", encoding="utf-8")
    try:
        history.record(path, reason="manual")
    except Exception as exc:  # noqa: BLE001
        assert ".rbds" in str(exc) and ".rbdz" in str(exc)
    else:                                        # pragma: no cover
        raise AssertionError("an .rbd accepted a version")
