"""The GUI coverage floor check the coverage workflow runs."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "gui_coverage_check",
    Path(__file__).resolve().parents[2] / "tools" / "gui_coverage_check.py")
assert _SPEC and _SPEC.loader
check = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(check)


def _case(tmp_path, monkeypatch, summary: dict, floors: dict) -> Path:
    (tmp_path / "raptor" / "gui" / "ui").mkdir(parents=True)
    (tmp_path / "raptor" / "gui" / "ui" / "main_window.py").write_text("")
    coverage = tmp_path / "coverage.json"
    coverage.write_text(json.dumps({
        "files": {
            "raptor/gui/ui/main_window.py": {"summary": summary},
        },
    }), encoding="utf-8")
    floor_file = tmp_path / "floors.json"
    floor_file.write_text(json.dumps(floors), encoding="utf-8")
    monkeypatch.setattr(check, "ROOT", tmp_path)
    monkeypatch.setattr(check, "FLOORS", floor_file)
    return coverage


def _floors(line=90.0, branch=90.0, line_floor=89.0,
            branch_floor=89.0) -> dict:
    return {
        "total": {"line": line_floor, "branch": branch_floor},
        "groups": {
            "main_window": {
                "include": ["raptor/gui/ui/main_window.py"],
                "line": line_floor,
                "branch": branch_floor,
            },
        },
    }


def test_group_at_its_floor_passes(tmp_path, monkeypatch):
    coverage = _case(
        tmp_path, monkeypatch,
        {"num_statements": 100, "covered_lines": 90,
         "num_branches": 20, "missing_branches": 2},
        _floors(line_floor=89.0, branch_floor=89.0))
    assert check.main(["check", str(coverage)]) == 0


def test_line_below_the_group_floor_fails(tmp_path, monkeypatch):
    coverage = _case(
        tmp_path, monkeypatch,
        {"num_statements": 100, "covered_lines": 80,
         "num_branches": 20, "missing_branches": 0},
        _floors(line_floor=85.0))
    assert check.main(["check", str(coverage)]) == 1


def test_branch_below_the_group_floor_fails(tmp_path, monkeypatch):
    coverage = _case(
        tmp_path, monkeypatch,
        {"num_statements": 100, "covered_lines": 95,
         "num_branches": 20, "missing_branches": 10},
        _floors(line_floor=90.0, branch_floor=80.0))
    assert check.main(["check", str(coverage)]) == 1


def test_a_missing_group_file_fails(tmp_path, monkeypatch):
    (tmp_path / "raptor" / "gui" / "ui").mkdir(parents=True)
    (tmp_path / "raptor" / "gui" / "ui" / "main_window.py").write_text("")
    (tmp_path / "raptor" / "gui" / "ui" / "new_mixin.py").write_text("")
    coverage = tmp_path / "coverage.json"
    coverage.write_text(json.dumps({
        "files": {
            "raptor/gui/ui/main_window.py": {"summary": {
                "num_statements": 100, "covered_lines": 90,
                "num_branches": 20, "missing_branches": 2}},
        },
    }), encoding="utf-8")
    floor_file = tmp_path / "floors.json"
    floor_file.write_text(json.dumps({
        "total": {"line": 80.0, "branch": 80.0},
        "groups": {
            "main_window": {
                "include": ["raptor/gui/ui/main_window.py",
                            "raptor/gui/ui/new_mixin.py"],
                "line": 80.0, "branch": 80.0,
            },
        },
    }), encoding="utf-8")
    monkeypatch.setattr(check, "ROOT", tmp_path)
    monkeypatch.setattr(check, "FLOORS", floor_file)
    assert check.main(["check", str(coverage)]) == 1


def test_total_below_its_floor_fails(tmp_path, monkeypatch):
    coverage = _case(
        tmp_path, monkeypatch,
        {"num_statements": 100, "covered_lines": 90,
         "num_branches": 20, "missing_branches": 2},
        {"total": {"line": 95.0, "branch": 95.0}, "groups": {}})
    assert check.main(["check", str(coverage)]) == 1
