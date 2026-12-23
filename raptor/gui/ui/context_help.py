"""One registry for every context-sensitive Help target.

F1, a dialog's *Help* button and the Help viewer all read this module.
Keeping the mapping here means a moved section or a renamed dialog is one
edit, and the coverage test can compare it with the GUI rather than trusting
two hand-written lists to stay in step.

A target is ``(document, anchor)``, where ``document`` is a path from
`raptor.gui.ui.help_targets` and ``anchor`` is an explicit ``[[anchor]]`` in
that page. ``anchor`` is ``None`` for the top of a page.
"""
from __future__ import annotations

import re
from typing import Any

from raptor.gui.ui import help_targets

Target = tuple[str, str | None]

#: Dialog title -> target. Checked first, because a title can distinguish two
#: dialogs built by the same class (the three pool dialogs) and because most
#: dialogs are built as a plain ``QDialog``.
DIALOG_TITLES: dict[str, Target] = {
    "Preferences": (help_targets.DIALOGS, "dialog-preferences"),
    "Project Settings": (help_targets.DIALOGS, "dialog-project-settings"),
    "New block: failure, repair and sparing": (
        help_targets.DIALOGS, "dialog-new-block"),
    "Mass Edit": (help_targets.DIALOGS, "dialog-mass-edit"),
    "Empirical Data": (help_targets.DIALOGS, "dialog-empirical"),
    "Import Block Library": (help_targets.DIALOGS, "dialog-import-library"),
    "Import Data Table": (help_targets.DIALOGS, "dialog-import-table"),
    "Spare Pools": (help_targets.DIALOGS, "dialog-spare-pools"),
    "Resource Pools": (help_targets.DIALOGS, "dialog-resource-pools"),
    "Triggers": (help_targets.DIALOGS, "dialog-triggers"),
    "Phases": (help_targets.DIALOGS, "dialog-phases"),
    "Phase value": (help_targets.DIALOGS, "dialog-phase-value"),
    "Rates": (help_targets.DIALOGS, "dialog-rates"),
    "Project Health": (help_targets.DIALOGS, "dialog-project-health"),
    "Share-safe Copy": (help_targets.DIALOGS, "dialog-share-safe"),
    "Differences": (help_targets.DIALOGS, "dialog-differences"),
    "Version History": (help_targets.DIALOGS, "dialog-version-history"),
    "Save Version": (help_targets.DIALOGS, "dialog-save-version"),
    "Undo History": (help_targets.DIALOGS, "dialog-undo-history"),
    "Export Tables": (help_targets.DIALOGS, "dialog-export-tables"),
    "What If": (help_targets.DIALOGS, "dialog-what-if"),
    "Sensitivity": (help_targets.DIALOGS, "dialog-sensitivity"),
    "Optimise spares": (help_targets.DIALOGS, "dialog-optimise-spares"),
    "Optimise maintenance": (
        help_targets.DIALOGS, "dialog-optimise-maintenance"),
    "Optimise crews": (help_targets.DIALOGS, "dialog-optimise-crews"),
    "Recommend changes": (help_targets.DIALOGS, "dialog-recommend"),
    "Trials to Precision": (help_targets.DIALOGS, "dialog-precision"),
    "Results Story": (help_targets.DIALOGS, "dialog-results-story"),
    "Before and After": (help_targets.DIALOGS, "dialog-before-and-after"),
    "Analytical Analysis": (help_targets.DIALOGS, "dialog-analytical"),
    "Sweep": (help_targets.DIALOGS, "dialog-sweep"),
    "Compare": (help_targets.DIALOGS, "dialog-compare"),
    "Paste Special": (help_targets.DIALOGS, "dialog-paste-special"),
    "Select Elements": (help_targets.DIALOGS, "dialog-select-elements"),
    "Save Options": (help_targets.DIALOGS, "dialog-save-options"),
    "Save to Part Library": (help_targets.DIALOGS, "dialog-save-to-library"),
    "Run a command": (help_targets.DIALOGS, "dialog-command-search"),
    "New breakpoint": (help_targets.DIALOGS, "dialog-breakpoint"),
    "Edit breakpoint": (help_targets.DIALOGS, "dialog-breakpoint"),
    "Continue with limits": (help_targets.DIALOGS,
                             "dialog-continue-limits"),
    "Expression help": (help_targets.DIALOGS, "dialog-expression-help"),
    "New group": (help_targets.DIALOGS, "dialog-breakpoint-group"),
    "Edit group": (help_targets.DIALOGS, "dialog-breakpoint-group"),
    "Import breakpoints": (help_targets.DIALOGS,
                           "dialog-import-breakpoints"),
    "failure distribution": (help_targets.DIALOGS, "dialog-distribution"),
    "repair distribution": (help_targets.DIALOGS, "dialog-distribution"),
    "Failure distribution": (help_targets.DIALOGS, "dialog-distribution"),
    "Repair distribution": (help_targets.DIALOGS, "dialog-distribution"),
    "Phase length distribution": (
        help_targets.DIALOGS, "dialog-distribution"),
    "Extract Hierarchy": (help_targets.DIALOGS, "dialog-extract-hierarchy"),
    "Isolated hierarchy run": (
        help_targets.DIALOGS, "dialog-extract-hierarchy"),
    "Export Data Files": (help_targets.DIALOGS, "dialog-export-data-files"),
    "All items": (help_targets.DIALOGS, "dialog-all-items"),
    "Domain Diagram": (help_targets.DIALOGS, "dialog-domain-diagram"),
    "Zoom Percent": (help_targets.DIALOGS, "dialog-zoom"),
    "Find and Replace": (help_targets.DIALOGS, "dialog-find-replace"),
    "Single Point Failure File": (
        help_targets.DIALOGS, "dialog-single-point-failures"),
    "Issues": (help_targets.DIALOGS, "dialog-issues"),
    "Print": (help_targets.DIALOGS, "dialog-print"),
    "Details": (help_targets.DIALOGS, "dialog-chart-details"),
    "Duplicate in Parallel": (help_targets.DIALOGS, "dialog-count"),
    "Array": (help_targets.DIALOGS, "dialog-count"),
    "Keyboard Shortcuts": (help_targets.HELP, "help-shortcuts"),
    "PDF manual not found": (help_targets.HELP, "help-layers"),
    "Export PDF": (help_targets.DIALOGS, "dialog-print"),
    "System Status Summary": (
        help_targets.PANELS, "panel-failure-effects"),
    "Failure Effects View": (
        help_targets.PANELS, "panel-failure-effects"),
    "Estimate failure law from experience": (
        help_targets.DIALOGS, "dialog-experience"),
    "Estimate repair law from experience": (
        help_targets.DIALOGS, "dialog-experience"),
}

#: Dialog class name -> target, for titles that vary or are translated.
DIALOG_CLASSES: dict[str, Target] = {
    "ImportTableDialog": (help_targets.DIALOGS, "dialog-import-table"),
    "ExperienceDialog": (help_targets.DIALOGS, "dialog-experience"),
    "PhasingDialog": (help_targets.DIALOGS, "dialog-phases"),
    "RatesDialog": (help_targets.DIALOGS, "dialog-rates"),
    "ProjectHealthDialog": (help_targets.DIALOGS, "dialog-project-health"),
    "ShareSafeDialog": (help_targets.DIALOGS, "dialog-share-safe"),
    "DiffDialog": (help_targets.DIALOGS, "dialog-differences"),
    "HistoryDialog": (help_targets.DIALOGS, "dialog-version-history"),
    "SaveVersionDialog": (help_targets.DIALOGS, "dialog-save-version"),
    "UndoHistoryDialog": (help_targets.DIALOGS, "dialog-undo-history"),
    "ExportTablesDialog": (help_targets.DIALOGS, "dialog-export-tables"),
    "WhatIfDialog": (help_targets.DIALOGS, "dialog-what-if"),
    "TornadoDialog": (help_targets.DIALOGS, "dialog-sensitivity"),
    "SparesDialog": (help_targets.DIALOGS, "dialog-optimise-spares"),
    "PmDialog": (help_targets.DIALOGS, "dialog-optimise-maintenance"),
    "CrewsDialog": (help_targets.DIALOGS, "dialog-optimise-crews"),
    "RecommendDialog": (help_targets.DIALOGS, "dialog-recommend"),
    "PrecisionDialog": (help_targets.DIALOGS, "dialog-precision"),
    "StoryPlayer": (help_targets.DIALOGS, "dialog-results-story"),
    "AnalyticDialog": (help_targets.DIALOGS, "dialog-analytical"),
    "SweepDialog": (help_targets.DIALOGS, "dialog-sweep"),
    "CompareDialog": (help_targets.DIALOGS, "dialog-compare"),
    "PasteSpecialDialog": (help_targets.DIALOGS, "dialog-paste-special"),
    "SelectElementsDialog": (help_targets.DIALOGS, "dialog-select-elements"),
    "SaveOptionsDialog": (help_targets.DIALOGS, "dialog-save-options"),
    "CountForm": (help_targets.DIALOGS, "dialog-count"),
    "CommandSearch": (help_targets.DIALOGS, "dialog-command-search"),
    "IsolateDialog": (help_targets.DIALOGS, "dialog-extract-hierarchy"),
    "_SaveDialog": (help_targets.DIALOGS, "dialog-save-to-library"),
    "_EntityDialog": (help_targets.DIALOGS, "dialog-index"),
    "RankedItemsDialog": (help_targets.DIALOGS, "dialog-all-items"),
    # The help window documents itself in the getting-help page.
    "HelpViewer": (help_targets.HELP, "help-viewer"),
    "BreakpointDialog": (help_targets.DIALOGS, "dialog-breakpoint"),
    "ContinueLimitsDialog": (help_targets.DIALOGS,
                             "dialog-continue-limits"),
    "ExpressionHelpDialog": (help_targets.DIALOGS,
                             "dialog-expression-help"),
    "GroupDialog": (help_targets.DIALOGS, "dialog-breakpoint-group"),
    "_RefPickDialog": (help_targets.DIALOGS, "dialog-breakpoint"),
}

#: Dock title -> target, for docks whose class is a base Qt class or whose
#: title is the only stable name.
PANEL_TITLES: dict[str, Target] = {
    "Model Explorer": (help_targets.PANELS, "panel-model-explorer"),
    "Part Library": (help_targets.PANELS, "panel-part-library"),
    "Inspector": (help_targets.PANELS, "panel-inspector"),
    "Failure Effects": (help_targets.PANELS, "panel-failure-effects"),
    "Live Log": (help_targets.PANELS, "panel-live-log"),
    "Results": (help_targets.PANELS, "panel-results"),
    "Data Tables": (help_targets.PANELS, "panel-data-tables"),
    "Run": (help_targets.PANELS, "panel-run"),
    "Advisor": (help_targets.PANELS, "panel-advisor"),
    "Tags": (help_targets.PANELS, "panel-tags"),
    "Breakpoints": (help_targets.PANELS, "panel-breakpoints"),
}

#: Dock, panel and central-widget class name -> target.
PANEL_CLASSES: dict[str, Target] = {
    "Backstage": (help_targets.PANELS, "panel-file-view"),
    "ExplorerDock": (help_targets.PANELS, "panel-model-explorer"),
    "InspectorDock": (help_targets.PANELS, "panel-inspector"),
    "LibraryDock": (help_targets.PANELS, "panel-part-library"),
    "DataTablesDock": (help_targets.PANELS, "panel-data-tables"),
    "ResultsDock": (help_targets.PANELS, "panel-results"),
    "ChartsPage": (help_targets.PANELS, "panel-charts"),
    "DriversPage": (help_targets.PANELS, "panel-drivers"),
    "StoryPage": (help_targets.PANELS, "panel-results"),
    "RunPanelDock": (help_targets.PANELS, "panel-run"),
    "RunPanel": (help_targets.PANELS, "panel-run"),
    "AdvisorDock": (help_targets.PANELS, "panel-advisor"),
    "AdvisorPanel": (help_targets.PANELS, "panel-advisor"),
    "TagsPanel": (help_targets.PANELS, "panel-tags"),
    "LiveLogPanel": (help_targets.PANELS, "panel-live-log"),
    "BreakpointsPanel": (help_targets.PANELS, "panel-breakpoints"),
    "FevInspectorDock": (help_targets.PANELS, "panel-failure-effects"),
    "DiagramDock": (help_targets.PANELS, "panel-canvas"),
    "QStatusBar": (help_targets.PANELS, "panel-status-bar"),
}

#: Ribbon tab -> generated section in the UI reference.
RIBBON_TABS: dict[str, Target] = {
    "Model": (help_targets.UI_REFERENCE, "ui-model-tab"),
    "Arrange": (help_targets.UI_REFERENCE, "ui-arrange-tab"),
    "Data": (help_targets.UI_REFERENCE, "ui-data-tab"),
    "Simulate": (help_targets.MANUAL, "stepping"),
    "Analyse": (help_targets.UI_REFERENCE, "ui-analyse-tab"),
    "Debug": (help_targets.MANUAL, "stepping"),
    "Results": (help_targets.UI_REFERENCE, "ui-results-tab"),
    "View": (help_targets.UI_REFERENCE, "ui-view-tab"),
    "Help": (help_targets.HELP, "help-layers"),
}

#: Fallback when a surface has no entry. Not the manual front page: the Help
#: overview explains the layers and where to go next.
FALLBACK: Target = (help_targets.HELP, "help-layers")


def _title(title: str) -> str:
    return (title or "").strip()


def resolve_title(title: str) -> Target | None:
    """Target for a dialog or dock title, exact or before a " — " detail."""
    title = _title(title)
    if not title:
        return None
    # "Advisor (3)" is the Advisor with three findings, not a new window.
    title = re.sub(r"\s*\(\d+\)$", "", title)
    head = title.split(" — ", 1)[0].strip()
    for candidate in (title, head):
        for table in (DIALOG_TITLES, PANEL_TITLES):
            if candidate in table:
                return table[candidate]
        folded = candidate.casefold()
        for table in (DIALOG_TITLES, PANEL_TITLES):
            for key, target in table.items():
                if key.casefold() == folded:
                    return target
    return None


def resolve_class(cls: type | str) -> Target | None:
    """Target for a dialog or panel class name."""
    name = cls if isinstance(cls, str) else cls.__name__
    return DIALOG_CLASSES.get(name) or PANEL_CLASSES.get(name)


def resolve_widget(widget: Any) -> Target | None:
    """Walk a focused widget's parents for the nearest mapped surface."""
    seen: set[int] = set()
    current = widget
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        try:
            title = current.windowTitle() or ""
        except (AttributeError, RuntimeError):
            title = ""
        target = resolve_title(title) or resolve_class(type(current))
        if target is not None:
            return target
        try:
            current = current.parentWidget()
        except (AttributeError, RuntimeError):
            current = None
    return None


def resolve_dialog(dialog: Any) -> Target | None:
    """Target for a dialog, by title then by its class."""
    try:
        target = resolve_title(dialog.windowTitle())
    except (AttributeError, RuntimeError):
        target = None
    return target or resolve_class(type(dialog))
