"""Simulation results dock — plain-English, interactive results views.

Presents what `runner.run_simulation_with_reports` produces; no
simulation logic lives here.

Five tabs:
- **Overview**: metric cards, a green/yellow/red system-health bar, and a
  summary paragraph, built from the engine's structured `RunReportData`
  (no text scraping). Acronym tooltips come from the Raptor 7 manual's
  Appendix F definitions.
- **Final Results**: the report's cross-run statistics tables, split into
  sub-tabs (section -> row -> Min/Mean/Max/St.Dev/SEM), with plain-English
  tooltips on row labels and column headers.
- **Event Log**: the per-run event trace as a colour-coded table. Clicking
  a Block/Node row selects that element on the diagram canvas.
- **Graphs**: Ao and capacity plots fed by the engine's plot sinks.
- **Report Text**: the engine's unchanged report text, the fidelity view that
  everything above is presentation layered on top of.

Report text mirrors Raptor 7; the
checked-in models under `tests/data/models/` exercise the result shapes.
"""
from __future__ import annotations

import bisect
import contextlib
import html
import itertools
import json
import os
import re
import time
import weakref

from raptor.api import phase_scope, run_needs
from raptor.api.presentation import probability_text
from raptor.api.insight.charts import RELIABILITY_QUALIFIER, reliability_note
from raptor.gui.widgets.number_columns import SortHeader, align_number_columns
from raptor.gui import i18n
from raptor.gui.ui import chart_i18n, phase_scope_text
from raptor.gui.ui.drivers_page import CANCELLED_TEXT
from raptor.gui.ui.qtcompat import req

from PySide6.QtWidgets import QAbstractItemView


from typing import Any, cast

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QApplication, QCheckBox,
    QWidget, QPushButton, QVBoxLayout, QHBoxLayout, QGridLayout, QTabWidget, QLabel,
    QPlainTextEdit, QComboBox, QLineEdit, QTreeView, QTreeWidget,
    QTreeWidgetItem,
    QFrame, QSizePolicy, QScrollArea, QTableWidget, QHeaderView,
)

from raptor.api.tables import parse_final_sections
from raptor.core.engine import weak_metric
from raptor.gui.ui.flow_layout import FlowLayout
from raptor.gui.ui.event_log_model import HEADERS, EventLogModel
from raptor.gui.ui.table_filter_bar import attach_if_large
from raptor.gui.resources.design_tokens import (
    ThemeManager, SPACING, TYPE, active_colour, px,
)
from raptor.gui.ui.results_pages_mixin import ResultsPagesMixin
from raptor.gui.ui.results_graphs_mixin import ResultsGraphsMixin
from raptor.gui.ui.results_raw_mixin import ResultsRawMixin


from raptor.gui.widgets import change_flash
from raptor.gui.widgets.sticky_headers import keep_headers
from raptor.gui.ui.results_common import (  # noqa: F401  (names tests and callers import from here)
    _pct_short,
    RAW_VALUE_ROLE,
    CENSOR_ROLE,
    _cell_parts,
    GLOSSARY,
    STAT_COLUMN_TOOLTIPS,
    IMPORTANCE_HEADER_TIPS,
    _fmt,
    _SI_PREFIXES,
    _fmt_si,
    _mean,
    _GT_NOTE,
    _GT_EXPLAINED,
    _GT_XRUNS_NOTE,
    _fmt_count,
    _pct,
    _ReadOnlyTable,
    _StatefulTable,
    _ViewportContextMenuFilter,
    _TableActionStrip,
    _FitTable, mark_total,
    _sort_key,
    _SortItem,
    _MetricCard,
)


def _measure_label(text: str) -> str:
    """``MDT (hours, 279 runs)`` in the GUI language: the measure's name,
    then the unit and the run count it carries in brackets."""
    match = re.match(r"^(.*?) \((.+)\)$", text)
    if match is None:
        return i18n.translate_source(text)
    inner = ", ".join(i18n.translate_unit(i18n.translate_source(part))
                      for part in match[2].split(", "))
    return f"{i18n.translate_source(match[1])} ({inner})"


#: How a run's stop rule is named in its manifest line.
_STOP_WORDS = {"TimeSim": "Time", "FailSim": "System failures",
               "CycleSim": "Phase cycles"}


def _stop_word(code: Any) -> str:
    return i18n.tr(_STOP_WORDS.get(str(code), str(code)))


def _how_often_down(per_run: float) -> str:
    """How often the system went fully down, from the mean count per run.

    "about 0 times per run" for 1 failure in 50 runs read as "never", so a
    rare one says how rare ("about once every 50 runs") -- but only when
    that rounds to 2 or more: 0.7 a run read "about once every 1 runs"."""
    every_n = round(1 / per_run)
    if every_n >= 2:
        return i18n.tr("about once every {count:,} runs").format(
            count=every_n)
    count = _fmt_count(per_run)
    if count == "1":
        return i18n.tr("about once per run")
    return i18n.tr("about {count} times per run").format(count=count)


def _min_max_text(low: str, high: str) -> str:
    """The card's min/max line, with the two labels translated."""
    return i18n.tr("min {low} · max {high}").format(low=low, high=high)


def _pooled_time_between_downings(data) -> float | None:
    """Working (not fully down) time over all runs / outages over all runs:
    a rate that stays meaningful when most runs never go down."""
    from raptor.api.presentation import pooled_outages
    rate = pooled_outages(data)
    return rate.between if rate is not None else None


def _is_file(value: Any) -> bool:
    """Whether an archive result source is a file on disk (an extracted
    entry, or a stream with a path) that can be read a line at a time."""
    if value is None or isinstance(value, (str, bytes)):
        return False
    path = getattr(value, "path", None) if hasattr(value, "read_all_lines") else value
    try:
        return os.path.isfile(path)  # type: ignore[arg-type]
    except TypeError:
        return False

class ResultsDock(ResultsRawMixin, ResultsGraphsMixin, ResultsPagesMixin,
                  QWidget):
    #: ("block"|"node", element_NAME) -- the user clicked an event-log row.
    #: The log stores names, not IDs; MainWindow resolves the name against
    #: the loaded model to make the canvas selection.
    element_clicked = Signal(str, str)
    #: (kind, element name) -- a row was clicked or moved to in a table that
    #: shows its element on the canvas without selecting it.
    row_shown = Signal(str, str)
    _overview_page: QWidget
    _cap_lines: Any         # a list of sink lines or a ResultStream
    #: A result set arrived or the dock was cleared (`has_results()` may
    #: have changed). The window uses it to tell the Inspector whether an
    #: edit will cost the user their results.
    contents_changed = Signal()
    #: the Phases control's choice (`raptor.api.phase_scope`)
    phase_scope_changed = Signal(str)
    #: *Stop early when…* was changed on the Overview.
    stop_when_changed = Signal(dict)
    #: *Use these trials*: the number of runs an early stop took.
    use_trials = Signal(int)
    #: a chart or the Drivers tab asked to switch run options on (run_needs
    #: keys) and run again
    enable_requested = Signal(list)
    #: the story player's last scene asked for tested changes
    recommend_requested = Signal()
    #: User switched Raptor 7 Analysis Type in the Weak Link tab.
    weak_analysis_type_changed = Signal(str)
    #: The metric the Importance tab is measured on changed. The canvas
    #: overlay colours by that metric, so it has to re-apply -- otherwise
    #: the diagram keeps showing Availability while the table says
    #: Reliability and the status line still says "on Availability".
    importance_metric_changed = Signal(str)
    #: The user set the Ao graphs' Y-axis minimum (written to `graphYmin`, as Raptor 7 does).
    y_axis_min_changed = Signal(float)
    #: The Charts tab's availability and capacity targets, as fractions
    #: or None; saved in the model's `targets` object.
    targets_changed = Signal(object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        #: (runs asked for, why it stopped) for a batch stopped early
        self._requested_runs: tuple[int, str] | None = None
        #: the Charts page's target line, as a fraction (saved in the model)
        self._target: float | None = None
        #: delivered capacity fraction target, a fraction or None
        self._capacity_target: float | None = None
        self._target_measure = "availability"
        #: canvas level the Charts tab follows (0 = System)
        self._chart_hierarchy = 0
        self._event_logs: list[list[str]] = []
        self._report_data = []
        self._final_lines: list[str] = []
        self._eor_lines: list[str] = []
        self._units: str = ""
        self._allowed_names: set[str] | None = None
        self._ao_lines: list[str] = []
        #: (column, order) the user chose per logical results table,
        #: keyed independently of the transient widget so a rebuild keeps
        #: the indicator exactly where the user left it.
        self._sort_states: dict[str, tuple[int, Qt.SortOrder]] = {}

        self._placeholder = QLabel("No results yet — click Run (F5).")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._placeholder.setObjectName("ResultsPlaceholder")
        self._notes: list[str] = []
        self._source_file_name: str = ""

        self._tabs = QTabWidget()
        self._tabs.setDocumentMode(True)
        self._build_overview_tab()
        self._build_details_tab()
        self._build_event_log_tab()
        self._build_graphs_tab()
        self._build_raw_tab()
        self._tabs.addTab(self._overview_page, "Overview")
        from raptor.gui.ui.drivers_page import DriversPage
        self._drivers_page = DriversPage()
        self._drivers_page.element_clicked.connect(
            lambda kind, _id, name: self.element_clicked.emit(kind, name))
        self._drivers_stale = False
        #: Attribution already known — computed by the run, or read from an
        #: `.rbdz` — applied once instead of replaying the event log.
        self._precomputed_attribution: dict | None = None
        self._period_summary: dict | None = None
        #: what the batch in flight is producing (run_needs keys), so the
        #: Drivers page and Charts can say "still running" instead of
        #: "turn the option on and run" while it is already on.
        self._run_options: dict[str, bool] | None = None
        self._drivers_page.enable_requested.connect(self.enable_requested)
        self._tabs.addTab(self._drivers_page, "Drivers")
        self._tabs.currentChanged.connect(self._on_tab_shown_for_drivers)
        # The figures as tables, beside the same figures as Charts. The text
        # of Raptor 7's Final Results report is under Report Text.
        self._tabs.addTab(self._details_holder, "Tables")
        self._charts_page.locate_requested.connect(
            lambda kind, name: self.element_clicked.emit(
                "block" if kind == "element" else kind, name))
        self._charts_page.row_shown.connect(self.row_shown)
        self._charts_page.target_changed.connect(self.set_target)
        self._charts_page.compare_changed.connect(self.chart_compare_changed)
        self._charts_page.capacity_target_changed.connect(
            self.set_capacity_target)
        self._tabs.addTab(self._charts_page, "Charts")
        self._tabs.addTab(self._event_page, "Event Log")
        self._tabs.addTab(self._raw_page, "Report Text")
        # The whole results dock is sized by the TALLEST page, because a
        # QTabWidget's stacked layout takes the max over its pages -- so a
        # single tall page (the Graphs plots) floors the bottom splitter
        # and the user cannot drag the Results strip shorter after a run.
        # `SetNoConstraint` is the layout-level way to say "reserve
        # nothing": it makes the layout report a zero minimum regardless
        # of its children. A QTabWidget hides every page but the current
        # one anyway, and a plot or a table repaints at whatever height it
        # is given, so no page needs to reserve space.
        from PySide6.QtWidgets import QLayout as _QLayout
        for i in range(self._tabs.count()):
            page = self._tabs.widget(i)
            page_lay = page.layout() if page is not None else None
            if page_lay is not None:
                page_lay.setSizeConstraint(_QLayout.SizeConstraint.SetNoConstraint)

        self._scope_banner = QLabel("")
        self._scope_banner.setObjectName("RunScopeBanner")
        self._scope_banner.setWordWrap(True)
        self._scope_banner.setTextFormat(Qt.TextFormat.RichText)
        self._scope_banner.setStyleSheet(
            "QLabel#RunScopeBanner { background: rgba(245, 158, 11, 36); "
            "border: 1px solid #b45309; border-radius: 3px; "
            "padding: 4px 8px; margin: 4px; }")
        self._scope_banner.setVisible(False)

        from raptor.gui.ui.phase_scope_bar import PhaseScopeBar
        self._phase_bar = PhaseScopeBar()
        self._phase_bar.chosen.connect(self.set_phase_scope)
        self._charts_page.all_phases_requested.connect(
            lambda: self.set_phase_scope(phase_scope.ALL))
        self._tabs.currentChanged.connect(lambda _i: self._sync_phase_bar())

        # The measure explainer sits to the right of the tabs (WP-2.4): it
        # is non-modal, opens from a metric card or a table row label, and
        # stays out of the way until asked.
        from raptor.gui.ui.measure_explainer import MeasureExplainer
        self._explainer = MeasureExplainer()
        self._explainer.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._scope_banner)
        layout.addWidget(self._placeholder)
        layout.addWidget(self._phase_bar)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.addWidget(self._tabs, 1)
        body.addWidget(self._explainer)
        layout.addLayout(body, 1)
        self._tabs.hide()

        ThemeManager.instance().on_changed(self._refresh_theme)
        self._refresh_theme()

    # ------------------------------------------------------------------
    # Tab construction
    # ------------------------------------------------------------------

    def _build_overview_tab(self):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        # Scroll rather than crush: a scroll area keeps each card at its
        # designed size when the dock strip is short.
        from PySide6.QtWidgets import QScrollArea
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        # A QScrollArea's own minimumSizeHint still propagates its widget's
        # minimum up to the dock, so without this the bottom splitter is
        # floored by the Overview page and cannot be dragged shorter --
        # i.e. "after running, I can't reduce the size of the results
        # pane". The page scrolls instead.
        scroll.setMinimumHeight(0)
        # The page itself keeps its layout's minimum, so a short pane
        # scrolls it; zeroing that too squeezed the cards to the pane and
        # cut their text off ("missions completed without a failure /
        # missions" with "attempted" lost below the card).
        body = QWidget()
        scroll.setWidget(body)
        outer.addWidget(scroll)

        lay = QVBoxLayout(body)
        lay.setContentsMargins(SPACING["lg"], SPACING["md"], SPACING["lg"], SPACING["md"])
        lay.setSpacing(SPACING["md"])

        from raptor.gui.ui.preview_note import PreviewNote
        self._overview_note = PreviewNote()
        lay.addWidget(self._overview_note)
        self._summary_sentence = QLabel("")
        self._summary_sentence.setWordWrap(True)
        self._summary_sentence.setObjectName("SummarySentence")
        self._summary_sentence.setToolTip(
            "A plain-English reading of the averages across all runs.")
        lay.addWidget(self._summary_sentence)

        # What this result set IS -- the run manifest, in one line. Above
        # the numbers, because the numbers are only meaningful with it.
        self._manifest_label = QLabel("")
        self._manifest_label.setWordWrap(True)
        self._manifest_label.setObjectName("SectionNote")
        self._manifest_label.setAccessibleName("Run settings for this result set")
        self._manifest_label.setVisible(False)
        lay.addWidget(self._manifest_label)

        from raptor.gui.widgets.stop_when import StopWhen
        self._stop_when = StopWhen()
        self._stop_when.changed.connect(self.stop_when_changed)
        self._stop_when.use_trials.connect(self.use_trials)
        lay.addWidget(self._stop_when)

        cards = QGridLayout()
        cards.setHorizontalSpacing(SPACING["sm"])
        cards.setVerticalSpacing(SPACING["sm"])
        specs = [
            ("Availability", "fraction of time working (full precision)"),
            # capacity analysis only (#646): a farm can be available 0.995
            # of the time yet deliver 0.970 of its energy
            ("Delivered capacity fraction", "share of the generated flow delivered"),
            # plain words: a model with no phases has no "missions", and
            # "downings" was jargon; MTBDE is each run's own figure averaged
            # (the summary line below gives the pooled rate)
            # planned maintenance counts as an outage: said on the card, or
            # "Reliability 0 %" beside 99.8 % availability reads as a bug
            ("Reliability", RELIABILITY_QUALIFIER),
            ("MTBDE", "average of each run's time between outages"),
            ("MDT", "avg. time fully down"),
            ("MTBM", "avg. time between maintenance"),
            ("MMT", "avg. maintenance duration"),
            ("System_Failures", "full failures per run"),
        ]
        self._cards: dict[str, _MetricCard] = {}
        for acronym, caption in specs:
            card = _MetricCard(acronym, caption)
            # Width only. A height minimum here is what actually floored the
            # results dock: seven cards at three per row is three rows of
            # hard minimum, and the page's minimum propagates out through
            # the scroll area to the dock, so the splitter could not go
            # below ~330px. The card's sizeHint still gives it its
            # designed height when there is room; the page scrolls when
            # there is not.
            card.setMinimumWidth(172)
            # never shorter than its text: the page scrolls instead
            card.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
            card.clicked.connect(self._explain_measure)
            self._cards[acronym] = card
        self._card_grid = cards
        self._place_cards(capacity=False)
        lay.addLayout(cards)
        # Not every re-run is an experiment: this forgets the run before, so
        # the cards show this run alone and the next run is compared with it.
        change_row = QHBoxLayout()
        change_row.addStretch(1)
        self._clear_change_button = QPushButton("Clear comparison")
        self._clear_change_button.setFlat(True)
        self._clear_change_button.setToolTip(
            "Stop comparing with the earlier run: the cards show only this "
            "run's numbers, and the next run is compared with this one. "
            "Preferences ▸ Working turns the comparison off altogether.")
        self._clear_change_button.clicked.connect(self.clear_comparison)
        self._clear_change_button.setVisible(False)
        change_row.addWidget(self._clear_change_button)
        lay.addLayout(change_row)

        # Green/Yellow/Red health bar -- DISCRETE segments sized to the
        # simulated percentages (not a decorative gradient), with a legend
        # naming each colour's meaning.
        gyr_row = QHBoxLayout()
        gyr_row.setSpacing(SPACING["sm"])
        self._gyr_label = QLabel("System health")
        self._gyr_label.setObjectName("GYRLabel")
        self._gyr_label.setToolTip(
            "How the simulated time was split between the system states "
            "(averaged across runs):\nGreen = fully working · "
            "Yellow = degraded, still partially working · Red = fully down.")
        self._gyr_tip = self._gyr_label.toolTip()
        gyr_row.addWidget(self._gyr_label)
        bar_holder = QWidget()
        bar_lay = QHBoxLayout(bar_holder)
        bar_lay.setContentsMargins(0, 0, 0, 0)
        bar_lay.setSpacing(2)
        self._gyr_segments: dict[str, QFrame] = {}
        for state in ("operating", "degraded", "failed"):
            seg = QFrame()
            seg.setObjectName(f"GYR_{state}")
            seg.setFixedHeight(16)
            seg.setMinimumWidth(0)
            self._gyr_segments[state] = seg
            # Stretch factor 1 so each starts equal; _style_gyr_bar then
            # sets actual proportions from the simulated percentages.
            bar_lay.addWidget(seg, 1)
        self._gyr_lay = bar_lay
        self._gyr_holder = bar_holder
        gyr_row.addWidget(bar_holder, 1)
        lay.addLayout(gyr_row)

        legend = QHBoxLayout()
        legend.setSpacing(SPACING["lg"])
        self._gyr_legend_labels: dict[str, QLabel] = {}
        for key, _colour_key, _meaning in (
            ("green", "operating", "Fully working"),
            ("yellow", "degraded", "Degraded (partially working)"),
            ("red", "failed", "Fully down"),
        ):
            lbl = QLabel()
            lbl.setObjectName(f"Legend_{key}")
            lbl.setToolTip(GLOSSARY.get({
                "green": "Green_Percent", "yellow": "Yellow_Percent",
                "red": "Red_Percent"}[key], ""))
            self._gyr_legend_labels[key] = lbl
            legend.addWidget(lbl)
        legend.addStretch(1)
        lay.addLayout(legend)

        # Mission Green/Yellow/Red (Raptor 7 "Phased Logistics
        # Results" -- MISSION time only, a subset of the all-encompassing
        # bar above, computed only for phased models with mission tracking).
        # Same discrete-segment/legend structure, hidden entirely for a
        # non-phased model (no `mission_green_percent`, nothing to show).
        self._mission_gyr_container = QWidget()
        mission_col = QVBoxLayout(self._mission_gyr_container)
        mission_col.setContentsMargins(0, 0, 0, 0)
        mission_col.setSpacing(SPACING["sm"])

        mission_row = QHBoxLayout()
        mission_row.setSpacing(SPACING["sm"])
        mission_label = QLabel("Mission health")
        mission_label.setObjectName("MissionGYRLabel")
        mission_label.setToolTip(
            "How the MISSION-time portion of the run was split between "
            "the system states (phased logistics -- averaged "
            "across runs):\nGreen = fully working · Yellow = degraded, "
            "still partially working · Red = fully down.")
        mission_row.addWidget(mission_label)
        mission_bar_holder = QWidget()
        mission_bar_lay = QHBoxLayout(mission_bar_holder)
        mission_bar_lay.setContentsMargins(0, 0, 0, 0)
        mission_bar_lay.setSpacing(2)
        self._mission_gyr_segments: dict[str, QFrame] = {}
        for state in ("operating", "degraded", "failed"):
            seg = QFrame()
            seg.setObjectName(f"MissionGYR_{state}")
            seg.setFixedHeight(16)
            seg.setMinimumWidth(0)
            self._mission_gyr_segments[state] = seg
            mission_bar_lay.addWidget(seg, 1)
        self._mission_gyr_lay = mission_bar_lay
        mission_row.addWidget(mission_bar_holder, 1)
        mission_col.addLayout(mission_row)

        mission_legend = QHBoxLayout()
        mission_legend.setSpacing(SPACING["lg"])
        self._mission_gyr_legend_labels: dict[str, QLabel] = {}
        for key in ("green", "yellow", "red"):
            lbl = QLabel()
            lbl.setObjectName(f"MissionLegend_{key}")
            self._mission_gyr_legend_labels[key] = lbl
            mission_legend.addWidget(lbl)
        mission_legend.addStretch(1)
        mission_col.addLayout(mission_legend)

        self._mission_gyr_container.setVisible(False)
        lay.addWidget(self._mission_gyr_container)

        # What the key numbers above do not say: whether a stated target
        # was met run by run, what drives the downtime (one line, the
        # Drivers tab has the detail) and the Advisor's findings.  The
        # Qt-free builder is the one the CLI and MCP use.
        from raptor.gui.ui.story_page import StoryPage
        self._story_page = StoryPage()
        self._story_page.element_clicked.connect(
            lambda kind, oid, name: self.element_clicked.emit(kind, name))
        self._story_page.measure_clicked.connect(self._explain_measure)
        self._story_page.drivers_requested.connect(
            lambda: self._tabs.setCurrentWidget(self._drivers_page))
        self._story_page.play_requested.connect(self.play_story)
        lay.addWidget(self._story_page)
        self._story_aside = QLabel(phase_scope_text.STORY_ASIDE)
        self._story_aside.setObjectName("SectionNote")
        self._story_aside.setWordWrap(True)
        self._story_aside.hide()
        lay.addWidget(self._story_aside)

        self._runs_table = QTreeWidget()
        self._name_run_columns()
        self._runs_table.setRootIsDecorated(False)
        self._runs_table.setUniformRowHeights(True)
        self._header_tooltips(self._runs_table)
        # No trailing addStretch here: combined with the table's own
        # stretch it makes the scroll-body layout oscillate under
        # re-polish. The table's stretch fills the body.
        lay.addWidget(self._runs_table, 1)
        # Spare height goes below: with the run list hidden (a batch still
        # running) it stretched the lines above instead.
        lay.addStretch(0)
        body.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        self._overview_page = page

    @staticmethod
    def _header_tooltips(tree: QTreeWidget):
        # GLOSSARY covers acronym columns (MTBDE, MDT, ...);
        # STAT_COLUMN_TOOLTIPS covers the Minimum/Mean/... stat columns.
        # Checked in this order so a name present in both resolves to the
        # acronym expansion.
        item = tree.headerItem()
        for c in range(item.columnCount()):
            col = item.text(c)
            tip = GLOSSARY.get(col) or STAT_COLUMN_TOOLTIPS.get(col)
            if tip:
                item.setToolTip(c, tip)

    def _build_details_tab(self):
        # Sub-tabs, one per report section; Capacity gets its own tab
        # from the engine's structured capacity snapshot.
        self._details_tabs = QTabWidget()
        self._details_tabs.setDocumentMode(True)
        # The list down the left chooses the page, as on Charts; the tab
        # row it replaces ran off the edge of a narrow dock.
        self._details_tabs.tabBar().hide()
        self._detail_tables: dict[str, QTableWidget] = {}
        self._details_tabs.currentChanged.connect(self._remember_details_tab)

        bar = QHBoxLayout()
        bar.setSpacing(SPACING["sm"])
        bar.setContentsMargins(SPACING["md"], SPACING["xs"], SPACING["md"], 0)
        # Copy / CSV live on each table card now (#205). The old global
        # three-button row spent a full row of height, and its Copy/Export
        # CSV always acted on whichever sub-tab happened to be visible.
        # Export all tables stays on File > Export. Hierarchy selector:
        # filters all result tables by a hierarchy subtree, mirroring
        # Raptor 7's per-dialog hierarchy selectors. Drives the same
        # level-filter path as canvas navigation via a signal MainWindow
        # subscribes to.
        self._hier_filter_label = QLabel("Hierarchy:")
        from raptor.gui.ui.preview_note import PreviewNote
        self._tables_note = PreviewNote()
        bar.addWidget(self._tables_note, 1)
        bar.addWidget(self._hier_filter_label)
        from PySide6.QtWidgets import QComboBox
        from raptor.gui.widgets.hierarchy_picker import HierarchyTreePicker
        self._hier_filter_combo = HierarchyTreePicker(home_data=0)
        self._hier_filter_combo.setMinimumWidth(180)
        self._hier_filter_combo.setToolTip(
            "Show only results for elements inside the chosen "
            "hierarchy")
        self._hier_filter_combo.setEnabled(False)
        self._hier_filter_combo.currentIndexChanged.connect(
            self._on_hier_filter_changed)
        bar.addWidget(self._hier_filter_combo)
        # Tag: the same view the Explorer's tag box gives (MainWindow keeps
        # the two in step), so the tables, the Explorer and the canvas
        # never show different tags.
        self._tag_filter_label = QLabel("Tag:")
        bar.addWidget(self._tag_filter_label)
        self._tag_filter_combo = QComboBox()
        self._tag_filter_combo.setProperty("raptor_i18n_data_items", True)
        self._tag_filter_combo.setEditable(True)
        self._tag_filter_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._tag_filter_combo.setMinimumContentsLength(12)
        completer = self._tag_filter_combo.completer()
        if completer is not None:
            completer.setFilterMode(Qt.MatchFlag.MatchContains)
            completer.setCompletionMode(completer.CompletionMode.PopupCompletion)
        self._tag_filter_combo.setToolTip(
            "Show only results for elements with this tag (a tagged "
            "hierarchy counts everything inside it). The Explorer and the "
            "canvas show the same tag.")
        self._tag_filter_combo.addItem("All", "")
        self._tag_filter_combo.activated.connect(self._on_tag_filter_chosen)
        bar.addWidget(self._tag_filter_combo)
        self._tag_filter_label.setVisible(False)
        self._tag_filter_combo.setVisible(False)
        self._keep_place(True, self._tables_note)
        holder = QWidget()
        hv = QVBoxLayout(holder)
        hv.setContentsMargins(0, 0, 0, 0)
        hv.setSpacing(SPACING["xs"])
        hv.addLayout(bar)
        from raptor.gui.widgets.side_nav import SideNav
        self._tables_nav = SideNav(self._details_tabs, i18n.tr("Tables"))
        self._tables_nav.chosen.connect(self._on_table_chosen)
        #: The tables on each page, for the list: kept while a running batch
        #: builds only the page on screen, so the list does not come and go.
        self._nav_tables: dict[str, list[str]] = {}
        hv.addWidget(self._tables_nav, 1)
        self._details_holder = holder

    def _remember_details_tab(self, idx: int):
        if getattr(self, "_tab_memory_lock", False):
            return   # a programmatic rebuild must not clobber the user's choice
        if 0 <= idx < self._details_tabs.count():
            title = self._details_tabs.tabText(idx)
            self._last_details_tab = title
            if self._live_tables is not None and title != self._details_built:
                # Later: the tabs cannot be rebuilt inside their own signal.
                self._live_tables_due = self._live_tables
                QTimer.singleShot(0, self._show_live_tables)
            # Summary/Logistics are system-wide; showing the hierarchy
            # selector above them implied they were filtered.
            self._update_hier_filter_visibility()
            self._sync_tables_nav()

    def _table_titles(self, page: QWidget | None) -> list[QLabel]:
        """The headings of the tables on `page`, top to bottom."""
        if page is None:
            return []
        return [label for label in page.findChildren(QLabel, "TableTitle")
                if not label.isHidden()]

    @staticmethod
    def _table_name(title: str) -> str:
        """"Blocks (12) -- life-cycle costs" is "Blocks" in the list."""
        return re.split(r"\s+(?:--|\()", title, maxsplit=1)[0].strip()

    def _sync_tables_nav(self) -> None:
        """Bring the list in step with the pages and the one on screen."""
        from raptor.gui.widgets.side_nav import NavItem
        tabs = self._details_tabs
        items: list[NavItem] = []
        for i in range(tabs.count()):
            title = tabs.tabText(i)
            names = [self._table_name(label.text())
                     for label in self._table_titles(tabs.widget(i))]
            if names or self._details_built in (None, title):
                self._nav_tables[title] = names
            items.append(NavItem(title, i18n.translate_source(title)))
            names = self._nav_tables.get(title, [])
            if len(names) > 1:
                items += [NavItem(f"{title}\n{name}",
                                  i18n.translate_source(name), child=True)
                          for name in names]
        index = tabs.currentIndex()
        here = tabs.tabText(index) if index >= 0 else ""
        now = self._tables_nav.current()
        self._tables_nav.set_items(
            items, now if now.split("\n")[0] == here else here)

    def _on_table_chosen(self, key: str) -> None:
        """A page, or one table on it, was picked in the list."""
        title, _, name = key.partition("\n")
        tabs = self._details_tabs
        index = next((i for i in range(tabs.count())
                      if tabs.tabText(i) == title), -1)
        if index < 0:
            return
        tabs.setCurrentIndex(index)
        # Later: a page a running batch has yet to build is built first.
        QTimer.singleShot(0, lambda: self._scroll_to_table(name))

    def _scroll_to_table(self, name: str) -> None:
        page = self._details_tabs.currentWidget()
        if not isinstance(page, QScrollArea):
            return
        top = 0
        if name:
            for label in self._table_titles(page):
                if self._table_name(label.text()) == name:
                    body = req(page.widget())
                    top = label.mapTo(body, QPoint(0, 0)).y() - SPACING["sm"]
                    break
        page.verticalScrollBar().setValue(max(0, top))

    def _restore_details_view(self, title: str | None,
                              scroll: int = 0) -> None:
        """Re-select a Final Results sub-tab and its scroll offset.

        `_populate_details` rebuilds every page, so the old widgets (and
        their scroll bars) are gone. The tab is selected now; the scroll
        value is applied one event-loop turn later, after the rebuilt page
        has been laid out and its scrollbar range is real.
        """
        if not title:
            return
        for i in range(self._details_tabs.count()):
            if self._details_tabs.tabText(i) != title:
                continue
            self._details_tabs.setCurrentIndex(i)
            page = self._details_tabs.widget(i)
            if scroll and isinstance(page, QScrollArea):
                QTimer.singleShot(
                    0, lambda p=page, v=scroll: self._set_scroll(p, v))
            break

    @staticmethod
    def _set_scroll(widget, value: int) -> None:
        try:
            widget.verticalScrollBar().setValue(value)
        except RuntimeError:
            # A second population replaced the page before the deferred
            # restore ran; there is nothing left to scroll.
            pass

    def _restore_raw_view(self, tab_index: int, scroll: int) -> None:
        """Keep the Report Text tab and its scroll position."""
        if 0 <= tab_index < self._raw_tabs.count():
            self._raw_tabs.setCurrentIndex(tab_index)
            page = self._raw_tabs.widget(tab_index)
            if scroll and isinstance(page, QPlainTextEdit):
                QTimer.singleShot(
                    0, lambda p=page, v=scroll: self._set_scroll(p, v))

    #: User picked a hierarchy in the filter combo (id, or 0 = all)
    hierarchy_filter_changed = Signal(int)
    #: the Charts tab's explicit comparison (hierarchy ids, series order)
    chart_compare_changed = Signal(list)

    def set_chart_hierarchy(self, hierarchy_id: int | None) -> None:
        """The canvas level the Charts tab follows (0/None is System)."""
        self._chart_hierarchy = int(hierarchy_id or 0)
        page = getattr(self, "_charts_page", None)
        if page is not None:
            page.follow_hierarchy(self._chart_hierarchy)

    def set_chart_hierarchies(self, hierarchy_ids: list[int]) -> None:
        """Several selected hierarchy ovals become the chart comparison."""
        page = getattr(self, "_charts_page", None)
        if page is not None:
            page.set_compare(list(hierarchy_ids or []))

    def set_hierarchy_options(self, hiers: dict[int, str],
                              current: int = 0):
        """MainWindow pushes {hier_id: path} for the filter combo (typed text
        narrows the list)."""
        combo = self._hier_filter_combo
        combo.blockSignals(True)
        ids = {path: hid for hid, path in hiers.items()}
        combo.set_hierarchies([
            {"id": hid, "name": path.split(" ▸ ")[-1],
             "path": path.split(" ▸ "), "label": path,
             "parent": ids.get(" ▸ ".join(path.split(" ▸ ")[:-1]), 0)}
            for hid, path in sorted(hiers.items(), key=lambda e: e[1].lower())])
        combo.setCurrentIndex(max(combo.findData(current), 0))
        combo.blockSignals(False)
        self._update_hier_filter_visibility()

    def _update_hier_filter_visibility(self):
        """Show the selector only when it can actually do something:
        the model must have hierarchies AND the results must include at
        least one element-level table (Sparing / Capacity / Cost / Weak
        Link) whose rows a subtree filter can scope. Summary/Logistics
        are system-wide measures with no per-hierarchy view -- Raptor 7's
        own Summary/Logistics tabs carry no hierarchy filter
        either -- so results that stop there hide the selector (mirrors
         `FillResultsTable`'s `hiercount = 0` ->
        Deactivate)."""
        combo = self._hier_filter_combo
        idx = self._details_tabs.currentIndex()
        title = self._details_tabs.tabText(idx) if idx >= 0 else ""
        has = (title not in ("Summary", "Logistics", "Advanced")
               and combo.count() > 1 and self._has_per_hier_results())
        self._keep_place(combo.count() > 1, combo, self._hier_filter_label)
        combo.setEnabled(has)
        combo.setVisible(has)
        self._hier_filter_label.setVisible(has)
        self._update_tag_filter_visibility()

    def _has_per_hier_results(self) -> bool:
        """True when any ELEMENT-level results table has rows. Measure
        tables (Summary/Logistics) are system-wide and never count --
        they have no per-hierarchy view to filter into."""
        from shiboken6 import isValid
        for title, t in self._detail_tables.items():
            if title in ("SUMMARY", "LOGISTICS"):
                continue
            if t is not None and isValid(t) and t.rowCount() > 0:
                return True
        cap = getattr(self, "_cap_table", None)
        if cap is not None and isValid(cap) and cap.rowCount() > 0:
            return True
        for t in getattr(self, "_cost_tables", []):
            if t is not None and isValid(t) and t.rowCount() > 0:
                return True
        for i in range(self._details_tabs.count()):
            if self._details_tabs.tabText(i) == "Weak Link":
                page = self._details_tabs.widget(i)
                from PySide6.QtWidgets import QTableWidget
                if any(w.rowCount() > 0
                       for w in req(page).findChildren(QTableWidget)):
                    return True
                break
        return False

    #: User picked a tag in the results filter ("" = all)
    tag_filter_changed = Signal(str)

    def set_tag_options(self, tags: list[tuple[str, str]],
                        current: str = "") -> None:
        """MainWindow pushes [(tag, colour)] for the Tag filter."""
        from raptor.gui.ui.tags_panel import swatch
        combo = self._tag_filter_combo
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("All", "")
        for tag, colour in tags:
            combo.addItem(swatch([colour]), tag, tag)
        index = combo.findData(current) if current else 0
        combo.setCurrentIndex(max(index, 0))
        combo.blockSignals(False)
        self._update_tag_filter_visibility()

    def show_tag_filter(self, tag: str) -> None:
        """Mirror the Explorer's tag without emitting."""
        combo = self._tag_filter_combo
        index = combo.findData(tag) if tag else 0
        combo.blockSignals(True)
        combo.setCurrentIndex(max(index, 0))
        combo.blockSignals(False)

    def _on_tag_filter_chosen(self, index: int) -> None:
        self.tag_filter_changed.emit(str(self._tag_filter_combo.itemData(index) or ""))

    @staticmethod
    def _keep_place(keep: bool, *widgets: QWidget) -> None:
        """Whether a hidden widget's place in the row stays. The selectors sit
        at the right of the row the Preliminary chip is in, and the tables
        under it must not move as the reader goes from a page they filter to
        one they do not, or as the run ends."""
        for widget in widgets:
            policy = widget.sizePolicy()
            if policy.retainSizeWhenHidden() != keep:
                policy.setRetainSizeWhenHidden(keep)
                widget.setSizePolicy(policy)

    def _update_tag_filter_visibility(self) -> None:
        combo = getattr(self, "_tag_filter_combo", None)
        if combo is None:
            return
        idx = self._details_tabs.currentIndex()
        title = self._details_tabs.tabText(idx) if idx >= 0 else ""
        has = (title not in ("Summary", "Logistics", "Advanced")
               and combo.count() > 1 and self._has_per_hier_results())
        self._keep_place(combo.count() > 1, combo, self._tag_filter_label)
        combo.setVisible(has)
        self._tag_filter_label.setVisible(has)

    def _on_hier_filter_changed(self, index: int):
        hid = self._hier_filter_combo.currentData()
        self.hierarchy_filter_changed.emit(int(hid or 0))

    @staticmethod
    def _alive(w) -> bool:
        from shiboken6 import isValid
        return w is not None and isValid(w)

    def set_domains(self, domains: dict[int, dict]) -> None:
        """Store model domains (now shown via the ribbon Domains dialog,
        not a sub-tab here). MainWindow reads them back when opening."""
        self._domains_data = domains or {}

    @staticmethod
    def _stat_col_tip(name: str) -> str:
        return STAT_COLUMN_TOOLTIPS.get(
            name, STAT_COLUMN_TOOLTIPS.get(name.rstrip("1234"), ""))

    @staticmethod
    def _scroll_wrap(widget: QWidget, page: str = "") -> QScrollArea:
        """Let `widget` (and any table inside it) grow to its full
        natural height and have this scroll area handle overflow, instead
        of a table's own small internal scrollbar."""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        # `setMinimumHeight(0)` is load-bearing, not tidiness: a scroll
        # area otherwise propagates its widget's minimum up to the dock,
        # so a long page floors the bottom splitter and the user cannot
        # drag the Results strip shorter. This way the page scrolls.
        scroll.setMinimumHeight(0)
        scroll.setWidget(widget)
        keep_headers(scroll)
        from raptor.gui.ui.column_tips import add_tips
        for table in widget.findChildren(QTableWidget):
            add_tips(page, table)
        return scroll

    #: Display elision threshold. The full name stays in the item's data
    #: (filtering, click-to-select and tooltips all use it); only the
    #: shown text is elided.
    NAME_ELLIPSIS_AT = 25

    @classmethod
    def _elide(cls, name: str) -> str:
        if len(name) <= cls.NAME_ELLIPSIS_AT:
            return name
        cut = cls.NAME_ELLIPSIS_AT - 1
        return name[:cut] + "…"

    #: Rows a results table shows before it needs its own scrollbar.
    _TABLE_ROWS_SHOWN = 40

    def _apply_sort(self, table: QTableWidget, key: str,
                    default: tuple[int, Qt.SortOrder] | None = None) -> None:
        """Turn on header-click sorting and apply this table's remembered
        (or default) order.

        `key` is the table's stable identity across `set_results`
        rebuilds. `default=None` deliberately leaves report order intact
        until the user clicks a header (Summary and Logistics). Filtering
        never calls this: `FilterBar` only hides rows.
        """
        header = table.horizontalHeader()
        table.setSortingEnabled(False)
        state = self._sort_states.get(key, default)
        if state is None or not (0 <= state[0] < table.columnCount()):
            header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        else:
            column, order = state
            # Set the indicator; enabling sorting performs the one sort
            # (an explicit sortItems here would sort the table twice).
            header.setSortIndicator(column, order)
        table.setSortingEnabled(True)
        # A sort moves items but leaves row-hidden flags on the old
        # indexes. Recompute the hierarchy scope when the model settles;
        # FilterBar composes with the same rule for its own passes.
        if not getattr(table, "_hierarchy_sort_hooked", False):
            cast(_StatefulTable, table)._hierarchy_sort_hooked = True
            table.model().layoutChanged.connect(
                lambda *_a: self._apply_level_filter())
        if getattr(table, "_sort_state_key", None) != key:
            cast(_StatefulTable, table)._sort_state_key = key

            def remember(column: int, order: Qt.SortOrder, *,
                         _key: str = key) -> None:
                if column < 0:
                    self._sort_states.pop(_key, None)
                else:
                    self._sort_states[_key] = (column, order)

            header.sortIndicatorChanged.connect(remember)

    def _make_table(self, headers: list[str], rows: list[list[Any]],
                    first_col_label: str = "Measure") -> QTableWidget:
        table = _FitTable(len(rows), len(headers))
        table.setHorizontalHeader(SortHeader(table))
        table.setHorizontalHeaderLabels(headers)
        align_number_columns(table, range(1, len(headers)))
        bold = QFont()
        bold.setBold(True)
        for c, _h in enumerate(headers):
            item = table.horizontalHeaderItem(c)
            if item is not None:
                item.setFont(bold)
        for r, row_vals in enumerate(rows):
            for c, val in enumerate(row_vals):
                display, raw, censored = _cell_parts(val)
                item = _SortItem(display)
                if raw is not None:
                    item.setData(RAW_VALUE_ROLE, raw)
                if censored:
                    item.setData(CENSOR_ROLE, ">")
                if c > 0:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                else:
                    # Left-hand row labels bold -- they're the row
                    # headers in these tables.
                    item.setFont(bold)
                table.setItem(r, c, item)
        table.verticalHeader().setVisible(False)
        table.setAlternatingRowColors(True)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = table.horizontalHeader()
        # No stretching anywhere: every column hugs its content, so the
        # label column doesn't spread absurdly wide.
        header.setStretchLastSection(False)
        for c in range(len(headers)):
            header.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        table.resizeColumnsToContents()
        # And the whole table hugs its columns instead of spreading
        # across the full card width (`_FitTable.sizeHint`, from the live
        # column widths: a width fixed now went stale once the style
        # sized the bold label column, and clipped the last column).
        table.setSizePolicy(QSizePolicy.Policy.Maximum,
                            QSizePolicy.Policy.Preferred)
        header.sectionResized.connect(lambda *_a: table.updateGeometry())
        # Tall enough for every row (up to _TABLE_ROWS_SHOWN): the page's
        # scroll area scrolls, not a small box inside it. A longer table
        # (one row per block in a big model) keeps its own scrollbar
        # beyond that.
        row_h = table.verticalHeader().defaultSectionSize()
        full = row_h * (len(rows) + 1) + 4
        table.setMaximumHeight(full)
        fits = len(rows) <= self._TABLE_ROWS_SHOWN
        table.setMinimumHeight(full if fits else
                               row_h * (self._TABLE_ROWS_SHOWN + 1) + 4)
        table.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff if fits
            else Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        # Acronym tooltips on row labels; stat-column tooltips on headers.
        # The `(k-runs)` label suffix (Raptor 7's `xRunsNote1` layout,
        # Raptor 7) must not break the glossary lookup, so it is
        # stripped before searching: `MDT(8-runs)` still gets MDT's
        # plain-English tooltip.
        for r, row_vals in enumerate(rows):
            item = table.item(r, 0)
            if item is not None:
                # .strip() matters: time-measure labels carry a units
                # suffix ("MTBM (hours)"), so split("(")[0] alone leaves
                # a trailing space that misses the GLOSSARY lookup.
                # Cells may be (display, raw) tuples -- label is the
                # display half.
                label0 = _cell_parts(row_vals[0])[0]
                base = label0.split("(")[0].split("_")[0].strip()
                tip = GLOSSARY.get(label0, "") or GLOSSARY.get(base, "")
                if tip:         # setting even an empty one re-measures the table
                    item.setToolTip(tip)
                runs_m = re.search(r"(\d+)[ -]runs", label0)
                if runs_m:
                    n = runs_m.group(1)
                    item.setToolTip(item.toolTip() +
                                    f"\n\nBased on only {n} of the runs — "
                                    f"the rest never had a downing event, "
                                    f"so their sample can't be included.")
        for c, h in enumerate(headers):
            h_item = table.horizontalHeaderItem(c)
            if h_item is not None:
                h_item.setToolTip(self._stat_col_tip(h))
        # `>`-censored cells (Raptor 7's gtNote1 layout: the mean/
        # maximum are only the raw-uptime fallback, so they carry a `>`
        # prefix and N/A St.Dev/SEM) get an explanatory hover.
        for r in range(len(rows)):
            for c in range(1, len(headers)):
                item = table.item(r, c)
                if item is not None and item.text().startswith(">"):
                    # Raptor 7's marker, kept verbatim and just
                    # coloured red so it reads as a warning.
                    item.setForeground(QColor(active_colour()["result_red"]))
                    label = _cell_parts(rows[r][0])[0]
                    base = label.split("(")[0].strip()
                    if base == "MTBDE":
                        reason = ("some runs had no downing event — the "
                                  "system stayed up for the whole run — so "
                                  "the true value is at least this large.")
                    elif base.startswith("MTBM"):
                        reason = ("some runs had no maintenance event, so "
                                  "the true value is at least this large.")
                    else:
                        reason = ("some runs produced no value for this "
                                  "measure, so the true value is at least "
                                  "this large.")
                    item.setToolTip(
                        i18n.translate_source(_GT_NOTE) + "\n\n"
                        + i18n.translate_source(reason))
        # A long table (one row per block in a big model) can be filtered
        # by column; a short one is read at a glance and gets no bar. The
        # bar also composes with the hierarchy scope, so its own passes
        # never reveal rows outside the current level. A weak reference
        # keeps the closure from re-creating the table -> bar -> table
        # cycle the filter bar deliberately avoids.
        table_ref = weakref.ref(table)
        attach_if_large(
            table, raw_role=RAW_VALUE_ROLE,
            base_visible=lambda r, tr=table_ref:
            (tr() is not None and self._hierarchy_row_visible(tr(), r)))
        return table

    #: Last details sub-tab the user viewed, by name -- survives
    #: clear()/repopulate so the selection persists across a fresh run.
    _last_details_tab: str | None = None
    #: Optional status-bar sink (MainWindow attaches at wiring time)
    _status_hint_f = None

    def set_status_hint_fn(self, fn):
        self._status_hint_f = fn

    def _populate_details(self, lines: list[str], only: str | None = None):
        """Rebuild every sub-tab from the report `lines` and the run rows.
        `only` fills in just that one (the first when there is none so
        named) and leaves the others empty: a running batch's tables are
        rebuilt at each update, and nobody sees the rest."""
        try:
            self._details_tabs.currentChanged.disconnect(
                self._remember_details_tab)
        except (TypeError, RuntimeError):
            pass
        while self._details_tabs.count():
            w = self._details_tabs.widget(0)
            self._details_tabs.removeTab(0)
            req(w).deleteLater()
        self._detail_tables.clear()
        # The Domains page dies with this wipe; stale refs would let
        # set_level_filter poke a deleted QTreeWidget (shiboken
        # RuntimeError) on the next level change.

        stat_headers = {"minimum", "mean"}
        sections = self._parse_final_sections(lines)
        # Total Cost row: computed GUI-side from the per-run
        # CostRunReport.grand_total and appended to the Summary stats
        # table only when the model produced cost data.
        #
        # Raptor 7 emits its own `Total Cost` row
        # (under `IF costAnalysis`), so the GUI-side row is skipped
        # when the parsed Summary already carries one, rather than showing
        # it twice.
        report_rows = (self._report_data.compact_rows()
                       if hasattr(self._report_data, "compact_rows")
                       else self._report_data)
        cost_vals = [d.cost.grand_total for d in report_rows
                     if d is not None and d.cost is not None]
        if cost_vals and len(cost_vals) == len(self._report_data):
            for t_i, (title, columns, rows) in enumerate(sections):
                if title != "SUMMARY" or not rows:
                    continue
                is_stats_sec = {c.lower() for c in columns[:2]} == \
                    stat_headers
                if not is_stats_sec:
                    continue
                if any(str(r[0]).replace("_", " ").strip().lower() == "total cost"
                       for r in rows):
                    break   # the engine's own row is already present
                mean_v, mn, mx, sd, sem = self._stats(cost_vals)
                # (display, raw) cells: Copy Table gets the full-
                # precision figure, the grid keeps 2dp.
                def _cell(v):
                    return ("N/A" if v is None else f"{v:,.2f}", v)
                cells = [_cell(mn), _cell(mean_v), _cell(mx),
                         _cell(sd), _cell(sem)]
                sections[t_i] = (title, columns,
                                 rows + [("Total Cost", cells)])
                break
        # One tab per section (Summary, Logistics, Sparing, Resources, ...),
        # each holding that section's tables under their own names; the
        # labels and number formats are `raptor.api.presentation`'s, shared
        # with the spreadsheet and the PDF report. The full value stays in
        # each cell (RAW_VALUE_ROLE) for Copy Table.
        from raptor.api.presentation import section_of, table_title

        #: Sections with a dedicated tab built from the per-run snapshots
        #: (not the report text). COST's per-state and per-block sparing
        #: tables, which the dedicated page does not show, are added to it.
        _DEDICATED_TABS = {"CAPACITY", "COST", "WEAK_LINK_ANALYSIS"}
        _COST_EXTRA = ("Operating", "Sparing", "Cost_Summary")
        titles = [section_of(title) for title, _c, _r in sections
                  if title.split(" - ", 1)[0] not in _DEDICATED_TABS]
        titles += ["Capacity", "Cost", "Weak Link"]
        if only is not None and only not in titles:
            only = titles[0]
        self._details_built = only
        pages: dict[str, QVBoxLayout] = {}
        order: list[tuple[str, QWidget]] = []
        self._cost_extra = []
        for title, columns, rows in sections:
            head = title.split(" - ", 1)[0]
            if head in _DEDICATED_TABS:
                if head == "COST" and title.split(" - ")[-1] in _COST_EXTRA:
                    self._cost_extra.append((title, columns, rows))
                continue
            group = section_of(title)
            if only is not None and group != only:
                if group not in [g for g, _p in order]:
                    order.append((group, QWidget()))
                continue
            table = self._section_widget(title, columns, rows)
            if group not in pages:
                page = QWidget()
                v = QVBoxLayout(page)
                v.setContentsMargins(SPACING["md"], SPACING["md"],
                                     SPACING["md"], SPACING["md"])
                pages[group] = v
                order.append((group, page))
                if title == "SUMMARY":
                    self._add_runs_line(v)
            v = pages[group]
            name = table_title(title)
            # One header per table card: its own Copy/CSV icons. The
            # title is omitted where the tab already names the table
            # (Summary/Logistics), so there is no duplicate heading.
            self._add_table_header(v, name, table,
                                   show_title=name != group)
            v.addWidget(table)
            if title == "SUMMARY":
                self._add_summary_notes(v)
            table.cellDoubleClicked.connect(
                lambda _row, column, t=table: self._explain_table_cell(t, column))
            self._detail_tables[title] = table
        extended = pages.get(section_of("EXTENDED_RESULTS"))
        if extended is not None:
            for text in self._extended_notes():
                note = QLabel(text)
                note.setObjectName("SectionNote")
                note.setWordWrap(True)
                extended.addWidget(note)
        for group, page in order:
            if group in pages:
                pages[group].addStretch(1)
            # The table shows all its rows; this scroll area handles
            # overflow when the dock is short.
            self._details_tabs.addTab(self._scroll_wrap(page, group), group)

        # The dedicated Capacity tab, built from the engine's structured
        # per-run capacity snapshots. The Final_Results text only puts
        # three headline rows into Summary, so this surfaces the rest.
        def page_of(title: str, build) -> QWidget:
            return build() if only in (None, title) else QWidget()

        cap_page = page_of("Capacity", self._build_capacity_page)
        self._details_tabs.addTab(self._scroll_wrap(cap_page, "Capacity"), "Capacity")
        cost_page = page_of("Cost", self._build_cost_page)
        self._details_tabs.addTab(self._scroll_wrap(cost_page, "Cost"), "Cost")
        weak_page = page_of("Weak Link", self._build_weak_page)
        self._details_tabs.addTab(self._scroll_wrap(weak_page, "Weak Link"), "Weak Link")
        if getattr(self, "_importance", None):
            imp_page = self._build_importance_page()
            self._details_tabs.addTab(self._scroll_wrap(imp_page),
                                      "Importance")
        try:
            self._details_tabs.currentChanged.connect(
                self._remember_details_tab)
        except (TypeError, RuntimeError):
            pass
        # Restore the user's last-selected sub-tab now that the recorder
        # is re-attached.
        wanted = getattr(self, "_last_details_tab", None)
        if wanted:
            for i in range(self._details_tabs.count()):
                if self._details_tabs.tabText(i) == wanted:
                    self._details_tabs.setCurrentIndex(i)
                    break
        # The selector's visibility depends on the results (an
        # element-level table must exist), and set_hierarchy_options may
        # have run at model-load time when there were none yet --
        # re-evaluate now that the tables are built.
        self._update_hier_filter_visibility()
        self._sync_tables_nav()

    def _section_widget(self, title: str, columns: list[str],
                        rows, *, sort_key: str | None = None,
                        default_sort: tuple[int, Qt.SortOrder] | None = None,
                        keep_report_order: bool | None = None) -> QTableWidget:
        """One Final Results table: readable headers, measures as words
        with their unit, values formatted by kind (full value kept for
        Copy Table), element names as the model has them (elided, the
        full name kept for filtering and click-to-select)."""
        from raptor.api.presentation import (
            humanise, kind_of, section_of, table_title, to_number, with_unit)
        from raptor.api.presentation import fmt as _pfmt
        is_stats = {c.lower() for c in columns[:2]} == {"minimum", "mean"}
        own_label = bool(rows) and all(len(v) == len(columns)
                                       for _, v in rows)
        measures = is_stats or columns[:2] == ["Item", "Value"]
        name = table_title(title)
        if own_label:
            first = ("Measure" if is_stats else
                     "Node" if "Node" in name else "")
            headers = [first] + [humanise(c) for c in columns]
            measures = measures or not first
        else:
            headers = [humanise(c) if c else "" for c in columns]
        ctx = f"{section_of(title)} {name}"

        from raptor.api.money import model_currency, with_currency
        currency = model_currency(getattr(self, "_rbd", None))

        def value(v: str, kind: str):
            num = to_number(v)
            if num is None:
                return v
            shown = _pfmt(v, kind)
            if kind == "cost":
                # the same "$1,234.50" as the Cost page's own tables (#651)
                shown = with_currency(shown, currency)
            # Keep the numeric value AND the censor flag: the grid shows
            # ">8,759.5", Copy/CSV write 8759.5 in a numeric column and a
            # parallel "censored" column.
            return (shown, num, shown.startswith(">"))

        body_rows, full_names = [], []
        for label, vals in rows:
            if measures:
                kind = kind_of(label, table=ctx)
                shown = with_unit(humanise(label), kind, self._units)
                kinds = [kind] * len(vals)
            else:
                shown = self._elide(label)
                kinds = [kind_of(h, table=ctx)
                         for h in headers[len(headers) - len(vals):]]
            if label == "Totals" or label.endswith("_Totals"):
                shown = "Total"
            body_rows.append([shown] + [value(v, k)
                                        for v, k in zip(vals, kinds)])
            full_names.append(label)
        table = self._make_table(headers, body_rows)
        if measures:
            for r_i in range(table.rowCount()):
                it = table.item(r_i, 0)
                if it is not None:      # after the glossary read the English
                    it.setText(_measure_label(it.text()))
            table.resizeColumnsToContents()
        if not measures:
            for r_i, full in enumerate(full_names):
                it = table.item(r_i, 0)
                if it is not None and full != it.text():
                    it.setData(Qt.ItemDataRole.UserRole, full)
                    it.setToolTip(full)
        # Element-level sections read best alphabetically. Summary and
        # Logistics are ordered by the report itself (measures have a
        # meaningful sequence) and only sort once the user asks.
        if measures:
            table.setProperty("whole_system", True)    # no element's rows
        for r_i, full in enumerate(full_names):
            if not measures and (full == "Totals" or full.endswith("_Totals")):
                # Costs add up, so their total follows the rows shown; an
                # average or a count of stock may not.
                mark_total(table, r_i,
                           (lambda x: with_currency(_pfmt(str(x), "cost"),
                                                    currency))
                           if section_of(title) == "Cost" else None)
                break
        report_order = (keep_report_order if keep_report_order is not None
                        else title.split(" - ", 1)[0]
                        in ("SUMMARY", "LOGISTICS"))
        self._apply_sort(
            table, sort_key or f"SECTION::{title}",
            None if report_order else
            (default_sort or (0, Qt.SortOrder.AscendingOrder)))
        return table

    def _add_runs_line(self, v: QVBoxLayout) -> None:
        """The batch header above Summary: "20 runs of 8,760 hours each"
        from the report's own "Results from N runs of sim time T" line."""
        import re
        from raptor.api.presentation import fmt as _pfmt
        line = next((ln for ln in self._final_lines
                     if ln.startswith("Results from")), "").strip()
        if not line:
            return
        unit_text = f" {i18n.translate_unit(self._units)}" if self._units else ""
        m = re.match(r"Results from (\d+) runs? of sim time ([\d.]+)", line)
        if m:
            runs = int(m.group(1))
            unit = unit_text
            # The report line quotes the CONFIGURED term condition. A run
            # terminated early (Step ▸ Terminate) simulated less, so use
            # the per-run ending time when the run data carries it.
            rows = (self._report_data.compact_rows()
                    if hasattr(self._report_data, "compact_rows")
                    else self._report_data)
            times = [d.ending_sim_time for d in rows
                     if getattr(d, "ending_sim_time", None)]
            run_phrase = (
                i18n.tr("{count} run").format(count=f"{runs:,}")
                if runs == 1 else
                i18n.tr("{count} runs").format(count=f"{runs:,}"))
            if times and max(times) - min(times) < 1e-9:
                shown = _pfmt(times[0], "num")
                line = i18n.tr("{runs} of {time}{unit} each").format(
                    runs=run_phrase, time=shown, unit=unit)
            elif times:
                shown = _pfmt(sum(times) / len(times), "num")
                line = i18n.tr(
                    "{runs}, {time}{unit} each on average").format(
                        runs=run_phrase, time=shown, unit=unit)
            else:
                line = i18n.tr("{runs} of {time}{unit} each").format(
                    runs=run_phrase, time=_pfmt(m.group(2), 'num'),
                    unit=unit)
        hdr = QLabel(line)
        hdr.setObjectName("SectionTitle")
        hdr.setWordWrap(True)
        v.addWidget(hdr)
        from raptor.api.tables import stats_note
        started = re.match(r"(Stats started at time) ([\d.,]+)$",
                           stats_note(self._final_lines))
        note = (f"{started.group(1)} {_pfmt(started.group(2).replace(',', ''), 'num')}"
                f"{unit_text}" if started else stats_note(self._final_lines))
        if note:
            label = QLabel(note)
            label.setObjectName("SectionNote")
            v.addWidget(label)

    def _extended_notes(self) -> list[str]:
        """The Extended results section's own notes (an MTTFF that is a
        lower bound; criticality shares that need an analysis), which the
        table parser drops. A missing share says which box to tick."""
        from raptor.api.run_needs import gui_hint
        from raptor.core.engine.extended_results import EXTENDED_RESULTS_BANNER
        lines = [ln.strip() for ln in self._final_lines]
        if EXTENDED_RESULTS_BANNER not in lines:
            return []
        notes = []
        for line in lines[lines.index(EXTENDED_RESULTS_BANNER):]:
            if line.startswith("MTTFF:"):
                notes.append(line)
            needs = [key for key, phrase in (("weak_link", "need Weak Link analysis"),
                                             ("cost", "need Cost analysis"))
                     if phrase in line]
            if needs:
                what = " and ".join(
                    {"weak_link": "%Downtime", "cost": "%Cost"}[k] for k in needs)
                notes.append(f"{what} in Block criticality {'are' if len(needs) > 1 else 'is'} "
                             f"blank because the analysis was off. {gui_hint(*needs)}")
        return notes

    def _add_summary_notes(self, v: QVBoxLayout) -> None:
        """The report builder's censoring/sampling notes (dialog labels in
        Raptor 7), under the Summary table,
        once each (the builder emits one per measure row)."""
        for note_text in dict.fromkeys(self._notes):
            note = QLabel(i18n.translate_source(note_text))
            note.setObjectName("SectionNote")
            note.setWordWrap(True)
            v.addWidget(note)

    #: Both views of the extremes are shown: the envelope (worst/best
    #: run), which is useful for planning, and Raptor 7's Final Results
    #: aggregation (the mean of each run's own min/max).
    _CAP_HEADERS = [
        "Node",
        "Min Flow (worst)", "Min Flow (avg runs)", "Ave Flow",
        "Max Flow (avg runs)", "Max Flow (best)", "Usage",
        "Min Cap (worst)", "Min Cap (avg runs)", "Ave Cap",
        "Max Cap (avg runs)", "Max Cap (best)", "Capability"]


    _WEAK_KEYS = [("run", "Running"), ("repair", "Repairing"),
                  ("rep_hold", "Rep Hold"), ("pm", "PM"),
                  ("pm_hold", "PM Hold"), ("idle", "Idle"),
                  ("standby", "Standby"), ("done", "Done")]

    #: What each Weak Link colour means. Green/Yellow/Red are the
    #: threshold bands; Blue/Brown/Orange are the node-state buckets
    #: (`core.engine.weak_metric`).
    _WEAK_COLOUR_TIPS = {
        "green": "Green — fully working.",
        "yellow": "Yellow — degraded, still partially working.",
        "red": "Red — fully down.",
        "blue": "Blue — standby (available but not operating).",
        "brown": "Brown — dependency wait / idle (blocked by another element).",
        "orange": "Orange — preventive maintenance.",
    }

    #: Weak Link settings: pushed by MainWindow from
    #: the SYSTEM_DATA row. Defaults mirror every fixture's values.
    _weak_anal_type: str = "Availability"
    _weak_gy: float = 0.95
    _weak_yr: float = 0.90
    #: Optional filter: callable -> names of the canvas selection
    #: ("selection options": restrict analysis rows to selected blocks).
    _selected_block_names_fn = None
    _importance_metric: str
    _importance_metric_chosen: bool


    _COST_HEADERS = ["Name", "Purchase", "Operating", "Sparing",
                     "Disposal", "Total"]

    def _build_event_log_tab(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # Wraps in a narrow dock, each label staying with its control.
        top = FlowLayout(spacing=SPACING["lg"])
        top.setContentsMargins(SPACING["sm"], SPACING["xs"], SPACING["sm"], SPACING["xs"])

        def group(*widgets: QWidget) -> None:
            box = QWidget()
            row = QHBoxLayout(box)
            row.setContentsMargins(0, 0, 0, 0)
            for widget in widgets:
                row.addWidget(widget)
            top.addWidget(box)

        self._run_selector = QComboBox()
        self._run_selector.setMaximumWidth(180)
        self._run_selector.currentIndexChanged.connect(self._show_selected_run)
        # A rare failure is a handful of runs in thousands: this leaves only
        # them in the Run list.
        self._failed_runs_only = QCheckBox(i18n.tr("Failed runs only"))
        self._failed_runs_only.setEnabled(False)
        self._failed_runs_only.toggled.connect(self._on_failed_runs_only)
        group(QLabel("Run:"), self._run_selector, self._failed_runs_only)
        #: The run behind each entry of the Run list while it holds only the
        #: failed runs; None while entry n is run n.
        self._listed_runs: list[int] | None = None
        #: Runs with a system failure and a stored log, in run order.
        self._failed_runs: list[int] = []
        #: The user's own tick, kept while a new run has no failures to list.
        self._want_failed_runs = False
        self._log_type_combo = QComboBox()
        self._log_type_combo.addItem("All types", "all")
        self._log_type_combo.addItem("Logpoints", "logpoints")
        self._log_type_combo.addItem("Events (no logpoints)", "events")
        self._log_type_combo.setAccessibleName("Event log type filter")
        self._log_type_combo.currentIndexChanged.connect(self._apply_log_filter)
        group(QLabel("Type:"), self._log_type_combo)
        self._filter_edit = QLineEdit()
        self._filter_edit.setPlaceholderText("e.g. Failed, a block name…")
        self._filter_edit.textChanged.connect(self._apply_log_filter)
        self._filter_edit.setFixedWidth(200)
        group(QLabel("Filter:"), self._filter_edit)
        lay.addLayout(top)

        # A model, not a QTreeWidgetItem per line: see event_log_model.py.
        self._log_model = EventLogModel(
            lambda state: self._state_colour(state, active_colour()), self)
        self._log_tree = QTreeView()
        self._log_tree.setModel(self._log_model)
        self._log_tree.setRootIsDecorated(False)
        self._log_tree.setUniformRowHeights(True)
        self._log_tree.clicked.connect(self._on_log_row_clicked)
        self._log_tree.header().resizeSection(0, 90)
        self._log_tree.header().resizeSection(1, 60)
        self._log_tree.header().resizeSection(2, 160)
        self._log_tree.header().resizeSection(3, 110)
        # Past this many rows a filter pass is worth debouncing.
        self._log_filter_timer = QTimer(self)
        self._log_filter_timer.setSingleShot(True)
        self._log_filter_timer.setInterval(150)
        self._log_filter_timer.timeout.connect(self._run_log_filter)
        # Shown instead of an empty tree when the run was produced
        # without event-log collection, explaining why the tab is empty
        # and what enabling it costs.
        self._log_disabled_label = QLabel(
            "No event log is available for this result set — either "
            "Detailed event log was off, or the run stopped before any "
            "event was recorded.<br><br>"
            + run_needs.gui_hint("attribution")
            + " For long simulations the event log may use significant "
            "disk space.")
        self._log_disabled_label.setWordWrap(True)
        self._log_disabled_label.setVisible(False)
        # The archive may have been capped (Run panel ▸ Recording): say which
        # runs are here, so a missing late run's log is not read as an empty
        # run.
        self._log_kept_note = QLabel("")
        self._log_kept_note.setObjectName("SectionNote")
        self._log_kept_note.setWordWrap(True)
        self._log_kept_note.setVisible(False)
        # Filter-specific empty state: a carried-over filter that matches
        # nothing used to leave a blank grid that read as "no events".
        self._log_empty_label = QLabel("")
        self._log_empty_label.setWordWrap(True)
        self._log_empty_label.setObjectName("SectionNote")
        self._log_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._log_empty_label.setVisible(False)
        lay.addWidget(self._log_disabled_label)
        lay.addWidget(self._log_kept_note)
        lay.addWidget(self._log_empty_label)
        lay.addWidget(self._log_tree, 1)
        self._event_page = page


    #: Points kept per run for the interactive charts over time.  Every
    #: recorded row is read; this only bounds what a painter is handed.
    _PLOT_POINTS_PER_RUN = 240
    #: Cost rows still materialise into a table, so its interactive view
    #: keeps a bounded slice (the full rows stay in the stream for Export).
    _MAX_PARSE_ROWS = 200_000
    #: Live per-run refresh guard for the Capacity plot (same rationale,
    #: applied to the per-progress-tick re-parse).
    _LIVE_CAP_REFRESH_ROWS = 50_000
    #: Raw Report preview guards. The End-of-Run report is O(runs x
    #: elements); joining all of it and handing it to QPlainTextEdit is
    #: what crashed the GUI on a large batch. The full report stays in its
    #: ResultStream (or list) for Save Raw Report.
    _RAW_PREVIEW_LINES = 20_000
    _RAW_PREVIEW_BYTES = 4_000_000


    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    #: the phases the Overview, the Drivers and the Charts count
    _phase_scope = phase_scope.ALL
    #: the run rows the Overview's figures are from, and whether the batch
    #: was still running: what a change of scope draws again
    _figure_rows: tuple[Any, bool] = ((), False)
    #: a running batch's attribution, for the control's note
    _live_attribution: dict | None = None

    def shown_phases(self) -> str:
        """The Phases control's choice (`raptor.api.phase_scope`)."""
        return self._phase_scope

    def set_phase_scope(self, scope: str) -> None:
        """Count all phases, or the mission or the non-mission phases alone,
        on every page that can."""
        scope = phase_scope.normalise(scope)
        rows, live = self._figure_rows
        # before a re-run's first results, the choice waits for them
        if scope != phase_scope.ALL and not self._awaits_rows() \
                and not phase_scope.has_split(rows):
            scope = phase_scope.ALL
        changed, self._phase_scope = scope != self._phase_scope, scope
        self._drivers_page.set_phase_scope(scope)
        self._charts_page.set_phase_scope(scope)
        self._sync_phase_bar()
        if not changed:
            return
        self.phase_scope_changed.emit(scope)
        self._explainer.hide()      # its worked figures are of the old scope
        if len(rows):
            self._show_figures(rows, live=live)
            self._show_precision()
            if not live:
                self._runs_table.clear()
                self._fill_runs_table(rows)
        self._show_story_scope()

    #: the model running again had the control on its last results
    _split_before = False

    def _awaits_rows(self) -> bool:
        """The same model runs again and no run has finished yet."""
        return (self._split_before and self._run_options is not None
                and not len(self._figure_rows[0]))

    def _both_kinds(self) -> bool:
        """The run has mission and non-mission phases."""
        from raptor.api.insight.attribution import model_phases
        found = (self.attribution() or {}).get("phases") or model_phases(
            getattr(self, "_rbd", None)) or []
        return len({bool(phase.get("mission")) for phase in found}) > 1

    def _scope_note(self) -> str:
        """What the chosen phases leave out, in one sentence."""
        from raptor.api.insight import drivers
        attribution = self.attribution() or self._live_attribution
        found = None
        if attribution is not None:
            try:
                found = drivers.scoped(attribution, self._phase_scope)["phase_scope"]
            except (ValueError, drivers.NoAttribution):
                found = None
        if found is None:
            found = phase_scope.facts(self._figure_rows[0], self._phase_scope)
        return chart_i18n.translate_caption(phase_scope.note(found))

    def _sync_phase_bar(self) -> None:
        """Show the Phases control when the run has phases of both kinds,
        with what the choice means for the page on screen."""
        rows = self._figure_rows[0]
        split = phase_scope.has_split(rows)
        old = not split and len(rows) > 0 and self._both_kinds()
        waiting = self._awaits_rows()
        self._phase_bar.setVisible(split or old or waiting)
        if not (split or old or waiting):
            return
        reason = (i18n.tr("This run was made before results were split by "
                          "phase: run it again to choose.") if old else "")
        self._phase_bar.set_reason(reason)
        follows = self._tabs.currentWidget() in (
            self._overview_page, self._drivers_page, self._charts_page)
        chosen = self._phase_scope != phase_scope.ALL
        note = (reason or (i18n.tr(phase_scope_text.ASIDE)
                           if chosen and not follows else
                           "" if waiting and chosen else
                           self._scope_note() if chosen else
                           i18n.tr(phase_scope_text.FOLLOWS)))
        self._phase_bar.show_scope(self._phase_scope, note,
                                   aside=chosen and not follows)

    def _scope_words(self, scope: str | None = None) -> dict[str, str]:
        """The Overview's words for the chosen phases (or `scope`), {} for
        all phases."""
        return {key: i18n.tr(text) for key, text in
                phase_scope_text.OVERVIEW.get(
                    scope or self._phase_scope, {}).items()}

    def _show_story_scope(self) -> None:
        """The Story is about the whole run: not under figures of some of it."""
        whole = self._phase_scope == phase_scope.ALL
        shown = self._story_page.story() is not None
        self._story_page.setVisible(whole)
        self._story_aside.setVisible(not whole and shown)

    def _name_run_columns(self) -> None:
        column = self._scope_words().get("column", "{name}")
        names = [i18n.translate_source(name) for name in
                 ("Availability", "MTBDE", "MDT", "System Failures")]
        self._runs_table.setHeaderLabels(
            [i18n.tr("Run", "Results")]
            + [column.format(name=name) for name in names])
        header = self._runs_table.header()
        for i in range(self._runs_table.columnCount()):
            header.resizeSection(i, max(header.defaultSectionSize(),
                                        header.sectionSizeHint(i)))

    def _run_identity(self) -> str:
        m = self._manifest or {}
        return str(m.get("run_id") or m.get("digest") or id(m))

    def forget_previous_run(self) -> None:
        """A different model (or scope): nothing to compare the next run
        with."""
        self._shown_figures: tuple[str, dict] | None = None
        self._previous_figures: tuple[str, dict] | None = None
        for card in self._cards.values():
            card.set_change("")
        self._clear_change_button.setVisible(False)

    def clear_comparison(self) -> None:
        """Forget the run before; the run on screen stays and becomes what
        the next run is compared with."""
        self._previous_figures = None
        for card in self._cards.values():
            card.set_change("")
        self._clear_change_button.setVisible(False)

    def _show_changes(self, figures: dict, formats: dict) -> None:
        """Say on each card what it was in the run before, over the same
        phases."""
        from raptor.gui.ui import result_change, settings
        self._shown_figures = (self._run_identity(), figures)
        self._change_formats = formats
        previous: tuple[str, dict] | None = getattr(self, "_previous_figures", None)
        before: dict = previous[1] if previous else {}
        if self._phase_scope != phase_scope.ALL:
            before = before.get(self._phase_scope) or {}
            figures = figures.get(self._phase_scope) or {}
        on = settings.get_bool(result_change.SETTING, True)
        for card_key, (key, fmt) in formats.items():
            diff_fmt = (result_change.short_probability
                         if fmt is probability_text else None)
            change = result_change.compare(
                key, before.get(key), figures.get(key), fmt,
                diff_fmt) if on else None
            card = self._cards[card_key]
            if change is None:
                card.set_change("")
            else:
                card.set_change(change.text, change.verdict, change.tooltip)
        self._clear_change_button.setVisible(
            any(card.change_text() for card in self._cards.values()))

    def refresh_changes(self) -> None:
        """Re-apply the Preferences switch to the cards on screen."""
        shown = getattr(self, "_shown_figures", None)
        if shown is not None and self.has_results():
            self._show_changes(shown[1], getattr(self, "_change_formats", {}))

    def has_results(self) -> bool:
        """A result set is on screen (as opposed to the placeholder)."""
        return bool(self._report_data or self._event_logs)

    def run_count(self) -> int:
        """How many runs the result set on screen holds."""
        return len(self._report_data)

    def _compact_report_rows(self) -> list:
        """The per-run scalars without pulling every spooled detail back.

        A live batch is a `RunBatch`: indexing it decodes that run's
        per-element detail from disk. Overview cards, the Story and the
        Advisor read only system-level scalars, so walking the sequence
        would decode every run's details for nothing -- seconds on a large
        batch, and the stall this avoids. Archive restores and tests hand
        in a plain list, which is already compact."""
        rows = self._report_data
        return (rows.compact_rows() if hasattr(rows, "compact_rows")
                else rows)

    def ran_without_event_log(self) -> bool:
        """The results on screen were made with Detailed event log off
        (from the run's own record, not the panel as it is now)."""
        if not self.has_results():
            return False
        record = (self._manifest or {}).get("recording") or {}
        return "event_log" in record and not record["event_log"]

    def results_bundle(self, model_name: str = "", units: str = "", *,
                       long_reports: bool = True):
        """The result set on screen, as the plain bundle the table export
        (and the MCP server) builds its result tables from. None when no
        run has produced results.

        `long_reports` False leaves out the text reports, the capacity
        samples and the event log: the printed report takes none of them
        from here, and building them took seconds and gigabytes."""
        if not self.has_results():
            return None
        from raptor.api.run import _rd_to_dict
        from raptor.api.fixed_costs import fixed_costs_of
        from raptor.api.tables import ResultsBundle
        from raptor.core.run_manifest import stats_start
        return ResultsBundle(
            start_stats=stats_start(getattr(self, "_manifest", None)),
            fixed_costs=fixed_costs_of(getattr(self, "_rbd", None)),
            cost_runs=(self._charts_page.cost_runs()
                       if hasattr(self, "_charts_page") else ()),
            model_name=model_name, num_runs=len(self._report_data),
            units=units, final_lines=list(self._final_lines),
            end_of_run_lines=(list(getattr(self, "_eor_lines", []))
                              if long_reports else []),
            per_run=[_rd_to_dict(rd) for rd in self._report_data
                     if rd is not None],
            capacity_lines=(list(self._stream_lines(
                getattr(self, "_cap_lines", None))) if long_reports else []),
            # passed as held, like the event log below: never a second copy
            cost_lines=((getattr(self, "_cost_lines", None) or [])
                        if long_reports else []),
            # passed as held (an on-disk store is read a run at a time)
            event_logs=([] if not long_reports else self._event_logs
                        if hasattr(self._event_logs, "line_count")
                        else [list(x) if isinstance(x, (list, tuple)) else [str(x)]
                              for x in self._event_logs]),
            attribution=(self._drivers_page.attribution()
                         if hasattr(self, "_drivers_page") else None),
            periods=self._period_summary)

    def run_info(self, rbd, *, model: str = "", file: str = ""):
        """The run information a saved result carries (Run Info sheet,
        report cover): `raptor.api.presentation.run_info` with this result
        set's run count, manifest and time."""
        from raptor.api.presentation import run_info
        return run_info(rbd, model=model, file=file,
                        runs=len(self._report_data),
                        units=getattr(self, "_units", "") or "",
                        run_at=getattr(self, "_run_at", None),
                        manifest=getattr(self, "_manifest", None))

    # ---- `.rbdz` archive --------------------------------------------------

    def run_id(self) -> str | None:
        """Identity of the result set on screen (None: none), the digest an
        archive records as `run_id`; cheap, unlike `archive_payload`."""
        if not self.has_results():
            return None
        from raptor.core.run_manifest import manifest_digest
        manifest = self._manifest or {}
        return manifest_digest(manifest) if manifest else None

    def archive_payload(self, progress=None) -> dict[str, Any] | None:
        """The result files and summary an `.rbdz` save should carry.

        Returns None before a run.  Large sinks are passed as streams (the
        archive writer reads their files), never joined here.

        `progress` is called once per run while the per-run rows are built:
        the status chip estimates the saved size from this payload, and a
        long batch's per-element details take seconds to convert.  The
        estimate pumps through that callback so the window keeps painting.
        """
        if not self.has_results():
            return None
        from raptor.api.run import _rd_to_dict

        def text(value: Any) -> str:
            if value is None:
                return ""
            if hasattr(value, "read_all_lines"):
                lines = value.read_all_lines()
            else:
                lines = list(value)
            return "\n".join(str(x) for x in lines)

        sources: dict[str, Any] = {}
        if self._final_lines:
            sources["final_results.txt"] = text(self._final_lines)
        eor = getattr(self, "_eor_lines", None)
        if eor is not None and (not hasattr(eor, "__len__") or len(eor)):
            sources["end_of_run.txt"] = eor
        if self._event_logs:
            from raptor.core.engine.eventlog import EventLogFileLines
            import time as _time
            # A view of the lines, built a run at a time each time it is read
            # (the save may measure the payload before writing it): the batch's
            # log is never in memory as a whole.
            sources["events.txt"] = EventLogFileLines(
                self._event_logs, self._source_file_name or "model.rbds",
                _time.ctime())
        ao = getattr(self, "_ao_lines", None)
        if ao is not None and (not hasattr(ao, "__len__") or len(ao)):
            sources["availability_plot.txt"] = ao
        for key, attr in (("capacity.txt", "_cap_lines"),
                          ("cost.txt", "_cost_lines")):
            value = getattr(self, attr, None)
            if value is not None and (not hasattr(value, "__len__")
                                      or len(value)):
                sources[key] = value
        run_rows = [rd for rd in self._report_data if rd is not None]
        if run_rows:
            from raptor.api.run import archive_detail
            rows = []
            for rd in run_rows:
                row = _rd_to_dict(rd)
                # The Capacity, Cost and Weak Link pages read objects that
                # the flat figures do not carry; store them so reopening
                # the archive shows the pages as the run did.
                detail = archive_detail(rd)
                if detail:
                    row["archive_detail"] = detail
                # Scalars the pages read directly; `_rd_to_dict` keeps the
                # headline figures, these are the weak-link denominators.
                row["missions_attempted"] = int(
                    getattr(rd, "missions_attempted", 0) or 0)
                for key in ("mission_green_percent", "mission_yellow_percent",
                            "mission_red_percent"):
                    row[key] = getattr(rd, key, None)
                # Encode each run as it is built (and pump between runs):
                # one `json.dumps` of every run was a single unbroken
                # second on a large batch.  The separator matches
                # `json.dumps`'s own list form, so the saved bytes are the
                # same.
                rows.append(json.dumps(row))
                if progress is not None:
                    progress()
            sources["per_run.json"] = "[" + ", ".join(rows) + "]"
        attribution = (self._drivers_page.attribution()
                       if hasattr(self, "_drivers_page") else None)
        if attribution:
            doc = dict(attribution)
            if getattr(self, "_outages", None) is not None:
                doc["outages"] = self._outages
            sources["attribution.json"] = json.dumps(doc)
        from raptor.core.fileio.rbdz import RESULTS_FORMAT_ID, RESULTS_VERSION
        from raptor.core.run_manifest import manifest_digest
        run_manifest = self._manifest or {}
        summary = {
            "format": RESULTS_FORMAT_ID,
            "version": RESULTS_VERSION,
            # What the reviewer's first questions are: which run, and
            # which model it was run against (the archive's own model may
            # have been edited since).
            "run_id": manifest_digest(run_manifest) if run_manifest else None,
            "model_hash": run_manifest.get("model_hash"),
            "model_name": self._source_file_name or "",
            "units": self._units or "",
            "num_runs": len(run_rows),
            "run_at": (self._run_at.isoformat()
                       if getattr(self, "_run_at", None) else None),
            "manifest": run_manifest,
            "has_phases": any(bool(getattr(d, "has_phases", False))
                              for d in run_rows),
        }
        sources["summary.json"] = json.dumps(summary, indent=1)
        return sources

    def set_archive_results(self, files: dict[str, Any],
                            summary: dict[str, Any] | None = None,
                            rbd=None, source_name: str = "",
                            progress=None) -> bool:
        """Put an `.rbdz` archive's saved result set on screen.

        `files` maps archive entry names to extracted paths (or text).
        The per-run rows are restored as lightweight run objects: the
        Overview, Final Results, Event Log and Charts read the same
        fields they read after a live run.  Attribution is applied from
        the archive rather than replaying the event log.

        `progress` is passed to `set_results` (the same stage hook a live
        run uses), and also reports the restore's own passes, so the
        window keeps painting while a large result set is loaded.
        """
        from types import SimpleNamespace
        from raptor.core.fileio.rbdz import ArchivedLines
        from raptor.api.run import restore_archive_detail

        def source(name: str) -> Any:
            value = files.get(name)
            if value is None:
                return None
            return value

        def lines(name: str) -> list[str]:
            value = source(name)
            if value is None:
                return []
            if hasattr(value, "read_all_lines"):
                return value.read_all_lines()
            if hasattr(value, "read_text"):
                try:
                    return value.read_text(encoding="utf-8",
                                           errors="replace").splitlines()
                except OSError:
                    return []
            if isinstance(value, (str, bytes)):
                text = value.decode("utf-8", "replace") if isinstance(value, bytes) else value
                return text.splitlines()
            return list(value)

        def object_lines(name: str) -> Any:
            value = source(name)
            return ArchivedLines(value) if value is not None else []

        def load_json(name: str, fallback):
            value = source(name)
            if value is None:
                return fallback
            if hasattr(value, "read_text"):
                try:
                    return json.loads(value.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    return fallback
            if isinstance(value, (str, bytes)):
                try:
                    return json.loads(value)
                except ValueError:
                    return fallback
            return fallback

        def stage(label: str) -> None:
            if progress is not None:
                progress(label, 1, 1)

        summary = summary if isinstance(summary, dict) else {}
        stage("run details")
        run_rows = load_json("per_run.json", [])
        if not isinstance(run_rows, list):
            run_rows = []
        from raptor.core.fileio.rbdz import RESULTS_VERSION
        try:
            results_version = int(summary.get("version") or 1)
        except (TypeError, ValueError):
            results_version = 1
        # Detail arrived in results schema 2; a shape from a newer build
        # than this one is not guessed at.
        detail_ok = 2 <= results_version <= RESULTS_VERSION
        has_phases = bool(summary.get("has_phases"))
        runs = []
        for index, row in enumerate(run_rows):
            if not isinstance(row, dict):
                continue
            values = {
                "run_number": index + 1,
                "cost": None, "capacity": None, "weak_stats": None,
                "weak_nodes": None, "weak_events": None, "weak_hiers": None,
                "has_phases": has_phases, "rcond_assigned": False,
                "mission_green_percent": None,
                "mission_yellow_percent": None,
                "mission_red_percent": None,
                "dependability": row.get("dependability"),
                "green_percent": row.get("green_percent"),
                "yellow_percent": row.get("yellow_percent"),
                "red_percent": row.get("red_percent"),
                "ending_sim_time": row.get("ending_sim_time") or 0.0,
                "missions_attempted": row.get("missions_attempted") or 0,
            }
            values.update({k: v for k, v in row.items()
                           if k != "archive_detail"})
            if detail_ok:
                for key, value in restore_archive_detail(
                        row.get("archive_detail") or {}).items():
                    values[key] = value
            runs.append(SimpleNamespace(**values))

        stage("event log split")
        event_logs = self._archived_event_logs(
            source("events.txt"),
            lines("events.txt")
            if not _is_file(source("events.txt")) else None,
            tick=lambda: stage("event log split"))

        attribution = load_json("attribution.json", None)
        if not isinstance(attribution, dict):
            attribution = None
        units = str(summary.get("units") or "")
        run_at = None
        raw_run_at = summary.get("run_at")
        if isinstance(raw_run_at, str) and raw_run_at:
            from datetime import datetime
            try:
                run_at = datetime.fromisoformat(raw_run_at)
            except ValueError:
                run_at = None
        # Only `summary.manifest` is the RUN manifest the result pages
        # expect; the archive's own manifest is format metadata, not a run.
        run_manifest = summary.get("manifest")
        self.set_results(
            event_logs, object_lines("end_of_run.txt"),
            lines("final_results.txt"), report_data=runs, units=units,
            notes=[], ao_lines=object_lines("availability_plot.txt"),
            cap_lines=object_lines("capacity.txt"),
            cost_lines=object_lines("cost.txt"),
            manifest=run_manifest if isinstance(run_manifest, dict) else None,
            importance=None, rbd=rbd, attribution=attribution,
            run_at=run_at, progress=progress)
        # A new save must not repeat the folders in older results.
        from raptor.core.fileio.result_entries import name_only
        self._source_file_name = name_only(str(summary.get("model_name") or ""))
        self._archive_source = source_name or self._source_file_name
        self._refresh_scope_banner()
        return bool(runs or event_logs)

    @staticmethod
    def _archived_event_logs(value: Any, text: list[str] | None,
                             tick=None) -> Any:
        """A saved `events.txt` split back into runs, into an on-disk
        `EventLogStore` (read a line at a time when it is a file, so opening
        a file with a large saved log does not hold it in memory).

        The file starts with a three-line title header; the per-run logs
        start at the first Begin_Run marker. The header is dropped so run 1
        is the user's run 1, not a header-only log. A file without a marker
        is kept as one run. `tick` is called periodically while a large log
        is scanned, so the GUI can paint and pump its progress bar.
        """
        from raptor.core.event_log_store import EventLogStore

        def file_lines():
            path = getattr(value, "path", None) or value
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    yield line.rstrip("\r\n")
        source = file_lines() if text is None else iter(text)
        store = EventLogStore()
        before: list[str] = []
        run: list[str] | None = None
        for seen, line in enumerate(source, 1):
            if re.search(r"Begin_Run_\d+", line):
                if run is not None:
                    store.append(run)
                run = [line]
            elif run is None:
                before.append(line)
            else:
                run.append(line)
            if tick is not None and not seen % 20000:
                tick()
        if run is not None:
            store.append(run)
        elif before:
            store.append(before)
        if not store.has_lines:
            store.close()
            return []
        return store

    # ---- Drivers (downtime attribution) -----------------------------------
    #: Above this many event-log lines the attribution waits until the tab
    #: is opened, so a large run's results appear without the extra pass.
    DRIVERS_EAGER_LINES = 200_000

    def _on_tab_shown_for_drivers(self, index: int) -> None:
        self._show_live_tables()
        if self._drivers_stale and self._tabs.widget(index) is self._drivers_page:
            self._refresh_drivers()

    def attribution(self) -> dict | None:
        """The attribution on screen, or None before it has been worked out."""
        page = getattr(self, "_drivers_page", None)
        return page.attribution() if page is not None else None

    def _clear_drivers(self) -> None:
        """Forget the drivers on screen (no log, deferred, or failed).

        Clears the outage timeline and the period summary too: the Story
        and the Charts read all three, and a new result set must never be
        shown with the previous one's drivers.
        """
        self._outages = None
        self._period_summary = None
        self._drivers_page.set_attribution(None)
        self._drivers_page.set_periods(None)

    def _refresh_drivers(self) -> None:
        """Work out what caused the downtime from this result set's event logs."""
        self._drivers_stale = False
        # never export a previous result set's periods with this one
        self._period_summary = None
        ready = self._precomputed_attribution
        if ready is not None:
            # Worked out by the run itself: apply it, never replay.
            self._precomputed_attribution = None
            self._apply_attribution(ready)
            return
        # The batch's logs may be an on-disk `EventLogStore`: read one run
        # (the first with lines) to check them, never all of them at once.
        from raptor.core.event_log_store import nonempty_runs, total_lines
        raw_logs = self._event_logs or []
        first = next(nonempty_runs(raw_logs), None)
        if not first or not any(hasattr(line, "type") for line in first[:50]):
            self._clear_drivers()
            return
        del first
        from raptor.api.insight.attribution import attribute_batch
        from raptor.api.progress import Cancelled
        big = total_lines(raw_logs) > self.DRIVERS_EAGER_LINES

        progress = None
        if big:
            from PySide6.QtWidgets import QProgressDialog
            progress = QProgressDialog(
                "Working out what caused the downtime…", "Cancel",
                0, max(1, len(raw_logs)), self)
            progress.setWindowTitle("Downtime drivers")
            progress.setWindowModality(Qt.WindowModality.WindowModal)
            progress.setMinimumDuration(0)
            progress.setAutoClose(False)
            progress.setAutoReset(False)
            progress.show()
            QApplication.processEvents()

        def show(p) -> None:
            if progress is None:
                return
            if progress.wasCanceled():
                raise Cancelled()
            if p.total:
                progress.setMaximum(int(p.total))
            progress.setValue(int(p.done))
            progress.setLabelText(p.text() + " runs…")
            if p.done % 10 == 0 or p.done == p.total:
                QApplication.processEvents()

        if big:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            from raptor.core.run_manifest import stats_start
            start = stats_start(self._manifest)
            rbd = getattr(self, "_rbd", None)
            attribution = attribute_batch(
                # Pass the unfiltered logs: capacity tracks are paired by
                # run position, so filtering empty logs here shifts them.
                rbd, raw_logs, start_stats=start,
                capacity_lines=getattr(self, "_cap_lines", None),
                units=getattr(self, "_units", ""), progress=show)
        except Cancelled:
            # Cancelling the extra pass must not lose the results. Say so
            # instead of showing the "turn the event log on" prompt: the
            # log is there, this pass was declined.
            self._outages = None
            self._period_summary = None
            self._drivers_page.set_unavailable(CANCELLED_TEXT)
            self._drivers_page.set_periods(None)
            self._drivers_stale = True
            return
        except Exception:  # noqa: BLE001 - a view must never break showing results
            import logging
            logging.getLogger(__name__).exception("downtime attribution failed")
            self._clear_drivers()
            return
        finally:
            if progress is not None:
                progress.close()
                progress.deleteLater()
            if big:
                QApplication.restoreOverrideCursor()
        if attribution is None:
            self._clear_drivers()
            return
        self._apply_attribution(attribution)

    def note_drivers_cancelled(self) -> None:
        """Say the drivers pass was cancelled, not that the log is missing."""
        self._outages = None
        self._period_summary = None
        self._drivers_page.set_unavailable(CANCELLED_TEXT)
        self._drivers_page.set_periods(None)
        self._drivers_stale = True

    def _apply_attribution(self, attribution: dict) -> None:
        """Put a finished attribution (computed or supplied by the run) on
        every surface that reads it."""
        attribution = dict(attribution)
        attribution.setdefault("units", getattr(self, "_units", "") or "")
        outages = attribution.pop("outages", None)
        # the run-to-run state ribbon draws from the outage timeline
        self._outages = outages
        self._drivers_page.set_attribution(attribution)
        prepared = getattr(self, "_prepared", None)
        # Without them in `prepared`, the batch had no attribution yet.
        self._period_summary = (
            prepared.periods if prepared is not None and prepared.periods
            else self._yearly(outages))
        self._drivers_page.set_periods(self._period_summary)
        self._refresh_story()
        self._refresh_charts()
        # The Drivers page fills itself after the run, outside the window's
        # first pass (it may also be the lazy path, opened long after).
        i18n.translate_widgets(self._drivers_page)

    def _yearly(self, outages: dict | None) -> dict | None:
        """Availability (and, with capacity analysis, delivered
        capacity fraction) year by year, or by equal lengths of the run when the
        model's unit is not time.  Built by the same function the API uses."""
        from raptor.api.insight.periods import default_spec, period_summary
        spec = default_spec(self._units, outages) if outages else None
        if outages is None or spec is None:
            return None
        from raptor.api.series import parse_capacity_runs
        attribution = (self._drivers_page.attribution()
                       if hasattr(self, "_drivers_page") else None) or {}
        generated = float((attribution.get("capacity") or {}).get("generated") or 0.0)
        sinks = None
        if generated > 0:
            lines = list(self._stream_lines(getattr(self, "_cap_lines", None)))
            sinks = parse_capacity_runs("\n".join(lines)) if lines else None
        return period_summary(outages, spec,
                              capacity_runs=sinks, generated=generated,
                              rows=True, units=self._units)

    def _schedule_drivers(self) -> None:
        if self._precomputed_attribution is not None:
            self._refresh_drivers()
            return
        from raptor.core.event_log_store import total_lines
        lines = total_lines(self._event_logs)
        showing = self._tabs.currentWidget() is self._drivers_page
        if showing or lines <= self.DRIVERS_EAGER_LINES:
            self._refresh_drivers()
        else:
            # Deferred: drop the previous run's drivers now, so the Story
            # and the Charts cannot read them for this result set.
            self._clear_drivers()
            self._drivers_stale = True

    @property
    def target(self) -> float | None:
        """The target line set on the Charts page (a fraction), or None."""
        return self._target

    def set_target(self, value: float | None) -> None:
        """A target for the charts and the Story verdict, saved with the
        model. The model's numbers and its results do not change."""
        self._target = value if value and 0.0 < value <= 1.0 else None
        if hasattr(self, "_charts_page"):
            self._charts_page.set_target(self._target)
        self._drivers_page.set_target(self._target)
        self._refresh_story()
        self.targets_changed.emit(self._target, self._capacity_target)

    def set_capacity_target(self, value: float | None) -> None:
        """The delivered capacity fraction target, saved with the model."""
        self._capacity_target = value if value and 0.0 < value <= 1.0 else None
        if hasattr(self, "_charts_page"):
            self._charts_page.set_capacity_target(self._capacity_target)
        self._refresh_story()
        self.targets_changed.emit(self._target, self._capacity_target)

    def set_targets(self, targets: dict | None) -> None:
        """Apply the model's saved targets on load (no change signal)."""
        raw = targets or {}
        target = raw.get("availability")
        capacity = raw.get("capacity")
        self._target = (float(target) if isinstance(target, (int, float))
                        and not isinstance(target, bool) and 0 < target <= 1
                        else None)
        self._capacity_target = (
            float(capacity) if isinstance(capacity, (int, float))
            and not isinstance(capacity, bool) and 0 < capacity <= 1 else None)
        if hasattr(self, "_charts_page"):
            self._charts_page.set_target(self._target)
            self._charts_page.set_capacity_target(self._capacity_target)
        self._drivers_page.set_target(self._target)
        self._refresh_story()

    @property
    def targets(self) -> dict[str, float]:
        """The targets to save in the model (empty when both are cleared)."""
        out: dict[str, float] = {}
        if self._target is not None:
            out["availability"] = float(self._target)
        if self._capacity_target is not None:
            out["capacity"] = float(self._capacity_target)
        return out

    def set_stop_when(self, setting: dict) -> None:
        """The model's *Stop early when*, wherever it was changed."""
        if setting != self._stop_when.setting():
            self._stop_when.show_setting(setting)
        elif setting == self._stop_when_said:
            return
        # changed in this row itself, the row already holds the setting: only
        # the figures beside it are of the old one (#717)
        self._stop_when_said = dict(setting)
        self._show_margins()
        self._show_precision()

    #: the setting the margins and the precision line were last written for
    _stop_when_said: dict | None = None

    #: per card: its key, its mean and standard error, how to write them
    _margins: list[tuple[str, Any, Any]] = []

    def _show_margins(self) -> None:
        """"± 0.0004 (95 %)" on each card: half the confidence interval of
        the mean. None where every run gave the same or too few gave any."""
        from raptor.api.scenarios.stopping import t_critical
        level = self._stop_when.setting()["confidence"]
        for key, found, write in self._margins:
            half = (t_critical(found.runs - 1, level) * found.sem
                    if found is not None and found.runs > 1 else 0.0)
            self._cards[key].set_margin(
                f"± {write(half)} ({100 * level:.0f} %)" if half else "")

    #: the runs whose precision the Overview shows, and the runs asked for
    _precision_rows: tuple[Any, int] = ((), 0)

    def _show_precision(self) -> None:
        """How precise the figures on the page are, by the measure and the
        confidence chosen."""
        from raptor.api.scenarios import reached
        from raptor.gui.widgets.stop_when import (
            more_trials, precision_of, precision_words)
        rows, total = self._precision_rows
        if len(rows) < 2:
            self._stop_when.show_status("")
            return
        setting = self._stop_when.setting()
        now = reached(rows, precision_of(setting))
        text = precision_words(now, setting, total)
        ended = {} if total else (self._manifest or {}).get("ended_early") or {}
        if ended:
            text = i18n.tr("Ended early: {runs} of {asked} trials were enough.").format(
                runs=f"{ended['runs']:,}", asked=f"{ended['asked']:,}") + " " + text
        more = 0
        if not (total or ended or now.met) and setting["on"]:
            text = i18n.tr("Target not reached.") + " " + text
            more = more_trials(now.runs_needed or 0)
            if more:
                text += " " + i18n.tr("It needs about {n} runs in all.").format(
                    n=f"{more:,}")
        if self._phase_scope != phase_scope.ALL:
            text = i18n.tr(phase_scope_text.PRECISION_ALL) + " " + text
        self._stop_when.show_status(text, int(ended.get("runs", 0)), more)

    def set_requested_runs(self, requested: int | None, why: str = "") -> None:
        """A batch stopped before its end: how many runs were asked for and
        why it stopped, so the Story does not present it as complete."""
        self._requested_runs = (requested, why) if requested else None
        self._refresh_story()

    def clear(self, keep_chart_state=False):
        """Reset every result surface to the pre-run placeholder state.

        `keep_chart_state` is for a re-run of the SAME model: the Charts
        baseline and the explicit compare picks are the user's reference
        for "what changed", so they survive the wipe. Opening, closing or
        otherwise replacing the model calls this without it."""
        if not keep_chart_state:
            self._want_failed_runs = False
        self._requested_runs = None
        self._manifest = None
        self._live_tables_due = self._live_tables = None
        self._rbd = None
        self._period_summary = None
        self._archive_source = ""
        self._outages = None
        self._chart_hierarchy = 0
        self._run_options = None
        self._show_placeholder_text()
        self._drivers_page.set_running(False)
        if hasattr(self, "_story_page"):
            self._story_page.set_story(None)
        self._event_logs = []
        self._drivers_stale = False
        self._drivers_page.set_attribution(None)
        self._precomputed_attribution = None
        self._clear_drivers()
        self._report_data = []
        self._importance = None
        self._importance_metric = "Availability"
        self._importance_metric_chosen = False
        self._final_lines = []
        self._eor_lines = []
        # Plot data belongs to the cleared result set. Leaving it behind
        # let Graphs show an old run's curve under the "No results"
        # placeholder, and left the run selector enabled with zero runs.
        self._ao_lines = []
        self._cap_lines = []
        self._cost_lines = []
        self._forget_live_text()
        self._live_overview_next = 0.0
        self._live_overview_runs = -1
        self._live_attribution = None
        self._split_before = keep_chart_state and (
            self._split_before or phase_scope.has_split(self._figure_rows[0]))
        self._figure_rows = ((), False)
        if not keep_chart_state:
            self.set_phase_scope(phase_scope.ALL)
        self._phase_bar.hide()
        self._precision_rows = ((), 0)
        self._show_precision()
        self._set_failed_runs([], 0)
        self._run_selector.clear()
        self._log_model.clear()
        if hasattr(self, "_log_disabled_label"):
            self._log_disabled_label.setVisible(False)
            self._log_tree.setVisible(True)
        self._runs_table.clear()
        # Removing tabs emits currentChanged; without the lock, teardown
        # records whichever tab happens to be last (Advanced) and every
        # rerun lands there instead of restoring the user's tab.
        self._tab_memory_lock = True
        try:
            while self._details_tabs.count():
                w = self._details_tabs.widget(0)
                self._details_tabs.removeTab(0)
                req(w).deleteLater()
        finally:
            self._tab_memory_lock = False
        self._detail_tables.clear()
        self._summary_sentence.setText("")
        for card in self._cards.values():
            card.set_value("—")
            card.set_change("")
        # `_shown_figures` is kept: the next run on this model is compared
        # with it, including after "Discard results & edit".
        for view in self._raw_views.values():
            view.clear()
        # The raw tabs' backing sources belong to the cleared result set;
        # leaving them here let Save Raw Report export a previous batch
        # from an empty-looking dock (and kept its stream alive).
        self._raw_sources = {}
        if hasattr(self, "_charts_page"):
            self._charts_page.set_series([], [])
            if not keep_chart_state:
                self._charts_page.set_compare([])
                self._charts_page.set_baseline(None)
            self._charts_page.set_inputs()
            self._charts_page.set_note("")
            self._sync_preview_notes()
        self._tabs.hide()
        self._placeholder.show()
        self._refresh_scope_banner()
        self.contents_changed.emit()

    def set_results(self, event_logs, end_of_run_lines, final_results_lines,
                    report_data=None, units: str | None = None, notes=None,
                    ao_lines: list[str] | None = None,
                    cap_lines: list[str] | None = None,
                    cost_lines: list[str] | None = None,
                    manifest: dict | None = None,
                    importance: dict | None = None,
                    rbd=None,
                    progress=None,
                    attribution: dict | None = None,
                    run_at=None, prepared=None):
        # The Charts page hears of this result set several times below (the
        # attribution, the overview, the recorded plots): its chart list is
        # rebuilt once, at the end, not once per setter.
        page = getattr(self, "_charts_page", None)
        deferred = (page.deferred_rebuild() if page is not None
                    else contextlib.nullcontext())
        with deferred:
            self._set_results(
                event_logs, end_of_run_lines, final_results_lines,
                report_data=report_data, units=units, notes=notes,
                ao_lines=ao_lines, cap_lines=cap_lines, cost_lines=cost_lines,
                manifest=manifest, importance=importance, rbd=rbd,
                progress=progress, attribution=attribution, run_at=run_at,
                prepared=prepared)
        self._sync_preview_notes()

    def _set_results(self, event_logs, end_of_run_lines, final_results_lines,
                     report_data=None, units: str | None = None, notes=None,
                     ao_lines: list[str] | None = None,
                     cap_lines: list[str] | None = None,
                     cost_lines: list[str] | None = None,
                     manifest: dict | None = None,
                     importance: dict | None = None,
                     rbd=None,
                     progress=None,
                     attribution: dict | None = None,
                     run_at=None, prepared=None):
        # The run manifest travels WITH the results, so a result set can
        # say what it is without trusting a model file that may since
        # have been edited. It also means changing a run setting (trial
        # count, run length, which analyses ran) does not retroactively
        # invalidate results already on screen -- the model hash in the
        # manifest covers engineering content only.
        self._archive_source = ""
        self._live_tables_due = self._live_tables = None
        #: the recorded plots, when the batch's own thread has read them
        self._prepared = prepared
        self._manifest = dict(manifest) if manifest else None
        # The batch is no longer "running": the Drivers page may show its
        # real result (or the genuine "turn the log on" prompt) again.
        self.set_running(None)
        #: An attribution that travels with the results (a run that worked it
        #: out up front, or an `.rbdz` that stored it) replaces the replay.
        self._precomputed_attribution = (
            dict(attribution) if attribution else None)
        # The run on screen until now becomes "the run before" -- unless
        # this is the same run again (importance variants populate twice).
        shown = getattr(self, "_shown_figures", None)
        if shown is not None and shown[0] != self._run_identity():
            self._previous_figures = shown
        #: The model as it was run, for features that need its structure
        #: (the lost-capacity split asks the Failure Effects machinery).
        self._rbd = rbd
        self._refresh_scope_banner()
        from datetime import datetime
        # A live run is "now"; an archive passes the time it was run, so the
        # Story, Charts and Run Info say when that run happened.
        self._run_at = run_at or datetime.now()
        self._forget_live_text()
        self._event_logs = event_logs
        # Keep a RunBatch as it is: `list(...)` would load every run's
        # spooled per-element detail, the memory this dock is built to avoid.
        self._report_data = (report_data if hasattr(report_data, "compact_rows")
                             else list(report_data or []))
        # The importance analysis belongs to a run, not to the model, so it
        # travels with the results like the manifest does.
        self._importance = importance
        self._final_lines = final_results_lines
        # Keep the caller's object, not a copy: it may be a disk-backed
        # `ResultStream` holding an O(runs x elements) End-of-Run report.
        # `list(...)` here would pull the whole report back into RAM and
        # undo the streaming this dock is built to accept. Readers that
        # genuinely need every line (Export Tables) materialise it
        # themselves, on demand.
        self._eor_lines = end_of_run_lines if end_of_run_lines is not None else []
        # Ao-sink rows from the engine (Raptor 7 availability graphs)
        # and capacity-sink rows (Raptor 7 flow plot); empty when the caller
        # didn't request sampling or the model lacks the analysis. May be
        # plain lists (tests) or disk-backed ResultStreams (Files &
        # Reports opt-in) — read lazily, never materialised in RAM here.
        self._ao_lines = ao_lines if ao_lines is not None else []
        # Keep the last chosen metric across re-populations; reset only when
        # the new run has no such metric (handled in `_build_importance_page`).
        self._default_importance_metric()
        self._cap_lines = cap_lines if cap_lines is not None else []
        # Real capacity data arrived: the plot mode is available again
        # even if the model flag lookup missed it (Files & Reports).
        if self._cap_lines and len(self._cap_lines) > 0:
            self.set_capacity_available(True)
        # Interim Cost Report rows, present when the
        # caller requested cost sampling and the model has cost analysis.
        # May be a disk-backed ResultStream (Files & Reports opt-in): the
        # Raw view shows at most a bounded slice so a long simulation
        # can't blow up the text widget.
        self._cost_lines = cost_lines if cost_lines is not None else []
        # Censoring/sampling notes from the report builder (Raptor 7
       #shows these in its Final_Results dialog labels), plus any
        # GUI-appended run notes (safety-bound warning).
        self._notes = list(notes or [])
        # The model's own time unit (SYSTEM_DATA "Units" column) -- appended
        # to every TIME quantity shown; percentages and counts never get it.
        self._units = (units or "").strip()
        self._schedule_drivers()

        def stage(label: str, done: int, total: int) -> None:
            if progress is not None:
                progress(label, done, total)

        # A live refresh (baseline results replaced by the same run plus
        # its Importance data) must not move the reader: remember every
        # selectable view and its scroll offset, then put them back once
        # the rebuilt pages exist.
        previous_tab = None
        previous_scroll = 0
        cur_index = self._details_tabs.currentIndex()
        if cur_index >= 0:
            previous_tab = self._details_tabs.tabText(cur_index)
            current_page = self._details_tabs.widget(cur_index)
            if isinstance(current_page, QScrollArea):
                previous_scroll = current_page.verticalScrollBar().value()
        previous_run = self._selected_run()
        previous_log_scroll = self._log_tree.verticalScrollBar().value()
        previous_raw_tab = self._raw_tabs.currentIndex()
        previous_raw_scroll = 0
        raw_page = self._raw_tabs.widget(previous_raw_tab)
        if isinstance(raw_page, QPlainTextEdit):
            previous_raw_scroll = raw_page.verticalScrollBar().value()

        stage("overview", 1, 6)
        self._populate_overview()
        stage("detail tables", 2, 6)
        self._populate_details(final_results_lines)
        stage("level filter", 3, 6)
        self._apply_level_filter()
        self._restore_details_view(previous_tab, previous_scroll)
        stage("graphs", 4, 6)
        self._update_graphs(prepared)
        stage("raw report", 5, 6)
        self._populate_raw(end_of_run_lines, final_results_lines)
        self._restore_raw_view(previous_raw_tab, previous_raw_scroll)
        # Interim Cost tab only earns its place when there IS interim
        # cost text (models without cost analysis stay uncluttered).
        cost_src = getattr(self, "_cost_lines", None)
        count = getattr(cost_src, "count", None)
        cost_total = count if isinstance(count, int) else 0
        if not cost_total and cost_src is not None:
            try:
                cost_total = len(cost_src)
            except TypeError:
                cost_total = 0
        has_cost = cost_total > 0
        idx = self._raw_tabs.indexOf(self._interim_cost_view)
        self._raw_tabs.setTabVisible(idx, has_cost)
        if has_cost:
            # The interim report can be gigabytes. Read only the preview
            # slice: read_all_lines() (used here before) built the whole
            # file and then copied it again, which was the 6 GB transient
            # at the end of a cost-plot run.
            reader = getattr(cost_src, "read_preview", None)
            if callable(reader):
                shown = reader(self._MAX_PARSE_ROWS, 16_000_000)
            else:
                shown = (list(cost_src[:self._MAX_PARSE_ROWS])
                         if cost_src is not None else [])
            text = "\n".join(shown)
            if len(shown) < cost_total:
                text += (f"\n\n… ({cost_total:,} rows total — use the "
                         f"engine-side rpt_interim_cost export for the "
                         f"full set)")
            self._interim_cost_view.setPlainText(text)

        self._find_failed_runs()
        self._fill_run_selector()

        # Event Log tab: explain an empty tab when the run(s) carried no
        # event log (Files & Reports toggle off).
        from raptor.core.event_log_store import has_lines
        has_logs = has_lines(event_logs)
        self._log_disabled_label.setVisible(not has_logs)
        self._log_tree.setVisible(has_logs)
        dropped = int(getattr(event_logs, "dropped_runs", 0) or 0)
        kept = int(getattr(event_logs, "kept_runs", 0) or 0)
        note = getattr(self, "_log_kept_note", None)
        if note is not None:
            note.setText(
                f"The full event log was kept for the first {kept:,} runs; "
                f"{dropped:,} later runs were not stored. Every run still "
                "drove the downtime analysis. Raise Run ▸ Recording ▸ Keep "
                "full log for first to keep more."
                if dropped else "")
            note.setVisible(bool(dropped))

        self._placeholder.hide()
        self._tabs.show()
        stage("event log", 6, 6)
        if event_logs:
            self._select_run(previous_run)
            if previous_log_scroll:
                QTimer.singleShot(
                    0, lambda v=previous_log_scroll: self._set_scroll(
                        self._log_tree, v))
        self._update_log_empty_state()
        self._refresh_theme()
        # Every result page above was built after the window's first
        # translation pass, so its static labels, headers and accessible
        # names are still English: translate the dock once, now that it
        # is complete.
        i18n.translate_widgets(self)
        self.contents_changed.emit()

    def _default_importance_metric(self) -> None:
        """Rank on the run's default metric until the reader picks one.

        A capacity model opens on delivered capacity fraction (see
        `raptor.api.importance.default_metric`); a metric the reader chose
        stays chosen across re-populations."""
        if getattr(self, "_importance_metric_chosen", False) and hasattr(
                self, "_importance_metric"):
            return
        from raptor.api.importance import default_metric
        self._importance_metric = default_metric(
            (getattr(self, "_importance", None) or {}).get("metrics"))

    def set_importance(self, importance: dict | None) -> None:
        """Replace only the Importance page on an already-populated result set.

        A run with importance measures presents its baseline first, then
        completes the same run with the measures. Rebuilding every table,
        graph and raw view for that second step costs a full report parse
        on a large model and moves the reader. Only the Importance tab can
        have changed, so touch only that tab.
        """
        self._importance = importance
        self._default_importance_metric()
        idx = next((i for i in range(self._details_tabs.count())
                    if self._details_tabs.tabText(i) == "Importance"), -1)
        if idx >= 0:
            page = self._details_tabs.widget(idx)
            self._details_tabs.removeTab(idx)
            req(page).deleteLater()
        if importance:
            page = self._build_importance_page()
            self._details_tabs.addTab(self._scroll_wrap(page), "Importance")
        self._sync_tables_nav()
        self._update_hier_filter_visibility()
        self._refresh_theme()
        # the Charts page's importance quadrant reads the same measures: it
        # stayed greyed out ("Needs importance measures") after they came
        self._refresh_charts()
        i18n.translate_widgets(self)     # the new page was built just now
        self.contents_changed.emit()

    # ------------------------------------------------------------------
    # Overview
    # ------------------------------------------------------------------

    def refresh_overview_metric(self) -> None:
        """Re-run the Overview card computation against the already-held
        report data, for a live Analysis Type swap: `set_weak_settings`
        only stores the new `_weak_anal_type` and does not itself repaint
        anything, so this refreshes the Availability/Dependability card
        without waiting for the next simulation run. A no-op before any
        run (`_populate_overview` exits early with no `_report_data`)."""
        self._populate_overview()

    def set_replace_hint(self, on: bool) -> None:
        """The open file saves its results (its "Save results in this file"
        setting is on): the saved-results banner then says a new run and a
        Save replace them."""
        on = bool(on)
        if on != getattr(self, "_replace_hint", False):
            self._replace_hint = on
            self._refresh_scope_banner()

    def _refresh_scope_banner(self) -> None:
        """State, in the dock itself, when the numbers are an isolated
        hierarchy run, a saved result set rather than a live run, or a run
        with elements out of service."""
        banner = getattr(self, "_scope_banner", None)
        if banner is None:
            return
        self._show_scope(banner)
        out = (getattr(self, "_manifest", None) or {}).get("out_of_service")
        if out:
            # above every tab: only the Summary table's notes said it (#721)
            from html import escape
            from raptor.gui.out_of_service_text import note_text
            text = escape(note_text(str(out)))
            banner.setText(f"{banner.text()}<br>{text}" if banner.text() else text)
            banner.setVisible(True)

    def _show_scope(self, banner: QLabel) -> None:
        iso = (getattr(self, "_manifest", None) or {}).get("isolation")
        archive = getattr(self, "_archive_source", "")
        if not iso:
            if archive:
                from html import escape
                text = (f"<b>Saved results from "
                        f"{escape(str(archive))}.</b> Read-only snapshot: "
                        "edits to the model do not update these numbers.")
                if getattr(self, "_replace_hint", False):
                    text += " Run again and Save to replace them."
                banner.setText(text)
                banner.setToolTip(
                    "The archive carries the model and run settings it was "
                    "made with.")
                banner.setVisible(True)
            else:
                banner.clear()
                banner.setToolTip("")
                banner.setVisible(False)
            return
        from html import escape
        name = escape(str(iso.get("hierarchy") or "hierarchy"))
        text = escape(str(iso.get("banner")
                           or f"Isolated run of {name}"))
        banner.setText(
            f"<b>{text}.</b> These results describe <b>{name}</b> alone; "
            "its input is assumed always available. Summary, tables, Weak "
            "Links, Capacity, Cost and importance are scoped to this "
            "hierarchy.")
        treatments = iso.get("treatments") or {}
        tips = [f"dependencies: {treatments.get('deps', '?')}",
                f"pools/resources: {treatments.get('pools', '?')}",
                f"random streams: {treatments.get('streams', '?')}"]
        for note in iso.get("notes") or []:
            tips.append(str(note))
        for hazard in iso.get("hazards") or []:
            if hazard.get("effect") and hazard.get("effect") != "information":
                tips.append(
                    f"{hazard.get('kind')}: "
                    f"{', '.join(hazard.get('elements') or [])} -> "
                    f"{hazard.get('treatment')} ({hazard.get('effect')})")
        banner.setToolTip("\n".join(tips))
        banner.setVisible(True)

    def _refresh_manifest_line(self) -> None:
        """One line saying what this result set IS, from its manifest.

        The design spec's review checklist asks "can you determine
        selection, phase, scenario and result set at a glance?"
        (the internal UI strategy notes) and its principle is that
        "simulation is an experiment, not an animation" -- a
        result that does not say which settings produced it is an
        animation with numbers attached. The model hash is shown because
        it is what lets a reader tell whether these numbers still
        describe the model in front of them."""
        m = getattr(self, "_manifest", None)
        lbl = getattr(self, "_manifest_label", None)
        if lbl is None:
            return
        if not m:
            lbl.setText("No run manifest — settings for this result "
                        "set were not recorded.")
            lbl.setToolTip("")
            lbl.setVisible(True)
            return
        bits = []
        if m.get("trials"):
            trials = int(m["trials"])
            if trials == 1:
                bits.append(i18n.tr("{n:,} trial").format(n=trials))
            else:
                bits.append(i18n.tr("{n:,} trials").format(n=trials))
        if m.get("ended_early"):
            bits.append(i18n.tr("ended early after {n}").format(
                n=f"{m['ended_early']['runs']:,}"))
        if m.get("termination_type"):
            cond = m.get("term_condition")
            if isinstance(cond, (int, float)):
                bits.append(i18n.tr("stop: {what} at {value}").format(
                    what=_stop_word(m["termination_type"]), value=f"{cond:g}"))
            else:
                bits.append(i18n.tr("stop: {what}").format(
                    what=_stop_word(m["termination_type"])))
        if m.get("analyses"):
            bits.append(i18n.tr("analyses: {what}").format(
                what=", ".join(
                    i18n.translate_source(str(a).replace("_", " "))
                    for a in m["analyses"])))
        if m.get("streams"):
            # one core and several give different, equally valid numbers;
            # the manifest stores "sequential"/"independent" instead.
            streams = m["streams"]
            if streams == "sequential":
                bits.append(i18n.tr("sequential streams"))
            elif streams == "parallel":
                bits.append(i18n.tr("parallel streams"))
            else:
                bits.append(i18n.tr("{count} streams").format(count=streams))
        if m.get("seed"):
            bits.append(i18n.tr("seed {seed}").format(seed=m["seed"]))
        record = m.get("recording") or {}
        if record:
            on = [k for k in ("event_log", "ao_plot", "capacity_plot",
                              "cost_plot") if record.get(k)]
            if on:
                from raptor.core.run_experiment import RECORDING_FIELDS
                names = {row[0]: row[1] for row in RECORDING_FIELDS}
                bits.append(i18n.tr("recorded: {what}").format(
                    what=", ".join(
                        i18n.tr(names.get(str(k), str(k))) for k in on)))
        line = "  ·  ".join(bits) if bits else i18n.tr("run settings recorded")
        if m.get("model_hash"):
            if m.get("digest"):
                line += i18n.tr("   (model {model}, run {run})").format(
                    model=m["model_hash"], run=m["digest"])
            else:
                line += i18n.tr("   (model {model})").format(
                    model=m["model_hash"])
        lbl.setText(line)
        lbl.setVisible(True)
        tip = [i18n.tr("model: {name}").format(
            name=m.get('model_name', '?'))]
        if m.get("engine_version"):
            tip.append(i18n.tr("engine: {version}").format(
                version=m['engine_version']))
        if m.get("seed_strategy"):
            tip.append(i18n.tr("seeds: {strategy}").format(
                strategy=i18n.translate_source(m['seed_strategy'])))
        if m.get("streams"):
            from raptor.api.run import streams_note
            tip.append(i18n.translate_source(streams_note(m)))
        lbl.setToolTip("\n".join(tip))

    def _refresh_charts(self, partial=None) -> None:
        """Rebuild the Charts tab from the held results (WP-2.5), or from
        `partial` (a `PartialResults`: the runs of a batch still running)."""
        page = getattr(self, "_charts_page", None)
        if page is None:
            return
        try:
            if partial is not None:
                per_run = partial.per_run
                report_data = partial.report_data
                attribution = partial.attribution
                importance = None
                # Year-by-year windows come from the attribution's outage
                # record: the runs finished so far can draw them, as the
                # final set does (the capacity series is the live one,
                # parsed by `_update_graphs` before this call).
                periods = self._partial_periods(partial)
                rbd = partial.rbd
                units = partial.units
                manifest: dict = {}
                drivers = "ready"
                run_options = dict(
                    getattr(partial, "run_options", None)
                    or self._run_options or {})
            else:
                from raptor.api.run import _rd_to_dict
                run_options = None
                from raptor.api.run import RunRows
                per_run = (RunRows(self._report_data)  # type: ignore[arg-type]
                           if hasattr(self._report_data, "compact_rows")
                           else [_rd_to_dict(rd) for rd in self._report_data])
                report_data = self._report_data
                attribution = (self._drivers_page.attribution()
                               if hasattr(self, "_drivers_page") else None)
                if attribution is not None and getattr(self, "_outages", None):
                    attribution = {**attribution, "outages": self._outages}
                manifest = self._manifest or {}
                periods = (self._drivers_page.periods()
                           if hasattr(self, "_drivers_page") else None)
                importance = getattr(self, "_importance", None)
                rbd = getattr(self, "_rbd", None)
                units = self._units
                from raptor.core.event_log_store import has_lines
                logs = has_lines(self._event_logs)
                drivers = ("ready" if attribution is not None
                           else "pending" if self._drivers_stale
                           else "ready" if logs else "unavailable")
            from raptor.core.engine import weak_metric
            dependability = (
                weak_metric.canonical(getattr(self, "_weak_anal_type", ""))
                == weak_metric.DEPENDABILITY
                and any(row.get("dependability") is not None for row in per_run))
            generated = None
            if rbd is not None:
                try:
                    from raptor.api.insight.capacity_attribution import flow_generated_of
                    generated = flow_generated_of(rbd) or None
                except Exception:  # noqa: BLE001 - only a reference line
                    generated = None
            model_hier = model_phases = None
            tags_changed = False
            if rbd is not None:
                from raptor.api.insight.hierarchy import tags_changed as _changed
                tags_changed = _changed(attribution, rbd)
                from raptor.api.insight.attribution import (
                    model_hierarchies, model_phases as phases_of,
                )
                model_hier = bool(model_hierarchies(rbd))
                model_phases = bool(phases_of(rbd))
            from raptor.core.run_manifest import stats_start as run_stats_start
            from raptor.api.fixed_costs import fixed_costs_of
            page.set_fixed_costs(fixed_costs_of(rbd))
            page.set_inputs(
                per_run=per_run, attribution=attribution,
                importance=importance,
                report_data=report_data, periods=periods,
                units=units,
                run_id=str(manifest.get("run_id") or ""),
                drivers=drivers,
                measure="dependability" if dependability else "availability",
                generated=generated, target=self._target,
                hierarchy=self._chart_hierarchy or None,
                model_hierarchies=model_hier, model_phases=model_phases,
                currency=getattr(rbd, "currency", None),
                tags_changed=tags_changed,
                run_options=run_options,
                partial=(partial.done, partial.total) if partial is not None else None,
                preview=bool(getattr(partial, "preview", False)),
                stats_start=run_stats_start(manifest))
            self._target_measure = "dependability" if dependability else "availability"
        except Exception:  # noqa: BLE001 - a view must never break results
            import logging
            logging.getLogger(__name__).exception("could not build the charts")

    def highlight_element(self, kind: str, element_id: int) -> None:
        """Mirror a canvas selection in the Drivers view."""
        page = getattr(self, "_drivers_page", None)
        if page is not None:
            page.highlight(kind, element_id)

    def _explain_table_cell(self, table: QTableWidget, column: int) -> None:
        """Double-clicking a Tables row label opens its definition."""
        if column != 0:
            return
        item = table.item(table.currentRow(), 0)
        if item is not None:
            self._explain_measure(item.text(), phase_scope.ALL)

    def _explain_measure(self, label: str, scope: str | None = None) -> None:
        """Open the non-modal explainer for a card or label (WP-2.4), over
        the phases shown or, for what does not follow them, `scope`."""
        scope = scope or self._phase_scope
        explainer = getattr(self, "_explainer", None)
        if explainer is None:
            return
        ladder = None
        try:
            from raptor.api.insight import measures as measure_registry
            measure = measure_registry.for_label(label)
        except Exception:  # noqa: BLE001 - an unknown label is not an error
            measure = None
        if measure is None:
            return
        if measure.id in ("availability", "inherent_availability",
                          "achieved_availability", "operational_availability",
                          "mdt", "mmt", "mttr") and self._report_data:
            try:
                from raptor.api.insight import measures as measure_registry
                from raptor.api.run import _rd_to_dict
                ladder = measure_registry.availability_ladder(
                    phase_scope.scoped_rows(
                        [_rd_to_dict(rd) for rd in self._report_data], scope))
            except Exception:  # noqa: BLE001 - the definition still shows
                ladder = None
        explainer.show_measure(
            measure.id, ladder=ladder,
            about=self._scope_words(scope).get("about", ""), scope=scope)

    def _refresh_story(self) -> None:
        """Rebuild the Story from the held results (WP-2.3)."""
        page = getattr(self, "_story_page", None)
        if page is None:
            return
        self._rebuild_story(page)
        self._show_story_scope()

    def _rebuild_story(self, page) -> None:
        data = self._compact_report_rows()
        if not data:
            page.set_story(None)
            return
        try:
            from raptor.api.insight.story import build as build_story
            from raptor.api.run import _rd_to_dict
            per_run = [_rd_to_dict(rd) for rd in data]
            attribution = (self._drivers_page.attribution()
                           if hasattr(self, "_drivers_page") else None)
            findings = []
            requirements = ([{"metric": self._target_measure,
                              "op": ">=", "value": self._target}]
                            if self._target is not None else None)
            if getattr(self, "_rbd", None) is not None:
                try:
                    from raptor.api.advisor import advise_run
                    findings = advise_run(self._rbd, {}, per_run,
                                          requirements=requirements,
                                          attribution=attribution)
                except Exception:  # noqa: BLE001 - the Story must still show
                    findings = []
            manifest = getattr(self, "_manifest", None) or {}
            story = build_story(
                per_run, units=self._units, attribution=attribution,
                findings=findings, requirements=requirements,
                has_phases=any(bool(getattr(rd, "has_phases", False))
                               for rd in data),
                out_of_service=str(manifest.get("out_of_service") or ""),
                cost_on=any(getattr(rd, "cost", None) is not None
                            for rd in data),
                model_name=str(manifest.get("model_name") or ""),
                model_hash=str(manifest.get("model_hash") or ""),
                run_id=str(manifest.get("run_id")
                           or manifest.get("digest") or ""),
                requested_runs=(self._requested_runs or (None, ""))[0],
                truncated=(self._requested_runs or (None, ""))[1],
                currency=getattr(getattr(self, "_rbd", None), "currency", None),
                capacity_target=self._capacity_target)
            page.set_story(story)
            page.set_target_note("target set on the Charts page and saved with "
                                 "the model" if self._target is not None
                                 or story.capacity_verdict else "")
        except Exception:  # noqa: BLE001 - a view must never break results
            import logging
            logging.getLogger(__name__).exception("could not build the Story")
            page.set_story(None)

    def play_story(self) -> Any:
        """Open the story player on the results on screen."""
        from raptor.api.insight import playback
        from raptor.api.insight.axes import currency
        from raptor.api.run import _rd_to_dict
        from raptor.gui.ui.story_player import StoryPlayer
        story = self._story_page.story()
        attribution = (self._drivers_page.attribution()
                       if hasattr(self, "_drivers_page") else None)
        if attribution is not None and getattr(self, "_outages", None):
            attribution = {**attribution, "outages": self._outages}
        if attribution is not None and self._units and not attribution.get("units"):
            attribution = {**attribution, "units": self._units}
        with currency(getattr(getattr(self, "_rbd", None), "currency", None)):
            found = playback.scenes(
                story, [_rd_to_dict(rd) for rd in self._compact_report_rows()],
                attribution)
        if story is None or not found:
            return None
        old = getattr(self, "_story_player", None)
        if old is not None:
            old.close()
        player = StoryPlayer(story, found, self)
        player.recommend_requested.connect(self.recommend_requested)
        self._story_player = player
        player.show()
        player.start()
        return player

    def _place_cards(self, *, capacity: bool) -> None:
        """Lay the cards out three to a row, the Delivered capacity fraction card
        next to Availability only when the run made capacity analysis."""
        grid = getattr(self, "_card_grid", None)
        if grid is None:
            return
        shown = [key for key in self._cards
                 if capacity or key != "Delivered capacity fraction"]
        for card in self._cards.values():
            grid.removeWidget(card)
        self._cards["Delivered capacity fraction"].setVisible(capacity)
        for i, key in enumerate(shown):
            grid.addWidget(self._cards[key], i // 3, i % 3)

    def _populate_overview(self):
        self._runs_table.clear()
        self._refresh_manifest_line()
        data = self._compact_report_rows()
        self._figure_rows = (data, False)
        # a run with nothing to split shows all phases, whatever was chosen
        self.set_phase_scope(self._phase_scope)
        self._name_run_columns()
        self._refresh_story()
        self._refresh_charts()
        if not data:
            self._summary_sentence.setText(
                "Run the simulation to see the summary.")
            return
        self._show_figures(data)
        self._precision_rows = (data, 0)
        self._show_precision()
        self._fill_runs_table(data)

    #: A live update of the Overview waits this long after the last one, and
    #: this many times what that one cost.
    _LIVE_OVERVIEW_SECONDS = 1.0
    _LIVE_OVERVIEW_FACTOR = 20.0
    _live_overview_next = 0.0
    _live_overview_runs = -1

    def show_live_overview(self, batch: Any, total: int,
                           units: str | None) -> None:
        """The Overview's figures from the runs finished so far, as the
        status bar has them; only while the page is the one on screen."""
        if (self._run_options is None or not self._overview_page.isVisible()
                or len(batch) == self._live_overview_runs
                or time.monotonic() < self._live_overview_next):
            return
        rows = (batch.compact_rows() if hasattr(batch, "compact_rows")
                else list(batch))
        if not rows:
            return
        began = time.monotonic()
        self._live_overview_runs = len(batch)
        held, self._units = self._units, (units or "").strip()
        self._figure_rows = (rows, True)
        self._sync_phase_bar()
        try:
            self._show_figures(rows, live=True)
            self._precision_rows = (rows, total)
            self._show_precision()
            self._runs_table.setVisible(False)      # one row a run: at the end
        except Exception:  # noqa: BLE001 - a live view must not end the batch
            import logging
            logging.getLogger(__name__).exception("live overview failed")
        finally:
            self._units = held
        self._overview_note.show_text(
            i18n.tr("Approximate preview: {done} of {total} runs so far")
            .format(done=f"{len(rows):,}", total=f"{total:,}"),
            self._charts_page.partial_line()[1])
        now = time.monotonic()
        self._live_overview_next = now + max(
            self._LIVE_OVERVIEW_SECONDS,
            self._LIVE_OVERVIEW_FACTOR * (now - began))

    def _show_figures(self, data: list, *, live: bool = False) -> None:
        """The cards, the health bars and the sentence, from the run rows.
        `live`: of a running batch, so the cards roll to them and are not
        compared with the run before."""
        u = self._units
        time_u = f" {i18n.translate_unit(u)}" if u else ""
        runs_of, scope = data, self._phase_scope
        if scope != phase_scope.ALL:
            if not phase_scope.has_split(data):
                return          # a batch's first runs, before they are known
            data = [phase_scope.scoped_report(d, scope) for d in data]
        words = self._scope_words()
        # every run ended before the chosen phases: no figures, not zeros
        reached = not words or any(d.total_time for d in data)

        def stat(field_getter, fmt=_fmt) -> tuple[float | None, float | None, float | None]:
            """(mean, min, max) of a per-run quantity."""
            vals = [v for v in (field_getter(d) for d in data) if v is not None]
            if not vals:
                return None, None, None
            return sum(vals) / len(vals), min(vals), max(vals)

        def censored(field_getter, suspected_attr: str | None = None) -> bool:
            """Raptor 7's `>` censoring condition for a cross-run
            aggregate: either any run's value was the "suspected"
            raw-uptime fallback (gtNote1), or fewer runs produced a
            usable sample than Availability did (xRunsNote1 -> the
            `(n-runs)` label)."""
            avail_n = sum(1 for d in data if d.availability is not None)
            if suspected_attr and any(
                    getattr(d, suspected_attr, False) for d in data):
                return True
            usable = 0
            for d in data:
                v = field_getter(d)
                if v is None:
                    continue
                if suspected_attr and getattr(d, suspected_attr, False):
                    continue
                usable += 1
            return avail_n > 0 and usable < avail_n

        # The model's configured Raptor 7 metric (nodeAnalType, pushed via
        # `set_weak_settings` -> `self._weak_anal_type` before
        # `set_results` calls this) decides Availability vs
        # Dependability. The two are genuinely different numbers, so the
        # card must show the one the model is configured to report on.
        # Falls back to Availability if Dependability isn't computed for
        # this model (`d.dependability` is `None` -- e.g. no phases).
        # Reliability is mission-based and has its own card below, so for a
        # Reliability model this headline card keeps showing Availability.
        use_dependability = (
            weak_metric.canonical(self._weak_anal_type)
            == weak_metric.DEPENDABILITY
            and any(d.dependability is not None for d in data))
        if use_dependability:
            avail_m, avail_lo, avail_hi = stat(lambda d: d.dependability)
            self._cards["Availability"].set_title(
                "Dependability",
                "fraction of MISSION time working (full precision)")
        else:
            avail_m, avail_lo, avail_hi = stat(lambda d: d.availability)
            self._cards["Availability"].set_title(
                "Availability",
                "fraction of time working (full precision)")
        for key, card in self._cards.items():
            if key != "Reliability" and (words or key != "Availability"):
                card.set_caption(words.get(key))
        mtbde_m, mtbde_lo, mtbde_hi = stat(lambda d: d.mtbde)
        mdt_m, mdt_lo, mdt_hi = stat(lambda d: d.mdt)
        mtbm_m, _, _ = stat(lambda d: d.mtbm)
        mmt_m, _, _ = stat(lambda d: d.mmt)
        rel_m, rel_lo, rel_hi = stat(lambda d: d.reliability)
        fails_m, fails_lo, fails_hi = stat(lambda d: float(d.num_system_failures),
                                           fmt=lambda v: f"{v:,.0f}")
        if not reached:
            fails_m = None

        # Availability/Dependability as a decimal with at least four places
        # and up to the report's nine (0.998884325); rounding to a percent
        # would hide the digits reliability work turns on.
        # Nine digits say nothing about how many of them the runs support,
        # so each card carries its interval too (`_show_margins`).
        self._cards["Availability"].set_value(
            probability_text(avail_m),
            _min_max_text(probability_text(avail_lo),
                          probability_text(avail_hi)) if reached else "",
                roll=live)
        # Reliability card: same full-precision treatment as the
        # Availability card.
        if scope == phase_scope.NON_MISSION:
            self._cards["Reliability"].set_value("N/A")
        elif rel_m is not None:
            self._cards["Reliability"].set_value(
                probability_text(rel_m),
                _min_max_text(probability_text(rel_lo),
                              probability_text(rel_hi)),
                roll=live)
        # the qualifier, and why when planned maintenance took most of it
        self._cards["Reliability"].set_title(
            "Reliability", phase_scope.RELIABILITY_REASON
            if scope == phase_scope.NON_MISSION else reliability_note(data, u))
        # SI/engineering notation for these headline time values:
        # MTBDE/MDT/MTBM/MMT can span anywhere from fractions of an hour
        # to hundreds of thousands, where "1.235M" reads more naturally
        # than a raw comma-grouped number. The detail tables, Runs table
        # and raw report stay on plain `_fmt` -- those are for precise
        # cross-checking, not a headline glance.
        self._cards["MTBDE"].set_value(
            (_fmt_si(mtbde_m) + time_u) if mtbde_m is not None else "N/A",
            _min_max_text(f"{_fmt_si(mtbde_lo)}{time_u}",
                          f"{_fmt_si(mtbde_hi)}{time_u}")
            if mtbde_lo is not None else "N/A" if reached else "",
            censored=bool(mtbde_m is not None and censored(
                lambda d: d.mtbde, "mtbde_suspected")),
                roll=live)
        self._cards["MDT"].set_value(
            (_fmt_si(mdt_m) + time_u) if mdt_m is not None else "N/A",
            _min_max_text(f"{_fmt_si(mdt_lo)}{time_u}",
                          f"{_fmt_si(mdt_hi)}{time_u}")
            if mdt_lo is not None else "N/A" if reached else "",
            censored=bool(mdt_m is not None and censored(lambda d: d.mdt)),
                roll=live)
        self._cards["MTBM"].set_value(
            (_fmt_si(mtbm_m) + time_u) if mtbm_m is not None else "N/A",
            censored=bool(mtbm_m is not None and censored(
                lambda d: d.mtbm, "mtbm_suspected")),
                roll=live)
        self._cards["MMT"].set_value(
            (_fmt_si(mmt_m) + time_u) if mmt_m is not None else "N/A",
                roll=live)
        self._cards["System_Failures"].set_value(
            _fmt_count(fails_m) if reached else "N/A",
            _min_max_text(f"{fails_lo:,.0f}", f"{fails_hi:,.0f}")
            if reached else "",
                roll=live)
        from raptor.api.results import capacity_values

        def delivered(d) -> float | None:
            if getattr(d, "capacity", None) is None:
                return None
            return (capacity_values(d) or {}).get(
                "capacity_weighted_availability")
        cwa_m, cwa_lo, cwa_hi = stat(delivered)
        self._place_cards(capacity=cwa_m is not None)
        if cwa_m is not None:
            self._cards["Delivered capacity fraction"].set_value(
                probability_text(cwa_m),
                _min_max_text(probability_text(cwa_lo),
                              probability_text(cwa_hi)),
                roll=live)

        from raptor.gui.ui.result_change import figure
        avail_key = "Dependability" if use_dependability else "Availability"
        if not live:
            figures = self._comparable_figures(runs_of)

        def time_text(v: float) -> str:
            return _fmt_si(v) + time_u

        def digits(v: float) -> str:
            return f"{v:.2g}"
        self._margins = [
            (card, figure(values), text) for card, values, text in (
                ("Availability", (d.dependability if use_dependability
                                  else d.availability for d in data), digits),
                ("Delivered capacity fraction", (delivered(d) for d in data), digits),
                ("Reliability", (d.reliability for d in data), digits),
                ("MTBDE", (d.mtbde for d in data), time_text),
                ("MDT", (d.mdt for d in data), time_text),
                ("MTBM", (d.mtbm for d in data), time_text),
                ("MMT", (d.mmt for d in data), time_text),
                ("System_Failures", (float(d.num_system_failures)
                                     for d in data), digits))]
        self._show_margins()
        if live:
            for card in self._cards.values():
                card.set_change()
        else:
            self._show_changes(figures, {
                "Availability": (avail_key, probability_text),
                "Reliability": ("Reliability", probability_text),
                "MTBDE": ("MTBDE", time_text),
                "MDT": ("MDT", time_text),
                "System_Failures": ("System_Failures", _fmt_count),
            })

        g = _mean([d.green_percent for d in data]) or 0.0
        y = _mean([d.yellow_percent for d in data]) or 0.0
        r = _mean([d.red_percent for d in data]) or 0.0
        self._gyr_split = (g, y, r)
        self._gyr_label.setText(words.get("health", i18n.tr("System health")))
        self._gyr_label.setToolTip(
            words.get("health_tip", i18n.tr(self._gyr_tip)))
        self._style_gyr_bar()
        for part in (self._gyr_label, self._gyr_holder,
                     *self._gyr_legend_labels.values()):
            part.setVisible(reached)

        # Only shown for a phased model with mission
        # tracking. Two gates: `has_phases` rules out non-phased models
        # (the engine's `phase_1_mission` defaults to True for those, so
        # the mission percents would just duplicate "System health"); and
        # `mission_*_percent is not None` rules out phased models where
        # no phase is flagged Mission (mission total time stays 0, so the
        # engine returns None).
        # Under Mission the bar above is this one already.
        has_mission = not words and all(d.has_phases for d in data) and \
            any(d.mission_green_percent is not None for d in data)
        self._mission_gyr_container.setVisible(has_mission)
        if has_mission:
            mg = _mean([d.mission_green_percent for d in data]) or 0.0
            my = _mean([d.mission_yellow_percent for d in data]) or 0.0
            mr = _mean([d.mission_red_percent for d in data]) or 0.0
            self._mission_gyr_split = (mg, my, mr)
            self._style_mission_gyr_bar()

        _unit_note = f" ({u})" if u else ""
        sim_time = _mean([d.total_time if words else d.ending_sim_time
                          for d in data])
        time_phrase = (
            words.get("time", i18n.tr("Each run simulated {time}{unit}.")).format(
                # a sentence for people: 175,200, not 1.752e+05
                time=(f"{sim_time:,.0f}" if 1000 <= sim_time < 1e12
                      else _fmt(sim_time)),
                unit=time_u) if sim_time else "")
        runs = (i18n.tr("{count} run").format(count=len(data))
                if len(data) == 1 else
                i18n.tr("{count} runs").format(count=len(data)))
        if not reached:
            self._summary_sentence.setText(words["not_reached"])
            return
        if y and y > 0:
            parts = [words.get("split3", i18n.tr(
                "Across {runs}, the system was fully working {green} of the "
                "time, still partially working but degraded {yellow}, and "
                "completely down {red}.")).format(
                    runs=runs, green=_pct(g), yellow=_pct(y), red=_pct(r))]
        else:      # "degraded 0.0 %" on a model with no degraded state
            parts = [words.get("split2", i18n.tr(
                "Across {runs}, the system was working {green} of the time "
                "and completely down {red}.")).format(
                    runs=runs, green=_pct(g), red=_pct(r))]
        if fails_m and fails_m > 0:
            how_often = _how_often_down(fails_m)
            # Pooled over the runs: the MTBDE card's mean is a lower bound
            # when runs end with no outage, and quoting it here put "once
            # every 25 runs" beside "once every 8,760 hours" (one run).
            pooled = _pooled_time_between_downings(data)
            between = ""
            if pooled:
                every = f"{pooled:,.0f}" if pooled >= 100 else _fmt(pooled)
                between = words.get("between", i18n.tr(
                    " — roughly once every {every}{unit} of working time"
                )).format(every=every, unit=time_u)
            parts.append(words.get(
                "failed", i18n.tr("It went fully down {how}{between}.")).format(
                how=how_often, between=between))
        elif fails_m == 0:
            # down, but in outages that began in the other kind of phase
            carried = bool(words) and r > 0
            parts.append(words["none_started"] if carried else words.get(
                "never", i18n.tr("It never went fully down in any run.")))
        if time_phrase:
            parts.append(time_phrase)
        rel = _mean([d.reliability for d in data])
        if rel is not None and rel > 0:
            phased = any(getattr(d, "has_phases", False) for d in data)
            parts.append((i18n.tr(
                "Missions completed with no system failure, of those "
                "attempted (reliability): {percent}%.") if phased else i18n.tr(
                "Runs with no system failure (reliability): {percent}%.")
            ).format(percent=f"{rel * 100:.1f}"))
        self._summary_sentence.setText(i18n.sentence_gap().join(parts))

    @staticmethod
    def _comparable_figures(rows: list) -> dict[str, Any]:
        """The figures the next run is compared with: over all phases, and
        under each scope's own name over its phases."""
        from raptor.gui.ui.result_change import figure
        keys = {"Availability": "availability", "Dependability": "dependability",
                "Reliability": "reliability", "MTBDE": "mtbde", "MDT": "mdt",
                "System_Failures": "num_system_failures"}
        out: dict[str, Any] = {key: figure(getattr(d, name) for d in rows)
                               for key, name in keys.items()}
        if phase_scope.has_split(rows):
            for scope in (phase_scope.MISSION, phase_scope.NON_MISSION):
                split = [phase_scope.run_figures(found) for found in
                         (phase_scope.figures_of(d, scope) for d in rows)
                         if found is not None]
                if not any(row.get("total_time") for row in split):
                    continue        # no run came that far: nothing to compare
                out[scope] = {key: figure(row.get(name) for row in split)
                              for key, name in keys.items()}
            # these are figures of the mission phases to begin with
            out.setdefault(phase_scope.MISSION, {}).update(
                {key: out[key] for key in ("Reliability", "Dependability")})
        return out

    def _fill_runs_table(self, data: list) -> None:
        self._runs_table.setVisible(True)
        self._name_run_columns()
        if self._phase_scope != phase_scope.ALL:
            data = [phase_scope.scoped_report(d, self._phase_scope) for d in data]
        time_u = f" {i18n.translate_unit(self._units)}" if self._units else ""
        for d in data:
            mtbde = _fmt(d.mtbde) + (time_u if d.mtbde is not None else "")
            if d.num_system_failures == 0 and d.mtbde is not None:
                # No downing event: the run length is a lower bound, not
                # a measured MTBDE. Match the Summary table's > marker.
                mtbde = ">" + mtbde
            self._runs_table.addTopLevelItem(QTreeWidgetItem([
                str(d.run_number),
                "N/A" if d.availability is None else f"{d.availability:.9f}",
                mtbde,
                _fmt(d.mdt) + (time_u if d.mdt is not None else ""),
                f"{d.num_system_failures:,}",
            ]))
        # Grow to fit every run (no cap): a QTreeWidget with a stretch
        # factor otherwise just fills the Overview scroll area's viewport
        # and shows its own small internal scrollbar for a large batch,
        # instead of the full-page scroll the surrounding QScrollArea
        # already provides for everything else on this tab.
        row_h = self._runs_table.sizeHintForRow(0) if data else 20
        self._runs_table.setMaximumHeight(
            self._runs_table.header().height() + row_h * len(data) + 4)

    def _style_gyr_bar(self):
        self._style_health_bar(
            "_gyr_split", self._gyr_segments, self._gyr_lay,
            self._gyr_legend_labels, bar_object="GYR",
            suffix=self._scope_words().get("suffix", ""))

    def _style_mission_gyr_bar(self):
        """Same discrete-segment styling as `_style_gyr_bar`, applied to
        the MISSION-time-only bar."""
        self._style_health_bar(
            "_mission_gyr_split", self._mission_gyr_segments,
            self._mission_gyr_lay, self._mission_gyr_legend_labels,
            bar_object="MissionGYR", suffix=i18n.tr(" (mission time)"))

    def _style_health_bar(self, split_attr: str, segments, layout,
                          labels, *,
                          bar_object: str, suffix: str) -> None:
        """Paint one green/yellow/red bar from its simulated split.

        The two bars differ only in their object names and in the
        tooltip's reminder that the mission bar covers mission time only;
        the proportions, colours, legend markup and visibility rule are
        shared.
        """
        g, y, r = getattr(self, split_attr, (0.0, 0.0, 0.0))
        total = max(g + y + r, 1e-9)
        c = active_colour()
        # Deliberate traffic-light exception (see design_tokens): the
        # health bar stays red/orange/green rather than the Appendix D
        # block-state colours used elsewhere.
        colours = {"operating": c["result_green"],
                   "degraded": c["result_yellow"],
                   "failed": c["result_red"]}
        widths = {"operating": g / total, "degraded": y / total,
                  "failed": r / total}
        meanings = {"operating": i18n.tr("Fully working"),
                    "degraded": i18n.tr("Degraded"),
                    "failed": i18n.tr("Fully down")}
        for key, frac in widths.items():
            seg = segments[key]
            seg.setStyleSheet(
                f"QFrame#{bar_object}_{key} {{ background: {colours[key]};"
                f" border: none; border-radius: 3px; }}")
            seg.setToolTip(i18n.tr(
                "{state}{suffix}: {percent}% of the time").format(
                    state=meanings[key], suffix=suffix,
                    percent=f"{frac * 100:.1f}"))
            layout.setStretchFactor(seg, max(1, round(frac * 200)))
            seg.setVisible(frac > 0.0005)
        legend_texts = {
            "green": f"{meanings['operating']} — {_pct_short(g)}",
            "yellow": f"{meanings['degraded']} — {_pct_short(y)}",
            "red": f"{meanings['failed']} — {_pct_short(r)}",
        }
        legend_colours = {"green": colours["operating"],
                          "yellow": colours["degraded"],
                          "red": colours["failed"]}
        text_colour = c["text"]
        for key, text in legend_texts.items():
            lbl = labels[key]
            # Swatch keeps the state colour; the words stay theme-text,
            # since yellow-on-white in the light theme has too little
            # contrast for readable text.
            lbl.setText(
                f"<span style='color:{legend_colours[key]}'>&#9632;</span>"
                f" {html.escape(text)}")
            # No `background: transparent` here (see _update_status_
            # summary in main_window.py: an unscoped background
            # declaration on a widget also paints the tooltip window
            # shown for it -- black tip box in light theme).
            lbl.setStyleSheet(f"color: {text_colour}; font-size: {px(11)}px;")

    def _parse_final_sections(self, lines: list[str]):
        """-> [(section_title, [column_names], [(label, [values])])] for the
        `***SECTION***`-delimited tables in the Final_Results text.

        A one-line adapter over `raptor.api.tables.parse_final_sections`,
        which owns the parse: the section regex, header detection, the
        first-token-is-the-label row split, and the value grammar
        (`>`-censored, `N/A`, thousands separators, scientific notation).
        See that function's docstring for the documented row semantics --
        it is the single version of them.

        This method used to be a second copy of that loop, and its
        docstring described a different row split from the one it
        actually implemented -- so the rule is now stated in exactly one
        place, above. It stays as an adapter because `_populate_details`
        calls it and then REPLACES an entry in the returned list, so the
        contract that matters is: a mutable list of
        (title, columns, rows) tuples.
        """
        return parse_final_sections(lines)

    # ------------------------------------------------------------------
    # Event Log
    # ------------------------------------------------------------------

    def show_live_logs(self, logs_so_far: list[list[str]], total_runs: int,
                       *, bring_forward: bool = True):
        """Live view during a batch: show the event logs of the runs that
        have COMPLETED so far (the engine hands them over run-by-run via
        its progress hook). The final `set_results` call replaces this
        with the full result set. `bring_forward` opens the Event Log page:
        for stepping, where the other pages have nothing to show yet."""
        self._placeholder.hide()
        self._tabs.show()
        if bring_forward:
            self._tabs.setCurrentWidget(self._event_page)
        self._event_logs = logs_so_far
        self._set_failed_runs([], 0)    # known when the runs are complete
        count = len(logs_so_far)
        self._run_selector.blockSignals(True)
        self._run_selector.clear()
        self._run_selector.addItems(
            [i18n.tr("Run {number}").format(number=i + 1)
             for i in range(count)] +
            ([i18n.tr("…{count} more").format(count=total_runs - count)]
             if count < total_runs else []))
        self._run_selector.blockSignals(False)
        self._run_selector.setCurrentIndex(max(0, count - 1))
        self._statusbar_hint = (
            i18n.tr("Run {count} of {total} complete").format(
                count=count, total=total_runs) if count < total_runs
            else i18n.tr("Complete"))
        # Only the newest completed run's log is shown; the selector keeps
        # the earlier ones reachable.
        self._log_model.set_lines(logs_so_far[-1] if logs_so_far else [])

    #: The event logs a running batch has stored so far, None without one.
    _live_logs: Any = None
    _live_text_next = 0.0
    _live_text_page: Any = None

    def show_live_text(self, logs: Any, end_of_run: Any, total: int) -> None:
        """The Event Log and Report Text of a running batch, on demand: the
        page on screen only, one run's log at a time and the head of each
        report, so what a long batch has written so far costs nothing."""
        from raptor.gui.ui.partial_results import PARTIAL_REFRESH
        page = self._tabs.currentWidget()
        now = time.monotonic()
        if (page not in (self._event_page, self._raw_page)
                or not page.isVisible()
                or (page is self._live_text_page
                    and now < self._live_text_next)):
            return
        self._live_text_page = page
        self._live_text_next = now + PARTIAL_REFRESH
        if page is self._event_page:
            self._show_live_event_log(logs, total)
        else:
            self._show_live_report(end_of_run)

    def _show_live_event_log(self, logs: Any, total: int) -> None:
        count = len(logs) if logs is not None else 0
        if logs is None:
            return                      # not recorded: the final page says so
        if not getattr(logs, "has_lines", False):
            self._log_kept_note.setText(i18n.tr(
                "No run's log is ready yet. The logs come in run order, a "
                "few runs at a time, starting with run 1."))
            self._log_kept_note.setVisible(True)
            self._live_text_next = time.monotonic() + 1.0
            return
        first, self._live_logs = self._live_logs is None, logs
        if first:
            self._set_failed_runs([], 0)    # known when the batch ends
        self._run_selector.blockSignals(True)
        if first:
            self._run_selector.clear()
        self._run_selector.addItems(
            [i18n.tr("Run {number}").format(number=i + 1)
             for i in range(self._run_selector.count(), count)])
        self._run_selector.blockSignals(False)
        self._log_kept_note.setText(i18n.tr(
            "The logs of {done} of {total} runs so far. A finished run's log "
            "does not change.").format(done=f"{count:,}", total=f"{total:,}"))
        self._log_kept_note.setVisible(True)
        if first:
            self._run_selector.setCurrentIndex(0)
            self._show_selected_run(0)

    def _show_live_report(self, end_of_run: Any) -> None:
        snap = self._live_report
        for name, source in (
                ("End of Run", end_of_run),
                ("Final Results", snap.final_lines if snap is not None else None)):
            view = self._raw_views[name]
            text = self._raw_preview(source)[0] if source else ""
            if text and text != view.toPlainText():
                at = view.verticalScrollBar().value()
                view.setPlainText(text)
                view.verticalScrollBar().setValue(at)

    def _find_failed_runs(self) -> None:
        """The runs whose system failed, from the per-run figures: no stored
        log is read, so 10,000 runs take milliseconds."""
        rows = (self._report_data.compact_rows()
                if hasattr(self._report_data, "compact_rows")
                else self._report_data)
        failed = [i for i, row in enumerate(rows)
                  if (getattr(row, "num_system_failures", 0) or 0) > 0]
        logs = self._event_logs or []
        kept = int(getattr(logs, "kept_runs", len(logs)))
        stored = [i for i in failed if i < min(kept, len(logs))]
        self._set_failed_runs(stored, len(failed))

    def _set_failed_runs(self, stored: list[int], failed: int) -> None:
        """Offer *Failed runs only* for the runs in `stored`, or turn it off
        when there is none."""
        self._failed_runs = stored
        box = self._failed_runs_only
        if not stored:
            self._listed_runs = None
        box.blockSignals(True)
        box.setChecked(bool(stored) and self._want_failed_runs)
        box.blockSignals(False)
        box.setEnabled(bool(stored))
        box.setText(i18n.tr("Failed runs only ({count})").format(
            count=f"{len(stored):,}") if stored
            else i18n.tr("Failed runs only"))
        if not stored:
            tip = i18n.tr("No run with a stored event log had a system "
                          "failure.") if self._report_data else i18n.tr(
                "Lists only the runs in which the system failed. Available "
                "when the runs are complete.")
        else:
            tip = i18n.tr("List only the runs in which the system failed.")
            if failed > len(stored):
                tip += i18n.sentence_gap() + i18n.tr(
                    "{count} more failed, but their event logs were not "
                    "stored.").format(count=f"{failed - len(stored):,}")
        box.setToolTip(tip)

    def _on_failed_runs_only(self, on: bool) -> None:
        self._want_failed_runs = on
        self._refill_run_selector()

    def _fill_run_selector(self) -> None:
        """The Run list: every run, or only the failed ones."""
        self._listed_runs = (list(self._failed_runs)
                             if self._failed_runs_only.isChecked() else None)
        runs = (self._listed_runs if self._listed_runs is not None
                else range(len(self._event_logs)))
        word = i18n.tr("Run {number}")
        self._run_selector.blockSignals(True)
        self._run_selector.clear()
        self._run_selector.addItems([word.format(number=i + 1) for i in runs])
        self._run_selector.blockSignals(False)

    def _selected_run(self) -> int:
        """The run on show, counted from 0; -1 for none."""
        index = self._run_selector.currentIndex()
        if self._listed_runs is None or not 0 <= index < len(self._listed_runs):
            return index
        return self._listed_runs[index]

    def _select_run(self, run: int) -> None:
        """Show `run`, or the nearest one after it that the list has."""
        count = self._run_selector.count()
        index = (run if self._listed_runs is None
                 else bisect.bisect_left(self._listed_runs, run))
        index = min(max(index, 0), max(count - 1, 0))
        self._run_selector.blockSignals(True)
        self._run_selector.setCurrentIndex(index)
        self._run_selector.blockSignals(False)
        self._show_selected_run(index)

    def _refill_run_selector(self) -> None:
        run = self._selected_run()
        self._fill_run_selector()
        self._select_run(run)

    def _show_selected_run(self, index: int):
        if self._listed_runs is not None:
            if 0 <= index < len(self._listed_runs):
                self._log_model.set_lines(
                    self._event_logs[self._listed_runs[index]])
                self._update_log_empty_state()
            return
        if self._live_logs is not None:
            if 0 <= index < len(self._live_logs):
                self._log_model.set_lines(self._live_logs[index])
                self._update_log_empty_state()
            return
        if not (0 <= index < len(self._event_logs)):
            # The trailing "…N more" entry is a placeholder, not a run.
            # Selecting it used to blank the whole log; keep the newest
            # completed run instead.
            if self._event_logs:
                self._run_selector.blockSignals(True)
                self._run_selector.setCurrentIndex(len(self._event_logs) - 1)
                self._run_selector.blockSignals(False)
                self._log_model.set_lines(self._event_logs[-1])
            self._update_log_empty_state()
            return
        self._log_model.set_lines(self._event_logs[index])
        self._update_log_empty_state()

    @staticmethod
    def _state_colour(state: str, c: dict):
        s = state.lower()
        if any(k in s for k in ("good", "repaired", "green")):
            return QColor(c["operating"])
        if any(k in s for k in ("failed", "repairing", "red", "bad")):
            return QColor(c["failed"])
        if any(k in s for k in ("yellow", "degraded", "standby", "idle", "pm")):
            return QColor(c["degraded"])
        return None

    #: Below this many rows a filter pass is instant, so it runs on every
    #: keystroke; above it, it waits for a 150 ms pause in typing.
    _LOG_FILTER_DEBOUNCE_ROWS = 5000

    def _apply_log_filter(self):
        if self._log_model.total > self._LOG_FILTER_DEBOUNCE_ROWS:
            self._log_filter_timer.start()
        else:
            self._run_log_filter()

    def _run_log_filter(self):
        combo = getattr(self, "_log_type_combo", None)
        if combo is not None:
            self._log_model.set_type_filter(str(combo.currentData() or "all"))
        self._log_model.set_filter(self._filter_edit.text())
        self._update_log_empty_state()

    def _update_log_empty_state(self) -> None:
        """Say why the log is blank when a filter matched nothing."""
        lbl = getattr(self, "_log_empty_label", None)
        if lbl is None:
            return
        needle = self._filter_edit.text().strip()
        blank = (self._log_model.total > 0
                 and self._log_model.rowCount() == 0)
        if blank and needle:
            lbl.setText(f"No events match “{needle}”. "
                        "Clear the filter to see the whole log.")
        elif blank:
            lbl.setText("No events to show for this run.")
        # `isVisible()` is False while another Results tab is current, so
        # the label would never appear when the user switches to Event
        # Log. Ask whether the tree is hidden (collection off), not
        # whether its tab happens to be on screen now.
        lbl.setVisible(bool(blank)
                       and not self._log_tree.isHidden())

    def event_log_table(self, visible_only: bool = True
                        ) -> tuple[list[str], list[list[str]]]:
        """(headers, rows) of the Event Log tab as shown -- the filter
        applied when `visible_only`. What Print / Export PDF use, so the
        exporters never reach into the view."""
        if self._log_filter_timer.isActive():
            # A debounced filter not yet applied would export stale rows.
            self._log_filter_timer.stop()
            self._run_log_filter()
        rows = (self._log_model.visible_rows() if visible_only
                else self._log_model.all_rows())
        return list(HEADERS), [list(r) for r in rows]

    def _on_log_row_clicked(self, index):
        kind, name = self._log_model.data(
            index.siblingAtColumn(0), Qt.ItemDataRole.UserRole) or (None, None)
        if kind not in ("block", "node", "logpoint") or not name:
            return
        self.element_clicked.emit(kind, name)

    def update_live_capacity(self, cap_lines) -> None:
        """Capacity snapshots received so far during a batch run. The
        engine appends each completed run's capacity snapshot rows to its
        capacity sink; MainWindow forwards the sink (plain list or
        disk-backed ResultStream) here, so the Charts tab's capacity
        charts fill in run-by-run rather than only after the whole
        batch. Live refresh pauses past
        `_LIVE_CAP_REFRESH_ROWS` rows, since re-parsing a huge file on
        every progress tick is the memory/CPU blow-up this opt-in design
        avoids; the final `set_results` parse still covers everything."""
        self.show_partial(None, cap_lines=cap_lines)

    def set_running(self, run_options: dict[str, bool] | None) -> None:
        """Say what the batch in flight is producing (run_needs keys).

        Until the first partial snapshot, the Drivers page would otherwise
        offer "Turn on Detailed event log and run" even when the log is
        already on: during the run the page has no attribution yet, not a
        missing option. ``None`` ends the running state.
        """
        self._run_options = dict(run_options) if run_options is not None else None
        self._show_placeholder_text()
        page = getattr(self, "_drivers_page", None)
        if page is not None:
            page.set_running(
                self._run_options is not None,
                bool((self._run_options or {}).get("attribution")))
        self._sync_phase_bar()

    def set_partial_when(self, when: str) -> None:
        page = getattr(self, "_charts_page", None)
        if page is not None:
            page.set_partial_when(when)
            self._sync_preview_notes()

    def _sync_preview_notes(self) -> None:
        """Drivers and Tables carry the Charts page's note on a running
        batch, word for word; no batch, no note. The Overview counts its
        own runs: it moves on between two sets of charts."""
        text, tip = self._charts_page.partial_line()
        if self._run_options is None:
            self._overview_note.show_text("")
        self._drivers_page.preview_note.show_text(
            text if self._drivers_page.attribution() is not None else "", tip)
        self._raw_note.show_text(text, tip)
        self._tables_note.show_text(
            text if self._details_tabs.count() else "", tip)

    #: ... the one with the latest report text.
    _live_report: Any = None

    #: The running batch's snapshot whose tables are still to be built.
    _live_tables_due: Any = None
    #: ... and the one they were last built from, None without a batch.
    _live_tables: Any = None
    #: The only sub-tab that has been filled in; None: every one.
    _details_built: str | None = None

    def _show_live_tables(self) -> None:
        """Fill the tables from the runs finished so far. Built only while
        the tab is open (or when it is next opened): nobody sees the rest."""
        snap = self._live_tables_due
        if snap is None or self._tabs.currentWidget() is not self._details_holder:
            return
        self._live_tables_due = None
        self._live_tables = snap
        index = self._details_tabs.currentIndex()
        title = (self._details_tabs.tabText(index) if index >= 0
                 else getattr(self, "_last_details_tab", None))
        page = self._details_tabs.widget(index) if index >= 0 else None
        scroll = (page.verticalScrollBar().value()
                  if isinstance(page, QScrollArea) else 0)
        # The builders read the dock's own result set, and until the batch
        # ends there is none: every other reader must go on finding it empty.
        held = (self._report_data, self._final_lines, self._notes,
                self._units, getattr(self, "_importance", None))
        before = self._figures_shown_on(page)
        self._details_holder.setUpdatesEnabled(False)
        try:
            self._report_data = snap.report_data
            self._final_lines = list(snap.final_lines)
            self._notes = list(snap.notes)
            self._units = (snap.units or "").strip()
            self._importance = None         # the run before's, if any
            self._populate_details(self._final_lines, only=title or "")
            self._apply_level_filter()
        except Exception:  # noqa: BLE001 - a live view must not end the batch
            import logging
            logging.getLogger(__name__).exception("live tables failed")
        finally:
            (self._report_data, self._final_lines, self._notes,
             self._units, self._importance) = held
            self._details_holder.setUpdatesEnabled(True)
        self._restore_details_view(title, scroll)
        i18n.translate_widgets(self._details_holder)
        self._sync_preview_notes()
        # by place: a page's tables do not change order during a batch
        for table, shown in zip(self._tables_on(self._details_tabs.currentWidget()),
                                before):
            change_flash.flash(table, shown)

    @staticmethod
    def _tables_on(page: QWidget | None) -> list[QTableWidget]:
        return page.findChildren(QTableWidget) if page is not None else []

    def _figures_shown_on(self, page: QWidget | None) -> list[change_flash.Shown]:
        """What the tables on `page` show, to tell what an update changes."""
        if change_flash.least_change() is None:
            return []
        return [change_flash.note(t) for t in self._tables_on(page)]

    def set_waiting(self, text: str) -> None:
        """What a running batch with nothing to show yet is waiting for."""
        if self._run_options is not None and self._placeholder.text() != text:
            self._placeholder.setText(text)

    def _show_placeholder_text(self) -> None:
        """What the empty pane says: a batch in flight is not "no results,
        click Run", it is results on their way (#662)."""
        if self._run_options is not None:
            self._placeholder.setText(
                "Running — results appear here as the first runs finish.")
        else:
            self._placeholder.setText("No results yet — click Run (F5).")
        i18n.translate_widgets(self._placeholder)

    def _partial_periods(self, snap) -> dict | None:
        """Year-by-year windows from the runs finished so far (`snap`).

        A parallel batch's preview brings its own, worked out on the
        engine's thread. Otherwise the capacity series is the one the page
        has already parsed from the live sink."""
        if snap.has_series:
            return snap.periods
        from raptor.gui.ui.partial_results import year_windows
        return year_windows(snap.attribution, snap.units,
                            getattr(self._charts_page, "_cap_runs", None))

    @property
    def building_charts(self) -> bool:
        """The Charts page is still working out a chart."""
        page = getattr(self, "_charts_page", None)
        return page is not None and page.building

    def show_partial(self, snap, *, ao_lines=None, cap_lines=None,
                     cost_lines=None) -> None:
        """Draw the Charts page from the runs a running batch has finished
        (`raptor.gui.ui.partial_results.PartialResults`), with the recorded
        Ao, capacity and cost rows so far: one chart-list rebuild for all
        of it, and the Drivers page from the same attribution.

        The tables follow when the snapshot brings a report. The raw
        report, the Event Log and Importance wait for the final results,
        which replace all of these (and clear the "Partial" mark) when the
        batch ends. The page on screen stays: the Overview fills in as the
        batch runs, and any other page is the user's own choice."""
        page = getattr(self, "_charts_page", None)
        if page is None:
            return
        drawn = snap is not None and bool(snap.report_data)
        with page.deferred_rebuild():
            if getattr(snap, "has_series", False):
                # Every run so far, already thinned by its worker: the
                # recorded rows themselves are not read until the end.
                cap, ao = bool(snap.cap_runs), bool(snap.ao_runs)
                cost = bool(snap.cost_runs)
                page.set_series(snap.ao_runs, snap.cap_runs)
                page.set_cost_series(snap.cost_runs)
            else:
                cap = self._take_live_lines("_cap_lines", cap_lines)
                ao = self._take_live_lines("_ao_lines", ao_lines)
                cost = self._take_live_lines("_cost_lines", cost_lines)
                if cap or ao or cost:
                    self._update_graphs()
            if drawn:
                self._refresh_charts(partial=snap)
        if snap is not None and snap.attribution is not None:
            self._live_attribution = snap.attribution
            # The Drivers page is a chart of the same runs: show the batch
            # while it runs rather than its "enable the event log" state.
            self._drivers_page.set_attribution(snap.attribution)
            self._drivers_page.set_periods(
                self._charts_page._inputs.get("periods") if drawn
                else self._partial_periods(snap))
        if drawn or cap or ao or cost:
            self._placeholder.hide()
            self._tabs.show()
        if drawn and getattr(snap, "final_lines", None):
            self._live_tables_due = self._live_report = snap
            self._show_live_tables()
        self._sync_preview_notes()

    def _take_live_lines(self, attr: str, lines) -> bool:
        """Hold a running batch's recorded rows; False when there are none
        or too many to redraw live (the page then says so)."""
        if not lines or len(lines) == 0:
            return False
        setattr(self, attr, lines)
        row_count = getattr(lines, "count", None)
        if not isinstance(row_count, int):
            row_count = len(lines)
        if row_count > self._LIVE_CAP_REFRESH_ROWS:
            if not self._charts_page.note.isVisible():
                self._charts_page.set_note(
                    "Live charts paused — the data is large; the full set "
                    "appears when the batch completes", time_charts_only=True)
            return False
        return True

    def end_partial(self) -> None:
        """A batch ended without results to show: drop the "Partial" mark."""
        page = getattr(self, "_charts_page", None)
        if page is not None:
            page.end_partial()
            self._sync_preview_notes()
        self._live_tables_due = self._live_tables = None
        self._forget_live_text()
        self.set_running(None)

    def _forget_live_text(self) -> None:
        self._live_logs = self._live_report = self._live_text_page = None
        self._log_kept_note.setVisible(False)

    def update_live_ao(self, ao_lines) -> None:
        """Availability-plot rows received so far during a batch run.
        Mirrors `update_live_capacity`: the engine appends each completed
        run's Ao rows to its sink, and MainWindow forwards them here so
        the Charts tab's availability charts fill in run-by-run rather than only at
        batch end."""
        self.show_partial(None, ao_lines=ao_lines)

    def update_live_lines(self, *, ao_lines=None, cap_lines=None) -> None:
        """The recorded Ao and capacity rows so far, in one redraw (the
        two `update_live_*` calls parsed and rebuilt the page once each)."""
        self.show_partial(None, ao_lines=ao_lines, cap_lines=cap_lines)

    # ------------------------------------------------------------------
    # Raw
    # ------------------------------------------------------------------

    def _raw_preview_lines(self, src, max_lines: int | None = None,
                           max_bytes: int | None = None
                           ) -> tuple[list[str], int]:
        """(bounded head, total rows) for a raw source.

        `src` is a plain list or a disk-backed ResultStream. Only the head
        is ever read: the full report is O(runs x elements) and joining it
        is what used to crash the dock on a large batch.
        """
        if src is None:
            return [], 0
        max_lines = self._RAW_PREVIEW_LINES if max_lines is None else max_lines
        max_bytes = self._RAW_PREVIEW_BYTES if max_bytes is None else max_bytes
        total = len(src)
        if total == 0 or max_lines <= 0 or max_bytes <= 0:
            return [], total
        if hasattr(src, "read_preview"):
            return src.read_preview(max_lines, max_bytes), total
        shown: list[str] = []
        used = 0
        for line in itertools.islice(src, max_lines):
            shown.append(line)
            used += len(line) + 1
            if used >= max_bytes:
                break
        return shown, total

    def _raw_preview(self, src) -> tuple[str, int, int]:
        """(preview text, total rows, shown rows) for a raw source.

        A truncation note is appended only when something was actually
        left out, so a byte cap that lands exactly on the last line does
        not print "the first N of N".
        """
        shown, total = self._raw_preview_lines(src)
        text = "\n".join(shown)
        if len(shown) < total:
            text += (
                f"\n\n--- Showing the first {len(shown):,} of {total:,} "
                "line(s). Save Raw Report writes the full file. ---")
        return text, total, len(shown)

    def _populate_raw(self, end_of_run_lines, final_results_lines):
        self._raw_sources = {
            "End of Run": end_of_run_lines,
            "Final Results": final_results_lines,
        }
        for name, src in self._raw_sources.items():
            text, _total, _shown = self._raw_preview(src)
            self._raw_views[name].setPlainText(text)

    def raw_report_lines(self, name: str,
                         max_lines: int | None = None) -> tuple[list[str], int]:
        """(bounded lines, total lines) for a printable raw report.

        `collect_raw_report_sections` uses this so a printed report shows
        the real total, not the dock's preview cap, and never materialises
        a multi-million-line End-of-Run report just to lay out the first
        page and a half of it.
        """
        src = self._raw_sources.get(name)
        if src is None:
            view = self._raw_views.get(name)
            text = view.toPlainText() if view is not None else ""
            lines = text.splitlines()
            return (lines, len(lines)) if text.strip() else ([], 0)
        return self._raw_preview_lines(src, max_lines)

    # ------------------------------------------------------------------
    # Theming
    # ------------------------------------------------------------------

    def _refresh_theme(self, _dark: bool | None = None):
        c = active_colour()
        # Per-table action icons are painted from the palette tokens, so
        # they need re-painting when the theme changes (the icons module's
        # own contract). New tables pick up the new colour at build time.
        from PySide6.QtWidgets import QPushButton
        from raptor.gui.resources import icons
        for button in self.findChildren(QPushButton, "TableCopyButton"):
            button.setIcon(icons.copy_icon(c["text"]))
        for button in self.findChildren(QPushButton, "TableCsvButton"):
            button.setIcon(icons.csv_icon(c["text"]))
        self._phase_bar.restyle()
        self.setStyleSheet(f"""
            QWidget {{ background: {c['surface']}; }}
            QLabel#ResultsPlaceholder {{
                color: {c['muted']}; font-size: {px(TYPE['body'])}px; background: transparent;
            }}
            QLabel#SummarySentence {{
                color: {c['text']}; font-size: {px(TYPE['body'])}px; background: transparent;
            }}
            QLabel#GYRLabel {{
                color: {c['muted']}; font-size: {px(TYPE['caption'])}px; background: transparent;
            }}
            QFrame#MetricCard {{
                background: {c['canvas']};
                border: 1px solid {c['border']};
                border-radius: 8px;
            }}
            QLabel#MetricTitle {{
                color: {c['muted']}; font-size: {px(TYPE['caption'])}px;
                font-weight: 600; background: transparent;
            }}
            QLabel#MetricValue {{
                color: {c['text']}; font-size: {px(22)}px; font-weight: 700; background: transparent;
            }}
            QLabel#MetricRange {{
                color: {c['muted']}; font-size: {px(10)}px; background: transparent;
            }}
            QLabel#MetricCaption {{
                color: {c['muted']}; font-size: {px(11)}px; background: transparent;
            }}
            QTreeWidget {{
                background: {c['surface']}; color: {c['text']};
                border: 1px solid {c['border']}; alternate-background-color: {c['canvas']};
            }}
            QFrame#SectionCard {{
                background: {c['canvas']};
                border: 1px solid {c['border']};
                border-radius: 8px;
            }}
            QLabel#SectionTitle {{
                color: {c['text']}; font-size: {px(TYPE['label'])}px;
                font-weight: 700; background: transparent;
            }}
            QLabel#TableTitle {{
                color: {c['text']}; font-size: {px(TYPE['body'] + 2)}px;
                font-weight: 600; background: transparent;
                padding-top: 6px;
            }}
            QLabel#SectionNote {{
                color: {c['muted']}; font-size: {px(11)}px; background: transparent;
            }}
            QTableWidget {{
                background: {c['surface']}; color: {c['text']};
                border: 1px solid {c['border']};
                gridline-color: {c['border']};
                alternate-background-color: {c['canvas']};
            }}
            QLineEdit {{
                background: {c['input_bg']}; color: {c['text']};
                border: 1px solid {c['border']}; border-radius: 4px; padding: 2px 6px;
            }}
            QPushButton {{
                background: {c['canvas']}; color: {c['text']};
                border: 1px solid {c['border']}; border-radius: 4px;
                padding: {px(3)}px {px(10)}px; font-size: {px(11)}px;
            }}
            QPushButton:hover {{
                border-color: {c['accent']}; color: {c['accent']};
            }}
        """)
        self._style_gyr_bar()
        if getattr(self, "_mission_gyr_split", None) is not None:
            self._style_mission_gyr_bar()
