"""Searchable, context-aware Expression help dialog."""
from __future__ import annotations

from html import escape

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QTextBrowser,
    QVBoxLayout, QWidget,
)

from raptor.core.debug.expr import (
    CONTEXT_FIELDS, CONTEXTS, FUNCTIONS, REF_FIELDS,
)
from raptor.core.debug.refs import ElementKind, state_labels
from raptor.gui.i18n import tr
from raptor.gui.resources.design_tokens import px
from raptor.gui.ui.modality import fit_dialog


def _function_rows() -> str:
    rows = []
    for info in FUNCTIONS.values():
        rows.append(
            f"<tr><td><code>{escape(info.signature)}</code></td>"
            f"<td>{escape(info.summary)}</td></tr>")
    return "".join(rows)


def _context_rows() -> str:
    rows = []
    for name, desc in CONTEXTS.items():
        rows.append(f"<tr><td><code>{name}</code></td><td>{escape(desc)}</td></tr>")
    for ctx, fields in CONTEXT_FIELDS.items():
        for fname, fld in fields.items():
            rows.append(
                f"<tr><td><code>{ctx}.{fname}</code></td>"
                f"<td>{escape(fld.type_name)} — {escape(fld.summary)}</td></tr>")
    return "".join(rows)


def _ref_rows() -> str:
    rows = []
    for kind in (ElementKind.BLOCK, ElementKind.NODE, ElementKind.EVENT,
                 ElementKind.HIER, ElementKind.LINK, ElementKind.RESOURCE,
                 ElementKind.SPARE_POOL):
        for fname, fld in REF_FIELDS.get(kind, {}).items():
            rows.append(
                f"<tr><td><code>{kind.value}.{fname}</code></td>"
                f"<td>{escape(fld.type_name)} — {escape(fld.summary)}</td></tr>")
    return "".join(rows)


def _state_rows() -> str:
    rows = []
    for kind in (ElementKind.BLOCK, ElementKind.NODE, ElementKind.EVENT,
                 ElementKind.HIER, ElementKind.LINK):
        pairs = state_labels(kind)
        text = ", ".join(
            f'<code>{escape(token)}</code>' if label == token
            else f'<code>{escape(token)}</code> ({escape(label)})'
            for label, token in pairs)
        rows.append(f"<tr><td>{kind.value}</td><td>{text}</td></tr>")
    return "".join(rows)


def build_help_html() -> str:
    return f"""
<style>
 h2 {{ margin-top: 14px; }}
 code {{ font-family: monospace; }}
 td {{ padding: 2px 8px 2px 0; vertical-align: top; }}
</style>
<h1>Expression help</h1>
<p>Conditions are Python-like comparisons joined with <code>and</code>,
<code>or</code> and <code>not</code>. A breakpoint fires on the rising edge
(False to True) unless <b>Every entry while true</b> is selected.</p>
<p>Press <b>?</b> in the editor for options at the caret, <b>Ctrl+Space</b> for
suggestions, and click a highlighted reference, property or state to change
it. <b>F1</b> opens this help.</p>

<h2 id="examples">Examples</h2>
<pre>entered(block("Pump_A"), "Repairing")
block("Pump_A").state == "Failed" and block("Pump_B").state == "Running"
system.color == "Red"
time &gt;= 100 and time &lt; 200
run == 2 and phase.mission == "Mission"
changed(block("Pump_A"))
changed_any([block("Line_A / Pump_1"), block("Line_A / Pump_2")])
entered_any([block("A"), block("B")], "Repairing")
hier("Line_A").out.status == "Bad"
hier("Line_A").failed &gt;= 2
resource("Crew").waiting &gt; 0
spare_pool("Pumps").stock == 0
capacity.lost &gt; 0
link(block("A"), block("B"), 0).status == "Down"</pre>

<h2 id="lifecycle">When conditions are checked</h2>
<p>Breakpoints are evaluated after every scheduler entry, including silent
calendar wakes. <code>changed(ref)</code>, <code>entered(ref, state)</code>
and <code>left(ref, state)</code> compare the state immediately before and
after the entry (net change). An element that changes A to B and back to A
inside the same entry is not seen as changed.</p>
<p><b>Check timing</b> in the editor can instead check at the end of each
simulation time instant: all events at the same time finish first, and
transitions are the net change across the whole instant.</p>
<p>State aliases use the labels on the canvas: Good/AllUp, Bad/Down, Up/LinkUp,
Down/LinkDown. <code>Failed</code> for a block means Repairing, RepairHold, or
Done when the block had no repair or spare. Ordinary run-end Done does not
count.</p>
<p>Capacity values need Capacity Analysis turned on in Project Settings;
otherwise the expression is invalid and explains why. <code>spare_pool(...).on_order</code>
is the number of outstanding emergency orders. <code>resource(...).waiting</code>
is the number of queued requests and <code>.busy</code> is capacity minus
available units.</p>

<h2 id="functions">Functions and targets</h2>
<table>{_function_rows()}</table>

<h2 id="contexts">Contexts and scalar fields</h2>
<table>{_context_rows()}</table>

<h2 id="attributes">Element attributes</h2>
<table>{_ref_rows()}</table>

<h2 id="states">States and aliases</h2>
<table>{_state_rows()}</table>
<p>Active states: Active, Cut, Linked. System colours: Green, Yellow, Red,
Done. Mission states: Mission, NonMission.</p>

<h2 id="operators">Operators</h2>
<p><code>== != &lt; &lt;= &gt; &gt;=</code>, <code>and or not</code>,
<code>+ - * /</code>, unary <code>+ -</code>, parentheses and list literals
<code>[ref, ...]</code>. Chained comparisons such as <code>1 &lt; time &lt; 5</code>
are rejected: write <code>time &gt; 1 and time &lt; 5</code>.</p>

<h2 id="tokens">Duplicate names and internal ids</h2>
<p>Normally use the readable path, for example <code>block("Line_A / Pump_A")</code>.
If two elements share the same path, the editor uses <code>block(12)</code>
and warns that it is an internal id. A saved breakpoint never silently
rebinds to another element when a reference disappears or a parallel link
group changes.</p>
"""


class ExpressionHelpDialog(QDialog):
    """Searchable expression reference."""

    def __init__(self, parent: QWidget | None = None, *, anchor: str = ""):
        super().__init__(parent)
        self.setWindowTitle(tr("Expression help"))
        self.setMinimumSize(px(520), px(360))
        lay = QVBoxLayout(self)
        bar = QHBoxLayout()
        bar.addWidget(QLabel(tr("Search:")))
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            tr("Find a function, field, state or example…"))
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setAccessibleName(tr("Search expression help"))
        bar.addWidget(self.search_edit, 1)
        lay.addLayout(bar)
        self.search_status = QLabel("", self)
        self.search_status.setObjectName("SectionNote")
        lay.addWidget(self.search_status)
        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(False)
        self.browser.setHtml(build_help_html())
        self.browser.setAccessibleName(tr("Expression help content"))
        lay.addWidget(self.browser, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        lay.addWidget(buttons)
        self.search_edit.textChanged.connect(self._find_next)
        self._last_needle = ""
        if anchor:
            self.browser.scrollToAnchor(anchor)
        fit_dialog(self, 680, 560)

    def _find_next(self, text: str) -> None:
        needle = text.strip()
        if not needle:
            self.search_status.setText("")
            return
        if needle != self._last_needle:
            self._last_needle = needle
            self.browser.moveCursor(QTextCursor.MoveOperation.Start)
        found = self.browser.find(needle)
        if not found:
            self.browser.moveCursor(QTextCursor.MoveOperation.Start)
            found = self.browser.find(needle)
        self.search_status.setText(
            "" if found else tr("No matches for “{text}”.").format(text=needle))


def show_expression_help(parent: QWidget | None, *, anchor: str = "") -> None:
    from raptor.gui.ui.modality import exec_dialog
    dlg = ExpressionHelpDialog(parent, anchor=anchor)
    exec_dialog(dlg)
