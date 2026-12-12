"""The floor-provenance guard used by the GUI coverage workflow."""
from __future__ import annotations

import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "gui_coverage_floors_check",
    Path(__file__).resolve().parents[2] / "tools" /
    "gui_coverage_floors_check.py")
assert _SPEC and _SPEC.loader
check = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(check)


def test_a_new_main_window_mixin_is_covered_by_its_group():
    floors = {
        "groups": {
            "main_window": {
                "include": ["raptor/gui/ui/main_window.py",
                            "raptor/gui/ui/*_mixin.py"],
                "exclude": ["raptor/gui/ui/diagram_*"],
            },
        },
    }
    assert check._covered_by_group(
        "raptor/gui/ui/main_window_export_mixin.py", floors)
    assert not check._covered_by_group(
        "raptor/gui/ui/diagram_zoom_mixin.py", floors)
    assert not check._covered_by_group("raptor/gui/ui/other.py", floors)


def test_a_lowered_total_floor_fails():
    ok = check._compare(
        {"total": {"line": 89.0, "branch": 76.5}},
        {"total": {"line": 85.0, "branch": 70.0}},
        allow_drop=False,
    )
    assert ok is False


def test_a_higher_floor_passes():
    ok = check._compare(
        {"total": {"line": 87.0, "branch": 70.0}},
        {"total": {"line": 89.0, "branch": 76.5}},
        allow_drop=False,
    )
    assert ok is True


def test_an_old_bare_total_floor_is_read_as_line():
    ok = check._compare(
        {"total": 87.0},
        {"total": {"line": 89.0, "branch": 76.5}},
        allow_drop=False,
    )
    assert ok is True
