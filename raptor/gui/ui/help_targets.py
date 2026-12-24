"""Canonical pages in the bundled Antora Help site.

The Help viewer resolves these names under ``new_docs/site`` (a checkout) or
under the extracted ``new_docs/help-site.zip`` (a wheel/installer).  Keeping
the paths here means a page move is one edit, not a search through dialogs,
ribbon commands and F1 anchors.
"""
from __future__ import annotations

#: The versionless Antora component's root page.
HOME = "site/raptor-studio/index.html"

#: User Guide, Reference Manual, the lists of dialogs and panels, Formulas
#: and the generated ribbon reference.
GUIDE = "site/raptor-studio/user-guide-start/ch00-welcome.html"
MANUAL = "site/raptor-studio/reference/manual.html"
DIALOGS = "site/raptor-studio/reference/dialogs.html"
PANELS = "site/raptor-studio/reference/panels.html"
HELP = "site/raptor-studio/reference/help.html"
UI_REFERENCE = "site/raptor-studio/reference/ui-reference.html"
FORMULAS = "site/raptor-studio/formulas/formulas.html"

#: Chapters of the Reference Manual, one constant per page that the
#: application opens.  The module is the folder under docs/reference/.
CMD_MODEL = "site/raptor-studio/reference-commands/model.html"
CMD_ARRANGE = "site/raptor-studio/reference-commands/arrange.html"
CMD_DATA = "site/raptor-studio/reference-commands/data.html"
CMD_ANALYSE = "site/raptor-studio/reference-commands/analyse.html"
CMD_SIMULATE = "site/raptor-studio/reference-commands/simulate.html"
CMD_DEBUG = "site/raptor-studio/reference-commands/debug.html"
CMD_RESULTS = "site/raptor-studio/reference-commands/results.html"
CMD_VIEW = "site/raptor-studio/reference-commands/view.html"
CMD_HELP_TAB = "site/raptor-studio/reference-commands/help-tab.html"
PANEL_MAIN_WINDOW = "site/raptor-studio/reference-window/main-window.html"
PANEL_MODEL_EXPLORER = "site/raptor-studio/reference-window/model-explorer.html"
PANEL_INSPECTOR = "site/raptor-studio/reference-window/inspector.html"
PANEL_PART_LIBRARY = "site/raptor-studio/reference-window/part-library.html"
PANEL_DATA_TABLES = "site/raptor-studio/reference-window/data-tables.html"
PANEL_RUN = "site/raptor-studio/reference-window/run-panel.html"
PANEL_RESULTS = "site/raptor-studio/reference-window/results.html"
PANEL_ADVISOR = "site/raptor-studio/reference-window/advisor-and-tags.html"
PANEL_DEBUG = "site/raptor-studio/reference-window/debug-panels.html"
DIALOG_SETTINGS = "site/raptor-studio/reference-dialogs/settings.html"
DIALOG_DISTRIBUTIONS = "site/raptor-studio/reference-dialogs/distributions-and-data.html"
DIALOG_POOLS = "site/raptor-studio/reference-dialogs/pools-and-phases.html"
DIALOG_FILES = "site/raptor-studio/reference-dialogs/files-and-versions.html"
DIALOG_EXPORT = "site/raptor-studio/reference-dialogs/export-and-print.html"
DIALOG_STUDIES = "site/raptor-studio/reference-dialogs/studies.html"
DIALOG_PRECISION = "site/raptor-studio/reference-dialogs/precision-sweep-compare.html"
DIALOG_DEBUGGER = "site/raptor-studio/reference-dialogs/debugger.html"
DIALOG_EDITING = "site/raptor-studio/reference-dialogs/editing-and-finding.html"

#: MCP server guide.
MCP = "site/raptor-studio/mcp/mcp-guide.html"

#: Individual chapters used by dialog-specific Help buttons.
SPARING = "site/raptor-studio/user-guide-operations/ch07-sparing.html"
CREWS = "site/raptor-studio/user-guide-operations/ch-crews.html"
PREVENTIVE = "site/raptor-studio/user-guide-operations/ch09-preventive.html"
PHASING = "site/raptor-studio/user-guide-analysis/ch-phasing.html"
