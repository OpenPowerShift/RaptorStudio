"""The GUI coverage floor check the coverage workflow runs."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location(
    "gui_coverage_check", ROOT / "tools" / "gui_coverage_check.py")
assert _SPEC and _SPEC.loader
check = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(check)


def _files(tmp_path, summary: dict, floors: dict) -> tuple[Path, Path]:
    coverage = tmp_path / "coverage.json"
    coverage.write_text(json.dumps({
        "files": {"raptor/gui/ui/sample.py": {"summary": summary}},
    }), encoding="utf-8")
    floor_file = tmp_path / "floors.json"
    floor_file.write_text(json.dumps(floors), encoding="utf-8")
    return coverage, floor_file


def test_a_file_at_its_floor_passes(tmp_path, monkeypatch):
    coverage, floors = _files(
        tmp_path,
        {"num_statements": 100, "covered_lines": 90},
        {"total": 85.0, "files": {"raptor/gui/ui/sample.py": 89.0}},
    )
    monkeypatch.setattr(check, "FLOORS", floors)
    assert check.main(["check", str(coverage)]) == 0


def test_a_file_below_its_floor_fails(tmp_path, monkeypatch):
    coverage, floors = _files(
        tmp_path,
        {"num_statements": 100, "covered_lines": 80},
        {"total": 70.0, "files": {"raptor/gui/ui/sample.py": 85.0}},
    )
    monkeypatch.setattr(check, "FLOORS", floors)
    assert check.main(["check", str(coverage)]) == 1


def test_a_total_below_its_floor_fails(tmp_path, monkeypatch):
    coverage, floors = _files(
        tmp_path,
        {"num_statements": 100, "covered_lines": 90},
        {"total": 95.0, "files": {}},
    )
    monkeypatch.setattr(check, "FLOORS", floors)
    assert check.main(["check", str(coverage)]) == 1


def test_a_missing_floored_file_fails(tmp_path, monkeypatch):
    coverage, floors = _files(
        tmp_path,
        {"num_statements": 100, "covered_lines": 90},
        {"total": 80.0, "files": {"raptor/gui/ui/gone.py": 80.0}},
    )
    monkeypatch.setattr(check, "FLOORS", floors)
    assert check.main(["check", str(coverage)]) == 1
