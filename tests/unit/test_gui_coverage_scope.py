"""The diff scope check used by the GUI coverage workflow."""
from __future__ import annotations

import importlib.util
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
