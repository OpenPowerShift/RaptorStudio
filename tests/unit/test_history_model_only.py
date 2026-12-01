"""Versions keep the model only: an `.rbdz` version holds no results, and
versions an older release stored with results are slimmed in place."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

from raptor.core.fileio import rbdz
from raptor.core.history import (
    MODEL_ONLY_KEY, RESULTS_NOTE_KEY, HistoryStore, content_digest,
)

MODEL = Path(__file__).resolve().parents[2] / "new_docs" / "models" / "DC1.rbds"
RESULTS = {"final_results.txt": "Availability\t0.99\n" * 50,
           "summary.json": json.dumps({"run_id": "abc", "num_runs": 3})}


def _archive(path: Path, *, results: dict | None = RESULTS,
             text: str | None = None) -> Path:
    rbdz.write_archive(path, text or MODEL.read_text(encoding="utf-8"),
                       results=results, created="2026-01-01T00:00:00")
    return path


def _names(blob: Path) -> list[str]:
    with zipfile.ZipFile(blob) as zf:
        return zf.namelist()


def test_recording_an_archive_stores_no_results(tmp_path):
    path = _archive(tmp_path / "plant.rbdz")
    store = HistoryStore(tmp_path / "history")
    shot = store.record(path, reason="manual", label="v1")
    assert shot is not None and shot.path.suffix == ".rbdz"
    names = _names(shot.path)
    assert not any(n.startswith(rbdz.RESULTS_DIR) for n in names)
    stored = rbdz.read_archive(shot.path)
    assert stored.model_text == MODEL.read_text(encoding="utf-8")
    assert "results" not in stored.manifest
    assert not any(str(k).startswith(rbdz.RESULTS_DIR)
                   for k in stored.manifest.get("files", {}))
    # The file and its version match (the GUI's "changed on disk" check).
    assert content_digest(path) == shot.sha256
    # Recording the same file again adds nothing: the slim form is stable.
    assert store.record(path, reason="manual") is None


def test_recording_archive_bytes_given_as_data_is_slimmed_too(tmp_path):
    path = _archive(tmp_path / "plant.rbdz")
    store = HistoryStore(tmp_path / "history")
    shot = store.record(tmp_path / "plant.rbdz", data=path.read_bytes(),
                        reason="snapshot")
    assert shot is not None
    assert not any(n.startswith(rbdz.RESULTS_DIR) for n in _names(shot.path))


def _old_history(tmp_path: Path) -> tuple[HistoryStore, Path, dict]:
    """A history as an older release left it: an .rbdz version with its
    results, and no model-only mark in the index."""
    path = _archive(tmp_path / "plant.rbdz")
    store = HistoryStore(tmp_path / "history")
    folder = store._folder(path)
    folder.mkdir(parents=True)
    raw = path.read_bytes()
    import hashlib
    digest = hashlib.sha256(raw).hexdigest()
    (folder / f"{digest}.rbdz").write_bytes(raw)
    entry = {"id": "20260101T000000000000-" + digest[:6], "file": str(path),
             "created": "2026-01-01T00:00:00+00:00", "reason": "manual",
             "label": "baseline", "description": "first *note*",
             "bytes": len(raw), "sha256": digest, "stored": f"{digest}.rbdz"}
    store._write_index(path, {"version": 1, "file": str(path),
                              "snapshots": [entry]})
    return store, path, entry


def test_an_old_version_with_results_is_slimmed_keeping_its_metadata(tmp_path):
    store, path, entry = _old_history(tmp_path)
    old_blob = store._folder(path) / entry["stored"]
    shots = store.snapshots(path)
    assert len(shots) == 1
    shot = shots[0]
    assert (shot.id, shot.label, shot.description, shot.created,
            shot.reason) == (entry["id"], "baseline", "first *note*",
                             "2026-01-01T00:00:00+00:00", "manual")
    assert shot.sha256 != entry["sha256"]
    assert not any(n.startswith(rbdz.RESULTS_DIR) for n in _names(shot.path))
    assert rbdz.read_archive(shot.path).model_text == \
        MODEL.read_text(encoding="utf-8")
    assert store.read(shot)                    # checksum matches the bytes
    assert not old_blob.exists()               # the results copy is gone
    index = json.loads(store._index_path(path).read_text())
    assert index[MODEL_ONLY_KEY] is True
    assert store.results_note_pending(path)


def test_the_migration_is_idempotent_and_the_note_clears(tmp_path):
    store, path, _ = _old_history(tmp_path)
    assert store.migrate_model_only(path) == 1
    first = store.snapshots(path)
    assert store.migrate_model_only(path) == 0
    assert store.snapshots(path) == first
    store.clear_results_note(path)
    assert not store.results_note_pending(path)
    assert store.snapshots(path) == first
    # A later record keeps the history marked (the flag survives pruning).
    store.record(path, reason="manual", label="next")
    index = json.loads(store._index_path(path).read_text())
    assert index[MODEL_ONLY_KEY] is True and RESULTS_NOTE_KEY not in index


def test_an_unreadable_old_version_is_left_alone(tmp_path):
    store, path, entry = _old_history(tmp_path)
    blob = store._folder(path) / entry["stored"]
    # A ZIP with results but no model.rbds: cannot be slimmed safely.
    with zipfile.ZipFile(blob, "w") as zf:
        zf.writestr("results/final_results.txt", "x")
    import hashlib
    entry_sha = hashlib.sha256(blob.read_bytes()).hexdigest()
    index = json.loads(store._index_path(path).read_text())
    index["snapshots"][0]["sha256"] = entry_sha
    store._write_index(path, index)
    assert store.migrate_model_only(path) == 0
    shots = store.snapshots(path)
    assert len(shots) == 1 and shots[0].path == blob and blob.is_file()


def test_a_model_only_history_is_not_touched(tmp_path):
    path = _archive(tmp_path / "plant.rbdz", results=None)
    store = HistoryStore(tmp_path / "history")
    shot = store.record(path, reason="manual")
    assert store.migrate_model_only(path) == 0
    assert store.snapshots(path)[0].path == shot.path
    assert not store.results_note_pending(path)
