"""Saved results in an `.rbds`, the shared result entries and the
"Save results in this file" flag of both formats."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from raptor.core.fileio import rbds, rbdz
from raptor.core.fileio import result_entries as entries
from raptor.core.fileio.model_file import load_model_file

MODEL = Path(__file__).resolve().parents[2] / "new_docs" / "models" / "DC1.rbds"
TEXTS = {
    "final_results.txt": "Availability\t0.99\nMTBDE\t120.5\n",
    "events.txt": "Begin_Run_1\n0.0\tBlock\tA\tGood\n",
    "summary.json": json.dumps({"run_id": "abc", "num_runs": 3,
                                "units": "hours"}),
    "per_run.json": json.dumps([{"availability": 0.99}]),
}


def _model_text() -> str:
    return rbds.render_for_save(load_model_file(str(MODEL)))


def _write(path: Path, texts, save_results=True) -> Path:
    path.write_text(rbds.with_results(_model_text(), texts,
                                      save_results=save_results),
                    encoding="utf-8")
    return path


def _same_entries(a: dict[str, str], b: dict[str, str]) -> None:
    assert set(a) == set(b)
    for name in a:
        if name.endswith(".json"):
            assert json.loads(a[name]) == json.loads(b[name])
        else:
            assert a[name] == b[name]


def test_results_round_trip_through_an_rbds(tmp_path):
    path = _write(tmp_path / "plant.rbds", TEXTS)
    doc = json.loads(path.read_text(encoding="utf-8"))
    # .json entries are JSON values, text entries strings; the setting is
    # implied by the results and so not stored.
    assert doc["results"]["summary.json"]["num_runs"] == 3
    assert doc["results"]["final_results.txt"] == TEXTS["final_results.txt"]
    assert "save_results" not in doc
    on, texts = rbds.read_saved_results(str(path))
    assert on is True
    _same_entries(texts, TEXTS)
    # The model reads exactly as before; the results are not model data.
    model = load_model_file(str(path))
    assert "results" not in (model.rbds_extra or {})
    assert not model.format_warnings
    assert rbds.render_for_save(model) == _model_text()


def test_a_file_without_results_is_unchanged_byte_for_byte(tmp_path):
    text = _model_text()
    assert rbds.with_results(text, TEXTS, save_results=False) == text
    assert rbds.with_results(text, None, save_results=False) == text
    plain = tmp_path / "plain.rbds"
    rbds.save_rbds(load_model_file(str(MODEL)), str(plain))
    assert plain.read_text(encoding="utf-8") == text
    assert rbds.read_saved_results(str(plain)) == (False, {})


def test_the_flag_is_stored_only_when_on_and_not_inferable(tmp_path):
    path = _write(tmp_path / "on.rbds", None, save_results=True)
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["save_results"] is True and "results" not in doc
    assert rbds.read_saved_results(str(path)) == (True, {})
    assert not load_model_file(str(path)).format_warnings
    # A hand-written false reads as off.
    doc["save_results"] = False
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert rbds.read_saved_results(str(path)) == (False, {})


def test_shared_entries_write_the_same_files_as_an_archive(tmp_path):
    archive = tmp_path / "plant.rbdz"
    rbdz.write_archive(archive, _model_text(), results=TEXTS)
    from_zip, _ = rbdz.extract_results(archive, tmp_path / "zip")
    path = _write(tmp_path / "plant.rbds", TEXTS)
    _, texts = rbds.read_saved_results(str(path))
    from_rbds = entries.write_entries(texts, tmp_path / "json")
    assert set(from_zip) == set(from_rbds)
    _same_entries({k: p.read_text(encoding="utf-8")
                   for k, p in from_zip.items()},
                  {k: p.read_text(encoding="utf-8")
                   for k, p in from_rbds.items()})


def test_entry_texts_materialise_every_kind_of_source(tmp_path):
    file = tmp_path / "plot.txt"
    file.write_text("t\tAo\n0\t1\n", encoding="utf-8")
    texts = entries.entry_texts({"a.txt": "x", "b.txt": ["l1", "l2"],
                                 "plot.txt": file, "c.txt": b"bytes"})
    assert texts["a.txt"] == "x"
    assert texts["b.txt"].splitlines() == ["l1", "l2"]
    assert texts["plot.txt"] == "t\tAo\n0\t1\n"
    assert texts["c.txt"] == "bytes"
    assert entries.payload_bytes(texts) == sum(
        len(t.encode()) for t in texts.values())


def test_unsafe_names_in_an_rbds_are_skipped():
    got = entries.from_rbds_section({"../evil.txt": "x", "ok.txt": "y",
                                     "bad.txt": 5})
    assert got == {"ok.txt": "y"}


def test_the_compressed_estimate_is_smaller_for_repetitive_results():
    texts = {"events.txt": "0.0\tBlock\tPump_A\tGood\n" * 50_000}
    size = entries.payload_bytes(texts)
    estimate = entries.estimate_compressed(texts)
    assert 0 < estimate < size / 5
    assert entries.estimate_compressed({}) == 0


def test_the_rbdz_flag_is_on_with_results_or_when_stored():
    assert rbdz.saves_results({}) is False
    assert rbdz.saves_results({"save_results": True}) is True
    assert rbdz.saves_results({}, has_results=True) is True
    assert rbdz.saves_results({"save_results": False}, has_results=True)


def test_the_rbdz_manifest_keeps_the_flag(tmp_path):
    archive = tmp_path / "plant.rbdz"
    rbdz.write_archive(archive, _model_text(),
                       manifest={"save_results": True})
    read = rbdz.read_archive(archive)
    assert read.manifest["save_results"] is True
    assert rbdz.saves_results(read.manifest, has_results=read.has_results)
    plain = tmp_path / "plain.rbdz"
    rbdz.write_archive(plain, _model_text())
    read = rbdz.read_archive(plain)
    assert "save_results" not in read.manifest
    assert not rbdz.saves_results(read.manifest,
                                  has_results=read.has_results)


@pytest.mark.parametrize("text", ["[]", "not json", '{"format": 1}'])
def test_reading_results_from_a_strange_file_reads_nothing(tmp_path, text):
    path = tmp_path / "odd.rbds"
    path.write_text(text + ' "results"', encoding="utf-8")
    assert rbds.read_saved_results(str(path)) == (False, {})
