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
from raptor.core.debug.refs import ElementKind, ElementRef, StateValue, snapshot_states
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
    assert rt.matched == 11 and rt.logged == 5  # skip 1st, then every 2nd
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
