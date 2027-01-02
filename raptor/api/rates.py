"""Rate definitions and expression resolution.

Provides list_rates, add_rate, update_rate, delete_rate, and
resolve_value, which wraps ``raptor.core.expr_eval.resolve`` (which
has no Qt imports).

``RbdFile.rates`` entries use the documented schema (see
``raptor/core/fileio/rbd.py`` and ``docs/RBDS_FORMAT.md``)::

    {"name": str, "expr": str, "value": float, "description": str}

``expr_eval._rate_value`` reads ``r["value"]`` as a float, so ``value``
must always be the resolved number — the expression text lives in
``expr``.  A rate's own expression may reference another rate
(``"@Base * 1.4"``), resolved against the other rates' already-computed
values, so chains work.

Every numeric field accepted by build_from_spec, add_block, and
update_element may be a number OR an expression string; when it is a
string, resolve_value is called to get the float, which is stored in the
model, and a formula entry is recorded in ``RbdFile.formulas``.
"""
from __future__ import annotations

import re
from typing import Any

from raptor.api.workspace import Workspace
# build.py imports rates lazily (inside functions), so this top-level
# import is safe and keeps one shared BuildError class.
from raptor.api.build import BuildError
from raptor.core.expr_eval import RATE_NAME_RE
from raptor.core.fileio.rbds import formula_column
from raptor.core.rate_links import KIND_SECTION


# ---------------------------------------------------------------------------
# Rate operations
# ---------------------------------------------------------------------------

def find_rate(rates: list[dict], name: str) -> int | None:
    """Index of the rate called *name*, matched case-INSENSITIVELY.

    One owner for rate identity. The GUI used to do its own
    duplicate-name check with a case-SENSITIVE set membership test, so
    the dialog would happily create `Highway` beside `highway`; this
    function then refused `highway` ("already exists") and
    `delete_rate("highway")` removed whichever of the two came first in
    the list -- possibly the other one. ``rate_name_conflict`` is the
    same rule shaped for the dialog's needs.
    """
    target = name.strip().lower()
    for i, rate in enumerate(rates):
        if rate.get("name", "").strip().lower() == target:
            return i
    return None


def rate_name_conflict(rates: list[dict], name: str, *,
                       exclude: dict | None = None) -> str | None:
    """The existing rate whose name collides with *name*, else ``None``.

    *exclude* skips a single entry -- the row being renamed, which of
    course collides with itself. Returns the existing rate's name as
    stored (not lower-cased), so a caller can show the user what it
    actually collided with.
    """
    target = name.strip().lower()
    for rate in rates:
        if exclude is not None and rate is exclude:
            continue
        if rate.get("name", "").strip().lower() == target:
            return str(rate.get("name", ""))
    return None


def rate_name_problem(name: Any) -> str | None:
    """Why *name* cannot name a rate, else ``None``.

    A rate is referenced as ``@Name`` and the resolver's token rule is
    ``@(\\w+)``, so a space, hyphen or other punctuation would split the
    reference into several tokens: such a rate could never be linked, and
    a rename that wrote it into an expression would break the link that
    was there (#457). Surrounding whitespace is trimmed, as everywhere
    else in the rates library.
    """
    text = str(name or "").strip()
    if not text:
        return "expression name must be non-empty"
    from raptor.api.limits import MAX_RATE_NAME
    if len(text) > MAX_RATE_NAME:
        return (f"expression name is too long; the limit is {MAX_RATE_NAME} "
                "characters")
    if RATE_NAME_RE.fullmatch(text) is None:
        return (f"expression name {text!r} is not valid: use only letters, digits "
                "and underscores (an expression is referenced as '@Name')")
    return None


def prune_formulas(rates: list[dict], formulas: dict | None) -> dict:
    """*formulas* without entries pointing at a rate that no longer exists.

    A formula entry is the PROVENANCE of a stored float --
    ``{"rate": name, "value": float}`` -- so removing a rate must take
    its provenance with it, or a stale ``@Name`` reference resurfaces the
    next time that parameter is edited. That is exactly why
    ``delete_rate`` has always purged.

    Expressed as a function of the SURVIVING rates rather than of one
    removed name, so it is idempotent and a new delete site cannot forget
    it. Matching is case-insensitive, like :func:`find_rate`, because an
    entry records the name as the user typed it: ``@highway`` and
    ``@Highway`` are the same rate, and the old purge -- an exact
    ``==`` against the removed name -- missed the mismatched-case half of
    those.

    Entries of the ``{"expr": text}`` kind are untouched: they carry no
    rate reference to dangle.
    """
    if not formulas:
        return {}
    live = {str(r.get("name", "")).strip().lower() for r in (rates or [])}
    return {
        key: val for key, val in formulas.items()
        if not (isinstance(val, dict)
                and val.get("rate") is not None
                and str(val["rate"]).strip().lower() not in live)
    }


def make_rate_entry(
    name: str,
    expr: str,
    description: str = "",
    existing: list[dict] | None = None,
    *,
    validate_name: bool = True,
) -> dict[str, Any]:
    """Build a documented ``RbdFile.rates`` entry, resolving *expr* to a
    float against *existing* (the other rates).

    ``validate_name=False`` is for `update_rate`: an old file may already
    contain a rate whose name could not be created today (legacy names
    load and remain editable), and updating its value must not force a
    rename.
    """
    if validate_name:
        problem = rate_name_problem(name)
        if problem is not None:
            raise BuildError(problem)
    else:
        if name is None or not str(name).strip():
            raise BuildError("expression name must be non-empty")
        from raptor.api.limits import MAX_RATE_NAME
        if len(str(name).strip()) > MAX_RATE_NAME:
            raise BuildError(
                f"expression name is too long; the limit is {MAX_RATE_NAME} "
                "characters")
    from raptor.api.limits import MAX_RATE_DESCRIPTION
    if expr is None:
        raise BuildError(f"expression {name!r} needs a formula or a number")
    if len(str(description or "")) > MAX_RATE_DESCRIPTION:
        raise BuildError(
            f"expression description is too long; the limit is "
            f"{MAX_RATE_DESCRIPTION} characters")
    value = resolve_value(expr, existing)
    return {
        "name": str(name).strip(),
        "expr": str(expr),
        "value": float(value),
        "description": str(description or ""),
    }


def list_rates(workspace: Workspace, model_id: str) -> str:
    """Return JSON string of all rate definitions."""
    import json
    handle = workspace.get(model_id)
    rates = handle.rbd.rates or []
    return json.dumps(rates, indent=2)


def add_rate(
    workspace: Workspace,
    model_id: str,
    name: str,
    value: str,
    *,
    comment: str = "",
    description: str | None = None,
) -> dict:
    """Add a rate definition.  *value* is an expression string like
    ``0.00015 * 20000 / 8760  # basis`` (stored as the entry's ``expr``).
    *comment*/*description* become the entry's human-readable
    ``description``."""
    handle = workspace.get(model_id)
    rbd = handle.rbd
    if rbd.rates is None:
        rbd.rates = []
    from raptor.api.limits import MAX_RATES
    if len(rbd.rates) >= MAX_RATES:
        raise BuildError(f"expression limit reached ({MAX_RATES})")

    if find_rate(rbd.rates, name) is not None:
        raise BuildError(f"Expression {name!r} already exists")

    desc = description if description is not None else comment
    entry = make_rate_entry(name, value, desc, rbd.rates)
    rbd.rates.append(entry)
    workspace.save(model_id)
    return entry


def update_rate(
    workspace: Workspace,
    model_id: str,
    name: str,
    value: str,
    *,
    comment: str | None = None,
    description: str | None = None,
) -> dict:
    """Update an existing rate definition."""
    handle = workspace.get(model_id)
    rbd = handle.rbd
    if not rbd.rates:
        raise BuildError(f"No expressions defined; cannot update {name!r}")

    idx = find_rate(rbd.rates, name)
    if idx is None:
        raise BuildError(f"Expression {name!r} not found")

    others = [r for j, r in enumerate(rbd.rates) if j != idx]
    old = rbd.rates[idx]
    if description is not None:
        desc = description
    elif comment is not None:
        desc = comment
    else:
        desc = old.get("description", "")
    entry = make_rate_entry(old["name"], value, desc, others,
                            validate_name=False)
    rbd.rates[idx] = entry
    # The fields linked to it (and rates defined from it) take the new value.
    before = _linked_law_values(rbd)
    propagate_rates(rbd)
    problem = _linked_law_problem(rbd, before)
    if problem is not None:
        rbd.rates[idx] = old
        propagate_rates(rbd)
        raise BuildError(f"expression {old['name']!r} cannot be {entry['value']:g}: {problem}")
    workspace.save(model_id)
    return rbd.rates[idx]


def _linked_law_values(rbd: Any) -> dict[str, Any]:
    """`{formula key: stored number}` for every linked field."""
    from raptor.core.rate_links import link_cells
    return {key: row[column] for key, (row, column) in link_cells(rbd).items()}


def _linked_law_problem(rbd: Any, before: dict[str, Any]) -> str | None:
    """What is wrong with the first distribution parameter that a rate change
    has just made unusable (`before`: `_linked_law_values` from before it),
    or None. One parameter at a time: a rule that ties two together may hold
    again once another rate changes."""
    from raptor.core.distro_rules import has_negative, param_error
    from raptor.core.input_rules import BLOCK_LAWS
    from raptor.core.rate_links import link_cells
    laws = {column: (dist, i, use) for dist, columns, use in BLOCK_LAWS
            for i, column in enumerate(columns)}
    bad: list[str] = []
    for key, (row, column) in link_cells(rbd).items():
        if column not in laws or row[column] == before.get(key):
            continue
        dist, i, use = laws[column]
        try:
            code, value = int(float(row.get(dist) or 0)) or 19, float(row[column])
        except (TypeError, ValueError):
            continue                        # another rule reports the cell
        alone = [0.0] * i + [value]
        if has_negative(code, alone):
            why: str | None = "it must not be negative"
        else:
            why = (param_error(code, i, value, use)
                   if use in ("failure", "repair") else None)
        if why is not None:
            bad.append(f"{row.get('blockName') or row.get('ID')} {use}: {why}")
    if not bad:
        return None
    return bad[0] + (f" (and {len(bad) - 1} more)" if len(bad) > 1 else "")


def _mentions_rate(text: Any, name: str) -> bool:
    """True if *text* holds an ``@name`` token (case-insensitive, the
    comment after ``#`` ignored, like the resolver)."""
    if not isinstance(text, str):
        return False
    import re
    code = text.split("#", 1)[0]
    target = name.strip().lower()
    return any(m.group(1).lower() == target
               for m in re.finditer(rf"@({RATE_NAME_RE.pattern})", code))


def _formula_label(rbd: Any, key: str) -> str:
    """``"block:3:FailParam1"`` -> ``"Main_Switchboard (FailParam1)"``."""
    try:
        kind, elem, col = key.split(":", 2)
    except ValueError:
        return key
    if kind == "system":
        return f"System ({col})"
    section = KIND_SECTION.get(kind)
    sec = rbd.sections.get(section) if section else None
    name = ""
    if sec is not None:
        from raptor.api.build import _NAME_COLS
        row = next((r for r in sec.rows if str(r.get("ID")) == elem), None)
        if row is not None:
            for c in _NAME_COLS.get(section or "", ()):
                if row.get(c):
                    name = str(row[c])
                    break
    return f"{name or f'{kind.title()} {elem}'} ({col})"


def rate_users(rbd: Any, name: str,
               rates: list[dict] | None = None,
               formulas: dict | None = None) -> list[dict[str, str]]:
    """Every field and every other rate linked to the rate *name*.

    Each entry is ``{"kind": "field"|"rate", "key": ..., "label": ...}``:
    a formula record (``{"rate": name}`` or an ``{"expr": ...}`` naming
    ``@name``) or another rate whose expression names it. *rates* is the
    library to search for dependent rates (defaults to ``rbd.rates``; the
    dialog passes its unsaved buffer); *formulas* overrides the model's
    formula map for the same reason. Matching is case-insensitive, as
    :func:`find_rate` is, so it over-reports rather than misses.
    """
    target = name.strip().lower()
    users: list[dict[str, str]] = []
    source = (formulas if formulas is not None
              else (getattr(rbd, "formulas", None) or {}))
    for key, rec in source.items():
        if not isinstance(rec, dict):
            continue
        if (rec.get("rate") is not None
                and str(rec["rate"]).strip().lower() == target) \
                or _mentions_rate(rec.get("expr"), name):
            users.append({"kind": "field", "key": key,
                          "label": _formula_label(rbd, key)})
    library = rates if rates is not None else (
        getattr(rbd, "rates", None) or [])
    for r in library:
        rname = str(r.get("name", ""))
        if rname.strip().lower() != target and \
                _mentions_rate(r.get("expr"), name):
            users.append({"kind": "rate", "key": rname,
                          "label": f"expression {rname}"})
    return users


def describe_users(users: list[dict[str, str]], limit: int = 5) -> str:
    """``"A, B, C and 4 more"`` for a confirmation or an error."""
    labels = [u["label"] for u in users]
    head = ", ".join(labels[:limit])
    rest = len(labels) - limit
    return f"{head} and {rest} more" if rest > 0 else head


def _number_text(value: float) -> str:
    text = repr(float(value))
    return text[:-2] if text.endswith(".0") else text


def detach_rate_users(rbd: Any, name: str,
                      rates: list[dict] | None = None,
                      formulas: dict | None = None) -> tuple[dict, int]:
    """Turn every link to the rate *name* into its current value.

    Field links: the formula record is dropped, so the stored float (which
    is already the rate's current value) stays as a plain number. Other
    rates defined from it: their expression becomes their current value.
    *rates* is edited in place; returns ``(new formulas, links replaced)``.
    """
    library = rates if rates is not None else (
        getattr(rbd, "rates", None) or [])
    source = dict(formulas if formulas is not None
                  else (getattr(rbd, "formulas", None) or {}))
    count = 0
    for user in rate_users(rbd, name, library):
        if user["kind"] == "field":
            source.pop(user["key"], None)
        else:
            for r in library:
                if str(r.get("name", "")) == user["key"]:
                    r["expr"] = _number_text(r.get("value", 0.0))
        count += 1
    return source, count


def _rewrite_rate_text(text: Any, old_name: str,
                       new_name: str) -> tuple[Any, int]:
    """Replace ``@old_name`` tokens in *text*, leaving a trailing comment.

    Returns ``(new_text, replacements)``. The resolver ignores everything
    after ``#``, so a comment that mentions the old rate stays as written.
    """
    if not isinstance(text, str):
        return text, 0
    code, marker, comment = text.partition("#")
    target = old_name.strip().lower()
    count = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal count
        if match.group(1).strip().lower() == target:
            count += 1
            return f"@{new_name}"
        return match.group(0)

    rewritten = re.sub(rf"@({RATE_NAME_RE.pattern})", replace, code)
    return rewritten + marker + comment, count


def rename_rate_references(  # noqa: C901 - one rewrite pass, kept together
        formulas: dict | None, rates: list[dict],
        old_name: str, new_name: str,
        *, exclude: dict | None = None
        ) -> tuple[dict, int, int]:
    """Rewrite the links recorded under *old_name* to *new_name*.

    A field whose formula record is ``{"rate": old_name}`` keeps its
    provenance, now naming the new rate. Expressions (``{"expr": ...}``
    and other rates' own expressions) have their ``@old_name`` tokens
    rewritten. Nothing else changes: the stored numbers already hold the
    value, and `propagate_rates` recomputes them after the rename.

    *exclude* skips one rate entry (the one being renamed, whose own
    expression must not be rewritten on itself). Returns
    ``(formulas, fields_rewritten, rates_rewritten)``; *formulas* is a
    new dict, so callers can keep an undo copy.
    """
    problem = rate_name_problem(new_name)
    if problem is not None:
        raise BuildError(problem)
    new_name = str(new_name).strip()
    target = old_name.strip().lower()
    result: dict[str, Any] = {}
    fields = 0
    for key, record in (formulas or {}).items():
        if not isinstance(record, dict):
            result[key] = record
            continue
        new_record = dict(record)
        if (new_record.get("rate") is not None
                and str(new_record["rate"]).strip().lower() == target):
            new_record["rate"] = new_name
            fields += 1
        elif "expr" in new_record:
            text, changed = _rewrite_rate_text(new_record.get("expr"),
                                               old_name, new_name)
            if changed:
                new_record["expr"] = text
                fields += 1
        result[key] = new_record

    rewritten_rates = 0
    for rate in rates:
        if rate is exclude:
            continue
        if "expr" not in rate:
            continue
        text, changed = _rewrite_rate_text(rate.get("expr"), old_name, new_name)
        if changed:
            rate["expr"] = text
            rewritten_rates += 1
    return result, fields, rewritten_rates


def rename_rate(workspace: Workspace, model_id: str, name: str,
                new_name: str) -> dict:
    """Rename a rate and rewrite every link that recorded the old name.

    Renaming used to leave the formula provenance pointing at the old
    name. `prune_formulas` then dropped it on Apply: the fields kept their
    last numbers but silently stopped following the rate. Rewriting the
    links here keeps the model's meaning, so a rename is one ordinary
    undoable edit rather than a quiet detach.
    """
    handle = workspace.get(model_id)
    rbd = handle.rbd
    if not rbd.rates:
        raise BuildError(f"No expressions defined; cannot rename {name!r}")
    idx = find_rate(rbd.rates, name)
    if idx is None:
        raise BuildError(f"Expression {name!r} not found")
    entry = rbd.rates[idx]
    old_name = str(entry.get("name", ""))
    target = str(new_name or "").strip()
    if target == old_name:
        # A no-op must not fail on a legacy name that predates the rule.
        return {"renamed": old_name, "to": target, "fields_rewritten": 0,
                "rates_rewritten": 0}
    problem = rate_name_problem(target)
    if problem is not None:
        raise BuildError(problem)
    clash = rate_name_conflict(rbd.rates, target, exclude=entry)
    if clash is not None:
        raise BuildError(f"Expression {clash!r} already exists")

    formulas, fields, rates = rename_rate_references(
        rbd.formulas, rbd.rates, old_name, target, exclude=entry)
    entry["name"] = target
    rbd.formulas = formulas
    propagate_rates(rbd)
    workspace.save(model_id)
    return {"renamed": old_name, "to": target,
            "fields_rewritten": fields, "rates_rewritten": rates}


def delete_rate(workspace: Workspace, model_id: str, name: str, *,
                replace_links: bool = False) -> dict:
    """Delete a rate definition.

    A rate still linked from a field or another rate is REFUSED, naming
    the users, unless *replace_links* is true: then each link becomes its
    current value (the number already stored), and the result lists them.
    It used to drop the links silently -- a model-wide change nobody was
    told about. A delete also prunes any formula provenance pointing at
    the rate, so a stale ``@Name`` reference can't resurface."""
    handle = workspace.get(model_id)
    rbd = handle.rbd
    if not rbd.rates:
        raise BuildError(f"No expressions defined; cannot delete {name!r}")

    idx = find_rate(rbd.rates, name)
    if idx is None:
        raise BuildError(f"Expression {name!r} not found")
    stored = rbd.rates[idx]["name"]
    users = rate_users(rbd, stored)
    if users and not replace_links:
        raise BuildError(
            f"expression {stored!r} is still used by {len(users)} link(s) "
            f"({describe_users(users)}); pass replace_links=true to replace "
            f"them with their current values, or relink them first")
    replaced: list[str] = []
    if users:
        rbd.formulas, _ = detach_rate_users(rbd, stored)
        replaced = [u["label"] for u in users]
    rbd.rates.pop(idx)

    # DELEGATED to `prune_formulas`, which is also what the GUI's delete
    # path calls. This used to be an inline exact-match loop against the
    # one removed name; sharing the rule means the GUI cannot leave behind
    # the corruption this prevents, and the surviving-rate formulation is
    # case-insensitive where the old loop was not.
    rbd.formulas = prune_formulas(rbd.rates, rbd.formulas)

    workspace.save(model_id)
    return {"deleted": stored, "links_replaced": len(replaced),
            "replaced": replaced}


# ---------------------------------------------------------------------------
# Expression resolution
# ---------------------------------------------------------------------------

def resolve_value(text: Any, rates: list[dict] | None = None) -> float:
    """Resolve a numeric expression string to a float.

    Wraps ``raptor.core.expr_eval.resolve`` (which has no Qt imports).
    *rates* is ``RbdFile.rates`` (list of dicts with documented
    ``name``/``value`` keys); ``@RateName`` references — including
    chained ones — resolve against those values.  A plain number passes
    straight through.
    """
    if isinstance(text, bool):
        raise BuildError(f"cannot resolve boolean {text!r} as a value")
    if isinstance(text, (int, float)):
        return float(text)
    from raptor.core.expr_eval import resolve
    return resolve(str(text), rates)


def is_expression(text: Any) -> bool:
    """Return True if *text* is an expression (not a plain number)."""
    if not isinstance(text, str):
        return False
    from raptor.core.expr_eval import is_plain_number
    return not is_plain_number(text)


# ---------------------------------------------------------------------------
# Propagation: a rate's new value reaches every field linked to it
# ---------------------------------------------------------------------------

def _recompute_rates(rates: list[dict]) -> None:
    """Each rate's value from its expression, repeated until nothing moves
    (a rate may name one defined after it). A cycle stops after
    len(rates) passes, one step stale -- the bound `expr_eval` documents."""
    for _ in range(len(rates) + 1):
        moved = False
        for r in rates:
            others = [o for o in rates if o is not r]
            try:
                value = resolve_value(r.get("expr", r.get("value")), others)
            except (BuildError, ValueError, TypeError):
                continue      # (an ExpressionError is a ValueError)
            if value != r.get("value"):
                r["value"] = value
                moved = True
        if not moved:
            return


def propagate_rates(rbd: Any) -> int:
    """Recompute every rate from its expression (rates defined from other
    rates, e.g. ``@GenMTBF * 40``, included), then rewrite every field
    linked to a rate from its formula record. Returns how many field
    values changed.

    Editing a rate used to change only the rate: the fields linked to it
    kept the old number (the stored float is what the engine reads), so
    the Inspector showed ``@GenMTBF`` beside a value computed from the
    previous one, and a run used the old figure. This is a function of the
    rates and formulas alone, so undoing a rate edit is restoring the old
    library and propagating again."""
    from raptor.api.build import store_numeric
    rates = getattr(rbd, "rates", None) or []
    _recompute_rates(rates)
    changed = 0
    for key, record in (getattr(rbd, "formulas", None) or {}).items():
        try:
            kind, elem, col = key.split(":", 2)
        except ValueError:
            continue
        section = KIND_SECTION.get(kind)
        sec = rbd.sections.get(section) if section else None
        if sec is None:
            continue
        text = (f"@{record['rate']}" if "rate" in record
                else record.get("expr"))
        if text is None:
            continue
        try:
            value = resolve_value(text, rates)
        except (BuildError, ValueError, TypeError):
            continue
        column = formula_column(col)
        row = next((r for r in sec.rows
                    if kind == "system" or str(r.get("ID")) == elem), None)
        if row is None or column not in row:
            continue
        before = row[column]
        store_numeric(row, column, value)
        record["value"] = value
        changed += row[column] != before
    return changed
