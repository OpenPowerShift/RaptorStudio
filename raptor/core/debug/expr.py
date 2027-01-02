"""Safe, Python-like expression language for debugger conditions and logs.

Qt-free and model-only.  The compiler resolves every reference through a
:class:`~raptor.core.debug.model_index.ModelIndex`, type-checks the tree and
keeps source spans for the GUI highlighter, completion and clickable tokens.
Evaluation never uses ``eval`` and never mutates the model or draws RNG.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from raptor.core.debug.model_index import ModelIndex
from raptor.core.debug.refs import (
    ELEMENT_KINDS,
    STATE_KINDS,
    ElementKind,
    ElementRef,
    canonical_active,
    canonical_colour,
    canonical_mission,
    canonical_state,
    ref_from_dict,
    ref_to_dict,
    state_matches,
    StateValue,
    did_you_mean,
)

MAX_SOURCE = 4096
MAX_AST_DEPTH = 128
MAX_LIST_ITEMS = 100
MAX_NODES = 5000
MAX_TOKENS = 512


class ExpressionError(ValueError):
    """A syntax, type or reference error with a source position."""

    def __init__(self, message: str, pos: int = 0, end: int | None = None):
        self.message = str(message)
        self.pos = max(0, int(pos))
        self.end = max(self.pos, int(end if end is not None else self.pos))
        super().__init__(self.message)


def quote_string(text: str) -> str:
    """A double-quoted string literal the tokenizer reads back as *text*.

    Only the escapes the tokenizer decodes (backslash, quote, newline,
    tab, return); every other character is written as itself. json.dumps
    wrote non-ASCII names as \\uXXXX, which the tokenizer does not decode,
    so Format turned block("ポンプA") into a name that does not exist."""
    out = str(text).replace("\\", "\\\\").replace('"', '\\"')
    out = out.replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r")
    return f'"{out}"'


def line_col(source: str, pos: int) -> tuple[int, int]:
    """1-based (line, column) for a character offset."""
    pos = max(0, min(len(source), int(pos)))
    line = source.count("\n", 0, pos) + 1
    last = source.rfind("\n", 0, pos)
    col = pos - last
    return line, col


def format_error(source: str, exc: ExpressionError) -> str:
    line, col = line_col(source, exc.pos)
    return f"Line {line}, column {col}: {exc.message}"


# ---- types and metadata ---------------------------------------------------

@dataclass(frozen=True)
class ValueType:
    base: str                   # bool | number | string | ref | state |
                                # active | colour | mission | context | list
    kind: ElementKind | None = None
    context: str = ""           # system | phase | capacity for base=context
    elem_kind: ElementKind | None = None  # list item ref kind (None=mixed)


@dataclass(frozen=True)
class FuncInfo:
    name: str
    signature: str
    summary: str
    category: str = "Function"


@dataclass(frozen=True)
class FieldInfo:
    name: str
    type_name: str
    summary: str


FUNCTIONS: dict[str, FuncInfo] = {
    "block": FuncInfo("block", 'block("Name")', "A block reference by name, path or id.", "Target"),
    "node": FuncInfo("node", 'node("Name")', "A regular node reference.", "Target"),
    "event": FuncInfo("event", 'event("Name")', "An event reference.", "Target"),
    "hier": FuncInfo("hier", 'hier("Name")', "A hierarchy reference.", "Target"),
    "link": FuncInfo("link", 'link(block("A"), block("B"), 0)', "A structural link reference (0-based parallel ordinal).", "Target"),
    "resource": FuncInfo("resource", 'resource("Crew")', "A resource pool reference.", "Target"),
    "spare_pool": FuncInfo("spare_pool", 'spare_pool("Pumps")', "A spare pool reference.", "Target"),
    "changed": FuncInfo("changed", "changed(ref)", "True when the element's state changed in this entry.", "Transition"),
    "entered": FuncInfo("entered", 'entered(ref, "State")', "True when the element entered the state in this entry.", "Transition"),
    "left": FuncInfo("left", 'left(ref, "State")', "True when the element left the state in this entry.", "Transition"),
    "changed_any": FuncInfo("changed_any", "changed_any([refs])", "True when any listed element changed in this entry.", "Transition"),
    "entered_any": FuncInfo("entered_any", 'entered_any([refs], "State")', "True when any listed element entered the state.", "Transition"),
    "any_in": FuncInfo("any_in", 'any_in([refs], "State")', "True when any listed element is currently in the state.", "State set"),
    "all_in": FuncInfo("all_in", 'all_in([refs], "State")', "True when every listed element is currently in the state.", "State set"),
}

CONTEXTS: dict[str, str] = {
    "time": "Current run time in native units.",
    "run": "Current 1-based run number.",
    "runs": "Configured number of runs.",
    "event_count": "Scheduler entries processed in this stepped session.",
    "system": "System status: .color .mission .failed.",
    "phase": "Current phase: .index .name .mission.",
    "capacity": "Capacity flow (needs Capacity Analysis).",
}

CONTEXT_FIELDS: dict[str, dict[str, FieldInfo]] = {
    "system": {
        "color": FieldInfo("color", "Colour", "System colour: Green, Yellow, Red or Done."),
        "mission": FieldInfo("mission", "Mission", "Mission or NonMission."),
        "failed": FieldInfo("failed", "Number", "Blocks and events currently down: in repair, on hold, in maintenance, idle or done, as Raptor 7 counts them."),
    },
    "phase": {
        "index": FieldInfo("index", "Number", "1-based current phase index."),
        "name": FieldInfo("name", "Text", "Current phase name."),
        "mission": FieldInfo("mission", "Mission", "Mission or NonMission."),
    },
    "capacity": {
        "flow": FieldInfo("flow", "Number", "Start-node flow."),
        "capacity": FieldInfo("capacity", "Number", "Start-node capacity."),
        "lost": FieldInfo("lost", "Number", "Flow lost: the flow generated minus the flow delivered (0 when everything gets through)."),
    },
}

REF_FIELDS: dict[ElementKind, dict[str, FieldInfo]] = {
    ElementKind.BLOCK: {
        "state": FieldInfo("state", "State", "Block state (Running, Repairing, Done, …)."),
        "active": FieldInfo("active", "Active", "Phase active state: Active, Cut or Linked."),
        "name": FieldInfo("name", "Text", "Block name."),
        "path": FieldInfo("path", "Text", "Hierarchy-qualified block path."),
    },
    ElementKind.NODE: {
        "status": FieldInfo("status", "State", "Node status (Good, Bad, Degraded, …)."),
        "flow": FieldInfo("flow", "Number", "Live node flow (needs Capacity Analysis)."),
        "active": FieldInfo("active", "Active", "Phase active state."),
        "name": FieldInfo("name", "Text", "Node name."),
        "path": FieldInfo("path", "Text", "Hierarchy-qualified node path."),
    },
    ElementKind.EVENT: {
        "state": FieldInfo("state", "State", "Event state: Armed, Success or Failure."),
        "active": FieldInfo("active", "Active", "Phase active state."),
        "name": FieldInfo("name", "Text", "Event name."),
        "path": FieldInfo("path", "Text", "Hierarchy-qualified event path."),
    },
    ElementKind.HIER: {
        "status": FieldInfo("status", "State", "Out-node status (Good, Bad, Degraded, …)."),
        "in": FieldInfo("in", "Node", "Hierarchy In node."),
        "out": FieldInfo("out", "Node", "Hierarchy Out node."),
        "failed": FieldInfo("failed", "Number", "Blocks and events in this hierarchy currently down: in repair, on hold, in maintenance, idle or done."),
        "active": FieldInfo("active", "Active", "Out-node phase active state."),
        "name": FieldInfo("name", "Text", "Hierarchy name."),
        "path": FieldInfo("path", "Text", "Hierarchy path."),
    },
    ElementKind.LINK: {
        "status": FieldInfo("status", "State", "Link status: Up, Down, Idle, …."),
        "state": FieldInfo("state", "State", "Alias of .status."),
        "name": FieldInfo("name", "Text", "Link label."),
        "path": FieldInfo("path", "Text", "Link label."),
    },
    ElementKind.RESOURCE: {
        "available": FieldInfo("available", "Number", "Free units in the pool."),
        "busy": FieldInfo("busy", "Number", "Units currently borrowed."),
        "waiting": FieldInfo("waiting", "Number", "Requests waiting in the queue."),
        "emergency_orders": FieldInfo("emergency_orders", "Number", "Outstanding emergency orders."),
        "name": FieldInfo("name", "Text", "Resource pool name."),
    },
    ElementKind.SPARE_POOL: {
        "stock": FieldInfo("stock", "Number", "Units currently in stock."),
        "on_order": FieldInfo("on_order", "Number", "Outstanding emergency orders."),
        "name": FieldInfo("name", "Text", "Spare pool name."),
    },
}

CATEGORIES: tuple[str, ...] = (
    "Context", "Target", "Attribute", "Function", "Transition", "State set",
    "Operator", "State", "Value",
)


# ---- tokens and AST -------------------------------------------------------

@dataclass
class Token:
    kind: str
    text: str
    start: int
    end: int
    value: Any = None


@dataclass
class Node:
    pos: int = 0
    end: int = 0
    value_type: ValueType | None = None


@dataclass
class Literal(Node):
    value: Any = None
    lit_type: str = "str"        # str | int | float | bool
    state_kind: ElementKind | None = None
    state_family: str = ""       # active | colour | mission


@dataclass
class Name(Node):
    name: str = ""


@dataclass
class Attr(Node):
    obj: Node | None = None
    name: str = ""
    attr_source: str = ""
    attr_name: str = ""
    child_ref: ElementRef | None = None


@dataclass
class Call(Node):
    name: str = ""
    args: list[Node] = field(default_factory=list)
    ref_key: str = ""
    ref: ElementRef | None = None
    state_kind: ElementKind | None = None
    state_token: str = ""


@dataclass
class Unary(Node):
    op: str = ""
    operand: Node | None = None


@dataclass
class Binary(Node):
    op: str = ""
    left: Node | None = None
    right: Node | None = None
    compare_kind: str = ""       # state | enum | plain
    state_kind: ElementKind | None = None
    enum_family: str = ""


@dataclass
class ListExpr(Node):
    items: list[Node] = field(default_factory=list)
    elem_kind: ElementKind | None = None


_COMP_OPS = ("==", "!=", "<", "<=", ">", ">=")
#: Functions whose state argument may be a list of states.
STATE_LIST_FUNCS = frozenset(
    {"entered", "left", "entered_any", "any_in", "all_in"})
#: Joins the states of a state list in a stored ``state_token``.
STATE_SEPARATOR = "|"


def state_tokens(token: str) -> list[str]:
    """The states one stored ``state_token`` stands for."""
    return [t for t in str(token or "").split(STATE_SEPARATOR) if t]
_TWO_CHAR = ("==", "!=", "<=", ">=")
_SINGLE = set("+-*/(),.[]<>")
_KEYWORDS = {"and", "or", "not"}


def tokenize(source: str) -> list[Token]:  # noqa: C901, PLR0912, PLR0915
    if len(source) > MAX_SOURCE:
        raise ExpressionError(
            f"expression is too long (limit {MAX_SOURCE} characters)",
            MAX_SOURCE, len(source))
    tokens: list[Token] = []
    i, n = 0, len(source)
    while i < n:
        c = source[i]
        if c in " \t\r\n":
            i += 1
            continue
        if c in ('"', "'"):
            start, quote = i, c
            i += 1
            buf: list[str] = []
            while i < n:
                ch = source[i]
                if ch == "\\":
                    i += 1
                    if i >= n:
                        raise ExpressionError("unterminated string", start, n)
                    esc = source[i]
                    buf.append({"n": "\n", "t": "\t", "r": "\r",
                                "\\": "\\", '"': '"', "'": "'"}.get(esc, esc))
                    i += 1
                elif ch == quote:
                    i += 1
                    break
                else:
                    buf.append(ch)
                    i += 1
            else:
                raise ExpressionError("unterminated string", start, n)
            tokens.append(Token("STRING", source[start:i], start, i,
                                "".join(buf)))
            continue
        if c.isdigit():
            start = i
            while i < n and source[i].isdigit():
                i += 1
            is_float = False
            if i < n and source[i] == "." and i + 1 < n \
                    and source[i + 1].isdigit():
                is_float = True
                i += 1
                while i < n and source[i].isdigit():
                    i += 1
            if i < n and source[i] in "eE":
                j = i + 1
                if j < n and source[j] in "+-":
                    j += 1
                if j < n and source[j].isdigit():
                    is_float = True
                    i = j
                    while i < n and source[i].isdigit():
                        i += 1
            text = source[start:i]
            try:
                value = float(text) if is_float else int(text)
            except ValueError as exc:
                raise ExpressionError(f"invalid number {text!r}", start, i) from exc
            if i < n and source[i] == "%":
                # 50% -- a share of the flow generated, beside a capacity
                # value (checked by the compiler).
                i += 1
                tokens.append(Token("PERCENT", source[start:i], start, i,
                                    float(value)))
                continue
            tokens.append(Token("FLOAT" if is_float else "INT", text, start, i,
                                value))
            continue
        if c.isalpha() or c == "_":
            start = i
            while i < n and (source[i].isalnum() or source[i] == "_"):
                i += 1
            text = source[start:i]
            tokens.append(Token("IDENT", text, start, i, text))
            continue
        if source[i:i + 2] in _TWO_CHAR:
            tokens.append(Token("OP", source[i:i + 2], i, i + 2,
                                source[i:i + 2]))
            i += 2
            continue
        if c in _SINGLE:
            tokens.append(Token("OP", c, i, i + 1, c))
            i += 1
            continue
        hint = {"&": "; write 'and' instead of &&",
                "|": "; write 'or' instead of ||",
                "!": "; write 'not' instead of !",
                "%": "; write a percentage with no space, e.g. 50%"
                }.get(c, "")
        raise ExpressionError(f"unexpected character {c!r}{hint}", i, i + 1)
    if len(tokens) > MAX_TOKENS:
        raise ExpressionError(
            f"expression has too many tokens (limit {MAX_TOKENS})",
            tokens[MAX_TOKENS].start, tokens[MAX_TOKENS].end)
    tokens.append(Token("EOF", "", n, n, None))
    return tokens


class _Parser:
    def __init__(self, tokens: list[Token]):
        self.tokens = tokens
        self.i = 0
        self.depth = 0

    def peek(self, offset: int = 0) -> Token:
        return self.tokens[min(self.i + offset, len(self.tokens) - 1)]

    def advance(self) -> Token:
        tok = self.peek()
        self.i += 1
        return tok

    def accept(self, kind: str, value: Any = None) -> Token | None:
        tok = self.peek()
        if tok.kind == kind and (value is None or tok.value == value
                                 or tok.text == value):
            return self.advance()
        return None

    def expect(self, kind: str, value: Any = None) -> Token:
        tok = self.accept(kind, value)
        if tok is None:
            got = self.peek()
            want = value if value is not None else kind
            if value is None:
                # Token kinds are internal; name what the user must write.
                want = {"IDENT": "a name", "NUMBER": "a number",
                        "STRING": "a quoted text"}.get(kind, kind)
                raise ExpressionError(
                    f"expected {want}, found "
                    + ("end of expression" if got.kind == "EOF"
                       else repr(got.text)), got.start, got.end)
            where = "end of expression" if got.kind == "EOF" else repr(got.text)
            raise ExpressionError(f"expected {want!r}, found {where}",
                                  got.start, got.end)
        return tok

    def parse(self) -> Node:
        node = self.parse_or()
        tok = self.peek()
        if tok.kind != "EOF":
            raise ExpressionError(f"unexpected {tok.text!r}", tok.start, tok.end)
        return node

    def parse_or(self) -> Node:
        left = self.parse_and()
        while (tok := self.peek()).kind == "IDENT" and tok.text == "or":
            self.advance()
            right = self.parse_and()
            left = Binary(pos=tok.start, end=right.end, op="or",
                          left=left, right=right)
        return left

    def parse_and(self) -> Node:
        left = self.parse_not()
        while (tok := self.peek()).kind == "IDENT" and tok.text == "and":
            self.advance()
            right = self.parse_not()
            left = Binary(pos=tok.start, end=right.end, op="and",
                          left=left, right=right)
        return left

    def parse_not(self) -> Node:
        tok = self.accept("IDENT", "not")
        if tok is not None:
            self.depth += 1
            if self.depth > MAX_AST_DEPTH + 8:
                raise ExpressionError("expression is nested too deeply",
                                      tok.start, tok.end)
            try:
                operand = self.parse_not()
            finally:
                self.depth -= 1
            return Unary(pos=tok.start, end=operand.end, op="not",
                         operand=operand)
        return self.parse_comparison()

    def parse_comparison(self) -> Node:
        left = self.parse_arith()
        tok = self.peek()
        if tok.kind == "OP" and tok.text in _COMP_OPS:
            self.advance()
            right = self.parse_arith()
            nxt = self.peek()
            if nxt.kind == "OP" and nxt.text in _COMP_OPS:
                raise ExpressionError(
                    "chained comparisons are not supported; join two "
                    "comparisons with 'and'", nxt.start, nxt.end)
            return Binary(pos=left.pos, end=right.end, op=tok.text,
                          left=left, right=right)
        return left

    def parse_arith(self) -> Node:
        left = self.parse_term()
        while (tok := self.peek()).kind == "OP" and tok.text in ("+", "-"):
            self.advance()
            right = self.parse_term()
            left = Binary(pos=left.pos, end=right.end, op=tok.text,
                          left=left, right=right)
        return left

    def parse_term(self) -> Node:
        left = self.parse_unary()
        while (tok := self.peek()).kind == "OP" and tok.text in ("*", "/"):
            self.advance()
            right = self.parse_unary()
            left = Binary(pos=left.pos, end=right.end, op=tok.text,
                          left=left, right=right)
        return left

    def parse_unary(self) -> Node:
        tok = self.peek()
        if tok.kind == "OP" and tok.text in ("+", "-"):
            self.advance()
            self.depth += 1
            if self.depth > MAX_AST_DEPTH + 8:
                raise ExpressionError("expression is nested too deeply",
                                      tok.start, tok.end)
            try:
                operand = self.parse_unary()
            finally:
                self.depth -= 1
            return Unary(pos=tok.start, end=operand.end, op=tok.text,
                         operand=operand)
        return self.parse_postfix()

    def parse_postfix(self) -> Node:
        node = self.parse_primary()
        while (dot := self.peek()).kind == "OP" and dot.text == ".":
            self.advance()
            name = self.expect("IDENT")
            node = Attr(pos=dot.start, end=name.end, obj=node,
                        name=str(name.value))
        return node

    def _nested(self, fn):
        self.depth += 1
        if self.depth > MAX_AST_DEPTH + 8:
            tok = self.peek()
            raise ExpressionError("expression is nested too deeply",
                                  tok.start, tok.end)
        try:
            return fn()
        finally:
            self.depth -= 1

    def parse_primary(self) -> Node:  # noqa: C901, PLR0912, PLR0915
        tok = self.peek()
        if tok.kind == "INT":
            self.advance()
            return Literal(pos=tok.start, end=tok.end, value=tok.value,
                           lit_type="int")
        if tok.kind == "FLOAT":
            self.advance()
            return Literal(pos=tok.start, end=tok.end, value=tok.value,
                           lit_type="float")
        if tok.kind == "PERCENT":
            self.advance()
            return Literal(pos=tok.start, end=tok.end, value=tok.value,
                           lit_type="percent")
        if tok.kind == "STRING":
            self.advance()
            return Literal(pos=tok.start, end=tok.end, value=tok.value,
                           lit_type="str")
        if tok.kind == "IDENT":
            self.advance()
            low = tok.text.lower()
            if tok.text in ("True", "False", "true", "false"):
                return Literal(pos=tok.start, end=tok.end, value=low == "true",
                               lit_type="bool")
            if self.peek().kind == "OP" and self.peek().text == "(":
                if self.depth > MAX_AST_DEPTH + 8:
                    raise ExpressionError("expression is nested too deeply",
                                          tok.start, tok.end)
                self.advance()
                args: list[Node] = []
                self.depth += 1
                try:
                    if not (self.peek().kind == "OP"
                            and self.peek().text == ")"):
                        while True:
                            args.append(self._nested(self.parse_or))
                            if self.accept("OP", ","):
                                if self.peek().kind == "OP" \
                                        and self.peek().text == ")":
                                    break
                                continue
                            break
                    close = self.expect("OP", ")")
                finally:
                    self.depth -= 1
                return Call(pos=tok.start, end=close.end, name=tok.text,
                            args=args)
            if tok.text in _KEYWORDS:
                raise ExpressionError(f"unexpected keyword {tok.text!r}",
                                      tok.start, tok.end)
            return Name(pos=tok.start, end=tok.end, name=tok.text)
        if tok.kind == "OP" and tok.text == "(":
            self.advance()
            inner = self._nested(self.parse_or)
            close = self.expect("OP", ")")
            # Keep the inner expression's node; spans still cover its tokens.
            inner.end = max(inner.end, close.end)
            return inner
        if tok.kind == "OP" and tok.text == "[":
            self.advance()
            items: list[Node] = []
            self.depth += 1
            try:
                if not (self.peek().kind == "OP" and self.peek().text == "]"):
                    while True:
                        items.append(self._nested(self.parse_or))
                        if self.accept("OP", ","):
                            if self.peek().kind == "OP" \
                                    and self.peek().text == "]":
                                break
                            continue
                        break
                close = self.expect("OP", "]")
            finally:
                self.depth -= 1
            if len(items) > MAX_LIST_ITEMS:
                raise ExpressionError(
                    f"a list can hold at most {MAX_LIST_ITEMS} references",
                    tok.start, close.end)
            return ListExpr(pos=tok.start, end=close.end, items=items)
        where = "end of expression" if tok.kind == "EOF" else repr(tok.text)
        raise ExpressionError(f"expected a value, found {where}",
                              tok.start, tok.end)


# ---- compiler -------------------------------------------------------------

def _walk_depth(node: Node, depth: int = 1) -> int:
    if depth > MAX_AST_DEPTH:
        raise ExpressionError("expression is nested too deeply",
                              node.pos, node.end)
    children: list[Node] = []
    if isinstance(node, Attr) and node.obj is not None:
        children = [node.obj]
    elif isinstance(node, Call):
        children = list(node.args)
    elif isinstance(node, Unary) and node.operand is not None:
        children = [node.operand]
    elif isinstance(node, Binary) and node.left is not None \
            and node.right is not None:
        children = [node.left, node.right]
    elif isinstance(node, ListExpr):
        children = list(node.items)
    best = depth
    for child in children:
        best = max(best, _walk_depth(child, depth + 1))
    return best


def _count_nodes(node: Node) -> int:
    n = 1
    if isinstance(node, Attr) and node.obj is not None:
        n += _count_nodes(node.obj)
    elif isinstance(node, Call):
        n += sum(_count_nodes(a) for a in node.args)
    elif isinstance(node, Unary) and node.operand is not None:
        n += _count_nodes(node.operand)
    elif isinstance(node, Binary) and node.left is not None \
            and node.right is not None:
        n += _count_nodes(node.left) + _count_nodes(node.right)
    elif isinstance(node, ListExpr):
        n += sum(_count_nodes(a) for a in node.items)
    return n


class _Compiler:
    def __init__(self, index: ModelIndex, capacity_analysis: bool | None):
        self.index = index
        self.capacity_analysis = (index.capacity_analysis
                                  if capacity_analysis is None
                                  else bool(capacity_analysis))
        self.refs: dict[str, ElementRef] = {}

    def err(self, message: str, node: Node) -> ExpressionError:
        return ExpressionError(message, node.pos, node.end)

    def _element_name_hint(self, name: str) -> str:
        """'; did you mean block("Pump_A")?' when a bare name is an element."""
        for ref in getattr(self.index, "elements", ()) or ():
            if getattr(ref, "name", None) == name \
                    and ref.kind.value in ("block", "node", "event", "hier"):
                return f'; element names go in quotes: {ref.kind.value}("{name}")'
        return ""

    def _bind_ref(self, call: Call, ref: ElementRef) -> ValueType:
        key = f"r{len(self.refs) + 1}"
        call.ref_key = key
        call.ref = ref
        self.refs[key] = ref
        return ValueType("ref", kind=ref.kind)

    def _capacity_error(self, node: Node) -> ExpressionError:
        return self.err(
            "Capacity Analysis is off — enable it in Project Settings to "
            "use capacity values", node)

    def compile(self, node: Node) -> ValueType:  # noqa: C901, PLR0912, PLR0915
        if _count_nodes(node) > MAX_NODES:
            raise ExpressionError("expression is too large", node.pos, node.end)
        _walk_depth(node)
        return self._check(node)

    def _check(self, node: Node) -> ValueType:  # noqa: C901, PLR0912, PLR0915
        if isinstance(node, Literal):
            if node.lit_type == "bool":
                node.value_type = ValueType("bool")
            elif node.lit_type in ("int", "float", "percent"):
                node.value_type = ValueType("number")
            else:
                node.value_type = ValueType("string")
            return node.value_type
        if isinstance(node, Name):
            if node.name in ("time", "run", "runs", "event_count"):
                node.value_type = ValueType("number")
            elif node.name in ("system", "phase", "capacity"):
                node.value_type = ValueType("context", context=node.name)
            else:
                hint = ""
                if node.name in ("block", "node", "event", "hier", "link"):
                    hint = f'; call it as {node.name}("Name")'
                else:
                    hint = (self._element_name_hint(node.name)
                            or did_you_mean(node.name, [*CONTEXTS, *FUNCTIONS]))
                raise self.err(f"unknown name {node.name!r}{hint}", node)
            return node.value_type
        if isinstance(node, ListExpr):
            if not node.items:
                raise self.err("a reference list cannot be empty", node)
            if len(node.items) > MAX_LIST_ITEMS:
                raise self.err(
                    f"a list can hold at most {MAX_LIST_ITEMS} references",
                    node)
            kinds: set[ElementKind] = set()
            for item in node.items:
                t = self._check(item)
                if t.base != "ref" or t.kind is None \
                        or t.kind not in STATE_KINDS:
                    raise self.err(
                        "a list may only contain element references", item)
                kinds.add(t.kind)
            node.elem_kind = next(iter(kinds)) if len(kinds) == 1 else None
            node.value_type = ValueType("list", kind=node.elem_kind,
                                        elem_kind=node.elem_kind)
            return node.value_type
        if isinstance(node, Call):
            return self._check_call(node)
        if isinstance(node, Attr):
            return self._check_attr(node)
        if isinstance(node, Unary):
            assert node.operand is not None
            t = self._check(node.operand)
            if node.op == "not":
                if t.base != "bool":
                    raise self.err("'not' needs a true/false value", node)
                node.value_type = ValueType("bool")
            else:
                if t.base != "number":
                    raise self.err(f"unary {node.op!r} needs a number", node)
                node.value_type = ValueType("number")
            return node.value_type
        if isinstance(node, Binary):
            return self._check_binary(node)
        raise self.err("unsupported expression", node)

    def _check_call(self, node: Call) -> ValueType:  # noqa: C901, PLR0912, PLR0915
        name, args = node.name, node.args
        if name in ("block", "node", "event", "hier"):
            if len(args) != 1:
                raise self.err(f"{name}() takes one name or id", node)
            arg = args[0]
            self._check(arg)
            if not isinstance(arg, Literal) or arg.lit_type not in ("str", "int"):
                raise self.err(
                    f"{name}() expects a literal name or integer id", arg)
            kind = ElementKind(name)
            try:
                ref = self.index.resolve_name(kind, arg.value)
            except ValueError as exc:
                raise self.err(str(exc), arg) from None
            return self._bind_ref(node, ref)
        if name in ("resource", "spare_pool"):
            if len(args) != 1:
                raise self.err(f"{name}() takes one pool name", node)
            arg = args[0]
            self._check(arg)
            if not isinstance(arg, Literal) or arg.lit_type != "str":
                raise self.err(f"{name}() expects a quoted pool name", arg)
            kind = (ElementKind.RESOURCE if name == "resource"
                    else ElementKind.SPARE_POOL)
            try:
                ref = self.index.resolve_name(kind, arg.value)
            except ValueError as exc:
                raise self.err(str(exc), arg) from None
            return self._bind_ref(node, ref)
        if name == "link":
            if len(args) != 3:
                raise self.err(
                    "link() takes a from reference, a to reference and a "
                    "0-based ordinal", node)
            from_t = self._check(args[0])
            to_t = self._check(args[1])
            for t, arg in ((from_t, args[0]), (to_t, args[1])):
                allowed = (ElementKind.BLOCK, ElementKind.NODE,
                           ElementKind.EVENT, ElementKind.HIER)
                if t.base != "ref" or t.kind not in allowed:
                    raise self.err(
                        "link endpoints must be block, node, event or "
                        "hierarchy references", arg)
            ordinal = args[2]
            self._check(ordinal)
            if not isinstance(ordinal, Literal) or ordinal.lit_type != "int":
                raise self.err("link ordinal must be an integer literal",
                               ordinal)
            from_ref = (getattr(args[0], "ref", None)
                        or getattr(args[0], "child_ref", None))
            to_ref = (getattr(args[1], "ref", None)
                      or getattr(args[1], "child_ref", None))
            if from_ref is None or to_ref is None:
                raise self.err("link endpoints did not resolve", node)
            try:
                ref = self.index.resolve_link(from_ref, to_ref,
                                              int(ordinal.value))
            except ValueError as exc:
                raise self.err(str(exc), node) from None
            return self._bind_ref(node, ref)
        if name in ("changed", "changed_any"):
            if len(args) != 1:
                raise self.err(f"{name}() takes one argument", node)
            if name == "changed":
                t = self._check(args[0])
                if t.base != "ref" or t.kind not in STATE_KINDS:
                    raise self.err("changed() expects an element reference",
                                   args[0])
            else:
                t = self._check(args[0])
                if t.base != "list":
                    raise self.err(
                        "changed_any() expects a list of element references",
                        args[0])
            node.value_type = ValueType("bool")
            return node.value_type
        if name in ("entered", "left"):
            if len(args) != 2:
                raise self.err(f"{name}() takes a reference and a state",
                               node)
            t = self._check(args[0])
            if t.base != "ref" or t.kind not in STATE_KINDS:
                raise self.err(f"{name}() expects an element reference",
                               args[0])
            token = self._check_state_arg(args, 1, t.kind)
            node.state_kind = t.kind
            node.state_token = token
            node.value_type = ValueType("bool")
            return node.value_type
        if name in ("entered_any", "any_in", "all_in"):
            if len(args) != 2:
                raise self.err(f"{name}() takes a reference list and a state",
                               node)
            t = self._check(args[0])
            if t.base != "list" or t.kind is None:
                if t.base == "list" and t.kind is None:
                    raise self.err(
                        f"{name}() needs references of one element kind",
                        args[0])
                raise self.err(
                    f"{name}() expects a list of element references", args[0])
            token = self._check_state_arg(args, 1, t.kind)
            node.state_kind = t.kind
            node.state_token = token
            node.value_type = ValueType("bool")
            return node.value_type
        if name in CONTEXTS:
            raise self.err(f"{name} is a value, not a function", node)
        raise self.err(
            f"unknown function {name!r}{did_you_mean(name, FUNCTIONS)}", node)

    def _check_state_arg(self, args: list[Node], i: int,
                         kind: ElementKind) -> str:
        """A state argument: one state, or a list of them --
        ``entered(block("Pump_A"), [Repairing, RepHold])`` is true when
        it entered either. Several states are stored joined by "|"."""
        node = args[i]
        if isinstance(node, ListExpr):
            if not node.items:
                raise self.err("a state list needs at least one state", node)
            tokens: list[str] = []
            for j, item in enumerate(node.items):
                item = node.items[j] = self._bare_state_literal(item)
                token = self._check_state_literal(item, kind)
                if token not in tokens:
                    tokens.append(token)
            node.value_type = ValueType("list")
            return STATE_SEPARATOR.join(tokens)
        args[i] = self._bare_state_literal(node)
        return self._check_state_literal(args[i], kind)

    @staticmethod
    def _bare_state_literal(node: Node) -> Node:
        """Allow a bare state identifier where a quoted state is expected."""
        if isinstance(node, Name):
            return Literal(pos=node.pos, end=node.end, value=node.name,
                           lit_type="str")
        return node

    def _check_state_literal(self, node: Node, kind: ElementKind) -> str:
        self._check(node)
        if not isinstance(node, Literal) or node.lit_type != "str":
            raise self.err("expected a state name (quoted or bare)", node)
        try:
            canonical = canonical_state(kind, str(node.value))
        except ValueError as exc:
            raise self.err(str(exc), node) from None
        node.value = canonical
        node.state_kind = kind
        return canonical

    def _check_attr(self, node: Attr) -> ValueType:  # noqa: C901, PLR0912, PLR0915
        assert node.obj is not None
        base = self._check(node.obj)
        attr = node.name
        if base.base == "ref" and base.kind is not None:
            kind = base.kind
            ref = getattr(node.obj, "ref", None)
            if kind is ElementKind.HIER and attr in ("in", "out"):
                info = self.index.hiers.get(int(ref.id)) if ref else None
                if ref is None or info is None:
                    raise self.err("hierarchy is no longer in the model", node)
                node_id = int(info["in_id"] if attr == "in" else info["out_id"])
                child = self.index.by_key.get(
                    (ElementKind.NODE.value, node_id))
                if child is None:
                    raise self.err(
                        f"hierarchy {ref.label()} has no {attr.title()} node",
                        node)
                node.attr_source = "child_ref"
                node.attr_name = attr
                node.child_ref = child
                key = f"r{len(self.refs) + 1}"
                self.refs[key] = child
                node.value_type = ValueType("ref", kind=ElementKind.NODE)
                return node.value_type
            if kind is ElementKind.HIER and attr in ("status", "state"):
                node.attr_source = "ref_state"
                node.value_type = ValueType("state", kind=ElementKind.HIER)
                return node.value_type
            if kind is ElementKind.NODE and attr in ("status", "state"):
                node.attr_source = "ref_state"
                node.value_type = ValueType("state", kind=ElementKind.NODE)
                return node.value_type
            if kind is ElementKind.LINK and attr in ("status", "state"):
                node.attr_source = "ref_state"
                node.value_type = ValueType("state", kind=ElementKind.LINK)
                return node.value_type
            if kind is ElementKind.BLOCK and attr == "state":
                node.attr_source = "ref_state"
                node.value_type = ValueType("state", kind=ElementKind.BLOCK)
                return node.value_type
            if kind is ElementKind.EVENT and attr == "state":
                node.attr_source = "ref_state"
                node.value_type = ValueType("state", kind=ElementKind.EVENT)
                return node.value_type
            if attr == "active" and kind in (
                    ElementKind.BLOCK, ElementKind.NODE, ElementKind.EVENT,
                    ElementKind.HIER):
                node.attr_source = "ref_active"
                node.value_type = ValueType("active")
                return node.value_type
            if attr in ("name", "path"):
                node.attr_source = "ref_name" if attr == "name" else "ref_path"
                node.value_type = ValueType("string")
                return node.value_type
            if kind is ElementKind.HIER and attr == "failed":
                node.attr_source = "hier_failed"
                node.value_type = ValueType("number")
                return node.value_type
            if kind is ElementKind.NODE and attr == "flow":
                if not self.capacity_analysis:
                    raise self._capacity_error(node)
                node.attr_source = "node_flow"
                node.value_type = ValueType("number")
                return node.value_type
            fields = REF_FIELDS.get(kind, {})
            if attr in fields:
                if kind is ElementKind.RESOURCE:
                    node.attr_source = "resource_value"
                    node.attr_name = attr
                    node.value_type = ValueType("number")
                    return node.value_type
                if kind is ElementKind.SPARE_POOL:
                    node.attr_source = "spare_value"
                    node.attr_name = attr
                    node.value_type = ValueType("number")
                    return node.value_type
            valid = ", ".join(sorted(fields)) or "no attributes"
            raise self.err(
                f"{kind.value} has no attribute .{attr} (available: {valid})"
                f"{did_you_mean(attr, fields)}", node)
        if base.base == "context":
            ctx = base.context
            fields = CONTEXT_FIELDS.get(ctx, {})
            if attr == "colour" and "color" in fields:
                attr = "color"      # British spelling, as in the GUI
            if attr not in fields:
                valid = ", ".join(sorted(fields))
                raise self.err(
                    f"{ctx} has no attribute .{attr} (available: {valid})"
                    f"{did_you_mean(attr, fields)}", node)
            if ctx == "capacity" and not self.capacity_analysis:
                raise self._capacity_error(node)
            node.attr_name = attr
            node.attr_source = f"{ctx}_{attr}"
            kind_map = {
                "color": ValueType("colour"),
                "mission": ValueType("mission"),
                "index": ValueType("number"),
                "failed": ValueType("number"),
                "name": ValueType("string"),
                "flow": ValueType("number"),
                "capacity": ValueType("number"),
                "lost": ValueType("number"),
            }
            node.value_type = kind_map[attr]
            return node.value_type
        raise self.err(
            f"{base.base} value has no attribute .{attr}", node)

    def _check_binary(self, node: Binary) -> ValueType:  # noqa: C901, PLR0912, PLR0915
        assert node.left is not None and node.right is not None

        def check_operand(sub: Node):
            if isinstance(sub, Name):
                try:
                    return self._check(sub), None
                except ExpressionError as exc:
                    if exc.message.startswith("unknown name"):
                        return None, exc
                    raise
            return self._check(sub), None

        lt, lerr = check_operand(node.left)
        rt, rerr = check_operand(node.right)
        if lerr is not None or rerr is not None:
            if (lerr is not None and rerr is None and rt is not None
                    and rt.base in ("state", "active", "colour", "mission")
                    and isinstance(node.left, Name)):
                node.left = self._bare_state_literal(node.left)
                lt = self._check(node.left)
                lerr = None
            elif (rerr is not None and lerr is None and lt is not None
                  and lt.base in ("state", "active", "colour", "mission")
                  and isinstance(node.right, Name)):
                node.right = self._bare_state_literal(node.right)
                rt = self._check(node.right)
                rerr = None
            elif lerr is not None:
                raise lerr
            else:
                raise rerr
        op = node.op
        if op in ("and", "or"):
            if lt.base != "bool" or rt.base != "bool":
                raise self.err(f"'{op}' needs true/false values on both sides",
                               node)
            node.value_type = ValueType("bool")
            return node.value_type
        for side in (node.left, node.right):
            if isinstance(side, Unary) and side.op == "-" \
                    and isinstance(side.operand, Literal) \
                    and side.operand.lit_type == "percent":
                raise self.err("a percentage cannot be below 0%", side)
        percent = [side for side in (node.left, node.right)
                   if isinstance(side, Literal) and side.lit_type == "percent"]
        if percent:
            other = node.right if percent[0] is node.left else node.left
            if op not in _COMP_OPS or len(percent) > 1 \
                    or not _is_capacity_value(other):
                raise self.err(
                    "a percentage compares with a capacity value: "
                    "capacity.lost > 50% is true when more than half the "
                    "flow generated is lost", percent[0])
            # capacity.capacity may be more than the flow generated
            if float(percent[0].value) > 100 and isinstance(other, Attr) \
                    and other.name in ("flow", "lost"):
                raise self.err(
                    f"capacity.{other.name} is never more than 100% of the "
                    "flow generated", percent[0])
        if op in ("+", "-", "*", "/"):
            if lt.base != "number" or rt.base != "number":
                raise self.err(f"'{op}' needs numbers on both sides", node)
            node.value_type = ValueType("number")
            return node.value_type
        if op not in _COMP_OPS:
            raise self.err(f"unsupported operator {op!r}", node)
        if op not in ("==", "!=") and any(
                t.base in ("state", "active", "colour", "mission")
                for t in (lt, rt)):
            raise self.err(
                "states, colours and active states support only == and !=",
                node)
        # Equality / ordering comparisons.
        state_bases = {"state"}
        enum_bases = {"active", "colour", "mission"}
        for side, other, _lnode, rnode in (
                (lt, rt, node.left, node.right),
                (rt, lt, node.right, node.left)):
            if side.base in state_bases:
                if other.base == "string" and isinstance(rnode, Literal) \
                        and rnode.lit_type == "str":
                    assert side.kind is not None
                    token = self._check_state_literal(rnode, side.kind)
                    node.compare_kind = "state"
                    node.state_kind = side.kind
                    node.value_type = ValueType("bool")
                    _ = token
                    return node.value_type
                if other.base == "state":
                    if other.kind != side.kind:
                        raise self.err(
                            "cannot compare states of different element kinds",
                            node)
                    node.compare_kind = "state"
                    node.state_kind = side.kind
                    node.value_type = ValueType("bool")
                    return node.value_type
                raise self.err(
                    f"a {side.kind.value if side.kind else ''} state can only "
                    "be compared with a state name", node)
        for side, other, _lnode, rnode in (
                (lt, rt, node.left, node.right),
                (rt, lt, node.right, node.left)):
            if side.base in enum_bases:
                if other.base == "string" and isinstance(rnode, Literal) \
                        and rnode.lit_type == "str":
                    family = side.base
                    canon = {"active": canonical_active,
                             "colour": canonical_colour,
                             "mission": canonical_mission}[family]
                    try:
                        token = canon(str(rnode.value))
                    except ValueError as exc:
                        raise self.err(str(exc), rnode) from None
                    rnode.value = token
                    rnode.state_family = family
                    node.compare_kind = "enum"
                    node.enum_family = family
                    node.value_type = ValueType("bool")
                    return node.value_type
                if other.base == side.base:
                    node.compare_kind = "enum"
                    node.enum_family = side.base
                    node.value_type = ValueType("bool")
                    return node.value_type
                raise self.err(
                    f"{side.base} can only be compared with a matching value",
                    node)
        # Plain comparisons.
        if op in ("<", "<=", ">", ">="):
            if lt.base != "number" or rt.base != "number":
                raise self.err(
                    f"'{op}' needs numbers on both sides", node)
        else:
            if lt.base != rt.base or lt.base not in ("number", "string", "bool"):
                raise self.err(
                    "both sides must have the same value type", node)
        node.compare_kind = "plain"
        node.value_type = ValueType("bool")
        return node.value_type


@dataclass
class CompiledExpression:
    source: str
    ast: Node
    refs: dict[str, ElementRef]
    root_type: ValueType = field(default_factory=lambda: ValueType("bool"))

    def targets(self) -> tuple[ElementRef, ...]:
        """Element references in first-use order (for snapshots and scope)."""
        seen: dict[tuple[str, int], ElementRef] = {}
        for ref in self.refs.values():
            if ref.kind in ELEMENT_KINDS:
                seen.setdefault(ref.key, ref)
        return tuple(seen.values())

    def element_refs(self) -> tuple[ElementRef, ...]:
        """All element refs, including link endpoints and nested node refs."""
        return self.targets()

    def transition_calls(self) -> tuple[Call, ...]:  # noqa: C901
        """changed/entered/left calls: true only at the entry they happen."""
        cached = self.__dict__.get("_transition_calls")
        if cached is None:
            found: list[Call] = []

            def walk(node: Any) -> None:
                if isinstance(node, Call):
                    if node.name in TRANSITION_FUNCS:
                        found.append(node)
                    for arg in node.args:
                        walk(arg)
                elif isinstance(node, Unary):
                    walk(node.operand)
                elif isinstance(node, Binary):
                    walk(node.left)
                    walk(node.right)
                elif isinstance(node, ListExpr):
                    for item in node.items:
                        walk(item)
                elif isinstance(node, Attr):
                    walk(node.obj)

            walk(self.ast)
            cached = tuple(found)
            self.__dict__["_transition_calls"] = cached
        return cached

    def transition_refs(self) -> tuple[ElementRef, ...]:
        """Elements whose change a transition call tests."""
        seen: dict[Any, ElementRef] = {}

        def walk(node: Any) -> None:
            if isinstance(node, Call):
                if node.ref is not None:
                    seen.setdefault(node.ref.key, node.ref)
                for arg in node.args:
                    walk(arg)
            elif isinstance(node, ListExpr):
                for item in node.items:
                    walk(item)
            elif isinstance(node, Attr):
                walk(node.obj)

        for call in self.transition_calls():
            walk(call)
        return tuple(seen.values())

    def transition_now(self, ctx: Any) -> bool:
        """True when one of its transition calls fired at this entry.

        A transition is a pulse: two in consecutive entries are two events,
        so a rising-edge breakpoint must not merge them into one long
        "still true" stretch."""
        for call in self.transition_calls():
            try:
                if bool(_eval(call, ctx)):
                    return True
            except Exception:  # noqa: BLE001 - evaluation reports elsewhere
                continue
        return False


TRANSITION_FUNCS = frozenset(
    {"changed", "entered", "left", "changed_any", "entered_any"})


def compile_expression(source: str, index: ModelIndex, *,
                       capacity_analysis: bool | None = None
                       ) -> CompiledExpression:
    """Parse, resolve and type-check a condition expression."""
    text = str(source or "").strip()
    if not text:
        raise ExpressionError("enter a condition", 0, len(str(source or "")))
    try:
        parser = _Parser(tokenize(text))
        ast = parser.parse()
        compiler = _Compiler(index, capacity_analysis)
        root = compiler.compile(ast)
    except RecursionError:
        raise ExpressionError("expression is nested too deeply", 0,
                              len(text)) from None
    if root.base != "bool":
        raise ExpressionError(
            "the condition must be true or false; compare a field, for "
            "example block(\"Pump_A\").state == \"Repairing\"",
            0, len(text))
    return CompiledExpression(source=text, ast=ast, refs=compiler.refs,
                              root_type=root)


#: Functions whose second argument is a state, which may be a bare word.
_STATE_ARG = ("entered", "left", "entered_any", "any_in", "all_in")


def _checkable_parts(node: Node) -> list[Node]:
    """The parts of `node` that can be checked without it. A bare word that
    may be a state name ("Running") means nothing on its own, so it is left
    out."""
    if isinstance(node, Binary):
        sides = [s for s in (node.left, node.right) if s is not None]
        if all(isinstance(s, Name) for s in sides):
            return sides
        arithmetic = node.op in ("+", "-", "*", "/")
        return [s for s in sides if arithmetic or not isinstance(s, Name)]
    if isinstance(node, Call):
        return list(node.args[:1] if node.name in _STATE_ARG else node.args)
    if isinstance(node, Unary):
        return [node.operand] if node.operand is not None else []
    if isinstance(node, Attr):
        return [node.obj] if node.obj is not None else []
    return list(node.items) if isinstance(node, ListExpr) else []


def _errors_in(node: Node, compiler: _Compiler) -> list[ExpressionError]:
    """Every error in `node`: its own first one, and those of its parts."""
    try:
        compiler.compile(node)
        return []
    except ExpressionError as exc:
        found = [exc]
    for part in _checkable_parts(node):
        found += [inner for inner in _errors_in(part, compiler)
                  if not any(e.pos == inner.pos and e.end == inner.end
                             for e in found)]
    return found


def expression_errors(source: str, index: ModelIndex, *,  # noqa: C901
                      capacity_analysis: bool | None = None,
                      limit: int = 20,
                      value: bool = False) -> list[ExpressionError]:
    """Every error the editor can mark, not only the first.

    A syntax error stops the parse, so it is reported alone. When the
    text parses, every part of it is checked on its own, so two misspelt
    names are both reported, in two conditions or in the same one.
    Empty when the expression compiles."""
    text = str(source or "").strip()
    whole = compile_value_expression if value else compile_expression
    try:
        whole(text, index, capacity_analysis=capacity_analysis)
        return []
    except ExpressionError as first:
        first_error = first
    except RecursionError:
        return [ExpressionError("expression is nested too deeply", 0,
                                len(text))]
    try:
        ast = _Parser(tokenize(text)).parse()
    except (ExpressionError, RecursionError):
        return [first_error]
    leaves: list[Node] = []

    def split(node: Node) -> None:
        if isinstance(node, Binary) and node.op in ("and", "or") \
                and node.left is not None and node.right is not None:
            split(node.left)
            split(node.right)
        elif isinstance(node, Unary) and node.op == "not" \
                and node.operand is not None:
            split(node.operand)
        else:
            leaves.append(node)

    split(ast)
    found: list[ExpressionError] = []
    for leaf in leaves:
        try:
            errors = _errors_in(leaf, _Compiler(index, capacity_analysis))
        except RecursionError:
            continue
        for exc in errors:
            if not any(e.pos == exc.pos and e.end == exc.end for e in found):
                found.append(exc)
        if len(found) >= limit:
            break
    if not found:
        return [first_error]
    if not any(e.pos == first_error.pos for e in found):
        found.insert(0, first_error)
    found.sort(key=lambda e: e.pos)
    return found


# ---- AST serialisation / rendering ---------------------------------------

def ast_to_dict(node: Node) -> dict:  # noqa: C901, PLR0912
    if isinstance(node, Literal):
        out: dict[str, Any] = {"node": "literal", "value": node.value,
                               "lit_type": node.lit_type}
        if node.state_kind is not None:
            out["state_kind"] = node.state_kind.value
        if node.state_family:
            out["state_family"] = node.state_family
        return out
    if isinstance(node, Name):
        return {"node": "name", "name": node.name}
    if isinstance(node, Attr):
        assert node.obj is not None
        return {"node": "attr", "obj": ast_to_dict(node.obj),
                "name": node.name}
    if isinstance(node, Call):
        out = {"node": "call", "name": node.name,
               "args": [ast_to_dict(a) for a in node.args]}
        if node.ref_key:
            out["ref_key"] = node.ref_key
        if node.state_kind is not None:
            out["state_kind"] = node.state_kind.value
            out["state_token"] = node.state_token
        return out
    if isinstance(node, Unary):
        assert node.operand is not None
        return {"node": "unary", "op": node.op,
                "operand": ast_to_dict(node.operand)}
    if isinstance(node, Binary):
        assert node.left is not None and node.right is not None
        out = {"node": "binary", "op": node.op,
               "left": ast_to_dict(node.left),
               "right": ast_to_dict(node.right)}
        if node.compare_kind:
            out["compare_kind"] = node.compare_kind
        if node.state_kind is not None:
            out["state_kind"] = node.state_kind.value
        if node.enum_family:
            out["enum_family"] = node.enum_family
        return out
    if isinstance(node, ListExpr):
        return {"node": "list",
                "items": [ast_to_dict(a) for a in node.items]}
    raise ValueError(f"unknown AST node {type(node).__name__}")


def ast_from_dict(  # noqa: C901, PLR0912, PLR0915
        raw: Any, refs: dict[str, ElementRef],
        depth: int = 0) -> Node:
    if depth > MAX_AST_DEPTH:
        raise ValueError("stored expression tree is too deep")
    if not isinstance(raw, dict):
        raise ValueError("invalid stored expression tree")
    kind = raw.get("node")
    if kind == "literal":
        lit_kind = str(raw.get("lit_type", "str"))
        value = raw.get("value")
        if lit_kind == "bool":
            if not isinstance(value, bool):
                raise ValueError("invalid boolean literal in stored tree")
            value = bool(value)
        elif lit_kind == "int":
            if isinstance(value, bool) or value is None:
                raise ValueError("invalid integer literal in stored tree")
            number = float(value)
            if not (number == number and abs(number) != float("inf")):
                raise ValueError("invalid integer literal in stored tree")
            value = int(number)
        elif lit_kind in ("float", "percent"):
            if isinstance(value, bool) or value is None:
                raise ValueError("invalid number literal in stored tree")
            number = float(value)
            if number != number or abs(number) == float("inf"):
                raise ValueError("invalid number literal in stored tree")
            value = number
        elif lit_kind == "str":
            if not isinstance(value, str):
                value = str(value or "")
        else:
            raise ValueError("unknown literal type in stored tree")
        sk = raw.get("state_kind")
        try:
            skind = ElementKind(sk) if sk else None
        except ValueError:
            raise ValueError("unknown state kind in stored tree") from None
        return Literal(value=value, lit_type=lit_kind,
                       state_kind=skind,
                       state_family=str(raw.get("state_family") or ""))
    if kind == "name":
        return Name(name=str(raw.get("name") or ""))
    if kind == "attr":
        return Attr(obj=ast_from_dict(raw.get("obj"), refs, depth + 1),
                    name=str(raw.get("name") or ""))
    if kind == "call":
        args_raw = raw.get("args")
        if not isinstance(args_raw, list):
            raise ValueError("invalid call arguments in stored tree")
        call = Call(name=str(raw.get("name") or ""),
                    args=[ast_from_dict(a, refs, depth + 1)
                          for a in args_raw])
        key = str(raw.get("ref_key") or "")
        if key:
            call.ref_key = key
            call.ref = refs.get(key)
        sk = raw.get("state_kind")
        if sk:
            try:
                call.state_kind = ElementKind(sk)
            except ValueError:
                raise ValueError("unknown state kind in stored tree") from None
            call.state_token = str(raw.get("state_token") or "")
        return call
    if kind == "unary":
        return Unary(op=str(raw.get("op") or ""),
                     operand=ast_from_dict(raw.get("operand"), refs,
                                           depth + 1))
    if kind == "binary":
        b = Binary(op=str(raw.get("op") or ""),
                   left=ast_from_dict(raw.get("left"), refs, depth + 1),
                   right=ast_from_dict(raw.get("right"), refs, depth + 1),
                   compare_kind=str(raw.get("compare_kind") or ""),
                   enum_family=str(raw.get("enum_family") or ""))
        sk = raw.get("state_kind")
        if sk:
            try:
                b.state_kind = ElementKind(sk)
            except ValueError:
                raise ValueError("unknown state kind in stored tree") from None
        return b
    if kind == "list":
        items_raw = raw.get("items")
        if not isinstance(items_raw, list):
            raise ValueError("invalid list items in stored tree")
        return ListExpr(items=[ast_from_dict(a, refs, depth + 1)
                               for a in items_raw])
    raise ValueError(f"unknown stored expression node {kind!r}")


def serialise_expression(compiled: CompiledExpression) -> tuple[dict, list[dict]]:
    """Return ``(ast_dict, refs_list)`` for the ``.rbds`` debug section."""
    refs = [{"key": key, **ref_to_dict(ref)}
            for key, ref in compiled.refs.items()]
    return ast_to_dict(compiled.ast), refs


def load_stored_expression(  # noqa: C901, PLR0912
        raw_ast: Any, raw_refs: Any, index: ModelIndex, *,
        capacity_analysis: bool | None = None,
        require_bool: bool = True,
        strict_identity: bool = False,
        source_hint: str = ""
        ) -> tuple[CompiledExpression | None, str]:
    """Resolve stored refs, render readable source and compile it again.

    Returns ``(compiled, issue)``.  A missing/changed ref leaves the spec
    invalid rather than silently rebinding it.  *source_hint* is the text
    the user saved: when it still compiles to the stored tree it is kept,
    so a reload shows ``"Bad"`` and short names as written; otherwise
    (after a rename) the tree is rendered from the live model.
    """
    live: dict[str, ElementRef] = {}
    if not isinstance(raw_refs, list):
        return None, "stored references are malformed"
    for item in raw_refs:
        if not isinstance(item, dict):
            return None, "stored reference entry is malformed"
        key = str(item.get("key") or "")
        saved = ref_from_dict(item)
        if not key or saved is None:
            return None, "stored reference entry is malformed"
        ref, issue = index.resolve_saved_ref(
            saved, strict_identity=strict_identity)
        if issue:
            return None, issue
        live[key] = ref

    def ref_keys(node: Any) -> list[str]:
        found: list[str] = []
        stack = [node]
        visited = 0
        while stack:
            item = stack.pop()
            visited += 1
            if visited > MAX_NODES:
                raise ValueError("stored expression tree is too large")
            if isinstance(item, dict):
                key = item.get("ref_key")
                if isinstance(key, str) and key:
                    found.append(key)
                stack.extend(v for v in item.values()
                             if isinstance(v, (dict, list)))
            elif isinstance(item, list):
                stack.extend(v for v in item
                             if isinstance(v, (dict, list)))
        return found

    try:
        keys = ref_keys(raw_ast)
    except ValueError as exc:
        return None, str(exc)
    if any(k not in live for k in keys):
        return None, "stored reference is missing or corrupt"
    compiler_fn = (compile_expression if require_bool
                   else compile_value_expression)
    if source_hint.strip():
        hinted = _compile_hint(source_hint, raw_ast, live, keys, index,
                               compiler_fn, capacity_analysis)
        if hinted is not None:
            return hinted, ""
    try:
        ast = ast_from_dict(raw_ast, live)
        source = render_ast(ast, index)
        compiled = compiler_fn(source, index,
                               capacity_analysis=capacity_analysis)
        # The rendered call may resolve differently (for example a mixed
        # fingerprint parallel link group); verify identity against the
        # saved structural refs and invalidate instead of retargeting.
        for key in keys:
            saved_ref = live[key]
            got = compiled.refs.get(key)
            if got is None:
                return None, "stored reference did not resolve"
            if saved_ref.kind is ElementKind.LINK:
                s_info = index.link_info(saved_ref)
                g_info = index.link_info(got)
                if s_info is None or g_info is None or \
                        (s_info.from_key, s_info.to_key) != (
                            g_info.from_key, g_info.to_key) or \
                        s_info.fingerprint != g_info.fingerprint:
                    return None, "parallel link changed or is gone"
            elif got.key != saved_ref.key:
                return None, "stored reference changed"
        return compiled, ""
    except (ExpressionError, ValueError, TypeError, OverflowError,
            RecursionError) as exc:
        return None, str(exc) if not isinstance(exc, RecursionError) else \
            "stored expression tree is too deep"


def _compile_hint(text: str, raw_ast: Any, live: dict, keys: list[str],
                  index: ModelIndex, compiler_fn: Any,
                  capacity_analysis: bool | None
                  ) -> CompiledExpression | None:
    """The saved text, if it still means exactly the stored tree."""
    try:
        compiled = compiler_fn(text, index,
                               capacity_analysis=capacity_analysis)
        ast, _refs = serialise_expression(compiled)
    except (ExpressionError, ValueError, TypeError, OverflowError,
            RecursionError):
        return None
    if ast != raw_ast:
        return None
    for key in keys:
        got = compiled.refs.get(key)
        if got is None or got.key != live[key].key:
            return None
    return compiled


def state_literal(token: str) -> str:
    """A state as generated expressions write it: bare (``Repairing``),
    which the language accepts wherever a state is expected, and quoted
    only when it is not a plain word or would read as another name."""
    text = str(token)
    reserved = ({n.casefold() for n in CONTEXTS}
                | {n.casefold() for n in FUNCTIONS}
                | _KEYWORDS | {"true", "false"})
    if text.isidentifier() and text.casefold() not in reserved:
        return text
    return quote_string(text)


def _format_literal(node: Literal) -> str:
    if node.lit_type == "percent":
        v = float(node.value)
        return (repr(int(v)) if v.is_integer() and abs(v) < 1e15
                else repr(v)) + "%"
    if node.lit_type == "str" and (node.state_kind is not None
                                   or node.state_family):
        return state_literal(str(node.value))
    if node.lit_type == "bool":
        return "True" if node.value else "False"
    if node.lit_type in ("int", "float"):
        if node.lit_type == "float":
            v = float(node.value)
            return repr(int(v)) if v.is_integer() and abs(v) < 1e15 \
                else repr(v)
        return str(int(node.value))
    return quote_string(str(node.value))


def _format_ref_arg(ref: ElementRef, index: ModelIndex | None) -> str:
    if index is not None and ref.kind in ELEMENT_KINDS \
            and ref.kind is not ElementKind.LINK:
        if ref.label() in index.duplicate_labels:
            return str(int(ref.id))
    text = ref.label() if ref.kind is not ElementKind.LINK else ref.name
    return quote_string(text)


def _render_ref_expr(ref: ElementRef, index: ModelIndex | None) -> str:
    """Readable constructor expression for one resolved reference."""
    kind = ref.kind
    if kind is ElementKind.LINK:
        if index is not None and ref.from_ref is not None \
                and ref.to_ref is not None:
            info = index.link_info(ref)
            ordinal = info.call_ordinal if info is not None else 0
            return (f"link({_render_ref_expr(ref.from_ref, index)}, "
                    f"{_render_ref_expr(ref.to_ref, index)}, {ordinal})")
        return f"link({ref.label()})"
    if kind in (ElementKind.RESOURCE, ElementKind.SPARE_POOL):
        return f"{kind.value}({quote_string(ref.name)})"
    if kind is ElementKind.PHASE:
        return f"phase.index == {int(ref.id)}"
    if kind is ElementKind.NODE and index is not None and \
            index.node_types.get(int(ref.id)) in (4, 5):
        hid = index.element_hier.get(ref.key, 0)
        h_ref = index.hierarchy_ref(hid)
        if h_ref is not None:
            hinfo = index.hiers.get(hid) or {}
            suffix = ".in" if int(ref.id) == int(hinfo.get("in_id", 0)) \
                else ".out"
            return _render_ref_expr(h_ref, index) + suffix
    return f"{kind.value}({_format_ref_arg(ref, index)})"


_INDENT = "    "


def format_source(source: str, width: int = 60) -> str:
    """Lay an expression out to read (the editor's Format).

    A chain of ``and`` / ``or`` puts one condition on each line, with the
    operator first; a nested group goes in brackets, a level further in;
    a call or list too long for *width* puts one argument on each line.
    Anything that fits stays on one line. Only parses (no model needed),
    so it also tidies an expression that names a missing element; a
    syntax error raises ExpressionError."""
    ast = _Parser(tokenize(str(source or ""))).parse()
    return _format_node(ast, 0, 0, width, False)


def _format_node(node: Node, level: int, parent_prec: int, width: int,
                 right: bool) -> str:
    flat = render_ast(node, None, parent_prec, right)
    if len(_INDENT) * level + len(flat) <= width:
        return flat
    pad = _INDENT * level
    inner = _INDENT * (level + 1)
    if isinstance(node, Binary) and node.op in ("and", "or"):
        prec = _PREC[node.op]
        operands: list[Node] = []

        def flatten(n: Node) -> None:
            if isinstance(n, Binary) and n.op == node.op \
                    and n.left is not None and n.right is not None:
                flatten(n.left)
                flatten(n.right)
            else:
                operands.append(n)

        flatten(node)
        # An and-chain inside an or-chain gets brackets too (it needs none
        # to mean the same, but laid out at one indent "A / or B / and C"
        # reads as (A or B) and C).
        grouped = prec < parent_prec or (
            parent_prec in (_PREC["and"], _PREC["or"])
            and prec != parent_prec)
        body_level = level + 1 if grouped else level
        lines = []
        for i, operand in enumerate(operands):
            text = _format_node(operand, body_level, prec, width, i > 0)
            if isinstance(operand, Binary) and operand.op in ("and", "or") \
                    and operand.op != node.op and not text.startswith("("):
                text = f"({text})"
            lines.append(text if i == 0 else f"{node.op} {text}")
        body = ("\n" + _INDENT * body_level).join(lines)
        return f"(\n{inner}{body}\n{pad})" if grouped else body
    if isinstance(node, Unary) and node.op == "not" \
            and node.operand is not None:
        return "not " + _format_node(node.operand, level, _PREC["not"],
                                     width, False)
    if isinstance(node, (Call, ListExpr)):
        items = node.args if isinstance(node, Call) else node.items
        if not items:
            return flat
        opening, closing = ((f"{node.name}(", ")") if isinstance(node, Call)
                            else ("[", "]"))
        args = [_format_node(a, level + 1, 0, width, False) for a in items]
        return (opening + "\n" + ",\n".join(inner + a for a in args)
                + "\n" + pad + closing)
    return flat


_PREC = {"or": 1, "and": 2, "not": 3, "==": 4, "!=": 4, "<": 4, "<=": 4,
         ">": 4, ">=": 4, "+": 5, "-": 5, "*": 6, "/": 6}


def render_ast(  # noqa: C901, PLR0912
        node: Node, index: ModelIndex | None = None,
        parent_prec: int = 0, right_child: bool = False) -> str:
    """Render readable expression source from an AST."""
    if isinstance(node, Literal):
        return _format_literal(node)
    if isinstance(node, Name):
        return node.name
    if isinstance(node, Attr):
        assert node.obj is not None
        return f"{render_ast(node.obj, index)}.{node.name}"
    if isinstance(node, Call):
        if node.name == "link":
            if index is not None and node.ref is not None:
                return _render_ref_expr(node.ref, index)
            args = ", ".join(render_ast(a, index) for a in node.args)
            return f"link({args})"
        if node.ref is not None and node.name in (
                "block", "node", "event", "hier", "resource", "spare_pool"):
            return _render_ref_expr(node.ref, index)
        args = ", ".join(render_ast(a, index) for a in node.args)
        return f"{node.name}({args})"
    if isinstance(node, ListExpr):
        return "[" + ", ".join(render_ast(a, index) for a in node.items) + "]"
    if isinstance(node, Unary):
        assert node.operand is not None
        operand = render_ast(node.operand, index,
                             _PREC["not"] if node.op == "not" else 7)
        if node.op == "not":
            return f"not {operand}"
        return f"{node.op}{operand}"
    if isinstance(node, Binary):
        assert node.left is not None and node.right is not None
        prec = _PREC.get(node.op, 4)
        left = render_ast(node.left, index, prec, False)
        right = render_ast(node.right, index, prec, True)
        text = f"{left} {node.op} {right}"
        need = prec < parent_prec or (
            prec == parent_prec and right_child
            and (node.op in ("-", "/") or parent_prec > 4
                 or (parent_prec == 2 and node.op == "or")))
        if prec == parent_prec and right_child and node.op in ("and", "or") \
                and parent_prec in (1, 2):
            need = True
        if prec == parent_prec and right_child and parent_prec == 4:
            need = True
        return f"({text})" if need else text
    raise ValueError(f"unknown AST node {type(node).__name__}")


# ---- evaluator ------------------------------------------------------------

_REF_FUNCS = frozenset({"block", "node", "event", "hier", "link",
                        "resource", "spare_pool"})


def _as_bool(value: Any) -> bool:
    return bool(value)


def _is_capacity_value(node: Node | None) -> bool:
    """capacity.flow / .capacity / .lost (a percentage's partner)."""
    return isinstance(node, Attr) and isinstance(node.obj, Name) \
        and node.obj.name == "capacity"


def _eval(node: Node, ctx: Any) -> Any:  # noqa: C901, PLR0912, PLR0915
    if isinstance(node, Literal):
        if node.lit_type == "percent":
            # A share of the flow the model generates (the base that
            # capacity.lost is measured against).
            return float(node.value) / 100.0 * float(
                getattr(ctx, "capacity_generated", 0.0) or 0.0)
        return node.value
    if isinstance(node, Name):
        if node.name == "time":
            return float(getattr(ctx, "time", 0.0))
        if node.name == "run":
            return int(getattr(ctx, "run", 1))
        if node.name == "runs":
            return int(getattr(ctx, "runs", 1))
        if node.name == "event_count":
            return int(getattr(ctx, "event_count", 0))
        raise ExpressionError(f"unknown name {node.name!r}",
                              node.pos, node.end)
    if isinstance(node, ListExpr):
        return [_eval(item, ctx) for item in node.items]
    if isinstance(node, Attr):
        source = node.attr_source
        if source == "child_ref":
            return node.child_ref
        if source in ("system_color", "system_mission", "system_failed",
                      "phase_index", "phase_name", "phase_mission",
                      "capacity_flow", "capacity_capacity", "capacity_lost"):
            return getattr(ctx, source)
        if node.obj is None:
            raise ExpressionError("missing attribute target",
                                  node.pos, node.end)
        obj = _eval(node.obj, ctx)
        if not isinstance(obj, ElementRef):
            raise ExpressionError("attribute target is not an element",
                                  node.pos, node.end)
        if source == "ref_state":
            return ctx.element_state(obj)
        if source == "ref_active":
            return ctx.element_active(obj)
        if source == "ref_name":
            return ctx.element_name(obj)
        if source == "ref_path":
            return ctx.element_path(obj)
        if source == "hier_failed":
            return ctx.hier_failed(obj)
        if source == "node_flow":
            return ctx.node_flow(obj)
        if source == "resource_value":
            return ctx.resource_value(obj, node.attr_name)
        if source == "spare_value":
            return ctx.spare_value(obj, node.attr_name)
        raise ExpressionError(f"unknown attribute .{node.name}",
                              node.pos, node.end)
    if isinstance(node, Call):
        if node.name in _REF_FUNCS:
            if node.ref is None:
                raise ExpressionError(f"{node.name}() did not resolve",
                                      node.pos, node.end)
            return node.ref
        if node.name == "changed":
            ref = _eval(node.args[0], ctx)
            return bool(ctx.changed(ref))
        # A state list is one token "A|B" (state_matches reads it as any
        # of them): entering or leaving the set, not moving inside it.
        if node.name == "left":
            ref = _eval(node.args[0], ctx)
            return bool(ctx.left(ref, node.state_kind, node.state_token))
        if node.name == "entered":
            ref = _eval(node.args[0], ctx)
            return bool(ctx.entered(ref, node.state_kind, node.state_token))
        if node.name == "changed_any":
            items = _eval(node.args[0], ctx)
            return any(bool(ctx.changed(r)) for r in items)
        if node.name in ("entered_any", "any_in", "all_in"):
            items = _eval(node.args[0], ctx)
            kind = node.state_kind
            tokens = state_tokens(node.state_token)
            if node.name == "entered_any":
                return any(bool(ctx.entered(r, kind, node.state_token))
                           for r in items)
            assert kind is not None

            def in_any(r) -> bool:
                state = ctx.element_state(r)
                return any(state_matches(kind, state, t) for t in tokens)
            if node.name == "any_in":
                return any(in_any(r) for r in items)
            return all(in_any(r) for r in items)
        raise ExpressionError(f"unknown function {node.name!r}",
                              node.pos, node.end)
    if isinstance(node, Unary):
        assert node.operand is not None
        val = _eval(node.operand, ctx)
        if node.op == "not":
            return not _as_bool(val)
        if node.op == "-":
            return -float(val)
        return +float(val)
    if isinstance(node, Binary):
        assert node.left is not None and node.right is not None
        op = node.op
        if op == "and":
            return _as_bool(_eval(node.left, ctx)) and _as_bool(
                _eval(node.right, ctx))
        if op == "or":
            return _as_bool(_eval(node.left, ctx)) or _as_bool(
                _eval(node.right, ctx))
        left = _eval(node.left, ctx)
        right = _eval(node.right, ctx)
        if op in ("+", "-", "*", "/"):
            a, b = float(left), float(right)
            if op == "+":
                return a + b
            if op == "-":
                return a - b
            if op == "*":
                return a * b
            if b == 0:
                raise ExpressionError("division by zero", node.pos, node.end)
            return a / b
        return _compare(node, left, right)
    raise ExpressionError("unsupported expression", node.pos, node.end)


def _compare(node: Binary, left: Any, right: Any) -> bool:  # noqa: C901
    op = node.op
    if node.compare_kind == "state":
        kind = node.state_kind
        assert kind is not None
        if isinstance(left, StateValue) or isinstance(right, StateValue):
            if isinstance(left, StateValue) and isinstance(right, StateValue):
                eq = str(left) == str(right)
                if eq and kind is ElementKind.BLOCK:
                    eq = (str(left) != "Done"
                          or bool(left.failed) == bool(right.failed))
            elif isinstance(left, StateValue):
                eq = state_matches(kind, left, str(right))
            else:
                eq = state_matches(kind, right, str(left))
        else:
            eq = str(left) == str(right)
        return eq if op == "==" else not eq
    if op == "==":
        return left == right
    if op == "!=":
        return left != right
    a, b = float(left), float(right)
    if op == "<":
        return a < b
    if op == "<=":
        return a <= b
    if op == ">":
        return a > b
    return a >= b


def evaluate_expression(compiled: CompiledExpression, ctx: Any) -> bool:
    """Evaluate a compiled condition against a DebugContext-like object."""
    value = _eval(compiled.ast, ctx)
    if not isinstance(value, bool):
        raise ExpressionError("the condition did not produce true or false",
                              compiled.ast.pos, compiled.ast.end)
    return value


# ---- clickable tokens for the editor -------------------------------------

@dataclass(frozen=True)
class EditableToken:
    kind: str          # ref | property | state
    start: int
    end: int
    text: str = ""
    ref_key: str = ""
    attr_root: str = ""    # element ref kind or context name
    attr_path: str = ""    # e.g. "out.status"
    state_family: str = ""  # element kind value / active / colour / mission
    #: For a state in a slot that takes a list (entered(ref, [A, B]) and
    #: the like): the whole argument's span, so a picker can choose
    #: several states and replace it. -1 when one state only.
    slot_start: int = -1
    slot_end: int = -1


def editable_tokens(compiled: CompiledExpression) -> list[EditableToken]:  # noqa: C901, PLR0912, PLR0915
    """Spans a token-aware editor can turn into clickable pickers."""
    tokens: list[EditableToken] = []
    source = compiled.source

    def property_chain(node: Attr) -> tuple[Node, list[str]]:
        parts: list[str] = []
        at: Node = node
        while isinstance(at, Attr) and at.obj is not None:
            parts.append(at.name)
            if isinstance(at.obj, Attr):
                at = at.obj
            else:
                parts.reverse()
                return at.obj, parts
        return node, list(reversed(parts))

    #: id(state Literal) -> the span of the list-taking argument it is in.
    slots: dict[int, tuple[int, int]] = {}

    def walk(node: Node, parent: Node | None = None) -> None:  # noqa: C901, PLR0912
        if isinstance(node, Call):
            if node.name in STATE_LIST_FUNCS and len(node.args) > 1:
                arg = node.args[1]
                span = (arg.pos, arg.end)
                for item in (arg.items if isinstance(arg, ListExpr)
                             else [arg]):
                    slots[id(item)] = span
            for arg in node.args:
                walk(arg, node)
            if node.ref is not None:
                is_link = node.name == "link"
                tokens.append(EditableToken(
                    kind="link" if is_link else "ref",
                    start=node.pos, end=node.end,
                    text=source[node.pos:node.end],
                    ref_key=node.ref_key))
            return
        if isinstance(node, Attr):
            if isinstance(parent, Attr) and parent.obj is node:
                # Outer chain emitted by the outermost Attr only.
                if node.obj is not None:
                    walk(node.obj, node)
                return
            root, parts = property_chain(node)
            if isinstance(root, Attr):
                walk(root, node)
                return
            walk(root, node)
            if isinstance(root, Call) and root.ref is not None:
                root_desc = root.ref.kind.value
            elif isinstance(root, Name) and root.name in (
                    "system", "phase", "capacity"):
                root_desc = root.name
            else:
                root_desc = ""
            if root_desc:
                # Full suffix starts at the first dot after the root.
                first_dot = source.find(".", root.end, node.end)
                start = first_dot if first_dot >= 0 else node.pos
                tokens.append(EditableToken(
                    kind="property", start=start, end=node.end,
                    text=source[start:node.end],
                    attr_root=root_desc, attr_path=".".join(parts)))
            return
        if isinstance(node, Literal) and node.lit_type == "str" and (
                node.state_kind is not None or node.state_family):
            family = (node.state_kind.value if node.state_kind is not None
                      else node.state_family)
            slot = slots.get(id(node), (-1, -1))
            tokens.append(EditableToken(
                kind="state", start=node.pos, end=node.end,
                text=source[node.pos:node.end], state_family=family,
                slot_start=slot[0], slot_end=slot[1]))
            return
        if isinstance(node, Binary):
            if node.left is not None:
                walk(node.left, node)
            if node.right is not None:
                walk(node.right, node)
            return
        if isinstance(node, Unary) and node.operand is not None:
            walk(node.operand, node)
            return
        if isinstance(node, ListExpr):
            for item in node.items:
                walk(item, node)

    walk(compiled.ast)
    tokens.sort(key=lambda t: (t.start, -(t.end - t.start)))
    return tokens


def compile_value_expression(source: str, index: ModelIndex, *,
                             capacity_analysis: bool | None = None
                             ) -> CompiledExpression:
    """Like compile_expression but allows any root type (log placeholders)."""
    text = str(source or "").strip()
    if not text:
        raise ExpressionError("enter a value", 0, len(str(source or "")))
    try:
        ast = _Parser(tokenize(text)).parse()
        compiler = _Compiler(index, capacity_analysis)
        root = compiler.compile(ast)
    except RecursionError:
        raise ExpressionError("expression is nested too deeply", 0,
                              len(text)) from None
    return CompiledExpression(source=text, ast=ast, refs=compiler.refs,
                              root_type=root)


def evaluate_value(compiled: CompiledExpression, ctx: Any) -> Any:
    """Evaluate a non-boolean value expression (log placeholder)."""
    return _eval(compiled.ast, ctx)


def display_value(value: Any) -> str:
    """Printable form used in log messages and the Watch panel."""
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)
