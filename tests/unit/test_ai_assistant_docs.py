"""AI Assistant is documentation: the reference section the File view opens,
and the client setup the docs promise (including OpenCode)."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _manual_section() -> str:
    text = (ROOT / "docs" / "reference" / "topics"
            / "standards-and-fidelity.adoc").read_text(encoding="utf-8")
    return text.split("[[ai-assistant]]", 1)[1].split("\n[[", 1)[0]


def test_the_file_view_link_opens_a_documentation_section():
    section = _manual_section()
    assert "File ▸ AI Assistant" in section
    assert "xref:mcp:mcp-guide.adoc" in section or "docs/MCP.md" in section
    assert "ch16-mcp" in section
    assert "Two tabs" not in section        # the old setup dialog
    assert "Print and Export" not in section


def test_the_reference_manual_names_the_supported_clients():
    section = " ".join(_manual_section().lower().split())
    for client in ("claude code", "claude desktop", "opencode"):
        assert client in section


def test_the_mcp_guide_has_the_opencode_v2_config():
    text = (ROOT / "docs" / "MCP.md").read_text(encoding="utf-8")
    assert "**OpenCode**" in text
    assert '"type": "local"' in text
    assert '"mcp": {' in text
    assert '"servers": {' in text
    assert "MCP-reference.md" in text


def test_the_mcp_guide_keeps_the_client_setup_the_chapter_moved_there():
    """The User Guide chapter keeps one client example and points to the
    guide, which carries every client's set-up (OpenCode reloads its file,
    so no restart is needed)."""
    guide = (ROOT / "docs" / "MCP.md").read_text(encoding="utf-8")
    opencode = guide.split("**OpenCode**", 1)[1].split("**Any other MCP client**", 1)[0]
    assert '"type": "local"' in opencode
    assert '"command": [' in opencode
    assert "no need to restart" in opencode
    for needle in ("claude mcp list", "claude mcp remove",
                   "claude_desktop_config.json", "OpenCode 1"):
        assert needle in guide

    chapter = (ROOT / "new_docs" / "chapters" / "ch16-mcp.adoc").read_text(
        encoding="utf-8")
    assert "claude mcp add raptor-studio" in chapter
    assert "xref:mcp:mcp-guide.adoc" in chapter
    assert "xref:mcp:mcp-reference.adoc" in chapter


def test_read_doc_mcp_names_the_server_guide_and_mcp_guide_the_chapter():
    """The chapter no longer carries the setup: `mcp` and `guide` open the
    MCP server guide, `mcp-guide` the User Guide chapter."""
    from raptor.mcp.docs import read_doc
    for name in ("mcp", "guide", "mcp-docs"):
        assert read_doc(name)["file"].endswith("docs/MCP.md")
    assert read_doc("mcp-guide")["file"].endswith("ch16-mcp.adoc")

    from raptor.mcp.resources import get_chapter
    assert get_chapter("mcp").startswith("<!-- Hand-written")
    assert get_chapter("mcp-guide").startswith("[[ch-mcp]]")
