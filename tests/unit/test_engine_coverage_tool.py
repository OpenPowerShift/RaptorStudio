"""`tools/engine_coverage.py combine`: a lost part of the CI run is an error,
never a silently lower (or passing) measurement."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def tool():
    spec = importlib.util.spec_from_file_location(
        "engine_coverage", ROOT / "tools" / "engine_coverage.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _part(path: Path, lines: list[int]) -> Path:
    from coverage import CoverageData
    data = CoverageData(basename=str(path))
    data.add_arcs({str(ROOT / "raptor/core/rng.py"): [(-1, n) for n in lines]})
    data.write()
    return path


def test_the_parts_are_put_together_and_kept(tool, tmp_path):
    from coverage import CoverageData
    parts = [_part(tmp_path / ".coverage.engine1", [10]),
             _part(tmp_path / ".coverage.engine2", [20])]
    tool.combine(parts, 2, tmp_path / "out" / ".coverage")
    data = CoverageData(basename=str(tmp_path / "out" / ".coverage"))
    data.read()
    (measured,) = data.measured_files()
    assert set(data.lines(measured)) == {10, 20}
    assert all(p.is_file() for p in parts)


def test_a_missing_part_is_refused(tool, tmp_path):
    part = _part(tmp_path / ".coverage.engine1", [10])
    for parts in ([part], [part, part], [part, tmp_path / ".coverage.engine2"]):
        with pytest.raises(SystemExit, match="expected 2 coverage files"):
            tool.combine(parts, 2, tmp_path / ".coverage")
