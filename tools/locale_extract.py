"""Find the GUI text a call whitelist cannot see.

``gen_locale_catalogue.py`` used to read literals passed straight to a Qt
constructor or setter. Two large groups never reached the catalogue, so it
reported 100 % while the screen still showed English:

* **assembled sentences** -- ``setText(f"{n} blocks selected")``. Each
  f-string becomes a template with ``%1``, ``%2`` .. for its values, the
  form :func:`raptor.gui.i18n._from_template` recovers at run time. A plural
  or yes/no written inside the f-string is spelt out, one template per
  wording, so a translator sees whole sentences.
* **literals kept in tables, tuples and variables** before they are shown.

The templates are also written to ``raptor/gui/locale/templates.json``: the
compiled ``.qm`` cannot be listed, and the application needs the patterns.
"""
from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: The API modules whose prose the GUI shows as it stands: the Advisor's
#: findings, the metric definitions behind the card tooltips, the downtime
#: summary and the model checks. The CLI and MCP keep showing the English.
API_PROSE = ("raptor/api/advisor", "raptor/api/insight/measures.py",
             "raptor/api/metric_definitions.py",
             "raptor/api/insight/drivers.py", "raptor/api/insight/story.py",
             "raptor/api/validate.py",
             "raptor/api/patterns/figures.py",
             "raptor/api/patterns/model.py",
             "raptor/api/patterns/quick.py",
             "raptor/api/patterns/topology.py")

#: Not user-facing: developer tools and the start-up/logging module.
SKIP_FILES = {"dev_inspector.py", "design_tokens.py", "icons.py",
              "i18n.py", "expr_style.py", "chart_strings.py",
              "taskbar.py",             # its messages go to the log
              "column_tips.py"}         # the catalogue sweep lists its texts

#: Calls whose string arguments are keys, patterns or diagnostics.
SKIP_CALLS = {
    "get", "getattr", "setattr", "hasattr", "setProperty", "property",
    "setObjectName", "setStyleSheet", "section", "setdefault", "pop",
    "getLogger", "debug", "exception", "log", "compile", "match", "search",
    "fullmatch", "sub", "split", "findall", "finditer", "startswith",
    "endswith", "strftime", "strptime", "QKeySequence", "add_argument",
    "cast", "set_value", "contains", "findChild", "findChildren", "encode",
    "decode", "open", "join", "TypeVar", "NewType", "runJavaScript",
    "with_suffix", "joinpath", "find", "index", "replace", "isinstance",
    "TypeError", "KeyError", "AssertionError", "NotImplementedError",
    "AttributeError", "IndexError", "fromTheme", "addApplicationFont",
    "QFont", "setFamily", "token", "icon",
}

#: Names of values that are themselves words of the interface (a kind, a
#: panel's title); any other value is data and is shown as written.
WORD_NAMES = re.compile(
    r"(^|[._])(kind|noun|word|verb|label|title|what|metric|mode|state|"
    r"severity|status|caption|heading|command|field|part|use|undo\w*|"
    r"redo\w*)s?$")

#: Layout samples, field keys and diagnostics that read like words.
IGNORE = frozenset({
    "Gui", "(at least|at most)", "Ao 0.999999999", "MTBDE 999999.999",
    "MDT 999999.999", "Running (88 cores)", "999999 cycles completed",
    "Loaded: NewModel \u2014 1 blocks, 2 nodes, 0 events, 2 links",
    "block dep default idle", "block gd rate limit", "node check autos first",
    "always add done cost", "Unnamed RBD", "Every Failure Tells a Story",
    "crash backtraces are not available", "could not apply --theme %s",
    # read as "%1 must be greater than 0", whose field is one label
    "%1 %2 must be greater than 0",
    "Param1#%1", "Pre", "Post",
    "Phs", "Anc", "Quan", "Autos", "Missing SYSTEM_DATA section",
})

_CSS = re.compile(r"(background|border|color|font[-\w]*|padding|margin)\s*:|"
                  r"^\s*[#.]?\w+\s*\{|function\s*\(|<style|<svg")
_CODE = re.compile(
    r"^(Ctrl|Shift|Alt|Meta|Del|F\d)(\+|$)|^\S+\.(rbdz?|rbds|png|svg|json|"
    r"py|html|css|qm|csv|txt|md|awb|pdf)$|\\[dswSbn(]|\(\?|"
    r"^%[-\d]*[a-zA-Z](\W|$)|%\(\w+\)|^Q[A-Z]\w+|\bQ[A-Z]\w+ \| |://|"
    r"^block:|^raptor-|html#|; got %|one of %|"
    r"^[\w.]+\($|^\w+(\.\w+)+$|^--|^raptor[ .]|%[YmdHMSb]")


#: Breakpoint expressions, model references and command names that the GUI
#: builds with an f-string, and the text report's column rulers.
_BUILT_CODE = re.compile(
    r"^\w+\(\[?%1\]?|^(system|phase)\.\w+ ?=|\{%\d\.\w+\}|^_%1_|^_\w+_%1_|"
    r"^%1Param%2$|^(Annotation|Link|Prior|%\d):%\d$|^%1/|^document\.|^## |"
    r"(Downtime|Mean|Time)(±|P5|Down)")


def prose(text: str) -> bool:
    """Whether *text* (a literal or a template) is something people read."""
    if text in IGNORE:
        return False
    words = re.findall(r"[^\W\d_]{2,}", re.sub(r"%\d|<[^>]*>|&\w+;", " ", text))
    if not words or _CSS.search(text) or _CODE.search(text) \
            or _BUILT_CODE.search(text):
        return False
    return not (len(words) == 1 and "_" in text)


def _called(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    return func.attr if isinstance(func, ast.Attribute) else ""


Piece = str | ast.expr


def _expand(node: ast.expr) -> list[list[Piece]] | None:
    """Every wording *node* can produce, as text and value pieces."""
    if isinstance(node, ast.Constant):
        return [[node.value]] if isinstance(node.value, str) else None
    if isinstance(node, ast.IfExp):
        yes, no = _expand(node.body), _expand(node.orelse)
        if yes is None and no is None:
            return None
        return (yes or [[node.body]]) + (no or [[node.orelse]])
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _expand(node.left), _expand(node.right)
        if left is None and right is None:
            return None
        return [a + b for a in left or [[node.left]]
                for b in right or [[node.right]]][:8]
    if not isinstance(node, ast.JoinedStr):
        return None
    forms: list[list[Piece]] = [[]]
    for part in node.values:
        options: list[list[Piece]] | None
        if isinstance(part, ast.FormattedValue):
            options = _expand(part.value) or [[part.value]]
        else:
            options = _expand(part) or [[]]
        forms = [a + b for a in forms for b in options][:8]
    return forms


def _piece_code(node: ast.expr, at: int) -> int | None:
    """How the run-time matcher treats value *at* (see `i18n.TEMPLATES`)."""
    names = [n.id if isinstance(n, ast.Name) else n.attr
             for n in ast.walk(node) if isinstance(n, (ast.Name,
                                                       ast.Attribute))]
    if any("unit" in name.lower() for name in names):
        return -at
    if any(WORD_NAMES.search(name) for name in names):
        return 200 + at
    return None


def _template(form: list[Piece]) -> tuple[str, tuple[int, ...]] | None:
    text, codes, count = "", [], 0
    for piece in form:
        if isinstance(piece, str):
            if re.search(r"%\d", piece):
                return None
            text += piece
            continue
        count += 1
        if count > 9 or text.endswith(tuple(f"%{i}" for i in range(1, 10))):
            return None            # two values with nothing between: ambiguous
        text += f"%{count}"
        if (code := _piece_code(piece, count)) is not None:
            codes.append(code)
    return text, tuple(codes)


def _skipped(tree: ast.AST) -> set[int]:
    """ids of nodes that are docstrings, keys, patterns or diagnostics."""
    skip: set[int] = set()

    def drop(node: ast.AST) -> None:
        skip.update(id(n) for n in ast.walk(node))

    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef,
                             ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            # Only a docstring: a call there can hold a message.
            if isinstance(first, ast.Expr) and isinstance(first.value,
                                                          ast.Constant):
                drop(node.body[0])
        elif isinstance(node, ast.Expr) and isinstance(node.value,
                                                       ast.Constant):
            drop(node)             # a docstring below an early return
        elif isinstance(node, ast.Subscript):
            drop(node.slice)
        elif isinstance(node, (ast.Compare, ast.Assert)):
            drop(node)
        elif isinstance(node, (ast.AnnAssign, ast.arg)) and node.annotation:
            drop(node.annotation)
        elif isinstance(node, ast.Dict):
            for key in node.keys:
                if key is not None:
                    drop(key)
        elif isinstance(node, ast.Call) and _called(node) in SKIP_CALLS:
            for arg in (*node.args, *(k.value for k in node.keywords)):
                drop(arg)
        elif isinstance(node, ast.Call) and _called(node) == "tr":
            for arg in node.args[1:]:
                drop(arg)          # the context, not text
        elif isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id in ("__all__", "__slots__")
                for t in node.targets):
            drop(node)
    return skip


def _files() -> Iterator[Path]:
    for path in sorted((ROOT / "raptor" / "gui").rglob("*.py")):
        if "locale" not in path.parts and path.name not in SKIP_FILES:
            yield path
    for name in API_PROSE:
        path = ROOT / name
        yield from sorted(path.rglob("*.py")) if path.is_dir() else [path]


def _literal_ok(text: str) -> bool:
    if not prose(text) or "{" in text or text != text.strip():
        return False
    if " " not in text:
        return text.isalpha() and text[0].isupper() and text[1:].islower()
    return text[0].isupper() or not text[0].isalpha() or \
        len(re.findall(r"[a-z]{2,}", text)) >= 4


def extract() -> tuple[list[str], dict[str, tuple[int, ...]]]:
    """`(literals, {template: how to treat its values})`."""
    literals: dict[str, None] = {}
    templates: dict[str, tuple[int, ...]] = {}
    for path in _files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        skip = _skipped(tree)
        inner: set[int] = set()
        for node in ast.walk(tree):     # parents first, so whole sentences
            if id(node) in skip or id(node) in inner:
                continue
            if isinstance(node, (ast.JoinedStr, ast.BinOp)):
                forms = _expand(node)
                if forms is None:
                    continue
                inner.update(id(n) for n in ast.walk(node) if n is not node
                             and isinstance(n, (ast.Constant, ast.JoinedStr,
                                                ast.BinOp)))
                for form in forms:
                    built = _template(form)
                    if built is None or not prose(built[0]):
                        continue
                    text, codes = built
                    if "%1" not in text:
                        literals[text] = None
                    elif len(re.findall(r"[^\W\d_]{2,}",
                                        re.sub(r"%\d", " ", text))) >= 2 or \
                            re.search(r"[A-Z][a-z]{2,}", text):
                        templates.setdefault(text, codes)
            elif isinstance(node, ast.Constant) and \
                    isinstance(node.value, str) and _literal_ok(node.value):
                literals[node.value] = None
    return list(literals), templates
