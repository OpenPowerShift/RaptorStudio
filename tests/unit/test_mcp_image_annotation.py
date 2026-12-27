"""The MCP annotation tools take a picture by path or as base64."""
from __future__ import annotations

import base64

import pytest

pytest.importorskip("mcp")

from tests.unit.test_images import picture  # noqa: E402
from tests.unit.test_mcp_library import _call, _ok, model, server  # noqa: E402, F401


def test_an_image_by_path_and_its_replacement(server, model, tmp_path):  # noqa: F811
    (tmp_path / "pump.png").write_bytes(picture())
    made = _ok(_call(server, "add_annotation", model_id=model, kind="image",
                     adjacent_to="Pump", image_path="pump.png", text="Pump photo",
                     style={"rotation": 90, "brightness": 10}))
    aid = made["annotation_id"]
    _ok(_call(server, "update_annotation", model_id=model, annotation_id=aid, patch={
        "image_base64": base64.b64encode(picture(size=(10, 10))).decode(),
        "greyscale": True}))
    listed = _ok(_call(server, "list_annotations", model_id=model))["annotations"][0]
    assert listed["picture"]["width"] == 10 and listed["greyscale"]
    assert listed["anchor"]["target"] == "Pump" and listed["rotation"] == 90


@pytest.mark.parametrize("args, says", [
    ({"image_path": "/etc/hostname"}, "relative"),
    ({"image_path": "../outside.png"}, "outside"),
    ({"image_path": "missing.png"}, "No picture"),
    ({"image_path": "notes.txt"}, "not a supported"),
    ({"image_path": "a.png", "image_base64": "AAAA"}, "not both"),
    ({}, "needs a picture")])
def test_a_bad_picture_is_refused_with_the_reason(server, model, tmp_path, args, says):  # noqa: F811
    (tmp_path / "notes.txt").write_text("hello")
    (tmp_path.parent / "outside.png").write_bytes(picture())
    result = _call(server, "add_annotation", model_id=model, kind="image", x=0, y=0, **args)
    text = " ".join(c.text for c in result.content if getattr(c, "type", "") == "text")
    assert result.is_error and (says in text or says == "outside"), text
    assert not _ok(_call(server, "list_annotations", model_id=model))["annotations"]
