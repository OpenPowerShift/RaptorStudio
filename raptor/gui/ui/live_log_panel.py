"""The Live Log page: the event log of a stepped simulation, run by run.

A stepped session spans every configured run. The page follows the run on
screen (new rows land as each step happens, the rows of the latest step are
highlighted and scrolled into view) and keeps the earlier runs reachable
through a run selector, so a finished run can be read again while the next
one is stepped.

Only the rows on screen live in the tree: the session keeps every run's
lines, the tree shows at most `ROW_CAP` of the chosen run (the newest), and
says so when it is cutting.
"""
from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QModelIndex, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from raptor.api.tables import parse_event_log_line, spaced_detail
from raptor.gui.widgets.number_columns import align_number_columns
from raptor.gui import i18n
from raptor.gui.resources.design_tokens import active_colour

#: Most rows the tree holds for one run (the newest are kept).
ROW_CAP = 5000
#: ...and while an animated run goes at Max, when thousands of events pass
#: between two pictures: making a row for each held the window up.
BRIEF_CAP = 200
#: Opacity of the "this step" tint over the row (0-255), so the State
#: colouring and the alternating rows underneath stay readable.
_HIGHLIGHT_ALPHA = 80
#: Stronger tint for the one row Focus Event selected, so the current
#: event is obvious even when the tree does not hold keyboard focus.
_FOCUS_ALPHA = 170


def _show_logpoint_message(item: QTreeWidgetItem, colours: dict) -> None:
    """A logpoint row's message goes in the State column, where a narrow
    dock still shows it, instead of repeating "Logpoint" there."""
    message = item.text(4)
    item.setText(3, message)
    item.setText(4, "")
    item.setData(3, Qt.ItemDataRole.UserRole, message)
    item.setToolTip(3, message)
    item.setToolTip(2, message)
    accent = QColor(colours.get("accent", "#1D4ED8"))
    item.setForeground(1, accent)


class LiveLogPanel(QWidget):
    """Run selector, status line and the event-log tree."""

    #: The run on screen was changed by the user (0-based index).
    run_selected = Signal(int)

    #: True while Focus Event is on: new rows are followed to the bottom.
    #: Off, the user's scroll position is left alone.
    _follow_latest = True
    #: The row Focus Event selected for the latest step.
    _focus_row: QTreeWidgetItem | None = None
    #: True while the user has a row of the run on screen selected.
    _reading = False

    def __init__(self, parent: QWidget | None = None):  # noqa: PLR0915
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

        self.caption = QLabel("Live event log — stepping / animated run")
        self.caption.setObjectName("SectionNote")
        self.caption.setWordWrap(True)
        lay.addWidget(self.caption)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        self.prev_button = QToolButton()
        self.prev_button.setText("◀")
        self.prev_button.setAccessibleName("Previous run")
        self.prev_button.setToolTip("Show the previous run's event log")
        self.next_button = QToolButton()
        self.next_button.setText("▶")
        self.next_button.setAccessibleName("Next run")
        self.next_button.setToolTip("Show the next run's event log")
        self.run_combo = QComboBox()
        self.run_combo.setAccessibleName("Run shown in the live log")
        self.run_combo.setToolTip(
            "Which run's events are listed. The run being stepped is the "
            "last one; earlier runs stay here to read.")
        self.run_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToContents)
        bar.addWidget(self.prev_button)
        bar.addWidget(self.run_combo, 1)
        bar.addWidget(self.next_button)
        lay.addLayout(bar)

        self.status = QLabel("")
        self.status.setObjectName("SectionNote")
        self.status.setWordWrap(True)
        self.status.setAccessibleName("Live log position")
        lay.addWidget(self.status)

        filt = QHBoxLayout()
        filt.setContentsMargins(0, 0, 0, 0)
        filt.addWidget(QLabel("Show:"))
        self.filter_combo = QComboBox()
        self.filter_combo.addItem("All rows", "all")
        self.filter_combo.addItem("Logpoints", "logpoints")
        self.filter_combo.addItem("Events (no logpoints)", "events")
        self.filter_combo.setAccessibleName("Live log row filter")
        self.filter_combo.setToolTip(
            "Filter the Live Log to logpoint messages or ordinary events")
        self.filter_combo.currentIndexChanged.connect(self._on_filter_changed)
        filt.addWidget(self.filter_combo, 1)
        lay.addLayout(filt)
        # Offered after a Continue that wrote logpoint lines: the messages
        # are easy to miss among the ordinary event rows.
        self.logpoint_offer = QLabel("", self)
        self.logpoint_offer.setObjectName("SectionNote")
        self.logpoint_offer.setWordWrap(True)
        self.logpoint_offer.setTextFormat(Qt.TextFormat.RichText)
        self.logpoint_offer.linkActivated.connect(
            lambda _href: self.show_only_logpoints())
        self.logpoint_offer.setVisible(False)
        lay.addWidget(self.logpoint_offer)
        find_row = QHBoxLayout()
        find_row.setContentsMargins(0, 0, 0, 0)
        find_row.addWidget(QLabel("Find:"))
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            "Search rows (element, state or message)")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setAccessibleName("Search live log rows")
        find_row.addWidget(self.search_edit, 1)
        lay.addLayout(find_row)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Time", "Type", "Element", "State", "Detail"])
        align_number_columns(self.tree, [0])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setAccessibleName("Live event log")
        header = self.tree.header()
        header.setStretchLastSection(True)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        # As narrow as the usual text allows, so that Detail starts as near
        # as it can to the visible part of a docked panel.
        bold = QFont(self.tree.font())
        bold.setBold(True)              # the latest step's rows are bold
        width = QFontMetrics(bold).horizontalAdvance
        for col, text in enumerate(
                ("0000.000000", "System", "Source_Select", "PM_complete")):
            header.resizeSection(col, width(text) + 13)
        lay.addWidget(self.tree, 1)
        self.filter_empty = QLabel("", self)
        self.filter_empty.setObjectName("SectionNote")
        self.filter_empty.setWordWrap(True)
        self.filter_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.filter_empty.setVisible(False)
        lay.addWidget(self.filter_empty)

        # Whole-run state, all reset by `clear()`.
        self._current_state = "stepping"
        self._runs: Sequence[Sequence[str]] = []     # finished runs' lines
        self._current: Sequence[str] = []        # the run being stepped
        self._total = 0
        self._shown = 0                          # run index on screen
        self._fed = 0                            # lines of `_shown` in tree
        self._highlighted: list[QTreeWidgetItem] = []
        self._brief = False
        self._cut = 0                            # rows dropped from the top
        self._filter_rows: list[int] = []        # raw indices shown when filtered
        self._t = 0.0
        self._building = False

        self.run_combo.currentIndexChanged.connect(self._on_combo)
        self.prev_button.clicked.connect(lambda: self._step_run(-1))
        self.next_button.clicked.connect(lambda: self._step_run(+1))
        self.search_edit.textChanged.connect(self._on_filter_changed)
        self.tree.itemSelectionChanged.connect(self._on_selection)
        self._sync_buttons()

    # -- public ---------------------------------------------------------
    @property
    def current_index(self) -> int:
        """0-based index of the run being stepped (the newest)."""
        return len(self._runs)

    @property
    def shown_index(self) -> int:
        return self._shown

    @property
    def following(self) -> bool:
        """True when the run on screen is the one being stepped."""
        return self._shown == self.current_index

    def set_follow_latest(self, follow: bool) -> None:
        """Follow newly appended rows to the bottom, or leave the view
        where the user put it (Focus Event off)."""
        self._follow_latest = bool(follow)
        if not self._follow_latest and self._focus_row is not None:
            # Focus Event off: drop the stronger current-row tint, keeping
            # the ordinary latest-step highlight.
            self._focus_row = None
            self._apply_highlight(self._highlighted)

    def focus_event(self, index: int) -> bool:
        """Select and scroll to the current run's `index`th log line.

        If the user is reading an earlier run, switch back to the run
        being stepped first: the event just described happened there.
        Returns whether a row was found and selected."""
        if index < 0 or index >= len(self._current):
            return False
        if not self.following:
            self._show_run(self.current_index)
            self._update_status()
            self._sync_buttons()
        if self._is_filtered():
            try:
                row = self._filter_rows.index(index)
            except ValueError:
                return False
        else:
            row = index - self._cut
        if row < 0 or row >= self.tree.topLevelItemCount():
            return False
        item = self.tree.topLevelItem(row)
        if item is None:
            return False
        # This is a programmatic focus, not a click: select the row
        # without re-running the click handler (which would locate the
        # element on the canvas again / navigate into its hierarchy).
        blocker = QSignalBlocker(self.tree)
        try:
            self.tree.setCurrentItem(item)
        finally:
            blocker.unblock()
        self._reading = False
        self.tree.scrollToItem(
            item, QAbstractItemView.ScrollHint.PositionAtCenter)
        self._paint_focus_row(item)
        return True

    def clear(self) -> None:
        if hasattr(self, "logpoint_offer"):
            self.logpoint_offer.setVisible(False)
        self._runs = []
        self._current = []
        self._current_state = "stepping"
        self._total = 0
        self._shown = 0
        self._fed = 0
        self._brief = False
        self._cut = 0
        self._highlighted = []
        self._focus_row = None
        blocker = QSignalBlocker(self.tree)
        try:
            self.tree.clear()
        finally:
            blocker.unblock()
        self._building = True
        self.run_combo.clear()
        self._building = False
        if hasattr(self, "search_edit"):
            blocker_s = QSignalBlocker(self.search_edit)
            try:
                self.search_edit.clear()
            finally:
                blocker_s.unblock()
        self.status.setText("")
        self._sync_buttons()

    _CAPTION = "Live event log — stepping / animated run"

    def set_scope_note(self, hierarchy: str | None) -> None:
        """Say plainly when the session steps one isolated hierarchy."""
        if hierarchy:
            self.caption.setText(
                f"Live event log — stepping the hierarchy “{hierarchy}” "
                "on its own (isolated from the rest of the model)")
        else:
            self.caption.setText(self._CAPTION)

    def set_batch(self, *, ended: bool, recorded: bool) -> None:
        """The run listed is an animated batch's, not a stepped one."""
        state = "ended" if ended else "running"
        if state != self._current_state:
            self._current_state = state
            last = self.run_combo.count() - 1
            if last >= 0:
                self.run_combo.setItemText(last, self._run_label(last))
        if not recorded:
            self.caption.setText(i18n.tr(
                "Live event log. Recording of the Event Log is off, so only "
                "the run in progress is listed."))

    def set_brief(self, brief: bool) -> None:
        """List only the newest events of the run in progress, or all again."""
        if brief == self._brief:
            return
        self._brief = brief
        if not brief and self._cut and self.following:
            self._show_run(self._shown)

    def _cap(self) -> int:
        # A filter needs few rows, and a rebuild would read every line again.
        return (BRIEF_CAP if self._brief and self.following
                and not self._is_filtered() else ROW_CAP)

    @property
    def has_rows(self) -> bool:
        return self.run_combo.count() > 0

    def update_session(self, finished: Sequence[Sequence[str]],
                       current: Sequence[str], total_runs: int,
                       time: float) -> None:
        """Called after every step: `finished` are the runs already done,
        `current` is the live line list of the run being stepped."""
        had_runs, had_total = len(self._runs), self._total
        was_on_current = self.following or not self.run_combo.count()
        self._runs = finished
        self._current = current
        self._total = max(int(total_runs), len(self._runs) + 1)
        self._t = float(time)
        if len(self._runs) != had_runs or not self.run_combo.count():
            self._rebuild_combo(
                had_runs if self._total == had_total
                and had_runs <= len(self._runs) else 0)
        if self._shown == self.current_index:
            # Same run as before: append new rows (without scrolling when
            # Focus Event is off). A run restarted under the same index is
            # rebuilt by `_append_new_lines`.
            self._set_combo_index(self._shown)
            self._append_new_lines()
        elif was_on_current:
            # A new run started while its predecessor was on screen. Move
            # on to it, unless Focus Event is off and the user has a row of
            # the finished run selected: then append its closing rows in
            # place so selection and scroll survive.
            if self._follow_latest or not self._reading:
                self._show_run(self.current_index)
                self.tree.scrollToBottom()
            elif self._shown < len(self._runs):
                self._append_finished_rows(self._shown)
            else:
                self._show_run(self._shown)
        self._update_status()
        self._sync_buttons()

    def refresh_colours(self) -> None:
        """Re-tint the highlighted rows after a theme change."""
        self._apply_highlight(self._highlighted)

    def _on_selection(self) -> None:
        # Focus Event selects with the tree's signals blocked, so this is
        # the user's own row.
        self._reading = bool(self.tree.selectedItems())

    # -- run selection --------------------------------------------------
    def _run_label(self, i: int) -> str:
        label = i18n.tr("Run {number} of {total}").format(
            number=i + 1, total=self._total)
        if i < self.current_index or self._current_state == "ended":
            return label + i18n.tr(" (finished)")
        if self._current_state == "running":
            return label + i18n.tr(" (running)")
        return label + i18n.tr(" (stepping)")

    def _rebuild_combo(self, start: int) -> None:
        """List the runs, from `start` on: the ones before it stand."""
        self._building = True
        if not start:
            self.run_combo.clear()
        for i in range(start, self.current_index + 1):
            if i < self.run_combo.count():
                self.run_combo.setItemText(i, self._run_label(i))
            else:
                self.run_combo.addItem(self._run_label(i), i)
        self._building = False
        self._set_combo_index(self._shown)

    def _set_combo_index(self, i: int) -> None:
        self._building = True
        self.run_combo.setCurrentIndex(min(i, self.run_combo.count() - 1))
        self._building = False

    def _on_combo(self, idx: int) -> None:
        if self._building or idx < 0:
            return
        self._show_run(idx)
        self._update_status()
        self._sync_buttons()
        self.run_selected.emit(idx)

    def _step_run(self, delta: int) -> None:
        target = self.run_combo.currentIndex() + delta
        if 0 <= target < self.run_combo.count():
            self.run_combo.setCurrentIndex(target)

    def _sync_buttons(self) -> None:
        i = self.run_combo.currentIndex()
        n = self.run_combo.count()
        self.prev_button.setEnabled(i > 0)
        self.next_button.setEnabled(0 <= i < n - 1)

    # -- rows -----------------------------------------------------------
    def _lines_of(self, run: int) -> Sequence[str]:
        if run < len(self._runs):
            return self._runs[run]
        return self._current

    def _filter_mode(self) -> str:
        combo = getattr(self, "filter_combo", None)
        data = combo.currentData() if combo is not None else None
        return str(data) if data is not None else "all"

    def _search_text(self) -> str:
        edit = getattr(self, "search_edit", None)
        return edit.text().strip().casefold() if edit is not None else ""

    def _is_filtered(self) -> bool:
        return self._filter_mode() != "all" or bool(self._search_text())

    def _line_matches(self, line: str) -> bool:
        mode = self._filter_mode()
        if mode != "all":
            parts = [p.strip() for p in line.split("\t")]
            kind = parts[1].lower() if len(parts) > 1 else ""
            if mode == "logpoints" and kind != "logpoint":
                return False
            if mode == "events" and kind == "logpoint":
                return False
        needle = self._search_text()
        return not (needle and needle not in line.casefold())

    def offer_logpoint_filter(self, count: int) -> None:
        """Point at the logpoint rows a Continue just wrote."""
        if count <= 0 or self._filter_mode() == "logpoints":
            self.logpoint_offer.setVisible(False)
            return
        self.logpoint_offer.setText(
            (i18n.tr("1 logpoint message added — "
                     "<a href=\"logpoints\">show only logpoints</a>")
             if count == 1 else
             i18n.tr("{count} logpoint messages added — "
                     "<a href=\"logpoints\">show only logpoints</a>")
             ).format(count=count))
        self.logpoint_offer.setVisible(True)

    def show_only_logpoints(self) -> None:
        self.filter_combo.setCurrentIndex(
            self.filter_combo.findData("logpoints"))

    def _on_filter_changed(self, *_args) -> None:
        if hasattr(self, "logpoint_offer"):
            self.logpoint_offer.setVisible(False)
        self._show_run(self._shown)
        self._update_status()
        self._update_filter_empty()

    def _update_filter_empty(self) -> None:
        if not hasattr(self, "filter_empty"):
            return
        blank = self._is_filtered() and self.tree.topLevelItemCount() == 0
        total = len(self._lines_of(self._shown))
        if blank:
            self.filter_empty.setText(
                f"No rows match the selected filter/search for this run "
                f"({total} total events). Clear the search or choose All rows "
                "to see them.")
        self.filter_empty.setVisible(blank)

    def _show_run(self, run: int) -> None:
        """Rebuild the tree from the chosen run (the newest ROW_CAP rows)."""
        self._shown = run
        self._set_combo_index(run)
        self.tree.setUpdatesEnabled(False)
        try:
            blocker = QSignalBlocker(self.tree)
            try:
                self.tree.clear()
            finally:
                blocker.unblock()
            self._highlighted = []
            self._focus_row = None
            self._reading = False
            lines = self._lines_of(run)
            if not self._is_filtered():
                self._filter_rows = []
                start = max(0, len(lines) - self._cap())
                self._cut = start
                self._fed = start
                self._add_rows(lines[start:])
                self._fed = len(lines)
                if self.following:
                    self._apply_highlight(self._last_step_rows(len(lines)))
            else:
                self._cut = 0
                self._fed = len(lines)
                pairs = [(i, ln) for i, ln in enumerate(lines)
                         if self._line_matches(ln)]
                pairs = pairs[-ROW_CAP:]
                self._filter_rows = [i for i, _ln in pairs]
                self._add_rows([ln for _i, ln in pairs])
                if self.following:
                    self._apply_highlight(self._last_step_rows(len(lines)))
        finally:
            self.tree.setUpdatesEnabled(True)
        if self.following:
            if self._follow_latest:
                self.tree.scrollToBottom()
        else:
            self.tree.scrollToTop()

    def _append_finished_rows(self, run: int) -> None:
        """Append a finished run's closing rows without rebuilding the
        tree: Focus Event off must keep the user's selected row and scroll
        position while the run they were reading completes."""
        lines = self._lines_of(run)
        if len(lines) < self._fed:           # the run restarted under us
            self._show_run(run)
            return
        if self._highlighted or self._focus_row is not None:
            self._apply_highlight([])        # a finished run has no current event
        new = lines[self._fed:]
        if not new:
            return
        filtered = self._is_filtered()
        if not filtered:
            visible_new = new
        else:
            visible_new = [ln for ln in new if self._line_matches(ln)]
            self._filter_rows.extend(
                self._fed + i for i, ln in enumerate(new)
                if self._line_matches(ln))
        if visible_new:
            self._add_rows(visible_new)
        self._fed = len(lines)
        self._trim(filtered)

    def _trim(self, filtered: bool) -> None:
        """Keep the tree bounded: the session still holds every line."""
        extra = self.tree.topLevelItemCount() - self._cap()
        if extra <= 0:
            return
        # Taking the current row makes the next one current. That is not the
        # user choosing a row, and each one would be located on the canvas.
        blocker = QSignalBlocker(self.tree)
        try:
            current = self.tree.currentItem()
            if current is not None \
                    and self.tree.indexOfTopLevelItem(current) < extra:
                self.tree.setCurrentIndex(QModelIndex())
                self.tree.clearSelection()
                self._reading = False
            for _ in range(extra):
                self.tree.takeTopLevelItem(0)
        finally:
            blocker.unblock()
        if not filtered:
            self._cut += extra
        elif len(self._filter_rows) >= extra:
            del self._filter_rows[:extra]

    def _append_new_lines(self) -> None:  # noqa: C901
        lines = self._current
        if len(lines) < self._fed:           # the run restarted under us
            self._show_run(self.current_index)
            return
        new = lines[self._fed:]
        if not new:
            return
        filtered = self._is_filtered()
        visible_new = (new if not filtered else
                       [ln for ln in new if self._line_matches(ln)])
        if len(visible_new) >= self._cap():
            # A long Continue: no row on screen now would stay.
            self._show_run(self.current_index)
            return
        if filtered:
            self._filter_rows.extend(
                self._fed + i for i, ln in enumerate(new)
                if self._line_matches(ln))
        if visible_new:
            self._add_rows(visible_new)
        self._fed = len(lines)
        self._trim(filtered)
        if not filtered:
            self._apply_highlight(self._last_step_rows(len(lines), len(new)))
        elif visible_new:
            self._apply_highlight(self._last_step_rows(
                len(lines), len(visible_new)))
        if self._follow_latest:
            self.tree.scrollToBottom()

    def _rows(self) -> list[QTreeWidgetItem]:
        out = []
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            if it is not None:
                out.append(it)
        return out

    def _last_step_rows(self, total: int, n_new: int = 0) -> list[QTreeWidgetItem]:
        """The rows the latest step added (or, on a rebuild, the rows of the
        newest instant)."""
        rows = self._rows()
        if not rows:
            return []
        if n_new:
            return rows[-min(n_new, len(rows)):]
        # Rebuild of the run being stepped: the rows stamped with the
        # newest time.
        stamp = rows[-1].text(0)
        newest = []
        for it in reversed(rows):
            if it.text(0) != stamp:
                break
            newest.append(it)
        return newest[::-1]

    def _add_rows(self, lines: Sequence[str]) -> None:
        from raptor.gui.ui.results import ResultsDock
        c = active_colour()
        for line in lines:
            fields = parse_event_log_line(line)
            item = QTreeWidgetItem(
                self.tree, [*fields[:4], spaced_detail(fields[4])])
            if item.text(1).strip() == "Logpoint":
                _show_logpoint_message(item, c)
                continue
            # Detail is off the right edge of a narrow dock.
            for col in (2, 3, 4):
                item.setToolTip(col, item.text(4))
            colour = ResultsDock._state_colour(item.text(3), c)
            if colour is not None:
                item.setForeground(3, colour)
                # The element name gets the same tint so a state change is
                # visible when the columns are narrow.
                item.setForeground(2, colour)

    def _reset_row(self, item: QTreeWidgetItem, highlighted: bool) -> None:
        """Restore `item` after a focus tint: normal step tint/bold when it
        is still one of the latest step's rows, otherwise plain."""
        try:
            if highlighted:
                tint = QColor(active_colour()["accent"])
                tint.setAlpha(_HIGHLIGHT_ALPHA)
                brush = QBrush(tint)
            else:
                brush = None
            for col in range(self.tree.columnCount()):
                if brush is None:
                    item.setData(col, Qt.ItemDataRole.BackgroundRole, None)
                else:
                    item.setBackground(col, brush)
                f = item.font(col)
                f.setBold(highlighted)
                item.setFont(col, f)
        except RuntimeError:            # trimmed/removed row
            pass

    def _paint_focus_row(self, item: QTreeWidgetItem) -> None:
        """Give the row Focus Event selected a stronger tint than the rest
        of the step's rows; the tree does not have to take keyboard focus
        (Step/Alt shortcuts keep working)."""
        old = self._focus_row
        if old is not None and old is not item:
            self._reset_row(old, old in self._highlighted)
        self._focus_row = item
        tint = QColor(active_colour()["accent"])
        tint.setAlpha(_FOCUS_ALPHA)
        brush = QBrush(tint)
        for col in range(self.tree.columnCount()):
            item.setBackground(col, brush)
            f = QFont(item.font(col))
            f.setBold(True)
            item.setFont(col, f)

    def _apply_highlight(self, items: Sequence[QTreeWidgetItem]) -> None:
        """Tint the latest step's rows (and bold them); clear the old ones."""
        old_focus = self._focus_row
        if old_focus is not None and old_focus not in self._highlighted:
            # A focused row older than the step highlight: its accent and
            # bold are ours too, even though `_highlighted` will not clear it.
            self._reset_row(old_focus, False)
        for it in self._highlighted:
            try:
                for col in range(self.tree.columnCount()):
                    it.setData(col, Qt.ItemDataRole.BackgroundRole, None)
                    f = it.font(col)
                    f.setBold(False)
                    it.setFont(col, f)
            except RuntimeError:            # row already trimmed away
                continue
        tint = QColor(active_colour()["accent"])
        tint.setAlpha(_HIGHLIGHT_ALPHA)
        brush = QBrush(tint)
        for it in items:
            for col in range(self.tree.columnCount()):
                it.setBackground(col, brush)
                f = QFont(it.font(col))
                f.setBold(True)
                it.setFont(col, f)
        self._highlighted = list(items)
        if old_focus is not None and old_focus not in items:
            self._focus_row = None
        elif old_focus is not None:
            self._paint_focus_row(old_focus)

    def _update_status(self) -> None:
        total_lines = len(self._lines_of(self._shown))
        parts = [f"Run {self._shown + 1} of {self._total}"]
        if self.following:
            parts.append(f"t = {self._t:.3f}")
        else:
            parts.append("finished")
        if not self._is_filtered():
            parts.append(f"{total_lines:,} events")
        else:
            shown = self.tree.topLevelItemCount()
            parts.append(f"showing {shown:,} of {total_lines:,} rows")
        text = " · ".join(i18n.translate_source(p) for p in parts)
        if self._cut:
            text += (f" — showing the newest {total_lines - self._cut:,}; "
                     "the full log is in the Results Event Log when the runs end")
        self.status.setText(text)
        self._update_filter_empty()
