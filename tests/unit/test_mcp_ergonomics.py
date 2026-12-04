"""#264: MCP self-check, hierarchy lookup and comment-to-note parity."""
from __future__ import annotations

from pathlib import Path

from raptor.api.build import build_from_spec
from raptor.api.workspace import Workspace

REPO = Path(__file__).resolve().parents[2]
GOLDEN = REPO / "tests" / "golden"


def _workspace(tmp_path):
    from raptor.mcp.server import mcp
    mcp._raptor_args = type("A", (), {"workspace": str(tmp_path)})()
    mcp._raptor_ws = None
    return Workspace(tmp_path)


def test_check_reports_interpreter_version_and_tools(capsys):
    from raptor.mcp import server
    assert server.main(["--check"]) == 0
    out = capsys.readouterr().out
    assert "interpreter:" in out and "tools:" in out and "check: ok" in out


def test_list_hierarchies_returns_id_parent_depth_and_blocks(tmp_path):
    _workspace(tmp_path)
    from raptor.mcp import server, tools_model  # noqa: F401
    import asyncio
    from raptor.mcp import context
    ws = context.workspace()
    mid = ws.open_model(GOLDEN / "HierarchyExample" / "input.rbd")["model_id"]
    result = asyncio.run(server.mcp.call_tool(
        "list_hierarchies", {"model_id": mid}))
    assert not result.is_error
    rows = result.structured_content["hierarchies"]
    assert rows[0] == {"id": 0, "name": "(top level)", "parent": 0,
                       "depth": 0, "blocks": 4}
    assert any(r["id"] == 23 and r["name"] == "500path"
               and r["parent"] == 0 and r["depth"] == 1 for r in rows)
    assert any(r["depth"] >= 1 for r in rows[1:])


def test_add_comment_note_creates_one_note_and_reads_it_back(tmp_path):
    _workspace(tmp_path)
    from raptor.mcp import server, tools_model  # noqa: F401
    import asyncio
    from raptor.mcp import context
    ws = context.workspace()
    rbd = build_from_spec({
        "nodes": [{"id": 1, "name": "S", "type": "start"},
                  {"id": 2, "name": "E", "type": "end"}],
        "blocks": [{"name": "A"}],
        "links": [{"from": "S", "to": "A"}, {"from": "A", "to": "E"}],
        "comments": [{"element": "A", "comment": "Part #123"}],
    })
    mid = ws.register_model(rbd, name="notes")["model_id"]
    call = lambda name, args: asyncio.run(server.mcp.call_tool(name, args))  # noqa: E731
    first = call("add_comment_note", {"model_id": mid, "element": "A"})
    assert not first.is_error
    note_id = first.structured_content["annotation_id"]
    second = call("add_comment_note", {"model_id": mid, "element": "A"})
    assert second.structured_content["annotation_id"] == note_id
    assert second.structured_content["existing"] is True
    assert second.structured_content["annotation"]["id"] == note_id
    listed = call("list_annotations", {"model_id": mid})
    rows = listed.structured_content["annotations"]
    assert rows and rows[0]["text"] == "Part #123"
