"""Canonical pages in the bundled Antora Help site.

The Help viewer resolves these names under ``new_docs/site`` (a checkout) or
under the extracted ``new_docs/help-site.zip`` (a wheel/installer).  Keeping
the paths here means a page move is one edit, not a search through dialogs,
ribbon commands and F1 anchors.
"""
from __future__ import annotations

#: The versionless Antora component's root page.
HOME = "site/raptor-studio/index.html"

#: User Guide, Reference Manual, dialog and panel references, Formulas and
#: the generated ribbon reference.
GUIDE = "site/raptor-studio/user-guide-start/ch00-welcome.html"
MANUAL = "site/raptor-studio/reference/manual.html"
DIALOGS = "site/raptor-studio/reference/dialogs.html"
PANELS = "site/raptor-studio/reference/panels.html"
HELP = "site/raptor-studio/reference/help.html"
UI_REFERENCE = "site/raptor-studio/reference/ui-reference.html"
FORMULAS = "site/raptor-studio/formulas/formulas.html"

#: MCP server guide.
MCP = "site/raptor-studio/mcp/mcp-guide.html"

#: Individual chapters used by dialog-specific Help buttons.
SPARING = "site/raptor-studio/user-guide-operations/ch07-sparing.html"
CREWS = "site/raptor-studio/user-guide-operations/ch-crews.html"
PREVENTIVE = "site/raptor-studio/user-guide-operations/ch09-preventive.html"
PHASING = "site/raptor-studio/user-guide-analysis/ch-phasing.html"
