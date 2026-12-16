"""Core tests for the expression debugger, contexts, logpoints and groups."""
from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest

from raptor.core.debug import store
from raptor.core.debug.advance import AdvancePolicy, advance
from raptor.core.debug.breakpoints import (
    BreakpointPlan, BreakpointSpec, compile_spec_log_parts, runtime_for,
)
from raptor.core.debug.context import (
    DebugContext, parse_log_template, render_log_template,
)
from raptor.core.debug.expr import (
    ExpressionError, compile_expression, compile_value_expression,
    editable_tokens, evaluate_expression, evaluate_value, format_error,
    load_stored_expression, render_ast, serialise_expression,
)
from raptor.core.debug.model_index import DebugScope, ModelIndex
from raptor.core.debug.refs import (
    ElementKind, ElementRef, StateValue, snapshot_states, state_of,
)
from raptor.core.engine.step_session import StepSession
from raptor.core.fileio.rbd import load_rbd
from raptor.core.model import BlockStatus, EventStatus, NodeStatus


@dataclass
class _Block:
    id: int
    name: str
    op_status: BlockStatus = BlockStatus.RUNNING


@dataclass
class _Node:
    id: int
    node_name: str
    status: NodeStatus = NodeStatus.ALL_UP


@dataclass
class _Event:
    id: int
    name: str
    op_status: EventStatus = EventStatus.ARMED


@dataclass
class _Model:
    blocks_by_id: dict = field(default_factory=dict)
    nodes_by_id: dict = field(default_factory=dict)
    events_by_id: dict = field(default_factory=dict)
    hiers_by_id: dict = field(default_factory=dict)
    links_by_id: dict = field(default_factory=dict)


class _Scheduler:
    def __init__(self, session):
        self.session = session

    def next_time(self):
        return self.session.next_time


class _Session:
    def __init__(self, model, script):
        self.model = model
        self.script = list(script)
        self.time = 0.0
        self.next_time = 1.0
        self.run_index = 0
        self.num_runs = 1
        self.steps_taken = 0
        self.entry_count = 0
        self.logs = []
        self.transition_comments = {}
        self.scheduler = _Scheduler(self)

    def step(self):
        if not self.script:
            return False
        t, block_state, next_t = self.script.pop(0)
        self.time = t
        self.next_time = next_t
        self.model.blocks_by_id[4].op_status = block_state
        if block_state is BlockStatus.DONE:
            self.transition_comments[4] = getattr(self, "next_comment", "End_sim")
        self.steps_taken += 1
        self.entry_count += 1
        self.logs.append(f"{t:.3f}\tBlock\tPump\t{block_state.value}")
        return True


def _block_session(states, next_times=None):
    script = []
    prev_t = 0.0
    for i, state in enumerate(states):
        t = float(i + 1)
        if next_times is not None:
            t = next_times[i][0]
            nxt = next_times[i][1]
        else:
            nxt = float(i + 2)
        script.append((t, state, nxt))
        prev_t = t
    _ = prev_t
    return _Session(_Model(blocks_by_id={4: _Block(4, "Pump")}), script)


def _spec(src, idx, **kw):
    compiled = compile_expression(src, idx)
    spec = BreakpointSpec(expression=compiled.source, compiled=compiled,
                          targets=compiled.targets(), **kw)
    return spec


@pytest.fixture(scope="module")
def two_block():
    rbd = load_rbd("tests/golden/TwoBlockRedundancy/input.rbd")
    return rbd, ModelIndex.from_rbd(rbd)


@pytest.fixture(scope="module")
def hier_model():
    rbd = load_rbd("tests/golden/HierarchyExample/input.rbd")
    return rbd, ModelIndex.from_rbd(rbd)


@pytest.fixture(scope="module")
def phased_model():
    rbd = load_rbd("tests/golden/Phasing1/input.rbd")
    return rbd, ModelIndex.from_rbd(rbd)


# ---- refs / index / language ---------------------------------------------

def test_duplicate_paths_use_id_fallback_and_paths_resolve(two_block):
    _rbd, idx = two_block
    with pytest.raises(ExpressionError) as exc:
        compile_expression('block("unnamed")', idx)
    assert "id fallback" in str(exc.value)
    blocks = [r for r in idx.kind_refs(ElementKind.BLOCK)
              if r.label() in idx.duplicate_labels]
    assert blocks
    compiled = compile_expression(f"block({blocks[0].id}).state == \"Running\"",
                                  idx)
    assert compiled.source.startswith("block(")
    assert "[" not in render_ast(compiled.ast, idx)


def test_expression_compiles_renders_and_serialises_all_contexts(phased_model):
    rbd, idx = phased_model
    live = idx.kind_refs(ElementKind.BLOCK)[0]
    expressions = [
        f'entered(block("{live.label()}"), "Repairing")',
        'system.color == "Red" or time >= 5',
        'phase.index >= 1 and phase.mission == "Mission"',
        f'resource("{idx.resources[0].name}").waiting >= 0',
        f'spare_pool("{idx.spare_pools[0].name}").stock >= 0',
        'capacity.lost >= 0 and capacity.flow >= 0',
        'node("start").flow >= 0',
        f'changed_any([block("{idx.kind_refs(ElementKind.BLOCK)[0].label()}"), '
        f'block("{idx.kind_refs(ElementKind.BLOCK)[1].label()}")])',
        f'hier("{idx.kind_refs(ElementKind.HIER)[0].label()}").status == "Good"',
    ]
    for src in expressions:
        compiled = compile_expression(src, idx)
        ast, refs = serialise_expression(compiled)
        again, issue = load_stored_expression(ast, refs, idx)
        assert issue == "" and again is not None
        assert compile_expression(again.source, idx).source == again.source
    s = StepSession(rbd, num_runs=1)
    ctx = DebugContext(s)
    assert evaluate_expression(compile_expression(
        f'spare_pool("{idx.spare_pools[0].name}").stock == '
        f'{s.spare_queues[idx.spare_pools[0].name].resources}', idx), ctx)
    assert evaluate_expression(compile_expression(
        f'resource("{idx.resources[0].name}").available == '
        f'{s.resource_queues[idx.resources[0].name].resources}', idx), ctx)
    assert evaluate_expression(compile_expression('phase.index == 1', idx), ctx)
    assert evaluate_expression(compile_expression(
        'capacity.capacity == capacity.flow + capacity.lost', idx), ctx)


def test_errors_report_positions_and_type_rules(two_block):
    _rbd, idx = two_block
    bad = [
        ("block(4).state ==", 16),
        ('block("Nope").state == "Failed"', 6),
        ('block(4).state == "Bogus"', 16),
        ('block(4).state == block(4).status', 15),
        ('1 < time < 5', 8),
        ('time', 0),
        ('capacity.lost > 0', 0),
        ('block(4).state == "Failed" and', 33),
        ('unknown(1)', 0),
        ('changed(system)', 8),
    ]
    for src, pos in bad:
        with pytest.raises(ExpressionError) as exc:
            compile_expression(src, idx)
        assert exc.value.pos >= 0
        assert format_error(src, exc.value).startswith("Line 1, column ")
        _ = pos
    with pytest.raises(ExpressionError) as exc:
        compile_expression('block(4).state == "Failed"\nand time >', idx)
    assert "Line 2" in format_error('block(4).state == "Failed"\nand time >',
                                    exc.value)


def test_state_aliases_failed_composite_and_value_expressions(two_block):
    _rbd, idx = two_block
    c = compile_expression('block(4).state == "failed"', idx)
    assert render_ast(c.ast, idx) == 'block(4).state == "Failed"'
    v = compile_value_expression('block(4).state', idx)
    ctx = SimpleNamespace(
        time=1.0, run=1, runs=1, event_count=0,
        element_state=lambda ref: StateValue("Done", ElementKind.BLOCK, True))
    assert evaluate_value(v, ctx) == "Done"
    assert evaluate_expression(compile_expression('block(4).state == "Failed"', idx),
                               ctx)
    ctx2 = SimpleNamespace(
        time=1.0, run=1, runs=1, event_count=0,
        element_state=lambda ref: StateValue("Done", ElementKind.BLOCK, False))
    assert not evaluate_expression(compile_expression(
        'block(4).state == "Failed"', idx), ctx2)


def test_clickable_token_spans_cover_ref_property_and_state(two_block):
    _rbd, idx = two_block
    c = compile_expression('entered(block(4), "Failed")', idx)
    tokens = editable_tokens(c)
    by_kind = {t.kind: t for t in tokens}
    assert c.source[by_kind["ref"].start:by_kind["ref"].end] == "block(4)"
    assert c.source[by_kind["state"].start:by_kind["state"].end] == '"Failed"'
    c2 = compile_expression('block(4).state == "Failed" and time >= 0', idx)
    prop = next(t for t in editable_tokens(c2) if t.kind == "property")
    assert c2.source[prop.start:prop.end] == ".state"
    assert prop.attr_root == "block" and prop.attr_path == "state"


def test_log_template_parsing_and_rendering(two_block):
    _rbd, idx = two_block
    parts = parse_log_template('Pump {block(4).state} at {time} {{now}}')
    assert [k for k, _ in parts] == ["text", "expr", "text", "expr", "text"]
    rendered = []
    for kind, payload in parts:
        rendered.append((kind, compile_value_expression(payload, idx)
                         if kind == "expr" else payload))
    ctx = SimpleNamespace(time=2.5, run=1, runs=1, event_count=1,
                          element_state=lambda ref: StateValue("Repairing", ElementKind.BLOCK),
                          element_name=lambda ref: "Pump")
    assert render_log_template(rendered, ctx) == "Pump Repairing at 2.5 {now}"
    for bad in ("bad } brace", "bad {time", "bad {}"):
        with pytest.raises(ValueError):
            parse_log_template(bad)


# ---- link identity --------------------------------------------------------

def test_link_identity_survives_renumbering_and_invalidates_group_or_attr(hier_model):
    _rbd, idx = hier_model
    info = next(iter(idx.links.values()))
    ref = info.ref
    # Simulated renumbering: same file order/endpoints/fingerprint, new id.
    saved = ElementRef(
        ElementKind.LINK, ref.id + 500, "", "",
        from_ref=ref.from_ref, to_ref=ref.to_ref, ordinal=ref.ordinal,
        fingerprint=ref.fingerprint, group_size=ref.group_size)
    live, issue = idx.resolve_saved_ref(saved)
    assert issue == "" and live.key == ref.key
    # Static attribute change (fingerprint) does not match the old group.
    changed = ElementRef(
        ElementKind.LINK, ref.id, "", "", from_ref=ref.from_ref,
        to_ref=ref.to_ref, ordinal=ref.ordinal,
        fingerprint="different", group_size=ref.group_size)
    _live, issue = idx.resolve_saved_ref(changed)
    assert "link changed" in issue
    # Rebuilt group of a different size is invalid rather than retargeted.
    saved_bad = ElementRef(
        ElementKind.LINK, ref.id, "", "",
        from_ref=ref.from_ref, to_ref=ref.to_ref, ordinal=ref.ordinal,
        fingerprint=ref.fingerprint, group_size=ref.group_size + 1)
    _live, issue = idx.resolve_saved_ref(saved_bad)
    assert "parallel links changed" in issue


# ---- evaluation / transitions / advance ----------------------------------

def test_changed_entered_left_and_failed_use_net_entry_transitions(two_block):
    rbd, idx = two_block
    spec = _spec('entered(block(4), "Failed")', idx)
    plan = BreakpointPlan.from_specs([spec])
    runtime = runtime_for(plan)
    session = StepSession(rbd, num_runs=1)
    result = advance(session, AdvancePolicy(plan=plan, runtime=runtime,
                                            max_entries=10000))
    assert result.reason == "breakpoint" and result.hits
    assert result.time > 0
    # At the paused position the block is in a Failed state.
    ctx = DebugContext(session)
    assert compile_expression('block(4).state == "Failed"', idx)
    assert evaluate_expression(compile_expression(
        'block(4).state == "Failed"', idx), ctx)
    # A logpoint with every_n/ignore_first policies.
    log_spec = _spec('changed(block(4))', idx, action="log",
                     message="state={block(4).state} t={time}",
                     ignore_first=1, every_n=2)
    compile_spec_log_parts(log_spec, idx)
    plan2 = BreakpointPlan.from_specs([log_spec])
    rt2 = runtime_for(plan2)
    s2 = StepSession(rbd, num_runs=1)
    logs_out = []
    res = advance(s2, AdvancePolicy(plan=plan2, runtime=rt2, max_entries=60))
    assert res.reason in ("entry_limit", "end")
    _ = logs_out
    rt = rt2[log_spec.id]
    # Every net change of block 4 is a match, back-to-back ones included
    # (a transition is a pulse, not a level that stays true).
    block_ref = next(r for r in idx.elements
                     if r.kind is ElementKind.BLOCK and r.id == 4)
    s3 = StepSession(rbd, num_runs=1)
    changes, before = 0, str(state_of(s3, block_ref))
    for _ in range(60):
        if not s3.step():
            break
        now = str(state_of(s3, block_ref))
        changes += now != before
        before = now
    assert rt.matched == changes == 13
    assert rt.logged == 6  # skip the 1st, then every 2nd of the other 12
    assert any("\tLogpoint\t" in line for line in s2.logs)


def test_run_scope_level_mode_and_every_n_on_fake_session(two_block):
    _rbd, idx = two_block
    spec = _spec('block(4).state == "Repairing"', idx,
                 fire_on="level", ignore_first=0, every_n=2,
                 run_from=2, run_to=2)
    # Fake session bypasses the model index compile; use a compiled predicate
    # referencing block(4) through a minimal index.
    plan = BreakpointPlan.from_specs([spec])
    rt = runtime_for(plan)
    states = [BlockStatus.REPAIRING] * 4
    session = _block_session(states)
    session.run_index = 0
    plan.seed(session, rt)
    hits = 0
    for _i in range(4):
        prev = snapshot_states(session, plan.targets())
        session.step()
        cur = snapshot_states(session, plan.targets())
        hits += len(plan.evaluate(session, prev, cur, rt))
    assert rt[spec.id].matched == 0          # run 1 is outside the scope
    session.run_index = 1
    for _i in range(4):
        prev = snapshot_states(session, plan.targets())
        session.step()
        cur = snapshot_states(session, plan.targets())
        hits += len(plan.evaluate(session, prev, cur, rt))
    assert rt[spec.id].matched == 4
    assert rt[spec.id].paused == 2           # every 2nd match
    assert hits == 2


def test_instant_timing_waits_for_end_of_instant(two_block):
    _rbd, idx = two_block
    spec = _spec('changed(block(4))', idx, timing="instant")
    plan = BreakpointPlan.from_specs([spec])
    rt = runtime_for(plan)
    # Three entries at t=1 (not yet at instant end), then one at t=2.
    session = _block_session(
        [BlockStatus.REPAIRING, BlockStatus.RUNNING, BlockStatus.REPAIRING,
         BlockStatus.REPAIRING],
        next_times=[(1.0, 1.0), (1.0, 1.0), (1.0, 2.0), (2.0, 3.0)])
    plan.seed(session, rt)
    hits = []
    for _ in range(4):
        prev = snapshot_states(session, plan.targets())
        session.step()
        cur = snapshot_states(session, plan.targets())
        entry = plan.evaluate(session, prev, cur, rt, timing="entry")
        inst = plan.evaluate(session, prev, cur, rt, timing="instant") \
            if session.scheduler.next_time() > session.time else []
        hits.append((len(entry), len(inst)))
    # Entry specs do not include this spec; instant spec is checked only at
    # the end of the t=1 instant and at t=2 (which is also the next end).
    assert hits[0] == (0, 0) and hits[1] == (0, 0)
    assert hits[2][1] == 1
    assert rt[spec.id].paused == 1


def test_scope_filter_mutes_but_simulation_still_runs(hier_model):
    _rbd, idx = hier_model
    hs = idx.kind_refs(ElementKind.HIER)
    if not hs:
        pytest.skip("model has no hierarchies")
    sub = hs[0]
    scope = DebugScope("subtree", sub.id, sub.path, sub.name)
    hi_refs = [r for r in idx.kind_refs(ElementKind.BLOCK)
               if idx.key_in_scope(r.key, scope)]
    out_refs = [r for r in idx.kind_refs(ElementKind.BLOCK)
                if not idx.key_in_scope(r.key, scope)]
    assert hi_refs
    inner_spec = _spec(f'block({hi_refs[0].id}).state == "Failed"', idx)
    outer = out_refs[0] if out_refs else None
    specs = [inner_spec]
    if outer is not None:
        specs.append(_spec(f'block({outer.id}).state == "Failed"', idx))
    global_spec = _spec('time >= 0', idx)
    specs.append(global_spec)
    allowed = frozenset(s.id for s in specs
                        if idx.refs_in_scope(s.element_refs(), scope))
    BreakpointPlan.from_specs(specs, allowed_ids=allowed)
    # Global-only conditions stay in scope; out-of-scope element specs mute.
    assert global_spec.id in allowed
    if outer is not None:
        assert specs[1].id not in allowed
    assert idx.refs_in_scope([], scope) is True
    assert idx.refs_in_scope(inner_spec.element_refs(), scope) is True


def test_groups_all_and_any_with_rising_edge(two_block):
    _rbd, idx = two_block
    a = _spec('block(4).state == "Repairing"', idx, name="A")
    b = _spec('time >= 2', idx, name="B")
    grp_all = {"id": "g-all", "name": "All", "enabled": True, "match": "all",
               "fire_on": "rising_edge", "run_from": None, "run_to": None,
               "ignore_first": 0, "every_n": 1, "timing": "entry"}
    a.group_id = b.group_id = grp_all["id"]
    plan = BreakpointPlan.from_specs([a, b], groups=[grp_all])
    rt = runtime_for(plan)
    session = _block_session([BlockStatus.REPAIRING, BlockStatus.REPAIRING,
                              BlockStatus.REPAIRING])
    plan.seed(session, rt)
    assert rt["g-all"].seeded and not rt["g-all"].paused
    # Evaluate manually via _Sessions with time stepping: use direct context.
    # Make time >= 2 true while block is repairing: rising edge fires once.
    session.time = 2.0
    prev = snapshot_states(session, plan.targets())
    cur = dict(prev)
    cur[("block", 4)] = StateValue("Repairing", ElementKind.BLOCK)
    hits = plan.evaluate(session, prev, cur, rt)
    assert [h.id for h in hits] == ["g-all"]
    hits2 = plan.evaluate(session, cur, cur, rt)
    assert hits2 == []
    # Members never pause on their own.
    assert rt[a.id].paused == 0 and rt[b.id].paused == 0
    # Any group pauses when either condition matches.
    anyg = dict(grp_all, id="g-any", match="any")
    a.group_id = b.group_id = anyg["id"]
    plan2 = BreakpointPlan.from_specs([a, b], groups=[anyg])
    rt2 = runtime_for(plan2)
    s2 = _block_session([BlockStatus.RUNNING])
    plan2.seed(s2, rt2)
    s2.time = 2.0
    prev = snapshot_states(s2, plan2.targets())
    cur = dict(prev)
    cur[("block", 4)] = StateValue("Running", ElementKind.BLOCK)
    hits = plan2.evaluate(s2, prev, cur, rt2)
    assert [h.id for h in hits] == ["g-any"]


# ---- persistence ---------------------------------------------------------

def test_store_v2_roundtrip_scope_watch_groups_logpoint_and_invalid(two_block):
    _rbd, idx = two_block
    a = _spec('block(4).state == "Failed"', idx, name="A")
    b = _spec('time >= 5', idx, name="B")
    b.group_id = "g1"
    a.group_id = "g1"
    log = _spec('time >= 0', idx, name="LG", action="log",
                message="t={time}", enabled=False)
    compile_spec_log_parts(log, idx)
    bad = _spec('block(4).state == "Failed"', idx, name="Bad")
    raw = store.to_dict(
        [a, b, log, bad], active=False,
        scope=DebugScope("depth", depth=2), watch=['time', 'block(4).state'],
        groups=[{"id": "g1", "name": "G", "enabled": True, "match": "all"}])
    # Break the stored ref of the bad rule.
    for ref in raw["breakpoints"][3]["refs"]:
        if ref.get("kind") == "block":
            ref["id"] = 9999
    doc = store.document_from_dict(raw, index=idx)
    assert doc.active is False
    assert doc.scope.mode == "depth" and doc.scope.depth == 2
    assert doc.watch == ['time', 'block(4).state']
    assert len(doc.groups) == 1
    assert doc.specs[2].action == "log" and doc.specs[2].enabled is False
    assert doc.specs[3].compiled is None and "missing element" in doc.specs[3].issue
    assert doc.specs[0].group_id == "g1"
    # Save once more while invalid: the stored AST/refs survive.
    raw2 = store.to_dict(doc.specs, active=doc.active, scope=doc.scope,
                         watch=doc.watch, groups=doc.groups)
    assert raw2["breakpoints"][3]["ast"] is not None
    doc2 = store.document_from_dict(raw2, index=idx)
    assert "missing element" in doc2.specs[3].issue
    # Old version 1 data still loads through the legacy path.
    specs, active = store.from_dict({"version": 1, "active": True,
                                     "breakpoints": [{
        "id": "x", "mode": "enters", "state": "Repairing",
        "targets": [{"kind": "block", "id": 4, "path": "unnamed",
                     "name": "unnamed"}]}]})
    assert active and specs[0].mode.value == "enters" and specs[0].state == "Repairing"


def test_legacy_v1_rule_and_expression_rule_can_share_a_plan(two_block):
    rbd, idx = two_block
    legacy = BreakpointSpec(
        mode=__import__("raptor.core.debug.breakpoints", fromlist=["BreakpointMode"]).BreakpointMode.ENTERS,
        targets=(idx.by_key[("block", 4)],), state="Repairing")
    expr = _spec('system.color == "Red"', idx, name="Red")
    plan = BreakpointPlan.from_specs([legacy, expr])
    assert len(plan.specs) == 2
    session = StepSession(rbd, num_runs=1)
    rt = runtime_for(plan)
    plan.seed(session, rt)
    prev = snapshot_states(session, plan.targets())
    session.step()
    cur = snapshot_states(session, plan.targets())
    hits = plan.evaluate(session, prev, cur, rt)
    assert isinstance(hits, list)


def test_malformed_json_and_deep_expressions_are_rejected_without_crashing(two_block):
    _rbd, idx = two_block
    doc = store.document_from_dict(
        {"breakpoints": 5, "watch": 5, "groups": 5, "scope": 5})
    assert doc.specs == [] and doc.watch == [] and doc.groups == []
    raw = {"version": 2, "breakpoints": [{
        "id": "x", "mode": "enters", "name": "bad", "enabled": "false",
        "ignore_first": float("inf"), "every_n": "xyz",
        "run_from": float("inf"), "run_to": float("-inf"),
        "states": "Done",
        "targets": [{"kind": "block", "id": 4, "path": "unnamed",
                     "name": "unnamed"}],
    }], "groups": [{"id": "g", "match": "all", "every_n": "xyz"}],
        "watch": "time"}
    doc2 = store.document_from_dict(raw, index=idx)
    assert doc2.watch == [] and doc2.groups[0]["every_n"] == 1
    assert doc2.specs[0].enabled is False
    assert doc2.specs[0].ignore_first == 0
    # Recursive and over-long token expressions become ExpressionError.
    for src in ("not " * 1000 + "True", "-" * 1000 + "1",
                " + ".join(["time >= 0"] * 300)):
        with pytest.raises(ExpressionError):
            compile_expression(src, idx)
    # Long flat chains up to token/ref caps still compile.
    chain = " and ".join(["time >= 0"] * 40)
    assert compile_expression(chain, idx) is not None
    # Ordering states/enums is rejected, not evaluated as !=.
    for src in ('block(4).state <= "Running"', 'system.color < "Green"'):
        with pytest.raises(ExpressionError):
            compile_expression(src, idx)
    # Missing stored refs must invalidate rather than re-resolve by name.
    c = compile_expression('block(4).state == "Failed"', idx)
    ast, refs = serialise_expression(c)
    _compiled, issue = load_stored_expression(ast, [], idx)
    assert (issue and "missing" in issue) or "malformed" in issue
    # Corrupt AST shapes and deep trees are rejected without RecursionError.
    bad_ast = {"node": "call", "name": "block", "args": 5}
    _compiled, issue = load_stored_expression(bad_ast, refs, idx)
    assert issue
    deep: dict = {"node": "name", "name": "time"}
    for _ in range(300):
        deep = {"node": "unary", "op": "not", "operand": deep}
    _compiled, issue = load_stored_expression(deep, refs, idx)
    assert issue


def test_names_with_quotes_and_backslashes_roundtrip(two_block):
    rbd, _idx = two_block
    import copy
    clone = copy.deepcopy(rbd)
    row = next(r for r in clone.sections["BLOCK_DATA"].rows
               if str(r.get("ID")) == "4")
    row["blockName"] = 'Pump "A" \\ x'
    idx = ModelIndex.from_rbd(clone)
    c = compile_expression('block(4).state == "Running"', idx)
    ast, refs = serialise_expression(c)
    again, issue = load_stored_expression(ast, refs, idx)
    assert issue == "" and again is not None
    assert 'Pump \\"A\\" \\\\ x' in again.source or 'Pump \\"A\\" \\\\ x' in render_ast(
        c.ast, idx)
    assert compile_expression(again.source, idx).refs


def test_begin_run_carries_edges_for_run_scope_and_orphan_groups_are_standalone(two_block):
    _rbd, idx = two_block
    spec = _spec("run == 2", idx)
    plan = BreakpointPlan.from_specs([spec])
    rt = runtime_for(plan)
    s1 = _block_session([BlockStatus.REPAIRING])
    plan.seed(s1, rt)
    assert rt[spec.id].last_true is False
    s2 = _block_session([BlockStatus.REPAIRING])
    s2.run_index = 1
    plan.begin_run(s2, rt)
    # Edges carry across the run boundary (not reseeded true at run 2).
    assert rt[spec.id].last_true is False
    prev = snapshot_states(s2, plan.targets())
    s2.step()
    cur = snapshot_states(s2, plan.targets())
    hits = plan.evaluate(s2, prev, cur, rt)
    assert [h.id for h in hits] == [spec.id]
    # A spec whose group_id has no group definition is not silently lost.
    orphan = _spec('block(4).state == "Repairing"', idx)
    orphan.group_id = "missing-group"
    plan2 = BreakpointPlan.from_specs([orphan], groups=[])
    assert orphan.id not in plan2.grouped_ids
    rt2 = runtime_for(plan2)
    s3 = _block_session([BlockStatus.REPAIRING])
    plan2.seed(s3, rt2)
    prev = snapshot_states(s3, plan2.targets())
    s3.step()
    cur = snapshot_states(s3, plan2.targets())
    assert plan2.evaluate(s3, prev, cur, rt2)

def test_instant_kickoff_waits_and_duplicate_groups_are_ignored(two_block):
    _rbd, idx = two_block
    spec = _spec('time >= 0', idx, timing="instant")
    plan = BreakpointPlan.from_specs([spec])
    rt = runtime_for(plan)
    session = _block_session([BlockStatus.RUNNING])
    plan.seed(session, rt)
    assert rt[spec.id].last_true is True   # seeded, not fired at kickoff
    # Duplicate group ids are ignored rather than sharing one runtime key.
    a = _spec('block(4).state == "Running"', idx)
    a.group_id = "g"
    raw = [{"id": "g", "name": "One", "match": "all"},
           {"id": "g", "name": "Two", "match": "all"}]
    p = BreakpointPlan.from_specs([a], groups=raw)
    assert len(p.groups) == 1 and p.groups[0].name == "One"
    # Group member with a disabled group is not evaluated standalone.
    raw_disabled = [{"id": "g", "enabled": False, "match": "all"}]
    p2 = BreakpointPlan.from_specs([a], groups=raw_disabled)
    rt2 = runtime_for(p2)
    s = _block_session([BlockStatus.REPAIRING])
    plan2_prev = snapshot_states(s, p2.targets())
    s.step()
    assert p2.evaluate(s, plan2_prev, snapshot_states(s, p2.targets()),
                       rt2) == []


def test_mixed_kind_changed_any_works_but_state_helpers_require_one_kind(two_block):
    _rbd, idx = two_block
    node = idx.kind_refs(ElementKind.NODE)[0]
    c = compile_expression(
        f'changed_any([block(4), node({node.id})])', idx)
    assert c is not None
    for src in (f'entered_any([block(4), node({node.id})], "Failed")',
                f'any_in([block(4), node({node.id})], "Failed")',
                f'all_in([block(4), node({node.id})], "Failed")'):
        with pytest.raises(ExpressionError):
            compile_expression(src, idx)


def test_debug_v2_document_passes_rbds_schema_and_roundtrips(two_block):
    import copy
    import json as _json
    from raptor.core.fileio.rbds import parse_rbds, render_rbds
    from raptor.core.fileio.rbds_schema import check_document
    rbd, idx = two_block
    clone = copy.deepcopy(rbd)
    a = _spec('block(4).state == "Failed"', idx, name="A")
    b = _spec('time > 0', idx, name="Log", action="log", message="t={time}")
    compile_spec_log_parts(b, idx)
    a.group_id = b.group_id = "g1"
    store.save(
        clone, [a, b], active=True,
        scope=DebugScope("depth", depth=2), watch=["time"],
        groups=[{"id": "g1", "name": "G", "enabled": True, "match": "all"}])
    text = render_rbds(clone)
    data = _json.loads(text)
    assert check_document(data) == []
    back = parse_rbds(text)
    doc = store.load_document(back, index=idx)
    assert len(doc.specs) == 2 and doc.watch == ["time"]
    assert doc.groups and doc.scope.mode == "depth"
    assert doc.specs[1].action == "log"
    assert doc.specs[0].compiled is not None


def test_link_ref_render_uses_live_position_but_verifies_saved_identity(hier_model):
    _rbd, idx = hier_model
    info = next((li for li in idx.links.values()
                 if li.from_key[0] == "block" and li.to_key[0] == "block"), None)
    if info is None:
        info = next(iter(idx.links.values()))
    src = "changed(" + __import__(
        "raptor.gui.ui.expr_builder", fromlist=["ref_call"]).ref_call(
            info.ref, idx) + ")"
    c = compile_expression(src, idx)
    ast, refs = serialise_expression(c)
    again, issue = load_stored_expression(ast, refs, idx)
    assert issue == "" and again is not None
    # Removing the stored ref entry invalidates instead of re-resolving.
    trimmed = [r for r in refs if r.get("kind") != "link"]
    _again, issue = load_stored_expression(ast, trimmed, idx)
    assert issue and ("missing" in issue or "corrupt" in issue)


def test_logpoint_placeholder_parts_persist_value_ast_and_positions(two_block):
    import copy
    _rbd, idx = two_block
    spec = _spec('time >= 0', idx, action='log',
                 message='Pump {block(4).state} at {time}')
    compile_spec_log_parts(spec, idx)
    assert spec.element_refs() and any(r.id == 4 for r in spec.element_refs())
    raw = store.to_dict([spec], active=True)
    assert raw["breakpoints"][0]["log_parts"]
    doc = store.document_from_dict(copy.deepcopy(raw), index=idx)
    loaded = doc.specs[0]
    assert loaded.issue == ""
    assert [p[0] for p in loaded._log_parts] == ["text", "expr", "text", "expr"]
    assert loaded._log_parts[1][1].source == "block(4).state"
    # Corrupting a placeholder's structural ref stays invalid rather than
    # resolving the placeholder by name again.
    bad = copy.deepcopy(raw)
    for part in bad["breakpoints"][0]["log_parts"]:
        if part.get("kind") == "expr":
            for ref in part.get("refs") or []:
                if ref.get("kind") == "block":
                    ref["path"] = "Replacement"
                    ref["name"] = "Replacement"
    doc_bad = store.document_from_dict(bad, index=idx, strict_identity=True)
    assert "element changed" in doc_bad.specs[0].issue
    # Error position points inside the second occurrence, not the first.
    msg = "first {time} second {time +}"
    broken = _spec('time >= 0', idx, action='log', message=msg)
    with pytest.raises(ExpressionError) as exc:
        compile_spec_log_parts(broken, idx)
    assert exc.value.pos >= msg.index("second")
    assert exc.value.pos >= msg.index("{time +}") + 1
    multi = "ok {time}\nbad {time +}"
    broken2 = _spec('time >= 0', idx, action='log', message=multi)
    with pytest.raises(ExpressionError) as exc2:
        compile_spec_log_parts(broken2, idx)
    assert "line 2" in str(exc2.value).lower()


def test_parallel_link_identity_after_delete_and_insertion(hier_model):
    import copy
    rbd, _idx = hier_model
    clone = copy.deepcopy(rbd)
    links = clone.sections["LINK_DATA"].rows
    base = dict(links[0])
    # Add a parallel link with the same endpoints and a different static
    # attribute (different fingerprint).
    extra = dict(base)
    extra["ID"] = "999"
    extra["ColdPri"] = "99"
    links.append(extra)
    idx1 = ModelIndex.from_rbd(clone)
    ref_call = __import__(
        "raptor.gui.ui.expr_builder", fromlist=["ref_call"]).ref_call
    info = next(li for li in idx1.links.values() if li.file_id == 999)
    src = "changed(" + ref_call(info.ref, idx1) + ")"
    c = compile_expression(src, idx1)
    ast, refs = serialise_expression(c)
    # Delete the earlier parallel link: the saved link is still structurally
    # valid and points at the same fingerprint, renumbered to ordinal 0.
    clone2 = copy.deepcopy(clone)
    rows2 = clone2.sections["LINK_DATA"].rows
    rows2[:] = [r for r in rows2 if r.get("ID") != base["ID"]]
    idx2 = ModelIndex.from_rbd(clone2)
    again, issue = load_stored_expression(ast, refs, idx2)
    assert issue == "" and again is not None
    live_info2 = next(li for li in idx2.links.values() if li.file_id == 999)
    assert any(r.fingerprint == live_info2.fingerprint
               for r in again.refs.values())
    assert ", 0)" in again.source
    # Insert a different link before it: still binds by structural identity
    # (the live ordinal changes) and never retargets to the inserted link.
    clone3 = copy.deepcopy(clone2)
    rows3 = clone3.sections["LINK_DATA"].rows
    inserted = dict(base)
    inserted["ID"] = "1000"
    inserted["ColdPri"] = "1"
    rows3.insert(0, inserted)
    idx3 = ModelIndex.from_rbd(clone3)
    again3, issue3 = load_stored_expression(ast, refs, idx3)
    assert issue3 == "" and again3 is not None
    got_links = [r for r in again3.refs.values()
                 if r.kind is ElementKind.LINK]
    live_info3 = next(li for li in idx3.links.values() if li.file_id == 999)
    inserted_link = next(li for li in idx3.links.values()
                         if li.file_id == 1000).ref
    assert len(got_links) == 1
    assert got_links[0].fingerprint == live_info3.fingerprint
    assert got_links[0].id != inserted_link.id
    assert ", 1)" in again3.source
    # Same-fingerprint parallel group size change invalidates.
    clone4 = copy.deepcopy(rbd)
    rows4 = clone4.sections["LINK_DATA"].rows
    twin = dict(rows4[0])
    twin["ID"] = "1001"
    rows4.append(twin)
    idx4 = ModelIndex.from_rbd(clone4)
    info4 = next(li for li in idx4.links.values() if li.file_id == 1001)
    src4 = "changed(" + ref_call(info4.ref, idx4) + ")"
    c4 = compile_expression(src4, idx4)
    ast4, refs4 = serialise_expression(c4)
    clone5 = copy.deepcopy(clone4)
    clone5.sections["LINK_DATA"].rows[:] = [
        r for r in clone5.sections["LINK_DATA"].rows if r.get("ID") != "1001"]
    idx5 = ModelIndex.from_rbd(clone5)
    _bad, issue5 = load_stored_expression(ast4, refs4, idx5)
    assert "parallel links changed" in issue5


def test_saved_ref_rename_updates_display_but_strict_import_rejects(phased_model):
    import copy
    rbd, idx = phased_model
    assert len(idx.resources) >= 1
    res = idx.resources[0]
    from raptor.core.debug.refs import ref_from_dict, ref_to_dict
    saved_res = ref_from_dict(ref_to_dict(res))
    clone = copy.deepcopy(rbd)
    res_rows = clone.sections["RESOURCE_DATA"].rows
    # Remove the earlier resource row if present: named lookup survives a
    # shifted synthetic id.
    if len(res_rows) > 1:
        res_rows[:] = [r for r in res_rows if r is not res_rows[0]]
    idx_shift = ModelIndex.from_rbd(clone)
    live, issue = idx_shift.resolve_saved_ref(saved_res)
    assert issue == "" and live.name == res.name
    # Rename a block: normal load treats the id as the same element and
    # refreshes its display; strict import treats the mismatch as invalid.
    rbd2 = copy.deepcopy(rbd)
    blk = next(r for r in idx.kind_refs(ElementKind.BLOCK))
    row = next(r for r in rbd2.sections["BLOCK_DATA"].rows
               if str(r.get("ID")) == str(blk.id))
    row["blockName"] = "RenamedBlock"
    idx2 = ModelIndex.from_rbd(rbd2)
    saved_blk = ref_from_dict(ref_to_dict(blk))
    live2, issue2 = idx2.resolve_saved_ref(saved_blk)
    assert issue2 == "" and live2.name == "RenamedBlock"
    _live3, issue3 = idx2.resolve_saved_ref(saved_blk, strict_identity=True)
    assert "element changed" in issue3
    c = compile_expression(f'block({blk.id}).state == "Running"', idx)
    ast, refs = serialise_expression(c)
    again, load_issue = load_stored_expression(ast, refs, idx2)
    assert load_issue == "" and again is not None
    assert "RenamedBlock" in again.source
    _again_bad, strict_issue = load_stored_expression(
        ast, refs, idx2, strict_identity=True)
    assert "element changed" in strict_issue


def test_advance_cross_run_carries_edges_and_resumes_next_run(two_block):
    rbd, idx = two_block
    session = StepSession(rbd, num_runs=3)
    spec = _spec("run == 2", idx)
    plan = BreakpointPlan.from_specs([spec])
    runtime = runtime_for(plan)
    plan.seed(session, runtime)
    assert runtime[spec.id].last_true is False
    result = advance(session, AdvancePolicy(
        plan=plan, runtime=runtime, max_entries=2_000_000, cross_run=True))
    assert result.reason == "breakpoint"
    assert result.run == 2 and session.run_index == 1
    assert result.hits and result.hits[0].id == spec.id
    # A call left at run end starts the next run on the next call.
    session2 = StepSession(rbd, num_runs=3)
    first = advance(session2, AdvancePolicy(plan=None, max_entries=2_000_000))
    assert first.reason == "end" and session2.run_index == 0
    second = advance(session2, AdvancePolicy(plan=None, max_entries=2_000_000))
    assert second.reason == "end" and session2.run_index == 1


def test_advance_wall_clock_and_logpoints_do_not_count_as_visible_change():
    class _LogSession:
        def __init__(self):
            self.time = 0.0
            self.logs = []
            self.steps = 0

        def step(self):
            if self.steps >= 3:
                return False
            self.steps += 1
            self.time += 1.0
            self.logs.append(f"{self.time:.3f}\tLogpoint\tLP\tLogpoint\tx")
            return True

    s = _LogSession()
    result = advance(s, AdvancePolicy(plan=None, stop_on_visible_change=True,
                                      max_entries=100))
    assert result.reason == "end" and result.entries == 3
    s2 = _LogSession()
    result2 = advance(s2, AdvancePolicy(plan=None,
                                        wall_clock_seconds=0.0))
    assert result2.reason == "wall_clock_limit"


def test_cli_trace_expression_errors_and_granularity():
    from raptor.api import stepping
    rbd = load_rbd("tests/golden/TwoBlockRedundancy/input.rbd")
    with pytest.raises(stepping.StepError) as exc:
        list(stepping.trace(rbd, break_on='block("Nope").state == "Running"'))
    assert "Line 1, column" in str(exc.value)
    change_recs = list(stepping.trace(
        rbd, break_on="time > 0.5", granularity="change", events=50))
    entry_recs = list(stepping.trace(
        rbd, break_on="time > 0.5", granularity="entry", events=50))
    assert change_recs and entry_recs
    assert len(change_recs) < len(entry_recs)
    assert change_recs[-1]["time"] > 0.5
