"""The history API on an `.rbdz`: its versions live in the file."""
from __future__ import annotations

import json
from pathlib import Path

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


def test_api_copy_history_across_formats(tmp_path, monkeypatch):
    from raptor.api import history as api_history
    from raptor.core.history import HistoryStore
    state = HistoryStore(tmp_path / "state")
    monkeypatch.setattr(api_history, "default_store", lambda: state)
    rbds = tmp_path / "plant.rbds"
    rbds.write_text(_model(), encoding="utf-8")
    state.record(rbds, reason="manual", label="from rbds", description="d")
    archive = _archive(tmp_path)
    # .rbds -> .rbdz: into the file.
    assert api_history.copy_history(rbds, archive) == 1
    assert api_history.copy_history(rbds, archive) == 0
    inside = api_history.snapshots(archive)
    assert [(s.label, s.description) for s in inside] == [("from rbds", "d")]
    assert state.snapshots(archive) == []
    # .rbdz -> .rbds: to the history folder, models only.
    api_history.record(archive, reason="manual", label="with results",
                       include_results=False)
    out = tmp_path / "out.rbds"
    out.write_text(_model(), encoding="utf-8")
    assert api_history.copy_history(archive, out) == 2
    shots = state.snapshots(out)
    assert sorted(s.label for s in shots) == ["from rbds", "with results"]
    assert all(s.path.suffix == ".rbds" for s in shots)
    assert state.read(shots[0]).decode("utf-8") == _model()
    assert api_history.copy_history(archive, out) == 0


def test_api_dispatch_for_an_archive(tmp_path, monkeypatch):
    from raptor.api import history as api_history
    from raptor.core.history import HistoryStore
    state = HistoryStore(tmp_path / "state")
    monkeypatch.setattr(api_history, "default_store", lambda: state)
    path = _archive(tmp_path, results=RESULTS)
    shot = api_history.record(path, reason="manual", label="x",
                              include_results=True)
    assert shot is not None and shot.has_results
    assert state.snapshots(path) == []             # nothing on the side
    assert api_history.usage(path) == rv.usage(path).versions_bytes > 0
    assert api_history.digest(path) == shot.sha256
    assert api_history.discard_results(path, shot.id)
    assert api_history.set_label(path, shot.id, "y")
    assert api_history.snapshots(path)[0].label == "y"
    assert api_history.discard(path, shot.id)
    assert api_history.snapshots(path) == []
