"""Lower sealed external procedure plans to C++ ABI functions."""

from __future__ import annotations

from dataclasses import dataclass, replace
from collections.abc import Mapping
import re
from typing import Any

from alforce.lowering.bound_guards import guarded_case_value_or_none, uniform_guarded_value
from alforce.abi.calling import (ARRAY_RESULT_PARAM_NAME, hidden_len_param_name,
                             hidden_present_param_name, param_void_ptr_name,
                             result_var_name)
from alforce.abi.names import (alloc_char_dummy_args_macro_name, alloc_char_dummy_scope_type_name,
                               ptr_array_dummy_scope_type_name,
                               ptr_char_dummy_scope_type_name,
                           alloc_array_result_scope_type_name,
                           alloc_char_res_args_macro_name, alloc_char_result_scope_type_name,
                           array_dims_func_name, array_extent_type_name, array_view_func_name,
                           array_view_lb_func_name, as_char_array_fn_name, default_int_type_name,
                           desc_present_fn_name, farrs_view_type_name, poly_array_shaped_fn_name,
                           poly_array_type_name, proc_scope_type_name)
from alforce.cpp_ir.cpp_types import (CppFundamentalType, CppNamedType, CppPointerType,
                                      CppReferenceType, CppStringType, CppTemplateType, CppType,
                                      KIND_ALLOC_ARRAY_RESULT_SCOPE, KIND_PTR_ARRAY, KIND_PTR_ARRAY_DUMMY_SCOPE,
                                      is_ptr_array_descriptor_type)
from alforce.cpp_ir.emitter import emit_type
from alforce.cpp_ir.expressions import (CppBinaryOp, CppConditional, CppExpression, CppFunctionCall,
                                    CppInitializerList, CppLiteral, CppMethodCall, CppPtrDeref,
                                    CppStaticCast, CppTemplateInstantiation, CppUnaryOp, CppVariableRef)
from alforce.cpp_ir.nodes import (CppCompound, CppExprStmt, CppFunction, CppGoto, CppIf, CppLabel, CppParam,
                              CppPreprocDirective, CppPreprocessorChoice, CppPreprocessorParamArm,
                              CppReturn, CppStatement, CppVarDecl)
from alforce.hir.bound_program import BoundProgram
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import (is_assignment_shaped_data_stmt, source_field, source_scalar_bool,
                                      source_scalar_int, source_scalar_str, source_single_field)
from alforce.hir.semantic_plans import (AlternateReturnContinuation, BoundExpression, LinkageKind, NoBoundExpression, NoResult, NoShape, PassingKind,
                                    ProcedurePlan, ResultKind, ResultProtocol, ShapeForm,
                                    ShapeSpec, is_deferred_alloc_char_dummy)
from alforce.hir.semantic_values import (AssumedCharacterLength, EntityID, EntityKind,
                                     ExplicitCharacterLength, GuardID, IntegerLiteral, IntentMode,
                                     IntrinsicCategory, IntrinsicTypeExpr,
                                     NodeID, ReferenceID, ScopeKind,
                                     SpecificationCharacterLength)
from alforce.hir.source_model import SourceChild, SourceSyntaxClass, SourceUnitBodyPhase, SourceUnitBodySyntax
from alforce.lowering.bound_array import alloc_array_result_elem_and_rank, decl_cpp_type, explicit_kind_width, type_expr_to_cpp
from alforce.lowering.bound_context import OptionalBindings
from alforce.lowering.bound_expr import lower_bound_expr
from alforce.lowering.bound_stmt import (
    BoundLoweringState,
    collect_unit_labels,
    lower_bound_body_item,
    lower_bound_implicit_decls,
    lower_scope_data_initializations,
    lower_scope_storage_bindings,
)
from alforce.type_mapping import (ARR_TEMPLATE, array_result_data_name, arr_type_name,
                              bind_c_const_pointee, bind_c_interop_element_type, f2c_len_type_name,
                              fortran_char_type_name, fortran_descriptor_type_name,
                              fstring_type_name, fstring_view_type_name, fstrs_view_type_name)


def _slot_is_deferred_alloc_char_dummy(
    program: BoundProgram,
    arena: GuardArena,
    slot: object,
    guard: GuardID,
) -> bool:
    """Whether *slot* is a scalar deferred-length ALLOCATABLE CHARACTER dummy."""
    eid = getattr(slot, "dummy_entity", None)
    if not isinstance(eid, EntityID) or not program.has_entity(eid):
        return False
    decls = program.entity(eid).declarations
    if not decls:
        return False
    decl = decls[0]
    role = next(
        (rc.value for rc in decl.role.cases
         if arena.satisfiable(arena.and_(guard, rc.guard)) is not Proof.NO),
        None,
    )
    if role is None:
        return False
    if any(isinstance(sc.value, ShapeSpec) and sc.value.dimensions for sc in decl.shape.cases):
        return False
    for tc in decl.type.cases:
        if arena.satisfiable(arena.and_(guard, tc.guard)) is Proof.NO:
            continue
        if is_deferred_alloc_char_dummy(
            tc.value,
            allocatable=role.allocatable,
            pointer=role.pointer,
            optional=bool(getattr(slot, "optional", False)),
            by_value=getattr(slot, "representation", None) is PassingKind.BY_VALUE,
            bind_c=False,
        ):
            return True
    return False


def _char_length(typ: object, name: str) -> CppExpression:
    length = getattr(typ, 'character_length', None)
    if isinstance(length, ExplicitCharacterLength) and isinstance(length.expression, IntegerLiteral):
        return CppLiteral(value=str(length.expression.value))
    if isinstance(length, (AssumedCharacterLength, SpecificationCharacterLength)):
        return CppVariableRef(name=hidden_len_param_name(name))
    return CppLiteral(value='1')


def _array_dimensions(
    program: BoundProgram,
    shape: ShapeSpec,
    int_width: int,
    real_width: int,
    *,
    local_vars: Mapping[str, str] | None = None,
    for_dummy_view: bool = False,
) -> tuple[list[CppExpression], list[CppExpression]]:
    extents: list[CppExpression] = []
    lower_bounds: list[CppExpression] = []
    for dim in shape.dimensions:
        lower: CppExpression
        extent: CppExpression
        if dim.lower_value.cases:
            lower = CppLiteral(value=str(uniform_guarded_value(dim.lower_value)))
        elif isinstance(dim.lower_expression, BoundExpression):
            source = dim.lower_expression.source
            lower = lower_bound_expr(program, source if isinstance(source, NodeID) else source.node_id,
                                     int_width, real_width, local_vars=local_vars)
        else:
            lower = CppLiteral(value='1')
        missing_upper = not dim.upper_value.cases and not isinstance(dim.upper_expression, BoundExpression)
        if dim.upper_value.cases:
            upper: CppExpression = CppLiteral(value=str(uniform_guarded_value(dim.upper_value)))
        elif isinstance(dim.upper_expression, BoundExpression):
            source = dim.upper_expression.source
            upper = lower_bound_expr(program, source if isinstance(source, NodeID) else source.node_id,
                                     int_width, real_width, local_vars=local_vars)
        else:
            upper = CppLiteral(value='1')
        if missing_upper:
            extent = CppLiteral(value='1')
        elif isinstance(lower, CppLiteral) and lower.value == '1':
            if isinstance(upper, CppLiteral):
                extent = CppLiteral(value=str(min(2147483647, max(0, int(upper.value)))))
            elif for_dummy_view:
                if isinstance(upper, CppVariableRef):
                    extent = upper
                else:
                    extent = CppStaticCast(target_type='int', inner=upper)
            else:
                from alforce.abi.names import ext_fn_name

                extent = CppFunctionCall(name=ext_fn_name(), args=[upper], is_intrinsic=True)
        elif isinstance(upper, CppLiteral) and isinstance(lower, CppLiteral):
            extent = CppLiteral(value=str(min(2147483647, max(0, int(upper.value) - int(lower.value) + 1))))
        elif for_dummy_view:
            extent = CppBinaryOp(
                left=CppBinaryOp(left=upper, op=' - ', right=lower),
                op=' + ',
                right=CppLiteral(value='1'),
            )
        else:
            from alforce.abi.names import ext_fn_name

            extent = CppFunctionCall(name=ext_fn_name(), args=[lower, upper], is_intrinsic=True)
        if isinstance(extent, CppFunctionCall) and extent.name.endswith("::clamp_ext"):
            extents.append(extent)
        elif for_dummy_view and isinstance(extent, CppLiteral) and extent.value.isdigit():
            extents.append(extent)
        elif for_dummy_view and isinstance(extent, (CppVariableRef, CppStaticCast)):
            extents.append(extent)
        else:
            extents.append(CppStaticCast(target_type='int', inner=extent))
        if for_dummy_view and isinstance(lower, CppLiteral) and lower.value == '1':
            lower_bounds.append(lower)
        else:
            lower_bounds.append(CppStaticCast(target_type='int', inner=lower))
    return extents, lower_bounds


def _static_dummy_view_spec(shape: ShapeSpec, guard: GuardID, arena: GuardArena) -> str | None:
    """Project a proven explicit shape to the pointer-only runtime view."""
    from alforce.lowering.bound_guards import guarded_case_value_or_none

    extents: list[int] = []
    lower_bounds: list[int] = []
    count = 1
    try:
        if guarded_case_value_or_none(shape.form, guard, arena) is not ShapeForm.EXPLICIT_SHAPE:
            return None
        for dim in shape.dimensions:
            lower = guarded_case_value_or_none(dim.lower_value, guard, arena)
            upper = guarded_case_value_or_none(dim.upper_value, guard, arena)
            if lower is None and not isinstance(dim.lower_expression, BoundExpression):
                lower = 1
            if lower is None or upper is None or not (-2**31 <= lower <= upper < 2**31):
                return None
            extent = upper - lower + 1
            count *= extent
            if count >= 2**31:
                return None
            extents.append(extent)
            lower_bounds.append(lower)
    except ValueError:
        # A nonuniform or uncovered shape cannot be a template argument.
        return None
    return ", ".join(map(str, (*extents, *lower_bounds))) if extents else None


def _array_arg(values: list[CppExpression]) -> CppExpression:
    return CppTemplateInstantiation(template_name='std::array',
                                    template_args=['int', str(len(values))],
                                    ctor_args=values, is_aggregate=True)


_FORMAL_OP_ENTITY_CACHE: dict[object, tuple[frozenset[EntityID], frozenset[EntityID]]] = {}


def _formal_op_entity_sets(program: BoundProgram) -> tuple[frozenset[EntityID], frozenset[EntityID]]:
    """Precompute entities passed to LOC() or TARGET dummy formals once per BoundProgram."""
    cached = _FORMAL_OP_ENTITY_CACHE.get(program.compilation_id)
    if cached is not None:
        return cached
    from alforce.hir.semantic_plans import CallPlan as _CP_tgt, IntrinsicCallPlan as _ICP_loc
    from alforce.hir.semantic_values import EntityID as _EID_tgt, NodeID as _NID_tgt, ReferenceID as _RID_loc

    loc_entities: set[EntityID] = set()
    target_entities: set[EntityID] = set()
    for _, op in program.operations:
        if isinstance(op, _ICP_loc):
            for vc in op.variant.cases:
                if vc.value.intrinsic_name.lower() == "loc":
                    for b in vc.value.actuals:
                        nid = getattr(b, "expression_node", None)
                        if nid is not None:
                            bn = program.node(nid)
                            if isinstance(bn.records, tuple):
                                for r in bn.records:
                                    if isinstance(r, _RID_loc):
                                        for tc in program.reference(r).targets.cases:
                                            loc_entities.add(tc.value)
        elif isinstance(op, _CP_tgt):
            for ag in op.argument_slots:
                for ac in ag.cases:
                    ab = ac.value.actual_binding
                    dummy = ab.dummy_entity
                    if not isinstance(dummy, _EID_tgt) or not program.has_entity(dummy):
                        continue
                    fd = program.entity(dummy).declarations
                    if not fd or not any(rc.value.target for rc in fd[0].role.cases):
                        continue
                    act = ab.actual
                    if isinstance(act, _RID_loc):
                        for tc in program.reference(act).targets.cases:
                            target_entities.add(tc.value)
                    elif isinstance(act, _NID_tgt):
                        bn = program.node(act)
                        if isinstance(bn.records, tuple):
                            for r in bn.records:
                                if isinstance(r, _RID_loc):
                                    for tc in program.reference(r).targets.cases:
                                        target_entities.add(tc.value)
    res = (frozenset(loc_entities), frozenset(target_entities))
    if len(_FORMAL_OP_ENTITY_CACHE) > 32:
        _FORMAL_OP_ENTITY_CACHE.clear()
    _FORMAL_OP_ENTITY_CACHE[program.compilation_id] = res
    return res


def _order_dependent_bindings(stmts: list[CppStatement]) -> list[CppStatement]:
    """Topologically order bindings when one references another's C++ variable name."""
    if len(stmts) <= 1:
        return stmts

    def _decl_names(st: CppStatement) -> set[str]:
        if isinstance(st, CppVarDecl):
            return {st.name}
        if isinstance(st, CppPreprocessorChoice):
            return {
                sub.name for arm in st.arms for sub in arm.body if isinstance(sub, CppVarDecl)
            }
        return set()

    decl_sets = [_decl_names(s) for s in stmts]
    name_to_idx: dict[str, int] = {}
    for i, dset in enumerate(decl_sets):
        for n in dset:
            name_to_idx.setdefault(n, i)
    if not name_to_idx:
        return stmts
    reprs = [repr(s) for s in stmts]
    deps: list[set[int]] = [set() for _ in stmts]
    rdeps: list[set[int]] = [set() for _ in stmts]
    for i, text in enumerate(reprs):
        for name, j in name_to_idx.items():
            if j != i and f"'{name}'" in text and re.search(rf"CppVariableRef\([^)]*name='{re.escape(name)}'", text):
                deps[i].add(j)
                rdeps[j].add(i)
    if not any(deps):
        return stmts
    ready = [i for i in range(len(stmts)) if not deps[i]]
    ordered: list[CppStatement] = []
    emitted_idx: set[int] = set()
    while ready:
        ready.sort()
        cur = ready.pop(0)
        ordered.append(stmts[cur])
        emitted_idx.add(cur)
        for nxt in rdeps[cur]:
            deps[nxt].discard(cur)
            if not deps[nxt] and nxt not in emitted_idx:
                ready.append(nxt)
    if len(ordered) < len(stmts):
        for i, s in enumerate(stmts):
            if i not in emitted_idx:
                ordered.append(s)
    return ordered


@dataclass(frozen=True)
class DirectInternalDummy:
    """Direct C++ calling shape for one dummy of a non-escaping internal subroutine."""
    kind: str  # "scalar" | "ptr_array" | "array"
    is_const: bool
    intent_out: bool
    category: IntrinsicCategory
    kind_width: int
    rank: int
    cpp_type: CppType
    needs_1based_view: bool = False


def _resolved_intrinsic_kind_width(te: IntrinsicTypeExpr, int_width: int, real_width: int) -> int:
    kw = explicit_kind_width(te)
    if kw is not None:
        return kw
    if te.category is IntrinsicCategory.REAL:
        return real_width
    if te.category is IntrinsicCategory.COMPLEX:
        return real_width
    return int_width


def _is_direct_1based_shape(shape: ShapeSpec, arena: GuardArena) -> bool:
    for dim in shape.dimensions:
        if len(dim.lower_value.cases) > 1:
            return False
        if len(dim.lower_value.cases) == 1:
            lv = guarded_case_value_or_none(dim.lower_value, arena.true(), arena)
            if lv != 1:
                return False
        elif not isinstance(dim.lower_expression, NoBoundExpression):
            return False
    return True


def _actual_whole_entity(
    program: BoundProgram,
    arena: GuardArena,
    node_id: NodeID,
) -> tuple[EntityID, Any, Any, Any] | None:
    bnode = program.node(node_id)
    if not isinstance(bnode.records, tuple):
        return None
    if bnode.syntax.source.syntax_class is not SourceSyntaxClass.IDENTIFIER:
        return None
    ref_id = next((r for r in bnode.records if isinstance(r, ReferenceID)), None)
    if ref_id is None:
        return None
    eid = guarded_case_value_or_none(program.reference(ref_id).targets, bnode.source_guard, arena)
    if eid is None or not program.has_entity(eid):
        return None
    decls = program.entity(eid).declarations
    if not decls:
        return None
    decl = decls[0]
    role = guarded_case_value_or_none(decl.role, bnode.source_guard, arena)
    shape = guarded_case_value_or_none(decl.shape, bnode.source_guard, arena)
    te = guarded_case_value_or_none(decl.type, bnode.source_guard, arena)
    return eid, role, shape, te


def _host_body_node_ids(program: BoundProgram, host_node_id: NodeID) -> set[NodeID]:
    """Return all NodeIDs in *host_node_id*'s own body (excluding CONTAINED_UNIT subtrees)."""
    from alforce.hir.source_model import SourceChoice

    body = source_single_field(program.node(host_node_id).syntax.source, "unit_body")
    if not isinstance(body, SourceUnitBodySyntax):
        return set()
    found: set[NodeID] = set()
    stack: list[object] = [
        item.child for item in body.source_order
        if item.phase is not SourceUnitBodyPhase.CONTAINED_UNIT
    ]
    while stack:
        it = stack.pop()
        if isinstance(it, SourceChild):
            nid = it.node_id
            if nid in found:
                continue
            found.add(nid)
            syn = program.node(nid).syntax.source
            for fld in syn.fields:
                stack.extend(fld.items)
        elif isinstance(it, SourceChoice):
            for alt in it.alternatives:
                stack.extend(alt.items)
        elif hasattr(it, "value") and not isinstance(it, (str, int, float, bool, type(None))):
            stack.append(getattr(it, "value"))
        elif hasattr(it, "choice"):
            stack.append(getattr(it, "choice"))
        elif hasattr(it, "entries"):
            stack.extend(entry.value for entry in getattr(it, "entries") if hasattr(entry, "value"))
        elif hasattr(it, "items"):
            stack.extend(getattr(it, "items"))
        elif hasattr(it, "source_order"):
            stack.extend(
                bi.child for bi in getattr(it, "source_order")
                if getattr(bi, "phase", None) is not SourceUnitBodyPhase.CONTAINED_UNIT
            )
    return found


def _contained_proc_order(
    program: BoundProgram,
    host_root_id: NodeID,
) -> tuple[list[tuple[NodeID, ProcedurePlan]], set[NodeID], dict[NodeID, int]]:
    """Topologically order CONTAINS procedures of *host_root_id* and mark forward-decl needs."""
    from alforce.hir.semantic_plans import (
        BoundProcedureTarget,
        CallPlan,
        ProcedureActualInfo,
        ProcedureActualKind,
    )
    from alforce.hir.semantic_values import PlanID
    from alforce.hir.source_model import SourceChild, SourceChoice

    host_syntax = program.node(host_root_id).syntax.source
    body = source_single_field(host_syntax, "unit_body")
    if not isinstance(body, SourceUnitBodySyntax):
        return [], set(), {}
    contained_ids: list[NodeID] = []
    c_stack: list[object] = [
        item.child for item in reversed(body.source_order)
        if item.phase in (SourceUnitBodyPhase.CONTAINED_UNIT, SourceUnitBodyPhase.GUARDED)
    ]
    while c_stack:
        item = c_stack.pop()
        if isinstance(item, SourceChild):
            if program.node(item.node_id).syntax.source.syntax_class in (
                SourceSyntaxClass.FUNCTION,
                SourceSyntaxClass.SUBROUTINE,
            ):
                contained_ids.append(item.node_id)
        elif isinstance(item, SourceChoice):
            for alt in reversed(item.alternatives):
                c_stack.extend(reversed(alt.items))
    if not contained_ids:
        return [], set(), {}

    contained_entries: list[tuple[NodeID, ProcedurePlan]] = []
    for cid in contained_ids:
        csyn = program.node(cid).syntax.source
        if csyn.syntax_class is SourceSyntaxClass.SUBROUTINE and source_scalar_bool(csyn, "is_entry", False):
            continue
        proc = program.procedure_plan_for_node(cid)
        if proc is None:
            continue
        contained_entries.append((cid, proc))

    plan_to_cid: dict[PlanID, NodeID] = {proc.plan_id: cid for cid, proc in contained_entries}
    eid_to_cid: dict[EntityID, NodeID] = {proc.procedure: cid for cid, proc in contained_entries}
    edges: dict[NodeID, set[NodeID]] = {cid: set() for cid, _ in contained_entries}

    def _collect_sibling_calls(owner_cid: NodeID, src_nid: NodeID, visited_nodes: set[NodeID]) -> None:
        if src_nid in visited_nodes:
            return
        visited_nodes.add(src_nid)
        bnode = program.node(src_nid)
        if isinstance(bnode.records, tuple):
            for rec in bnode.records:
                if isinstance(rec, PlanID):
                    try:
                        op = program.operation(rec)
                    except (KeyError, ValueError, TypeError, AttributeError):
                        op = None
                    if isinstance(op, CallPlan):
                        for vcase in op.variant.cases:
                            tgt = vcase.value.target
                            if isinstance(tgt, BoundProcedureTarget) and tgt.procedure_plan in plan_to_cid:
                                edges[owner_cid].add(plan_to_cid[tgt.procedure_plan])
                        for grp in op.argument_slots:
                            for acase in grp.cases:
                                pinfo = acase.value.procedure_actual
                                if (
                                    isinstance(pinfo, ProcedureActualInfo)
                                    and pinfo.kind is ProcedureActualKind.INTERNAL_PROCEDURE
                                    and pinfo.entity in eid_to_cid
                                ):
                                    edges[owner_cid].add(eid_to_cid[pinfo.entity])
        for fld in bnode.syntax.source.fields:
            for item in fld.items:
                stack_i: list[object] = [item]
                while stack_i:
                    it = stack_i.pop()
                    if isinstance(it, SourceChild):
                        _collect_sibling_calls(owner_cid, it.node_id, visited_nodes)
                    elif isinstance(it, SourceChoice):
                        for alt in it.alternatives:
                            stack_i.extend(alt.items)
                    elif hasattr(it, "value") and not isinstance(it, (str, int, float, bool, type(None))):
                        stack_i.append(getattr(it, "value"))
                    elif hasattr(it, "choice"):
                        stack_i.append(getattr(it, "choice"))
                    elif hasattr(it, "entries"):
                        stack_i.extend(entry.value for entry in getattr(it, "entries") if hasattr(entry, "value"))
                    elif hasattr(it, "items"):
                        stack_i.extend(getattr(it, "items"))
                    elif hasattr(it, "source_order"):
                        stack_i.extend(bi.child for bi in getattr(it, "source_order"))
                    elif hasattr(it, "expression_node"):
                        en = getattr(it, "expression_node")
                        if isinstance(en, NodeID):
                            _collect_sibling_calls(owner_cid, en, visited_nodes)

    for cid, _proc in contained_entries:
        _collect_sibling_calls(cid, cid, set())

    ordered_entries: list[tuple[NodeID, ProcedurePlan]] = []
    proc_map = {cid: proc for cid, proc in contained_entries}
    visit_state: dict[NodeID, int] = {}  # 1 = visiting, 2 = done
    cycle_nodes: set[NodeID] = set()

    def _dfs_sort(cid: NodeID) -> None:
        st = visit_state.get(cid, 0)
        if st == 2:
            return
        if st == 1:
            cycle_nodes.add(cid)
            return
        visit_state[cid] = 1
        for dep in edges.get(cid, ()):
            if dep == cid:
                cycle_nodes.add(cid)
                continue
            _dfs_sort(dep)
            if visit_state.get(dep) == 1:
                cycle_nodes.add(dep)
                cycle_nodes.add(cid)
        visit_state[cid] = 2
        ordered_entries.append((cid, proc_map[cid]))

    for cid, _ in contained_entries:
        _dfs_sort(cid)

    emitted_so_far: set[NodeID] = set()
    need_fwd: set[NodeID] = set(cycle_nodes)
    for cid, _ in ordered_entries:
        emitted_so_far.add(cid)
        for dep in edges.get(cid, ()):
            if dep not in emitted_so_far:
                need_fwd.add(dep)

    order_index = {cid: idx for idx, (cid, _) in enumerate(ordered_entries)}
    return ordered_entries, need_fwd, order_index


def direct_internal_subroutine_specs(
    program: BoundProgram,
    arena: GuardArena,
    proc_plan: ProcedurePlan,
    int_width: int,
    real_width: int,
) -> tuple[DirectInternalDummy, ...] | None:
    """Return direct C++ dummy specs if *proc_plan* is a non-escaping internal subroutine."""
    from alforce.hir.semantic_plans import (
        AbsentActual,
        BoundProcedureTarget,
        NoProcedureActual,
        NoResult,
        NormalContinuation,
        PresenceRule,
        ShapeForm,
        ShapeSpec,
    )
    from alforce.hir.semantic_values import IntrinsicCategory, IntrinsicTypeExpr, NodeID, OperationID
    from alforce.type_mapping import ptr_array_type_name

    if (
        proc_plan.guard != arena.true()
        or proc_plan.is_recursive_internal
        or proc_plan.is_elemental
        or proc_plan.linkage is LinkageKind.BIND_C
        or proc_plan.alternate_return_count != 0
        or bool(proc_plan.entry_entities)
        or not isinstance(guarded_case_value_or_none(proc_plan.result, arena.true(), arena), NoResult)
        or proc_plan.procedure in program.internal_proc_actual_entities()
    ):
        return None
    # Require a contained (nested) procedure whose owner scope is inside a host unit.
    owner_scope = proc_plan.owner
    parent_scope_id = owner_scope.parent
    if parent_scope_id is None or parent_scope_id.kind not in (ScopeKind.PROGRAM, ScopeKind.PROCEDURE):
        return None
    # Ensure every reference to this procedure entity is a direct CallPlan target
    # owned by the host unit or a non-recursive sibling contained procedure emitted
    # strictly after this callee in topological order (never forward-declared or escaping).
    call_plans = program.call_plans_for_target(proc_plan.procedure)
    if not call_plans:
        return None
    call_plan_nodes: set[NodeID] = set()
    for cp in call_plans:
        if not isinstance(cp.plan_id.owner, OperationID):
            return None
        call_plan_nodes.add(cp.plan_id.owner.node_id)
    ordered_entries, need_fwd, order_index = _contained_proc_order(program, parent_scope_id.owner_node)
    proc_cid = owner_scope.owner_node
    if proc_cid in need_fwd or proc_cid not in order_index:
        return None
    proc_order_idx = order_index[proc_cid]
    allowed_nodes = _host_body_node_ids(program, parent_scope_id.owner_node)
    for sib_cid, _sib_proc in ordered_entries:
        if order_index[sib_cid] > proc_order_idx:
            allowed_nodes.update(_host_body_node_ids(program, sib_cid))
    if not call_plan_nodes.issubset(allowed_nodes):
        return None
    from alforce.lowering._stmt_decls import _program_ref_index

    refs_by_eid = _program_ref_index(program)[0]
    for ref_id, _ref in refs_by_eid.get(proc_plan.procedure, ()):
        # Reference to the callee inside its own CallStmt is allowed; anything else escapes.
        if ref_id.node_id not in call_plan_nodes:
            return None

    specs: list[DirectInternalDummy] = []
    for slot_group in proc_plan.formal_slots:
        if len(slot_group.cases) != 1:
            return None
        (slot_case,) = slot_group.cases
        if slot_case.guard != arena.true():
            return None
        slot = slot_case.value
        if (
            slot.optional
            or slot.representation is PassingKind.BY_VALUE
            or slot.value_mode
        ):
            return None
        decls = program.entity(slot.dummy_entity).declarations
        if not decls:
            return None
        decl = decls[0]
        if len(decl.type.cases) != 1 or len(decl.shape.cases) != 1 or len(decl.role.cases) != 1:
            return None
        role = guarded_case_value_or_none(decl.role, arena.true(), arena)
        te = guarded_case_value_or_none(decl.type, arena.true(), arena)
        shape = guarded_case_value_or_none(decl.shape, arena.true(), arena)
        if (
            role is None
            or role.entity_kind is EntityKind.PROCEDURE
            or role.external
            or role.allocatable
            or role.polymorphic
            or role.volatile
            or role.asynchronous
            or not isinstance(te, IntrinsicTypeExpr)
            or te.category is IntrinsicCategory.CHARACTER
        ):
            return None
        kw = _resolved_intrinsic_kind_width(te, int_width, real_width)
        cpp_t = type_expr_to_cpp(te, int_width, real_width, program=program)
        is_const = slot.intent is IntentMode.IN
        intent_out = slot.intent is IntentMode.OUT
        if not isinstance(shape, ShapeSpec):
            if role.pointer:
                return None
            specs.append(DirectInternalDummy(
                kind="scalar", is_const=is_const, intent_out=intent_out,
                category=te.category, kind_width=kw, rank=0, cpp_type=cpp_t,
            ))
            continue
        form = guarded_case_value_or_none(shape.form, arena.true(), arena)
        rank = len(shape.dimensions)
        if rank <= 0 or form in (ShapeForm.ASSUMED_RANK, ShapeForm.ASSUMED_SIZE):
            return None
        if role.pointer:
            if form is not ShapeForm.DEFERRED_SHAPE:
                return None
            pa_name = ptr_array_type_name(emit_type(cpp_t), rank)
            specs.append(DirectInternalDummy(
                kind="ptr_array", is_const=is_const, intent_out=intent_out,
                category=te.category, kind_width=kw, rank=rank,
                cpp_type=CppTemplateType(
                    kind=KIND_PTR_ARRAY, name=pa_name, element_type=cpp_t, rank=rank,
                ),
            ))
        else:
            if form not in (ShapeForm.EXPLICIT_SHAPE, ShapeForm.ASSUMED_SHAPE):
                return None
            if not _is_direct_1based_shape(shape, arena):
                return None
            specs.append(DirectInternalDummy(
                kind="array", is_const=is_const, intent_out=intent_out,
                category=te.category, kind_width=kw, rank=rank, cpp_type=cpp_t,
            ))

    # Verify every call site targets this exact plan from the host or an ordered sibling
    # contained proc and passes direct-compatible actuals.
    needs_1based = [False] * len(specs)
    for cp in call_plans:
        if cp.guard != arena.true() or len(cp.variant.cases) != 1:
            return None
        (variant_case,) = cp.variant.cases
        if (
            variant_case.guard != arena.true()
            or not isinstance(variant_case.value.target, BoundProcedureTarget)
            or variant_case.value.target.procedure_plan != proc_plan.plan_id
            or variant_case.value.is_elemental_call
            or not isinstance(variant_case.value.continuation, NormalContinuation)
            or len(cp.argument_slots) != len(specs)
        ):
            return None
        for idx_s, (grp, dspec) in enumerate(zip(cp.argument_slots, specs)):
            if len(grp.cases) != 1:
                return None
            (arg_case,) = grp.cases
            if arg_case.guard != arena.true():
                return None
            act = arg_case.value
            binding = act.actual_binding
            if (
                act.presence is not PresenceRule.REQUIRED
                or not isinstance(act.procedure_actual, NoProcedureActual)
                or isinstance(binding.actual, AbsentActual)
                or not isinstance(binding.actual, NodeID)
                or act.hidden_presence_needed
                or act.hidden_char_len_needed
                or act.needs_char_pad_temp
                or act.actual_is_section
                or act.actual_is_assumed_size
                or act.actual_is_char_array
                or act.actual_is_substring
                or act.actual_is_noncontiguous
            ):
                return None
            if not isinstance(act.actual_type, IntrinsicTypeExpr):
                return None
            if (
                act.actual_type.category is not dspec.category
                or _resolved_intrinsic_kind_width(act.actual_type, int_width, real_width) != dspec.kind_width
            ):
                return None
            if dspec.kind == "scalar":
                if act.actual_rank != 0:
                    return None
                if not dspec.is_const and not act.actual_is_definable:
                    return None
                continue
            ent_info = _actual_whole_entity(program, arena, binding.actual)
            if ent_info is None:
                return None
            _act_eid, act_role, act_shape, act_te = ent_info
            if (
                act_role is None
                or act_role.allocatable
                or act_role.component
                or act_role.entity_kind is EntityKind.PROCEDURE
                or not isinstance(act_te, IntrinsicTypeExpr)
                or act_te.category is not dspec.category
                or _resolved_intrinsic_kind_width(act_te, int_width, real_width) != dspec.kind_width
                or not isinstance(act_shape, ShapeSpec)
                or len(act_shape.dimensions) != dspec.rank
            ):
                return None
            if dspec.kind == "ptr_array":
                if not act_role.pointer:
                    return None
                if not dspec.is_const and not act.actual_is_definable:
                    return None
            else:
                if act_role.pointer:
                    if not dspec.is_const:
                        return None
                    needs_1based[idx_s] = True
                else:
                    if act.actual_is_descriptor or not _is_direct_1based_shape(act_shape, arena):
                        return None
    return tuple(
        replace(s, needs_1based_view=True) if need else s
        for s, need in zip(specs, needs_1based)
    )


def lower_bound_procedure(program: BoundProgram, arena: GuardArena, unit_node_id: NodeID,
                          proc_plan: ProcedurePlan, int_width: int, real_width: int,
                          source_path: str, *, _selected_result: object | None = None,
                          _selected_guard: GuardID | None = None,
                          entry_plan: ProcedurePlan | None = None,
                          entry_index: int = -1,
                          entry_name: str = '',
                          hoisted_save_entities: Mapping[EntityID, str] | None = None,
                          hoisted_equiv_buffers: Mapping[object, str] | None = None,
                          hoisted_assign_vars: Mapping[str, str] | None = None,
                          skip_body: bool = False,
                          parent_optional: OptionalBindings | None = None,
                          finit_local_zero: bool = False,
                          entry_impl_name: str = '',
                          entry_extra_slot_groups: list[Any] | None = None,
                          entry_nullable_dummy_eids: set[EntityID] | None = None,
                          entry_dispatch_indices: list[int] | None = None,
                          direct_dummy_specs: tuple[DirectInternalDummy, ...] | None = None) -> CppFunction:
    """Lower one external procedure (or ENTRY point) from its sealed semantic plans."""
    from alforce.lowering.bound_call import retbuf_scope

    with retbuf_scope():
        return _lower_bound_procedure_impl(
            program,
            arena,
            unit_node_id,
            proc_plan,
            int_width,
            real_width,
            source_path,
            _selected_result=_selected_result,
            _selected_guard=_selected_guard,
            entry_plan=entry_plan,
            entry_index=entry_index,
            entry_name=entry_name,
            hoisted_save_entities=hoisted_save_entities,
            hoisted_equiv_buffers=hoisted_equiv_buffers,
            hoisted_assign_vars=hoisted_assign_vars,
            skip_body=skip_body,
            parent_optional=parent_optional,
            finit_local_zero=finit_local_zero,
            entry_impl_name=entry_impl_name,
            entry_extra_slot_groups=entry_extra_slot_groups,
            entry_nullable_dummy_eids=entry_nullable_dummy_eids,
            entry_dispatch_indices=entry_dispatch_indices,
            direct_dummy_specs=direct_dummy_specs,
        )


def _lower_bound_procedure_impl(program: BoundProgram, arena: GuardArena, unit_node_id: NodeID,
                                proc_plan: ProcedurePlan, int_width: int, real_width: int,
                                source_path: str, *, _selected_result: object | None = None,
                                _selected_guard: GuardID | None = None,
                                entry_plan: ProcedurePlan | None = None,
                                entry_index: int = -1,
                                entry_name: str = '',
                                hoisted_save_entities: Mapping[EntityID, str] | None = None,
                                hoisted_equiv_buffers: Mapping[object, str] | None = None,
                                hoisted_assign_vars: Mapping[str, str] | None = None,
                                skip_body: bool = False,
                                parent_optional: OptionalBindings | None = None,
                                finit_local_zero: bool = False,
                                entry_impl_name: str = '',
                                entry_extra_slot_groups: list[Any] | None = None,
                                entry_nullable_dummy_eids: set[EntityID] | None = None,
                                entry_dispatch_indices: list[int] | None = None,
                                direct_dummy_specs: tuple[DirectInternalDummy, ...] | None = None) -> CppFunction:
    unit = program.node(unit_node_id).syntax.source
    unit_name = entry_name or source_scalar_str(unit, 'name').lower()
    active_plan = entry_plan or proc_plan
    params: list[CppParam] = []
    scalar_bindings: list[CppStatement] = []
    array_bindings: list[CppStatement] = []
    early: list[CppStatement] = []
    result_bindings: list[CppStatement] = []
    result_post_slot_stmts: list[CppStatement] = []
    spec: list[CppStatement] = []
    execution: list[CppStatement] = []
    emitted: set[EntityID] = set()
    optional = (
        OptionalBindings(
            dict(parent_optional.optional_value_flags),
            dict(parent_optional.optional_ptr_names),
            set(parent_optional.optional_const_ptrs),
        )
        if parent_optional is not None
        else OptionalBindings()
    )
    from alforce.lowering.bound_guards import guarded_function, guarded_parameter, guarded_statements
    if _selected_result is None:
        grouped: dict[object, GuardID] = {}
        for result_guard_case in active_plan.result.cases:
            grouped[result_guard_case.value] = arena.or_(
                grouped.get(result_guard_case.value, arena.false()), result_guard_case.guard)
        if len(grouped) > 1:
            choices = [(guard, lower_bound_procedure(program, arena, unit_node_id, proc_plan,
                        int_width, real_width, source_path, _selected_result=result, _selected_guard=guard,
                        entry_plan=entry_plan, entry_index=entry_index, entry_name=entry_name,
                        finit_local_zero=finit_local_zero))
                       for result, guard in grouped.items()]
            function = guarded_function(program, arena, active_plan.guard, choices)
            if function is None:
                raise ValueError('procedure result has no covered ABI')
            return function
    from alforce.lowering.bound_guards import guarded_case_value, guarded_case_value_or_none
    domain = _selected_guard or active_plan.guard
    result_case = _selected_result or guarded_case_value(active_plan.result, domain, arena)
    is_bind_c = active_plan.linkage is LinkageKind.BIND_C
    return_name: str | None = None
    return_type: CppType = CppFundamentalType('void', 0)
    guarded_return_type: CppParam | None = None
    guarded_return_cases: list[tuple[GuardID, CppType]] = []
    if active_plan.alternate_return_count:
        return_type = CppFundamentalType(default_int_type_name(4), 4)
    has_hetero_entry_res = False
    if isinstance(result_case, ResultProtocol):
        result_name = program.name_for(result_case.entity, domain, arena).emitted_name
        active_types = [case for case in result_case.type.cases
                        if arena.satisfiable(arena.and_(domain, case.guard)) is not Proof.NO]
        if not active_types:
            raise ValueError('procedure result has no type under its ABI guard')
        res_decls = program.entity(result_case.entity).declarations
        res_role = guarded_case_value_or_none(res_decls[0].role, domain, arena) if res_decls else None
        res_shape = (guarded_case_value_or_none(res_decls[0].shape, domain, arena) if res_decls else None) or NoShape()
        res_is_dyn = bool(res_role and (res_role.allocatable or res_role.pointer or res_role.polymorphic))
        result_type = (
            decl_cpp_type(active_types[0].value, res_shape, res_role, int_width, real_width, program=program)
            if res_is_dyn
            else type_expr_to_cpp(active_types[0].value, int_width, real_width, program=program)
        )
        if result_case.kind is ResultKind.VALUE:
            from alforce.hir.semantic_values import StorageID as _StorageID, StorageKind as _StorageKind
            res_sids = [
                sc.value for d in res_decls for sc in d.storage.cases
                if isinstance(sc.value, _StorageID) and sc.value.kind is _StorageKind.ENTRY_SHARED
            ]
            if res_sids:
                res_splan = program.storage_plan(res_sids[0])
                if len(res_splan.members) >= 2:
                    mem_types = {
                        emit_type(type_expr_to_cpp(mc.value, int_width, real_width, program=program))
                        for m in res_splan.members
                        for mc in m.type.cases
                    }
                    if len(mem_types) > 1:
                        has_hetero_entry_res = True
            if not has_hetero_entry_res:
                emitted.add(result_case.entity)
        else:
            emitted.add(result_case.entity)
        if result_case.kind is ResultKind.VALUE:
            from alforce.hir.semantic_values import IntrinsicCategory as _IC_rv, IntrinsicTypeExpr as _ITE_rv
            from alforce.type_mapping import arr_type_name as _atn_rv, fstring_dyn_type_name as _fdtn_rv
            from alforce.abi.names import char_length_fn_name as _clfn_rv

            res_val_spec_char = (
                not res_is_dyn
                and not isinstance(res_shape, ShapeSpec)
                and isinstance(active_types[0].value, _ITE_rv)
                and active_types[0].value.category is _IC_rv.CHARACTER
                and isinstance(active_types[0].value.character_length, SpecificationCharacterLength)
            )
            res_val_static_arr = (
                not res_is_dyn
                and isinstance(res_shape, ShapeSpec)
            )
            if res_val_spec_char:
                result_type = CppNamedType(name=_fdtn_rv())
            elif res_val_static_arr:
                assert isinstance(res_shape, ShapeSpec)
                _arr_el_v = emit_type(type_expr_to_cpp(active_types[0].value, int_width, real_width, program=program))
                result_type = CppNamedType(name=_atn_rv(_arr_el_v, len(res_shape.dimensions)))
            return_type = result_type
            return_name = result_name
            if not has_hetero_entry_res:
                if res_val_spec_char:
                    spec_char_t = active_types[0].value
                    assert isinstance(spec_char_t, _ITE_rv) and isinstance(
                        spec_char_t.character_length, SpecificationCharacterLength
                    )
                    result_bindings.append(CppVarDecl(name=result_name, type=return_type))
                    _scl_expr = lower_bound_expr(
                        program,
                        spec_char_t.character_length.expression_node,
                        int_width,
                        real_width,
                        None,
                        optional_bindings=optional,
                    )
                    result_post_slot_stmts.append(
                        CppExprStmt(
                            expr_obj=CppMethodCall(
                                target=CppVariableRef(name=result_name),
                                method="resize",
                                args=[CppFunctionCall(name=_clfn_rv(), args=[_scl_expr])],
                            )
                        )
                    )
                elif res_val_static_arr:
                    assert isinstance(res_shape, ShapeSpec)
                    _ext_rv, _lb_rv = _array_dimensions(
                        program, res_shape, int_width, real_width, local_vars=None
                    )
                    _ctor_arg = _ext_rv[0] if len(_ext_rv) == 1 else _array_arg(_ext_rv)
                    arr_type_cases = [
                        (
                            case.guard,
                            CppNamedType(
                                name=_atn_rv(
                                    emit_type(type_expr_to_cpp(case.value, int_width, real_width, program=program)),
                                    len(res_shape.dimensions),
                                )
                            ),
                        )
                        for case in active_types
                    ]
                    if any(typ != return_type for _, typ in arr_type_cases):
                        guarded_return_cases = list(arr_type_cases)
                        guarded_return_type = guarded_parameter(program, arena, domain, [
                            (guard, CppParam(type=typ, is_void_ptr=False)) for guard, typ in arr_type_cases])
                        result_bindings.extend(guarded_statements(program, arena, domain, [
                            (guard, [CppVarDecl(name=result_name, type=typ,
                                                init_expr=CppFunctionCall(name=typ.name, args=[_ctor_arg]))])
                            for guard, typ in arr_type_cases]))
                    else:
                        result_bindings.append(
                            CppVarDecl(
                                name=result_name,
                                type=return_type,
                                init_expr=CppFunctionCall(name=arr_type_cases[0][1].name, args=[_ctor_arg]),
                            )
                        )
                    for _i_lb, _lb_e in enumerate(_lb_rv):
                        if not (isinstance(_lb_e, CppStaticCast) and isinstance(_lb_e.inner, CppLiteral) and _lb_e.inner.value == "1"):
                            result_post_slot_stmts.append(
                                CppExprStmt(
                                    expr_obj=CppMethodCall(
                                        target=CppVariableRef(name=result_name),
                                        method="set_lbound",
                                        args=[CppLiteral(value=str(_i_lb)), _lb_e],
                                    )
                                )
                            )
                else:
                    type_cases = [
                        (
                            case.guard,
                            decl_cpp_type(case.value, res_shape, res_role, int_width, real_width, program=program)
                            if res_is_dyn
                            else type_expr_to_cpp(case.value, int_width, real_width, program=program),
                        )
                        for case in active_types
                    ]
                    res_is_array_dyn = res_is_dyn and isinstance(res_shape, ShapeSpec)
                    res_scalar_dyn = res_is_dyn and not res_is_array_dyn
                    from alforce.cpp_ir.cpp_types import CppArrayType as _CAT_bp, is_poly_array_element as _ipae_bp

                    def _res_default_init(rt: CppType) -> CppExpression | None:
                        if res_scalar_dyn:
                            return None
                        if isinstance(rt, _CAT_bp) and _ipae_bp(rt.element_type):
                            return None
                        return CppInitializerList(elements=[])

                    if any(typ != return_type for _, typ in type_cases):
                        guarded_return_cases = list(type_cases)
                        guarded_return_type = guarded_parameter(program, arena, domain, [
                            (guard, CppParam(type=typ, is_void_ptr=False)) for guard, typ in type_cases])
                        result_bindings.extend(guarded_statements(program, arena, domain, [
                            (guard, [CppVarDecl(name=result_name, type=typ, init_expr=_res_default_init(typ))])
                            for guard, typ in type_cases]))
                    else:
                        result_bindings.append(CppVarDecl(name=result_name, type=return_type,
                                                          init_expr=_res_default_init(return_type)))
                    from alforce.abi.names import char_length_fn_name as _clfn_res
                    from alforce.hir.semantic_values import IntrinsicCategory as _IC_res, IntrinsicTypeExpr as _ITE_res
                    set_len_cases: list[tuple[GuardID, list[CppStatement]]] = []
                    for case_sc, (g_tc, typ_tc) in zip(active_types, type_cases):
                        if isinstance(typ_tc, CppStringType) and typ_tc.pointer_view and not typ_tc.deferred:
                            len_arg_sc: CppExpression | None = None
                            if (
                                isinstance(case_sc.value, _ITE_res)
                                and case_sc.value.category is _IC_res.CHARACTER
                                and isinstance(case_sc.value.character_length, SpecificationCharacterLength)
                            ):
                                len_arg_sc = CppFunctionCall(
                                    name=_clfn_res(),
                                    args=[
                                        lower_bound_expr(
                                            program,
                                            case_sc.value.character_length.expression_node,
                                            int_width,
                                            real_width,
                                            None,
                                            optional_bindings=optional,
                                        )
                                    ],
                                )
                            elif typ_tc.length > 0:
                                len_arg_sc = CppLiteral(value=str(typ_tc.length))
                            if len_arg_sc is not None:
                                set_len_cases.append(
                                    (
                                        g_tc,
                                        [
                                            CppExprStmt(
                                                expr_obj=CppMethodCall(
                                                    target=CppVariableRef(name=result_name),
                                                    method="set_len",
                                                    args=[len_arg_sc],
                                                )
                                            )
                                        ],
                                    )
                                )
                    if len(set_len_cases) == 1:
                        result_post_slot_stmts.extend(set_len_cases[0][1])
                    elif set_len_cases:
                        result_post_slot_stmts.extend(guarded_statements(program, arena, domain, set_len_cases))
        elif result_case.kind is ResultKind.CHARACTER_BUFFER:
            slot_name = result_var_name(unit_name)
            params.append(CppParam(name=slot_name, cpp_name=slot_name,
                                   type=CppFundamentalType('void', 0), is_void_ptr=True))
            length_name = hidden_len_param_name(slot_name)
            params.append(CppParam(name=length_name, cpp_name=length_name,
                                   type=CppNamedType(name=f2c_len_type_name()), is_void_ptr=False))
            ptr = param_void_ptr_name(params[-2])
            result_entries: list[tuple[GuardID, CppType, CppExpression | None, bool]] = []
            for case in active_types:
                init_expr: CppExpression = CppFunctionCall(name=fstring_view_type_name(), args=[
                    CppStaticCast(target_type='char*', inner=CppVariableRef(name=ptr)),
                    _char_length(case.value, slot_name)])
                result_entries.append((case.guard, CppNamedType(name=fstring_view_type_name()),
                                       init_expr, False))
            result_bindings.extend(guarded_statements(program, arena, domain, [
                (guard, [CppVarDecl(name=result_name, type=typ, init_expr=init)])
                for guard, typ, init, _ in result_entries]))
        elif result_case.kind is ResultKind.ARRAY_BUFFER:
            params.append(CppParam(name=ARRAY_RESULT_PARAM_NAME, cpp_name=ARRAY_RESULT_PARAM_NAME,
                                   type=CppFundamentalType('void', 0), is_void_ptr=True))
            decl = program.entity(result_case.entity).declarations[0]
            ptr = param_void_ptr_name(params[-1])
            result_entries_stmts: list[tuple[GuardID, list[CppStatement]]] = []
            for type_case in decl.type.cases:
                for shape_case in decl.shape.cases:
                    guard = arena.and_(domain, type_case.guard, shape_case.guard)
                    if arena.satisfiable(guard) is Proof.NO or not isinstance(shape_case.value, ShapeSpec):
                        continue
                    from alforce.hir.semantic_values import IntrinsicCategory as _IC_ab, IntrinsicTypeExpr as _ITE_ab, SpecificationCharacterLength as _SCL_ab
                    is_dyn_char_ab = (
                        isinstance(type_case.value, _ITE_ab)
                        and type_case.value.category is _IC_ab.CHARACTER
                        and isinstance(type_case.value.character_length, _SCL_ab)
                    )
                    if is_dyn_char_ab:
                        from alforce.type_mapping import fstring_dyn_type_name as _fdtn_ab
                        elem = _fdtn_ab()
                    else:
                        elem = emit_type(type_expr_to_cpp(type_case.value, int_width, real_width, program=program))
                    arm_stmts: list[CppStatement] = []
                    dim_local_vars: dict[str, str] | None = None
                    clen_var = "_f2c_res_char_len"
                    if is_dyn_char_ab:
                        from alforce.abi.names import char_length_fn_name as _clfn_ab
                        from alforce.cpp_ir.nodes import CppFor as _CppFor_ab
                        from alforce.lowering.bound_expr import lower_bound_expr as _lbe_ab
                        assert isinstance(type_case.value, _ITE_ab) and isinstance(type_case.value.character_length, _SCL_ab)
                        clen_expr = _lbe_ab(
                            program, type_case.value.character_length.expression_node,
                            int_width, real_width, None, optional_bindings=optional,
                        )
                        cview_var = "_f2c_res_char_view"
                        arm_stmts.append(
                            CppVarDecl(
                                name=clen_var,
                                type=CppNamedType(name=f2c_len_type_name()),
                                init_expr=CppFunctionCall(name=_clfn_ab(), args=[clen_expr]),
                            )
                        )
                        arm_stmts.append(
                            CppVarDecl(
                                name=cview_var,
                                type=CppNamedType(name=fstring_view_type_name()),
                                init_expr=CppFunctionCall(
                                    name=fstring_view_type_name(),
                                    args=[
                                        CppStaticCast(target_type="char*", inner=CppLiteral(value="nullptr")),
                                        CppVariableRef(name=clen_var),
                                    ],
                                ),
                            )
                        )
                        dim_local_vars = {result_name.lower(): cview_var}
                    extents, lbs = _array_dimensions(
                        program, shape_case.value, int_width, real_width, local_vars=dim_local_vars
                    )
                    data = CppFunctionCall(name=array_result_data_name(elem, len(extents)),
                                           args=[CppVariableRef(name=ptr)])
                    init_expr = CppTemplateInstantiation(template_name=ARR_TEMPLATE,
                        template_args=[elem, str(len(extents))],
                        ctor_args=[data, _array_arg(extents), _array_arg(lbs)])
                    arm_stmts.append(
                        CppVarDecl(name=result_name, type=CppNamedType(name=arr_type_name(elem, len(extents))),
                                   init_expr=init_expr)
                    )
                    if is_dyn_char_ab:
                        idx_v = "_f2c_res_ci"
                        arm_stmts.append(
                            _CppFor_ab(
                                init=f"size_t {idx_v} = 0",
                                cond_obj=CppBinaryOp(
                                    left=CppVariableRef(name=idx_v),
                                    op=" < ",
                                    right=CppMethodCall(target=CppVariableRef(name=result_name), method="capacity", args=[]),
                                ),
                                incr=f"++{idx_v}",
                                body=[
                                    CppExprStmt(
                                        expr_obj=CppMethodCall(
                                            target=CppMethodCall(
                                                target=CppVariableRef(name=result_name),
                                                method="flat_elem",
                                                args=[CppVariableRef(name=idx_v)],
                                            ),
                                            method="resize",
                                            args=[CppVariableRef(name=clen_var)],
                                        )
                                    )
                                ],
                            )
                        )
                    result_entries_stmts.append((guard, arm_stmts))
            result_bindings.extend(guarded_statements(program, arena, domain, result_entries_stmts))
        elif result_case.kind is ResultKind.DESCRIPTOR:
            slot_name = result_var_name(unit_name)
            length_name = hidden_len_param_name(slot_name)
            params.append(
                CppParam(
                    name=slot_name,
                    cpp_name=slot_name,
                    type=CppFundamentalType('void', 0),
                    is_void_ptr=True,
                    alloc_char_len_name=length_name,
                )
            )
            ptr = param_void_ptr_name(params[-1])
            scope_var_name = f"_f2c_res_scope_{result_name}"
            result_bindings.append(
                CppVarDecl(
                    name=result_name,
                    type=CppNamedType(name=fortran_char_type_name()),
                )
            )
            result_bindings.append(
                CppVarDecl(
                    name=scope_var_name,
                    type=CppNamedType(name=alloc_char_result_scope_type_name()),
                    init_expr=CppFunctionCall(
                        name=alloc_char_result_scope_type_name(),
                        args=[
                            CppVariableRef(name=result_name),
                            CppFunctionCall(
                                name=alloc_char_res_args_macro_name(),
                                args=[CppVariableRef(name=ptr), CppVariableRef(name=length_name)],
                                is_intrinsic=True,
                            ),
                        ],
                    ),
                )
            )
        elif result_case.kind is ResultKind.ALLOC_ARRAY_DESCRIPTOR:
            params.append(CppParam(name=ARRAY_RESULT_PARAM_NAME, cpp_name=ARRAY_RESULT_PARAM_NAME,
                                   type=CppFundamentalType('void', 0), is_void_ptr=True))
            ptr = param_void_ptr_name(params[-1])
            decl_aa = res_decls[0]
            scope_t_aa = alloc_array_result_scope_type_name()
            scope_var_aa = f"_f2c_res_scope_{result_name}"
            aa_entries_stmts: list[tuple[GuardID, list[CppStatement]]] = []
            for type_case in active_types:
                for shape_case in decl_aa.shape.cases:
                    guard_aa = arena.and_(domain, type_case.guard, shape_case.guard)
                    if arena.satisfiable(guard_aa) is Proof.NO or not isinstance(shape_case.value, ShapeSpec):
                        continue
                    elem_t_aa, elem_aa, rank_aa = alloc_array_result_elem_and_rank(
                        type_case.value, shape_case.value, int_width, real_width, program=program,
                    )
                    desc_type_aa = CppNamedType(name=fortran_descriptor_type_name(elem_aa, rank_aa))
                    scope_name_aa = f"{scope_t_aa}<{elem_aa}, {rank_aa}>"
                    aa_entries_stmts.append(
                        (
                            guard_aa,
                            [
                                CppVarDecl(
                                    name=result_name,
                                    type=desc_type_aa,
                                    init_expr=CppInitializerList(elements=[]),
                                ),
                                CppVarDecl(
                                    name=scope_var_aa,
                                    type=CppTemplateType(
                                        kind=KIND_ALLOC_ARRAY_RESULT_SCOPE,
                                        name=scope_name_aa,
                                        element_type=elem_t_aa,
                                        rank=rank_aa,
                                    ),
                                    init_expr=CppFunctionCall(
                                        name=scope_name_aa,
                                        args=[CppVariableRef(name=result_name), CppVariableRef(name=ptr)],
                                    ),
                                    init_direct=True,
                                ),
                            ],
                        )
                    )
            result_bindings.extend(guarded_statements(program, arena, domain, aa_entries_stmts))
        else:
            raise ValueError('unsupported procedure result protocol')
    elif not isinstance(result_case, NoResult):
        raise ValueError('unknown procedure result protocol')

    from alforce.hir.semantic_plans import FormalSlot
    from alforce.hir.semantic_values import TypeExpr
    from alforce.intrinsics import runtime_name

    proc_res_tmp_counter: list[int] = [0]

    all_formal_slots = [*active_plan.formal_slots, *(entry_extra_slot_groups or ())]
    _nullable_entry_eids = entry_nullable_dummy_eids or set()

    def lower_formal(slot: FormalSlot, formal_guard: GuardID,
                     type_choice: TypeExpr | None,
                     direct_spec: DirectInternalDummy | None = None) -> tuple[CppParam, list[CppStatement], bool]:
        is_entry_null = slot.dummy_entity in _nullable_entry_eids
        name = program.name_for(slot.dummy_entity, formal_guard, arena).emitted_name
        if direct_spec is not None:
            if direct_spec.kind == "scalar":
                scalar_type: CppType = (
                    CppReferenceType(pointee_type=direct_spec.cpp_type)
                    if direct_spec.is_const
                    else CppReferenceType(
                        pointee_type=CppFundamentalType("auto", 0),
                        is_rvalue=True,
                    )
                )
                return (
                    CppParam(
                        name=name,
                        cpp_name=name,
                        type=scalar_type,
                        is_void_ptr=False,
                        is_const=direct_spec.is_const,
                    ),
                    [],
                    False,
                )
            if direct_spec.kind == "ptr_array":
                stmts_pa: list[CppStatement] = (
                    [CppExprStmt(expr_obj=CppMethodCall(target=CppVariableRef(name=name), method="nullify", args=[]))]
                    if direct_spec.intent_out
                    else []
                )
                # F2018 8.5.10 p2: INTENT(IN) on a POINTER dummy locks its association,
                # not its target; ptr_array has deep constness, so match
                # ptr_array_dummy_scope::ref() by binding a non-const reference.
                return (
                    CppParam(
                        name=name,
                        cpp_name=name,
                        type=CppReferenceType(pointee_type=direct_spec.cpp_type),
                        is_void_ptr=False,
                        is_const=False,
                    ),
                    stmts_pa,
                    True,
                )
            if direct_spec.needs_1based_view:
                from alforce.abi.names import direct_1based_view_fn_name

                pname = f"_p_{name}"
                return (
                    CppParam(
                        name=pname,
                        cpp_name=pname,
                        type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0)),
                        is_void_ptr=False,
                        is_const=True,
                    ),
                    [
                        CppVarDecl(
                            name=name,
                            type=CppFundamentalType("decltype(auto)", 0),
                            init_expr=CppFunctionCall(
                                name=direct_1based_view_fn_name(),
                                args=[CppVariableRef(name=pname)],
                            ),
                        )
                    ],
                    True,
                )
            return (
                CppParam(
                    name=name,
                    cpp_name=name,
                    type=CppReferenceType(
                        pointee_type=CppFundamentalType("auto", 0),
                        is_rvalue=True,
                    ),
                    is_void_ptr=False,
                    is_const=False,
                ),
                [],
                True,
            )
        declaration = program.entity(slot.dummy_entity).declarations[0]
        slot_bindings: list[CppStatement] = []
        post_cases: list[tuple[GuardID, list[CppStatement]]] = []
        types = declaration.type.cases
        selected_types = [case.value for case in types if arena.satisfiable(arena.and_(formal_guard, case.guard)) is not Proof.NO]
        if not selected_types:
            raise ValueError("formal slot has no type under its guard")
        first_type = type_expr_to_cpp(type_choice or selected_types[0], int_width, real_width, program=program)
        if slot.representation is PassingKind.BY_VALUE:
            param = CppParam(name=name, cpp_name=name, type=first_type,
                             is_void_ptr=False, is_value=True, is_optional=slot.optional)
            if slot.optional:
                optional.optional_value_flags[slot.dummy_entity] = hidden_present_param_name(name)
        else:
            slot_role = next(
                (rc.value for rc in declaration.role.cases if arena.satisfiable(arena.and_(formal_guard, rc.guard)) is not Proof.NO),
                None,
            )
            slot_is_desc_shape = any(
                isinstance(sc.value, ShapeSpec)
                and any(fc.value in (ShapeForm.ASSUMED_SHAPE, ShapeForm.ASSUMED_RANK) for fc in sc.value.form.cases)
                for sc in declaration.shape.cases
            ) or (slot_role is not None and (slot_role.allocatable or slot_role.pointer))
            c_abi = None if slot_is_desc_shape else (bind_c_interop_element_type(first_type) if is_bind_c else None)
            deferred_alloc_char_dummy = (
                not is_bind_c
                and not is_entry_null
                and slot.representation is not PassingKind.BY_VALUE
                and slot_role is not None
                and slot_role.entity_kind is not EntityKind.PROCEDURE
                and not slot_role.external
                and _slot_is_deferred_alloc_char_dummy(program, arena, slot, formal_guard)
            )
            param = CppParam(
                name=name,
                cpp_name=name,
                type=CppFundamentalType('void', 0),
                is_void_ptr=True,
                is_bind_c_byaddr=is_bind_c,
                bind_c_abi_type=c_abi,
                is_const=bind_c_const_pointee(
                    first_type if c_abi is not None else None,
                    scalar=not any(isinstance(sc.value, ShapeSpec) for sc in declaration.shape.cases),
                    intent_in=slot.intent is IntentMode.IN),
            )
            ptr = param_void_ptr_name(param)
            entries: list[tuple[GuardID, CppType, CppExpression | None, bool]] = []
            absent_entries: list[tuple[GuardID, CppType, CppExpression | None, bool]] = []
            present_entries: list[tuple[GuardID, list[CppStatement]]] = []
            alloc_char_bind_cases: list[tuple[GuardID, list[CppStatement]]] = []
            init: CppExpression
            is_proc_dummy = bool(
                slot.dummy_entity.kind is EntityKind.PROCEDURE
                or (slot_role is not None and (slot_role.entity_kind is EntityKind.PROCEDURE or slot_role.external))
            )
            is_proc_ptr_dummy = bool(slot.dummy_entity.kind is EntityKind.PROCEDURE and slot_role and slot_role.pointer)
            is_dyn_dummy = slot_role is not None and not is_proc_dummy and (
                slot_role.allocatable or slot_role.pointer or slot_role.polymorphic
            )
            for case in types:
                cpp_type = type_expr_to_cpp(case.value, int_width, real_width, program=program)
                for shape_case in declaration.shape.cases:
                    guard = arena.and_(formal_guard, case.guard, shape_case.guard)
                    if arena.satisfiable(guard) is Proof.NO:
                        continue
                    post_case: list[CppStatement] = []
                    shape = shape_case.value
                    if slot.optional:
                        optional.optional_ptr_names[slot.dummy_entity] = ptr
                        if param.is_const:
                            optional.optional_const_ptrs.add(slot.dummy_entity)
                    from alforce.hir.semantic_values import DerivedTypeExpr as _DTE_p, UnlimitedPolymorphicTypeExpr as _UPTE_p
                    is_poly_case = not is_proc_dummy and (
                        isinstance(case.value, _UPTE_p)
                        or (isinstance(case.value, _DTE_p) and case.value.polymorphic)
                    )
                    is_deferred_alloc_char_case = (
                        deferred_alloc_char_dummy
                        and slot_role is not None
                        and is_deferred_alloc_char_dummy(
                            case.value,
                            allocatable=slot_role.allocatable,
                            pointer=slot_role.pointer,
                            optional=slot.optional,
                            by_value=slot.representation is PassingKind.BY_VALUE,
                            bind_c=False,
                        )
                    )
                    if is_deferred_alloc_char_case and slot_role is not None:
                        length_name = hidden_len_param_name(name)
                        bind_name = f"_f2c_bind_{name}"
                        intent_out = slot.intent is IntentMode.OUT
                        intent_in = slot.intent is IntentMode.IN
                        is_ptr_char_case = bool(slot_role.pointer and not slot_role.allocatable)
                        scope_type_name = (
                            ptr_char_dummy_scope_type_name()
                            if is_ptr_char_case
                            else alloc_char_dummy_scope_type_name()
                        )
                        ref_type_name = (
                            fstring_view_type_name()
                            if is_ptr_char_case
                            else fortran_char_type_name()
                        )
                        alloc_char_bind_cases.append(
                            (
                                guard,
                                [
                                    CppVarDecl(
                                        name=bind_name,
                                        type=CppNamedType(name=scope_type_name),
                                        init_expr=CppFunctionCall(
                                            name=scope_type_name,
                                            args=[
                                                CppFunctionCall(
                                                    name=alloc_char_dummy_args_macro_name(),
                                                    args=[
                                                        CppVariableRef(name=ptr),
                                                        CppVariableRef(name=length_name),
                                                    ],
                                                    is_intrinsic=True,
                                                ),
                                                CppLiteral(value="true" if intent_out else "false"),
                                                CppLiteral(value="true" if intent_in else "false"),
                                            ],
                                        ),
                                    ),
                                    CppVarDecl(
                                        name=name,
                                        type=CppReferenceType(
                                            pointee_type=CppNamedType(name=ref_type_name)
                                        ),
                                        init_expr=CppMethodCall(
                                            target=CppVariableRef(name=bind_name),
                                            method="ref",
                                            args=[],
                                        ),
                                    ),
                                ],
                            )
                        )
                        if intent_out and not is_ptr_char_case:
                            from alforce.lowering.bound_final import emit_intent_out_reset

                            post_case.extend(
                                emit_intent_out_reset(
                                    program,
                                    name,
                                    case.value,
                                    shape,
                                    slot_role,
                                    is_optional=slot.optional,
                                    ptr_param=ptr,
                                    guard=guard,
                                    int_width=int_width,
                                    real_width=real_width,
                                    counter=proc_res_tmp_counter,
                                )
                            )
                    elif (is_dyn_dummy or is_poly_case) and slot_role is not None:
                        dyn_cpp = decl_cpp_type(case.value, shape, slot_role, int_width, real_width, program=program)
                        is_ar_d = isinstance(shape, ShapeSpec) and any(
                            c.value is ShapeForm.ASSUMED_RANK for c in shape.form.cases
                        )
                        is_as_d = isinstance(shape, ShapeSpec) and any(
                            c.value is ShapeForm.ASSUMED_SHAPE for c in shape.form.cases
                        )
                        if is_poly_case and is_ar_d:
                            desc_type = poly_array_type_name(
                                0, "" if isinstance(case.value, _UPTE_p) else emit_type(cpp_type)
                            )
                        elif isinstance(shape, ShapeSpec) and slot_role.allocatable and not is_poly_case:
                            rank = 0 if is_ar_d else len(shape.dimensions)
                            elem = fstring_type_name(0) if isinstance(cpp_type, CppStringType) else emit_type(cpp_type)
                            desc_type = fortran_descriptor_type_name(elem, rank)
                        else:
                            desc_type = emit_type(dyn_cpp)
                        deref = CppPtrDeref(ptr_name=ptr, target_type=desc_type)
                        if (
                            not is_poly_case
                            and is_ptr_array_descriptor_type(dyn_cpp)
                            and isinstance(dyn_cpp, CppTemplateType)
                            and dyn_cpp.rank >= 0
                            and dyn_cpp.element_type is not None
                        ):
                            bind_name = f"_f2c_bind_{name}"
                            pa_elem_s = emit_type(dyn_cpp.element_type)
                            scope_type_name = f"{ptr_array_dummy_scope_type_name()}<{pa_elem_s}, {dyn_cpp.rank}>"
                            intent_out = slot.intent is IntentMode.OUT
                            intent_in = slot.intent is IntentMode.IN
                            alloc_char_bind_cases.append(
                                (
                                    guard,
                                    [
                                        CppVarDecl(
                                            name=bind_name,
                                            type=CppTemplateType(
                                                kind=KIND_PTR_ARRAY_DUMMY_SCOPE,
                                                name=scope_type_name,
                                                element_type=dyn_cpp.element_type,
                                                rank=dyn_cpp.rank,
                                            ),
                                            init_expr=CppFunctionCall(
                                                name=scope_type_name,
                                                args=[
                                                    CppVariableRef(name=ptr),
                                                    CppLiteral(value="true" if intent_out else "false"),
                                                    CppLiteral(value="true" if intent_in else "false"),
                                                ],
                                            ),
                                            init_direct=True,
                                        ),
                                        CppVarDecl(
                                            name=name,
                                            type=CppReferenceType(
                                                pointee_type=CppNamedType(name=desc_type)
                                            ),
                                            init_expr=CppMethodCall(
                                                target=CppVariableRef(name=bind_name),
                                                method="ref",
                                                args=[],
                                            ),
                                        ),
                                    ],
                                )
                            )
                        elif (
                            is_poly_case
                            and isinstance(shape, ShapeSpec)
                            and shape.dimensions
                            and not is_ar_d
                            and not is_as_d
                            and not slot_role.allocatable
                            and not slot_role.pointer
                        ):
                            sh_extents, sh_lbs = _array_dimensions(program, shape, int_width, real_width)
                            sh_ext_list = CppInitializerList(
                                elements=[CppStaticCast(target_type="ptrdiff_t", inner=ex) for ex in sh_extents]
                            )
                            sh_lb_list = CppInitializerList(
                                elements=[CppStaticCast(target_type="ptrdiff_t", inner=lb) for lb in sh_lbs]
                            )
                            src_desc_expr: CppExpression = deref
                            if slot.optional:
                                absent = f'_f2c_absent_{name}'
                                absent_entries.append((guard, CppNamedType(name=desc_type),
                                                       CppInitializerList(elements=[]), False))
                                src_desc_expr = CppConditional(
                                    condition=CppVariableRef(name=ptr),
                                    when_true=deref,
                                    when_false=CppVariableRef(name=absent),
                                )
                            shaped_init = CppFunctionCall(
                                name=poly_array_shaped_fn_name(),
                                args=[src_desc_expr, sh_ext_list, sh_lb_list],
                            )
                            entries.append((guard, CppNamedType(name=desc_type), shaped_init, False))
                        else:
                            if slot.optional or slot_role.pointer:
                                absent = f'_f2c_absent_{name}'
                                absent_entries.append((guard, CppNamedType(name=desc_type),
                                                       CppInitializerList(elements=[]), False))
                                init = CppConditional(condition=CppVariableRef(name=ptr), when_true=deref,
                                                      when_false=CppVariableRef(name=absent))
                            else:
                                init = deref
                            entries.append((guard, CppReferenceType(pointee_type=CppNamedType(name=desc_type)), init, False))
                        if slot.intent is IntentMode.OUT:
                            from alforce.lowering.bound_final import emit_intent_out_reset
                            post_case.extend(
                                emit_intent_out_reset(
                                    program,
                                    name,
                                    case.value,
                                    shape,
                                    slot_role,
                                    is_optional=slot.optional,
                                    ptr_param=ptr,
                                    guard=guard,
                                    int_width=int_width,
                                    real_width=real_width,
                                    counter=proc_res_tmp_counter,
                                )
                            )
                    elif not isinstance(shape, ShapeSpec) and isinstance(cpp_type, CppStringType):
                        addr: CppExpression = CppStaticCast(target_type='char*', inner=CppVariableRef(name=ptr))
                        length = _char_length(case.value, name)
                        char_len_obj = getattr(case.value, 'character_length', None)
                        if isinstance(char_len_obj, SpecificationCharacterLength):
                            from alforce.hir.semantic_values import ReferenceID as _RefID_cl
                            from alforce.hir.source_model import (
                                SourceChild as _SC_cl,
                                SourceChoice as _SCh_cl,
                                SourceMappingValue as _SMV_cl,
                                SourceSequenceValue as _SSV_cl,
                            )
                            dummy_idx_by_eid = {
                                sc_cl.value.dummy_entity: sg_i
                                for sg_i, sg_cl in enumerate(all_formal_slots)
                                for sc_cl in sg_cl.cases
                            }
                            cur_d_idx = dummy_idx_by_eid.get(slot.dummy_entity, -1)
                            spec_deps_ready = True
                            st_cl: list[object] = [_SC_cl(char_len_obj.expression_node)]
                            while st_cl and spec_deps_ready:
                                it_cl = st_cl.pop()
                                if isinstance(it_cl, _SC_cl):
                                    bn_cl = program.node(it_cl.node_id)
                                    if isinstance(bn_cl.records, tuple):
                                        for r_cl in bn_cl.records:
                                            if isinstance(r_cl, _RefID_cl):
                                                for tc_cl in program.reference(r_cl).targets.cases:
                                                    if tc_cl.value in dummy_idx_by_eid and dummy_idx_by_eid[tc_cl.value] >= cur_d_idx:
                                                        spec_deps_ready = False
                                                        break
                                    for fld_cl in bn_cl.syntax.source.fields:
                                        st_cl.extend(fld_cl.items)
                                elif isinstance(it_cl, _SSV_cl):
                                    st_cl.extend(it_cl.items)
                                elif isinstance(it_cl, _SMV_cl):
                                    st_cl.extend(me_cl.value for me_cl in it_cl.entries)
                                elif isinstance(it_cl, _SCh_cl):
                                    for alt_cl in it_cl.alternatives:
                                        st_cl.extend(alt_cl.items)
                            if spec_deps_ready:
                                raw_spec_len = lower_bound_expr(
                                    program,
                                    char_len_obj.expression_node,
                                    int_width,
                                    real_width,
                                )
                                length = CppFunctionCall(
                                    name='std::max<long long>',
                                    args=[
                                        CppLiteral(value='0LL'),
                                        CppStaticCast(target_type='long long', inner=raw_spec_len),
                                    ],
                                    is_intrinsic=True,
                                )
                        if slot.optional or is_entry_null:
                            addr = CppConditional(condition=CppVariableRef(name=ptr), when_true=addr,
                                                  when_false=CppLiteral(value='nullptr'))
                            length = CppConditional(condition=CppVariableRef(name=ptr), when_true=length,
                                                    when_false=CppLiteral(value='0'))
                        view = fstring_view_type_name()
                        entries.append((guard, CppNamedType(name=view), CppFunctionCall(name=view,
                                        args=[addr, length]), False))
                    elif isinstance(shape, ShapeSpec):
                        rank = len(shape.dimensions)
                        elem = emit_type(cpp_type)
                        is_assumed_rank = any(
                            c.value is ShapeForm.ASSUMED_RANK
                            for c in shape.form.cases
                        )
                        desc = is_assumed_rank or any(
                            c.value is ShapeForm.ASSUMED_SHAPE
                            for c in shape.form.cases
                        )
                        desc_rank = 0 if is_assumed_rank else rank
                        view_spec = (
                            _static_dummy_view_spec(shape, guard, arena)
                            if not desc and isinstance(cpp_type, CppFundamentalType)
                            else None
                        )
                        extents, lbs = (
                            _array_dimensions(program, shape, int_width, real_width, for_dummy_view=not desc)
                            if view_spec is None
                            else ([], [])
                        )
                        if isinstance(cpp_type, CppStringType):
                            view = fstrs_view_type_name()
                            length = _char_length(case.value, name)
                            if slot.optional or is_entry_null:
                                length = CppConditional(condition=CppVariableRef(name=ptr),
                                                        when_true=length, when_false=CppLiteral(value='0'))
                            if desc:
                                desc_type = fortran_descriptor_type_name(fstring_type_name(0), desc_rank)
                                desc_ref: CppExpression = CppPtrDeref(ptr_name=ptr, target_type=desc_type)
                                if slot.optional:
                                    pres_cond_name = ptr
                                    if not is_dyn_dummy and not is_proc_dummy:
                                        flag_name = hidden_present_param_name(name)
                                        optional.optional_value_flags[slot.dummy_entity] = flag_name
                                        present_entries.append((guard, [CppVarDecl(
                                            name=flag_name,
                                            type=CppFundamentalType('bool', 1),
                                            init_expr=CppTemplateInstantiation(
                                                template_name=desc_present_fn_name(),
                                                template_args=[desc_type],
                                                ctor_args=[CppVariableRef(name=ptr)],
                                            ),
                                        )]))
                                        pres_cond_name = flag_name
                                    absent = f'_f2c_absent_{name}'
                                    absent_entries.append((guard, CppNamedType(name=desc_type),
                                                           CppInitializerList(elements=[]), False))
                                    desc_ref = CppConditional(condition=CppVariableRef(name=pres_cond_name),
                                                              when_true=desc_ref,
                                                              when_false=CppVariableRef(name=absent))
                                char_lbs: list[CppExpression] = [CppStaticCast(target_type='ptrdiff_t', inner=lb) for lb in lbs]
                                init = CppFunctionCall(name=as_char_array_fn_name(),
                                                       args=[desc_ref, length,
                                                             CppInitializerList(elements=char_lbs)])
                            else:
                                char_extents: list[CppExpression] = [CppStaticCast(target_type='ptrdiff_t', inner=ext) for ext in extents]
                                char_lbs = [CppStaticCast(target_type='ptrdiff_t', inner=lb) for lb in lbs]
                                init = CppFunctionCall(name=view, args=[
                                    CppStaticCast(target_type='char*', inner=CppVariableRef(name=ptr)),
                                    length, CppInitializerList(elements=char_extents),
                                    CppInitializerList(elements=char_lbs)])
                            entries.append((guard, CppNamedType(name=view), init, False))
                        elif desc:
                            desc_type = fortran_descriptor_type_name(elem, desc_rank)
                            deref = CppPtrDeref(ptr_name=ptr, target_type=desc_type)
                            # F2018 8.5.8.3: assumed-shape dummy lower bounds come
                            # from the dummy declaration (default 1 when omitted),
                            # never from the caller's descriptor, and rebasing must
                            # not mutate the caller's descriptor.
                            rebase_bounds = (not is_assumed_rank) and bool(shape.dimensions)
                            init = deref
                            pres_cond_name = ptr
                            if slot.optional or is_entry_null:
                                if slot.optional and not is_dyn_dummy and not is_proc_dummy:
                                    flag_name = hidden_present_param_name(name)
                                    optional.optional_value_flags[slot.dummy_entity] = flag_name
                                    present_entries.append((guard, [CppVarDecl(
                                        name=flag_name,
                                        type=CppFundamentalType('bool', 1),
                                        init_expr=CppTemplateInstantiation(
                                            template_name=desc_present_fn_name(),
                                            template_args=[desc_type],
                                            ctor_args=[CppVariableRef(name=ptr)],
                                        ),
                                    )]))
                                    pres_cond_name = flag_name
                                absent = f'_f2c_absent_{name}'
                                absent_entries.append((guard, CppNamedType(name=desc_type),
                                                       CppInitializerList(elements=[]), False))
                                init = CppConditional(condition=CppVariableRef(name=pres_cond_name), when_true=deref,
                                                      when_false=CppVariableRef(name=absent))
                            typ = CppNamedType(name=desc_type) if rebase_bounds else CppReferenceType(
                                pointee_type=CppNamedType(name=desc_type))
                            entries.append((guard, typ, init, False))
                            if rebase_bounds:
                                rebase: list[CppStatement] = [CppExprStmt(expr_obj=CppMethodCall(target=CppVariableRef(name=name),
                                           method='set_lbound', args=[CppLiteral(value=str(i)), lb]))
                                          for i, lb in enumerate(lbs)]
                                if slot.optional or is_entry_null:
                                    post_case.append(CppIf(cond_obj=CppVariableRef(name=pres_cond_name), then_body=rebase))
                                else:
                                    post_case.extend(rebase)
                        elif view_spec is not None:
                            addr = CppStaticCast(target_type=f'{elem}*', inner=CppVariableRef(name=ptr))
                            template_args = [elem, str(rank), array_extent_type_name(view_spec)]
                            array_type = farrs_view_type_name(elem, view_spec)
                            init = CppTemplateInstantiation(template_name=ARR_TEMPLATE,
                                    template_args=template_args, ctor_args=[addr])
                            entries.append((guard, CppNamedType(name=array_type), init, False))
                        elif is_bind_c:
                            addr = CppStaticCast(target_type=f'{elem}*', inner=CppVariableRef(name=ptr))
                            template_args = [elem, str(rank)]
                            ctor_args: list[CppExpression] = [addr]
                            array_type = arr_type_name(elem, rank)
                            all_one_lbs = all(isinstance(lb, CppLiteral) and lb.value == "1" for lb in lbs)
                            ctor_args.append(_array_arg(extents))
                            if not all_one_lbs:
                                ctor_args.append(_array_arg(lbs))
                            init = CppTemplateInstantiation(template_name=ARR_TEMPLATE,
                                    template_args=template_args, ctor_args=ctor_args)
                            entries.append((guard, CppNamedType(name=array_type), init, False))
                        else:
                            def _plain_dim(expr: CppExpression) -> CppExpression:
                                if (
                                    isinstance(expr, CppStaticCast)
                                    and expr.target_type == "int"
                                    and expr.inner is not None
                                ):
                                    return expr.inner
                                return expr

                            plain_extents = [_plain_dim(e) for e in extents]
                            plain_lbs = [_plain_dim(lb) for lb in lbs]
                            all_one_lbs = all(isinstance(lb, CppLiteral) and lb.value == "1" for lb in plain_lbs)
                            if all_one_lbs:
                                init = CppFunctionCall(
                                    name=array_view_func_name(elem),
                                    args=[CppVariableRef(name=ptr), *plain_extents],
                                )
                            else:
                                dims_fn = array_dims_func_name()
                                init = CppFunctionCall(
                                    name=array_view_lb_func_name(elem),
                                    args=[
                                        CppVariableRef(name=ptr),
                                        CppFunctionCall(name=dims_fn, args=plain_extents),
                                        CppFunctionCall(name=dims_fn, args=plain_lbs),
                                    ],
                                )
                            entries.append((guard, CppNamedType(name="auto"), init, False))
                    else:
                        if is_proc_ptr_dummy:
                            entries.append((
                                guard,
                                CppReferenceType(pointee_type=CppPointerType(pointee_type=CppFundamentalType("void", 0))),
                                CppPtrDeref(ptr_name=ptr, target_type="void*"),
                                False,
                            ))
                        elif slot.dummy_entity.kind is EntityKind.PROCEDURE or any(rc.value.external for rc in declaration.role.cases):
                            from alforce.hir.semantic_plans import BoundProcedureTarget, ExternalContract

                            has_alt_ret_dummy = False
                            is_sub_dummy = False
                            is_buf_dummy = False
                            matched_res_proto = None
                            matched_tgt_proto = None
                            for op_d in program.call_plans_for_target(slot.dummy_entity):
                                for vc_d in op_d.variant.cases:
                                    tgt_d = vc_d.value.target
                                    is_tgt_d = (
                                        (isinstance(tgt_d, ExternalContract) and tgt_d.known_procedure == slot.dummy_entity)
                                        or (isinstance(tgt_d, BoundProcedureTarget) and tgt_d.entity == slot.dummy_entity)
                                    )
                                    if not is_tgt_d:
                                        continue
                                    if isinstance(vc_d.value.continuation, AlternateReturnContinuation):
                                        has_alt_ret_dummy = True
                                    elif isinstance(vc_d.value.result, NoResult):
                                        is_sub_dummy = True
                                    elif isinstance(vc_d.value.result, ResultProtocol):
                                        matched_res_proto = vc_d.value.result
                                        matched_tgt_proto = tgt_d
                                        if vc_d.value.result.kind in (
                                            ResultKind.ARRAY_BUFFER,
                                            ResultKind.CHARACTER_BUFFER,
                                            ResultKind.DESCRIPTOR,
                                            ResultKind.ALLOC_ARRAY_DESCRIPTOR,
                                        ):
                                            is_buf_dummy = True
                            is_void_dummy_proc = isinstance(cpp_type, CppStringType) or is_buf_dummy or (is_sub_dummy and not has_alt_ret_dummy)
                            if is_void_dummy_proc:
                                init = CppLiteral(
                                    value=(
                                        f"[{ptr}](auto... _args) -> void {{\n"
                                        f"        reinterpret_cast<void(*)(decltype(_args)...)>({ptr})(_args...);\n"
                                        f"    }}"
                                    )
                                )
                            else:
                                ret_t_str = default_int_type_name(4) if has_alt_ret_dummy else emit_type(cpp_type)
                                if not has_alt_ret_dummy and isinstance(matched_res_proto, ResultProtocol) and matched_res_proto.kind is ResultKind.VALUE:
                                    from alforce.hir.semantic_values import DerivedTypeExpr as _DTE_dp, IntentMode as _IM_dp, Role as _Role_dp, UnlimitedPolymorphicTypeExpr as _UPTE_dp
                                    res_te_d = guarded_case_value_or_none(matched_res_proto.type, guard, arena) if matched_res_proto.type.cases else None
                                    res_decls_d = program.entity(matched_res_proto.entity).declarations if program.has_entity(matched_res_proto.entity) else ()
                                    res_role_d = guarded_case_value_or_none(res_decls_d[0].role, guard, arena) if res_decls_d and res_decls_d[0].role.cases else None
                                    res_shape_d = guarded_case_value_or_none(res_decls_d[0].shape, guard, arena) if res_decls_d and res_decls_d[0].shape.cases else NoShape()
                                    if (
                                        not isinstance(res_shape_d, ShapeSpec)
                                        and isinstance(matched_tgt_proto, ExternalContract)
                                        and matched_tgt_proto.iface_result_dims
                                    ):
                                        from alforce.lowering.bound_array import deferred_shape_spec as _dss_dp
                                        res_shape_d = _dss_dp(guard, arena, len(matched_tgt_proto.iface_result_dims))
                                    is_poly_d = isinstance(res_te_d, _UPTE_dp) or (isinstance(res_te_d, _DTE_dp) and res_te_d.polymorphic)
                                    if (
                                        matched_res_proto.is_allocatable
                                        or matched_res_proto.is_pointer
                                        or is_poly_d
                                        or (res_role_d is not None and res_role_d.result and (res_role_d.allocatable or res_role_d.pointer or res_role_d.polymorphic))
                                    ) and res_te_d is not None:
                                        syn_role_d = _Role_dp(
                                            entity_kind=EntityKind.DATA, parameter=False, statement_function=False,
                                            dummy=False, result=True, component=False, optional=False, value=False,
                                            intent=_IM_dp.UNSPECIFIED,
                                            allocatable=matched_res_proto.is_allocatable or bool(res_role_d and res_role_d.allocatable),
                                            pointer=matched_res_proto.is_pointer or bool(res_role_d and res_role_d.pointer),
                                            target=False, polymorphic=is_poly_d or bool(res_role_d and res_role_d.polymorphic),
                                            save=False, external=False, intrinsic=False, contiguous=False, volatile=False, asynchronous=False,
                                        )
                                        ret_t_str = emit_type(decl_cpp_type(res_te_d, res_shape_d if res_shape_d is not None else NoShape(), syn_role_d, int_width, real_width, program=program))
                                init = CppLiteral(
                                    value=(
                                        f"[{ptr}](auto... _args) -> {ret_t_str} {{\n"
                                        f"        return reinterpret_cast<{ret_t_str}(*)(decltype(_args)...)>({ptr})(_args...);\n"
                                        f"    }}"
                                    )
                                )
                            entries.append((guard, CppFundamentalType('auto', 0), init, False))
                        else:
                            # A typed C parameter already points at the scalar.
                            # Only the opaque ABI slot needs its type restored.
                            scalar_addr: CppExpression = CppVariableRef(name=ptr)
                            if c_abi is None:
                                scalar_addr = CppStaticCast(
                                    target_type=f"{emit_type(cpp_type)}*", inner=scalar_addr)
                            init = CppUnaryOp(op="*", operand=scalar_addr)
                            loc_entities, target_entities = _formal_op_entity_sets(program)
                            guard_loc_dummy = (not slot.optional) and (slot.dummy_entity in loc_entities)
                            if slot.optional or guard_loc_dummy or is_entry_null:
                                absent = f'_f2c_absent_{name}'
                                absent_entries.append((guard, cpp_type, CppInitializerList(elements=[]), False))
                                init = CppConditional(condition=CppVariableRef(name=ptr), when_true=init,
                                                      when_false=CppVariableRef(name=absent))
                            is_target_passed_dummy = (
                                slot.intent is IntentMode.IN
                                and not slot.optional
                                and not guard_loc_dummy
                                and not (slot_role is not None and slot_role.target)
                                and (slot.dummy_entity in target_entities)
                            )
                            bind_type = (
                                cpp_type
                                if slot.intent is IntentMode.IN
                                and isinstance(cpp_type, CppFundamentalType)
                                and not slot.optional
                                and not guard_loc_dummy
                                and not is_entry_null
                                and not is_target_passed_dummy
                                and not (slot_role is not None and slot_role.target)
                                else CppReferenceType(pointee_type=cpp_type)
                            )
                            entries.append((guard, bind_type, init, False))
                    post_cases.append((guard, post_case))
                    if not (is_dyn_dummy or is_poly_case) and slot_role is not None and slot.intent is IntentMode.OUT:
                        from alforce.lowering.bound_final import emit_intent_out_reset
                        post_case.extend(
                            emit_intent_out_reset(
                                program,
                                name,
                                case.value,
                                shape,
                                slot_role,
                                is_optional=slot.optional,
                                ptr_param=ptr,
                                guard=guard,
                                int_width=int_width,
                                real_width=real_width,
                                counter=proc_res_tmp_counter,
                            )
                        )
            if present_entries:
                slot_bindings.extend(guarded_statements(program, arena, formal_guard, present_entries))
            if absent_entries:
                slot_bindings.extend(guarded_statements(program, arena, formal_guard, [
                    (guard, [CppVarDecl(name=f'_f2c_absent_{name}', type=typ, init_expr=init)])
                    for guard, typ, init, _ in absent_entries]))
            is_const = param.is_const or (slot.intent is IntentMode.IN and not slot.optional
                        and not is_dyn_dummy
                        and not is_proc_ptr_dummy
                        and not any(isinstance(c.value, ShapeSpec) for c in declaration.shape.cases)
                        and not isinstance(first_type, CppStringType))
            slot_bindings.extend(guarded_statements(program, arena, formal_guard, [
                (guard, [CppVarDecl(name=name, type=typ, init_expr=init,
                                    init_direct=(
                                        isinstance(init, CppTemplateInstantiation)
                                        or (isinstance(init, CppFunctionCall) and init.name == fstrs_view_type_name())
                                    ),
                                    is_const=is_const)])
                for guard, typ, init, _ in entries]))
            if alloc_char_bind_cases:
                slot_bindings.extend(guarded_statements(program, arena, formal_guard, alloc_char_bind_cases))
            if any(statements for _, statements in post_cases):
                slot_bindings.extend(guarded_statements(program, arena, formal_guard, post_cases))
        if (slot.optional and slot.representation is not PassingKind.BY_VALUE
                and slot.dummy_entity not in optional.optional_value_flags
                and any(
                candidate.value.optional and candidate.value.value_mode
                for group in proc_plan.formal_slots for candidate in group.cases
                if candidate.value.dummy_entity == slot.dummy_entity)):
            # Keep PRESENT's name valid in either ABI arm.  The by-value arm
            # receives this name as its hidden flag parameter.
            flag_name = hidden_present_param_name(name)
            optional.optional_value_flags[slot.dummy_entity] = flag_name
            slot_bindings.insert(0, CppVarDecl(
                name=flag_name, type=CppFundamentalType('bool', 1),
                init_expr=CppFunctionCall(name=runtime_name('PRESENT'), args=[CppVariableRef(name=ptr)])))
        is_array = any(isinstance(case.value, ShapeSpec) for case in declaration.shape.cases)
        return param, slot_bindings, is_array

    not_im_g = arena.true()
    unknown_im: set[GuardID] = set()
    im_reason = ""
    if program.invalid_subdomains:
        from alforce.lowering.bound_stmt import _file_input_missing_info

        not_im_g, unknown_im, im_reason = _file_input_missing_info(
            program, arena, unit.node_id.origin.file_id
        )

    for slot_idx, slot_group in enumerate(all_formal_slots):
        direct_spec = (
            direct_dummy_specs[slot_idx]
            if direct_dummy_specs is not None and slot_idx < len(direct_dummy_specs)
            else None
        )
        signature_cases: list[tuple[GuardID, CppParam | None]] = []
        body_cases: list[tuple[GuardID, list[CppStatement]]] = []
        is_array = False
        for formal_case in slot_group.cases:
            slot = formal_case.value
            # A VALUE parameter's C++ type is part of the ABI signature;
            # split only this slot when its type is conditionally declared.
            variants: list[tuple[GuardID, TypeExpr | None]] = []
            if slot.representation is PassingKind.BY_VALUE:
                for type_case in slot.type.cases:
                    guard = arena.and_(formal_case.guard, type_case.guard)
                    if arena.satisfiable(guard) is not Proof.NO:
                        variants.append((guard, type_case.value))
            else:
                variants.append((formal_case.guard, None))
            for guard, type_choice in variants:
                guard = arena.and_(domain, guard)
                if arena.satisfiable(guard) is Proof.NO:
                    continue
                slot_decl = program.entity(slot.dummy_entity).declarations[0]
                has_type = any(
                    arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO
                    for tc in slot_decl.type.cases
                )
                if not has_type and (
                    guard in unknown_im
                    or (
                        not_im_g != arena.true()
                        and arena.satisfiable(arena.and_(guard, not_im_g)) is Proof.NO
                    )
                ):
                    stub_name = program.name_for(slot.dummy_entity, guard, arena).emitted_name
                    err_msg = (im_reason or "unresolved input dependency").replace('"', '\\"')
                    signature_cases.append(
                        (
                            guard,
                            CppParam(
                                name=stub_name,
                                cpp_name=stub_name,
                                type=CppFundamentalType("void", 0),
                                is_void_ptr=True,
                            ),
                        )
                    )
                    body_cases.append((guard, [CppPreprocDirective(text=f'#error "{err_msg}"')]))
                    continue
                formal_guard = guard
                if not_im_g != arena.true():
                    eff_guard = arena.and_(guard, not_im_g)
                    if arena.satisfiable(eff_guard) is not Proof.NO:
                        formal_guard = eff_guard
                param, body_stmts, slot_is_array = lower_formal(slot, formal_guard, type_choice, direct_spec)
                signature_cases.append((guard, param))
                body_cases.append((guard, body_stmts))
                is_array = is_array or slot_is_array
        parameter = guarded_parameter(program, arena, domain, signature_cases)
        if parameter is not None:
            params.append(parameter)
        (array_bindings if is_array else scalar_bindings).extend(
            guarded_statements(program, arena, domain, body_cases))
        for sc in slot_group.cases:
            emitted.add(sc.value.dummy_entity)

    if proc_plan.entry_entities:
        all_entry_plans: list[ProcedurePlan] = [proc_plan]
        entry_items_res = [e for e in source_field(unit, "entries") if isinstance(e, SourceChild)]
        if not entry_items_res:
            ub_res = source_single_field(unit, 'unit_body')
            if isinstance(ub_res, SourceUnitBodySyntax):
                entry_items_res = [
                    bi.child for bi in ub_res.source_order
                    if bi.phase is SourceUnitBodyPhase.CONTAINED_UNIT
                    and isinstance(bi.child, SourceChild)
                    and program.node(bi.child.node_id).syntax.source.syntax_class is SourceSyntaxClass.SUBROUTINE
                    and source_scalar_bool(program.node(bi.child.node_id).syntax.source, 'is_entry', False)
                ]
        for e_item in entry_items_res:
            ep = program.procedure_plan_for_node(e_item.node_id)
            if ep is not None:
                all_entry_plans.append(ep)
        for sibling_plan in all_entry_plans:
            if return_name is not None:
                for res_case in sibling_plan.result.cases:
                    if not isinstance(res_case.value, ResultProtocol):
                        continue
                    sib_reid = res_case.value.entity
                    if sib_reid in emitted or (isinstance(result_case, ResultProtocol) and sib_reid == result_case.entity):
                        continue
                    sib_res_name = program.name_for(sib_reid, res_case.guard, arena).emitted_name
                    sib_t_expr = guarded_case_value_or_none(res_case.value.type, res_case.guard, arena)
                    if sib_t_expr is not None:
                        sib_cpp_t = type_expr_to_cpp(sib_t_expr, int_width, real_width, program=program)
                        if sib_cpp_t == return_type:
                            emitted.add(sib_reid)
                            alias_t = (
                                CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
                                if has_hetero_entry_res
                                else CppReferenceType(pointee_type=return_type)
                            )
                            result_bindings.append(
                                CppVarDecl(
                                    name=sib_res_name,
                                    type=alias_t,
                                    init_expr=CppVariableRef(name=return_name),
                                )
                            )
            elif isinstance(result_case, ResultProtocol) and result_case.kind is ResultKind.DESCRIPTOR:
                desc_res_name = program.name_for(result_case.entity, domain, arena).emitted_name
                desc_ref_t = CppNamedType(name=fortran_char_type_name())
                for res_case in sibling_plan.result.cases:
                    if not isinstance(res_case.value, ResultProtocol):
                        continue
                    sib_reid = res_case.value.entity
                    if sib_reid in emitted or sib_reid == result_case.entity:
                        continue
                    if res_case.value.kind is ResultKind.DESCRIPTOR:
                        sib_res_name = program.name_for(sib_reid, res_case.guard, arena).emitted_name
                        emitted.add(sib_reid)
                        result_bindings.append(
                            CppVarDecl(
                                name=sib_res_name,
                                type=CppReferenceType(pointee_type=desc_ref_t),
                                init_expr=CppVariableRef(name=desc_res_name),
                            )
                        )
            elif isinstance(result_case, ResultProtocol) and result_case.kind is ResultKind.ALLOC_ARRAY_DESCRIPTOR:
                desc_res_name_aa = program.name_for(result_case.entity, domain, arena).emitted_name
                res_decls_sib = program.entity(result_case.entity).declarations
                if res_decls_sib:
                    for res_case in sibling_plan.result.cases:
                        if not isinstance(res_case.value, ResultProtocol):
                            continue
                        sib_reid = res_case.value.entity
                        if sib_reid in emitted or sib_reid == result_case.entity:
                            continue
                        if res_case.value.kind is ResultKind.ALLOC_ARRAY_DESCRIPTOR:
                            sib_res_name = program.name_for(sib_reid, res_case.guard, arena).emitted_name
                            emitted.add(sib_reid)
                            sib_entries_stmts: list[tuple[GuardID, list[CppStatement]]] = []
                            for type_case in active_types:
                                for shape_case in res_decls_sib[0].shape.cases:
                                    guard_sib = arena.and_(domain, res_case.guard, type_case.guard, shape_case.guard)
                                    if arena.satisfiable(guard_sib) is Proof.NO or not isinstance(shape_case.value, ShapeSpec):
                                        continue
                                    _, elem_sib, rank_sib = alloc_array_result_elem_and_rank(
                                        type_case.value, shape_case.value, int_width, real_width, program=program,
                                    )
                                    desc_ref_t_aa = CppNamedType(name=fortran_descriptor_type_name(elem_sib, rank_sib))
                                    sib_entries_stmts.append(
                                        (
                                            guard_sib,
                                            [
                                                CppVarDecl(
                                                    name=sib_res_name,
                                                    type=CppReferenceType(pointee_type=desc_ref_t_aa),
                                                    init_expr=CppVariableRef(name=desc_res_name_aa),
                                                )
                                            ],
                                        )
                                    )
                            result_bindings.extend(guarded_statements(program, arena, domain, sib_entries_stmts))
            for slot_group in sibling_plan.formal_slots:
                for slot_case in slot_group.cases:
                    s_slot = slot_case.value
                    s_ent = program.entity(s_slot.dummy_entity)
                    is_arr_dummy = any(
                        isinstance(sc.value, ShapeSpec)
                        for d in s_ent.declarations
                        for sc in d.shape.cases
                    )
                    if s_slot.dummy_entity in emitted or is_arr_dummy:
                        continue
                    emitted.add(s_slot.dummy_entity)
                    d_name = program.name_for(s_slot.dummy_entity, slot_case.guard, arena).emitted_name
                    t_expr = guarded_case_value_or_none(s_slot.type, slot_case.guard, arena)
                    cpp_t = (
                        type_expr_to_cpp(t_expr, int_width, real_width, program=program)
                        if t_expr is not None
                        else CppFundamentalType(default_int_type_name(int_width), int_width)
                    )
                    is_int_scalar = (
                        isinstance(cpp_t, CppFundamentalType) and "int" in cpp_t.name
                    )
                    init_lit = (
                        CppLiteral(value="1", lit_type="INTEGER")
                        if is_int_scalar
                        else CppLiteral(value="{}", lit_type="OTHER")
                    )
                    scalar_bindings.append(
                        CppVarDecl(name=d_name, type=cpp_t, init_expr=init_lit)
                    )

    if not is_bind_c:
        # Presence flags precede all character lengths, both in source order.
        for slot_group in active_plan.formal_slots:
            presence_cases: list[tuple[GuardID, CppParam | None]] = []
            for presence_case in slot_group.cases:
                slot = presence_case.value
                name = program.name_for(slot.dummy_entity, presence_case.guard, arena).emitted_name
                flag = hidden_present_param_name(name)
                presence_param = (CppParam(name=flag, cpp_name=flag, type=CppFundamentalType('bool', 1),
                                  is_void_ptr=False) if slot.optional and slot.value_mode else None)
                presence_cases.append((presence_case.guard, presence_param))
            parameter = guarded_parameter(program, arena, domain, presence_cases)
            if parameter is not None:
                params.append(parameter)

        for slot_group in all_formal_slots:
            length_cases: list[tuple[GuardID, CppParam | None]] = []
            for formal_case in slot_group.cases:
                slot = formal_case.value
                name = program.name_for(slot.dummy_entity, formal_case.guard, arena).emitted_name
                length_name = hidden_len_param_name(name)
                if _slot_is_deferred_alloc_char_dummy(program, arena, slot, formal_case.guard):
                    from alforce.abi.names import abi_len_type_name

                    len_ptr_param = CppParam(
                        name=length_name,
                        cpp_name=length_name,
                        guard_arms=[
                            CppPreprocessorParamArm(
                                directive="#ifndef F2C_ABI_IFORT",
                                param=CppParam(
                                    name=length_name,
                                    cpp_name=length_name,
                                    type=CppPointerType(pointee_type=CppNamedType(name=abi_len_type_name())),
                                    is_void_ptr=False,
                                ),
                            ),
                            CppPreprocessorParamArm(directive="#else", param=None),
                        ],
                    )
                    length_cases.append((formal_case.guard, len_ptr_param))
                    continue
                for type_case in slot.type.cases:
                    guard = arena.and_(formal_case.guard, type_case.guard)
                    if arena.satisfiable(guard) is Proof.NO:
                        continue
                    is_character = isinstance(type_expr_to_cpp(type_case.value, int_width, real_width, program=program), CppStringType)
                    length_param = (CppParam(name=length_name, cpp_name=length_name,
                                      type=CppNamedType(name=f2c_len_type_name()), is_void_ptr=False)
                             if is_character else None)
                    length_cases.append((guard, length_param))
            parameter = guarded_parameter(program, arena, domain, length_cases)
            if parameter is not None:
                params.append(parameter)

    if skip_body:
        fn = CppFunction(
            name=active_plan.fixed_abi_name if is_bind_c else unit_name,
            module_name=active_plan.module_name,
            return_type=return_type,
            guarded_return_type=guarded_return_type,
            params=params,
            body=[],
            early_decls=[],
            is_program=False,
            is_bind_c=is_bind_c,
            source_file=source_path,
            source_unit=unit_name,
        )
        if guarded_return_type is not None and guarded_return_cases:
            from alforce.lowering.bound_guards import guard_function_if_partial_return
            fn = guard_function_if_partial_return(program, arena, domain, fn, guarded_return_cases)
        return fn

    proc_assign_lbls, proc_format_lbls, proc_exit_lbls = collect_unit_labels(program, unit)
    state = BoundLoweringState(unit_name=unit_name, is_function=return_name is not None,
                               return_var_name=return_name, optional_bindings=optional,
                               has_alternate_returns=bool(active_plan.alternate_return_count),
                               hoisted_save_entities=hoisted_save_entities or {},
                               assign_labels=proc_assign_lbls,
                               format_labels=proc_format_lbls,
                               reserved_exit_labels=proc_exit_lbls,
                               finit_local_zero=finit_local_zero,
                               res_tmp_counter=proc_res_tmp_counter,
                               scope_id=active_plan.owner)
    from alforce.lowering.bound_final import emit_scope_exit_cleanup
    exit_cleanup_computed = False
    entry_start_map: dict[int, list[int]] = {}
    has_explicit_entries = False
    for e_idx, entry_item in enumerate(source_field(unit, 'entries')):
        if not isinstance(entry_item, SourceChild):
            continue
        has_explicit_entries = True
        enode = program.node(entry_item.node_id).syntax.source
        bpos = source_scalar_int(enode, 'body_pos', -1)
        corrected = max(0, bpos - e_idx) if bpos >= 0 else 0
        entry_start_map.setdefault(corrected, []).append(e_idx)
    if not has_explicit_entries and proc_plan.entry_entities:
        ub_ent = source_single_field(unit, 'unit_body')
        if isinstance(ub_ent, SourceUnitBodySyntax):
            non_c = 0
            e_idx_u = 0
            for bi in ub_ent.source_order:
                if bi.phase is SourceUnitBodyPhase.CONTAINED_UNIT:
                    if (isinstance(bi.child, SourceChild)
                            and program.node(bi.child.node_id).syntax.source.syntax_class is SourceSyntaxClass.SUBROUTINE
                            and source_scalar_bool(program.node(bi.child.node_id).syntax.source, 'is_entry', False)):
                        entry_start_map.setdefault(non_c, []).append(e_idx_u)
                        e_idx_u += 1
                else:
                    non_c += 1
    from alforce.lowering.bound_stmt import emit_use_module_var_aliases

    early.extend(
        emit_use_module_var_aliases(
            program,
            unit_node_id,
            active_plan.owner,
            state,
            excluded_names=frozenset(optional.optional_ptr_names.values()),
        )
    )
    early.extend(
        lower_scope_storage_bindings(
            program,
            arena,
            active_plan.owner,
            int_width,
            real_width,
            emitted,
            hoisted_equiv_buffers=hoisted_equiv_buffers,
            include_entry_shared_results=has_hetero_entry_res,
            state=state,
        )
    )
    body = source_single_field(unit, 'unit_body')
    if isinstance(body, SourceUnitBodySyntax):
        non_contained_idx = 0
        for item in body.source_order:
            if item.phase is SourceUnitBodyPhase.CONTAINED_UNIT:
                continue
            if non_contained_idx in entry_start_map:
                for e_idx in entry_start_map.pop(non_contained_idx):
                    execution.append(CppLabel(name=f'_f2c_entry_{e_idx}'))
            non_contained_idx += 1
            is_spec_data_assign = False
            if (
                item.phase is SourceUnitBodyPhase.SPECIFICATION
                and isinstance(item.child, SourceChild)
            ):
                p_syn = program.node(item.child.node_id).syntax.source
                p_sp = p_syn.node_id.structural_path
                is_spec_data_assign = (
                    len(p_sp) > 1
                    and str(p_sp[1]) == "DataStmt"
                    and is_assignment_shaped_data_stmt(p_syn)
                )
            if (
                not exit_cleanup_computed
                and (item.phase is not SourceUnitBodyPhase.SPECIFICATION or is_spec_data_assign)
            ):
                has_exit_cleanup = bool(
                    emit_scope_exit_cleanup(
                        program,
                        arena,
                        active_plan.owner,
                        list(emitted),
                        int_width,
                        real_width,
                        hoisted_save_entities=set(hoisted_save_entities or ()),
                    )
                )
                if has_exit_cleanup:
                    base_exit = "_f2c_proc_exit"
                    cand = base_exit
                    suffix = 1
                    while cand.lower() in state.reserved_exit_labels:
                        cand = f"{base_exit}_{suffix}"
                        suffix += 1
                    state.exit_cleanup_label = cand
                    state.reserved_exit_labels.add(cand.lower())
                exit_cleanup_computed = True
            dest: list[CppStatement] = []
            lower_bound_body_item(program, arena, item.child, int_width, real_width,
                                  emitted, dest, state=state, enclosing_guard=active_plan.guard)
            if item.phase is not SourceUnitBodyPhase.SPECIFICATION or is_spec_data_assign:
                execution.extend(dest)
            elif (dest and all(isinstance(stmt, CppPreprocDirective)
                               or (isinstance(stmt, CppVarDecl) and (stmt.is_const or stmt.is_constexpr))
                               for stmt in dest)):
                early.extend(dest)
            else:
                spec.extend(dest)
        for _, e_indices in sorted(entry_start_map.items()):
            for e_idx in e_indices:
                execution.append(CppLabel(name=f'_f2c_entry_{e_idx}'))
        if entry_impl_name and entry_dispatch_indices:
            from alforce.cpp_ir.nodes import CppCase, CppSwitch
            execution.insert(
                0,
                CppSwitch(
                    expr_obj=CppVariableRef(name='_f2c_entry_idx'),
                    cases=[
                        CppCase(value=str(ei), body=[CppGoto(name=f'_f2c_entry_{ei}')])
                        for ei in entry_dispatch_indices
                    ],
                ),
            )
        elif entry_index >= 0:
            execution.insert(0, CppGoto(name=f'_f2c_entry_{entry_index}'))
        from alforce.lowering.bound_omp import (
            build_omp_scope_context,
            extract_function_omp_directives,
            reattach_pending_omp_directives,
        )
        execution = reattach_pending_omp_directives(
            execution,
            scope_ctx=build_omp_scope_context(
                program, active_plan.owner, state.optional_bindings,
            ),
        )
        fn_omp_directives, execution = extract_function_omp_directives(execution)
        from alforce.lowering.bound_stmt import (
            collect_numeric_alloc_array_names,
            fuse_alloc_zero_stmts,
        )
        execution = fuse_alloc_zero_stmts(
            execution,
            collect_numeric_alloc_array_names(program, emitted),
        )
    else:
        raise ValueError('procedure has no source-order body')
    implicit = lower_bound_implicit_decls(program, unit_node_id, int_width, real_width, emitted, state=state)
    proc_data_stmts = (
        []
        if hoisted_save_entities or hoisted_equiv_buffers
        else lower_scope_data_initializations(
            program,
            arena,
            active_plan.owner,
            int_width,
            real_width,
            init_id_suffix=unit_name or "proc",
            exclude_common=True,
            target_var_decls=[*early, *spec, *implicit],
        )
    )
    from alforce.lowering.bound_call import lower_bound_stmt_func_decl
    stmt_funcs: list[CppStatement] = []
    for sf in program.stmt_func_plans_for_scope(active_plan.owner):
        stmt_funcs.extend(guarded_statements(program, arena, domain, [
            (sf.guard, [lower_bound_stmt_func_decl(program, arena, sf, int_width, real_width, optional)]),
            (arena.and_(domain, arena.not_(sf.guard)), []),
        ]))
    stmt_funcs.extend(
        lower_bound_internal_lambdas(
            program, arena, unit_node_id, int_width, real_width, source_path,
            parent_optional=optional, finit_local_zero=finit_local_zero,
        )
    )
    if state.exit_cleanup_used[0]:
        alt_ret_decl: list[CppStatement] = (
            [
                CppVarDecl(
                    name=state.exit_cleanup_alt_ret_var,
                    type=CppFundamentalType(default_int_type_name(4), 4),
                    init_expr=CppLiteral(value="0", lit_type="INTEGER"),
                )
            ]
            if active_plan.alternate_return_count
            else []
        )
        epilogue_cleanup = emit_scope_exit_cleanup(
            program,
            arena,
            active_plan.owner,
            list(emitted),
            int_width,
            real_width,
            hoisted_save_entities=set(hoisted_save_entities or ()),
            counter=state.res_tmp_counter,
        )
        if return_name is not None:
            epilogue_ret = CppReturn(value=return_name, value_expr=CppVariableRef(name=return_name))
        elif active_plan.alternate_return_count:
            epilogue_ret = CppReturn(
                value=state.exit_cleanup_alt_ret_var,
                value_expr=CppVariableRef(name=state.exit_cleanup_alt_ret_var),
            )
        else:
            epilogue_ret = CppReturn(value="")
        execution = [
            *alt_ret_decl,
            CppCompound(stmts=execution),
            CppLabel(name=state.exit_cleanup_label),
            *epilogue_cleanup,
            epilogue_ret,
        ]
    else:
        if not execution or not isinstance(execution[-1], CppReturn):
            execution.extend(
                emit_scope_exit_cleanup(
                    program,
                    arena,
                    active_plan.owner,
                    list(emitted),
                    int_width,
                    real_width,
                    hoisted_save_entities=set(hoisted_save_entities or ()),
                    counter=state.res_tmp_counter,
                )
            )
        if return_name is not None:
            execution.append(CppReturn(value=return_name, value_expr=CppVariableRef(name=return_name)))
        elif active_plan.alternate_return_count:
            execution.append(CppReturn(value_expr=CppLiteral(value='0', lit_type='INTEGER')))
    from alforce.lowering.bound_stmt import _is_entity_saved_at_guard
    saved_assign_vars: set[str] = (
        {
            program.single_name_for(ent_a.entity_id).emitted_name
            for ent_a in program.entities_in_scope(active_plan.owner)
            if program.single_name_for(ent_a.entity_id).emitted_name in state.assign_labels
            and _is_entity_saved_at_guard(program, arena, ent_a.entity_id, active_plan.guard)
        }
        if state.assign_labels
        else set()
    )
    assign_decls: list[CppStatement] = (
        []
        if program.fortran_compiler == "ifort" and int_width == 8
        else [
            (
                CppVarDecl(
                    name=f"_f2c_assign_{vname}",
                    type=CppReferenceType(pointee_type=CppFundamentalType(default_int_type_name(int_width), int_width)),
                    init_expr=CppVariableRef(name=hoisted_assign_vars[vname]),
                    is_static=False,
                )
                if hoisted_assign_vars and vname in hoisted_assign_vars
                else CppVarDecl(
                    name=f"_f2c_assign_{vname}",
                    type=CppFundamentalType(default_int_type_name(int_width), int_width),
                    init_expr=CppLiteral(value="0", lit_type="INTEGER"),
                    is_static=(vname in saved_assign_vars),
                )
            )
            for vname in sorted(state.assign_labels)
        ]
    )
    if result_post_slot_stmts and all(isinstance(s, (CppVarDecl, CppExprStmt)) for s in spec):
        static_spec = [s for s in spec if isinstance(s, CppVarDecl) and s.is_static and s.init_expr is not None]
        static_spec_ids = {id(s) for s in static_spec}
        non_static_spec = [s for s in spec if id(s) not in static_spec_ids]
    else:
        static_spec = []
        non_static_spec = list(spec)
    ordered_array_bindings = _order_dependent_bindings(array_bindings)
    if entry_impl_name:
        impl_params = [
            CppParam(
                name='_f2c_entry_idx',
                cpp_name='_f2c_entry_idx',
                type=CppFundamentalType('int', 4),
                is_void_ptr=False,
            ),
            *params,
        ]
        fn = CppFunction(
            name=entry_impl_name,
            return_type=return_type,
            guarded_return_type=guarded_return_type,
            params=impl_params,
            body=[*assign_decls, *scalar_bindings, *ordered_array_bindings, *result_bindings,
                  *static_spec, *result_post_slot_stmts, *non_static_spec, *implicit, *proc_data_stmts, *stmt_funcs, *execution],
            early_decls=early,
            is_program=False,
            is_bind_c=False,
            is_static_helper=True,
            source_file=source_path,
            source_unit=unit_name,
            omp_directives=fn_omp_directives,
        )
        if guarded_return_type is not None and guarded_return_cases:
            from alforce.lowering.bound_guards import guard_function_if_partial_return
            fn = guard_function_if_partial_return(program, arena, domain, fn, guarded_return_cases)
        return fn
    fn = CppFunction(name=active_plan.fixed_abi_name if is_bind_c else unit_name,
                     module_name=active_plan.module_name,
                     return_type=return_type, guarded_return_type=guarded_return_type, params=params,
                     body=[*assign_decls, *scalar_bindings, *ordered_array_bindings, *result_bindings,
                           *static_spec, *result_post_slot_stmts, *non_static_spec, *implicit, *proc_data_stmts, *stmt_funcs, *execution], early_decls=early,
                     is_program=False, is_bind_c=is_bind_c,
                     source_file=source_path, source_unit=unit_name,
                     omp_directives=fn_omp_directives)
    if guarded_return_type is not None and guarded_return_cases:
        from alforce.lowering.bound_guards import guard_function_if_partial_return
        fn = guard_function_if_partial_return(program, arena, domain, fn, guarded_return_cases)
    return fn


def lower_bound_internal_lambdas(
    program: BoundProgram,
    arena: GuardArena,
    host_root_id: NodeID,
    int_width: int,
    real_width: int,
    source_path: str,
    *,
    parent_optional: OptionalBindings | None = None,
    finit_local_zero: bool = False,
) -> list[CppStatement]:
    """Lower internal CONTAINS procedures as capturing C++ lambdas."""
    from alforce.cpp_ir.nodes import CppLambda

    ordered_entries, need_fwd, _order_index = _contained_proc_order(program, host_root_id)
    if not ordered_entries:
        return []
    host_syntax = program.node(host_root_id).syntax.source
    eid_to_cid: dict[EntityID, NodeID] = {proc.procedure: cid for cid, proc in ordered_entries}

    fwd_decls: list[CppStatement] = []
    defs: list[CppStatement] = []
    grouped_fwd: dict[str, list[tuple[GuardID, CppStatement]]] = {}
    grouped_defs: dict[str, list[tuple[GuardID, CppStatement]]] = {}
    lam_order: list[str] = []
    for cid, proc in ordered_entries:
        use_std_fn = bool(proc.is_recursive_internal or cid in need_fwd)
        direct_specs = (
            None
            if use_std_fn
            else direct_internal_subroutine_specs(program, arena, proc, int_width, real_width)
        )
        fn = lower_bound_procedure(
            program, arena, cid, proc, int_width, real_width, source_path,
            parent_optional=parent_optional, finit_local_zero=finit_local_zero,
            direct_dummy_specs=direct_specs,
        )
        lname = program.single_name_for(proc.procedure).emitted_name
        if lname not in grouped_defs:
            lam_order.append(lname)
            grouped_defs[lname] = []
            grouped_fwd[lname] = []
        if use_std_fn:
            fwd_lam = CppLambda(
                name=lname,
                params=fn.params,
                body=[],
                return_type=fn.return_type,
                guarded_return_type=fn.guarded_return_type,
                capture="&",
                is_recursive=True,
                declare_only=True,
            )
            grouped_fwd[lname].append((proc.guard, fwd_lam))
        lam = CppLambda(
            name=lname,
            params=fn.params,
            body=[*fn.early_decls, *fn.body],
            return_type=fn.return_type,
            guarded_return_type=fn.guarded_return_type,
            capture="&",
            is_recursive=use_std_fn,
            declare_only=False,
        )
        grouped_defs[lname].append((proc.guard, lam))
    for lname in lam_order:
        for grp, dest in ((grouped_fwd[lname], fwd_decls), (grouped_defs[lname], defs)):
            if not grp:
                continue
            if len(grp) == 1 and grp[0][0] == arena.true():
                dest.append(grp[0][1])
                continue
            from alforce.lowering.bound_guards import guarded_statements
            arms = [(g, [st]) for g, st in grp]
            cov = arena.or_(*(g for g, _ in grp))
            rem = arena.and_(arena.true(), arena.not_(cov))
            if arena.satisfiable(rem) is not Proof.NO:
                arms.append((rem, []))
            dest.extend(guarded_statements(program, arena, arena.true(), arms))
    needs_proc_scope = bool(eid_to_cid) and bool(
        program.internal_proc_actual_entities().intersection(eid_to_cid)
    )
    prefix_scope: list[CppStatement] = []
    if needs_proc_scope:
        host_u_name = (source_scalar_str(host_syntax, 'name') or 'main').strip().lower()
        prefix_scope.append(
            CppVarDecl(
                name=f'_f2c_proc_scope_{host_u_name}',
                type=CppFundamentalType(proc_scope_type_name(), 0),
            )
        )
    return [*prefix_scope, *fwd_decls, *defs]
