"""Canonical pages in the bundled Antora Help site.

The Help viewer resolves these names under ``new_docs/site`` (a checkout) or
under the extracted ``new_docs/help-site.zip`` (a wheel/installer).  Keeping
the paths here means a page move is one edit, not a search through dialogs,
ribbon commands and F1 anchors.
"""
from __future__ import annotations

#: The versionless Antora component's root page.
HOME = "site/swallowtail/index.html"

#: User Guide, Reference Manual, the lists of dialogs and panels, Formulas
#: and the generated ribbon reference.
GUIDE = "site/swallowtail/user-guide-start/ch00-welcome.html"
MANUAL = "site/swallowtail/reference/manual.html"
DIALOGS = "site/swallowtail/reference/dialogs.html"
PANELS = "site/swallowtail/reference/panels.html"
HELP = "site/swallowtail/reference/help.html"
UI_REFERENCE = "site/swallowtail/reference/ui-reference.html"
FORMULAS = "site/swallowtail/formulas/formulas.html"

#: Chapters of the Reference Manual, one constant per page that the
#: application opens.  The module is the folder under docs/reference/.
CMD_MODEL = "site/swallowtail/reference-commands/model.html"
CMD_ARRANGE = "site/swallowtail/reference-commands/arrange.html"
CMD_DATA = "site/swallowtail/reference-commands/data.html"
CMD_ANALYSE = "site/swallowtail/reference-commands/analyse.html"
CMD_SIMULATE = "site/swallowtail/reference-commands/simulate.html"
CMD_DEBUG = "site/swallowtail/reference-commands/debug.html"
CMD_RESULTS = "site/swallowtail/reference-commands/results.html"
CMD_VIEW = "site/swallowtail/reference-commands/view.html"
CMD_HELP_TAB = "site/swallowtail/reference-commands/help-tab.html"
PANEL_MAIN_WINDOW = "site/swallowtail/reference-window/main-window.html"
PANEL_MODEL_EXPLORER = "site/swallowtail/reference-window/model-explorer.html"
PANEL_INSPECTOR = "site/swallowtail/reference-window/inspector.html"
PANEL_PART_LIBRARY = "site/swallowtail/reference-window/part-library.html"
PANEL_DATA_TABLES = "site/swallowtail/reference-window/data-tables.html"
PANEL_RUN = "site/swallowtail/reference-window/run-panel.html"
PANEL_RESULTS = "site/swallowtail/reference-window/results.html"
PANEL_ADVISOR = "site/swallowtail/reference-window/advisor-and-tags.html"
PANEL_DEBUG = "site/swallowtail/reference-window/debug-panels.html"
DIALOG_SETTINGS = "site/swallowtail/reference-dialogs/settings.html"
DIALOG_DISTRIBUTIONS = "site/swallowtail/reference-dialogs/distributions-and-data.html"
DIALOG_POOLS = "site/swallowtail/reference-dialogs/pools-and-phases.html"
DIALOG_FILES = "site/swallowtail/reference-dialogs/files-and-versions.html"
DIALOG_EXPORT = "site/swallowtail/reference-dialogs/export-and-print.html"
DIALOG_STUDIES = "site/swallowtail/reference-dialogs/studies.html"
DIALOG_PRECISION = "site/swallowtail/reference-dialogs/precision-sweep-compare.html"
DIALOG_DEBUGGER = "site/swallowtail/reference-dialogs/debugger.html"
DIALOG_EDITING = "site/swallowtail/reference-dialogs/editing-and-finding.html"

#: MCP server guide.
MCP = "site/swallowtail/mcp/mcp-guide.html"

#: Individual chapters used by dialog-specific Help buttons.
SPARING = "site/swallowtail/user-guide-operations/ch07-sparing.html"
CREWS = "site/swallowtail/user-guide-operations/ch-crews.html"
PREVENTIVE = "site/swallowtail/user-guide-operations/ch09-preventive.html"
PHASING = "site/swallowtail/user-guide-analysis/ch-phasing.html"
