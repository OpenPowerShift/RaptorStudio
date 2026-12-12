"""The diff scope check used by the GUI coverage workflow."""
from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "gui_coverage_scope",
    Path(__file__).resolve().parents[2] / "tools" / "gui_coverage_scope.py")
assert _SPEC and _SPEC.loader
scope = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(scope)


def test_gui_tests_are_recognised_by_import_not_name():
    assert scope._GUI_IMPORT.search("from PySide6.QtWidgets import QLabel")
    assert scope._GUI_IMPORT.search("import raptor.gui.ui.diagram")
    assert not scope._GUI_IMPORT.search("from raptor.core.engine import Runner")


def test_a_gui_tool_or_workflow_change_always_runs():
    assert any("tools/gui_coverage" in p for p in scope._ALWAYS)
    assert any(".github/workflows/gui-coverage.yml" in p for p in scope._ALWAYS)


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(repo), *args], text=True).strip()


def _repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "test@example.invalid")
    _git(tmp_path, "config", "user.name", "Test")
    return tmp_path


def test_a_gui_file_renamed_out_still_triggers_coverage(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    monkeypatch.chdir(repo)
    (repo / "raptor" / "gui").mkdir(parents=True)
    (repo / "raptor" / "core").mkdir(parents=True)
    (repo / "raptor" / "gui" / "x.py").write_text("")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "add gui")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "raptor" / "gui" / "x.py").rename(repo / "raptor" / "core" / "x.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "move out")
    head = _git(repo, "rev-parse", "HEAD")
    assert scope.wants_coverage(base, head) is True


def test_an_engine_only_change_skips_coverage(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    monkeypatch.chdir(repo)
    (repo / "raptor" / "core").mkdir(parents=True)
    (repo / "raptor" / "core" / "x.py").write_text("")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "add engine")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "raptor" / "core" / "x.py").write_text("x = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "change engine")
    head = _git(repo, "rev-parse", "HEAD")
    assert scope.wants_coverage(base, head) is False
