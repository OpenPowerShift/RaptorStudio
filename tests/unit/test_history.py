"""Version history: record, dedupe, retention and restore."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from raptor.core.history import HistoryStore


DC1 = (Path(__file__).resolve().parents[2]
       / "new_docs" / "models" / "DC1.rbds")


def _model(tmp_path: Path, text: str = "model-v1") -> Path:
    path = tmp_path / "plant.rbds"
    path.write_text(text, encoding="utf-8")
    return path


def _rbds_model(tmp_path: Path) -> Path:
    path = tmp_path / "plant.rbds"
    path.write_text(DC1.read_text(encoding="utf-8"), encoding="utf-8")
    return path


def test_a_save_records_one_version_and_dedupes_identical_bytes(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    first = store.record(path, reason="save")
    assert first is not None and first.reason == "save"
    assert store.record(path, reason="save") is None       # same bytes
    path.write_text("model-v2", encoding="utf-8")
    second = store.record(path, reason="manual", label="before change")
    assert second is not None and second.id != first.id
    shots = store.snapshots(path)
    assert [s.label for s in shots[:2]] == ["before change", ""]
    assert shots[0].sha256 != shots[1].sha256


def test_restore_writes_the_chosen_version_and_keeps_the_history(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    old = store.record(path)
    path.write_text("model-v2", encoding="utf-8")
    store.record(path)
    store.restore(old)
    assert path.read_text() == "model-v1"
    assert len(store.snapshots(path)) == 2


def test_restore_can_write_a_copy(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    shot = store.record(path)
    copy = tmp_path / "copy.rbds"
    store.restore(shot, copy)
    assert copy.read_text() == "model-v1"
    assert path.read_text() == "model-v1"


def test_retention_keeps_the_newest_versions_and_deletes_files(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history", keep=2, max_bytes=10_000)
    ids = []
    for i in range(4):
        path.write_text(f"model-{i}", encoding="utf-8")
        shot = store.record(path)
        ids.append(shot.id)
    shots = store.snapshots(path)
    assert [s.id for s in shots] == [ids[3], ids[2]]
    files = {p.name for p in (tmp_path / "history").rglob("*.rbds")}
    assert len(files) == 2


def test_bytes_can_be_recorded_before_they_reach_disk(tmp_path):
    path = tmp_path / "plant.rbds"
    store = HistoryStore(tmp_path / "history")
    shot = store.record(path, data=b"in-memory model")
    assert shot is not None
    assert store.read(shot) == b"in-memory model"


def test_delete_removes_only_the_named_version(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    first = store.record(path)
    path.write_text("model-v2", encoding="utf-8")
    store.record(path)
    assert store.discard(path, first.id)
    assert [s.id for s in store.snapshots(path)] != [first.id]
    assert not first.path.exists()


def test_the_cli_lists_snapshots_and_restores_a_copy(tmp_path, capsys):
    from raptor.cli.main import main
    from raptor.api import history
    from raptor.core.fileio.model_file import load_model_file
    path = _rbds_model(tmp_path)
    first = history.record(path, reason="manual")
    assert main(["history", str(path)]) == 0
    out = capsys.readouterr().out
    assert first.id in out and "manual" in out

    copy = tmp_path / "old.rbds"
    assert main(["history", str(path), "--restore", first.id,
                 "-o", str(copy)]) == 0
    load_model_file(copy)
    assert "restored" in capsys.readouterr().out


def test_the_cli_takes_the_start_of_an_id_or_a_label(tmp_path, capsys):
    from raptor.cli.main import main
    from raptor.api import history

    def trials(file):
        return json.loads(file.read_text(encoding="utf-8"))["experiment"]["trials"]

    def edit_trials(file, n):
        doc = json.loads(file.read_text(encoding="utf-8"))
        doc["experiment"]["trials"] = n
        file.write_text(json.dumps(doc), encoding="utf-8")

    path = _rbds_model(tmp_path)
    edit_trials(path, 10)
    first = history.record(path, reason="manual", label="Baseline")
    edit_trials(path, 11)
    second = history.record(path, reason="manual", label="Q1")
    edit_trials(path, 12)
    out = tmp_path / "old.rbds"

    def restore(name):
        out.unlink(missing_ok=True)
        code = main(["history", str(path), "--restore", name, "-o", str(out)])
        return code, capsys.readouterr().err

    assert restore("baseline")[0] == 0
    assert trials(out) == 10
    assert restore(second.id[:-1])[0] == 0
    assert trials(out) == 11
    code, err = restore(first.id[:2])          # both start with the century
    assert code == 2 and not out.exists()
    assert first.id in err and second.id in err and "Baseline" in err
    code, err = restore("nothing")
    assert code == 2 and "no version" in err


def test_restore_checks_the_checksum_and_leaves_the_target_alone(tmp_path):
    from raptor.core.history import HistoryError
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    shot = store.record(path)
    shot.path.write_bytes(b"corrupt")
    before = path.read_text()
    with pytest.raises(HistoryError, match="checksum"):
        store.restore(shot)
    assert path.read_text() == before


def test_restore_preserves_mode_and_writes_through_a_symlink(tmp_path):
    real = _model(tmp_path)
    real.chmod(0o664)
    link = tmp_path / "link.rbds"
    link.symlink_to(real)
    store = HistoryStore(tmp_path / "history")
    shot = store.record(real)
    real.write_text("new", encoding="utf-8")
    store.restore(shot, link)
    assert link.is_symlink()
    assert real.read_text() == "model-v1"
    assert (real.stat().st_mode & 0o777) == 0o664


def test_a_corrupt_index_is_recovered_from_snapshot_files(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    first = store.record(path)
    path.write_text("model-v2", encoding="utf-8")
    second = store.record(path)
    store._index_path(path).write_text("not json", encoding="utf-8")
    shots = store.snapshots(path)
    assert {s.sha256 for s in shots} == {first.sha256, second.sha256}
    assert all(s.reason == "recovered" for s in shots)


def test_recovered_versions_still_verify_their_checksum(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    first = store.record(path)
    path.write_text("model-v2", encoding="utf-8")
    store.record(path)
    store._index_path(path).write_text("not json", encoding="utf-8")
    recovered = next(s for s in store.snapshots(path)
                     if s.sha256 == first.sha256)
    assert recovered.sha256                     # computed during recovery
    store.restore(recovered)
    assert path.read_text() == "model-v1"


def test_histories_are_per_file_even_for_identical_content(tmp_path):
    a = tmp_path / "a.rbds"
    b = tmp_path / "b.rbds"
    a.write_text("same", encoding="utf-8")
    b.write_text("same", encoding="utf-8")
    store = HistoryStore(tmp_path / "history")
    store.record(a)
    assert store.snapshots(b) == []
    assert len(store.snapshots(a)) == 1


def test_a_label_on_unchanged_bytes_names_an_unlabelled_newest_version(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    shot = store.record(path)
    named = store.record(path, label="before upgrade")
    assert named is not None and named.id == shot.id
    assert [s.label for s in store.snapshots(path)] == ["before upgrade"]
    # the same label again changes nothing
    assert store.record(path, label="before upgrade") is None
    assert store.set_label(path, shot.id, "")
    assert store.snapshots(path)[0].label == ""


def test_a_different_label_on_unchanged_bytes_adds_a_version_and_keeps_the_old(
        tmp_path):
    """Overwriting the newest label destroyed the user's earlier name."""
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    first = store.record(path, label="A", reason="save")
    second = store.record(path, label="B", reason="manual")
    assert second is not None and second.id != first.id
    shots = store.snapshots(path)
    assert [(s.label, s.reason) for s in shots] == [("B", "manual"),
                                                    ("A", "save")]
    assert shots[0].sha256 == shots[1].sha256
    assert shots[0].path == shots[1].path        # one stored file
    assert shots[0].path.read_bytes() == shots[1].path.read_bytes()
    # a repeat of the newest label is still a no-op
    assert store.record(path, label="B") is None


def test_a_different_description_on_unchanged_bytes_adds_a_version(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    first = store.record(path, description="one")
    second = store.record(path, description="two")
    assert second is not None and second.id != first.id
    assert [s.description for s in store.snapshots(path)] == ["two", "one"]


def test_deleting_or_pruning_one_of_two_identical_versions_keeps_the_other(
        tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history", keep=30)
    first = store.record(path, label="A")
    second = store.record(path, label="B")
    assert store.discard(path, second.id)
    assert first.path.is_file()
    assert store.restore(store.snapshot(path, first.id),
                         tmp_path / "back.rbds").read_text() == "model-v1"


def test_the_byte_cap_keeps_the_newest_versions_and_removes_the_rest(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history", keep=30, max_bytes=2_500)
    ids = []
    for i in range(3):
        path.write_text(f"{i}" * 1_000, encoding="utf-8")
        ids.append(store.record(path).id)
    assert [s.id for s in store.snapshots(path)] == [ids[2], ids[1]]
    assert len(list((tmp_path / "history").rglob("*.rbds"))) == 2


def test_one_version_larger_than_the_byte_cap_is_still_kept(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history", keep=30, max_bytes=100)
    path.write_text("x" * 500, encoding="utf-8")
    big = store.record(path).id
    path.write_text("y" * 500, encoding="utf-8")
    newest = store.record(path).id
    assert [s.id for s in store.snapshots(path)] == [newest]
    assert big != newest


def test_index_entries_cannot_point_outside_the_history_folder(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    shot = store.record(path)
    outside = tmp_path / "outside.rbds"
    outside.write_text("secret", encoding="utf-8")
    index = store._index_path(path)
    doc = json.loads(index.read_text(encoding="utf-8"))
    doc["snapshots"].append(dict(doc["snapshots"][0],
                                 id="escape", stored="../outside.rbds"))
    index.write_text(json.dumps(doc), encoding="utf-8")
    assert [s.id for s in store.snapshots(path)] == [shot.id]


def test_recovered_index_survives_repeated_lists_and_a_new_record(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    first = store.record(path)
    path.write_text("model-v2", encoding="utf-8")
    second = store.record(path)
    store._index_path(path).write_text("not json", encoding="utf-8")
    want = {first.sha256, second.sha256}
    assert {s.sha256 for s in store.snapshots(path)} == want
    assert {s.sha256 for s in store.snapshots(path)} == want
    path.write_text("model-v3", encoding="utf-8")
    store.record(path)
    assert want <= {s.sha256 for s in store.snapshots(path)}


def test_a_labelled_version_is_pinned_against_the_retention_caps(tmp_path):
    """"Save this one" must survive ordinary pruning."""
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history", keep=2, max_bytes=10_000)
    first = store.record(path, label="baseline")
    ids = {first.id}
    for n in range(2, 7):
        path.write_text(f"model-v{n}", encoding="utf-8")
        ids.add(store.record(path).id)
    kept = {s.id for s in store.snapshots(path)}
    assert first.id in kept, "the labelled version was pruned"
    # the unlabelled ones still obey `keep`
    assert len([s for s in store.snapshots(path) if not s.label]) == 2

    # clearing the label makes it eligible again
    store.set_label(path, first.id, "")
    path.write_text("model-v8", encoding="utf-8")
    store.record(path)
    assert first.id not in {s.id for s in store.snapshots(path)}


def test_a_description_is_metadata_that_survives_relabel_and_recovery(tmp_path):
    from raptor.core.history import MAX_DESCRIPTION
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    shot = store.record(path, label="v1", description="# Why\n\n- one\r\n- two")
    assert shot.description == "# Why\n\n- one\n- two"
    assert store.snapshots(path)[0].description == shot.description
    # metadata only: the bytes and checksum are untouched
    assert shot.path.read_text() == "model-v1"
    before = shot.sha256
    assert store.set_description(path, shot.id, "changed **note**")
    assert store.snapshots(path)[0].description == "changed **note**"
    assert store.snapshots(path)[0].sha256 == before
    store.set_label(path, shot.id, "renamed")
    assert store.snapshots(path)[0].description == "changed **note**"
    assert not store.set_description(path, "nope", "x")
    assert store.set_description(path, shot.id, "  \n ")
    assert store.snapshots(path)[0].description == ""
    import json
    assert all("description" not in e for e in json.loads(
        store._index_path(path).read_text())["snapshots"])
    store.set_description(path, shot.id, "x" * (MAX_DESCRIPTION + 50))
    assert len(store.snapshots(path)[0].description) == MAX_DESCRIPTION


def test_an_index_without_descriptions_still_loads(tmp_path):
    import json
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    shot = store.record(path, label="old")
    index = store._index_path(path)
    doc = json.loads(index.read_text())
    assert all("description" not in e for e in doc["snapshots"])
    assert store.snapshots(path)[0].description == ""
    assert store.snapshots(path)[0].id == shot.id


def test_a_description_on_unchanged_bytes_describes_the_newest_version(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    shot = store.record(path, description="first note")
    # a blank description leaves the note alone and adds nothing
    assert store.record(path) is None
    assert store.snapshots(path)[0].description == "first note"
    # a different note is not allowed to overwrite the first: new version
    other = store.record(path, description="second note")
    assert other is not None and other.id != shot.id
    assert [s.description for s in store.snapshots(path)] == [
        "second note", "first note"]
    assert store.record(path, description="second note") is None
    store.set_description(path, other.id, "")
    named = store.record(path, description="third note")   # newest has none
    assert named is not None and named.id == other.id
    assert len(store.snapshots(path)) == 2
    # a label alone keeps the description
    relabel = store.record(path, label="named")
    assert relabel is not None and relabel.description == "third note"


def test_a_described_version_is_pinned_like_a_labelled_one(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history", keep=2)
    first = store.record(path, description="keep me")
    for n in range(4):
        path.write_text(f"model-{n}")
        store.record(path)
    assert first.id in [s.id for s in store.snapshots(path)]


def test_a_recovered_index_keeps_rebuilding_without_descriptions(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    store.record(path, description="lost with the index")
    store._index_path(path).write_text("{ not json")
    shots = store.snapshots(path)
    assert len(shots) == 1 and shots[0].description == ""


def test_the_cli_describes_and_lists_a_description(tmp_path, capsys):
    import json
    from raptor.cli.main import main
    from raptor.api import history
    path = _rbds_model(tmp_path)
    notes = tmp_path / "notes.md"
    notes.write_text("## Notes\n\n- checked", encoding="utf-8")
    assert main(["history", str(path), "--snapshot",
                 "--description-file", str(notes)]) == 0
    shot = history.snapshots(path)[0]
    assert shot.description == "## Notes\n\n- checked"
    assert main(["history", str(path), "--describe", shot.id,
                 "--description", "inline **text**"]) == 0
    assert history.snapshots(path)[0].description == "inline **text**"
    capsys.readouterr()
    assert main(["history", str(path), "-f", "json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["snapshots"][0]["description"] == "inline **text**"
    assert main(["history", str(path)]) == 0
    assert "[described]" in capsys.readouterr().out
    assert main(["history", str(path), "--describe", shot.id,
                 "--description", ""]) == 0
    assert history.snapshots(path)[0].description == ""
    # option misuse and unknown versions
    for argv in (["--description", "x"],
                 ["--describe", shot.id],
                 ["--describe", shot.id, "--description", "a",
                  "--description-file", str(notes)]):
        assert main(["history", str(path), *argv]) == 2
    assert main(["history", str(path), "--describe", "nope",
                 "--description", "x"]) == 2


# -- explicit checkpoints, shared storage, retention ---------------------------

def _stored_files(store, path):
    return sorted(p.name for p in store._folder(path).iterdir()
                  if p.suffix in (".rbds", ".rbd", ".rbdz"))


def test_identical_bytes_are_stored_once_for_two_entries(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    first = store.record(path, reason="manual", label="A")
    second = store.record(path, reason="manual", label="B")
    assert second is not None and second.id != first.id
    assert len(store.snapshots(path)) == 2
    assert len(_stored_files(store, path)) == 1
    assert store.usage(path) == len(b"model-v1")        # counted once


def test_deleting_one_of_two_sharing_entries_keeps_the_file(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    first = store.record(path, reason="manual", label="A")
    second = store.record(path, reason="manual", label="B")
    assert store.discard(path, second.id)
    assert len(_stored_files(store, path)) == 1
    assert store.read(store.snapshot(path, first.id)) == b"model-v1"
    assert store.discard(path, first.id)
    assert _stored_files(store, path) == []


def test_pruning_an_automatic_entry_keeps_a_file_a_checkpoint_shares(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history", keep=1)
    store.record(path, reason="before restore")
    kept = store.record(path, reason="manual", label="same bytes")
    for n in range(3):
        path.write_text(f"other-{n}", encoding="utf-8")
        store.record(path, reason="before restore")
    assert store.read(store.snapshot(path, kept.id)) == b"model-v1"


def test_explicit_versions_survive_beyond_keep_and_the_byte_cap(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history", keep=2, max_bytes=300)
    ids = []
    for n in range(6):
        path.write_text(f"{n}" * 200, encoding="utf-8")
        shot = store.record(path, reason="manual" if n % 2 else "snapshot",
                            label="x" if n < 3 else "")
        ids.append(shot.id)
    assert {s.id for s in store.snapshots(path)} == set(ids)
    assert store.usage(path) > store.max_bytes     # reported, not deleted


def test_before_restore_copies_are_pruned_by_count_and_bytes(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history", keep=2, max_bytes=10_000)
    keep = store.record(path, reason="manual")
    auto = []
    for n in range(4):
        path.write_text(f"auto-{n}", encoding="utf-8")
        auto.append(store.record(path, reason="before restore").id)
    ids = [s.id for s in store.snapshots(path)]
    assert keep.id in ids
    assert [i for i in ids if i != keep.id] == [auto[3], auto[2]]
    small = HistoryStore(tmp_path / "h2", keep=30, max_bytes=2_500)
    out = []
    for i in range(3):
        path.write_text(f"{i}" * 1_000, encoding="utf-8")
        out.append(small.record(path, reason="before restore").id)
    assert [s.id for s in small.snapshots(path)] == [out[2], out[1]]


def test_a_legacy_index_keeps_its_names_and_old_saves_are_prunable(tmp_path):
    """An index written before content-addressing: own stored names, reason
    "save" entries are automatic, a labelled one is not."""
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history", keep=1)
    folder = store._folder(path)
    folder.mkdir(parents=True)
    entries = []
    for n, (reason, label) in enumerate(
            [("save", "named"), ("save", ""), ("save", ""), ("manual", "")]):
        sid = f"2026010{n + 1}T000000000000-abc{n:03d}"
        data = f"legacy-{n}".encode()
        (folder / f"{sid}.rbds").write_bytes(data)
        import hashlib
        entries.append({"id": sid, "file": str(path),
                        "created": f"2026-01-0{n + 1}T00:00:00",
                        "reason": reason, "label": label,
                        "bytes": len(data),
                        "sha256": hashlib.sha256(data).hexdigest(),
                        "stored": f"{sid}.rbds"})
    (folder / "index.json").write_text(json.dumps(
        {"version": 1, "file": str(path), "snapshots": entries}))
    assert len(store.snapshots(path)) == 4
    path.write_text("new", encoding="utf-8")
    store.record(path, reason="manual")
    reasons = [(s.reason, s.label) for s in store.snapshots(path)]
    # unlabelled legacy saves pruned down to keep=1 (the newest of them)
    assert reasons.count(("save", "")) == 1
    assert ("save", "named") in reasons and ("manual", "") in reasons
    assert store.snapshot(path, entries[0]["id"]).path.name == \
        entries[0]["stored"]


def test_a_rebuilt_index_finds_shared_and_archive_files(tmp_path):
    path = tmp_path / "plant.rbdz"
    path.write_bytes(b"PK-archive-1")
    store = HistoryStore(tmp_path / "history")
    store.record(path, reason="manual", label="A")
    store.record(path, reason="manual", label="B")
    path.write_bytes(b"PK-archive-2")
    store.record(path, reason="manual")
    store._index_path(path).write_text("not json", encoding="utf-8")
    shots = store.snapshots(path)
    assert len(shots) == 2                      # one entry per stored file
    assert {store.read(s) for s in shots} == {b"PK-archive-1",
                                              b"PK-archive-2"}
    assert all(s.sha256 and s.created for s in shots)


def test_record_streams_the_file_with_progress_and_leaves_no_temp(tmp_path):
    from raptor.core.history import HistoryStore
    src = tmp_path / "big.rbdz"
    src.write_bytes(b"x" * (3 * 1024 * 1024 + 17))
    store = HistoryStore(tmp_path / "hist")
    seen: list = []
    shot = store.record(src, reason="manual",
                        progress=lambda d, t: seen.append((d, t)))
    assert shot is not None and shot.bytes == src.stat().st_size
    dones = [d for d, _ in seen]
    assert dones == sorted(dones) and seen[-1][0] == seen[-1][1] == shot.bytes
    assert shot.path.read_bytes() == src.read_bytes()
    assert not list((tmp_path / "hist").rglob("*.part"))
    # unchanged: no new entry, and the staged copy is removed
    assert store.record(src, reason="manual") is None
    assert not list((tmp_path / "hist").rglob("*.part"))
    # a failure while copying leaves neither a temp file nor an entry
    src.write_bytes(b"y" * 2_000_000)

    def boom(_d, _t):
        raise RuntimeError("stop")
    import pytest
    with pytest.raises(RuntimeError):
        store.record(src, reason="manual", progress=boom)
    assert not list((tmp_path / "hist").rglob("*.part"))
    assert len(store.snapshots(src)) == 1


# -- robustness: lock, transient errors, pending deletions, orphans ---------

def test_the_windows_lock_fallback_excludes_and_breaks_stale_locks(
        tmp_path, monkeypatch):
    import os
    import time

    from raptor.core import history
    monkeypatch.setattr(history, "_fcntl", None)          # as on Windows
    lock = tmp_path / "h" / "index.lock"
    marker = lock.with_name("index.lock.excl")
    with history._file_lock(lock):
        assert marker.exists()                            # really held
    assert not marker.exists()                            # released
    # A lock file left by a crashed process is broken once it is stale.
    marker.write_text("")
    old = time.time() - history.LOCK_STALE_SECONDS - 5
    os.utime(marker, (old, old))
    with history._file_lock(lock):
        assert marker.exists()
    assert not marker.exists()
    # A fresh one is waited for, then taken after the timeout.
    marker.write_text("")
    monkeypatch.setattr(history, "LOCK_TIMEOUT_SECONDS", 0.2)
    started = time.monotonic()
    with history._file_lock(lock):
        pass
    assert time.monotonic() - started >= 0.15


def test_the_windows_fallback_serialises_record(tmp_path, monkeypatch):
    from raptor.core import history
    monkeypatch.setattr(history, "_fcntl", None)
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    assert store.record(path, reason="manual") is not None
    assert len(store.snapshots(path)) == 1


def test_a_transient_read_error_never_rebuilds_or_loses_labels(
        tmp_path, monkeypatch):
    from raptor.core import history
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    store.record(path, reason="manual", label="keep me")
    index = store._index_path(path)
    real = Path.read_text

    def flaky(self, *a, **k):
        if self == index:
            raise PermissionError("locked by a scanner")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", flaky)
    monkeypatch.setattr(history.time, "sleep", lambda s: None)
    with pytest.raises(history.HistoryError, match="cannot read"):
        store.snapshots(path)
    monkeypatch.setattr(Path, "read_text", real)
    assert not list(index.parent.glob("index.json.corrupt-*"))
    assert [s.label for s in store.snapshots(path)] == ["keep me"]


def test_a_transient_error_that_clears_is_retried(tmp_path, monkeypatch):
    from raptor.core import history
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    store.record(path, reason="manual", label="kept")
    index = store._index_path(path)
    real = Path.read_text
    calls = {"n": 0}

    def once(self, *a, **k):
        if self == index and calls["n"] < 2:
            calls["n"] += 1
            raise OSError("share hiccup")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", once)
    monkeypatch.setattr(history.time, "sleep", lambda s: None)
    assert [s.label for s in store.snapshots(path)] == ["kept"]


def test_a_badly_shaped_index_is_quarantined(tmp_path):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    store.record(path, reason="manual", label="x")
    store._index_path(path).write_text("[1, 2]", encoding="utf-8")
    assert len(store.snapshots(path)) == 1                # rebuilt
    assert list(store._index_path(path).parent.glob("index.json.corrupt-*"))


def test_a_deleted_last_version_is_not_resurrected_when_unlink_fails(
        tmp_path, monkeypatch):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    shot = store.record(path, reason="manual", label="only")
    real = Path.unlink

    def locked(self, *a, **k):
        if self == shot.path:
            raise PermissionError("open in another process")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", locked)
    assert store.discard(path, shot.id)
    assert store.snapshots(path) == []                    # not re-added
    assert store.snapshots(path) == []
    monkeypatch.setattr(Path, "unlink", real)
    # The next write retries the deletion and clears the record.
    path.write_text("model-v2", encoding="utf-8")
    store.record(path, reason="manual")
    assert not shot.path.exists()
    assert "deleted" not in json.loads(
        store._index_path(path).read_text(encoding="utf-8"))


def test_re_saving_deleted_bytes_makes_a_version_again(tmp_path, monkeypatch):
    path = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    shot = store.record(path, reason="manual")
    real = Path.unlink
    monkeypatch.setattr(Path, "unlink", lambda self, *a, **k: (_ for _ in ()).throw(
        PermissionError("busy")) if self == shot.path else real(self, *a, **k))
    store.discard(path, shot.id)
    again = store.record(path, reason="manual", label="back")
    assert again is not None
    assert [s.label for s in store.snapshots(path)] == ["back"]


def test_old_orphan_part_files_are_swept_on_open(tmp_path):
    import os
    import time
    root = tmp_path / "history"
    folder = root / "abc"
    folder.mkdir(parents=True)
    old = folder / "stage.old.part"
    new = folder / "stage.new.part"
    for p in (old, new):
        p.write_bytes(b"x")
    stale = time.time() - 7200
    os.utime(old, (stale, stale))
    HistoryStore(root)
    assert not old.exists() and new.exists()


def test_copy_history_carries_ids_labels_descriptions_and_bytes(tmp_path):
    src = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    first = store.record(src, reason="manual", label="base",
                         description="first *note*")
    src.write_text("model-v2", encoding="utf-8")
    second = store.record(src, reason="manual", label="")
    dst = tmp_path / "plant.rbdz"
    assert store.copy_history(src, dst) == 2
    copied = store.snapshots(dst)
    assert [s.id for s in copied] == [second.id, first.id]
    assert copied[1].label == "base"
    assert copied[1].description == "first *note*"
    assert copied[1].created == first.created
    assert store.read(copied[1]) == b"model-v1"
    assert store.read(copied[0]) == b"model-v2"
    assert all(Path(s.file) == dst for s in copied)
    index = json.loads(store._index_path(dst).read_text())
    assert {e["copied_from"] for e in index["snapshots"]} == {str(src)}
    # The source history is untouched.
    assert [s.id for s in store.snapshots(src)] == [second.id, first.id]
    assert store.read(store.snapshots(src)[1]) == b"model-v1"


def test_copy_history_skips_versions_the_target_already_has(tmp_path):
    src = _model(tmp_path)
    store = HistoryStore(tmp_path / "history")
    store.record(src, reason="manual", label="base")
    dst = tmp_path / "other.rbds"
    assert store.copy_history(src, dst) == 1
    assert store.copy_history(src, dst) == 0
    assert len(store.snapshots(dst)) == 1
    # Copying a file onto itself adds nothing.
    assert store.copy_history(src, src) == 0
    assert len(store.snapshots(src)) == 1


def test_copy_history_of_a_file_with_no_versions_adds_nothing(tmp_path):
    store = HistoryStore(tmp_path / "history")
    assert store.copy_history(tmp_path / "a.rbds", tmp_path / "b.rbds") == 0
    assert store.snapshots(tmp_path / "b.rbds") == []


def test_record_suffix_overrides_the_files_own(tmp_path):
    archive = tmp_path / "plant.rbdz"
    store = HistoryStore(tmp_path / "history")
    shot = store.record(archive, data=b"model text", suffix=".rbds",
                        reason="manual")
    assert shot is not None and shot.path.suffix == ".rbds"
    assert store.snapshots(archive)[0].path.suffix == ".rbds"
    plain = store.record(archive, data=b"zip bytes", reason="manual")
    assert plain is not None and plain.path.suffix == ".rbdz"
