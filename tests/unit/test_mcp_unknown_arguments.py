"""An MCP tool refuses argument names it does not take (G52, graphics
Finding 13).

The SDK used to drop them without a word, so a misnamed argument ran the
tool with its default instead: ``tag_elements(..., action="add")`` replaced
the element's tags (the parameter is ``mode``), ``analytical_analysis(
time=100)`` analysed at the default horizon (it is ``at``) and
``create_model(blocks=3)`` built two blocks (it is ``n``).
"""
from __future__ import annotations

import asyncio

import pytest


@pytest.fixture
def call(tmp_path):
    from raptor.mcp import server
    server.import_all_tool_modules()
    server.mcp._raptor_args = type("A", (), {"workspace": str(tmp_path)})()
    server.mcp._raptor_ws = None
    return lambda n, a: asyncio.run(server.mcp.call_tool(n, a))


def _text(result) -> str:
    return " ".join(c.text for c in result.content
                    if getattr(c, "type", "") == "text")


def _model(call) -> str:
    return call("create_model", {"name": "tags", "template": "series",
                                 "n": 2}).structured_content["model_id"]


def test_mode_add_keeps_the_existing_tag(call):
    mid = _model(call)
    call("tag_elements", {"model_id": mid, "elements": ["Block:1"],
                          "tags": ["critical"]})
    added = call("tag_elements", {"model_id": mid, "elements": ["Block:1"],
                                  "tags": ["backup"], "mode": "add"})
    assert not added.is_error, _text(added)
    assert added.structured_content["changed"][0]["tags"] == [
        "critical", "backup"]


def test_an_unknown_argument_is_refused_by_name(call):
    mid = _model(call)
    call("tag_elements", {"model_id": mid, "elements": ["Block:1"],
                          "tags": ["critical"]})
    bad = call("tag_elements", {"model_id": mid, "elements": ["Block:1"],
                                "tags": ["backup"], "action": "add"})
    assert bad.is_error
    text = _text(bad)
    assert "does not take the argument `action`" in text
    assert "Valid arguments: elements, mode, model_id, tags." in text
    assert bad.structured_content["error"]["code"] == "invalid_argument"
    # The refused call changed nothing: "critical" is still there.
    again = call("tag_elements", {"model_id": mid, "elements": ["Block:1"],
                                  "tags": ["spare"], "mode": "add"})
    assert again.structured_content["changed"][0]["tags"] == [
        "critical", "spare"]


@pytest.mark.parametrize("tool, args, bad, hint", [
    ("analytical_analysis", {"model_id": "m", "time": 100}, "time", None),
    ("create_model", {"name": "x", "template": "series", "blocks": 3},
     "blocks", None),
    ("create_model", {"name": "x", "templat": "series"}, "templat",
     "template"),
])
def test_misnamed_arguments_are_refused_before_the_tool_runs(
        call, tool, args, bad, hint):
    result = call(tool, args)
    assert result.is_error
    text = _text(result)
    assert f"`{bad}`" in text and "nothing was changed" in text
    if hint:
        assert f"did you mean `{hint}`?" in text
