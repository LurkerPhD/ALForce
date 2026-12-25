"""Type-bound procedure and defined-operator resolution helpers."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from alforce.hir.guards import Proof
from alforce.hir.semantic_builder import (
    CollectedDerivedTypeRecord,
    CollectedInterfaceProcedure,
    CollectedTypeBindingRecord,
    CollectedUnitRecord,
    ProcedureActualType,
    interface_type_str_to_expr,
    source_scalar_str,
)
from alforce.hir.semantic_plans import (
    NoTypeExpr,
)
from alforce.hir.semantic_values import (
    DerivedTypeExpr,
    EntityKind,
    FileID,
    GuardedCase,
    GuardID,
    IntrinsicTypeExpr,
    NodeID,
    OriginID,
    ScopeID,
    TypeExpr,
    TypeID,
    UnlimitedPolymorphicTypeExpr,
)
from alforce.passes.solve_const import (
    effective_width,
)
from alforce.passes._solve_state import (
    SemanticSolveState,
)


def _resolve_proc_in_dt_scope(
    state: SemanticSolveState,
    scope_id: ScopeID,
    dt_rec: CollectedDerivedTypeRecord,
    proc_name: str,
    *,
    deferred: bool = False,
) -> tuple[CollectedUnitRecord | None, CollectedInterfaceProcedure | None]:
    builder = state.builder
    if deferred:
        ip = builder.find_interface_proc(dt_rec.scope_id, proc_name)
        if ip is not None:
            return None, ip
        u = builder.resolve_contained_or_external_procedure(dt_rec.scope_id, proc_name)
        return u, None
    u = builder.resolve_contained_or_external_procedure(dt_rec.scope_id, proc_name)
    if u is not None:
        return u, None
    ip = builder.find_interface_proc(dt_rec.scope_id, proc_name)
    if ip is not None:
        return None, ip
    u = builder.resolve_contained_or_external_procedure(scope_id, proc_name)
    if u is not None:
        return u, None
    return None, builder.find_interface_proc(scope_id, proc_name)


def _unit_result_type_rank(
    state: SemanticSolveState,
    guard: GuardID,
    u: CollectedUnitRecord | None,
    ip: CollectedInterfaceProcedure | None,
    specific_name: str = "",
) -> tuple[TypeExpr | None, int]:
    builder = state.builder
    arena = state.arena
    decls_by_key = state.decls_by_key
    entity_type_gvs = state.entity_type_gvs
    _entity_rank_under_guard = state.entity_rank_under_guard
    if u is not None:
        ent_r = (
            next((e for e in u.entries if e.name == specific_name.lower()), None)
            if specific_name
            else None
        )
        rkey = (ent_r.result_name or ent_r.name) if ent_r is not None else (u.result_name or u.name)
        rarms = decls_by_key.get((u.unit_scope, rkey), ()) or decls_by_key.get((u.unit_scope, u.name), ())
        if rarms:
            rt_gv = entity_type_gvs.get(rarms[0].entity_id)
            r_t = (
                next(
                    (c.value for c in rt_gv.cases if arena.satisfiable(arena.and_(guard, c.guard)) is not Proof.NO),
                    None,
                )
                if rt_gv is not None
                else None
            )
            r_r = _entity_rank_under_guard(rarms[0].entity_id, guard)
            return r_t, r_r
        if u.prefix_return_type:
            p_spec = u.prefix_return_type.strip().upper()
            if u.prefix_return_kind > 0 and "(" not in p_spec:
                p_spec = f"{p_spec}({u.prefix_return_kind})"
            elif u.prefix_return_kind_name and "(" not in p_spec:
                p_spec = f"{p_spec}({u.prefix_return_kind_name})"
            return interface_type_str_to_expr(
                p_spec, u.prefix_return_len, builder=builder, scope_id=u.unit_scope, guard=guard
            ), 0
    if ip is not None and ip.return_type:
        return interface_type_str_to_expr(
            ip.return_type, char_len=ip.return_length, builder=builder, scope_id=ip.scope_id, guard=guard,
            iface_uses=ip.uses,
        ), (len(ip.result_dims) if ip.result_dims else 0)
    return None, 0


def _unit_result_type_cases(
    state: SemanticSolveState,
    guard: GuardID,
    u: CollectedUnitRecord | None,
    ip: CollectedInterfaceProcedure | None,
    specific_name: str = "",
    origin: OriginID | None = None,
) -> list[GuardedCase[TypeExpr]]:
    """Return all satisfiable guarded result TypeExpr cases for *u* under *guard*."""
    if u is None:
        return []
    arena = state.arena
    decls_by_key = state.decls_by_key
    entity_type_gvs = state.entity_type_gvs
    ent_r = (
        next((e for e in u.entries if e.name == specific_name.lower()), None)
        if specific_name
        else None
    )
    rkey = (ent_r.result_name or ent_r.name) if ent_r is not None else (u.result_name or u.name)
    rarms = decls_by_key.get((u.unit_scope, rkey), ()) or decls_by_key.get((u.unit_scope, u.name), ())
    if not rarms:
        return []
    rt_gv = entity_type_gvs.get(rarms[0].entity_id)
    if rt_gv is None:
        return []
    return [
        GuardedCase(
            arena.and_(guard, c.guard),
            c.value,
            (origin,) if origin is not None else c.provenance,
        )
        for c in rt_gv.cases
        if arena.satisfiable(arena.and_(guard, c.guard)) is not Proof.NO
    ]


def _passed_dummy_index(
    binding: CollectedTypeBindingRecord,
    u: CollectedUnitRecord | None,
    ip: CollectedInterfaceProcedure | None = None,
) -> int | None:
    if binding.nopass:
        return None
    if binding.pass_arg:
        dnames = u.dummy_names if u is not None else (ip.param_names if ip is not None else ())
        for idx_d, dname in enumerate(dnames):
            if dname == binding.pass_arg:
                return idx_d
    return 0
def _is_proc_designator_actual(
    state: SemanticSolveState,
    aid: NodeID,
    scope_id: ScopeID,
    guard: GuardID,
    ltypes: dict[str, tuple[IntrinsicTypeExpr, int]] | None = None,
) -> bool:
    builder = state.builder
    arena = state.arena
    resolved_refs = state.resolved_refs
    arms_by_entity = state.arms_by_entity
    decls_by_key = state.decls_by_key
    proc_units_by_eid = state.proc_units_by_eid
    proc_units_by_parent_name = state.proc_units_by_parent_name
    _entity_rank_under_guard = state.entity_rank_under_guard
    if not builder.has_source_node(aid):
        return False
    asn = builder.source_node(aid)
    atag = str(asn.node_id.structural_path[1]) if len(asn.node_id.structural_path) > 1 else ""
    if atag != "Identifier":
        return False
    aname = (source_scalar_str(asn, "name") or source_scalar_str(asn, "base_name")).strip().lower()
    if not aname or (ltypes is not None and aname in ltypes):
        return False
    ref_a = builder.ref_id_for_node(aid)
    bref_a = resolved_refs.get(ref_a) if ref_a is not None else None
    has_active_data_target = False
    if bref_a is not None:
        for tc in bref_a.targets.cases:
            if arena.satisfiable(arena.and_(guard, tc.guard)) is Proof.NO:
                continue
            if tc.value.kind is EntityKind.PROCEDURE or tc.value in proc_units_by_eid:
                return True
            if any(a.is_procedure or a.is_external for a in arms_by_entity.get(tc.value, ())):
                return True
            has_active_data_target = True
    if has_active_data_target:
        return False
    local_active_arms = [
        a for a in decls_by_key.get((scope_id, aname), ())
        if arena.satisfiable(arena.and_(guard, a.guard)) is not Proof.NO
    ]
    if local_active_arms and not any(a.is_procedure or a.is_external for a in local_active_arms):
        return False
    if (scope_id, aname) in proc_units_by_parent_name:
        return True
    if (
        builder.find_interface_proc(scope_id, aname) is not None
        or builder.resolve_procedure_unit(scope_id, aname) is not None
    ):
        return True
    return any(a.is_procedure or a.is_external for a in decls_by_key.get((scope_id, aname), ()))

def _types_match_dummy(
    state: SemanticSolveState,
    guard: GuardID,
    actual_t: Any,
    actual_r: int,
    dummy_t: TypeExpr | None,
    dummy_r: int,
    dum_is_proc: bool = False,
    actual_file_id: FileID | None = None,
    dummy_file_id: FileID | None = None,
    *,
    allow_elemental: bool = False,
) -> bool:
    builder = state.builder
    _entity_rank_under_guard = state.entity_rank_under_guard
    if isinstance(actual_t, ProcedureActualType):
        return dum_is_proc
    if dum_is_proc:
        return False
    if dummy_t is None:
        return False
    if actual_r != dummy_r and not (allow_elemental and dummy_r == 0 and actual_r > 0):
        return False
    if isinstance(dummy_t, UnlimitedPolymorphicTypeExpr):
        return True
    if isinstance(dummy_t, DerivedTypeExpr) and isinstance(actual_t, DerivedTypeExpr):
        if dummy_t.type_id == actual_t.type_id:
            return True
        if dummy_t.polymorphic:
            return any(
                anc_dt.type_id == dummy_t.type_id
                for _ag, anc_dt in builder.derived_type_ancestors(actual_t.type_id, guard)
            )
        return False
    if isinstance(dummy_t, IntrinsicTypeExpr) and isinstance(actual_t, IntrinsicTypeExpr):
        if dummy_t.category is not actual_t.category:
            return False
        if actual_file_id is not None and dummy_file_id is not None:
            a_fo = builder.file_compile_options(actual_file_id)
            d_fo = builder.file_compile_options(dummy_file_id)
            return effective_width(actual_t, a_fo.int_width, a_fo.real_width) == effective_width(
                dummy_t, d_fo.int_width, d_fo.real_width
            )
        return True
    return False

def _resolve_tbp_target(
    state: SemanticSolveState,
    scope_id: ScopeID,
    guard: GuardID,
    dt_rec: CollectedDerivedTypeRecord,
    binding: CollectedTypeBindingRecord,
    arg_facts: Sequence[tuple[str | None, Any, int]],
    *,
    receiver_type_id: TypeID | None = None,
    expected_pass_idx: int | None = None,
    arg_nodes: Sequence[NodeID | None] | None = None,
) -> tuple[CollectedTypeBindingRecord, CollectedDerivedTypeRecord, CollectedUnitRecord | None, CollectedInterfaceProcedure | None] | None:
    builder = state.builder
    arena = state.arena
    resolved_refs = state.resolved_refs
    decls_by_key = state.decls_by_key
    entity_type_gvs = state.entity_type_gvs
    _entity_rank_under_guard = state.entity_rank_under_guard
    lookup_tid = receiver_type_id or dt_rec.type_id
    if binding.generics:
        _default_true_memo: dict[GuardID, bool] = {}

        def _guard_default_true(gid: GuardID) -> bool:
            stack: list[tuple[GuardID, bool]] = [(gid, False)]
            while stack:
                node, ready = stack.pop()
                if node in _default_true_memo:
                    continue
                tag = node.tag
                if tag == "bool":
                    _default_true_memo[node] = bool(node.expression_key[1])
                    continue
                if tag == "atom":
                    _default_true_memo[node] = False
                    continue
                if tag not in ("not", "and", "or"):
                    _default_true_memo[node] = True
                    continue
                if not ready:
                    stack.append((node, True))
                    for child in node.children:
                        if child not in _default_true_memo:
                            stack.append((child, False))
                    continue
                if tag == "not":
                    _default_true_memo[node] = (
                        bool(node.children) and not _default_true_memo[node.children[0]]
                    )
                elif tag == "and":
                    _default_true_memo[node] = all(
                        _default_true_memo[c] for c in node.children
                    )
                else:
                    _default_true_memo[node] = any(
                        _default_true_memo[c] for c in node.children
                    )
            return _default_true_memo[gid]

        best_tbp: tuple[
            tuple[int, int, int],
            tuple[CollectedTypeBindingRecord, CollectedDerivedTypeRecord, CollectedUnitRecord | None, CollectedInterfaceProcedure | None],
        ] | None = None
        generic_guard_map = dict(binding.generic_guards) if binding.generic_guards else {}
        for spec_name in binding.generics:
            gen_member_guard = generic_guard_map.get(spec_name, guard)
            query_guard = arena.and_(guard, gen_member_guard)
            if arena.satisfiable(query_guard) is Proof.NO:
                continue
            spec_res = builder.resolve_type_binding(lookup_tid, spec_name, query_guard)
            if spec_res is None:
                continue
            spec_b, spec_dt = spec_res
            spec_guard = arena.and_(query_guard, spec_b.guard)
            if arena.satisfiable(spec_guard) is Proof.NO:
                continue
            spec_lookup_name = (
                spec_b.iface
                if spec_b.deferred and spec_b.iface
                else (spec_b.target or spec_b.name)
            )
            u, ip = _resolve_proc_in_dt_scope(
                state, scope_id, spec_dt, spec_lookup_name, deferred=spec_b.deferred
            )
            if u is None and ip is None:
                continue
            pidx = _passed_dummy_index(spec_b, u, ip)
            if expected_pass_idx is not None and (spec_b.nopass or pidx != expected_pass_idx):
                continue
            all_dummies = u.dummy_names if u is not None else ip.param_names  # type: ignore[union-attr]
            spec_is_elem = u.is_elemental if u is not None else ip.is_elemental  # type: ignore[union-attr]
            non_passed_dummies = [
                dn for di, dn in enumerate(all_dummies) if pidx is None or di != pidx
            ]
            if len(non_passed_dummies) < len(arg_facts):
                continue
            bound_slots: dict[int, tuple[Any, int]] = {}
            bound_gvs: dict[int, Any] = {}
            pos_idx = 0
            saw_kw = False
            match_ok = True
            for arg_i, (kw, at, ar) in enumerate(arg_facts):
                arg_nid_i = arg_nodes[arg_i] if arg_nodes is not None and arg_i < len(arg_nodes) else None
                arg_se_i = builder.solved_expr(arg_nid_i) if arg_nid_i is not None else None
                arg_gv_i = arg_se_i.guarded_type if arg_se_i is not None else None
                if arg_gv_i is None and arg_nid_i is not None and not isinstance(at, ProcedureActualType):
                    arg_ref_i = builder.ref_id_for_node(arg_nid_i)
                    arg_bref_i = resolved_refs.get(arg_ref_i) if arg_ref_i is not None else None
                    if arg_bref_i is not None and any(
                        not isinstance(tc.value, NoTypeExpr) for tc in arg_bref_i.value_type.cases
                    ):
                        arg_gv_i = arg_bref_i.value_type
                if kw is None:
                    if saw_kw or pos_idx >= len(non_passed_dummies):
                        match_ok = False
                        break
                    bound_slots[pos_idx] = (at, ar)
                    if arg_gv_i is not None:
                        bound_gvs[pos_idx] = arg_gv_i
                    pos_idx += 1
                else:
                    saw_kw = True
                    klow = kw.lower()
                    try:
                        k_i = non_passed_dummies.index(klow)
                    except ValueError:
                        match_ok = False
                        break
                    if k_i in bound_slots:
                        match_ok = False
                        break
                    bound_slots[k_i] = (at, ar)
                    if arg_gv_i is not None:
                        bound_gvs[k_i] = arg_gv_i
            if not match_ok:
                continue
            ok = True
            spec_full_cov = True
            spec_default_cov = _guard_default_true(spec_guard)
            for s_i, dn in enumerate(non_passed_dummies):
                if u is not None:
                    darms = decls_by_key.get((u.unit_scope, dn), ())
                    if not darms:
                        ok = False
                        break
                    if s_i not in bound_slots:
                        if not any(a.is_optional for a in darms):
                            ok = False
                            break
                        continue
                    at, ar = bound_slots[s_i]
                    dt_gv = entity_type_gvs.get(darms[0].entity_id)
                    dt_candidates: list[tuple[GuardID, Any]] = (
                        [
                            (c.guard, c.value)
                            for c in dt_gv.cases
                            if arena.satisfiable(arena.and_(spec_guard, c.guard)) is not Proof.NO
                        ]
                        if dt_gv is not None
                        else []
                    )
                    dum_is_proc = (
                        darms[0].entity_id.kind is EntityKind.PROCEDURE
                        or any(a.is_procedure or a.is_external for a in darms)
                    )
                    dr = _entity_rank_under_guard(darms[0].entity_id, guard)
                    dummy_fid = darms[0].entity_id.scope.file_id
                else:
                    assert ip is not None
                    if s_i not in bound_slots:
                        if "OPTIONAL" not in ip.param_attrs.get(dn, ()):
                            ok = False
                            break
                        continue
                    at, ar = bound_slots[s_i]
                    dt_v = interface_type_str_to_expr(
                        ip.param_types.get(dn, ""),
                        ip.param_lengths.get(dn, 0),
                        builder=builder,
                        scope_id=ip.scope_id,
                        guard=guard,
                        iface_uses=ip.uses,
                    )
                    dt_candidates = [(spec_guard, dt_v)] if dt_v is not None else []
                    dum_is_proc = (
                        "EXTERNAL" in ip.param_attrs.get(dn, ())
                        or any(pa.upper().startswith("PROCEDURE") for pa in ip.param_attrs.get(dn, ()))
                    )
                    dr = ip.param_ranks.get(dn, 0)
                    dummy_fid = ip.scope_id.file_id
                at_gv_s = bound_gvs.get(s_i)
                at_candidates: list[tuple[GuardID, Any]] = (
                    [
                        (c.guard, c.value)
                        for c in at_gv_s.cases
                        if not isinstance(c.value, NoTypeExpr)
                        and arena.satisfiable(arena.and_(spec_guard, c.guard)) is not Proof.NO
                    ]
                    if at_gv_s is not None and at_gv_s.cases
                    else [(spec_guard, at)]
                )
                if not at_candidates:
                    at_candidates = [(spec_guard, at)]
                matched_guards = [
                    arena.and_(spec_guard, at_g, dt_g)
                    for at_g, at_v in at_candidates
                    for dt_g, dt_v in (dt_candidates or ((spec_guard, None),))
                    if arena.satisfiable(arena.and_(spec_guard, at_g, dt_g)) is not Proof.NO
                    and _types_match_dummy(state, 
                        arena.and_(spec_guard, at_g, dt_g),
                        at_v,
                        ar,
                        dt_v,
                        dr,
                        dum_is_proc,
                        actual_file_id=scope_id.file_id,
                        dummy_file_id=dummy_fid,
                        allow_elemental=spec_is_elem,
                    )
                ]
                if (not dt_candidates and not dum_is_proc) or not matched_guards:
                    ok = False
                    break
                if arena.satisfiable(arena.and_(spec_guard, arena.not_(arena.or_(*matched_guards)))) is not Proof.NO:
                    spec_full_cov = False
                if not any(_guard_default_true(mg) for mg in matched_guards):
                    spec_default_cov = False
            if ok:
                score = (
                    0 if not spec_is_elem else 1,
                    0 if spec_default_cov else 1,
                    0 if spec_full_cov else 1,
                )
                if score == (0, 0, 0):
                    return spec_b, spec_dt, u, ip
                if best_tbp is None or score < best_tbp[0]:
                    best_tbp = (score, (spec_b, spec_dt, u, ip))
        return best_tbp[1] if best_tbp is not None else None
    proc_lookup_name = (
        binding.iface
        if binding.deferred and binding.iface
        else (binding.target or binding.name)
    )
    u, ip = _resolve_proc_in_dt_scope(
        state, scope_id, dt_rec, proc_lookup_name, deferred=binding.deferred
    )
    return binding, dt_rec, u, ip

def _resolve_defined_op_or_assign(
    state: SemanticSolveState,
    scope_id: ScopeID,
    guard: GuardID,
    gen_name: str,
    operands: list[tuple[NodeID, TypeExpr, int]],
) -> tuple[CollectedUnitRecord | None, CollectedInterfaceProcedure | None, CollectedTypeBindingRecord | None, CollectedDerivedTypeRecord | None, int | None, str] | None:
    builder = state.builder
    entity_type_gvs = state.entity_type_gvs
    _entity_rank_under_guard = state.entity_rank_under_guard
    evaluator = state.evaluator
    gen_facts = [(None, ot, orank) for _nid, ot, orank in operands]
    gm = builder.resolve_generic_specific(
        scope_id, gen_name, gen_facts, gen_name == "assignment(=)", guard,
        entity_type_gvs=entity_type_gvs, entity_shapes=evaluator.entity_shapes,
    )
    if gm is not None:
        return gm[1], gm[2], None, None, None, gm[0]
    for idx_op, (_nid, ot, _orank) in enumerate(operands):
        if isinstance(ot, DerivedTypeExpr):
            tb = builder.resolve_type_binding(ot.type_id, gen_name, guard)
            if tb is not None:
                tb_b, tb_dt = tb
                other_facts = [
                    (None, ot2, or2) for j, (_n2, ot2, or2) in enumerate(operands) if j != idx_op
                ]
                res_tb = _resolve_tbp_target(
                    state, scope_id, guard, tb_dt, tb_b, other_facts,
                    receiver_type_id=ot.type_id,
                    expected_pass_idx=idx_op,
                )
                if res_tb is not None:
                    sp_b, sp_dt, u, ip = res_tb
                    return u, ip, sp_b, sp_dt, idx_op, ""
    return None
