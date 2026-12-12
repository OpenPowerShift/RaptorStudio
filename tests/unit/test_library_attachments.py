"""Where a model remembers its attached .rbdlib files."""
from __future__ import annotations

from pathlib import Path

from raptor.api.library.attachments import (
    attach_library, attached_library_paths, detach_library,
    normalize_attached_library_paths, resolve_library_path,
)
from raptor.core.fileio.rbd import load_rbd

GOLD = Path("tests/golden")


def _model():
    return load_rbd(str(GOLD / "TwoBlockRedundancy/input.rbd"))


def test_the_live_model_keeps_absolute_paths(tmp_path):
    model = _model()
    library = (tmp_path / "libs" / "team.rbdlib").resolve()
    library.parent.mkdir()
    library.write_text("{}", encoding="utf-8")
    assert attach_library(model, str(library))
    assert attached_library_paths(model) == [str(library)]
    assert not attach_library(model, str(library))       # no duplicate


def test_a_legacy_relative_attachment_resolves_to_absolute(tmp_path):
    model = _model()
    library = (tmp_path / "libs" / "team.rbdlib").resolve()
    library.parent.mkdir()
    library.write_text("{}", encoding="utf-8")
    model.rbds_extra["part_libraries"] = ["../libs/team.rbdlib"]
    model_path = tmp_path / "models" / "plant.rbds"
    normalize_attached_library_paths(model, str(model_path))
    assert attached_library_paths(model) == [str(library)]
    assert resolve_library_path(attached_library_paths(model)[0],
                                str(model_path)) == str(library)


def test_a_malformed_attachment_value_is_ignored(tmp_path):
    model = _model()
    model.rbds_extra["part_libraries"] = "not-a-list"
    assert attached_library_paths(model) == []


def test_detaching_removes_only_the_named_library(tmp_path):
    model = _model()
    one = tmp_path / "one.rbdlib"
    two = tmp_path / "two.rbdlib"
    for path in (one, two):
        path.write_text("{}", encoding="utf-8")
        attach_library(model, str(path))
    assert detach_library(model, str(one))
    assert attached_library_paths(model) == [str(two.resolve())]
    assert not detach_library(model, str(one))
