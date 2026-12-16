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
from raptor.gui.ui.expr_style import highlight_html
from raptor.gui.ui.modality import fit_dialog


def _function_rows() -> str:
    rows = []
    for info in FUNCTIONS.values():
        rows.append(
            f"<tr><td title=\"{escape(info.summary)}\">"
            f"<code>{highlight_html(info.signature)}</code></td>"
            f"<td>{escape(info.summary)}</td></tr>")
    return "".join(rows)


def _context_rows() -> str:
    rows = []
    for name, desc in CONTEXTS.items():
        rows.append(
            f"<tr><td title=\"{escape(desc)}\">"
            f"<code>{highlight_html(name)}</code></td>"
            f"<td>{escape(desc)}</td></tr>")
    for ctx, fields in CONTEXT_FIELDS.items():
        for fname, fld in fields.items():
            expr = f"{ctx}.{fname}"
            rows.append(
                f"<tr><td title=\"{escape(fld.summary)}\">"
                f"<code>{highlight_html(expr)}</code></td>"
                f"<td>{escape(fld.type_name)} — {escape(fld.summary)}</td></tr>")
    return "".join(rows)


def _ref_rows() -> str:
    rows = []
    for kind in (ElementKind.BLOCK, ElementKind.NODE, ElementKind.EVENT,
                 ElementKind.HIER, ElementKind.LINK, ElementKind.RESOURCE,
                 ElementKind.SPARE_POOL):
        for fname, fld in REF_FIELDS.get(kind, {}).items():
            expr = f"{kind.value}.{fname}"
            rows.append(
                f"<tr><td title=\"{escape(fld.summary)}\">"
                f"<code>{highlight_html(expr)}</code></td>"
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
 pre {{ font-family: monospace; }}
 td {{ padding: 2px 8px 2px 0; vertical-align: top; }}
</style>
<h1>Expression help</h1>
<p>A condition is a test that is either true or false. Compare a value
with <code>==</code> (equals), <code>!=</code> (differs), <code>&lt;</code>
or <code>&gt;</code>, and join tests with <code>and</code>, <code>or</code>
and <code>not</code>. Put element names in quotes:
<code>block("Pump_A")</code>. A breakpoint acts once each time its condition
changes from false to true, unless the trigger is <b>Every entry while it
stays true</b>.</p>
<p>Press <b>?</b> in the editor for options at the caret, <b>Ctrl+Space</b> for
suggestions, and click a highlighted reference, property or state to change
it. <b>F1</b> opens this help.</p>

<h2 id="examples">Examples</h2>
<pre><span style="color:#1371BB;font-weight:600;">entered</span><span style="color:#1D4ED8;font-weight:600;">(</span><span style="color:#1371BB;font-weight:600;">block</span><span style="color:#B45309;font-weight:600;">(</span><span style="color:#166534;">&quot;Pump_A&quot;</span><span style="color:#B45309;font-weight:600;">)</span>, <span style="color:#166534;">&quot;Repairing&quot;</span><span style="color:#1D4ED8;font-weight:600;">)</span>
<span style="color:#1371BB;font-weight:600;">block</span><span style="color:#1D4ED8;font-weight:600;">(</span><span style="color:#166534;">&quot;Pump_A&quot;</span><span style="color:#1D4ED8;font-weight:600;">)</span><span style="color:#7454A6;">.state</span> == <span style="color:#166534;">&quot;Failed&quot;</span> <span style="color:#6D28D9;font-weight:600;">and</span> <span style="color:#1371BB;font-weight:600;">block</span><span style="color:#1D4ED8;font-weight:600;">(</span><span style="color:#166534;">&quot;Pump_B&quot;</span><span style="color:#1D4ED8;font-weight:600;">)</span><span style="color:#7454A6;">.state</span> == <span style="color:#166534;">&quot;Running&quot;</span>
<span style="color:#1371BB;font-weight:600;">block</span><span style="color:#1D4ED8;font-weight:600;">(</span><span style="color:#166534;">&quot;Pump_A&quot;</span><span style="color:#1D4ED8;font-weight:600;">)</span><span style="color:#7454A6;">.state</span> == <span style="color:#0F5E3A;font-weight:600;">Failed</span> <span style="color:#6D28D9;font-weight:600;">and</span> <span style="color:#1371BB;font-weight:600;">block</span><span style="color:#1D4ED8;font-weight:600;">(</span><span style="color:#166534;">&quot;Pump_B&quot;</span><span style="color:#1D4ED8;font-weight:600;">)</span><span style="color:#7454A6;">.state</span> == <span style="color:#0F5E3A;font-weight:600;">Running</span>
<span style="color:#1371BB;">system</span><span style="color:#7454A6;">.color</span> == <span style="color:#0F5E3A;font-weight:600;">Red</span>
<span style="color:#1371BB;">time</span> &gt;= <span style="color:#7454A6;">100</span> <span style="color:#6D28D9;font-weight:600;">and</span> <span style="color:#1371BB;">time</span> &lt; <span style="color:#7454A6;">200</span>
<span style="color:#1371BB;">run</span> == <span style="color:#7454A6;">2</span> <span style="color:#6D28D9;font-weight:600;">and</span> <span style="color:#1371BB;">phase</span><span style="color:#7454A6;">.mission</span> == <span style="color:#0F5E3A;font-weight:600;">Mission</span>
<span style="color:#1371BB;font-weight:600;">changed</span><span style="color:#1D4ED8;font-weight:600;">(</span><span style="color:#1371BB;font-weight:600;">block</span><span style="color:#B45309;font-weight:600;">(</span><span style="color:#166534;">&quot;Pump_A&quot;</span><span style="color:#B45309;font-weight:600;">)</span><span style="color:#1D4ED8;font-weight:600;">)</span>
<span style="color:#1371BB;font-weight:600;">changed_any</span><span style="color:#1D4ED8;font-weight:600;">(</span><span style="color:#B45309;font-weight:600;">[</span><span style="color:#1371BB;font-weight:600;">block</span><span style="color:#6D28D9;font-weight:600;">(</span><span style="color:#166534;">&quot;Line_A / Pump_1&quot;</span><span style="color:#6D28D9;font-weight:600;">)</span>, <span style="color:#1371BB;font-weight:600;">block</span><span style="color:#6D28D9;font-weight:600;">(</span><span style="color:#166534;">&quot;Line_A / Pump_2&quot;</span><span style="color:#6D28D9;font-weight:600;">)</span><span style="color:#B45309;font-weight:600;">]</span><span style="color:#1D4ED8;font-weight:600;">)</span>
<span style="color:#1371BB;font-weight:600;">entered_any</span><span style="color:#1D4ED8;font-weight:600;">(</span><span style="color:#B45309;font-weight:600;">[</span><span style="color:#1371BB;font-weight:600;">block</span><span style="color:#6D28D9;font-weight:600;">(</span><span style="color:#166534;">&quot;A&quot;</span><span style="color:#6D28D9;font-weight:600;">)</span>, <span style="color:#1371BB;font-weight:600;">block</span><span style="color:#6D28D9;font-weight:600;">(</span><span style="color:#166534;">&quot;B&quot;</span><span style="color:#6D28D9;font-weight:600;">)</span><span style="color:#B45309;font-weight:600;">]</span>, <span style="color:#0F5E3A;font-weight:600;">Repairing</span><span style="color:#1D4ED8;font-weight:600;">)</span>
<span style="color:#1371BB;font-weight:600;">hier</span><span style="color:#1D4ED8;font-weight:600;">(</span><span style="color:#166534;">&quot;Line_A&quot;</span><span style="color:#1D4ED8;font-weight:600;">)</span><span style="color:#7454A6;">.out</span><span style="color:#7454A6;">.status</span> == <span style="color:#0F5E3A;font-weight:600;">Bad</span>
<span style="color:#1371BB;font-weight:600;">hier</span><span style="color:#1D4ED8;font-weight:600;">(</span><span style="color:#166534;">&quot;Line_A&quot;</span><span style="color:#1D4ED8;font-weight:600;">)</span><span style="color:#7454A6;">.failed</span> &gt;= <span style="color:#7454A6;">2</span>
<span style="color:#1371BB;font-weight:600;">resource</span><span style="color:#1D4ED8;font-weight:600;">(</span><span style="color:#166534;">&quot;Crew&quot;</span><span style="color:#1D4ED8;font-weight:600;">)</span><span style="color:#7454A6;">.waiting</span> &gt; <span style="color:#7454A6;">0</span>
<span style="color:#1371BB;font-weight:600;">spare_pool</span><span style="color:#1D4ED8;font-weight:600;">(</span><span style="color:#166534;">&quot;Pumps&quot;</span><span style="color:#1D4ED8;font-weight:600;">)</span><span style="color:#7454A6;">.stock</span> == <span style="color:#7454A6;">0</span>
<span style="color:#1371BB;">capacity</span><span style="color:#7454A6;">.lost</span> &gt; <span style="color:#7454A6;">0</span>
<span style="color:#1371BB;font-weight:600;">link</span><span style="color:#1D4ED8;font-weight:600;">(</span><span style="color:#1371BB;font-weight:600;">block</span><span style="color:#B45309;font-weight:600;">(</span><span style="color:#166534;">&quot;A&quot;</span><span style="color:#B45309;font-weight:600;">)</span>, <span style="color:#1371BB;font-weight:600;">block</span><span style="color:#B45309;font-weight:600;">(</span><span style="color:#166534;">&quot;B&quot;</span><span style="color:#B45309;font-weight:600;">)</span>, <span style="color:#7454A6;">0</span><span style="color:#1D4ED8;font-weight:600;">)</span><span style="color:#7454A6;">.status</span> == <span style="color:#0F5E3A;font-weight:600;">Down</span></pre>

<h2 id="lifecycle">When conditions are checked</h2>
<p>Breakpoints are checked after every scheduler entry (one batch of
events), including entries where nothing visible changes, such as the
internal timer that samples plots. <code>changed(ref)</code>, <code>entered(ref, state)</code>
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
<p><code>system.failed</code> and <code>hier(...).failed</code> count every
block and event that is down, as Raptor 7 counts them: in repair, on hold,
in maintenance (PM), idle or done. A block in planned maintenance therefore
counts, although its <code>state</code> is not <code>"Failed"</code>.</p>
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
<p>State names may be quoted or bare: <code>entered(block("Pump_A"), Repairing)</code>
and <code>block("Pump_A").state == Failed</code> work as well as their quoted
forms; press <b>?</b> after the comma or comparison operator to pick a state.
Active states: Active, Cut, Linked. System colours: Green, Yellow, Red,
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
