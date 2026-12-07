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
    api_history.record(rbds, reason="manual", label="from rbds",
                       description="d")
    archive = _archive(tmp_path)
    # .rbds -> .rbdz: into the file.
    assert api_history.copy_history(rbds, archive) == 1
    assert api_history.copy_history(rbds, archive) == 0
    inside = api_history.snapshots(archive)
    assert [(s.label, s.description) for s in inside] == [("from rbds", "d")]
    assert state.snapshots(archive) == []
    # .rbdz -> .rbds: into the document, models only.
    api_history.record(archive, reason="manual", label="with results",
                       include_results=False)
    out = tmp_path / "out.rbds"
    out.write_text(_model(), encoding="utf-8")
    assert api_history.copy_history(archive, out) == 2
    shots = api_history.snapshots(out)
    assert sorted(s.label for s in shots) == ["from rbds", "with results"]
    assert all(s.path.suffix == ".rbds" for s in shots)
    assert api_history.store_for(out).read(shots[0]) == \
        _model().encode("utf-8")
    assert api_history.copy_history(archive, out) == 0


def test_a_cli_in_place_save_keeps_the_files_versions(tmp_path):
    from raptor.api import history
    from raptor.api.workspace import Workspace
    from raptor.cli.common import save_model_back
    from raptor.core.fileio.model_file import load_model_file
    path = tmp_path / "plant.rbds"
    path.write_text(_model(), encoding="utf-8")
    workspace = Workspace(tmp_path / "ws")
    model_id = workspace.open_model(path)["model_id"]
    shot = history.record(path, reason="manual", label="base")
    save_model_back(workspace, model_id, str(path), in_place=True)
    assert [s.id for s in history.snapshots(path)] == [shot.id]
    load_model_file(path)


def test_a_workspace_edit_keeps_versions_of_its_own_model(tmp_path):
    from raptor.api import history
    from raptor.api.workspace import Workspace
    from raptor.core.fileio.model_file import load_model_file
    workspace = Workspace(tmp_path / "ws")
    model_id = workspace.register_model(load_model_file(DC1), name="plant")[
        "model_id"]
    handle = workspace.get(model_id)
    shot = history.record(handle.path, reason="manual", label="base")
    handle.rbd.sections["BLOCK_DATA"].rows[1]["blockName"] = "Edited"
    workspace.save(model_id)
    assert [s.id for s in history.snapshots(handle.path)] == [shot.id]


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
