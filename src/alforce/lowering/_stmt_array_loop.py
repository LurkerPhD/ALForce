"""Scalarized loop lowering for safe 1-D element-wise array-section assignments."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from alforce.abi.names import (
    for_each_1d_fn_name,
    open_section_arg,
    range_type_name,
    sec_elided_name,
    sec_from_fn_name,
    sec_upto_fn_name,
    slice_span_1d_fn_name,
)
from alforce.cpp_ir.cpp_types import CppFundamentalType, CppPointerType
from alforce.cpp_ir.expressions import (
    CppBinaryOp,
    CppExpression,
    CppFunctionCall,
    CppLambdaExpr,
    CppLiteral,
    CppMemberAccess,
    CppParenExpr,
    CppSubscript,
    CppUnaryOp,
    CppVariableRef,
)
from alforce.cpp_ir.nodes import (
    CppCompound,
    CppExprStmt,
    CppIf,
    CppStatement,
    CppVarDecl,
)
from alforce.hir.bound_program import BoundProgram
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import (
    source_array_subscripts,
    source_field,
    source_scalar_str,
    source_single_field,
)
from alforce.hir.semantic_plans import NoStorage, StorageLifetime
from alforce.hir.semantic_values import (
    EntityID,
    EntityKind,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    ReferenceID,
    Role,
)
from alforce.hir.source_model import (
    ExpressionActual,
    NoActualKeyword,
    SourceActual,
    SourceChild,
    SourceScalarValue,
    SourceSequenceValue,
)
from alforce.lowering._expr_helpers import _BINARY_OP_MAP, _UNARY_OP_MAP
from alforce.lowering.bound_array import cray_pointee_info
from alforce.lowering.bound_guards import expr_rank_in_domain, expr_type_in_domain

_ALLOWED_BIN_OPS: frozenset[str] = frozenset({"+", "-", "*", "/"})
_ALLOWED_UNARY_OPS: frozenset[str] = frozenset({"+", "-"})


@dataclass(frozen=True)
class _SliceSpecKey:
    """Structural equality key for a pure subscript/slice expression list."""

    base_key: object
    items: tuple[tuple[bool, object], ...]


@dataclass
class _PlanState:
    program: BoundProgram
    arena: GuardArena
    guard: GuardID
    int_width: int
    real_width: int
    local_vars: Mapping[str, str] | None
    assoc_entities: frozenset[str]
    lower_expr: Callable[[NodeID, bool], CppExpression]
    lhs_eid: EntityID
    lhs_key: _SliceSpecKey
    lhs_is_dummy: bool
    slice_vars: dict[_SliceSpecKey, str]
    slice_decls: list[tuple[str, NodeID, CppExpression | None]]
    scalar_decls: list[tuple[str, NodeID]]
    rhs_slice_count: int = 0
    needs_fallback: bool = False


def _node_tag(program: BoundProgram, nid: NodeID) -> str:
    sp = program.node(nid).syntax.source.node_id.structural_path
    return str(sp[1]) if len(sp) > 1 else ""


def _is_numeric_scalar_type(program: BoundProgram, nid: NodeID) -> bool:
    t = expr_type_in_domain(program, nid)
    return isinstance(t, IntrinsicTypeExpr) and t.category in (
        IntrinsicCategory.REAL,
        IntrinsicCategory.INTEGER,
    )


def _single_live_entity(
    program: BoundProgram,
    arena: GuardArena,
    guard: GuardID,
    nid: NodeID,
) -> EntityID | None:
    bn = program.node(nid)
    if not isinstance(bn.records, tuple):
        return None
    r_id = next((r for r in bn.records if isinstance(r, ReferenceID)), None)
    if r_id is None:
        return None
    live: list[EntityID] = []
    for tc in program.reference(r_id).targets.cases:
        if arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO:
            live.append(tc.value)
    if len(live) != 1:
        return None
    return live[0]


def _single_live_role(
    program: BoundProgram,
    arena: GuardArena,
    guard: GuardID,
    eid: EntityID,
) -> Role | None:
    if not program.has_entity(eid):
        return None
    decls = program.entity(eid).declarations
    if not decls:
        return None
    live: list[Role] = []
    for decl in decls:
        for rc in decl.role.cases:
            if arena.satisfiable(arena.and_(guard, rc.guard)) is not Proof.NO:
                live.append(rc.value)
    if not live:
        return None
    first = live[0]
    if any(r != first for r in live[1:]):
        return None
    return first


def _has_alias_storage(
    program: BoundProgram,
    arena: GuardArena,
    guard: GuardID,
    eid: EntityID,
) -> bool:
    if not program.has_entity(eid):
        return True
    decls = program.entity(eid).declarations
    if not decls:
        return True
    for decl in decls:
        for sc in decl.storage.cases:
            if arena.satisfiable(arena.and_(guard, sc.guard)) is Proof.NO:
                continue
            if isinstance(sc.value, NoStorage):
                continue
            plan = program.storage_plan_or_none(sc.value)
            if plan is None:
                return True
            if plan.lifetime in (StorageLifetime.COMMON, StorageLifetime.ENTRY_SHARED):
                return True
            if len(plan.members) > 1:
                return True
    return False


def _is_non_aliasing_entity(
    program: BoundProgram,
    arena: GuardArena,
    guard: GuardID,
    eid: EntityID,
    *,
    is_lhs: bool,
    allow_dummy_lhs: bool = False,
    forbid_dummy_rhs: bool = False,
) -> bool:
    role = _single_live_role(program, arena, guard, eid)
    if role is None:
        return False
    if role.pointer or role.volatile or role.asynchronous or role.component:
        return False
    if is_lhs:
        if role.target or role.parameter or role.optional:
            return False
        if role.dummy:
            if not allow_dummy_lhs or role.allocatable:
                return False
        elif _has_alias_storage(program, arena, guard, eid):
            return False
    else:
        if role.optional:
            return False
        if role.dummy:
            if forbid_dummy_rhs:
                return False
        elif role.target or _has_alias_storage(program, arena, guard, eid):
            return False
    if cray_pointee_info(program, eid) is not None:
        return False
    return True


def _is_pure_member_base(expr: CppExpression | None) -> bool:
    """True if *expr* is a side-effect-free variable or unindexed member-access chain."""
    if isinstance(expr, CppVariableRef):
        return True
    if isinstance(expr, CppMemberAccess) and not expr.indices:
        return _is_pure_member_base(expr.target)
    return False


def _is_pure_expr_key(
    program: BoundProgram,
    arena: GuardArena,
    guard: GuardID,
    nid: NodeID,
) -> tuple[bool, object]:
    """Return ``(is_pure, structural_key)`` for an expression without side effects."""
    if program.call_plan_for_node(nid) is not None:
        return False, None
    tag = _node_tag(program, nid)
    syn = program.node(nid).syntax.source
    if tag == "Literal":
        val_f = source_single_field(syn, "value")
        lit_v = val_f.value if isinstance(val_f, SourceScalarValue) else None
        lit_t = source_scalar_str(syn, "lit_type").strip().upper()
        return True, ("lit", lit_t, lit_v)
    if tag == "Identifier":
        eid = _single_live_entity(program, arena, guard, nid)
        if eid is None:
            return False, None
        return True, ("id", eid)
    if tag == "UnaryOp":
        op = source_scalar_str(syn, "op").strip().upper()
        if op not in _ALLOWED_UNARY_OPS:
            return False, None
        of = source_single_field(syn, "operand")
        if not isinstance(of, SourceChild):
            return False, None
        ok, sub = _is_pure_expr_key(program, arena, guard, of.node_id)
        return (True, ("u", _UNARY_OP_MAP[op], sub)) if ok else (False, None)
    if tag == "BinaryOp":
        op = source_scalar_str(syn, "op").strip().upper()
        if op not in _ALLOWED_BIN_OPS:
            return False, None
        lf = source_single_field(syn, "left")
        rf = source_single_field(syn, "right")
        if not isinstance(lf, SourceChild) or not isinstance(rf, SourceChild):
            return False, None
        lok, lsub = _is_pure_expr_key(program, arena, guard, lf.node_id)
        if not lok:
            return False, None
        rok, rsub = _is_pure_expr_key(program, arena, guard, rf.node_id)
        return (True, ("b", _BINARY_OP_MAP[op], lsub, rsub)) if rok else (False, None)
    if tag == "ArrayRef" and expr_rank_in_domain(program, nid) == 0:
        eid = _single_live_entity(program, arena, guard, nid)
        if eid is None or eid.kind is not EntityKind.DATA:
            return False, None
        arr_parts = source_array_subscripts(syn)
        if arr_parts is None:
            return False, None
        _arr_name, subs = arr_parts
        sub_keys: list[object] = []
        for sub in subs:
            if sub.is_range or sub.expr_node is None or expr_rank_in_domain(program, sub.expr_node) != 0:
                return False, None
            sok, sk = _is_pure_expr_key(program, arena, guard, sub.expr_node)
            if not sok:
                return False, None
            sub_keys.append(sk)
        return True, ("aref", eid, tuple(sub_keys))
    if tag == "FunctionCall" and expr_rank_in_domain(program, nid) == 0:
        if (
            program.intrinsic_plan_for_node(nid) is not None
            or program.stmt_func_plan_for_node(nid) is not None
        ):
            return False, None
        eid = _single_live_entity(program, arena, guard, nid)
        if eid is None or eid.kind is not EntityKind.DATA:
            return False, None
        act_items = source_field(syn, "actuals")
        raw_acts: list[object] = []
        for it in act_items:
            if isinstance(it, SourceSequenceValue):
                raw_acts.extend(it.items)
            else:
                raw_acts.append(it)
        if not raw_acts:
            return False, None
        act_keys: list[object] = []
        for act in raw_acts:
            if not isinstance(act, SourceActual) or not isinstance(act.keyword, NoActualKeyword):
                return False, None
            if not isinstance(act.value, ExpressionActual):
                return False, None
            sub_nid = act.value.expression_node
            if expr_rank_in_domain(program, sub_nid) != 0:
                return False, None
            sok, sk = _is_pure_expr_key(program, arena, guard, sub_nid)
            if not sok:
                return False, None
            act_keys.append(sk)
        return True, ("aref", eid, tuple(act_keys))
    return False, None


def _is_pure_scalar_expr(
    program: BoundProgram,
    arena: GuardArena,
    guard: GuardID,
    nid: NodeID,
) -> bool:
    if expr_rank_in_domain(program, nid) != 0 or not _is_numeric_scalar_type(program, nid):
        return False
    ok, _ = _is_pure_expr_key(program, arena, guard, nid)
    return ok


def _parse_1d_slice_subscripts(
    program: BoundProgram,
    arena: GuardArena,
    guard: GuardID,
    int_width: int,
    subs: tuple[object, ...],
) -> tuple[tuple[bool, object], ...] | None:
    range_count = 0
    key_items: list[tuple[bool, object]] = []
    for sub in subs:
        if sub.is_range:  # type: ignore[attr-defined]
            range_count += 1
            if int_width == 8 and (
                sub.lower_node is not None  # type: ignore[attr-defined]
                or sub.upper_node is not None  # type: ignore[attr-defined]
                or sub.step_node is not None  # type: ignore[attr-defined]
            ):
                return None
            parts: list[object] = []
            for bnid in (sub.lower_node, sub.upper_node, sub.step_node):  # type: ignore[attr-defined]
                if bnid is None:
                    parts.append(None)
                else:
                    ok, k = _is_pure_expr_key(program, arena, guard, bnid)
                    if not ok:
                        return None
                    parts.append(k)
            key_items.append((True, tuple(parts)))
        else:
            if sub.expr_node is None or expr_rank_in_domain(program, sub.expr_node) != 0:  # type: ignore[attr-defined]
                return None
            ok, k = _is_pure_expr_key(program, arena, guard, sub.expr_node)  # type: ignore[attr-defined]
            if not ok:
                return None
            key_items.append((False, k))
    if range_count != 1:
        return None
    return tuple(key_items)


def _parse_1d_slice_node(
    program: BoundProgram,
    arena: GuardArena,
    guard: GuardID,
    int_width: int,
    assoc_entities: frozenset[str],
    nid: NodeID,
    *,
    is_lhs: bool,
    lower_expr: Callable[[NodeID, bool], CppExpression] | None = None,
    lhs_is_dummy: bool = False,
    lhs_eid: EntityID | None = None,
) -> tuple[EntityID | None, _SliceSpecKey, CppExpression | None, bool] | None:
    tag = _node_tag(program, nid)
    if tag == "Identifier":
        if expr_rank_in_domain(program, nid) != 1 or not _is_numeric_scalar_type(program, nid):
            return None
        syn = program.node(nid).syntax.source
        id_arr_name = source_scalar_str(syn, "name").strip()
        if not id_arr_name or id_arr_name.lower() in assoc_entities:
            return None
        eid = _single_live_entity(program, arena, guard, nid)
        if eid is None:
            return None
        role = _single_live_role(program, arena, guard, eid)
        if role is None:
            return None
        # Never bypass F2003 auto-reallocation on whole-array ALLOCATABLE LHS.
        if is_lhs and role.allocatable:
            return None
        forbid_dummy_rhs = lhs_is_dummy and (eid != lhs_eid)
        if not _is_non_aliasing_entity(
            program,
            arena,
            guard,
            eid,
            is_lhs=is_lhs,
            allow_dummy_lhs=True,
            forbid_dummy_rhs=forbid_dummy_rhs,
        ):
            return None
        needs_fb = bool(role.dummy or role.allocatable)
        return (
            eid,
            _SliceSpecKey(base_key=("eid", eid), items=((True, (None, None, None)),)),
            None,
            needs_fb,
        )
    if tag != "ArrayRef" and (is_lhs or tag != "MemberArrayRef"):
        return None
    if expr_rank_in_domain(program, nid) != 1:
        return None
    if not _is_numeric_scalar_type(program, nid):
        return None
    syn = program.node(nid).syntax.source
    arr_parts = source_array_subscripts(syn)
    if arr_parts is None:
        return None
    arr_name, subs = arr_parts
    if arr_name is None or arr_name.strip().lower() in assoc_entities:
        return None
    items = _parse_1d_slice_subscripts(program, arena, guard, int_width, subs)
    if items is None:
        return None
    if tag == "MemberArrayRef":
        if lhs_is_dummy or lower_expr is None:
            return None
        lowered = lower_expr(nid, False)
        if (
            not isinstance(lowered, CppMemberAccess)
            or not lowered.is_section
            or not _is_pure_member_base(lowered.target)
        ):
            return None
        base_expr = CppMemberAccess(
            target=lowered.target,
            member=lowered.member,
            via_pointer=lowered.via_pointer,
        )
        return None, _SliceSpecKey(base_key=("member", base_expr.render()), items=items), base_expr, True
    eid = _single_live_entity(program, arena, guard, nid)
    if eid is None:
        return None
    forbid_dummy_rhs = lhs_is_dummy and (eid != lhs_eid)
    if not _is_non_aliasing_entity(
        program,
        arena,
        guard,
        eid,
        is_lhs=is_lhs,
        allow_dummy_lhs=True,
        forbid_dummy_rhs=forbid_dummy_rhs,
    ):
        return None
    role = _single_live_role(program, arena, guard, eid)
    needs_fb = bool(role is not None and (role.dummy or role.allocatable))
    return eid, _SliceSpecKey(base_key=("eid", eid), items=items), None, needs_fb


def _build_span_call(
    state: _PlanState,
    nid: NodeID,
    *,
    is_lhs: bool,
    base_override: CppExpression | None = None,
) -> CppExpression:
    syn = state.program.node(nid).syntax.source
    tag = _node_tag(state.program, nid)
    if tag == "Identifier":
        eid = _single_live_entity(state.program, state.arena, state.guard, nid)
        assert eid is not None
        np = state.program.single_name_for(eid)
        safe_name = np.emitted_name
        from alforce.lowering.bound_expr import local_mod_param_array_eids

        is_local_mpa = bool(np.module_name) and eid in local_mod_param_array_eids(state.program)
        mod_name = "" if is_local_mpa else np.module_name
        id_arr_name = source_scalar_str(syn, "name").strip()
        raw_base = safe_name if (mod_name or is_local_mpa) else (id_arr_name or safe_name)
        base_ref: CppExpression = CppVariableRef(name=raw_base, safe_name=safe_name, module_name=mod_name)
        return CppFunctionCall(
            name=slice_span_1d_fn_name(),
            args=[base_ref, CppVariableRef(name=open_section_arg(None, None))],
            is_intrinsic=True,
        )
    arr_parts = source_array_subscripts(syn)
    assert arr_parts is not None
    arr_name, subs = arr_parts
    if base_override is not None:
        base_ref = base_override
    else:
        eid = _single_live_entity(state.program, state.arena, state.guard, nid)
        assert eid is not None
        np = state.program.single_name_for(eid)
        safe_name = np.emitted_name
        from alforce.lowering.bound_expr import local_mod_param_array_eids

        is_local_mpa = bool(np.module_name) and eid in local_mod_param_array_eids(state.program)
        mod_name = "" if is_local_mpa else np.module_name
        raw_base = safe_name if (mod_name or is_local_mpa) else (arr_name or safe_name)
        base_ref = CppVariableRef(name=raw_base, safe_name=safe_name, module_name=mod_name)
    args: list[CppExpression] = [base_ref]
    for sub in subs:
        if not sub.is_range:
            assert sub.expr_node is not None
            args.append(state.lower_expr(sub.expr_node, False))
        elif sub.lower_node is None and sub.upper_node is None and sub.step_node is None:
            args.append(CppVariableRef(name=open_section_arg(None, None)))
        elif sub.lower_node is None and sub.upper_node is not None and sub.step_node is None:
            args.append(
                CppFunctionCall(
                    name=sec_upto_fn_name(),
                    args=[state.lower_expr(sub.upper_node, False)],
                    is_intrinsic=True,
                )
            )
        elif sub.lower_node is not None and sub.upper_node is None and sub.step_node is None:
            args.append(
                CppFunctionCall(
                    name=sec_from_fn_name(),
                    args=[state.lower_expr(sub.lower_node, False)],
                    is_intrinsic=True,
                )
            )
        else:
            lo_e: CppExpression = (
                state.lower_expr(sub.lower_node, False)
                if sub.lower_node is not None
                else CppVariableRef(name=sec_elided_name())
            )
            hi_e: CppExpression = (
                state.lower_expr(sub.upper_node, False)
                if sub.upper_node is not None
                else CppVariableRef(name=sec_elided_name())
            )
            r_args = [lo_e, hi_e]
            if sub.step_node is not None:
                r_args.append(state.lower_expr(sub.step_node, False))
            args.append(CppFunctionCall(name=range_type_name(), args=r_args, is_intrinsic=True))
    _ = is_lhs
    return CppFunctionCall(name=slice_span_1d_fn_name(), args=args, is_intrinsic=True)


def _build_rhs_elem_expr(
    state: _PlanState,
    nid: NodeID,
    idx_var: CppExpression,
    all_unit_step: bool,
) -> CppExpression | None:
    if state.program.call_plan_for_node(nid) is not None:
        return None
    rank = expr_rank_in_domain(state.program, nid)
    if rank == 0:
        if not _is_pure_scalar_expr(state.program, state.arena, state.guard, nid):
            return None
        sc_name = f"_f2c_sc{len(state.scalar_decls)}"
        state.scalar_decls.append((sc_name, nid))
        return CppVariableRef(name=sc_name)

    tag = _node_tag(state.program, nid)
    syn = state.program.node(nid).syntax.source
    if tag in ("ArrayRef", "MemberArrayRef", "Identifier"):
        parsed = _parse_1d_slice_node(
            state.program,
            state.arena,
            state.guard,
            state.int_width,
            state.assoc_entities,
            nid,
            is_lhs=False,
            lower_expr=state.lower_expr,
            lhs_is_dummy=state.lhs_is_dummy,
            lhs_eid=state.lhs_eid,
        )
        if parsed is None:
            return None
        eid, key, base_override, needs_fb = parsed
        if eid is not None and eid == state.lhs_eid and key != state.lhs_key:
            return None
        if needs_fb:
            state.needs_fallback = True
        state.rhs_slice_count += 1
        if key in state.slice_vars:
            span_idx = state.slice_vars[key]
            if span_idx == "l0":
                ptr_e: CppExpression = CppVariableRef(name="_f2c_p0")
                idx_e: CppExpression = (
                    idx_var
                    if all_unit_step
                    else CppBinaryOp(left=idx_var, op=" * ", right=CppVariableRef(name="_f2c_st0"))
                )
                return CppSubscript(target=ptr_e, index=idx_e)
            r_idx_e: CppExpression = (
                idx_var
                if all_unit_step
                else CppBinaryOp(
                    left=idx_var, op=" * ", right=CppVariableRef(name=f"_f2c_sq{span_idx}")
                )
            )
            return CppSubscript(target=CppVariableRef(name=f"_f2c_q{span_idx}"), index=r_idx_e)
        r_idx = str(len(state.slice_decls))
        state.slice_vars[key] = r_idx
        state.slice_decls.append((r_idx, nid, base_override))
        r_idx_e = (
            idx_var
            if all_unit_step
            else CppBinaryOp(
                left=idx_var, op=" * ", right=CppVariableRef(name=f"_f2c_sq{r_idx}")
            )
        )
        return CppSubscript(target=CppVariableRef(name=f"_f2c_q{r_idx}"), index=r_idx_e)
    if tag == "UnaryOp":
        op = source_scalar_str(syn, "op").strip().upper()
        if op not in _ALLOWED_UNARY_OPS:
            return None
        of = source_single_field(syn, "operand")
        if not isinstance(of, SourceChild):
            return None
        inner = _build_rhs_elem_expr(state, of.node_id, idx_var, all_unit_step)
        if inner is None:
            return None
        return CppParenExpr(inner=CppUnaryOp(op=_UNARY_OP_MAP[op], operand=inner))
    if tag == "BinaryOp":
        op = source_scalar_str(syn, "op").strip().upper()
        if op not in _ALLOWED_BIN_OPS:
            return None
        lf = source_single_field(syn, "left")
        rf = source_single_field(syn, "right")
        if not isinstance(lf, SourceChild) or not isinstance(rf, SourceChild):
            return None
        le = _build_rhs_elem_expr(state, lf.node_id, idx_var, all_unit_step)
        if le is None:
            return None
        re = _build_rhs_elem_expr(state, rf.node_id, idx_var, all_unit_step)
        if re is None:
            return None
        return CppParenExpr(inner=CppBinaryOp(left=le, op=_BINARY_OP_MAP[op], right=re))
    return None


def try_lower_1d_slice_assign(
    program: BoundProgram,
    arena: GuardArena,
    guard: GuardID,
    tgt_nid: NodeID,
    val_nid: NodeID,
    *,
    int_width: int,
    real_width: int,
    local_vars: Mapping[str, str] | None,
    assoc_entities: frozenset[str],
    lower_expr: Callable[[NodeID, bool], CppExpression],
) -> list[CppStatement] | None:
    """Lower a safe 1-D numeric slice element-wise assignment to a scalarized loop."""
    lhs_parsed = _parse_1d_slice_node(
        program, arena, guard, int_width, assoc_entities, tgt_nid, is_lhs=True
    )
    if lhs_parsed is None:
        return None
    lhs_eid, lhs_key, _lhs_base, lhs_fb = lhs_parsed
    assert lhs_eid is not None
    if expr_rank_in_domain(program, val_nid) != 1:
        return None
    lhs_role = _single_live_role(program, arena, guard, lhs_eid)
    lhs_is_dummy = bool(lhs_role is not None and lhs_role.dummy)

    idx_var = CppVariableRef(name="_f2c_i")
    unit_state = _PlanState(
        program=program,
        arena=arena,
        guard=guard,
        int_width=int_width,
        real_width=real_width,
        local_vars=local_vars,
        assoc_entities=assoc_entities,
        lower_expr=lower_expr,
        lhs_eid=lhs_eid,
        lhs_key=lhs_key,
        lhs_is_dummy=lhs_is_dummy,
        slice_vars={lhs_key: "l0"},
        slice_decls=[],
        scalar_decls=[],
        needs_fallback=lhs_fb,
    )
    rhs_unit = _build_rhs_elem_expr(unit_state, val_nid, idx_var, True)
    if rhs_unit is None or unit_state.rhs_slice_count == 0:
        return None

    strided_state = _PlanState(
        program=program,
        arena=arena,
        guard=guard,
        int_width=int_width,
        real_width=real_width,
        local_vars=local_vars,
        assoc_entities=assoc_entities,
        lower_expr=lower_expr,
        lhs_eid=lhs_eid,
        lhs_key=lhs_key,
        lhs_is_dummy=lhs_is_dummy,
        slice_vars={lhs_key: "l0"},
        slice_decls=[],
        scalar_decls=[],
        needs_fallback=lhs_fb,
    )
    rhs_strided = _build_rhs_elem_expr(strided_state, val_nid, idx_var, False)
    if rhs_strided is None:
        return None

    auto_t = CppFundamentalType("auto", 0)
    const_auto_t = CppFundamentalType("const auto", 0)
    auto_ptr_t = CppPointerType(pointee_type=auto_t)
    const_auto_ptr_t = CppPointerType(pointee_type=const_auto_t)

    stmts: list[CppStatement] = [
        CppVarDecl(
            name="_f2c_sl0",
            type=const_auto_t,
            init_expr=_build_span_call(unit_state, tgt_nid, is_lhs=True),
        )
    ]
    ok_cond: CppExpression = CppMemberAccess(
        target=CppVariableRef(name="_f2c_sl0"), member="ok"
    )
    for r_idx, r_nid, r_base in unit_state.slice_decls:
        sr_name = f"_f2c_sr{r_idx}"
        stmts.append(
            CppVarDecl(
                name=sr_name,
                type=const_auto_t,
                init_expr=_build_span_call(unit_state, r_nid, is_lhs=False, base_override=r_base),
            )
        )
        ok_cond = CppBinaryOp(
            left=ok_cond,
            op=" && ",
            right=CppMemberAccess(target=CppVariableRef(name=sr_name), member="ok"),
        )
    for sc_name, sc_nid in unit_state.scalar_decls:
        stmts.append(
            CppVarDecl(
                name=sc_name,
                type=const_auto_t,
                init_expr=lower_expr(sc_nid, False),
            )
        )

    inner_stmts: list[CppStatement] = [
        CppVarDecl(
            name="_f2c_n",
            type=const_auto_t,
            init_expr=CppMemberAccess(target=CppVariableRef(name="_f2c_sl0"), member="n"),
        ),
        CppVarDecl(
            name="_f2c_p0",
            type=auto_ptr_t,
            init_expr=CppMemberAccess(target=CppVariableRef(name="_f2c_sl0"), member="p"),
        ),
        CppVarDecl(
            name="_f2c_st0",
            type=const_auto_t,
            init_expr=CppMemberAccess(target=CppVariableRef(name="_f2c_sl0"), member="step"),
        ),
    ]
    all_unit_cond: CppExpression = CppBinaryOp(
        left=CppVariableRef(name="_f2c_st0"),
        op=" == ",
        right=CppLiteral(value="1", lit_type="INTEGER"),
    )
    for r_idx, _, _ in unit_state.slice_decls:
        sr_ref = CppVariableRef(name=f"_f2c_sr{r_idx}")
        inner_stmts.append(
            CppVarDecl(
                name=f"_f2c_q{r_idx}",
                type=const_auto_ptr_t,
                init_expr=CppMemberAccess(target=sr_ref, member="p"),
            )
        )
        inner_stmts.append(
            CppVarDecl(
                name=f"_f2c_sq{r_idx}",
                type=const_auto_t,
                init_expr=CppMemberAccess(target=sr_ref, member="step"),
            )
        )
        all_unit_cond = CppBinaryOp(
            left=all_unit_cond,
            op=" && ",
            right=CppBinaryOp(
                left=CppVariableRef(name=f"_f2c_sq{r_idx}"),
                op=" == ",
                right=CppLiteral(value="1", lit_type="INTEGER"),
            ),
        )

    n_ref = CppVariableRef(name="_f2c_n")
    unit_loop = CppExprStmt(
        expr_obj=CppFunctionCall(
            name=for_each_1d_fn_name(),
            args=[
                n_ref,
                CppLambdaExpr(
                    params=["ptrdiff_t _f2c_i"],
                    body=CppBinaryOp(
                        left=CppSubscript(target=CppVariableRef(name="_f2c_p0"), index=idx_var),
                        op=" = ",
                        right=rhs_unit,
                    ),
                ),
            ],
            is_intrinsic=True,
        )
    )
    strided_loop = CppExprStmt(
        expr_obj=CppFunctionCall(
            name=for_each_1d_fn_name(),
            args=[
                n_ref,
                CppLambdaExpr(
                    params=["ptrdiff_t _f2c_i"],
                    body=CppBinaryOp(
                        left=CppSubscript(
                            target=CppVariableRef(name="_f2c_p0"),
                            index=CppBinaryOp(
                                left=idx_var, op=" * ", right=CppVariableRef(name="_f2c_st0")
                            ),
                        ),
                        op=" = ",
                        right=rhs_strided,
                    ),
                ),
            ],
            is_intrinsic=True,
        )
    )
    inner_stmts.append(
        CppIf(
            cond_obj=all_unit_cond,
            then_body=[unit_loop],
            else_body=[strided_loop],
        )
    )
    else_fb: list[CppStatement] = []
    if unit_state.needs_fallback:
        else_fb = [
            CppExprStmt(
                expr_obj=CppBinaryOp(
                    left=lower_expr(tgt_nid, True),
                    op=" = ",
                    right=lower_expr(val_nid, False),
                )
            )
        ]
    stmts.append(CppIf(cond_obj=ok_cond, then_body=inner_stmts, else_body=else_fb))
    return [CppCompound(stmts=stmts)]
