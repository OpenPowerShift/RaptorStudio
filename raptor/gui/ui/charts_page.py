"""The Charts tab: every result chart in one place.

The left side lists the charts by the question they answer (the answer,
over time, why the system goes down, lost capacity, year by year, cost,
what matters most); the right side draws the chosen one.  A chart this
result cannot draw stays in the list, greyed, and choosing it says what
the run needs (a recording to tick, an analysis to turn on) instead of
silently disappearing.

Above the chart sit only the controls the chart uses: the run for a
one-run chart over time, the bottom of the axis for an availability chart
over time, and one Export menu.

Every chart is a `ChartSpec` from the Qt-free modules
(`raptor.api.insight.charts` and `.timecharts`), so the same figure can be
copied, saved as PNG/SVG/CSV, put in a report, or asked for by name from
the command line and the MCP server.
"""
from __future__ import annotations

import contextlib
import copy
import itertools
import logging
import os
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from typing import Any

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction, QActionGroup, QColor, QFont, QIcon, QKeySequence, QPainter, QPixmap,
    QPolygonF, QShortcut,
)
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel,
    QLineEdit, QMenu, QPushButton,
    QSpinBox, QSplitter, QStackedWidget, QToolButton, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from raptor.gui import i18n
from raptor.api import phase_scope as phase_scopes
from raptor.api import run_needs
from raptor.api.insight import (
    charts, cost_series, hierarchy as hier, ranking, timecharts,
)
from raptor.api.insight.axes import pct
from raptor.api.insight.periods import year_length
from raptor.api.insight.playback import draw_seconds, motion
from raptor.gui.resources.design_tokens import SPACING, active_colour
from raptor.gui.ui import chart_descriptions, chart_export, chart_i18n
from raptor.gui.ui.chart_jobs import ChartJobs
from raptor.gui.ui.chart_group_overview import (
    ASPECT, CardData, ChartGroupOverview, Section,
)
from raptor.gui.ui.chart_motion import RevealClock
from raptor.gui.ui.chart_widget import ChartWidget
from raptor.gui.ui.export_files import try_export
from raptor.gui.ui.flow_layout import FlowLayout
from raptor.gui.ui.hierarchy_tree_popup import HierarchyTreePopup
from raptor.gui.ui.partial_results import PARTIAL_REFRESH
from raptor.gui.ui.preview_note import PreviewNote

_KEY = Qt.ItemDataRole.UserRole
_GROUP = Qt.ItemDataRole.UserRole + 1


@dataclass
class _Entry:
    """One chart in the list: its CLI name, its group and how to build it."""
    key: str
    title: str
    group: str
    build: Callable[[], charts.ChartSpec | None] | None
    missing: str = ""          # why it cannot be drawn ("" when it can)
    action: str = ""           # a button that fixes it, when there is one
    needs: tuple[str, ...] = ()  # run options the button turns on (run_needs keys)
    #: `missing` over all phases, when only the phases chosen rule it out
    whole_missing: str | None = None


#: The heading above the groups that shows every group's cards on one page.
ALL_CHARTS = "All charts"

#: Groups in the order the list shows them.
GROUPS = ("The answer", "By hierarchy", "Over time", "Why it goes down",
          "Lost capacity", "Year by year", "Cost", "What matters most")

#: The smallest height the chart is drawn at; a shorter page scrolls.
CHART_MIN_HEIGHT = 340
#: How much built chart data the page keeps for revisits. Estimated from
#: the number of series/interval points, not the number of charts, so a
#: 10,000-run ribbon cannot pin hundreds of megabytes.
_CHART_CACHE_POINTS = 500_000
#: In tests the builders run synchronously: the assertions inspect the
#: chart immediately after selecting it. The app (no such env var) uses
#: the worker.
_SYNC_CHARTS = "RAPTOR_CHARTS_SYNC"
#: A ranking with many rows grows past the panel and scrolls (a bar row needs
#: about this many pixels; a capacity bar pair twice that) rather than
#: dropping the rows the panel is too short to label.
RANK_ROW_PX = 22
RANK_PAIR_PX = 38
#: Milliseconds a run stays up in the run-by-run hierarchy animation.
HOPS_INTERVAL_MS = 500
#: While a batch runs, an overview picture is redrawn from the runs so far
#: at most this often (seconds). Redrawing every card on every partial
#: result kept the page busy painting and made it slow to scroll or click.
PARTIAL_THUMB_AGE = PARTIAL_REFRESH
#: stands for the chart a kept partial picture was drawn from (that spec is
#: gone once more runs land)
_PARTIAL_HELD = object()

#: The button of a chart that has no Mission or Non-mission view.
SHOW_ALL_PHASES = "Show all phases"

#: The charts that draw a target line, where the Target button is shown.
TARGET_CHARTS = ("trial-outcome", "ecdf", "convergence", "availability-through-run",
                 "interval-availability", "availability-band", "availability-ladder",
                 "downtime-waterfall", "annual-fan", "annual-dots")

#: The charts that use the capacity target: a line on the two capacity charts
#: over time and the year fan, a met/missed sentence in the waterfall's and
#: Sankey's caption.
CAPACITY_TARGET_CHARTS = ("capacity-through-run", "capacity-band",
                          "capacity-waterfall", "capacity-sankey",
                          "annual-capacity-fan")

_RECORD_AO = ("These charts are drawn from the availability plot. "
              + run_needs.gui_hint("availability_plot"))
_RECORD_CAP = ("These charts are drawn from the capacity plot. "
               + run_needs.gui_hint("capacity_plot"))


class _PickerButton(QToolButton):
    """A toolbar button that opens a picker: a caret on its right edge says
    so (a bare QToolButton reads as a label)."""

    CARET_ROOM = 22

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colour = QColor(active_colour()["text"])
        if not self.isEnabled():
            colour = QColor(active_colour()["muted"])
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colour)
        cx, cy = self.width() - self.CARET_ROOM / 2 - 1, self.height() / 2
        painter.drawPolygon(QPolygonF([QPointF(cx - 4, cy - 2), QPointF(cx + 4, cy - 2),
                                       QPointF(cx, cy + 3)]))
        painter.end()


class ChartsPage(QWidget):
    """The chart list, the chart, and the controls the chart uses."""

    locate_requested = Signal(str, str)
    row_shown = Signal(str, str)
    #: the explicit comparison changed: hierarchy ids in series order
    #: (empty is the automatic top four); the canvas rings follow it
    compare_changed = Signal(list)
    #: the reader asked for the downtime charts before the drivers were worked out
    drivers_requested = Signal()
    #: the reader asked to switch these run options on (run_needs keys) and run
    enable_requested = Signal(list)
    #: the reader changed the bottom of the availability axis (saved with the model)
    y_floor_changed = Signal(float)
    #: the target line, a fraction, or None when cleared
    target_changed = Signal(object)
    #: "Show all phases", on a chart that has no view of some of them
    all_phases_requested = Signal()
    #: the delivered capacity fraction target, a fraction or None
    capacity_target_changed = Signal(object)
    #: "availability" or "capacity": save the recorded plot rows (Raptor's rpt_* file)
    raw_export_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:  # noqa: PLR0915
        super().__init__(parent)
        self._entries: dict[str, _Entry] = {}
        #: `deferred_rebuild` depth, and whether a rebuild was asked for
        #: inside it
        self._defer_depth = 0
        self._rebuild_wanted = False
        #: (runs merged, runs asked for) while a batch is still running:
        #: the charts are partial and only the one on screen is built
        self._partial: tuple[int, int] | None = None
        #: ... and those runs came as they finished, not in run order
        self._preview = False
        #: run_needs keys this batch is producing (event log, plots,
        #: analyses, importance); empty when not known
        self._run_options: dict[str, bool] = {}
        #: built charts by title (what the report and the old picker used)
        self._specs: dict[str, charts.ChartSpec] = {}
        self._build_errors: dict[str, str] = {}
        self._time_cache: dict[tuple[str, int, float], charts.ChartSpec] = {}
        self._inputs: dict[str, Any] = {}
        #: ... as given, before `set_phase_scope` cuts them to some phases
        self._given: dict[str, Any] = {}
        self._ao_runs: list[dict[str, Any]] = []
        self._cap_runs: list[dict[str, Any]] = []
        self._cost_runs: list[dict[str, Any]] = []
        self._fixed_costs: dict[str, float] = {}
        self._y_floor = 0.0
        self._wanted = "Run-to-run outcome"
        #: hierarchy id/name for the scope chip, or None for the system
        self._scope: int | str | None = None
        #: the phases drawn (`set_phase_scope`), and what they leave out
        self._phase_scope = phase_scopes.ALL
        self._scope_facts: dict[str, Any] | None = None
        #: follow the canvas level unless the user picked a scope by hand
        self._follow_canvas = True
        #: the canvas level, remembered even while Follow canvas is off
        self._canvas_hierarchy = 0
        #: hierarchy level the ranking and ribbon charts show (0 = all)
        self._depth = 0          # All levels: start fully nested
        #: hierarchy ids picked for the overlay; empty means the top four
        self._selected: list[int] = []
        #: how many items each ranked chart shows (chart key -> count; None
        #: is all); a chart that is not here shows its rule's default
        self._show: dict[str, int | None] = {}
        self._pickers: dict[str, HierarchyTreePopup] = {}
        self._picker_source: dict[str, tuple[int, str]] = {}
        self._picker_attr: dict[str, Any] = {}
        #: a previous run's hierarchy rows, kept across a re-run
        self._baseline_rows: list[dict[str, Any]] | None = None
        self._baseline_label: str | None = None
        #: target for delivered capacity fraction (fraction or None)
        self._capacity_target: float | None = None
        #: group expansion kept while the search box filters the list
        self._search_folded: dict[str, bool] | None = None
        #: how the capacity charts' y axis is framed: auto, full, goal,
        #: probability, exceedance or numeric (see `_capacity_axis_menu`)
        self._capacity_axis_mode = "auto"
        self._capacity_axis_value: float | None = None
        self._capacity_axis_range: tuple[float, float] | None = None
        #: run-by-run hierarchy plot: None shows the static summary, an
        #: int the run being shown. Never started on its own.
        self._hops_frame: int | None = None
        #: overview pictures: key -> (spec drawn, look it was drawn in,
        #: picture, monotonic time drawn)
        self._thumbs: dict[str, tuple[Any, tuple, QPixmap, float]] = {}
        self._thumb_widget: ChartWidget | None = None
        #: the next rebuild is only more runs of the same running batch
        self._partial_refresh = False
        #: the chart key last drawn in the big chart (see `_show_current`)
        self._shown_key: str | None = None
        #: per chart key: (spec built, view it was shown in, spec shown)
        self._shown_specs: dict[str, tuple[Any, tuple, Any]] = {}
        #: the chart list's shape as last built: (group, chart keys) per
        #: group. A rebuild with the same shape updates the rows in place.
        self._nav_shape: tuple | None = None
        self._hops_timer = QTimer(self)
        self._hops_timer.setInterval(HOPS_INTERVAL_MS)
        self._hops_timer.timeout.connect(self._hops_tick)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(True)
        lay.addWidget(split)

        left = QWidget()
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(SPACING.get("xs", 4))
        self.search = QLineEdit()
        self.search.setObjectName("ChartSearch")
        self.search.setPlaceholderText("Search charts…")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search charts")
        self.search.setToolTip("Filter the chart list by title or group (Esc clears)")
        self.search.textChanged.connect(self._filter_charts)
        escape = QShortcut(QKeySequence("Escape"), self.search)
        escape.activated.connect(self.search.clear)
        left_lay.addWidget(self.search)
        #: the All charts heading (see `ALL_CHARTS`), set by `_rebuild`
        self._all_item: QTreeWidgetItem | None = None
        self.nav = QTreeWidget()
        self.nav.setObjectName("ChartList")
        self.nav.setHeaderHidden(True)
        self.nav.setRootIsDecorated(False)
        self.nav.setIndentation(10)
        self.nav.setUniformRowHeights(True)
        self.nav.setMinimumWidth(150)
        self.nav.setExpandsOnDoubleClick(False)
        self.nav.currentItemChanged.connect(self._on_current)
        # A heading shows its group's overview (see `_on_nav_clicked`); its
        # caret, the Left/Right keys and a second click fold it away (the
        # list is long on a short dock).
        self._press_was_current = False
        self.nav.viewport().installEventFilter(self)
        self.nav.itemClicked.connect(self._on_nav_clicked)
        self.nav.itemExpanded.connect(self._sync_caret)
        self.nav.itemCollapsed.connect(self._sync_caret)
        left_lay.addWidget(self.nav, 1)
        split.addWidget(left)
        self._left = left
        self._narrow = False

        right = QWidget()
        rlay = QVBoxLayout(right)
        rlay.setContentsMargins(SPACING["md"], SPACING["sm"], SPACING["md"], SPACING["sm"])
        rlay.setSpacing(SPACING["sm"])
        # In a narrow dock the 210 px chart list would take half the width:
        # a grouped drop-down above the chart stands in for it.
        self.nav_combo = QComboBox()
        self.nav_combo.setObjectName("ChartListCombo")
        self.nav_combo.setAccessibleName("Chart")
        self.nav_combo.setToolTip("Choose a chart; the groups are the headings")
        self.nav_combo.setMaxVisibleItems(24)
        self.nav_combo.hide()
        #: per drop-down row: (is a heading, group name or chart key)
        self._combo_rows: list[tuple[bool, str]] = []
        self.nav_combo.activated.connect(self._on_combo_activated)
        rlay.addWidget(self.nav_combo)
        self._bar = self._build_bar()
        rlay.addLayout(self._bar)
        self.chip_row = QWidget()
        self.chip_row.setObjectName("CompareChips")
        self._chip_lay = QHBoxLayout(self.chip_row)
        self._chip_lay.setContentsMargins(0, 0, 0, 0)
        self._chip_lay.setSpacing(SPACING["sm"])
        self.chip_row.hide()
        rlay.addWidget(self.chip_row)
        self.busy_label = QLabel("")
        self.busy_label.setObjectName("SectionNote")
        self.busy_label.setWordWrap(True)
        self.busy_label.hide()
        rlay.addWidget(self.busy_label)
        self.stack = QStackedWidget()
        self.chart = ChartWidget()
        self.chart.locate_requested.connect(self.locate_requested)
        self.chart.row_shown.connect(self.row_shown)
        self._clock = RevealClock(self.chart)
        self._jobs = ChartJobs(self)
        self._jobs.ready.connect(self._on_chart_built)
        #: the token of the chart being built for the pane, if one is
        self._building: int | None = None
        # The overview's charts are worked out on their own worker, one at a
        # time: on the GUI thread a big batch's took seconds each, and
        # nothing could be clicked or scrolled until they were all done.
        self._thumb_jobs = ChartJobs(self)
        self._thumb_jobs.ready.connect(self._on_thumb_built)
        self._thumb_building: str | None = None
        self._chart_token = 0
        #: raw `ChartSpec` cache: key -> (spec, estimated point cost)
        self._chart_cache: OrderedDict[tuple, tuple[Any, int]] = OrderedDict()
        self._chart_cache_cost = 0
        self._cache_epoch = 0
        self._busy_title = ""
        self._chart_dim = QGraphicsOpacityEffect(self.chart)
        self._chart_dim.setOpacity(1.0)
        self.chart.setGraphicsEffect(self._chart_dim)
        # a short dock (1280 x 720) squashed the plot to about 100 px with
        # its legend taking a third: keep a readable height and scroll
        self.chart_scroll = self._scrolling(self.chart)
        self.stack.addWidget(self.chart_scroll)
        self.stack.addWidget(self._build_missing_panel())
        self.overview = ChartGroupOverview()
        self.overview.set_providers(self._thumb_cached, self._thumb_render,
                                    self._thumb_ready)
        self.overview.chart_chosen.connect(self._open_chart)
        self.stack.addWidget(self.overview)
        rlay.addWidget(self.stack, 1)
        #: "Partial: 120 of 500 runs" while a batch is still running
        self.partial_note = PreviewNote()
        # The chip stands at the top, in the bar, where it moves nothing as
        # it comes and goes; the words under the chart say how many runs.
        self.partial_chip = self.partial_note.chip
        self._bar.addWidget(self.partial_chip)
        self.partial_chip.hide()
        self.partial_label = self.partial_note.text
        self.partial_label.setWordWrap(True)
        rlay.addWidget(self.partial_note)
        self.note = QLabel("")
        self.note.setObjectName("SectionNote")
        self.note.setWordWrap(True)
        self.note.hide()
        rlay.addWidget(self.note)
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([210, 800])
        from raptor.gui.resources.design_tokens import ThemeManager
        ThemeManager.instance().on_changed(self._on_theme_changed)
        self._style_bar()
        for picker_button in (self.scope_button, self.compare_button):
            picker_button.installEventFilter(self)     # Enter opens it too
        self._sync_controls(None)
        self._update_scope_button()
        self._update_compare_button()
        self._update_depth_menu()

    @staticmethod
    def _scrolling(chart: QWidget) -> QWidget:
        """The chart at a readable height, in a scroll area."""
        from PySide6.QtWidgets import QFrame, QScrollArea
        chart.setMinimumHeight(CHART_MIN_HEIGHT)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(chart)
        return scroll

    def _build_bar(self) -> FlowLayout:  # noqa: PLR0915
        """Run picker, axis floor and Export: shown only where a chart uses
        them.  The row wraps in a narrow dock rather than squeezing its
        buttons (pt-BR's longer words read "Comparar...incipais")."""
        bar = FlowLayout(spacing=SPACING["sm"])
        self.scope_button = _PickerButton()
        self.scope_button.setText("Scope: System")
        self.scope_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.scope_button.setToolTip(
            "Show the charts for the whole system or for one hierarchy. "
            "It follows the canvas unless you pick a scope here.")
        self.scope_button.setAccessibleName("Chart scope")
        self.scope_button.clicked.connect(lambda _c=False: self._open_picker("scope"))
        bar.addWidget(self.scope_button)
        self.follow_button = QToolButton()
        self.follow_button.setText("Follow canvas")
        self.follow_button.setCheckable(True)
        self.follow_button.setChecked(True)
        self.follow_button.setToolTip(
            "When on, drilling into a hierarchy on the canvas changes the "
            "chart scope too")
        self.follow_button.toggled.connect(self._on_follow_toggled)
        bar.addWidget(self.follow_button)
        self.depth_box = QComboBox()
        self.depth_box.setAccessibleName("Hierarchy depth")
        self.depth_box.setToolTip(
            "Depth: ranking charts show one level; the treemap and sunburst "
            "grow this many levels.  All levels shows the whole tree.")
        self.depth_box.currentIndexChanged.connect(self._on_depth_changed)
        bar.addWidget(self.depth_box)
        self.show_box = QComboBox()
        self.show_box.setAccessibleName("Items shown")
        self.show_box.setToolTip(
            "How many items the ranking draws, largest first. The rest are "
            "folded into \"N others\" or left off the chart; All items lists "
            "every one.")
        self.show_box.currentIndexChanged.connect(self._on_show_changed)
        bar.addWidget(self.show_box)
        self.items_button = QPushButton("All items…")
        self.items_button.setAccessibleName("All items behind this chart")
        self.items_button.setToolTip(
            "A table of every item behind this ranking, including the ones "
            "in \"N others\" or past the Show count. Sort it or export it "
            "as a CSV file.")
        self.items_button.clicked.connect(lambda _c=False: self.show_all_items())
        bar.addWidget(self.items_button)
        self.layout_box = QComboBox()
        self.layout_box.setAccessibleName("Nested hierarchy layout")
        self.layout_box.setToolTip(
            "How the nested hierarchy is drawn: a treemap favours labels and "
            "exact areas; a sunburst favours depth and structure")
        self.layout_box.addItem("Treemap", "treemap")
        self.layout_box.addItem("Sunburst", "sunburst")
        self.layout_box.currentIndexChanged.connect(
            lambda _i: self._show_current())
        bar.addWidget(self.layout_box)
        self.sankey_box = QComboBox()
        self.sankey_box.setAccessibleName("Lost capacity Sankey grouping")
        self.sankey_box.setToolTip(
            "Group the lost flow by hierarchy and cause, or go straight "
            "from the lost flow to the causes")
        self.sankey_box.addItem("Hierarchy → cause", True)
        self.sankey_box.addItem("Cause only", False)
        self.sankey_box.currentIndexChanged.connect(
            lambda _i: self._show_current())
        bar.addWidget(self.sankey_box)
        self.sankey_delivered = QToolButton()
        self.sankey_delivered.setText("Delivered")
        self.sankey_delivered.setCheckable(True)
        self.sankey_delivered.setChecked(True)
        self.sankey_delivered.setToolTip(
            "Show the delivered branch. Turn it off when the loss is a small "
            "share of the generated flow, so the lost flow fills the figure")
        self._compare_applies = False
        self._chips_shown = 0
        self._sankey_auto = True     # the loss is small: start from it, until the user chooses
        self.sankey_delivered.toggled.connect(self._on_sankey_delivered)
        bar.addWidget(self.sankey_delivered)
        self.compare_button = _PickerButton()
        self.compare_button.setAccessibleName("Compare hierarchies")
        self.compare_button.setText("Compare: top 4")
        self.compare_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.compare_button.setToolTip(
            "Pick hierarchies to compare: two or more, up to six for the "
            "overlay, twelve for the small multiples and run-by-run charts, "
            "four for the Sankey. With none picked, the ones with the most "
            "downtime are compared (set how many with Show).")
        self.compare_button.clicked.connect(lambda _c=False: self._open_picker("compare"))
        bar.addWidget(self.compare_button)
        self.baseline_button = QToolButton()
        self.baseline_button.setAccessibleName("Hierarchy baseline")
        self._retext(self.baseline_button, "Baseline: none")
        self.baseline_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.baseline_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.baseline_button.setToolTip(
            "Keep this run's hierarchy table as the baseline, then run again "
            "to see the change by hierarchy")
        self.baseline_menu = QMenu(self.baseline_button)
        self.set_baseline_action = self.baseline_menu.addAction(
            "Set current as baseline", self._set_baseline)
        self.clear_baseline_action = self.baseline_menu.addAction(
            "Clear baseline", self._clear_baseline)
        self.clear_baseline_action.setEnabled(False)
        self.baseline_button.setMenu(self.baseline_menu)
        bar.addWidget(self.baseline_button)
        self.hops_play = QToolButton()
        self.hops_play.setText("Play")
        self.hops_play.setAccessibleName("Play or pause the run-by-run animation")
        self.hops_play.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.hops_play.clicked.connect(self.toggle_hops_play)
        self.hops_step = QToolButton()
        self.hops_step.setText("Step")
        self.hops_step.setAccessibleName("Show the next run")
        self.hops_step.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.hops_step.setToolTip("Show the next run (pauses the animation)")
        self.hops_step.clicked.connect(self.step_hops)
        self.hops_summary = QToolButton()
        self.hops_summary.setText("Summary")
        self.hops_summary.setAccessibleName("Back to the summary of all runs")
        self.hops_summary.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.hops_summary.setToolTip("Stop and show every run at once")
        self.hops_summary.clicked.connect(lambda _c=False: self.stop_hops(reset=True))
        self.hops_label = QLabel("")
        self.hops_label.setObjectName("SectionNote")
        self.hops_label.setAccessibleName("Run being shown")
        for hops_widget in (self.hops_play, self.hops_step, self.hops_summary,
                            self.hops_label):
            bar.addWidget(hops_widget)
        self.run_label = QLabel(i18n.tr("Run", "Results"))
        self.run_box = QSpinBox()
        self.run_box.setMinimum(1)
        self.run_box.setAccelerated(True)
        self.run_box.setToolTip("The run this chart shows (arrow keys step through them)")
        self.run_box.valueChanged.connect(lambda _v: self._show_current())
        self.run_of = QLabel("")
        self.run_of.setObjectName("SectionNote")
        self.floor_button = QPushButton("Axis from: auto")
        self.floor_button.setToolTip(
            "Where the availability axis starts (0 to 99.9999 %). Auto fits the "
            "axis to the data; a value above 0 is a fixed floor used by every "
            "availability chart over time. Saved with the model.")
        self.floor_button.clicked.connect(self._ask_floor)
        self.target_button = self._target_control()
        self.capacity_target_button = QPushButton("Capacity target: none")
        self.capacity_target_button.setToolTip(
            "A target share of the generated flow that must be delivered, drawn "
            "as a dashed line on the capacity charts and judged (met or "
            "missed) in their captions. Saved in the model file; the "
            "simulation does not change.")
        self.capacity_target_button.clicked.connect(self._ask_capacity_target)
        self.capacity_axis_button = self._capacity_axis_control()
        self.fold_box = QComboBox()
        # the same presets `run_chart(fold=...)` and `--chart-fold` take
        for text, mode in charts.FOLD_PRESETS.items():
            self.fold_box.addItem(text, mode)
        self.fold_box.setToolTip(
            "Gather the tail into one \"N others\" row or cell: keep the top "
            "10 or 20, keep a quartile, or take the smallest items until they "
            "are the last 5 % of the total. On screen and in what you save; "
            "the caption names the folded items")
        self.fold_box.currentIndexChanged.connect(lambda _i: self._show_current())
        for widget in (self.run_label, self.run_box, self.run_of):
            bar.addWidget(widget)
        bar.addStretch(1)
        bar.addWidget(self.fold_box)
        bar.addWidget(self.target_button)
        bar.addWidget(self.capacity_target_button)
        bar.addWidget(self.capacity_axis_button)
        bar.addWidget(self.floor_button)
        self.animate_button = QToolButton()
        self.animate_button.setText("Animate")
        self.animate_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.animate_button.setAccessibleName("Animate this chart")
        self.animate_button.clicked.connect(self.animate_chart)
        self.animate_button.hide()
        bar.addWidget(self.animate_button)
        self.export_button = QToolButton()
        self.export_button.setText("Export")
        self.export_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.export_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.export_menu = QMenu(self.export_button)
        self.export_menu.addAction("Copy image", self.copy_image)
        self.export_menu.addAction("Save PNG…", self._ask_png)
        self.export_menu.addAction("Save SVG…", self._ask_svg)
        self.export_menu.addAction("Save PDF…", self._ask_pdf)
        self.export_menu.addAction("Save chart data (CSV)…", self._ask_csv)
        self.all_items_action = self.export_menu.addAction(
            "Save all items (CSV)…", self._ask_all_items_csv)
        self.all_items_action.setToolTip(
            "Every item behind the ranking, not only the ones drawn")
        self.export_menu.addSeparator()
        self.page_menu = self.export_menu.addMenu("Page size")
        self.page_menu.setToolTipsVisible(True)
        group = QActionGroup(self.page_menu)
        self.page_actions: dict[str, QAction] = {}
        for key, text in chart_export.PAGE_CHOICES:
            action = self.page_menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(key == ChartWidget.export_page)
            action.triggered.connect(lambda _c=False, k=key: self.set_export_page(k))
            group.addAction(action)
            self.page_actions[key] = action
        self.export_menu.addSeparator()
        self.raw_action = self.export_menu.addAction(
            "Save the recorded plot rows…", self._ask_raw)
        self.raw_action.setToolTip("Every recorded row, in Raptor's rpt_*_plot file layout")
        self.export_button.setMenu(self.export_menu)
        bar.addWidget(self.export_button)
        return bar

    def _build_missing_panel(self) -> QWidget:
        """What a chart the run cannot draw needs, with a button when one helps."""
        empty = QWidget()
        elay = QVBoxLayout(empty)
        elay.addStretch(1)
        self.missing_title = QLabel("")
        title_font = QFont(self.font())
        title_font.setPointSizeF(title_font.pointSizeF() + 2)
        title_font.setBold(True)
        self.missing_title.setFont(title_font)
        self.missing_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.missing_text = QLabel("")
        self.missing_text.setWordWrap(True)
        self.missing_text.setTextFormat(Qt.TextFormat.RichText)
        self.missing_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.missing_action = QPushButton("")
        self.missing_action.clicked.connect(self._on_missing_action)
        elay.addWidget(self.missing_title)
        elay.addWidget(self.missing_text)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.missing_action)
        row.addStretch(1)
        elay.addLayout(row)
        elay.addStretch(2)
        return empty

    # -- hierarchy scope -------------------------------------------------

    def _scope_row(self) -> dict[str, Any] | None:
        attribution = self._inputs.get("attribution")
        if self._scope in (None, "", 0, "0"):
            return None
        try:
            return hier.resolve(attribution, self._scope)
        except ValueError:
            return None

    def _scope_meta(self) -> dict[str, Any]:
        attribution = self._inputs.get("attribution")
        return hier.scope_meta(attribution, self._scope_row())

    @staticmethod
    def _retext(widget: Any, text: str) -> None:
        """Set text built at run time, in the GUI language: the English is
        written and the widget pass translates it, so switching the language
        back restores the English."""
        widget.setText(text)
        i18n.translate_widgets(widget)

    def _scope_text(self) -> str:
        row = self._scope_row()
        if row is None:
            return "Scope: System"
        if hier.is_tag(row) and not row.get("within"):
            return "Scope: #" + str(row.get("name") or "")
        if hier.is_tag(row):
            return ("Scope: #" + str(row.get("name") or "") + " in "
                    + " > ".join(str(p) for p in (row.get("path") or [])[:-1]))
        return "Scope: " + " > ".join(str(part) for part in row.get("path") or [row["name"]])

    def _update_scope_button(self) -> None:
        self._retext(self.scope_button, self._scope_text())
        picker = self._pickers.get("scope")
        if picker is not None and picker.isVisible():
            picker.set_current(self._scope_picker_current())

    def _scope_picker_current(self) -> list[int]:
        row = self._scope_row()
        return [int(row.get("id") or 0)] if row is not None else []

    def _update_compare_button(self) -> None:
        count = len(self._selected)
        key = self.selected_key() or ""
        rule = ranking.SHOW_RULES.get(key)
        top = self._top(key) if rule is not None and key in ranking.COMPARE_LIMITS else 4
        self._retext(self.compare_button,
                     f"Compare: top {top}" if not count else
                     f"Compare: {count} selected")
        picker = self._pickers.get("compare")
        if picker is not None and picker.isVisible():
            picker.set_current(list(self._selected))
        self._update_chips()

    def picker(self, mode: str) -> HierarchyTreePopup:
        """The scope or compare picker, built on first use and rebuilt only
        when the hierarchies changed (a 3,000-row tree is not free)."""
        picker = self._pickers.get(mode)
        if picker is None:
            picker = HierarchyTreePopup(mode, self)
            picker.scope_chosen.connect(
                lambda ref: self.set_scope(ref or None, follow=False))
            picker.compare_chosen.connect(self.set_compare)
            self._pickers[mode] = picker
            if mode == "compare":
                picker.set_limit(ranking.COMPARE_LIMITS.get(
                    self.selected_key() or "", 4))
        attribution = self._inputs.get("attribution")
        source = (id(attribution), i18n.current_locale())
        if self._picker_source.get(mode) != source or self._picker_attr.get(mode) is not attribution:
            current = (self._scope_picker_current() if mode == "scope"
                       else list(self._selected))
            picker.set_rows(
                hier.rows(attribution), current=current,
                tags=hier.tag_rows(attribution),
                within=(hier.tag_within_rows(attribution)
                        if mode == "scope" else ()))
            self._picker_source[mode] = source
            self._picker_attr[mode] = attribution
        else:
            picker.set_current(self._scope_picker_current() if mode == "scope"
                               else list(self._selected))
        i18n.translate_widgets(picker)
        return picker

    def _open_picker(self, mode: str) -> None:
        button = self.scope_button if mode == "scope" else self.compare_button
        self.picker(mode).popup_below(button)

    def _update_chips(self) -> None:
        """One chip per explicitly compared hierarchy: swatch, name, close."""
        while self._chip_lay.count():
            item = self._chip_lay.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        attribution = self._inputs.get("attribution")
        names = {int(row.get("id") or 0): str(row.get("name") or "")
                 for row in hier.rows(attribution)}
        names.update({int(row.get("id") or 0): "#" + str(row.get("name") or "")
                      for row in hier.tag_rows(attribution)})
        shown = [ref for ref in self._selected if ref in names]
        for index, ref in enumerate(shown):
            self._chip_lay.addWidget(self._make_chip(
                ref, names[ref], hier.SERIES_COLOURS[
                    index % len(hier.SERIES_COLOURS)]))
        self._chip_lay.addStretch(1)
        self._chips_shown = len(shown)
        self.chip_row.setVisible(bool(shown) and self._compare_applies)
        self._style_chips()

    def _make_chip(self, ref: int, name: str, colour: str) -> QFrame:
        chip = QFrame()
        chip.setObjectName("CompareChip")
        chip.setProperty("chipColour", colour)
        lay = QHBoxLayout(chip)
        lay.setContentsMargins(SPACING["sm"], 2, 2, 2)
        lay.setSpacing(SPACING["xs"])
        swatch = QLabel()
        swatch.setObjectName("CompareChipSwatch")
        swatch.setFixedSize(12, 12)
        swatch.setStyleSheet(
            f"background: {colour}; border-radius: 6px; border: none;")
        lay.addWidget(swatch)
        label = QLabel(name)
        label.setObjectName("CompareChipName")
        lay.addWidget(label)
        close = QToolButton()
        close.setObjectName("CompareChipClose")
        close.setText("\u00d7")
        close.setAutoRaise(True)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        remove = i18n.tr("Remove {name} from comparison", "Results").format(
            name=name)
        close.setAccessibleName(remove)
        close.setToolTip(remove)
        close.clicked.connect(lambda _c=False, ref=ref: self._remove_compare(ref))
        lay.addWidget(close)
        return chip

    def _remove_compare(self, ref: int) -> None:
        self.set_compare([r for r in self._selected if r != ref])

    def _style_bar(self) -> None:
        """Frame the toolbar's buttons (the dock's own style leaves a bare
        QToolButton looking like a label) and put a caret on the two that
        open a picker.  Theme tokens, so light, dark and contrast follow."""
        from PySide6.QtGui import QColor

        c = active_colour()
        rim = QColor(c["border"])
        ink = QColor(c["muted"])
        edge = QColor((rim.red() + ink.red()) // 2, (rim.green() + ink.green()) // 2,
                      (rim.blue() + ink.blue()) // 2).name()
        base = (
            f"QToolButton {{ background: {c['surface']}; color: {c['text']};"
            f" border: 1px solid {edge}; border-radius: 4px;"
            f" padding: 3px {SPACING['sm']}px; }}"
            f"QToolButton:hover {{ background: {c['canvas']};"
            f" border-color: {c['accent']}; }}"
            f"QToolButton:pressed {{ background: {c['border']}; }}"
            f"QToolButton:focus {{ border: 2px solid {c['accent']}; }}"
            f"QToolButton:checked {{ background: rgba(20, 121, 201, 0.14);"
            f" border-color: {c['accent']}; color: {c['accent']}; }}")
        caret = f"QToolButton {{ padding-right: {_PickerButton.CARET_ROOM}px; }}"
        for button in (self.follow_button, self.sankey_delivered,
                       self.hops_play, self.hops_step, self.hops_summary):
            button.setStyleSheet(base)
        for button in (self.scope_button, self.compare_button):
            button.setStyleSheet(base + caret)
        for button in (self.baseline_button, self.export_button):
            button.setStyleSheet(base)

    def _style_chips(self) -> None:
        """Chip colours from the active theme tokens (re-run on a switch)."""
        c = active_colour()
        self.chip_row.setStyleSheet(
            f"QFrame#CompareChip {{ background: {c['group_header']};"
            f" border: 1px solid {c['border']}; border-radius: 10px; }}"
            f"QLabel#CompareChipName {{ color: {c['text']}; background: transparent; }}"
            f"QToolButton#CompareChipClose {{ color: {c['muted']};"
            f" border: none; border-radius: 8px; padding: 0 4px;"
            f" background: transparent; }}"
            f"QToolButton#CompareChipClose:hover {{ color: {c['text']};"
            f" background: {c['border']}; }}"
            f"QToolButton#CompareChipClose:focus {{ border: 2px solid"
            f" {c['accent']}; }}")

    # -- mission and non-mission phases -------------------------------------

    def set_phase_scope(self, scope: str) -> None:
        """Draw the charts over all phases, or the mission or the
        non-mission phases alone (the Results dock's Phases control)."""
        if scope == self._phase_scope:
            return
        self._phase_scope = scope
        self._inputs = self._scoped_inputs()
        self._invalidate_chart_cache()
        # what is on screen is of other phases: nothing to keep meanwhile
        self._thumbs.clear()
        self.overview.forget_pictures()
        self._shown_key = None
        self.chart.set_spec(None)
        self._rebuild()

    def phase_scope(self) -> str:
        return self._phase_scope

    def _scoped_inputs(self) -> dict[str, Any]:
        """The results the page was given, cut to the phases chosen: what a
        run did not split is left out, so no chart can draw it as if it
        were."""
        given = self._given
        self._scope_facts = None
        if self._phase_scope == phase_scopes.ALL or not given:
            return dict(given)
        from raptor.api.insight import drivers
        scope = self._phase_scope
        # a target is on the whole run: it is not judged over some phases
        out: dict[str, Any] = {**given, "report_data": [], "periods": None, "per_run": [],
               "attribution": None, "target": None}
        report = given.get("report_data") or []
        compact = (report.compact_rows() if hasattr(report, "compact_rows")
                   else None)
        if compact is not None:
            from raptor.api.run import _rd_to_dict
            rows = [_rd_to_dict(rd) for rd in compact]
        else:
            rows = list(given.get("per_run") or [])
        if phase_scopes.has_split(rows):
            out["per_run"] = phase_scopes.scoped_rows(rows, scope)
            self._scope_facts = phase_scopes.facts(rows, scope)
        if given.get("attribution"):
            try:
                out["attribution"] = drivers.scoped(given["attribution"], scope)
                self._scope_facts = out["attribution"]["phase_scope"]
            except (ValueError, drivers.NoAttribution):
                pass
        if out["measure"] == "dependability" and scope != phase_scopes.MISSION:
            out["measure"] = "availability"
        return out

    def _judged_capacity_target(self) -> float | None:
        """The capacity target where a chart may judge it: over all phases."""
        return (self._capacity_target
                if self._phase_scope == phase_scopes.ALL else None)

    def _in_phase_scope(self, entry: _Entry) -> _Entry:
        """`entry` over the phases chosen: its chart says which phases it
        covers, or the reason there is none stands in its place."""
        # the nested map is drawn as the treemap or the sunburst
        name = ("hierarchy-treemap" if entry.key == "hierarchy-map"
                else entry.key)
        reason = charts.phase_scope_reason(name)
        if reason:
            return _Entry(entry.key, entry.title, entry.group, None, reason,
                          SHOW_ALL_PHASES, whole_missing=entry.missing)
        build = entry.build
        if entry.missing or build is None:
            return entry

        return replace(entry, build=lambda: self._with_phases(entry.key, build()))

    def _with_phases(self, key: str,
                     spec: charts.ChartSpec | None) -> charts.ChartSpec | None:
        """A chart just built, saying which phases it covers."""
        found = self._scope_facts
        if spec is None or found is None:
            return spec
        return charts.with_scope_note(spec, found, key)

    def _on_depth_changed(self, _index: int) -> None:
        self._depth = int(self.depth_box.currentData() or 0)
        self._rebuild()

    def _update_depth_menu(self) -> None:
        if not hasattr(self, "depth_box"):
            return
        # Levels count from the chosen hierarchy (from the top of the model
        # for the system or a tag): "1 level down" inside FDR_EB11 means its
        # own children, not the model's second level (#351).
        row = self._scope_row()
        inside = row is not None and not hier.is_tag(row)
        depth = hier.depth_below(self._inputs.get("attribution"), row)
        self.depth_box.blockSignals(True)
        self.depth_box.clear()
        self.depth_box.addItem("All levels", 0)
        for level in range(1, max(1, depth) + 1):
            if inside:
                label = "1 level down" if level == 1 else f"{level} levels down"
            else:
                label = "Top level" if level == 1 else f"Level {level}"
            self.depth_box.addItem(label, level)
        index = self.depth_box.findData(self._depth)
        self.depth_box.setCurrentIndex(max(0, index))
        self._depth = int(self.depth_box.currentData() or 0)
        self.depth_box.blockSignals(False)

    def _on_theme_changed(self, _dark: bool) -> None:
        """The list's muted text and the painted chart follow the theme."""
        self._style_chips()
        self._style_bar()
        self._time_cache.clear()
        self._invalidate_chart_cache()
        self._rebuild()

    def _fallback_after_scope(self) -> None:
        """A system-only chart becomes unavailable on drilling in; move to a
        ranking that can answer the same question inside the scope."""
        key = self.selected_key()
        entry = self._entries.get(key or "")
        if (key == "hierarchy-scorecard" and entry is not None
                and entry.missing and self._scope_row() is not None):
            self.select("Hierarchy Pareto")

    def _depth_value(self) -> int:
        return int(self._depth or 0)

    def _ranking_depth(self) -> int:
        """0 is All levels for nested charts; rankings use the top level."""
        return int(self._depth or 1)

    def _inside_depth(self) -> int:
        """Inside a chosen hierarchy the rankings count levels from it, and
        All levels (0) opens every level down to the elements (#351); for
        the whole model they keep one level, the top by default."""
        row = self._scope_row()
        if row is not None and not hier.is_tag(row):
            return int(self._depth or 0)
        return self._ranking_depth()

    def _compare_refs(self, key: str | None = None) -> list[int] | None:
        """The comparison set: explicit picks, or the scope's children.

        Without a scope this is None (the charts choose the top few, as many
        as Show says); with a scope and no explicit picks the comparison
        stays inside it, so a scoped overlay cannot silently show a sibling.
        `key` is the chart asking: explicit picks are cut to what that chart
        draws (see `_note_picks`), and the scope's children to its Show count.
        """
        limit = ranking.COMPARE_LIMITS.get(key or "", ranking.COMPARE_MAX)
        if self._selected:
            return list(self._selected)[:limit]
        row = self._scope_row()
        if row is None:
            return None
        if hier.is_tag(row):
            return [int(row.get("id") or 0)] if row.get("trials") else None
        prefix = hier.path_text(row) + " > "
        children = [item for item in hier.rows(self._inputs.get("attribution"))
                    if item is not row and hier.path_text(item).startswith(prefix)
                    and float((item.get("dtci") or {}).get("mean") or 0.0) > 0]
        if self._depth:
            # the sub-hierarchies that many levels below the scope (#351)
            level = hier.base_depth(row) + int(self._depth)
            children = ([item for item in children
                         if int(item.get("depth") or 0) == level] or children)
        children.sort(key=lambda item: -(float((item.get("dtci") or {})
                                               .get("mean") or 0.0)))
        count = self._top(key) if key in ranking.COMPARE_LIMITS else 4
        return [int(item.get("id") or 0) for item in children[:count]] or [
            int(row.get("id") or 0)]

    _SHOW_TIP = (
        "How many items the ranking draws, largest first. The rest are "
        "folded into \"N others\" or left off the chart; All items lists "
        "every one.")

    def _top(self, key: str) -> int | None:
        """How many items the ranked chart `key` draws (None: all)."""
        rule = ranking.SHOW_RULES.get(key)
        if rule is None:
            return None
        choice = self._show.get(key, rule.default)
        return choice if choice in rule.options() else rule.default

    def _on_show_changed(self, _index: int) -> None:
        key = self.selected_key() or ""
        if key not in ranking.SHOW_RULES:
            return
        data = self.show_box.currentData()
        self._show[key] = int(data) if data else None
        self._update_compare_button()
        self._rebuild()

    def _sync_show(self, key: str) -> None:
        """Fill the Show list for chart `key`: its rule's counts, and the
        reader's choice for it (remembered for the session)."""
        rule = ranking.SHOW_RULES.get(key)
        self.show_box.blockSignals(True)
        self.show_box.clear()
        if rule is not None:
            for count in rule.options():
                self.show_box.addItem(
                    i18n.tr("All") if count is None else
                    i18n.tr("Top %1").replace("%1", str(count)), count or 0)
            index = self.show_box.findData(self._top(key) or 0)
            self.show_box.setCurrentIndex(max(0, index))
            self.show_box.setToolTip(
                i18n.tr(self._SHOW_TIP)
                + (f"\n{i18n.tr(rule.note)}" if rule.note else ""))
        self.show_box.blockSignals(False)

    def _note_picks(self, spec: charts.ChartSpec, key: str) -> charts.ChartSpec:
        """Say so when the picks are more than this chart draws."""
        limit = ranking.COMPARE_LIMITS.get(key, ranking.COMPARE_MAX)
        if len(self._selected) > limit:
            spec.caption = (f"{spec.caption} Showing the first {limit} of "
                            f"{len(self._selected)} picked: this chart draws "
                            f"at most {limit}.").strip()
        return spec

    def _hierarchy_map_spec(self, layout: str | None = None) -> charts.ChartSpec:
        """The one nested view, drawn as a treemap or a sunburst."""
        attribution = self._inputs.get("attribution") or {}
        nested_depth = None if not self._depth else self._depth
        row = self._scope_row()
        if nested_depth and row is not None and not hier.is_tag(row):
            # the nested map draws the chosen hierarchy as its first level;
            # "1 level down" means one level below it (#351)
            nested_depth += 1
        layout = self.layout_box.currentData() if layout is None else layout
        if layout == "sunburst":
            return charts.hierarchy_sunburst(
                attribution, self._scope, depth=nested_depth)
        return charts.hierarchy_treemap(
            attribution, self._scope, depth=nested_depth)

    def _on_sankey_delivered(self, _on: bool) -> None:
        self._sankey_auto = False        # an explicit choice sticks
        self._show_current()

    #: Below this share of the generated flow the loss is a sliver next to
    #: the delivered branch, so the Sankey starts from the loss instead.
    SANKEY_SMALL_LOSS = 0.10

    def _sync_sankey_auto(self) -> None:
        """Make the Delivered button follow a very small lost share."""
        if not self._sankey_auto:
            return
        attribution = self._inputs.get("attribution") or {}
        capacity = attribution.get("capacity") or {}
        lost = float((capacity.get("lost_energy") or {}).get("mean") or 0.0)
        delivered = float((capacity.get("delivered_energy") or {})
                          .get("mean") or 0.0)
        share = lost / (lost + delivered) if lost + delivered > 0 else 1.0
        want = share >= self.SANKEY_SMALL_LOSS
        if want != self.sankey_delivered.isChecked():
            self.sankey_delivered.blockSignals(True)
            self.sankey_delivered.setChecked(want)
            self.sankey_delivered.blockSignals(False)

    def _capacity_sankey_spec(self, *, by_hierarchy: bool | None = None,
                              shown: bool | None = None) -> charts.ChartSpec:
        """The lost-capacity Sankey with the grouping controls applied.

        Design: when the loss is under 10 % of the generated flow the
        Delivered branch would take the whole height and leave the loss and
        its hierarchy and cause columns a few pixels.  The chart then starts
        at the loss ("Lost only", the existing Delivered button turned off)
        and the caption says so; clicking Delivered turns the whole flow
        back on and the choice sticks."""
        attribution = self._inputs.get("attribution") or {}
        if by_hierarchy is None:
            by_hierarchy = bool(self.sankey_box.currentData())
        capacity = attribution.get("capacity") or {}
        lost = float((capacity.get("lost_energy") or {}).get("mean") or 0.0)
        delivered = float((capacity.get("delivered_energy") or {}).get("mean") or 0.0)
        share = lost / (lost + delivered) if lost + delivered > 0 else 1.0
        if shown is None:
            self._sync_sankey_auto()
            shown = self.sankey_delivered.isChecked()
        spec = charts.capacity_sankey(
            attribution, self._scope,
            None if self._scope is not None else (
                self._compare_refs("capacity-sankey") if self._selected else None),
            by_hierarchy=by_hierarchy, show_delivered=shown,
            capacity_target=self._judged_capacity_target())
        if self._sankey_auto and not shown:
            spec.caption += (
                f" Showing the lost flow only: it is {pct(share)} of the "
                f"generated flow ({delivered:,.0f} was delivered). Press "
                "Delivered to draw the whole flow.")
        return spec

    def _on_follow_toggled(self, on: bool) -> None:
        self._follow_canvas = bool(on)
        if on:
            self._scope = self._canvas_hierarchy or None
            self._update_scope_button()
            self._update_depth_menu()
            self._time_cache.clear()
            self._invalidate_chart_cache()
            self._rebuild()

    def follow_hierarchy(self, hid: int | None) -> None:
        """The canvas level changed: use it when Follow canvas is on."""
        self._canvas_hierarchy = int(hid or 0)
        if not self._follow_canvas:
            return
        ref = int(hid or 0) or None
        if ref == self._scope:
            return
        self._scope = ref
        self._update_scope_button()
        self._update_depth_menu()
        self._time_cache.clear()
        self._invalidate_chart_cache()
        self._rebuild()
        self._fallback_after_scope()

    def set_scope(self, scope: int | str | None, *, follow: bool | None = None) -> None:
        """Set the chart scope; `follow=False` means a deliberate choice."""
        if follow is not None:
            self._follow_canvas = bool(follow)
            self.follow_button.blockSignals(True)
            self.follow_button.setChecked(self._follow_canvas)
            self.follow_button.blockSignals(False)
        self._scope = scope if scope not in (0, "0", "") else None
        self._update_scope_button()
        self._update_depth_menu()         # its levels count from the scope
        self._time_cache.clear()
        self._invalidate_chart_cache()
        self._rebuild()
        self._fallback_after_scope()

    def set_compare(self, refs: Sequence[int | str]) -> None:
        chosen = []
        for ref in refs:
            try:
                chosen.append(int(hier.resolve(self._inputs.get("attribution"), ref)
                                  .get("id") or 0))
            except ValueError:
                continue
        before = list(self._selected)
        self._selected = list(dict.fromkeys(chosen))[:ranking.COMPARE_MAX]
        self._update_compare_button()
        self._rebuild()
        if before != self._selected:
            self.compare_changed.emit(list(self._selected))

    def selected_hierarchies(self) -> list[int]:
        return list(self._selected)

    def _set_baseline(self) -> None:
        # over all phases, as the chart that compares with it is
        attribution = self._given.get("attribution") or {}
        if not attribution.get("hierarchies"):
            return
        self._baseline_rows = list(attribution["hierarchies"])
        run = self._inputs.get("run_id")
        self._baseline_label = f"run {run}" if run else "this run"
        self._retext(self.baseline_button, "Baseline: set")
        self.clear_baseline_action.setEnabled(True)
        self._rebuild()

    def _clear_baseline(self) -> None:
        self._baseline_rows = None
        self._baseline_label = None
        self._retext(self.baseline_button, "Baseline: none")
        self.clear_baseline_action.setEnabled(False)
        self._rebuild()

    def set_baseline(self, rows: list[dict[str, Any]] | None) -> None:
        self._baseline_rows = list(rows) if rows else None
        self._retext(self.baseline_button,
                     "Baseline: set" if rows else "Baseline: none")
        self.clear_baseline_action.setEnabled(bool(rows))

    # -- input ----------------------------------------------------------

    def set_inputs(self, *, per_run: list[dict] | None = None,
                   attribution: dict[str, Any] | None = None,
                   importance: dict[str, Any] | None = None,
                   report_data: list[Any] | None = None,
                   periods: dict[str, Any] | None = None,
                   units: str = "", run_id: str = "",
                   target: float | None = None,
                   drivers: str = "ready",
                   measure: str = "availability",
                   generated: float | None = None,
                   hierarchy: int | None = None,
                   baseline: list[dict[str, Any]] | None = None,
                   model_hierarchies: bool | None = None,
                   model_phases: bool | None = None,
                   currency: str | None = None,
                   tags_changed: bool = False,
                   run_options: dict[str, bool] | None = None,
                   partial: tuple[int, int] | None = None,
                   preview: bool = False,
                   stats_start: float = 0.0) -> None:
        """Rebuild the list from whatever this result set has, money in
        `currency` (the model's; "$" when not given).

        `partial` is (runs finished, runs asked for) while the batch is still
        running: the page says so, marks each chart's subtitle (so an export
        says so too) and builds only the chart on screen, as this is called
        again and again as runs land. Results without it are final and clear
        the mark.

        `preview` says those runs came in the order they finished, so the
        charts are an approximate preview of the batch.

        `drivers` says where the downtime attribution stands: ``ready``
        (given here, or none possible yet), ``pending`` (it can be worked
        out on request) or ``unavailable`` (the run kept no event log).
        `measure` is the per-run field the convergence chart follows.

        `run_options` names the run_needs options this batch is producing
        while `partial` is set. A chart whose option is already on but has
        no data yet says it is filling in, rather than offering to switch
        the option on and run again (the options are locked mid-run)."""
        before_run = str(self._inputs.get("run_id") or "")
        self._given = {"per_run": per_run or [], "attribution": attribution,
                        "importance": importance, "report_data": report_data or [],
                        "periods": periods, "units": units, "run_id": run_id,
                        "target": target, "drivers": drivers, "measure": measure,
                        "generated": generated,
                        "model_hierarchies": model_hierarchies,
                        "model_phases": model_phases,
                        "currency": currency, "tags_changed": tags_changed,
                        "stats_start": stats_start}
        self._inputs = self._scoped_inputs()
        # New result data: every cached spec describes the old inputs.
        self._invalidate_chart_cache()
        self._run_options = dict(run_options or {})
        self._partial_refresh = (partial is not None and self._partial is not None
                                 and run_id == before_run)
        self._preview = bool(preview and partial)
        self._set_partial(partial)
        self._sankey_auto = True
        if self._follow_canvas:
            self._scope = int(hierarchy) if hierarchy else None
        if self._scope is not None and self._scope_row() is None:
            self._scope = None
        valid_ids = {int(row.get("id") or 0)
                     for row in (((attribution or {}).get("hierarchies") or [])
                                 + hier.tag_rows(attribution))}
        before_selected = list(self._selected)
        # An empty reset (the dock was cleared ahead of a re-run of the same
        # model) holds the picks; the run's own attribution prunes them.
        if attribution is not None or not self._selected:
            self._selected = [hid for hid in self._selected
                              if hid in valid_ids]
        if before_selected != self._selected or (
                self._selected and attribution is not None):
            # Re-sent after a re-run too: the canvas rings were drawn for the
            # previous result set.
            self.compare_changed.emit(list(self._selected))
        if baseline is not None:
            self.set_baseline(baseline)
        self._update_scope_button()
        self._update_compare_button()
        self._update_depth_menu()
        self._time_cache.clear()
        self._invalidate_chart_cache()
        self._rebuild()

    def _set_partial(self, partial: tuple[int, int] | None) -> None:
        self._partial = (int(partial[0]), int(partial[1])) if partial else None
        self.partial_label.setText(self.partial_text())
        self.partial_label.setToolTip(i18n.tr(
            "This shows every run finished so far. Quicker runs, often "
            "the ones with fewer failures, finish first, so availability can "
            "read slightly high until the batch ends. The final results use "
            "every run.") if self._preview and self._partial else "")
        self.partial_note.setVisible(self._partial is not None)
        self.partial_chip.setVisible(self._partial is not None)
        self.partial_chip.setToolTip(self.partial_label.toolTip())

    def partial_line(self) -> tuple[str, str]:
        """(note, tooltip) of the partial results on screen, "" when final."""
        if self._partial is None:
            return "", ""
        return self.partial_label.text(), self.partial_label.toolTip()

    def set_partial_when(self, when: str) -> None:
        """When the next partial results come, after the partial note (on the
        page only: an exported chart does not carry it)."""
        if self._partial is not None:
            text = self.partial_text()
            self.partial_label.setText(f"{text} · {when}" if when else text)

    @property
    def partial(self) -> tuple[int, int] | None:
        """(runs finished, runs asked for) while the charts are partial."""
        return self._partial

    def partial_text(self) -> str:
        if self._partial is None:
            return ""
        done, total = self._partial
        if self._preview:
            return i18n.tr("Approximate preview: {done} of {total} runs so "
                           "far").format(done=f"{done:,}", total=f"{total:,}")
        return i18n.tr("Partial: {done} of {total} runs, updating as runs "
                       "finish").format(done=f"{done:,}", total=f"{total:,}")

    def end_partial(self) -> None:
        """The batch ended without new results (it failed): drop the mark."""
        if self._partial is not None:
            self._set_partial(None)

    def set_series(self, ao_runs: list[dict[str, Any]] | None,
                   cap_runs: list[dict[str, Any]] | None) -> None:
        """The recorded availability and capacity plots (parsed sink rows)."""
        self._ao_runs = list(ao_runs or [])
        self._cap_runs = list(cap_runs or [])
        self._time_cache.clear()
        self._invalidate_chart_cache()
        if self._partial is not None:
            self._partial_refresh = True
        self._rebuild()

    def set_cost_series(self, cost_runs: list[dict[str, Any]] | None) -> None:
        """The parsed interim cost report (cumulative cost snapshots)."""
        self._cost_runs = list(cost_runs or [])
        self._invalidate_chart_cache()
        if self._partial is not None:
            self._partial_refresh = True
        self._rebuild()

    def cost_runs(self) -> list[dict[str, Any]]:
        """What `set_cost_series` was given, for the yearly cost tables."""
        return self._cost_runs

    def set_fixed_costs(self, costs: dict[str, float]) -> None:
        """The model's fixed yearly costs, a part of *Yearly costs by category*."""
        if costs != self._fixed_costs:
            self._fixed_costs = dict(costs)
            self._invalidate_chart_cache()
            self._rebuild()

    def set_y_floor(self, value: float) -> None:
        """The model's saved axis floor (no signal: loading is not an edit)."""
        self._y_floor = max(0.0, min(0.999999, float(value)))
        self._time_cache.clear()
        self._invalidate_chart_cache()
        self._sync_floor_text()
        self._show_current()

    @property
    def y_floor(self) -> float:
        return self._y_floor

    def set_note(self, text: str, *, time_charts_only: bool = False) -> None:
        """A page note.  `time_charts_only` limits it to the recorded-plot
        charts: the rows it describes are what those charts draw, and the
        run-to-run charts (chance of reaching a value, the ladder) use every
        run regardless."""
        self._note_text = text
        self._note_time_only = bool(time_charts_only)
        self._sync_note()

    def _sync_note(self) -> None:
        key = self.selected_key() or ""
        visible = bool(getattr(self, "_note_text", "")) and (
            not getattr(self, "_note_time_only", False)
            or key in timecharts.TIME_CHARTS)
        self.note.setText(getattr(self, "_note_text", ""))
        self.note.setVisible(visible)

    # -- the list -------------------------------------------------------

    @contextlib.contextmanager
    def deferred_rebuild(self) -> Iterator[None]:
        """Hold the chart list's rebuilds until the block ends, then rebuild
        once if anything asked for one.

        A result set reaches this page through several setters (the inputs,
        the recorded plots, the cost series, the attribution when it lands),
        and each rebuilt the whole list, building every chart: four times
        per result set, most of the wait for the results on a big batch.
        """
        self._defer_depth += 1
        try:
            yield
        finally:
            self._defer_depth -= 1
            if self._defer_depth == 0 and self._rebuild_wanted:
                self._rebuild_wanted = False
                self._rebuild()

    def _rebuild(self) -> None:
        if self._defer_depth:
            self._rebuild_wanted = True
            return
        self._rebuild_now()

    def _rebuild_now(self) -> None:  # noqa: C901, PLR0912 - one list rebuild
        self.stop_hops(reset=True, redraw=False)
        current = self.selected_key() or self._wanted
        heading_shown = self.selected_group()
        self._settle_thumbs()
        folded = {self._group_name(item) for item in self._groups()
                  if not item.isExpanded()}
        self._entries = {e.key: e for e in self._catalogue()}
        self._build_errors = {}
        # Every chart used to be built here so its tooltip could carry the
        # subtitle. On a large batch that was seconds of parsing after a
        # run, for charts the reader may never open. Build the chart on
        # screen now and the rest when their card or row needs one
        # (`_static_spec`); an unbuilt row's tooltip is just its title.
        self._specs = {}
        self._shown_specs = {}
        palette = active_colour()
        muted = QColor(palette["muted"])
        if self._refresh_in_place(palette):
            return
        self.nav.blockSignals(True)
        self.nav.clear()
        heading = QFont(self.nav.font())
        heading.setBold(True)
        chosen: QTreeWidgetItem | None = None
        self._add_all_item(heading, muted)
        for group in GROUPS:
            members = [e for e in self._entries.values() if e.group == group]
            if not members:
                continue
            parent = QTreeWidgetItem([i18n.tr(group).upper()])
            parent.setData(0, _GROUP, group)
            parent.setFlags(Qt.ItemFlag.ItemIsEnabled
                            | Qt.ItemFlag.ItemIsSelectable)
            parent.setToolTip(0, i18n.tr(
                "Click to see this group's charts; click the arrow to fold "
                "or unfold it"))
            parent.setFont(0, heading)
            parent.setForeground(0, muted)
            self.nav.addTopLevelItem(parent)
            for entry in members:
                item = self._item(entry, muted)
                parent.addChild(item)
                if entry.key == current:
                    chosen = item
            parent.setExpanded(self._group_name(parent) not in folded
                               or (chosen is not None and chosen.parent() is parent))
        if chosen is None:
            chosen = self._first_available()
        self.nav.blockSignals(False)
        for head in self._groups():
            self._sync_caret(head)
        shown = (self._heading(heading_shown) if heading_shown else None)
        if shown is not None:
            self.nav.setCurrentItem(shown)
        elif chosen is not None:
            self.nav.setCurrentItem(chosen)
        if self.search.text():
            self._filter_charts(self.search.text())
        self._sync_nav_combo()
        self._show_current()

    def _refresh_in_place(self, palette: dict[str, str]) -> bool:
        """With the same charts in the same groups as the list shows (a
        batch still running sends this every second or so), restyle its
        rows in place and show the chart again; False when the list must be
        built afresh. Clearing it scrolled it to the top, dropped the hover
        and the keyboard position, and drew the chart twice."""
        # the headings' language, colour and font are part of the shape
        shape = (i18n.current_locale(), palette["muted"], self.nav.font().key(),
                 tuple((group, tuple(e.key for e in self._entries.values()
                                     if e.group == group))
                       for group in GROUPS))
        if shape != self._nav_shape or self._all_item is None \
                or self.nav.currentItem() is None:
            # (nothing chosen yet: the full build picks the first chart)
            self._nav_shape = shape
            return False
        self._restyle_rows(QColor(palette["muted"]))
        if self.search.text():
            self._filter_charts(self.search.text())
        self._sync_nav_combo()
        self._show_current()
        return True

    def _settle_thumbs(self) -> None:
        """Drop the overview pictures for a rebuild, except after more runs
        of a batch still running, which keeps them a while
        (`PARTIAL_THUMB_AGE`, see `_thumb_cached`)."""
        if self._partial_refresh:
            self._thumbs = {key: (_PARTIAL_HELD, *held[1:])
                            for key, held in self._thumbs.items()}
        else:
            self._thumbs.clear()
        self._partial_refresh = False

    def _add_all_item(self, font: QFont, colour: QColor) -> None:
        """The All charts heading, above the groups."""
        every = QTreeWidgetItem([i18n.tr(ALL_CHARTS).upper()])
        every.setData(0, _GROUP, ALL_CHARTS)
        every.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        every.setToolTip(0, i18n.tr(
            "Every group's charts on one page, under a heading per group"))
        every.setFont(0, font)
        every.setForeground(0, colour)
        self.nav.addTopLevelItem(every)
        self._all_item = every

    #: Below this page width the chart list gives way to the drop-down.
    NARROW_WIDTH = 600

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().resizeEvent(event)
        narrow = self.width() < self.NARROW_WIDTH
        if narrow != self._narrow:
            self._narrow = narrow
            self._left.setVisible(not narrow)
            self.nav_combo.setVisible(narrow)
            self._sync_nav_combo()

    def _combo_row_of(self, item: QTreeWidgetItem | None) -> int:
        if item is None:
            return -1
        key = str(item.data(0, _KEY) or "")
        want = (False, key) if key else (True, self._group_name(item))
        return self._combo_rows.index(want) if want in self._combo_rows else -1

    def _sync_nav_combo(self) -> None:
        """Mirror the chart list in the drop-down: a bold heading per group,
        its charts indented under it, an unavailable chart in italics."""
        combo = self.nav_combo
        combo.blockSignals(True)
        combo.clear()
        self._combo_rows = []
        if self._all_item is not None:
            combo.addItem(self._all_item.text(0))
            combo.setItemData(combo.count() - 1, self._all_item.font(0),
                              Qt.ItemDataRole.FontRole)
            self._combo_rows.append((True, ALL_CHARTS))
        for head in self._groups():
            combo.addItem(head.text(0))
            combo.setItemData(combo.count() - 1, head.font(0), Qt.ItemDataRole.FontRole)
            self._combo_rows.append((True, self._group_name(head)))
            for index in range(head.childCount()):
                child = head.child(index)
                if child is None or child.isHidden():
                    continue
                combo.addItem("    " + child.text(0))
                combo.setItemData(combo.count() - 1, child.font(0),
                                  Qt.ItemDataRole.FontRole)
                combo.setItemData(combo.count() - 1, child.toolTip(0),
                                  Qt.ItemDataRole.ToolTipRole)
                self._combo_rows.append((False, str(child.data(0, _KEY) or "")))
        combo.setCurrentIndex(self._combo_row_of(self.nav.currentItem()))
        combo.blockSignals(False)

    def _on_combo_activated(self, index: int) -> None:
        if not 0 <= index < len(self._combo_rows):
            return
        heading, name = self._combo_rows[index]
        item = (self._heading(name) if heading else
                next((i for i in self._chart_items()
                      if str(i.data(0, _KEY)) == name), None))
        if item is not None:
            self.nav.setCurrentItem(item)

    def _filter_charts(self, text: str) -> None:
        """Show only charts whose title, key or group matches the search."""
        needle = " ".join(text.lower().split())
        groups = self._groups()
        if needle and self._search_folded is None:
            self._search_folded = {self._group_name(group): group.isExpanded()
                                   for group in groups}
        if not needle and self._search_folded is not None:
            folded, self._search_folded = self._search_folded, None
            for group in groups:
                group.setExpanded(folded.get(self._group_name(group), True))
        first: QTreeWidgetItem | None = None
        for group in groups:
            any_visible = False
            for index in range(group.childCount()):
                item = group.child(index)
                entry = self._entries.get(str(item.data(0, _KEY) or ""))
                haystack = " ".join((
                    group.text(0), item.text(0), self._group_name(group),
                    entry.title if entry else "",
                    entry.key if entry else "", entry.group if entry else "",
                    entry.missing if entry else "")).lower()
                visible = not needle or all(part in haystack
                                            for part in needle.split())
                item.setHidden(not visible)
                if visible:
                    any_visible = True
                    if first is None:
                        first = item
            group.setHidden(not any_visible)
            if needle and any_visible:
                group.setExpanded(True)
        self._after_filter(needle, first)

    def _after_filter(self, needle: str, first: QTreeWidgetItem | None) -> None:
        """Keep a shown chart in view, and the cards in step with the search."""
        current = self.nav.currentItem()
        if needle and (current is None or current.isHidden()) and first is not None:
            self.nav.setCurrentItem(first)
        elif self.selected_group() is not None:
            self._show_current()

    def _item(self, entry: _Entry, muted: QColor) -> QTreeWidgetItem:
        """One chart's row: greyed, with the reason, when it cannot be drawn."""
        item = QTreeWidgetItem([i18n.tr(entry.title)])
        item.setData(0, _KEY, entry.key)
        self._style_row(item, entry, muted)
        return item

    def _restyle_rows(self, muted: QColor) -> None:
        """Bring every chart row up to date with `_entries`, in place."""
        for item in self._chart_items():
            entry = self._entries.get(str(item.data(0, _KEY) or ""))
            if entry is not None:
                item.setText(0, i18n.tr(entry.title))
                self._style_row(item, entry, muted)

    def _style_row(self, item: QTreeWidgetItem, entry: _Entry,
                   muted: QColor) -> None:
        if entry.missing:
            italic = QFont(self.nav.font())
            italic.setItalic(True)
            item.setFont(0, italic)
            item.setForeground(0, muted)
            item.setToolTip(0, entry.missing)
        else:
            item.setFont(0, QFont(self.nav.font()))
            item.setData(0, Qt.ItemDataRole.ForegroundRole, None)
            spec = self._specs.get(entry.title)
            spec = chart_i18n.translate_spec(spec)
            title = i18n.tr(entry.title)
            item.setToolTip(0, (f"{title} — {spec.subtitle}"
                                if spec is not None and spec.subtitle
                                else title))

    @staticmethod
    def _group_name(item: QTreeWidgetItem) -> str:
        """A heading's English name (the text shown may be translated)."""
        return str(item.data(0, _GROUP) or item.text(0))

    def _groups(self) -> list[QTreeWidgetItem]:
        items = (self.nav.topLevelItem(i) for i in range(self.nav.topLevelItemCount()))
        return [item for item in items
                if item is not None and item.data(0, _GROUP) != ALL_CHARTS]

    def _chart_items(self) -> list[QTreeWidgetItem]:
        children = (parent.child(j) for parent in self._groups()
                    for j in range(parent.childCount()))
        return [item for item in children if item is not None]

    def _first_available(self) -> QTreeWidgetItem | None:
        return next((item for item in self._chart_items()
                     if not self._entries[item.data(0, _KEY)].missing), None)

    def _catalogue(self) -> list[_Entry]:  # noqa: C901, PLR0912, PLR0915 - one table
        i = self._inputs
        per_run: list[dict] = i.get("per_run") or []
        attribution = i.get("attribution")
        importance = i.get("importance")
        periods = i.get("periods")
        if periods and not periods.get("yearly", True):
            periods = None          # equal lengths of a run that has no years
        year = year_length(str(i.get("units") or "hours"))
        report_data = i.get("report_data") or []
        # Catalogue decisions read only system-level scalars. A live batch
        # hands in `RunRows`, whose iteration decodes each run's spooled
        # detail; use the compact rows for those checks so building the
        # chart list does not wait on every run's per-element maps.
        compact = (report_data.compact_rows()
                   if hasattr(report_data, "compact_rows") else None)
        if compact is None:
            scalar_rows = per_run
        else:
            from raptor.api.run import _rd_to_dict
            scalar_rows = [_rd_to_dict(rd) for rd in compact]
        target, units = i.get("target"), i.get("units") or ""
        if attribution and units and not attribution.get("units"):
            # captions such as the overlay's "Intake caused 42.8 h" read the
            # units from the attribution; the GUI passes them separately
            attribution = {**attribution, "units": units}
        row = self._scope_row()
        source = hier.scoped(attribution, row) if row is not None else (attribution or {})
        scope_reason = ("This chart is system-wide and has no per-hierarchy "
                        "series. Choose System, or use the hierarchy overlay, "
                        "small multiples, heatmap or state ribbon."
                        if row is not None else "")
        measure = ("availability" if row is not None else
                   (i.get("measure") or "availability"))
        # The charts below that read one figure per run take the compact
        # rows: walking `RunRows` decodes every run's spooled detail, and on
        # a big batch a chart then took longer to build than the time
        # between partial results, so it never updated.
        scoped_per_run = (hier.per_run(attribution, row) if row is not None
                          else scalar_rows)
        scoped_target = None if row is not None else target
        # (which measure is the headline follows the whole run's targets)
        if (row is None and self._given.get("target") is None and self._capacity_target is not None
                and measure == "availability"
                and any(r.get("capacity_weighted_availability") is not None
                        for r in scalar_rows)):
            # the only target is on capacity: the answer charts follow the
            # Story's headline, not the time the system delivers anything
            measure = "capacity_weighted_availability"
            scoped_target = self._judged_capacity_target()
        scoped_label = ("share of system downtime" if row is not None
                        else "Delivered capacity fraction"
                        if measure == "capacity_weighted_availability"
                        else measure.replace("_", " ").capitalize())
        # The ladder, the waterfall and the year charts are availability
        # whatever the headline measure is: a dependability target is not
        # drawn on them.
        a_target = (None if row is not None else
                    target if (i.get("measure") or "availability") == "availability"
                    else None)
        entries: list[_Entry] = []

        def add(key: str, title: str, group: str,
                build: Callable[[], charts.ChartSpec | None] | None,
                missing: str = "", action: str = "",
                needs: tuple[str, ...] = ()) -> None:
            if missing and needs and not action:
                action = run_needs.button_text(*needs)
            entries.append(_Entry(key, title, group, build, missing, action,
                                  needs if missing else ()))

        has_runs = bool(per_run) or bool(row is not None and scoped_per_run)
        no_runs = "" if has_runs else "No runs yet: run the model (F5)."
        # the Story's headline measure: the outcome and chance charts drew
        # availability beside a dependability Story and convergence chart
        add("trial-outcome", "Run-to-run outcome", "The answer",
            lambda: _with_run_id(charts.trial_outcome(
                scoped_per_run, measure, label=scoped_label, target=scoped_target,
                units=units), i),
            no_runs)
        add("ecdf", "Chance of reaching a value", "The answer",
            lambda: charts.ecdf(scoped_per_run, measure, label=scoped_label,
                                target=scoped_target, units=units,
                                higher_is_better=row is None), no_runs)
        add("reliability-curve", "Reliability over time", "The answer",
            lambda: charts.reliability_curve(scalar_rows, units=units),
            no_runs or scope_reason)
        add("availability-ladder", "Availability ladder", "The answer",
            lambda: _with_run_id(charts.availability_ladder(_ladder(scalar_rows), a_target), i),
            no_runs or scope_reason)
        add("convergence", "Has the run settled?", "The answer",
            lambda: charts.convergence(scoped_per_run, measure,
                                       target=scoped_target, label=scoped_label),
            "" if len(scoped_per_run) >= 2 else "Needs at least 2 runs.")

        has_hier = bool(attribution and attribution.get("hierarchies"))
        model_hier = self._inputs.get("model_hierarchies")
        model_phases = self._inputs.get("model_phases")
        drivers_state = i.get("drivers") or "ready"
        if has_hier:
            no_hier = ""
        elif not model_hier:
            no_hier = "This model has no hierarchy roll-up."
        elif not attribution:
            no_hier = ("The run kept no event log: turn on Detailed event log "
                       "and run again." if drivers_state == "unavailable" else
                       "Work out the downtime drivers first (the hierarchy "
                       "roll-up comes from the same replay).")
        else:
            no_hier = ("This run has no hierarchy roll-up: rerun it with "
                       "attribution and a hierarchy roll-up.")
        if not attribution:
            phase_missing = ("The run kept no event log: turn on Detailed "
                             "event log and run again."
                             if drivers_state == "unavailable" else
                             "Work out the downtime drivers first.")
        elif (attribution or {}).get("phases"):
            phase_missing = ""
        elif model_phases:
            phase_missing = ("This run has no phase breakdown: rerun it with "
                             "phases and attribution on.")
        else:
            phase_missing = "The model has no mission phases."
        outages = (attribution or {}).get("outages") or {}
        has_hier_timeline = any(run.get("hier") for run in outages.get("runs") or [])
        no_timeline = ("" if has_hier_timeline else
                       "This run kept no per-hierarchy outage timeline: run "
                       "again with downtime attribution on.")
        chosen = self._compare_refs()
        chosen_rows = []
        if chosen:
            try:
                chosen_rows = hier.resolve_many(attribution, chosen)
            except ValueError:
                chosen_rows = []
        overlap = hier.overlaps(chosen_rows)
        no_overlap = ("" if not overlap else
                      "These hierarchies overlap (a parent includes its "
                      "child): choose different branches, or one level.")
        has_comparable = any(float((item.get("dtci") or {}).get("mean") or 0.0) > 0
                             for item in ((attribution or {}).get("hierarchies") or []))
        no_compare = ("" if has_comparable else
                      "No hierarchy has downtime to compare in this run.")
        add("hierarchy-scorecard", "Hierarchy scorecard", "By hierarchy",
            lambda: charts.hierarchy_scorecard(
                attribution or {}, top=self._top("hierarchy-scorecard"),
                depth=self._ranking_depth(),
                baseline=(self._baseline_rows
                          if self._phase_scope == phase_scopes.ALL else None)),
            scope_reason or no_hier)
        add("hierarchy-pareto", "Hierarchy Pareto", "By hierarchy",
            lambda: charts.hierarchy_pareto(attribution or {}, self._scope,
                                            top=self._top("hierarchy-pareto"),
                                            depth=self._inside_depth()), no_hier)
        add("hierarchy-map", "Where the downtime sits", "By hierarchy",
            self._hierarchy_map_spec, no_hier)
        add("hierarchy-overlay", "When did each hierarchy's downtime build up?", "By hierarchy",
            lambda: self._note_picks(charts.hierarchy_overlay(
                attribution or {}, self._compare_refs("hierarchy-overlay"),
                top=self._top("hierarchy-overlay"),
                depth=self._ranking_depth()), "hierarchy-overlay"),
            no_hier or no_timeline or no_overlap or no_compare)
        add("hierarchy-small-multiples", "Is the hierarchy ranking stable?", "By hierarchy",
            lambda: self._note_picks(charts.hierarchy_small_multiples(
                attribution or {}, self._compare_refs("hierarchy-small-multiples"),
                top=self._top("hierarchy-small-multiples"),
                depth=self._ranking_depth()), "hierarchy-small-multiples"),
            no_hier or no_overlap or no_compare)
        add("hierarchy-hops", "Which hierarchy is worse, run by run?", "By hierarchy",
            lambda: self._note_picks(charts.hierarchy_hops(
                attribution or {}, self._compare_refs("hierarchy-hops"),
                top=self._top("hierarchy-hops"),
                depth=self._ranking_depth()), "hierarchy-hops"),
            no_hier or no_overlap or no_compare)
        add("hierarchy-delta", "Hierarchy change against baseline", "By hierarchy",
            lambda: charts.hierarchy_delta(
                attribution or {}, self._baseline_rows,
                top=self._top("hierarchy-delta"), depth=self._ranking_depth(),
                baseline_label=self._baseline_label),
            scope_reason or no_hier or ("" if self._baseline_rows else
                                        "Set a baseline run first, then run again."))
        add("hierarchy-heatmap", "Hierarchy by cause", "By hierarchy",
            lambda: charts.hierarchy_heatmap(attribution or {}, self._scope,
                                             depth=self._inside_depth()), no_hier)
        if not (attribution or {}).get("phases"):
            no_phase = "The model has no mission phases."
        elif (any(float((item.get("dtci") or {}).get("mean") or 0.0) > 0
                  for item in (attribution or {}).get("hierarchies") or [])
              and all(not item.get("phase_shares")
                      for item in (attribution or {}).get("hierarchies") or [])):
            no_phase = ("This run has no per-hierarchy phase breakdown: rerun "
                        "it with phases and attribution on.")
        else:
            no_phase = ""
        add("hierarchy-phase-heatmap", "Hierarchy by phase", "By hierarchy",
            lambda: charts.hierarchy_phase_heatmap(
                attribution or {}, self._scope, depth=self._ranking_depth()),
            no_hier or no_phase)
        add("hierarchy-anatomy", "Outage paths across hierarchies", "By hierarchy",
            lambda: charts.hierarchy_anatomy(attribution or {}, self._scope), no_hier)
        add("hierarchy-ribbon", "When was each hierarchy down?", "By hierarchy",
            lambda: charts.hierarchy_ribbon(
                attribution or {}, max(1, self.run_box.value()),
                depth=self._ranking_depth(), hierarchy=self._scope),
            no_hier or no_timeline)


        ao, cap = self._ao_runs, self._cap_runs
        has_interval = any(v is not None for r in ao for v in r.get("interval", []))
        # recorded, but the run ended before one interval did: "tick the
        # Availability plot" was said with the plot ticked
        short_run = ("The run is shorter than one recording interval, so no "
                     "interval was completed. Lower the availability plot's "
                     "interval under Run panel ▸ Recording, then run again.")
        for key, title, missing in (
                ("availability-through-run", "Availability through a run",
                 scope_reason or ("" if ao else _RECORD_AO)),
                ("interval-availability", "Availability interval by interval",
                 scope_reason or ("" if has_interval else short_run if ao else _RECORD_AO)),
                ("availability-band", "Availability across all runs",
                 scope_reason or ("" if len(ao) >= 2 else (
                     "Needs the availability plot of at least 2 runs." if ao
                     else _RECORD_AO))),
                ("capacity-through-run", "Capacity through a run",
                 scope_reason or ("" if cap else _RECORD_CAP)),
                ("capacity-band", "Capacity across all runs",
                 scope_reason or ("" if len(cap) >= 2 else (
                     "Needs the capacity plot of at least 2 runs." if cap
                     else _RECORD_CAP)))):
            add(key, title, "Over time", None, missing,
                needs=(("capacity_plot",) if key.startswith("capacity") and not cap
                       else ("availability_plot",) if not key.startswith("capacity")
                       and not ao else ()))

        if attribution:
            def drivers_missing(_need: str = "") -> str:
                return ""
            action = ""
        else:
            state = i.get("drivers") or "ready"
            action = "Work out the downtime drivers" if state == "pending" else ""
            if self._partial is not None and self._option_on("attribution"):
                # The event log is on; the drivers are simply still being
                # worked out for the runs finished so far.
                reason = self._pending_text(("attribution",))
                action = ""
            else:
                reason = ("Work out which elements caused each outage first (it "
                          "replays this run's event log)." if state == "pending" else
                          "These charts replay the event log. "
                          + run_needs.gui_hint("attribution"))

            def drivers_missing(_need: str = "") -> str:
                return reason
        has_failure_counts = any(
            isinstance(row.get("num_component_failures"), (int, float))
            for row in scalar_rows)
        add("component-failures", "Which components fail most often?",
            "Why it goes down",
            lambda: charts.component_failure_pareto(
                per_run, top=self._top("component-failures")),
            no_runs or scope_reason or (
                "" if has_failure_counts else
                "This result has no per-component failure counts."))
        a = source
        operational = None if row is not None else _operational(scalar_rows)
        if operational is None and row is None and self._scope_facts:
            operational = self._scope_facts.get("availability")
        for key, title, build, extra in (
                ("downtime-pareto", "Who causes the downtime",
                 lambda: charts.downtime_pareto(
                     a, top=self._top("downtime-pareto")), ""),
                ("downtime-waterfall", "Where availability is lost",
                 lambda row=row: charts.downtime_waterfall(
                     a, None if row is not None else operational,
                     scoped_target,
                     ladder=None if row is not None else _ladder(scalar_rows)), ""),
                ("downtime-treemap", "Downtime treemap",
                 lambda row=row: charts.downtime_treemap(
                     a, depth=self._depth_value(), scope_row=row), ""),
                ("phase-downtime", "Downtime by phase",
                 lambda: charts.phase_downtime(a),
                 scope_reason or phase_missing),
                ("phase-cause-heatmap", "Phase by cause",
                 lambda: charts.phase_cause_heatmap(a),
                 scope_reason or phase_missing
                 or ("" if any(row.get("causes") for row in
                              (attribution or {}).get("phases") or [])
                     else "Rerun with phases and attribution on to split each "
                          "phase's downtime by cause.")),
                ("outage-anatomy", "What an outage looks like",
                 lambda: charts.outage_anatomy(a), ""),
                ("ensemble-ribbon", "Run-to-run state ribbon",
                 lambda: charts.ensemble_ribbon(a, per_run=per_run),
                 scope_reason or ("" if not attribution or a.get("outages")
                                 else "No outage timeline was kept for this run.")),
                ("outage-histogram", "How long is an outage?",
                 lambda: charts.outage_histogram(a), scope_reason),
                ("frequency-duration", "Frequent or long outages?",
                 lambda: charts.frequency_duration(
                     a, top=self._top("frequency-duration")), "")):
            add(key, title, "Why it goes down", build, drivers_missing() or extra,
                action if not attribution else "",
                needs=() if attribution or action else ("attribution",))

        no_capacity = ("" if a.get("capacity") else
                       drivers_missing() or "Lost capacity needs the capacity "
                       "analysis. " + run_needs.gui_hint("capacity"))
        # the analysis ran but nothing was lost: the Sankey has no flow to draw
        _lost = ((a.get("capacity") or {}).get("lost_energy") or {}).get("mean")
        no_lost = (charts._no_capacity(a)
                   if a.get("capacity") and _lost is not None
                   and float(_lost) <= 0 else "")
        capacity_needs: tuple[str, ...] = (
            () if a.get("capacity") or action else
            ("capacity",) if attribution else ("attribution", "capacity"))
        for key, title, build in (
                ("lost-capacity-pareto", "Who loses the capacity",
                 lambda: charts.lost_capacity_pareto(
                     a, top=self._top("lost-capacity-pareto"))),
                ("capacity-vs-downtime", "Downtime against lost capacity",
                 lambda: charts.capacity_vs_downtime(
                     a, top=self._top("capacity-vs-downtime"))),
                ("capacity-waterfall", "Lost capacity by cause",
                 lambda: charts.capacity_waterfall(
                     a, self._judged_capacity_target() if row is None else None)),
                ("lost-capacity-treemap", "Lost capacity treemap",
                 lambda row=row: charts.lost_capacity_treemap(
                     a, depth=self._depth_value(), scope_row=row))):
            # the treemap's rows filter to a scope (hier.scoped); the
            # others are whole-system curves and totals
            add(key, title, "Lost capacity", build,
                (scope_reason if key != "lost-capacity-treemap" else "")
                or no_capacity,
                action if not attribution else "", needs=capacity_needs)
        if has_hier:
            add("capacity-sankey", "Lost capacity by hierarchy and cause",
                "Lost capacity", self._capacity_sankey_spec,
                no_capacity or no_lost or no_overlap)

        ends = [float(row["ending_sim_time"]) for row in scalar_rows
                if isinstance(row.get("ending_sim_time"), (int, float))]
        length = max(ends) if ends else None
        if periods and (periods.get("by_index")
                        or periods.get("periods_per_run")):
            no_years = ""
        elif drivers_missing():
            no_years = drivers_missing()
        elif year is None:
            no_years = ("The year charts need a model that counts time; this "
                        f"model counts {i.get('units')}.")
        elif length is not None and length >= year * (1 - 1e-9):
            no_years = ("No outage was recorded, so every year was fully "
                        "available: there is nothing to draw year by year.")
        else:
            # "this run is 480 hours" was said of a 480-minute run
            unit = str(i.get("units") or "hours")
            no_years = (f"Needs a run at least one whole year long ({year:,.6g} {unit})"
                        + (f"; this run is {length:,.6g} {unit}." if length else "."))
        years_needs: tuple[str, ...] = (
            ("attribution",) if not attribution and not action else ())
        p = periods or {}
        no_years = scope_reason or no_years
        add("annual-fan", "Availability year by year", "Year by year",
            lambda: charts.annual_fan(p, a_target), no_years, action if not attribution else "",
            needs=years_needs)
        add("annual-dots", "How often is a year below target?", "Year by year",
            lambda: charts.annual_dots(p, a_target), no_years, action if not attribution else "",
            needs=years_needs)
        add("annual-capacity-fan", "Capacity delivered year by year", "Year by year",
            lambda: charts.annual_capacity_fan(p, self._capacity_target),
            no_years or ("" if (p.get("capacity") or {}).get("by_index")
                         else (i18n.tr("The year-by-year capacity view fills "
                                       "in as the batch finishes.")
                               if self._partial is not None
                               and self._option_on("capacity") else
                               "Needs the capacity analysis as well. "
                               + run_needs.gui_hint("capacity"))),
            action if not attribution else "",
            needs=years_needs or (() if (p.get("capacity") or {}).get("by_index")
                                  or not periods else ("capacity",)))

        has_cost = any(getattr(rd, "cost", None) is not None
                       for rd in (report_data.compact_rows()
                                  if hasattr(report_data, "compact_rows")
                                  else report_data))
        no_cost = "" if has_cost else ("Needs the cost analysis. "
                                       + run_needs.gui_hint("cost"))
        cost_needs = () if has_cost else ("cost",)
        scope_row = row

        def cost_rows() -> list[dict[str, Any]]:
            """The per-element cost rows, read when a cost chart is opened.

            A live batch spools each run's per-element detail: reading it
            while the chart list is built made every result set wait a
            couple of seconds for charts the reader may never open."""
            rows = charts.element_costs(report_data)
            if row is not None:
                rows = hier.cost_rows(rows, row, source.get("elements") or [])
            return rows

        scoped_importance = (hier.importance_rows(importance, row,
                                                  source.get("elements") or [])
                             if row is not None else importance)
        add("cost-pareto", "Where the money goes", "Cost",
            lambda: charts.cost_pareto(cost_rows(), top=self._top("cost-pareto")),
            no_cost,
            needs=cost_needs)
        add("cost-treemap", "Cost treemap", "Cost",
            lambda: charts.cost_treemap(
                cost_rows(), depth=self._depth_value(), attribution=source,
                scope_row=scope_row), no_cost,
            needs=cost_needs)
        no_cost_runs = ("" if self._cost_runs else
                        "Needs the interim cost report. "
                        + run_needs.gui_hint("cost_plot"))
        # Cost by category needs only the cost analysis: without the
        # interim record it reads the end-of-run totals (#651)
        add("cost-categories", "Cost by category", "Cost",
            lambda: charts.cost_categories(
                self._cost_runs,
                totals=cost_series.report_category_totals(report_data)),
            "" if self._cost_runs else no_cost,
            needs=() if self._cost_runs else cost_needs)
        for key, title, build in (
                ("cost-cumulative", "Cumulative operating cost over time",
                 lambda: charts.cost_cumulative(self._cost_runs)),
                ("cost-annual", "Operating cost per year",
                 lambda: charts.cost_annual(self._cost_runs, year=year or 1.0)),
                ("cost-yearly", "Yearly costs by category",
                 lambda: charts.cost_yearly(
                     self._cost_runs, year or 1.0, i.get("stats_start") or 0.0,
                     self._fixed_costs))):
            add(key, title, "Cost", build,
                no_cost_runs or ("" if year is not None or key == "cost-cumulative" else
                                 "The cost per year needs a model that counts "
                                 f"time; this model counts {i.get('units')}."),
                needs=(() if self._cost_runs else
                       ("cost_plot",) if has_cost else ("cost", "cost_plot")))
        # the quadrant plots RAW against RRW: only mode "both" has the two
        quadrant = bool(scoped_importance) and (scoped_importance or {}).get("mode") in (None, "both")
        no_quadrant = "" if quadrant else (
            ("The quadrant needs RAW and RRW, so importance mode Both. "
             if scoped_importance else "Needs importance measures (mode Both). ")
            + run_needs.gui_hint("importance"))
        add("importance-quadrant", "Importance quadrant", "What matters most",
            lambda: charts.importance_quadrant(scoped_importance or {}), no_quadrant,
            needs=() if quadrant else ("importance",))
        if not attribution and (model_hier or model_phases):
            for entry in entries:
                if (entry.group == "By hierarchy" or entry.key.startswith("phase-")
                        or entry.key == "hierarchy-phase-heatmap"):
                    if drivers_state == "pending":
                        entry.action = "Work out the downtime drivers"
                        entry.needs = ()
                    elif drivers_state == "unavailable":
                        entry.action = run_needs.button_text("attribution")
                        entry.needs = ("attribution",)
        if not has_hier and not model_hier:
            # No hierarchy roll-up: the question does not exist, so do not
            # leave a greyed group of controls and rows behind.
            entries = [entry for entry in entries if entry.group != "By hierarchy"]
        if (has_hier or model_hier) and not hier.is_tag(row):
            # The nested hierarchy treemap already contains the elements;
            # a flat treemap beside it is the same question twice.  A tag
            # has no nested map, so its own treemap stays (#351).
            entries = [entry for entry in entries
                       if entry.key != "downtime-treemap"]
        if not (attribution or {}).get("phases") and not model_phases:
            entries = [entry for entry in entries
                       if not entry.key.startswith("phase-")
                       and entry.key != "hierarchy-phase-heatmap"]
        entries = self._limit_for_tags(entries, row, chosen_rows)
        if row is not None:
            # Scoped, the hierarchy Pareto already ranks the children and
            # elements inside the scope with a stated denominator, and the
            # system outage anatomy already shows the paths inside the scope.
            entries = [entry for entry in entries
                       if entry.key not in ("downtime-pareto",
                                            "hierarchy-anatomy")]
        if self._partial is not None:
            entries = [self._pending_entry(entry) for entry in entries]
        if self._phase_scope != phase_scopes.ALL:
            entries = [self._in_phase_scope(entry) for entry in entries]
        return entries

    def _option_on(self, key: str) -> bool:
        """Whether this batch is producing a run_needs option.

        Unknown options are off: a chart must not claim an option is on
        without the run saying so.
        """
        return bool(self._run_options.get(key))

    def _pending_entry(self, entry: _Entry) -> _Entry:
        """A chart waiting for data from the running batch, not an option.

        While a batch runs its options are locked, and its analyses hand
        their data over as the runs finish (importance after the batch).
        Offering "Turn on … and run" here was wrong even when the option
        WAS on -- the state is "not here yet", not "not enabled".
        """
        if not entry.missing or not entry.needs:
            return entry
        if all(self._option_on(key) for key in entry.needs):
            missing = self._pending_text(entry.needs)
        else:
            missing = entry.missing
        pending = _Entry(entry.key, entry.title, entry.group, entry.build,
                         missing, "", ())
        return pending

    @staticmethod
    def _pending_text(needs: tuple[str, ...]) -> str:
        """What a chart says while its (already enabled) option reports."""
        if "importance" in needs:
            return i18n.tr(
                "Importance measures are calculated after the batch "
                "finishes; this chart appears then.")
        if len(needs) == 1:
            one = {
                "attribution": i18n.tr(
                    "The downtime drivers are worked out as each run "
                    "finishes; this chart fills in during the batch."),
                "availability_plot": i18n.tr(
                    "The availability plot is recorded as each run "
                    "finishes; this chart fills in during the batch."),
                "capacity_plot": i18n.tr(
                    "The capacity plot is recorded as each run finishes; "
                    "this chart fills in during the batch."),
                "cost_plot": i18n.tr(
                    "The interim cost report is recorded as each run "
                    "finishes; this chart fills in during the batch."),
                "capacity": i18n.tr(
                    "The capacity analysis runs with the batch; this chart "
                    "fills in as runs finish."),
                "cost": i18n.tr(
                    "The cost analysis runs with the batch; this chart "
                    "fills in as runs finish."),
            }.get(needs[0])
            if one is not None:
                return one
        return i18n.tr("This chart fills in as the batch finishes.")

    #: The charts a tag scope can draw. A tag is a set of elements that may
    #: overlap other tags and cut across hierarchies, so a part-of-a-whole
    #: chart (sunburst, treemap, stacked overlay, unassigned remainder) or a
    #: tree view would draw something false; contribution charts are fine.
    TAG_SCOPE_CHARTS = frozenset({
        "trial-outcome", "ecdf", "convergence", "hierarchy-pareto",
        "hierarchy-small-multiples", "hierarchy-hops", "hierarchy-heatmap",
        "component-failures", "cost-pareto", "importance-quadrant",
        # one tag's own elements make a true whole, so their treemaps hold
        # (it is the tags' overlap that rules out a treemap OF tags) #351
        "downtime-treemap", "lost-capacity-treemap", "cost-treemap"})
    #: Charts that need the per-run list a tag-within row does not keep.
    TAG_PER_RUN_CHARTS = frozenset({
        "trial-outcome", "ecdf", "convergence",
        "hierarchy-small-multiples", "hierarchy-hops"})
    #: Comparison charts that accept tags among the compared rows.
    TAG_COMPARE_CHARTS = frozenset({
        "hierarchy-small-multiples", "hierarchy-hops"})

    def _limit_for_tags(self, entries: list[_Entry],
                        row: dict[str, Any] | None,
                        chosen_rows: list[dict[str, Any]]) -> list[_Entry]:
        """Mark the charts a tag scope or a tag comparison cannot draw."""
        tag_scope = hier.is_tag(row)
        tag_compare = any(hier.is_tag(item) for item in chosen_rows)
        if not (tag_scope or tag_compare):
            return entries
        for entry in entries:
            if entry.missing:
                continue
            if (tag_scope and (row or {}).get("within")
                    and entry.key in self.TAG_PER_RUN_CHARTS):
                entry.missing = ("Run-by-run shares are kept for a whole "
                                 "tag, not for a tag inside a hierarchy: "
                                 "choose the tag itself.")
            elif tag_scope and entry.key not in self.TAG_SCOPE_CHARTS:
                entry.missing = ("Tags overlap and cut across hierarchies, "
                                 "so this chart cannot show one. Use a "
                                 "ranking, the run-to-run charts or "
                                 "Compare.")
            elif tag_compare and entry.key == "hierarchy-overlay":
                entry.missing = ("The outage timeline is kept per "
                                 "hierarchy, not per tag: use small "
                                 "multiples or run-by-run for tags.")
        return entries

    # -- showing a chart ------------------------------------------------

    def _safe(self, entry: _Entry) -> charts.ChartSpec | None:
        from raptor.api.insight.axes import currency
        try:
            if entry.build is None:
                return None
            # captions are written as the chart is built: build in the
            # model's currency, and record it so the drawing and saves match
            with currency(self._inputs.get("currency")):
                spec = entry.build()
                return charts.with_currency_stamp(spec) if spec is not None else None
        except ValueError as exc:
            # a builder's "cannot draw this, here is why": not a bug
            logging.getLogger(__name__).debug("no %s: %s", entry.key, exc)
            self._build_errors[entry.key] = str(exc)
            return None
        except Exception as exc:  # noqa: BLE001 - one bad chart must not break the tab
            logging.getLogger(__name__).exception("could not build %s", entry.key)
            self._build_errors[entry.key] = str(exc)
            return None

    def _build_time_spec(self, key: str, run: int) -> charts.ChartSpec:
        """Build one recorded-plot chart without touching GUI caches."""
        i = self._inputs
        per_run = i.get("per_run") or []
        ends = (per_run.ending_times() if hasattr(per_run, "ending_times")
                else [row.get("ending_sim_time") for row in per_run])
        return timecharts.time_chart(
            key, ao_runs=self._ao_runs, cap_runs=self._cap_runs,
            run=max(1, run), units=i.get("units") or "",
            target=i.get("target"), y_floor=self._y_floor or None,
            capacity_target=self._capacity_target,
            generated=i.get("generated"),
            ends=ends if any(e is not None for e in ends) else None,
            stats_start=i.get("stats_start"))

    def _time_spec(self, key: str, *, quiet: bool = False,
                   run: int | None = None) -> charts.ChartSpec | None:
        """A recorded-plot chart; `quiet` returns None on failure instead of
        switching the page to the explanation (the overview's pictures)."""
        if run is None:
            run = self.run_box.value() if key in timecharts.PER_RUN_CHARTS else 0
        cache_key = (key, run, self._y_floor)
        if cache_key not in self._time_cache:
            try:
                self._time_cache[cache_key] = self._build_time_spec(key, run)
                while len(self._time_cache) > 200:
                    self._time_cache.pop(next(iter(self._time_cache)))
            except ValueError as exc:
                if not quiet:
                    self._show_missing(self._entries[key].title, str(exc), "")
                return None
        return self._time_cache[cache_key]

    def _on_current(self, current: QTreeWidgetItem | None, _previous) -> None:
        if current is not None and current.data(0, _KEY):
            if str(current.data(0, _KEY)) != self._wanted:
                self.stop_hops(reset=True, redraw=False)
            self._wanted = str(current.data(0, _KEY))
        if self._combo_rows:
            self.nav_combo.blockSignals(True)
            self.nav_combo.setCurrentIndex(self._combo_row_of(current))
            self.nav_combo.blockSignals(False)
        self._show_current()

    # -- background chart building and its boundary -----------------------

    def _invalidate_chart_cache(self) -> None:
        """Any input change: raw specs and in-flight builds are obsolete."""
        self._cache_epoch += 1
        self._chart_cache.clear()
        self._shown_specs = {}
        self._chart_cache_cost = 0
        self._build_errors.clear()
        self._chart_token += 1
        self._building = None
        self._set_busy(None)

    def _chart_cache_key(self, entry: _Entry) -> tuple:
        """Everything that changes the *raw* spec for `entry`.

        Fold and partial-result marks are applied after the cache, so they
        are not part of this key; the control values a builder reads are.
        """
        per_run = entry.key in timecharts.PER_RUN_CHARTS \
            or entry.key == "hierarchy-ribbon"
        return (
            self._cache_epoch, entry.key,
            self.run_box.value() if per_run else 0,
            int(self._depth or 0), self._scope, self._phase_scope,
            self.target,
            self._capacity_target, self._y_floor,
            self._inputs.get("measure"), self._inputs.get("run_id"),
            tuple(sorted(self._show.items())), tuple(self._selected),
            self.layout_box.currentData() if entry.key == "hierarchy-map"
            else None,
            bool(self.sankey_box.currentData())
            if entry.key == "capacity-sankey" else None,
            self.sankey_delivered.isChecked()
            if entry.key == "capacity-sankey" else None,
            self._hops_frame if entry.key == "hierarchy-hops" else None,
            id(self._baseline_rows),
        )

    @classmethod
    def _spec_points(cls, spec: charts.ChartSpec) -> int:
        """Rough retained-point count for the cache budget.

        Recurses into small-multiples facets: a 200-panel chart has an
        empty top-level series, so counting only the headline spec let the
        cache hold thousands of panels.
        """
        cost = 64
        for row in spec.series or ():
            cost += 16
            if isinstance(row, dict):
                for key in ("red", "yellow", "hi", "lo", "values", "runs",
                            "dots", "items", "marks", "children"):
                    value = row.get(key)
                    if isinstance(value, (list, tuple)):
                        cost += len(value)
        for facet in getattr(spec, "facets", None) or ():
            cost += cls._spec_points(facet)
        return cost

    def _cache_get(self, key: tuple) -> charts.ChartSpec | None:
        hit = self._chart_cache.pop(key, None)
        if hit is None:
            return None
        self._chart_cache[key] = hit
        return hit[0]

    def _cache_put(self, key: tuple, spec: charts.ChartSpec) -> None:
        cost = self._spec_points(spec)
        old = self._chart_cache.pop(key, None)
        if old is not None:
            self._chart_cache_cost -= old[1]
        self._chart_cache[key] = (spec, cost)
        self._chart_cache_cost += cost
        while (self._chart_cache_cost > _CHART_CACHE_POINTS
               and len(self._chart_cache) > 1):
            _key, (_spec, evicted) = self._chart_cache.popitem(last=False)
            self._chart_cache_cost -= evicted

    def _set_busy(self, title: str | None) -> None:
        """Dim the previous chart and say which one is being regenerated."""
        if title:
            self._busy_title = title
            # The chart's own title sits under the plot; repeating it here
            # made the busy line long and noisy.
            self.busy_label.setText(i18n.tr("Updating") + "…")
            self.busy_label.show()
            self._chart_dim.setOpacity(0.6)
            # Do not leave the card grid or the missing panel up while a
            # chart is being built: show the (dimmed) chart pane.
            self.stack.setCurrentWidget(self.chart_scroll)
            self.export_button.setEnabled(False)
        else:
            self._busy_title = ""
            self.busy_label.hide()
            self._chart_dim.setOpacity(1.0)
            # The same rule as `_sync_controls`: a group overview or no
            # selection has nothing to export.
            self.export_button.setEnabled(bool(self.selected_key()))

    def _present_spec(self, entry: _Entry, spec: charts.ChartSpec) -> None:
        """Apply the post-build UI controls and draw one raw spec."""
        self._set_busy(None)
        self.fold_box.setVisible(charts.foldable(spec))
        ranked = ranking.is_ranked(spec)
        self.items_button.setVisible(ranked)
        self.all_items_action.setEnabled(ranked)
        self._show_spec(entry.key, self._finished(entry, spec))

    def _finished(self, entry: _Entry, spec: charts.ChartSpec) -> charts.ChartSpec:
        """The built chart as shown: folded, scoped, framed, marked and
        translated. The same chart and view as last time give back the very
        spec shown then, which the chart widget recognises and shows without
        painting it again."""
        view = (entry.key, repr(self.fold_box.currentData()), self._hops_frame,
                repr(self._scope_meta()) if self._scope_row() is not None else "",
                bool(self._inputs.get("tags_changed")), repr(self._scope),
                tuple(self._selected), self._capacity_axis_mode,
                self._capacity_axis_value, self._capacity_axis_range,
                self.partial_text(), i18n.current_locale())
        held = self._shown_specs.get(entry.key)
        if held is not None and held[0] is spec and held[1] == view:
            return held[2]
        base = spec
        # The cached raw spec is shared by later visits; annotate/fold a
        # copy so a caption note cannot leak back into the cache.
        spec = copy.copy(spec)
        folding = charts.parse_fold(self.fold_box.currentData())
        if folding:
            spec = charts.fold_small(spec, **folding)
        tag_note = ""
        if self._inputs.get("tags_changed") and (
                hier.is_tag(self._scope_row())
                or any(int(ref) < 0 for ref in self._selected)):
            tag_note = ("Tag results are fixed when the model runs; the "
                        "tags changed since this run, so run again to "
                        "update them.")
        if self._scope_row() is not None:
            spec = hier.annotate(spec, self._scope_meta())
        if tag_note and tag_note not in (spec.caption or ""):
            spec.caption = f"{spec.caption} {tag_note}".strip()
        if entry.key in ("capacity-through-run", "capacity-band"):
            spec = self._apply_capacity_axis(spec)
        if entry.key == "hierarchy-hops" and self._hops_frame is not None:
            spec = charts.hops_frame(spec, self._hops_frame)
        shown = self._marked(chart_i18n.translate_spec(spec))
        self._shown_specs[entry.key] = (base, view, shown)
        return shown

    def _show_spec(self, key: str, spec: charts.ChartSpec) -> None:
        """Put a finished chart (marked and translated) on screen."""
        self.chart.setMinimumHeight(self._chart_height(spec))
        # The same chart again (more runs landed, the run picker moved):
        # keep the reader's zoomed window rather than snapping back.
        same = key == self._shown_key
        self._shown_key = key
        if spec is not self.chart.spec():
            self._clock.finish()
        self.chart.set_spec(spec, keep_view=same)
        self._sync_animate()
        # The caption is already printed under the chart. Repeating it as the
        # widget tooltip made it fight the per-mark tooltips (the bubble map's
        # "Low right..." advice appeared over points whose own tooltip names
        # their numbers), so the chart has no whole-widget tooltip.
        self.chart.setToolTip("")
        self.stack.setCurrentWidget(self.chart_scroll)

    def _build_chart_spec(self, entry: _Entry, run: int, layout: str | None,
                          sankey_by: bool | None,
                          sankey_shown: bool | None) -> charts.ChartSpec | None:
        """The pure build call the worker runs (no Qt widget reads)."""
        def stamped(spec: charts.ChartSpec | None) -> charts.ChartSpec | None:
            # Every path, not just `_safe`, records the model's currency so
            # an exported or later-rendered chart keeps matching captions.
            return (charts.with_currency_stamp(spec)
                    if spec is not None else None)

        if entry.key == "hierarchy-map":
            return stamped(self._with_phases(
                entry.key, self._hierarchy_map_spec(layout)))
        if entry.key == "capacity-sankey":
            return stamped(self._with_phases(
                entry.key, self._capacity_sankey_spec(
                    by_hierarchy=sankey_by, shown=sankey_shown)))
        if entry.key == "hierarchy-hops":
            # The frame is applied cheaply on presentation; rebuilding the
            # whole base spec every 500 ms starved the animation.
            return stamped(self._safe(entry))
        if entry.key == "hierarchy-ribbon":
            try:
                return stamped(charts.hierarchy_ribbon(
                    self._inputs.get("attribution") or {}, max(1, run),
                    depth=self._ranking_depth(), hierarchy=self._scope))
            except ValueError:
                return None
        if entry.key in timecharts.TIME_CHARTS:
            return stamped(self._build_time_spec(entry.key, run))
        return stamped(self._safe(entry))

    def _on_chart_built(self, key: str, token: int,
                        spec: charts.ChartSpec | None, error: str) -> None:
        if token != self._chart_token:
            return                      # the user moved on: drop stale work
        self._building = None
        entry = self._entries.get(key)
        if entry is None:
            self._set_busy(None)
            return
        if spec is None:
            self._set_busy(None)
            self._show_missing(
                i18n.tr(entry.title),
                error or self._build_errors.get(key,
                                                "This chart cannot be drawn "
                                                "from this result."), "")
            return
        self._cache_put(self._chart_cache_key(entry), spec)
        if entry.key not in timecharts.TIME_CHARTS:
            self._specs[entry.title] = spec
        self._present_spec(entry, spec)

    def _show_current(self) -> None:
        key = self.selected_key()
        self._chart_token += 1
        token = self._chart_token
        self._building = None
        entry = self._entries.get(key or "")
        self._sync_controls(entry)
        self._sync_note()
        group = self.selected_group()
        if group is not None:
            self._set_busy(None)
            self._show_overview(group)
            return
        if entry is None:
            self._set_busy(None)
            self.chart.set_spec(None)
            self.stack.setCurrentWidget(self.chart_scroll)
            return
        if entry.missing:
            self._set_busy(None)
            self._show_missing(i18n.tr(entry.title), entry.missing, entry.action)
            return
        cache_key = self._chart_cache_key(entry)
        cached = self._cache_get(cache_key)
        if cached is not None:
            self._present_spec(entry, cached)
            return

        run = self.run_box.value() if (
            entry.key in timecharts.PER_RUN_CHARTS
            or entry.key == "hierarchy-ribbon") else 0
        layout = self.layout_box.currentData() \
            if entry.key == "hierarchy-map" else None
        if entry.key == "capacity-sankey":
            self._sync_sankey_auto()
        sankey_by = bool(self.sankey_box.currentData()) \
            if entry.key == "capacity-sankey" else None
        sankey_shown = self.sankey_delivered.isChecked() \
            if entry.key == "capacity-sankey" else None

        def build() -> charts.ChartSpec | None:
            return self._build_chart_spec(
                entry, run, layout, sankey_by, sankey_shown)

        if os.environ.get(_SYNC_CHARTS):
            # Report a failed build as `ChartJobs` does: a builder's
            # "cannot draw this" is shown on the page, not raised.
            from raptor.api.insight.axes import currency
            error = ""
            try:
                with currency(self._inputs.get("currency")):
                    spec = build()
            except Exception as exc:      # noqa: BLE001 - shown on the page
                spec, error = None, str(exc)
            self._on_chart_built(entry.key, token, spec,
                                 error or ("" if spec is not None
                                           else self._build_errors.get(
                                               entry.key, "")))
            return
        if self._showing(entry.key):
            # The same chart from more runs (a running batch, or its final
            # results): keep the picture on screen, at full strength, until
            # the new one is drawn. Dimming it for every refresh made the
            # chart seem to vanish each time runs landed (#662).
            self._set_busy(None)
        else:
            self._set_busy(entry.title)
        self._building = token
        self._jobs.request(entry.key, token, build,
                           self._inputs.get("currency"))

    def _showing(self, key: str) -> bool:
        """The chart pane shows chart `key` now."""
        return (key == self._shown_key and self.chart.spec() is not None
                and self.stack.currentWidget() is self.chart_scroll)

    def _marked(self, spec: charts.ChartSpec) -> charts.ChartSpec:
        """`spec` with the partial-results mark in its subtitle, if partial
        (a copy: the cached spec stays as built)."""
        text = self.partial_text()
        if not text or text in (spec.subtitle or ""):
            return spec
        spec = copy.copy(spec)
        spec.subtitle = f"{spec.subtitle} · {text}" if spec.subtitle else text
        return spec

    def _static_spec(self, entry: _Entry) -> charts.ChartSpec | None:
        """A chart that is not a chart over time, built on first need.

        The list rebuilds its catalogue every result set; building every
        chart here as well made a big batch's results wait on charts that
        were not on screen. A card's picture or the selected row builds
        its own chart and keeps it for the next visit."""
        spec = self._specs.get(entry.title)
        if (spec is None and not entry.missing
                and entry.key not in timecharts.TIME_CHARTS
                and entry.key not in self._build_errors):
            spec = self._safe(entry)
            if spec is not None:
                self._specs[entry.title] = spec
        return spec

    @staticmethod
    def _chart_height(spec: charts.ChartSpec) -> int:
        """The panel's least height: a bar ranking of 50 or 200 items is
        taller than the window and scrolls (Show: Top 50, All)."""
        if spec.kind in ("pareto", "capacity_pareto", "delta"):
            per_row = RANK_PAIR_PX if spec.kind == "capacity_pareto" else RANK_ROW_PX
            return max(CHART_MIN_HEIGHT, 150 + per_row * len(spec.series))
        return CHART_MIN_HEIGHT

    # -- group headings and the group overview ----------------------------

    def selected_group(self) -> str | None:
        """The English name of the group whose heading is current, if any."""
        item = self.nav.currentItem()
        if item is None or item.data(0, _KEY):
            return None
        if item is self._all_item:
            return ALL_CHARTS
        if not item.childCount():
            return None
        return self._group_name(item)

    def _heading(self, group: str) -> QTreeWidgetItem | None:
        if group == ALL_CHARTS:
            return self._all_item
        return next((h for h in self._groups() if self._group_name(h) == group),
                    None)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - Qt name
        """Two clicks on a heading are told apart before the list sees them:
        one on its arrow only folds (`_caret_hit`), and one on a heading
        that is not current shows its overview (`_on_nav_clicked`)."""
        if (obj is not self.nav.viewport()
                and obj in (getattr(self, "scope_button", None),
                            getattr(self, "compare_button", None))
                and event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)):
            self._open_picker("scope" if obj is self.scope_button else "compare")
            return True
        if obj is self.nav.viewport() and event.type() in (
                QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                QEvent.Type.MouseButtonDblClick):
            item = self.nav.itemAt(event.position().toPoint())
            if item is not None and self._caret_hit(
                    item, event.position().toPoint()):
                if event.type() == QEvent.Type.MouseButtonPress:
                    item.setExpanded(not item.isExpanded())
                return True
            if event.type() == QEvent.Type.MouseButtonPress:
                self._press_was_current = (item is not None
                                           and item is self.nav.currentItem())
        return super().eventFilter(obj, event)

    def _caret_hit(self, item: QTreeWidgetItem, pos: QPoint) -> bool:
        if not item.childCount() or item.data(0, _KEY):
            return False
        rect = self.nav.visualItemRect(item)
        return pos.x() < rect.left() + self.nav.iconSize().width() + 6

    def _on_nav_clicked(self, item: QTreeWidgetItem, _col: int = 0) -> None:
        """A heading: the first click shows its overview (and unfolds it); a
        click on the heading already shown folds or unfolds it."""
        if not item.childCount() or item.data(0, _KEY):
            return
        if self._press_was_current:
            item.setExpanded(not item.isExpanded())
        else:
            item.setExpanded(True)

    def _sync_caret(self, item: QTreeWidgetItem) -> None:
        """The arrow beside a heading: down when open, right when folded."""
        if item.data(0, _KEY) or not item.childCount():
            return
        size = max(10, self.nav.fontMetrics().height() - 4)
        ratio = self.nav.devicePixelRatioF()
        pixmap = QPixmap(int(size * ratio), int(size * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(active_colour()["muted"]))
        from PySide6.QtCore import QPointF
        m = size * 0.2
        if item.isExpanded():
            points = [QPointF(m, size * 0.32), QPointF(size - m, size * 0.32),
                      QPointF(size / 2, size * 0.72)]
        else:
            points = [QPointF(size * 0.32, m), QPointF(size * 0.72, size / 2),
                      QPointF(size * 0.32, size - m)]
        painter.drawPolygon(QPolygonF(points))
        painter.end()
        self.nav.setIconSize(pixmap.deviceIndependentSize().toSize())
        item.setIcon(0, QIcon(pixmap))

    def _open_chart(self, key: str) -> None:
        """A card was chosen: show that chart."""
        if self.select(key):
            self.nav.setFocus()

    def _cards(self, heading: QTreeWidgetItem) -> list[CardData]:
        """The cards for a heading's charts that the search leaves shown."""
        cards: list[CardData] = []
        for index in range(heading.childCount()):
            item = heading.child(index)
            entry = self._entries.get(str(item.data(0, _KEY) or ""))
            if item.isHidden() or entry is None:
                continue
            cards.append(CardData(
                entry.key, i18n.tr(entry.title),
                i18n.tr(chart_descriptions.describe(entry.key)),
                i18n.translate_source(entry.missing) if entry.missing else ""))
        return cards

    def _group_blurb(self, name: str) -> str:
        """A group's one-line description, with the perfect-availability
        easter egg after The answer's when every run came back at 100 %."""
        text = i18n.tr(chart_descriptions.GROUP_BLURBS.get(name, ""))
        if name == "The answer" and self._availability_is_perfect():
            text += "\n\n" + i18n.tr(
                "Perfection is not easy to achieve but you have done it!")
        return text

    def _availability_is_perfect(self) -> bool:
        """True when every completed system run reports exactly 100 %
        availability. Scoped (hierarchy/tag) and partial views do not
        qualify: their numbers are not the whole system's final answer."""
        if (self._scope is not None or self._partial is not None
                or self._phase_scope != phase_scopes.ALL):
            return False
        rows = self._inputs.get("per_run") or []
        values = [row.get("availability") for row in rows]
        if not values:
            return False
        try:
            return all(float(value) == 1.0 for value in values)
        except (TypeError, ValueError):
            return False

    def _show_overview(self, group: str) -> None:
        blurb = self._group_blurb(group)
        self.chart.set_spec(None)
        if group == ALL_CHARTS:
            sections = []
            for head in self._groups():
                cards = self._cards(head)
                if head.isHidden() or not cards:
                    continue
                name = self._group_name(head)
                sections.append(Section(
                    i18n.tr(name), self._group_blurb(name), cards))
            if not sections:
                blurb = i18n.tr("No chart matches the search.")
            self.overview.show_sections(group, i18n.tr(group), blurb, sections)
        else:
            heading = self._heading(group)
            self.overview.show_group(
                group, i18n.tr(group), blurb,
                self._cards(heading) if heading is not None else [])
        self.stack.setCurrentWidget(self.overview)

    # -- the overview's pictures ------------------------------------------

    def _thumb_look(self, width: int) -> tuple:
        """What a picture depends on besides its chart: its size, the theme,
        the UI scale and the language."""
        colour = active_colour()
        return (width, colour["surface"], colour["text"],
                round(self.font().pointSizeF(), 1),
                round(self.devicePixelRatioF(), 2), i18n.current_locale())

    def _thumb_spec(self, key: str, *, build: bool) -> charts.ChartSpec | None:
        entry = self._entries.get(key)
        if entry is None or entry.missing:
            return None
        if key in timecharts.TIME_CHARTS:
            if build:
                return self._time_spec(key, quiet=True)
            run = self.run_box.value() if key in timecharts.PER_RUN_CHARTS else 0
            return self._time_cache.get((key, run, self._y_floor))
        return self._static_spec(entry) if build else self._specs.get(entry.title)

    def _thumb_ready(self, key: str) -> bool:
        """Whether `key`'s picture can be drawn without building its chart;
        if not, start building it off the GUI thread."""
        if os.environ.get(_SYNC_CHARTS):
            return True
        if self._thumb_building is not None:
            return False
        entry = self._entries.get(key)
        if entry is None or entry.missing or key in self._build_errors \
                or self._thumb_spec(key, build=False) is not None:
            return True
        run = self.run_box.value() if key in timecharts.PER_RUN_CHARTS else 0
        if key in timecharts.TIME_CHARTS:
            def build() -> charts.ChartSpec | None:
                return self._build_time_spec(key, run)
        else:
            def build() -> charts.ChartSpec | None:
                return self._safe(entry)
        self._thumb_building = key
        self._thumb_jobs.request(key, self._cache_epoch, build,
                                 self._inputs.get("currency"))
        return False

    def _on_thumb_built(self, key: str, epoch: int,
                        spec: charts.ChartSpec | None, error: str) -> None:
        self._thumb_building = None
        entry = self._entries.get(key)
        # Built from data since replaced: drop it, and it is asked for again.
        if epoch == self._cache_epoch and entry is not None:
            if spec is None:
                self._build_errors.setdefault(key, error)
            elif key in timecharts.TIME_CHARTS:
                run = self.run_box.value() \
                    if key in timecharts.PER_RUN_CHARTS else 0
                self._time_cache[(key, run, self._y_floor)] = spec
            else:
                self._specs[entry.title] = spec
        self.overview.resume()

    @property
    def building(self) -> bool:
        """A chart is still being worked out off the GUI thread. A running
        batch's next refresh waits for it: replacing the data under a slow
        chart threw it away each time, so it never appeared."""
        return self._building is not None or self._thumb_building is not None

    def _thumb_cached(self, key: str, width: int) -> QPixmap | None:
        """The picture already drawn from the chart as it stands, if any."""
        held = self._thumbs.get(key)
        if held is None or held[1] != self._thumb_look(width):
            return None
        if held[0] is _PARTIAL_HELD and self._partial is not None \
                and time.monotonic() - held[3] < PARTIAL_THUMB_AGE:
            return held[2]          # recent enough while the batch runs
        spec = self._thumb_spec(key, build=False)
        if spec is None or held[0] is not spec:
            return None
        return held[2]

    def _thumb_render(self, key: str, width: int) -> QPixmap | None:
        """Draw a chart small: its plot alone, in the GUI language, at the
        size it will be shown (not a big picture scaled down, which thins
        every line and shrinks every label)."""
        spec = self._thumb_spec(key, build=True)
        if spec is None:
            return None
        height = int(width * ASPECT)
        if self._thumb_widget is None:
            self._thumb_widget = ChartWidget()
            self._thumb_widget.thumbnail = True
        widget = self._thumb_widget
        small = QFont(self.font())      # a card's chart reads at a glance: smaller type
        small.setPointSizeF(max(6.5, small.pointSizeF() - 1.5))
        widget.setFont(small)
        widget.resize(width, height)
        widget.set_spec(chart_i18n.translate_spec(spec))
        ratio = self.devicePixelRatioF()
        pixmap = QPixmap(int(width * ratio), int(height * ratio))
        pixmap.setDevicePixelRatio(ratio)
        widget.render(pixmap)
        widget.set_spec(None)
        self._thumbs[key] = (spec, self._thumb_look(width), pixmap,
                             time.monotonic())
        return pixmap

    def _on_missing_action(self) -> None:
        entry = self._entries.get(self.selected_key() or "")
        if entry is not None and entry.action == SHOW_ALL_PHASES:
            self.all_phases_requested.emit()
        elif entry is not None and entry.needs:
            self.enable_requested.emit(list(entry.needs))
        else:
            self.drivers_requested.emit()

    # -- run-by-run hierarchy plot (opt-in animation) ---------------------

    @staticmethod
    def motion_reduced() -> bool:
        from raptor.gui.ui import settings
        return settings.get_bool("appearance/reduce_motion", False)

    def _hops_runs(self) -> int:
        entry = self._entries.get("hierarchy-hops")
        spec = self._specs.get(entry.title) if entry is not None else None
        if spec is not None:
            return int(spec.provenance.get("runs") or 0)
        # The animation controls are synced before the selected chart is
        # built; the attribution already knows how many runs it holds.
        return int((self._inputs.get("attribution") or {}).get("runs") or 0) \
            if entry is not None else 0

    def animate_chart(self) -> None:
        """Draw the chart on screen from the start, as the story does."""
        if not self.motion_reduced():
            self._clock.start(draw_seconds(self.chart.spec()))

    def _sync_animate(self) -> None:
        """Animate is offered for a chart on screen that has a motion."""
        reduced = self.motion_reduced()
        self.animate_button.setVisible(
            bool(self.selected_key()) and bool(motion(self.chart.spec())))
        self.animate_button.setEnabled(not reduced)
        self.animate_button.setToolTip(
            "Reduce motion is on (Preferences > Appearance): the animation is off."
            if reduced else
            "Draw this chart step by step, in the order the simulation "
            "produced it")

    def sync_motion_setting(self) -> None:
        """Apply a changed Reduce motion setting: stop and disable Play."""
        self._clock.finish()
        self._sync_animate()
        if self.motion_reduced():
            self.stop_hops(reset=True)
        else:
            self._sync_hops()

    def _sync_hops(self) -> None:
        runs = self._hops_runs()
        playing = self._hops_timer.isActive()
        reduced = self.motion_reduced()
        self._retext(self.hops_play, "Pause" if playing else "Play")
        self.hops_play.setEnabled(runs > 1 and not reduced)
        self.hops_play.setToolTip(
            "Reduce motion is on (Preferences > Appearance): the animation "
            "is off. Use Step to go through the runs one at a time."
            if reduced else
            "Animate through the runs, one at a time, to see how often the "
            "ranking changes")
        self.hops_step.setEnabled(runs > 1)
        self.hops_summary.setEnabled(self._hops_frame is not None)
        self._retext(self.hops_label,
                     f"Run {self._hops_frame + 1} of {runs}"
                     if self._hops_frame is not None
                     else (f"All {runs} runs" if runs else ""))

    def toggle_hops_play(self) -> None:
        if self._hops_timer.isActive():
            self._hops_timer.stop()
            self._sync_hops()
            return
        if self.motion_reduced() or self._hops_runs() < 2:
            return
        self._hops_timer.start()
        self._hops_tick()

    def step_hops(self) -> None:
        """Show the next run (and pause: stepping is manual)."""
        self._hops_timer.stop()
        self._hops_tick()

    def _hops_tick(self) -> None:
        runs = self._hops_runs()
        if runs < 1:
            self._hops_timer.stop()
            return
        self._hops_frame = 0 if self._hops_frame is None else (self._hops_frame + 1) % runs
        if self.selected_key() == "hierarchy-hops":
            self._show_current()
        else:
            self.stop_hops(reset=True, redraw=False)

    def stop_hops(self, *, reset: bool = False, redraw: bool = True) -> None:
        """Stop the timer; `reset` also returns to the static summary."""
        self._hops_timer.stop()
        changed = reset and self._hops_frame is not None
        if reset:
            self._hops_frame = None
        if changed and redraw and self.selected_key() == "hierarchy-hops":
            self._show_current()
        elif hasattr(self, "hops_play"):
            self._sync_hops()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt override
        self.stop_hops()
        self._clock.finish()
        super().hideEvent(event)

    def _show_missing(self, title: str, text: str, action: str) -> None:
        self.chart.set_spec(None)
        self.missing_title.setText(title)
        self.missing_text.setText(i18n.translate_source(text))
        self.missing_action.setText(i18n.translate_source(action))
        self.missing_action.setVisible(bool(action))
        self.stack.setCurrentIndex(1)

    def _has_hierarchies(self) -> bool:
        attribution = self._inputs.get("attribution") or {}
        return bool(attribution.get("hierarchies"))

    def _sync_controls(self, entry: _Entry | None) -> None:
        key = entry.key if entry is not None and not entry.missing else ""
        has_hier = self._has_hierarchies()
        self.scope_button.setVisible(has_hier)
        self.follow_button.setVisible(has_hier)
        self._compare_applies = bool(
            has_hier and key in charts.MULTI_HIERARCHY_CHARTS
            # Cause only has no hierarchy column to compare
            and not (key == "capacity-sankey"
                     and not self.sankey_box.currentData()))
        self.compare_button.setVisible(self._compare_applies)
        # the chips belong to Compare: no row where Compare does not apply
        # (other charts, an unavailable chart, the group overview)
        self.chip_row.setVisible(self._compare_applies and self._chips_shown > 0)
        self.baseline_button.setVisible(has_hier and key == "hierarchy-delta")
        per_run = key in timecharts.PER_RUN_CHARTS or key == "hierarchy-ribbon"
        runs = (int((self._inputs.get("attribution") or {}).get("runs") or 0)
                if key == "hierarchy-ribbon" else
                len(self._cap_runs if key.startswith("capacity") else self._ao_runs))
        self.run_box.blockSignals(True)
        self.run_box.setMaximum(max(1, runs))
        self.run_box.blockSignals(False)
        self.run_of.setText(
            i18n.translate_source(f" of {runs}").strip().replace(
                str(runs), f"{runs:,}") if runs else "")
        for widget in (self.run_label, self.run_box, self.run_of):
            widget.setVisible(per_run)
        floor = key in ("availability-through-run", "interval-availability",
                        "availability-band")
        self.floor_button.setVisible(floor)
        self.capacity_axis_button.setVisible(
            key in ("capacity-through-run", "capacity-band"))
        whole = self._phase_scope == phase_scopes.ALL
        self.target_button.setVisible(
            key in TARGET_CHARTS and self._scope_row() is None and whole)
        self.capacity_target_button.setVisible(
            key in CAPACITY_TARGET_CHARTS and self._scope_row() is None
            and whole)
        self.fold_box.setVisible(False)      # _show_current shows it when it applies
        self.items_button.setVisible(False)  # ... and this, once it has the chart
        self.all_items_action.setEnabled(False)
        # Show: rankings; a comparison picked by hand has its own count
        picked = key in ranking.COMPARE_LIMITS and bool(self._selected)
        shows = key in ranking.SHOW_RULES and not picked
        self._sync_show(key if shows else "")
        self.show_box.setVisible(shows)
        if self._compare_applies and key in ranking.COMPARE_LIMITS:
            picker = self._pickers.get("compare")
            if picker is not None:
                picker.set_limit(ranking.COMPARE_LIMITS[key])
            self._update_compare_button()
        depth_charts = {
            "hierarchy-scorecard", "hierarchy-pareto", "hierarchy-heatmap",
            "hierarchy-phase-heatmap", "hierarchy-small-multiples",
            "hierarchy-hops", "hierarchy-ribbon", "hierarchy-overlay", "hierarchy-map",
            "hierarchy-delta"}
        # The element treemaps gather deeper hierarchies into one cell.
        # Inside a chosen hierarchy the levels count from it: the Pareto and
        # cause heatmap open its contents that far, the comparisons take the
        # sub-hierarchies at that level.  The scorecard, delta, phase
        # heatmap and ribbon show the scope itself, so the menu hides there.
        roll_up_charts = {"downtime-treemap", "lost-capacity-treemap",
                          "cost-treemap"}
        inside_charts = {"hierarchy-pareto", "hierarchy-heatmap",
                         "hierarchy-small-multiples", "hierarchy-hops",
                         "hierarchy-overlay", "hierarchy-map"}
        scope_row = self._scope_row()
        inside = scope_row is not None and not hier.is_tag(scope_row)
        levels = hier.depth_below(self._inputs.get("attribution"), scope_row)
        depth_here = (key in roll_up_charts
                      or (key in depth_charts and not inside)
                      or (inside and key in inside_charts))
        self.depth_box.setVisible(
            has_hier and depth_here
            and (levels > 1 or (key in roll_up_charts and levels >= 1)))
        self.layout_box.setVisible(has_hier and key == "hierarchy-map")
        self.sankey_box.setVisible(has_hier and key == "capacity-sankey")
        self.sankey_delivered.setVisible(has_hier and key == "capacity-sankey")
        self._sync_floor_text()
        self._sync_target_text()
        self.export_button.setEnabled(bool(key))
        self.raw_action.setVisible(key in timecharts.TIME_CHARTS)
        for hops_widget in (self.hops_play, self.hops_step, self.hops_summary,
                            self.hops_label):
            hops_widget.setVisible(key == "hierarchy-hops")
        self._sync_hops()

    @property
    def fold_mode(self) -> str:
        """The Others control as a `charts.parse_fold` mode ("" = every item)."""
        return str(self.fold_box.currentData() or "")

    @property
    def export_page(self) -> str:
        return self.chart.export_page

    def set_export_page(self, page: str) -> None:
        """The page saved and copied charts are drawn for: a bigger page
        gives long names more room (`charts_svg.PAGES`)."""
        self.chart.export_page = page
        if page in self.page_actions:
            self.page_actions[page].setChecked(True)

    def _sync_floor_text(self) -> None:
        self._retext(self.floor_button,
                     "Axis from: auto" if self._y_floor <= 0
                     else f"Axis from: {100 * self._y_floor:.4g} %")

    def _capacity_axis_control(self) -> QToolButton:
        """The capacity charts' y-axis presets (the axis is visual only)."""
        button = QToolButton()
        button.setText("Y axis: auto")
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        button.setToolTip(
            "Frame the capacity y axis: fit the data, show the full-capacity "
            "goal, zoom near it, keep a probability band of recorded values, "
            "start at a capacity exceeded for a share of the time, or type a "
            "numeric range. It changes the drawing only.")
        menu = QMenu(button)
        group = QActionGroup(menu)
        self.capacity_axis_actions: dict[str, QAction] = {}
        for key, text in (("auto", "Fit the data"),
                          ("full", "Full capacity (0 to the goal)"),
                          ("goal", "Proximity to the goal…"),
                          ("probability", "Probability band…"),
                          ("exceedance", "Exceedance…"),
                          ("numeric", "Numeric range…")):
            action = menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(key == "auto")
            action.triggered.connect(
                lambda _checked=False, mode=key: self._ask_capacity_axis(mode))
            group.addAction(action)
            self.capacity_axis_actions[key] = action
        button.setMenu(menu)
        self.capacity_axis_button = button
        return button

    def _ask_capacity_axis(self, mode: str) -> None:  # noqa: C901 - one prompt per mode
        from PySide6.QtWidgets import QInputDialog

        from raptor.gui.ui import msgbox

        value: float | None = None
        low = high = None
        if mode == "goal":
            value, ok = QInputDialog.getDouble(
                self, "Proximity to goal",
                "Show from this share of full capacity, in %:", 95.0,
                0.0, 100.0, 2)
            if not ok:
                return
        elif mode == "probability":
            value, ok = QInputDialog.getDouble(
                self, "Probability band",
                "Show the central share of the recorded capacity, in % "
                "(90 = the middle 90 %):", 90.0, 1.0, 100.0, 2)
            if not ok:
                return
        elif mode == "exceedance":
            value, ok = QInputDialog.getDouble(
                self, "Exceedance",
                "Start at the capacity exceeded for this share of the time, "
                "in % (95 = the level reached 95 % of the time):",
                95.0, 0.0, 100.0, 2)
            if not ok:
                return
        elif mode == "numeric":
            spec = self.selected_spec()
            current = self._capacity_axis_range
            summary = self._capacity_summary(spec)
            if current is None:
                current = (float(summary.get("min") or 0.0),
                           float(summary.get("max") or 1.0))
            low, ok = QInputDialog.getDouble(
                self, "Y axis", "Lowest value on the capacity axis:",
                float(current[0]), -1e15, 1e15, 6)
            if not ok:
                return
            high, ok = QInputDialog.getDouble(
                self, "Y axis", "Highest value on the capacity axis:",
                float(current[1]), -1e15, 1e15, 6)
            if not ok:
                return
            if high <= low:
                msgbox.warning(self, "Y axis",
                               "The highest value must be above the lowest.")
                return
        self.set_capacity_axis(mode, value, low=low, high=high)

    def set_capacity_axis(self, mode: str, value: float | None = None, *,
                          low: float | None = None,
                          high: float | None = None) -> None:
        """Set the capacity y-axis framing (``auto`` clears it)."""
        self._capacity_axis_mode = mode if mode in self.capacity_axis_actions else "auto"
        self._capacity_axis_value = value
        self._capacity_axis_range = ((float(low), float(high))
                                     if mode == "numeric" and low is not None
                                     and high is not None else None)
        for key, action in self.capacity_axis_actions.items():
            action.setChecked(key == self._capacity_axis_mode)
        self._sync_capacity_axis_text()
        self._time_cache.clear()
        self._invalidate_chart_cache()
        self._show_current()

    def _sync_capacity_axis_text(self) -> None:
        if not hasattr(self, "capacity_axis_button"):
            return
        mode = self._capacity_axis_mode
        text = {"auto": "Y axis: auto", "full": "Y axis: full capacity",
                "goal": "Y axis: near the goal",
                "probability": "Y axis: probability band",
                "exceedance": "Y axis: exceedance",
                "numeric": "Y axis: numeric"}.get(mode, "Y axis: auto")
        self._retext(self.capacity_axis_button, text)

    @staticmethod
    def _capacity_key(share: float) -> str:
        """The `capacity_range` key for a probability (5 % -> ``p05``)."""
        if share <= 0:
            return "p00"
        if share >= 1:
            return "p100"
        # snap an interior share to the nearest whole percent the summary
        # carries (the 0.5 % tail of a 99 % band is p01, not p00)
        return f"p{max(1, min(99, round(100 * share))):02d}"

    @staticmethod
    def _capacity_at(summary: dict[str, float], share: float,
                     fallback: float) -> float:
        """The capacity at probability `share`, interpolated between the
        percentiles the summary carries (p00, p01, p05, ... p100).

        A 70 % band needs p15 and p85, which are not stored: looking the key
        up directly fell back to the min/max and drew the whole range."""
        points = sorted(
            (int(key[1:]) / 100.0, float(value)) for key, value in summary.items()
            if key[:1] == "p" and key[1:].isdigit())
        if not points:
            return fallback
        share = max(0.0, min(1.0, share))
        for (lo_p, lo_v), (hi_p, hi_v) in itertools.pairwise(points):
            if lo_p <= share <= hi_p:
                span = hi_p - lo_p
                return lo_v if span <= 0 else lo_v + (hi_v - lo_v) * (share - lo_p) / span
        return points[0][1] if share < points[0][0] else points[-1][1]

    @classmethod
    def _capacity_summary(cls, spec: charts.ChartSpec | None) -> dict[str, float]:
        """The capacity samples a y-axis preset can frame a spec with."""
        summary = dict((spec.provenance.get("capacity_range") if spec else None) or {})
        if summary:
            return summary
        values: list[float] = []
        for layer in (spec.series if spec else []):
            if layer.get("role") == "area" and layer.get("hi"):
                values += [float(v) for v in layer["hi"]]
            elif layer.get("role") == "line" and layer.get("y"):
                values += [float(v) for v in layer["y"]]
        if not values:
            return {}
        ordered = sorted(values)
        def q(share: float) -> float:
            pos = share * (len(ordered) - 1)
            lo = int(pos)
            hi = min(lo + 1, len(ordered) - 1)
            return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)
        return {"min": ordered[0], "max": ordered[-1], "mean": sum(ordered) / len(ordered),
                "full": ordered[-1],
                **{cls._capacity_key(share): q(share)
                   for share in (0.0, 0.01, 0.05, 0.10, 0.25, 0.50,
                                 0.75, 0.90, 0.95, 0.99, 1.0)}}

    def _apply_capacity_axis(self, spec: charts.ChartSpec) -> charts.ChartSpec:
        """Frame a capacity chart's y axis without changing its numbers."""
        mode = self._capacity_axis_mode
        if mode == "auto":
            return spec
        summary = self._capacity_summary(spec)
        if not summary:
            return spec
        full = float(summary.get("full") or summary.get("max") or 0.0)
        low = float(summary.get("min") or 0.0)
        high = float(summary.get("max") or full or 1.0)
        value = self._capacity_axis_value
        if mode == "full":
            low, high = 0.0, max(full, high)
        elif mode == "goal":
            share = max(0.0, min(1.0, (value if value is not None else 95.0) / 100.0))
            low = full * share
            high = max(full * 1.02, high) if full > 0 else high
        elif mode == "probability":
            share = max(0.001, min(0.999, (value if value is not None else 90.0) / 100.0))
            tail = (1.0 - share) / 2.0
            low = self._capacity_at(summary, tail, low)
            top = 1.0 - tail
            high = self._capacity_at(summary, top, high)
        elif mode == "exceedance":
            share = max(0.0, min(1.0, (value if value is not None else 95.0) / 100.0))
            below = 1.0 - share
            low = self._capacity_at(summary, below, low)
            high = max(full, high) if share > 0 else high
        elif mode == "numeric" and self._capacity_axis_range is not None:
            low, high = self._capacity_axis_range
        if not (high > low):
            high = low + max(1.0, abs(low) * 0.01)
        framed = copy.copy(spec)
        framed.provenance = dict(spec.provenance)
        framed.provenance["y_range"] = [max(0.0, low), high]
        framed.provenance["y_axis_exact"] = mode == "numeric"
        framed.provenance["capacity_axis"] = {
            "mode": mode, "value": value, "range": [max(0.0, low), high]}
        return framed

    def _target_control(self) -> QPushButton:
        button = QPushButton("Target: none")
        button.setToolTip(
            "A target availability drawn as a dashed line on these charts and "
            "judged in the Overview's Story (met or missed, and by how many "
            "runs). It is saved in the model file; it does not change the "
            "simulation.")
        button.clicked.connect(self._ask_target)
        return button

    @property
    def target(self) -> float | None:
        value = self._given.get("target")
        return float(value) if isinstance(value, (int, float)) else None

    def set_target(self, value: float | None) -> None:
        """The target line (a fraction; None or 0 clears it). No signal:
        the dock passes back what the page told it."""
        value = value if value and 0.0 < value <= 1.0 else None
        if value == self.target:
            return
        self._given["target"] = value
        if self._phase_scope == phase_scopes.ALL:
            self._inputs["target"] = value
        self._time_cache.clear()
        self._invalidate_chart_cache()
        self._rebuild()
        self._sync_target_text()

    def _sync_target_text(self) -> None:
        target = self.target
        self._retext(self.target_button, "Target: none" if target is None
                     else f"Target: {100 * target:.6g} %")

    def _sync_capacity_target_text(self) -> None:
        self._retext(self.capacity_target_button,
                     "Capacity target: none" if self._capacity_target is None else
                     f"Capacity target: {100 * self._capacity_target:.6g} %")

    def set_capacity_target(self, value: float | None) -> None:
        self._capacity_target = value if value and 0 < value <= 1 else None
        self._sync_capacity_target_text()
        self._time_cache.clear()
        self._invalidate_chart_cache()
        self._rebuild()

    def _ask_capacity_target(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        value, ok = QInputDialog.getDouble(
            self, "Capacity target",
            "Target delivered capacity fraction, in % (0 = none).\n"
            "Saved in the model; the simulation does not change.",
            round(100 * (self._capacity_target or 0.0), 6), 0.0, 100.0, 6)
        if ok:
            target = value / 100.0 if value > 0 else None
            if target != self._capacity_target:
                self.set_capacity_target(target)
                self.capacity_target_changed.emit(target)

    def _ask_target(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        value, ok = QInputDialog.getDouble(
            self, "Target line",
            f"Target {(self._inputs.get('measure') or 'availability').replace('_', ' ')},"
            " in % (0 = no target).\nSaved in the model; "
            "the simulation does not change.",
            round(100 * (self.target or 0.0), 6), 0.0, 100.0, 6)
        if not ok:
            return
        target = value / 100.0 if value > 0 else None
        if target != self.target:
            self.set_target(target)
            self.target_changed.emit(target)

    def _ask_floor(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        # in percent, as the axis is: it asked for 0.95 under a 95 % axis
        value, ok = QInputDialog.getDouble(
            self, "Availability axis", "Start the axis at, in % (0 = fit to the data):",
            round(100 * self._y_floor, 4), 0.0, 99.9999, 4)
        value /= 100.0
        if ok and 0.0 <= value < 1.0 and value != self._y_floor:
            self.set_y_floor(value)
            self.y_floor_changed.emit(value)

    # -- selection ------------------------------------------------------

    def selected_key(self) -> str | None:
        item = self.nav.currentItem()
        key = item.data(0, _KEY) if item is not None else None
        return str(key) if key else None

    def selected_title(self) -> str:
        entry = self._entries.get(self.selected_key() or "")
        return entry.title if entry is not None else ""

    def selected_spec(self) -> charts.ChartSpec | None:
        return self.chart.spec()

    def select(self, key_or_title: str) -> bool:
        """Show a chart by its CLI name or its title; False when it is not listed."""
        aliases = {"hierarchy-treemap": "treemap", "Hierarchy treemap": "treemap",
                   "hierarchy-sunburst": "sunburst",
                   "Hierarchy sunburst": "sunburst"}
        wanted = key_or_title
        if key_or_title in aliases:
            wanted = "Where the downtime sits"
            index = self.layout_box.findData(aliases[key_or_title])
            if index >= 0:
                self.layout_box.blockSignals(True)
                self.layout_box.setCurrentIndex(index)
                self.layout_box.blockSignals(False)
        for item in self._chart_items():
            entry = self._entries[item.data(0, _KEY)]
            if wanted in (entry.key, entry.title):
                self.nav.setCurrentItem(item)
                self._show_current()
                return True
        return False

    def titles(self, *, available: bool = True) -> list[str]:
        """The listed chart titles (only the drawable ones by default)."""
        return [e.title for e in self._entries.values()
                if not available or not e.missing]

    def missing_reason(self, key_or_title: str, *, whole_run: bool = False) -> str:
        """Why a chart cannot be drawn, "" when it can. `whole_run`: over all
        phases, whatever the page draws (the printed report)."""
        entry = next((e for e in self._entries.values()
                      if key_or_title in (e.key, e.title)), None)
        if entry is None:
            return ""
        if whole_run and entry.whole_missing is not None:
            return entry.whole_missing
        return entry.missing

    # -- actions --------------------------------------------------------

    def copy_image(self) -> None:
        self.chart.copy_image()

    def save_svg(self, path: str) -> None:
        self.chart.save_svg(path)

    def save_png(self, path: str) -> None:
        self.chart.save_png(path)

    def save_pdf(self, path: str) -> None:
        self.chart.save_pdf(path)

    def save_csv(self, path: str) -> None:
        self.chart.save_csv(path)

    def _ask(self, caption: str, label: str, ext: str) -> str:
        from raptor.gui.ui.chart_widget import ask_chart_path
        return ask_chart_path(self, caption, self.selected_key() or "chart", label, ext)

    def _ask_svg(self) -> None:
        if path := self._ask("Save chart", "SVG image", ".svg"):
            try_export(self, path, lambda: self.save_svg(path))

    def _ask_png(self) -> None:
        if path := self._ask("Save chart", "PNG image", ".png"):
            try_export(self, path, lambda: self.save_png(path))

    def _ask_pdf(self) -> None:
        if path := self._ask("Save chart", "PDF document", ".pdf"):
            try_export(self, path, lambda: self.save_pdf(path))

    def show_all_items(self) -> bool:
        """The table of every item behind the ranking in view."""
        return self.chart.show_all_items()

    def save_all_items_csv(self, path: str) -> None:
        self.chart.save_all_items_csv(path)

    def _ask_all_items_csv(self) -> None:
        self.chart._ask_all_items_csv()

    def _ask_csv(self) -> None:
        if path := self._ask("Save chart data", "CSV", ".csv"):
            try_export(self, path, lambda: self.save_csv(path))

    def _ask_raw(self) -> None:
        key = self.selected_key() or ""
        self.raw_export_requested.emit("capacity" if key.startswith("capacity")
                                       else "availability")


def _with_run_id(spec: charts.ChartSpec, inputs: dict[str, Any]) -> charts.ChartSpec:
    spec.provenance["run_id"] = inputs.get("run_id") or ""
    return spec


def _ladder(per_run: list[dict]) -> dict[str, Any]:
    from raptor.api.insight.measures import availability_ladder
    return availability_ladder(per_run)


def _operational(per_run: list[dict]) -> float | None:
    if not per_run:
        return None
    return _ladder(per_run)["operational"]["value"]
