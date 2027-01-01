"""Breakpoints dock: debug transport, scope, list and actions."""
from __future__ import annotations

from html import escape
from typing import Any

from PySide6.QtCore import QEvent, QMimeData, QModelIndex, QSize, Qt, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFontMetrics, QIcon, QPainter, QPixmap, QPalette,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog,
    QHBoxLayout,
    QHeaderView, QLabel, QMenu, QPushButton, QSizePolicy,
    QSpinBox, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTabWidget,
    QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from raptor.core.debug.breakpoints import (
    BreakpointRuntime, BreakpointSpec, validate_spec,
)
from raptor.core.debug.model_index import DebugScope, ModelIndex
from raptor.core.debug.refs import ElementKind, ElementRef
from raptor.gui.i18n import tr
from raptor.gui.resources.design_tokens import SPACING, active_colour, px
from raptor.gui.ui.breakpoint_labels import name_label, summary_label
from raptor.gui.widgets.hierarchy_picker import HierarchyTreePicker
from raptor.gui.ui.expr_style import monospace_font, rich_expression_html
from raptor.gui.ui.flow_layout import FlowLayout

#: What `_watch_values` returns for a watch with no paused position to be
#: evaluated at; the panel shows it as "N/A" with a tooltip.
WATCH_NOT_AVAILABLE = "N/A"


GROUP_ROLE = int(Qt.ItemDataRole.UserRole) + 1
OUT_OF_SCOPE_ROLE = int(Qt.ItemDataRole.UserRole) + 2
EXPR_ROLE = int(Qt.ItemDataRole.UserRole) + 3


def _soft_breaks(markup: str) -> str:
    """Allow a line break after . ( , in the text (not the tags): a long
    `block("Pump_A").state` wrapped mid-word ("st" / "ate") in a narrow
    dock, as it has no spaces."""
    import re

    def text_part(m) -> str:
        return re.sub(r"([.(,])(?=\S)", "\\1\u200b", m.group(0))
    return re.sub(r"(?<=>)[^<]+|^[^<]+", text_part, markup)


class _ExpressionDelegate(QStyledItemDelegate):
    """Render a breakpoint/watch row with its expression highlighted.

    The tree keeps plain text for accessibility, tooltips and tests; this
    delegate paints the rich monospace form only on screen.
    """

    @staticmethod
    def _document(option, index, width: int) -> QTextDocument | None:
        payload = index.data(EXPR_ROLE)
        if not isinstance(payload, tuple) or len(payload) != 2:
            return None
        display_text, expr_text = payload
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        brush = index.data(Qt.ItemDataRole.ForegroundRole)
        if selected:
            text_colour = option.palette.color(
                QPalette.ColorRole.HighlightedText)
        elif isinstance(brush, QBrush) and brush.style() != Qt.BrushStyle.NoBrush:
            text_colour = brush.color()
        else:
            text_colour = option.palette.color(QPalette.ColorRole.Text)
        colour_name = text_colour.name()
        text = str(display_text)
        expr = str(expr_text or "")
        if expr and expr in text and not selected:
            at = text.find(expr)
            before, after = text[:at], text[at + len(expr):]
            stripped = before.rstrip()
            if stripped.endswith("—"):
                # "Name — expression": the name gets its own line.
                before = stripped[:-1].rstrip() + "\n"
            markup = (
                f'<span style="color:{colour_name}">'
                f'{escape(before).replace(chr(10), "<br>")}</span>'
                f'{rich_expression_html(expr)}'
                f'<span style="color:{colour_name}">'
                f'{escape(after).replace(chr(10), "<br>")}</span>')
        else:
            # A selected row uses the plain highlight colour: syntax
            # colours (blue keywords especially) vanish on the highlight.
            family = "font-family:monospace" if expr else ""
            markup = (
                f'<span style="color:{colour_name};{family}">'
                f'{escape(text).replace(chr(10), "<br>")}</span>')
        markup = _soft_breaks(markup)
        doc = QTextDocument()
        doc.setDocumentMargin(0)
        # A group row has no expression: it wraps in the normal font.
        doc.setDefaultFont(monospace_font() if expr else option.font)
        doc.setHtml(markup)
        doc.setTextWidth(max(10, width))
        return doc

    def paint(self, painter, option, index) -> None:  # noqa: N802
        content = option.rect.adjusted(4, 2, -4, -2)
        doc = self._document(option, index, content.width())
        if doc is None:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt,
                          painter, widget)
        # Centred in the row, as the other columns' text is: rows are at
        # least 36 px, so a one-line expression sat above its value.
        spare = content.height() - doc.size().height()
        painter.save()
        painter.setClipRect(option.rect)
        painter.translate(content.left(), content.top() + max(0.0, spare / 2))
        doc.drawContents(painter)
        painter.restore()

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        base = super().sizeHint(option, index)
        view = option.widget
        width = option.rect.width()
        if width <= 0 and isinstance(view, QTreeWidget):
            width = view.columnWidth(index.column())
        doc = self._document(option, index, max(10, width - 8))
        if doc is None:
            return base
        return QSize(base.width(),
                     max(base.height(), px(36),
                         int(doc.size().height()) + 6))


class _BreakpointTree(QTreeWidget):
    edit_key = Signal(str)
    delete_key = Signal(str)
    group_edit_key = Signal(str)
    group_delete_key = Signal(str)

    def event(self, event) -> bool:  # noqa: N802
        # Delete is the main window's shortcut for the canvas selection.
        # With the focus in this list it is the list's own key.
        if event.type() == QEvent.Type.ShortcutOverride \
                and event.key() == Qt.Key.Key_Delete \
                and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        item = self.currentItem()
        bid = (str(item.data(0, Qt.ItemDataRole.UserRole))
               if item is not None else "")
        is_group = bool(item is not None and item.data(0, GROUP_ROLE) == "group")
        if bid and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            (self.group_edit_key if is_group else self.edit_key).emit(bid)
            return
        if bid and event.key() == Qt.Key.Key_Delete:
            (self.group_delete_key if is_group else self.delete_key).emit(bid)
            return
        super().keyPressEvent(event)


class BreakpointsPanel(QWidget):
    """The Breakpoints dock's list, transport and scope controls."""

    add_requested = Signal()
    edit_requested = Signal(str)
    delete_requested = Signal(str)
    duplicate_requested = Signal(str)
    show_requested = Signal(str)
    toggle_requested = Signal(str, bool)
    active_changed = Signal(bool)
    scope_requested = Signal(object)
    transport_requested = Signal(str)
    watch_changed = Signal(list)
    export_requested = Signal()
    import_requested = Signal()
    chips_toggled = Signal(bool)
    watch_make_breakpoint = Signal(str)
    refs_dropped = Signal(list)
    group_new_requested = Signal()
    group_edit_requested = Signal(str)
    group_toggle_requested = Signal(str, bool)
    group_remove_requested = Signal(str)
    delete_all_requested = Signal()

    def __init__(self, parent: QWidget | None = None):  # noqa: PLR0915
        super().__init__(parent)
        self._specs: list[BreakpointSpec] = []
        self._runtime: dict[str, BreakpointRuntime] = {}
        self._paused_ids: set[str] = set()
        self._in_scope: dict[str, bool] = {}
        self._index: ModelIndex | None = None
        self._building = False
        self._read_only = False
        self._pause_enabled = False
        self._watch: list[str] = []
        self._watch_values: list[tuple[str, str, bool]] = []
        self._groups: list[dict] = []
        app = QApplication.instance()
        if app is not None:
            # A selected row stays highlighted only while you work in the
            # dock: clicking the canvas (or anywhere else in the window)
            # clears it, as an editor's selection does.
            app.focusChanged.connect(self._on_app_focus_changed)  # type: ignore[attr-defined]
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.bp_page = QWidget()
        lay = QVBoxLayout(self.bp_page)
        lay.setContentsMargins(SPACING["sm"], SPACING["xs"],
                               SPACING["sm"], SPACING["sm"])
        lay.setSpacing(4)

        # Contextual debug transport (same commands as the Debug ribbon).
        transport = FlowLayout()
        transport.setSpacing(2)
        self.transport_buttons: dict[str, QToolButton] = {}
        for key, symbol, label, tip in (
                ("continue", "Continue", "Continue",
                 "Continue until a breakpoint fires or the run ends"),
                ("pause", "Pause", "Pause",
                 "Pause Continue after the current scheduler entry"),
                ("step", "Step", "Step",
                 "Advance one scheduler entry"),
                ("next_time", "Next Time", "Next Time",
                 "Go to the next moment of simulation time and finish "
                 "everything due then")):
            btn = QToolButton()
            btn.setText(symbol)
            btn.setToolTip(f"{tr(label)} — {tr(tip)}")
            btn.setAccessibleName(label)
            btn.setAutoRaise(True)
            btn.setMinimumHeight(px(26))
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            btn.clicked.connect(
                lambda _c=False, k=key: self.transport_requested.emit(k))
            transport.addWidget(btn)
            self.transport_buttons[key] = btn
        transport.addStretch(1)
        self.more_button = QToolButton()
        self.more_button.setText("⋯")
        self.more_button.setToolTip("More breakpoint actions")
        self.more_button.setAccessibleName("More breakpoint actions")
        self.more_button.setAutoRaise(True)
        self.more_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more_menu = QMenu(self.more_button)
        self.new_group_action = self.more_menu.addAction("New group…")
        self.new_group_action.triggered.connect(self.group_new_requested)
        self.more_menu.addSeparator()
        self.duplicate_action = self.more_menu.addAction("Duplicate")
        self.duplicate_action.triggered.connect(self._duplicate_selected)
        self.more_menu.addSeparator()
        self.export_action = self.more_menu.addAction("Export breakpoints…")
        self.export_action.triggered.connect(self.export_requested)
        self.import_action = self.more_menu.addAction("Import breakpoints…")
        self.import_action.triggered.connect(self.import_requested)
        self.chips_action = self.more_menu.addAction("Show canvas chips")
        self.chips_action.setCheckable(True)
        self.chips_action.setChecked(True)
        self.chips_action.toggled.connect(self.chips_toggled)
        self.more_button.setMenu(self.more_menu)
        transport.addWidget(self.more_button)
        lay.addLayout(transport)

        self.stop_note = QLabel("")
        self.stop_note.setObjectName("SectionNote")
        self.stop_note.setWordWrap(True)
        self.stop_note.setVisible(False)
        lay.addWidget(self.stop_note)

        self.active_box = QCheckBox("Breakpoints active")
        self.active_box.setChecked(True)
        self.active_box.setToolTip(
            "Turn every breakpoint on or off without losing individual "
            "choices. Disabled breakpoints stay saved in the model.")
        self.active_box.toggled.connect(self._on_active)
        lay.addWidget(self.active_box)

        # Dock-wide stop scope.
        scope_row = QHBoxLayout()
        scope_row.setContentsMargins(0, 0, 0, 0)
        scope_label = QLabel("Scope:")
        scope_label.setToolTip(
            "Only breakpoints whose elements are inside this scope can "
            "pause. The simulation still processes every event. Conditions "
            "with only global fields (time, run, system, resources, spare "
            "pools, phases, capacity) are not filtered.")
        scope_row.addWidget(scope_label)
        self.scope_combo = QComboBox()
        self.scope_combo.setAccessibleName("Breakpoint stop scope")
        self.scope_combo.setToolTip(scope_label.toolTip())
        self.scope_combo.addItem("All levels", "all")
        self.scope_combo.addItem("Current hierarchy", "current")
        self.scope_combo.addItem("Subtree…", "subtree")
        self.scope_combo.addItem("Depth ≤", "depth")
        scope_row.addWidget(self.scope_combo, 1)
        lay.addLayout(scope_row)
        scope_extra = QHBoxLayout()
        scope_extra.setContentsMargins(0, 0, 0, 0)
        self.scope_in_label = QLabel("In:")
        scope_extra.addWidget(self.scope_in_label)
        self.scope_target_combo = HierarchyTreePicker(home_text="")
        self.scope_target_combo.setAccessibleName("Scope hierarchy")
        self.scope_target_combo.setToolTip("Hierarchy whose subtree is in scope")
        scope_extra.addWidget(self.scope_target_combo, 1)
        self.scope_depth_label = QLabel("Levels:")
        scope_extra.addWidget(self.scope_depth_label)
        self.scope_depth_spin = QSpinBox()
        self.scope_depth_spin.setRange(1, 12)
        self.scope_depth_spin.setValue(1)
        self.scope_depth_spin.setAccessibleName("Scope depth")
        self.scope_depth_spin.setToolTip(
            "Home canvas = level 1; elements inside a hierarchy add one level")
        scope_extra.addWidget(self.scope_depth_spin)
        lay.addLayout(scope_extra)
        self.scope_combo.currentIndexChanged.connect(self._scope_ui_changed)
        self.scope_target_combo.currentIndexChanged.connect(
            self._scope_ui_changed)
        self.scope_depth_spin.valueChanged.connect(self._scope_ui_changed)

        self._idle_note = tr(
            "Continue, Step, Next Time, Multi and Run to time stop at any "
            "enabled breakpoint. Add another breakpoint for another "
            "condition.")
        self.note = QLabel(self._idle_note)
        self.note.setObjectName("SectionNote")
        self.note.setWordWrap(True)
        self.note.setSizePolicy(QSizePolicy.Policy.Preferred,
                                QSizePolicy.Policy.Minimum)
        lay.addWidget(self.note)

        self.tree = _BreakpointTree()
        self.tree.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.tree.setHeaderLabels(["Enabled", "Breakpoint", "Paused/Matched"])
        header_item = self.tree.headerItem()
        header_item.setToolTip(
            2, tr("Matched: how often the condition was met in this stepped "
                  "session.\nPaused: how many of those stopped the run (Hit "
                  "policy can skip some).\nA logpoint shows Logged/Matched."))
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setWordWrap(True)
        self.tree.setUniformRowHeights(False)
        self.tree.setColumnWidth(0, px(64))
        self.tree.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setAccessibleName("Breakpoints")
        self.tree.setItemDelegateForColumn(1, _ExpressionDelegate(self.tree))
        # Wrapped rows change height with the column width.
        self.tree.header().sectionResized.connect(
            lambda *_args: self.tree.doItemsLayout())
        self.tree.itemChanged.connect(self._on_item_changed)
        self.tree.itemDoubleClicked.connect(self._on_double_clicked)
        self.tree.itemSelectionChanged.connect(self._sync_buttons)
        self.tree.itemClicked.connect(self._on_item_clicked)
        self.tree.edit_key.connect(self.edit_requested)
        self.tree.delete_key.connect(self.delete_requested)
        self.tree.group_edit_key.connect(self.group_edit_requested)
        self.tree.group_delete_key.connect(self.group_remove_requested)
        header = self.tree.headerItem()
        if header is not None:
            header.setToolTip(0, tr("Turn this breakpoint on or off"))
            header.setToolTip(2, tr(
                "Paused: how often this breakpoint stopped an advance. "
                "Logged: how often a logpoint wrote a message. Matched: how "
                "often its condition became true, including ignored matches."))
        lay.addWidget(self.tree, 1)

        self._empty_text = tr(
            "No breakpoints. Select elements on the canvas and choose "
            "Breakpoint… from the right-click menu, or create one here.")
        self.empty = QLabel(self._empty_text)
        self.empty.setObjectName("SectionNote")
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.empty.setSizePolicy(QSizePolicy.Policy.Preferred,
                                 QSizePolicy.Policy.Expanding)
        lay.addWidget(self.empty, 1)

        lay.addLayout(self._build_buttons())
        self.tabs.addTab(self.bp_page, "Breakpoints")
        self.tabs.currentChanged.connect(lambda _i: self._sync_buttons())
        self._build_watch_page()
        root.addWidget(self.tabs)
        self.drop_hint = QLabel(
            "Drop to create a breakpoint from the selected elements "
            "(Ctrl+Shift drag)")
        self.drop_hint.setObjectName("SectionNote")
        self.drop_hint.setWordWrap(True)
        self.drop_hint.setVisible(False)
        root.addWidget(self.drop_hint)
        self.setAcceptDrops(True)
        self.tree.setAcceptDrops(False)
        self._sync_scope_widgets()
        self._sync_buttons()

    def _build_watch_page(self) -> None:  # noqa: PLR0915
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(SPACING["sm"], SPACING["xs"],
                               SPACING["sm"], SPACING["sm"])
        lay.setSpacing(4)
        self.watch_note = QLabel(
            "Values update when the simulation pauses. Invalid expressions "
            "show their reason.")
        self.watch_note.setObjectName("SectionNote")
        self.watch_note.setWordWrap(True)
        lay.addWidget(self.watch_note)
        self.watch_tree = QTreeWidget()
        self.watch_tree.setHeaderLabels(["Watch expression", "Value"])
        self.watch_tree.headerItem().setTextAlignment(
            1, Qt.AlignmentFlag.AlignCenter)
        self.watch_tree.setRootIsDecorated(False)
        self.watch_tree.setWordWrap(True)
        self.watch_tree.setAlternatingRowColors(True)
        self.watch_tree.setAccessibleName("Watch expressions")
        wh = self.watch_tree.header()
        wh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        wh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.watch_tree.header().sectionResized.connect(
            lambda *_args: self.watch_tree.doItemsLayout())
        self.watch_tree.setItemDelegateForColumn(
            0, _ExpressionDelegate(self.watch_tree))
        self.watch_tree.itemSelectionChanged.connect(self._sync_watch_buttons)
        self.watch_tree.itemChanged.connect(self._on_watch_item_changed)
        self._rendering_watch = False
        lay.addWidget(self.watch_tree, 1)
        # The breakpoint editor in one line: suggestions as you type,
        # syntax colours, every error underlined. Edit… opens it full size.
        from raptor.gui.ui.expr_editor import ExpressionLine
        entry = QHBoxLayout()
        entry.setContentsMargins(0, 0, 0, 0)
        self.watch_edit = ExpressionLine()
        self.watch_edit.set_value_mode(True)
        self.watch_edit.setPlaceholderText('e.g. time or block("<name>").state')
        self.watch_edit.setToolTip(tr(
            "A value to show at each pause: Ctrl+Space for suggestions, "
            "Enter adds it"))
        self.watch_edit.setAccessibleName("New watch expression")
        self.watch_edit.submitted.connect(self._add_watch)
        # Why the entry is not valid, under the list (the ✗ alone did not
        # say).
        self.watch_edit.validation_changed.connect(self._on_watch_entry_check)
        if self._index is not None:
            self.watch_edit.set_context(self._index)
        entry.addWidget(self.watch_edit, 1)
        self.watch_editor_button = QPushButton(tr("Edit…"))
        self.watch_editor_button.setToolTip(tr(
            "Write the watch expression in the full editor: several "
            "lines, Format, Wrap and the expression help"))
        self.watch_editor_button.clicked.connect(self._open_watch_editor)
        entry.addWidget(self.watch_editor_button)
        lay.addLayout(entry)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        self.watch_add_button = QPushButton("Add")
        self.watch_remove_button = QPushButton("Remove")
        self.watch_make_button = QPushButton("Make breakpoint…")
        self.watch_add_button.clicked.connect(self._add_watch)
        self.watch_remove_button.clicked.connect(self._remove_watch)
        self.watch_make_button.clicked.connect(self._make_watch_breakpoint)
        row.addWidget(self.watch_add_button)
        row.addWidget(self.watch_remove_button)
        row.addStretch(1)
        row.addWidget(self.watch_make_button)
        lay.addLayout(row)
        self.tabs.addTab(page, "Watch")
        self._render_watch()

    def _render_watch(self) -> None:
        if not hasattr(self, "watch_tree"):
            return
        values = {expr: (text, ok) for expr, text, ok in self._watch_values}
        self._rendering_watch = True
        try:
            self.watch_tree.clear()
            for expr in self._watch:
                text, ok = values.get(expr, (WATCH_NOT_AVAILABLE, True))
                if text == WATCH_NOT_AVAILABLE:
                    # No paused position to evaluate at. It used to show
                    # "—", which read as underscores.
                    text = tr("N/A")
                    tip = tr("No value yet: watch values are worked out "
                             "when the run pauses")
                else:
                    tip = text
                item = QTreeWidgetItem([expr, text])
                item.setData(0, Qt.ItemDataRole.UserRole, expr)
                item.setToolTip(0, expr)
                item.setToolTip(1, tip)
                # A value is centred under its heading; a reason (an
                # invalid expression) is a sentence, so it reads from the
                # left.
                item.setTextAlignment(
                    1, (Qt.AlignmentFlag.AlignCenter if ok
                        else Qt.AlignmentFlag.AlignLeft
                        | Qt.AlignmentFlag.AlignVCenter))
                item.setData(0, EXPR_ROLE, (expr, expr))
                item.setFont(0, monospace_font())
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
                if not ok:
                    item.setForeground(1, QColor(active_colour()["stop"]))
                self.watch_tree.addTopLevelItem(item)
        finally:
            self._rendering_watch = False
        self._sync_watch_buttons()

    def update_watch_values(self, values: list[tuple[str, str, bool]]) -> None:
        self._watch_values = list(values or [])
        self._render_watch()

    def _on_watch_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._rendering_watch or item is None or column != 0:
            return
        if getattr(self, "_read_only", False):
            self._render_watch()
            return
        old = str(item.data(0, Qt.ItemDataRole.UserRole) or "")
        new = item.text(0).strip()
        if not new:
            self.watch_note.setText(
                tr("A watch expression cannot be empty."))
            self.watch_note.setVisible(True)
            self._render_watch()
            return
        if new == old:
            return
        if new in self._watch and new != old:
            self.watch_note.setText(
                tr("That expression is already in the watch list."))
            self.watch_note.setVisible(True)
            self._render_watch()
            return
        if old in self._watch:
            self._watch[self._watch.index(old)] = new
        item.setData(0, Qt.ItemDataRole.UserRole, new)
        item.setToolTip(0, new)
        self.watch_changed.emit(list(self._watch))

    def _sync_watch_buttons(self) -> None:
        if not hasattr(self, "watch_add_button"):
            return
        ro = bool(getattr(self, "_read_only", False))
        selected = self.watch_tree.currentItem() is not None
        self.watch_add_button.setEnabled(not ro)
        self.watch_edit.setEnabled(not ro)
        if hasattr(self, "watch_editor_button"):
            self.watch_editor_button.setEnabled(not ro)
        self.watch_remove_button.setEnabled(selected and not ro)
        self.watch_make_button.setEnabled(selected and not ro)

    def _add_watch(self) -> None:
        expr = self.watch_edit.text().strip()
        if not expr:
            self.watch_note.setText(
                "Enter an expression above, then select Add (for example "
                "time or block(\"Pump_A\").state).")
            self.watch_note.setVisible(True)
            self.watch_edit.setFocus()
            return
        if expr in self._watch:
            self.watch_note.setText(
                tr("That expression is already in the watch list."))
            self.watch_note.setVisible(True)
            self.watch_edit.selectAll()
            self.watch_edit.setFocus()
            for i in range(self.watch_tree.topLevelItemCount()):
                item = self.watch_tree.topLevelItem(i)
                if item is not None and item.text(0) == expr:
                    self.watch_tree.setCurrentItem(item)
                    break
            return
        self.watch_note.setText(
            "Values update when the simulation pauses. Invalid expressions "
            "show their reason.")
        if expr not in self._watch:
            self._watch.append(expr)
        self.watch_edit.clear()
        self._render_watch()
        self.watch_changed.emit(list(self._watch))

    def _on_watch_entry_check(self, ok: bool, message: str) -> None:
        if ok or not self.watch_edit.text().strip():
            self.watch_note.setText(tr(
                "Values update when the simulation pauses. Invalid "
                "expressions show their reason."))
            return
        self.watch_note.setText(message)
        self.watch_note.setVisible(True)

    def _open_watch_editor(self) -> None:
        """The full expression editor for the watch entry; OK copies the
        expression back (on one line) and adds it."""
        from PySide6.QtWidgets import QDialogButtonBox

        from raptor.gui.ui.expr_editor import ExpressionEdit
        dlg = QDialog(self)
        dlg.setWindowTitle(tr("Watch expression"))
        lay = QVBoxLayout(dlg)
        editor = ExpressionEdit(dlg)
        editor.set_value_mode(True)
        editor.setAccessibleName(tr("Watch expression"))
        editor.setPlaceholderText(
            'e.g. capacity.lost or block("<name>").state')
        editor.set_context(self._index)
        lay.addWidget(editor.tool_row())
        lay.addWidget(editor, 1)
        message = QLabel("", dlg)
        message.setObjectName("SectionNote")
        message.setWordWrap(True)
        editor.validation_changed.connect(
            lambda _ok, msg: message.setText(msg))
        lay.addWidget(message)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel, dlg)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(
            tr("Add to Watch"))
        from raptor.gui.ui.expression_help import show_expression_help
        help_button = buttons.addButton(
            tr("Expression help"), QDialogButtonBox.ButtonRole.ActionRole)
        from raptor.gui.ui.dialog_help import add_help_button
        add_help_button(dlg, buttons)
        help_button.clicked.connect(lambda: show_expression_help(dlg))
        editor.help_requested.connect(lambda: show_expression_help(dlg))
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)
        editor.set_expression(self.watch_edit.text())
        editor.setMinimumHeight(110)
        dlg.resize(560, 260)
        self._watch_editor: QDialog | None = dlg
        if dlg.exec() == QDialog.DialogCode.Accepted and editor.expression():
            self.watch_edit.setText(editor.expression())
            self._add_watch()
        self._watch_editor = None

    def _remove_watch(self) -> None:
        item = self.watch_tree.currentItem()
        if item is None:
            return
        expr = str(item.data(0, Qt.ItemDataRole.UserRole))
        if expr in self._watch:
            self._watch.remove(expr)
        self._render_watch()
        self.watch_changed.emit(list(self._watch))

    def _make_watch_breakpoint(self) -> None:
        item = self.watch_tree.currentItem()
        if item is not None:
            self.watch_make_breakpoint.emit(
                str(item.data(0, Qt.ItemDataRole.UserRole)))

    def _build_buttons(self) -> FlowLayout:
        buttons = FlowLayout()      # a second row where the words are longer
        self.add_button = QPushButton("New…")
        self.edit_button = QPushButton("Edit…")
        self.delete_button = QPushButton("Delete")
        self.delete_all_button = QPushButton("Delete All")
        self.show_button = QPushButton("Show")
        self.show_button.setToolTip(
            "Show the selected breakpoint's element on the canvas")
        self.add_button.setToolTip(
            "Create a breakpoint from the current canvas selection")
        self.edit_button.setToolTip("Change the selected breakpoint")
        self.delete_button.setToolTip(
            "Remove the selected breakpoint (asks first; undoable)")
        self.delete_all_button.setToolTip(
            "Remove all breakpoints (asks first; undoable)")
        self.add_button.clicked.connect(self.add_requested)
        self.edit_button.clicked.connect(self._edit_selected)
        self.delete_button.clicked.connect(self._delete_selected)
        self.delete_all_button.clicked.connect(self.delete_all_requested)
        self.show_button.clicked.connect(self._show_selected)
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.edit_button)
        buttons.addWidget(self.delete_button)
        buttons.addWidget(self.delete_all_button)
        buttons.addWidget(self.show_button)
        buttons.addStretch(1)
        return buttons

    # -- selection helpers ---------------------------------------------
    def _on_double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if column != 1:
            return
        bid = str(item.data(0, Qt.ItemDataRole.UserRole))
        if item.data(0, GROUP_ROLE) == "group":
            self.group_edit_requested.emit(bid)
        else:
            self.edit_requested.emit(bid)

    def _on_app_focus_changed(self, _old, new) -> None:
        try:
            if new is None or self.isAncestorOf(new):
                return
            # A dialog or menu opened from the dock (Edit, the row menu)
            # is not "elsewhere": the rule it acts on stays selected.
            if isinstance(new.window(), (QDialog, QMenu)) \
                    or new.window().windowType() == Qt.WindowType.Popup:
                return
            if self.tree.selectedItems():
                self.tree.clearSelection()
                self.tree.setCurrentItem(None)  # type: ignore[call-overload]
                self._sync_buttons()
        except RuntimeError:          # the dock is being destroyed
            pass

    def _selected_item(self):
        selected = self.tree.selectedItems()
        current = self.tree.currentItem()
        if current is not None and current in selected:
            return current
        return selected[0] if selected else None

    def selected_group_id(self) -> str | None:
        item = self._selected_item()
        if item is not None and item.data(0, GROUP_ROLE) == "group":
            return str(item.data(0, Qt.ItemDataRole.UserRole))
        return None

    def _edit_selected(self) -> None:
        gid = self.selected_group_id()
        if gid:
            self.group_edit_requested.emit(gid)
            return
        bid = self.selected_id()
        if bid:
            self.edit_requested.emit(bid)

    def _delete_selected(self) -> None:
        gid = self.selected_group_id()
        if gid:
            self.group_remove_requested.emit(gid)
            return
        bid = self.selected_id()
        if bid:
            self.delete_requested.emit(bid)

    def _show_selected(self) -> None:
        bid = self.selected_id()
        if bid:
            self.show_requested.emit(bid)

    def _duplicate_selected(self) -> None:
        bid = self.selected_id()
        if bid:
            self.duplicate_requested.emit(bid)

    def _on_item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        _ = item, column
        # A normal click selects the row; double-click/Enter edits.

    def _sync_scope_widgets(self) -> None:
        mode = str(self.scope_combo.currentData() or "all")
        self.scope_target_combo.setVisible(mode == "subtree")
        self.scope_in_label.setVisible(mode == "subtree")
        self.scope_depth_spin.setVisible(mode == "depth")
        self.scope_depth_label.setVisible(mode == "depth")

    def _scope_ui_changed(self, *_args) -> None:
        self._sync_scope_widgets()
        if self._building or self._read_only:
            return
        self.scope_requested.emit(self._build_scope_from_ui())

    def _build_scope_from_ui(self) -> DebugScope:
        mode = str(self.scope_combo.currentData() or "all")
        if mode == "subtree":
            ref = self.scope_target_combo.currentData()
            if isinstance(ref, ElementRef):
                return DebugScope("subtree", ref.id, ref.path, ref.name)
            mode = "all"
        if mode == "depth":
            return DebugScope("depth", depth=int(self.scope_depth_spin.value()))
        if mode == "current":
            return DebugScope("current")
        return DebugScope()

    def _set_scope_ui(self, scope: DebugScope) -> None:
        idx = self.scope_combo.findData(scope.mode or "all")
        self.scope_combo.setCurrentIndex(max(0, idx))
        if scope.mode == "subtree" and scope.hierarchy_id is not None:
            for i in range(self.scope_target_combo.count()):
                ref = self.scope_target_combo.itemData(i)
                if isinstance(ref, ElementRef) and ref.id == scope.hierarchy_id:
                    self.scope_target_combo.setCurrentIndex(i)
                    break
        elif scope.mode == "subtree" and scope.hierarchy_name:
            i = self.scope_target_combo.findText(scope.hierarchy_name)
            if i >= 0:
                self.scope_target_combo.setCurrentIndex(i)
        if scope.mode == "depth":
            self.scope_depth_spin.setValue(max(1, int(scope.depth)))
        self._sync_scope_widgets()

    def set_scope_options(self, index: ModelIndex | None,
                          current_hierarchy: ElementRef | None) -> None:
        self._index = index
        if hasattr(self, "watch_edit"):
            self.watch_edit.set_context(index)
        self.scope_target_combo.blockSignals(True)
        self.scope_target_combo.clear()
        max_depth = 1
        if index is not None:
            for ref in index.kind_refs(ElementKind.HIER):
                self.scope_target_combo.addItem(index.label_for(ref), ref)
            max_depth = max(
                [int(info.get("depth", 1)) for info in index.hiers.values()]
                or [1]) + 1
        self.scope_target_combo.blockSignals(False)
        self.scope_depth_spin.setMaximum(max(1, max_depth + 1))
        model = self.scope_combo.model()
        i = self.scope_combo.findData("current")
        if i >= 0 and hasattr(model, "item"):
            item = model.item(i)
            if item is not None:
                if current_hierarchy is None:
                    item.setEnabled(False)
                    item.setToolTip(
                        "Open a hierarchy on the canvas to use Current "
                        "hierarchy")
                else:
                    item.setEnabled(True)
                    item.setToolTip(
                        f"Only elements in {current_hierarchy.label()}")
        si = self.scope_combo.findData("subtree")
        if si >= 0 and hasattr(model, "item"):
            item = model.item(si)
            if item is not None:
                has_h = self.scope_target_combo.count() > 0
                item.setEnabled(has_h)
                item.setToolTip(
                    "Choose a hierarchy subtree" if has_h
                    else "This model has no hierarchies")

    def set_transport_state(self, *, can_continue: bool | None = None,
                            pause_enabled: bool | None = None) -> None:
        if pause_enabled is not None:
            self._pause_enabled = bool(pause_enabled)
        if can_continue is not None:
            self._can_continue = bool(can_continue)
        can = bool(getattr(self, "_can_continue", False))
        running = self._read_only
        self.transport_buttons["continue"].setEnabled(can and not running)
        self.transport_buttons["step"].setEnabled(not running)
        self.transport_buttons["next_time"].setEnabled(not running)
        self.transport_buttons["pause"].setEnabled(
            running and self._pause_enabled)
        self.transport_buttons["continue"].setToolTip(
            "Continue until a breakpoint fires or the run ends"
            if can else
            "Continue needs at least one enabled, valid breakpoint")

    # -- stop report / paused highlight --------------------------------
    def _sync_stop_note_height(self) -> None:
        if not hasattr(self, "stop_note"):
            return
        if self.stop_note.isHidden() or not self.stop_note.text():
            self.stop_note.setMinimumHeight(0)
            return
        width = max(60, self.width() - 2 * SPACING["sm"])
        needed = self.stop_note.heightForWidth(width)
        metric = self.stop_note.fontMetrics().boundingRect(
            0, 0, width, 10_000, Qt.TextFlag.TextWordWrap,
            self.stop_note.text()).height() + 4
        self.stop_note.setMinimumHeight(max(0, needed, metric))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._sync_stop_note_height()

    def show_stop(self, text: str, *, matched_ids: Any = (),
                  sticky: bool = False) -> None:
        self._stop_sticky = bool(sticky) and bool(text)
        self.stop_note.setText(text)
        self.stop_note.setVisible(bool(text))
        self._sync_stop_note_height()
        self._paused_ids = set(matched_ids or ())
        if self._paused_ids:
            self.tree.clearSelection()
            self._sync_buttons()
        self._apply_paused_highlight()

    def clear_stop(self) -> None:
        self._stop_sticky = False
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            if item is not None and item.text(1).startswith("⏸ "):
                item.setText(1, item.text(1)[2:])
        self._paused_ids = set()
        self.show_stop("")

    def reveal_paused(self) -> None:
        if not self._paused_ids:
            return
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            if item is None:
                continue
            if str(item.data(0, Qt.ItemDataRole.UserRole)) in self._paused_ids:
                self.tree.clearSelection()
                try:
                    self.tree.setCurrentIndex(QModelIndex())
                except RuntimeError:
                    pass
                self.tree.scrollToItem(
                    item, QAbstractItemView.ScrollHint.PositionAtCenter)
                self._sync_buttons()
                return

    def _pause_icon(self) -> QIcon:
        icon = getattr(self, "_pause_icon_cache", None)
        if icon is not None:
            return icon
        pixmap = QPixmap(14, 14)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QColor(active_colour()["warn"]))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(2, 2, 4, 10, 1, 1)
        painter.drawRoundedRect(8, 2, 4, 10, 1, 1)
        painter.end()
        icon = QIcon(pixmap)
        self._pause_icon_cache = icon
        return icon

    def _apply_paused_highlight(self) -> None:
        colour = QColor(active_colour()["warn"])
        icon = self._pause_icon() if self._paused_ids else QIcon()
        self._building = True
        try:
            for i in range(self.tree.topLevelItemCount()):
                item = self.tree.topLevelItem(i)
                if item is None:
                    continue
                paused = (str(item.data(0, Qt.ItemDataRole.UserRole))
                          in self._paused_ids)
                item.setIcon(0, icon if paused else QIcon())
                spec = next((s for s in self._specs
                             if s.id == item.data(
                                 0, Qt.ItemDataRole.UserRole)), None)
                error = validate_spec(spec) if spec is not None else None
                out_of_scope = bool(
                    item.data(0, OUT_OF_SCOPE_ROLE))
                tint = QColor(colour)
                tint.setAlpha(46)
                for column in range(3):
                    # A tint on the whole row: the amber text alone did not
                    # show on a row that is all syntax-coloured condition.
                    item.setData(column, Qt.ItemDataRole.BackgroundRole,
                                 QBrush(tint) if paused else None)
                    if paused:
                        item.setForeground(column, QBrush(colour))
                        font = item.font(column)
                        font.setBold(True)
                        item.setFont(column, font)
                    else:
                        if column == 1 and error:
                            item.setForeground(
                                column, QBrush(active_colour()["stop"]))
                        elif column == 1 and out_of_scope:
                            item.setForeground(
                                column, QBrush(active_colour()["muted"]))
                        else:
                            item.setData(
                                column,
                                Qt.ItemDataRole.ForegroundRole, None)
                        font = item.font(column)
                        font.setBold(False)
                        item.setFont(column, font)
        finally:
            self._building = False

    def focus_list(self) -> None:
        if self.tree.topLevelItemCount():
            self.tree.setFocus()
        else:
            self.add_button.setFocus()

    @staticmethod
    def _row_text(spec: BreakpointSpec) -> tuple[str, str]:  # noqa: C901
        name = name_label(spec)
        summary = summary_label(spec)
        extras: list[str] = []
        action = getattr(spec, "action", "pause")
        if action == "log":
            extras.append(tr("Logpoint"))
        elif action == "log_pause":
            extras.append(tr("Logs and pauses"))
        if spec.ignore_first:
            extras.append(tr("skip first {count}").format(
                count=spec.ignore_first))
        if getattr(spec, "every_n", 1) > 1:
            extras.append(tr("every {count}").format(count=spec.every_n))
        if getattr(spec, "fire_on", "rising_edge") == "level":
            extras.append(tr("while true"))
        if getattr(spec, "timing", "entry") == "instant":
            extras.append(tr("end of instant"))
        if getattr(spec, "run_from", None) == getattr(spec, "run_to", None) \
                and getattr(spec, "run_from", None) is not None:
            extras.append(tr("run {run} only").format(run=spec.run_from))
        elif getattr(spec, "run_from", None) is not None \
                or getattr(spec, "run_to", None) is not None:
            a = spec.run_from or 1
            b = spec.run_to if spec.run_to is not None else "…"
            extras.append(tr("runs {a}–{b}").format(a=a, b=b))
        if extras:
            summary = f"{summary} · " + " · ".join(extras)
        if name == summary:
            return name, name
        if summary.startswith(name) and len(name) > 0:
            return name, summary
        return name, f"{name} — {summary}"

    def select_breakpoint(self, bid: str) -> None:
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            if item is None:
                continue
            if str(item.data(0, Qt.ItemDataRole.UserRole)) == bid:
                self.tree.setCurrentItem(item)
                self.tree.scrollToItem(item)
                self._sync_buttons()
                return

    def selected_id(self) -> str | None:
        item = self._selected_item()
        if item is None or item.data(0, GROUP_ROLE) == "group":
            return None
        return str(item.data(0, Qt.ItemDataRole.UserRole))

    # -- state rendering -----------------------------------------------
    def set_state(self, specs: Any, runtime: Any, *, active: bool,  # noqa: C901, PLR0912, PLR0915
                  read_only: bool, scope: DebugScope | None = None,
                  index: ModelIndex | None = None,
                  in_scope: dict[str, bool] | None = None,
                  current_hierarchy: ElementRef | None = None,
                  watch: list[str] | None = None,
                  watch_values: list[tuple[str, str, bool]] | None = None,
                  groups: list[dict] | None = None,
                  can_continue: bool | None = None,
                  pause_enabled: bool | None = None) -> None:
        selected = self.selected_id()
        scroll = self.tree.verticalScrollBar().value()
        self._specs = list(specs)
        self._runtime = dict(runtime or {})
        self._in_scope = dict(in_scope or {})
        if watch is not None:
            self._watch = [str(w) for w in watch]
        self._watch_values = list(watch_values or [])
        if groups is not None:
            self._groups = [dict(g) for g in groups]
        self._building = True
        try:
            self.active_box.blockSignals(True)
            self.active_box.setChecked(bool(active))
            self.active_box.blockSignals(False)
            self.scope_combo.blockSignals(True)
            self.scope_target_combo.blockSignals(True)
            self.scope_depth_spin.blockSignals(True)
            self.set_scope_options(index, current_hierarchy)
            if scope is not None:
                self._set_scope_ui(scope)
            self.scope_combo.blockSignals(False)
            self.scope_target_combo.blockSignals(False)
            self.scope_depth_spin.blockSignals(False)
            header = self.tree.header()
            if header is not None:
                header.setStretchLastSection(False)
                header.setSectionResizeMode(
                    1, QHeaderView.ResizeMode.Stretch)
                header.setSectionResizeMode(
                    2, QHeaderView.ResizeMode.Fixed)
                metrics = QFontMetrics(header.font())
                item0 = self.tree.headerItem()
                text0 = (item0.text(0) if item0 is not None else "") \
                    or "Enabled"
                text2 = (item0.text(2) if item0 is not None else "") \
                    or "Paused/Matched"
                # Size to the header font itself, with room for the
                # stylesheet's 6 px horizontal padding on both sides and
                # the check box indicator: the old 54/96 px caps clipped
                # "Enabled" and "Paused/Matched".
                self.tree.setColumnWidth(
                    0, max(px(54), metrics.horizontalAdvance(text0)
                           + px(24)))
                self.tree.setColumnWidth(
                    2, max(px(96), metrics.horizontalAdvance(text2)
                           + px(24)))
                header.setMinimumHeight(
                    max(header.minimumHeight(),
                        metrics.height() + px(12)))
            self.tree.clear()
            chosen = None
            for group in self._groups:
                gid = str(group.get("id") or "")
                if not gid:
                    continue
                rt = self._runtime.get(gid, BreakpointRuntime())
                count = sum(1 for s in self._specs if s.group_id == gid)
                title = str(group.get("name") or "Group")
                mode_txt = ("All must be true" if group.get("match", "all")
                            == "all" else "Any must be true")
                text = (f"{title}\nGroup — {mode_txt} · {count} "
                        f"condition(s)")
                gitem = QTreeWidgetItem(["", text, f"{rt.paused} / {rt.matched}"])
                gitem.setData(0, Qt.ItemDataRole.UserRole, gid)
                gitem.setData(0, GROUP_ROLE, "group")
                gitem.setFlags(gitem.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                enabled = bool(group.get("enabled", True))
                gitem.setCheckState(
                    0, Qt.CheckState.Checked if enabled
                    else Qt.CheckState.Unchecked)
                gitem.setToolTip(1, text)
                gitem.setData(1, EXPR_ROLE, (text, ""))
                gitem.setData(
                    0, Qt.ItemDataRole.AccessibleTextRole,
                    f"Group {title}. {'enabled' if enabled else 'disabled'}; "
                    f"{rt.paused} paused, {rt.matched} matched")
                self.tree.addTopLevelItem(gitem)
                if gid == selected:
                    chosen = gitem
            group_titles = {
                str(g.get("id")): (str(g.get("name") or "").strip()
                                   or tr("Group"))
                for g in self._groups if isinstance(g, dict)}
            for spec in self._specs:
                rt = self._runtime.get(spec.id, BreakpointRuntime())
                name, text = self._row_text(spec)
                group_title = group_titles.get(str(spec.group_id or ""))
                if group_title:
                    text = f"↳ {text}"
                # Logpoints count messages; a rule that pauses (with or
                # without a message) counts pauses.
                is_log = getattr(spec, "action", "pause") == "log"
                count_text = (f"{rt.logged} / {rt.matched}" if is_log
                              else f"{rt.paused} / {rt.matched}")
                item = QTreeWidgetItem(["", text, count_text])
                item.setData(0, Qt.ItemDataRole.UserRole, spec.id)
                state = (tr("enabled") if spec.enabled else tr("disabled"))
                if is_log:
                    state = tr("logpoint") + ", " + state
                if is_log:
                    acc = tr("{name}. {state}; {logged} logged, {matched} "
                             "matched").format(
                                 name=text.replace(chr(10), " — "), state=state,
                                 logged=rt.logged, matched=rt.matched)
                else:
                    acc = tr("{name}. {state}; {paused} paused, {matched} "
                             "matched").format(
                                 name=text.replace(chr(10), " — "), state=state,
                                 paused=rt.paused, matched=rt.matched)
                item.setData(0, Qt.ItemDataRole.AccessibleTextRole, acc)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(
                    0, Qt.CheckState.Checked if spec.enabled
                    else Qt.CheckState.Unchecked)
                item.setToolTip(1, text)
                expression_text = summary_label(spec)
                item.setFont(1, monospace_font())
                error = validate_spec(spec)
                allowed_here = self._in_scope.get(spec.id, True)
                display_text = text
                if error:
                    display_text = f"⚠ {name}\n{tr(error)}"
                    if group_title:
                        display_text = f"↳ {display_text}"
                    item.setText(1, display_text)
                    item.setToolTip(
                        1, f"{text}\n{group_title + ': ' if group_title else ''}{error}")
                    item.setForeground(
                        1, QColor(active_colour()["stop"]))
                elif getattr(rt, "error", ""):
                    # It compiled, but evaluating it failed at this step
                    # (division by zero, say): it cannot fire until fixed.
                    display_text = f"{text}\n⚠ {rt.error}"
                    item.setText(1, display_text)
                    item.setToolTip(1, tr(
                        "This condition could not be evaluated, so it "
                        "cannot stop the run:") + f"\n{rt.error}")
                    item.setForeground(
                        1, QColor(active_colour()["stop"]))
                elif not allowed_here and scope is not None \
                        and scope.mode not in ("", "all"):
                    display_text = f"{text}\n{tr('Outside scope')}"
                    item.setText(1, display_text)
                    item.setToolTip(
                        1, f"{text}\nOutside the current stop scope")
                    item.setForeground(
                        1, QColor(active_colour()["muted"]))
                    item.setData(0, OUT_OF_SCOPE_ROLE, True)
                else:
                    item.setText(1, display_text)
                item.setData(1, EXPR_ROLE, (display_text, expression_text))
                # Row height comes from the delegate, which measures the
                # rich text it actually paints at the current column width.
                self.tree.addTopLevelItem(item)
                if spec.id == selected:
                    chosen = item
        finally:
            self._building = False
        self.empty.setVisible(not self._specs)
        self.tree.setVisible(bool(self._specs))
        self.note.setVisible(not self._specs)
        self.set_read_only(read_only)
        if can_continue is not None or pause_enabled is not None:
            self.set_transport_state(can_continue=can_continue,
                                     pause_enabled=bool(pause_enabled))
        if chosen is None and self.tree.topLevelItemCount() \
                and not self._paused_ids:
            chosen = self.tree.topLevelItem(0)
        if chosen is not None:
            self.tree.setCurrentItem(chosen)
        self.tree.verticalScrollBar().setValue(scroll)
        self._apply_paused_highlight()
        self._render_watch()
        self._sync_buttons()

    def set_read_only(self, read_only: bool) -> None:
        self._read_only = bool(read_only)
        self.active_box.setEnabled(not read_only)
        self.scope_combo.setEnabled(not read_only)
        self.scope_target_combo.setEnabled(not read_only)
        self.scope_depth_spin.setEnabled(not read_only)
        self.tree.setEnabled(True)
        self._sync_buttons()
        self.set_transport_state()
        self.note.setText(
            tr("Breakpoints are locked while a run is in progress.")
            if read_only else self._idle_note)
        self.note.setVisible(read_only or not self._specs)
        self.empty.setText(
            tr("Breakpoints cannot be added while a run is in progress.")
            if read_only else self._empty_text)
        reason = tr("Unavailable while a run is in progress") if read_only else ""
        self.tree.setAccessibleDescription(reason)
        for button in (self.add_button, self.edit_button,
                       self.delete_button, self.delete_all_button,
                       self.show_button):
            button.setAccessibleDescription(reason)

    def _sync_buttons(self) -> None:
        read_only = bool(getattr(self, "_read_only", False))
        selected = self.selected_id() is not None
        group_sel = self.selected_group_id() is not None
        self.edit_button.setEnabled((selected or group_sel) and not read_only)
        self.delete_button.setEnabled((selected or group_sel) and not read_only)
        self.show_button.setEnabled(selected)
        self.add_button.setEnabled(not read_only)
        has_any = bool(getattr(self, "_specs", []) or
                       getattr(self, "_groups", []))
        self.delete_all_button.setEnabled(has_any and not read_only)
        on_breakpoints = (not hasattr(self, "tabs")
                          or self.tabs.currentWidget() is self.bp_page)
        self.duplicate_action.setEnabled(
            selected and not read_only and on_breakpoints)
        self.new_group_action.setEnabled(not read_only)
        self.export_action.setEnabled(not read_only)
        self.import_action.setEnabled(not read_only)
        self.more_button.setEnabled(True)
        self._sync_watch_buttons()
        # Keep transport buttons in sync (they depend on _read_only).
        if hasattr(self, "transport_buttons"):
            self.set_transport_state()

    # -- explicit-modifier drag/drop from the canvas --------------------
    @staticmethod
    def _has_drop_modifier(event) -> bool:
        mods = event.modifiers()
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        primary = bool(mods & (Qt.KeyboardModifier.ControlModifier
                               | Qt.KeyboardModifier.MetaModifier))
        return shift and primary

    @staticmethod
    def _drop_refs(event) -> list[dict]:
        mime = event.mimeData()
        if not isinstance(mime, QMimeData) or \
                not mime.hasFormat("application/x-raptor-refs"):
            return []
        import json
        try:
            raw_mime = mime.data("application/x-raptor-refs")
            data = json.loads(raw_mime.toStdString())
            return [d for d in data if isinstance(d, dict)]
        except Exception:
            return []

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        refs = self._drop_refs(event)
        if refs and self._has_drop_modifier(event) and not self._read_only:
            self.drop_hint.setText(
                f"Drop to create a breakpoint from {len(refs)} selected "
                "element(s)")
            self.drop_hint.setVisible(True)
            event.acceptProposedAction()
            return
        event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if self._drop_refs(event) and self._has_drop_modifier(event) \
                and not self._read_only:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self.drop_hint.setVisible(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        self.drop_hint.setVisible(False)
        refs = self._drop_refs(event)
        if refs and self._has_drop_modifier(event) and not self._read_only:
            event.acceptProposedAction()
            self.refs_dropped.emit(refs)
        else:
            event.ignore()

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._building or column != 0:
            return
        if item.data(0, GROUP_ROLE) == "group":
            gid = str(item.data(0, Qt.ItemDataRole.UserRole))
            checked = item.checkState(0) == Qt.CheckState.Checked
            if self._read_only:
                self._building = True
                try:
                    self._sync_breakpoints_group_check(gid, item)
                finally:
                    self._building = False
                return
            self.group_toggle_requested.emit(gid, checked)
            return
        if self._read_only:
            bid = str(item.data(0, Qt.ItemDataRole.UserRole))
            spec = next((s for s in self._specs if s.id == bid), None)
            self._building = True
            try:
                item.setCheckState(
                    0, Qt.CheckState.Checked
                    if spec is not None and spec.enabled
                    else Qt.CheckState.Unchecked)
            finally:
                self._building = False
            return
        bid = str(item.data(0, Qt.ItemDataRole.UserRole))
        spec = next((s for s in self._specs if s.id == bid), None)
        checked = item.checkState(0) == Qt.CheckState.Checked
        if spec is not None and checked == spec.enabled:
            return
        self.toggle_requested.emit(bid, checked)

    def _sync_breakpoints_group_check(self, gid: str,
                                      item: QTreeWidgetItem) -> None:
        group = next((g for g in self._groups if g.get("id") == gid), None)
        enabled = bool(group.get("enabled", True)) if group is not None else True
        item.setCheckState(
            0, Qt.CheckState.Checked if enabled else Qt.CheckState.Unchecked)

    def _on_active(self, checked: bool) -> None:
        if not self._building:
            self.active_changed.emit(bool(checked))
