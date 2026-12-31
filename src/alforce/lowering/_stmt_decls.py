"""Declaration, implicit-declaration, and entity-usage lowering."""

from __future__ import annotations

from dataclasses import replace

from alforce.abi.names import (
    ext_fn_name,
)
from alforce.cpp_ir.cpp_types import (
    CppArrayType,
    CppFundamentalType,
    CppNamedType,
    CppReferenceType,
    CppStringType,
    CppTemplateType,
    CppType,
    is_complex_cpp_type,
)
from alforce.cpp_ir.expressions import (
    CppBinaryOp,
    CppExpression,
    CppFunctionCall,
    CppInitializerList,
    CppIifeExpr,
    CppLiteral,
    CppMemberAccess,
    CppMethodCall,
    CppStaticCast,
    CppUnaryOp,
    CppVariableRef,
)
from alforce.cpp_ir.nodes import (
    CppExprStmt,
    CppPreprocDirective,
    CppReturn,
    CppStatement,
    CppVarDecl,
)
from alforce.hir.bound_program import BoundProgram, BoundReference, MissingBoundRecord
from alforce.hir.semantic_values import ConfigDomainStatus, EntityKind
from alforce.lowering.bound_guards import (
    expr_rank_in_domain,
    guarded_case_value_or_none,
    guarded_comp_type_or_none,
    uniform_guarded_value,
    uniform_guarded_value_or_none,
)
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import (
    UnsupportedConstructError,
    source_array_subscripts,
    source_field,
    source_scalar_str,
)
from alforce.hir.semantic_plans import (
    BoundExpression,
    Initializer,
    NoGuardedLifetime,
    NoInitializer,
    NoShape,
    ShapeSpec,
    StorageLifetime,
)
from alforce.hir.semantic_values import (
    BuildConstantExpression,
    ConstArrayValue,
    DeferredCharacterLength,
    DerivedTypeExpr,
    EntityID,
    FileID,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    OriginID,
    PlanID,
    PlanFamily,
    ReferenceID,
    ScopeKind,
    SemanticConstValue,
    SpecificationCharacterLength,
    StorageID,
    StructureConstructor,
    TypeExpr,
)
from alforce.hir.source_model import (
    ArmID,
    SourceChild,
    SourceSequenceValue,
)
from alforce.lowering.bound_array import (
    const_array_to_cpp,
    decl_cpp_type,
    shape_to_cpp_array_type,
    type_expr_to_cpp,
)
from alforce.lowering.bound_expr import lower_bound_expr, lower_hollerith_expr, lower_proc_target_expr, lower_scalar_const_value

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from alforce.lowering.bound_stmt import BoundLoweringState


def _type_expr_to_cpp(
    type_expr: TypeExpr,
    int_width: int,
    real_width: int,
    *,
    program: BoundProgram | None = None,
) -> CppType:
    return type_expr_to_cpp(type_expr, int_width, real_width, program=program)


def _cpp_type_key(cpp_t: CppType) -> tuple[object, ...]:
    if isinstance(cpp_t, CppArrayType):
        return (
            "array",
            _cpp_type_key(cpp_t.element_type),
            tuple(cpp_t.extents),
            tuple(cpp_t.lower_bounds),
        )
    if isinstance(cpp_t, CppStringType):
        return ("string", cpp_t.length, cpp_t.char_kind)
    if isinstance(cpp_t, CppFundamentalType):
        return ("fund", cpp_t.name, cpp_t.size)
    return ("other", repr(cpp_t))


def _const_value_to_cpp(
    val: SemanticConstValue,
    type_expr: TypeExpr,
    int_width: int,
    real_width: int,
    program: BoundProgram | None = None,
) -> CppExpression:
    if isinstance(val, ConstArrayValue):
        return const_array_to_cpp(
            val,
            type_expr,
            int_width,
            real_width,
            lambda sv, ste, srw: lower_scalar_const_value(sv, ste, srw, int_width=int_width),
            for_var_decl=True,
        )
    if isinstance(val, StructureConstructor):
        elems: list[CppExpression] = []
        comp_types: dict[EntityID, TypeExpr] = {}
        if program is not None and isinstance(type_expr, DerivedTypeExpr):
            ly = next((tly for tly in program.layouts if tly.type_id == type_expr.type_id), None)
            if ly is not None:
                for m_gv in ly.members:
                    mc = uniform_guarded_value_or_none(m_gv)
                    if mc is not None and mc.type.cases:
                        mc_t = guarded_comp_type_or_none(mc.type, None, program.guard_arena())
                        if mc_t is not None:
                            comp_types[mc.entity] = mc_t
        for comp in val.components:
            ct = comp_types.get(comp.component, type_expr)
            elems.append(_const_value_to_cpp(comp.value, ct, int_width, real_width, program=program))
        return CppInitializerList(elements=elems)
    return lower_scalar_const_value(val, type_expr, real_width, int_width=int_width)


def _matching_conditional_group(
    program: BoundProgram,
    arena: GuardArena,
    case_guards: tuple[GuardID, ...],
) -> tuple[OriginID, tuple[tuple[ArmID, GuardID], ...]] | None:
    for origin, arms in program.conditional_groups:
        arm_guards = tuple(g for _arm_id, g in arms)
        if len(arm_guards) != len(case_guards):
            continue
        if all(
            any(arena.equivalent(cg, ag) is Proof.YES for ag in arm_guards)
            for cg in case_guards
        ):
            return origin, arms
    return None


def _matching_conditional_group_cover(
    program: BoundProgram,
    arena: GuardArena,
    case_guards: tuple[GuardID, ...],
) -> tuple[tuple[OriginID, tuple[tuple[ArmID, GuardID], ...], tuple[ArmID, ...]], ...] | None:
    """Find source groups whose arm product exactly partitions guarded cases."""
    groups: list[
        tuple[OriginID, tuple[tuple[ArmID, GuardID], ...], tuple[ArmID, ...]]
    ] = []
    for origin, arms in program.conditional_groups:
        selected: list[ArmID] = []
        for case_guard in case_guards:
            matches = [
                arm_id for arm_id, arm_guard in arms
                if arena.implies(case_guard, arm_guard) is Proof.YES
            ]
            if len(matches) != 1:
                break
            selected.append(matches[0])
        else:
            groups.append((origin, arms, tuple(selected)))

    if not groups:
        return None
    for case_index, case_guard in enumerate(case_guards):
        product_arms = [
            next(arm_guard for arm_id, arm_guard in arms
                 if arm_id == selections[case_index])
            for _origin, arms, selections in groups
        ]
        product_guard = arena.and_(*product_arms)
        if arena.equivalent(product_guard, case_guard) is not Proof.YES:
            return None
    return tuple(groups)


def _make_cpp_var_decl(
    emitted_name: str,
    cpp_t: CppType,
    init_expr: CppExpression | None,
    is_param: bool,
    init_is_scalar_fill: bool = False,
    is_static: bool = False,
    is_module_scope: bool = False,
) -> CppVarDecl:
    if isinstance(cpp_t, CppArrayType):
        return CppVarDecl(
            name=emitted_name,
            type=cpp_t,
            init_expr=init_expr,
            is_static=(is_static or is_param),
            is_constexpr=False,
            is_const=False,
            init_is_scalar_fill=init_is_scalar_fill,
        )
    use_constexpr = (
        is_param
        and is_module_scope
        and not isinstance(cpp_t, (CppStringType, CppNamedType, CppTemplateType))
        and not is_complex_cpp_type(cpp_t)
    )
    use_const = is_param and is_module_scope and not use_constexpr
    return CppVarDecl(
        name=emitted_name,
        type=cpp_t,
        init_expr=init_expr,
        is_static=(is_static or (is_param and not is_module_scope)),
        is_constexpr=use_constexpr,
        is_const=use_const,
    )


def _program_ref_index(
    program: BoundProgram,
) -> tuple[
    dict[EntityID, list[tuple[ReferenceID, BoundReference]]],
    dict[object, list[tuple[ReferenceID, BoundReference]]],
    frozenset[EntityID],
    dict[object, list[EntityID]],
]:
    """Build compilation-scoped reference/storage/entity indices for *program*."""
    def _compute() -> tuple[
        dict[EntityID, list[tuple[ReferenceID, BoundReference]]],
        dict[object, list[tuple[ReferenceID, BoundReference]]],
        frozenset[EntityID],
        dict[object, list[EntityID]],
    ]:
        refs_by_eid: dict[EntityID, list[tuple[ReferenceID, BoundReference]]] = {}
        refs_by_file: dict[object, list[tuple[ReferenceID, BoundReference]]] = {}
        for rid, ref in program.references:
            refs_by_file.setdefault(rid.node_id.origin.file_id, []).append((rid, ref))
            seen_t: set[EntityID] = set()
            for tc in ref.targets.cases:
                if tc.value not in seen_t:
                    seen_t.add(tc.value)
                    refs_by_eid.setdefault(tc.value, []).append((rid, ref))
        shared_eids: set[EntityID] = set()
        for sp_rec in program.storage:
            if sp_rec.common_block_name or len(sp_rec.members) > 1:
                for m in sp_rec.members:
                    shared_eids.add(m.entity)
        entities_by_scope: dict[object, list[EntityID]] = {}
        for ent in program.entities:
            entities_by_scope.setdefault(ent.entity_id.scope, []).append(ent.entity_id)
        return (refs_by_eid, refs_by_file, frozenset(shared_eids), entities_by_scope)

    return program.cached_analysis("program_ref_index", _compute)


def _program_parent_index(
    program: BoundProgram,
) -> dict[NodeID, tuple[NodeID, str]]:
    """Build compilation-scoped child->(parent_node_id, field_name) map for *program*."""
    from alforce.hir.source_model import SourceActual

    def _compute() -> dict[NodeID, tuple[NodeID, str]]:
        parent: dict[NodeID, tuple[NodeID, str]] = {}

        def _walk_val(val: object, pnid: NodeID, fname: str) -> None:
            if isinstance(val, SourceChild):
                parent[val.node_id] = (pnid, fname)
            elif isinstance(val, SourceSequenceValue):
                for it in val.items:
                    _walk_val(it, pnid, fname)
            elif isinstance(val, SourceActual):
                expr_nid = getattr(val.value, "expression_node", None)
                if isinstance(expr_nid, NodeID):
                    parent[expr_nid] = (pnid, fname)

        for bnode in program.nodes:
            sn = bnode.syntax.source
            for fld in sn.fields:
                fname = fld.name.value
                for it in fld.items:
                    _walk_val(it, sn.node_id, fname)
        return parent

    return program.cached_analysis("program_parent_index", _compute)


_SMALL_FARRS_MAX_ELEMS = 128
_SMALL_FARRS_SAFE_INTRINSICS = frozenset({
    "abs",
    "dot_product",
    "lbound",
    "matmul",
    "maxval",
    "minval",
    "norm2",
    "product",
    "shape",
    "size",
    "sum",
    "transpose",
    "ubound",
})


def _small_farrs_total_elems(cpp_t: CppArrayType) -> int | None:
    total = 1
    for ext in cpp_t.extents:
        s = str(ext).strip()
        if not s.isdigit():
            return None
        v = int(s)
        if v <= 0:
            return None
        total *= v
        if total > _SMALL_FARRS_MAX_ELEMS:
            return None
    return total


def _entity_small_whole_array_farrs_ok(
    program: BoundProgram,
    eid: EntityID,
    type_expr: TypeExpr,
    cpp_t: CppArrayType,
    decl_role: object | None,
) -> bool:
    """Allow stack-inline ``f2c::own`` (``farrs``) for small fixed-shape numeric locals
    whose whole-array references are all in verified ``farrs``-compatible contexts."""
    if (
        not isinstance(type_expr, IntrinsicTypeExpr)
        or type_expr.category not in (IntrinsicCategory.REAL, IntrinsicCategory.INTEGER)
    ):
        return False
    if not isinstance(cpp_t.element_type, CppFundamentalType):
        return False
    if cpp_t.element_type.size not in (4, 8):
        return False
    if _small_farrs_total_elems(cpp_t) is None:
        return False
    if decl_role is not None and (
        getattr(decl_role, "dummy", False)
        or getattr(decl_role, "result", False)
        or getattr(decl_role, "allocatable", False)
        or getattr(decl_role, "pointer", False)
        or getattr(decl_role, "target", False)
        or getattr(decl_role, "volatile", False)
        or getattr(decl_role, "asynchronous", False)
    ):
        return False

    from alforce.hir.source_model import ActualKeywordToken, SourceActual

    refs_by_eid, _refs_by_file, shared_eids, _ents_by_scope = _program_ref_index(program)
    if eid in shared_eids:
        return False

    parent_by_nid = _program_parent_index(program)
    rank = len(cpp_t.extents)

    def _flatten_sub_items(items: tuple[object, ...]) -> list[object]:
        flat: list[object] = []
        for it in items:
            if isinstance(it, SourceSequenceValue):
                flat.extend(_flatten_sub_items(it.items))
            else:
                flat.append(it)
        return flat

    def _is_scalar_subscript_item(item: object) -> bool:
        if isinstance(item, SourceChild):
            nid = item.node_id
        elif isinstance(item, SourceActual):
            if isinstance(item.keyword, ActualKeywordToken):
                return False
            val = item.value
            if not hasattr(val, "expression_node") or not isinstance(getattr(val, "expression_node"), NodeID):
                return False
            nid = getattr(val, "expression_node")
        else:
            return False
        sub_syn = program.node(nid).syntax.source
        sub_sp = sub_syn.node_id.structural_path
        sub_tag = str(sub_sp[1]) if len(sub_sp) > 1 else ""
        if sub_tag == "Range":
            return False
        return expr_rank_in_domain(program, nid) == 0

    for rid, _ref in refs_by_eid.get(eid, ()):
        syn = program.node(rid.node_id).syntax.source
        sp = syn.node_id.structural_path
        tag = str(sp[1]) if len(sp) > 1 else ""
        fp = rid.field_path
        if tag == "Assignment" and fp == ("name",):
            subs = _flatten_sub_items(source_field(syn, "subscripts"))
            if not subs or (len(subs) == rank and all(_is_scalar_subscript_item(it) for it in subs)):
                continue
            return False
        if tag == "ArrayRef" and fp == ("name",):
            decoded = source_array_subscripts(syn)
            if decoded is None or len(decoded[1]) != rank:
                return False
            if any(
                not sub_spec.is_range
                and (sub_spec.expr_node is None or expr_rank_in_domain(program, sub_spec.expr_node) != 0)
                for sub_spec in decoded[1]
            ):
                return False
            continue
        if tag == "FunctionCall" and fp == ("name",):
            subs = _flatten_sub_items(source_field(syn, "subscripts") or source_field(syn, "actuals"))
            if len(subs) == rank and all(_is_scalar_subscript_item(it) for it in subs):
                continue
            return False
        if tag in ("DataStmt", "ImpliedDo") and fp == ("name",):
            subs = _flatten_sub_items(source_field(syn, "subscripts") or source_field(syn, "actuals"))
            if len(subs) == rank and all(_is_scalar_subscript_item(it) for it in subs):
                continue
            return False
        if tag == "Identifier" and fp == ("name",):
            pinfo = parent_by_nid.get(rid.node_id)
            if pinfo is None:
                return False
            pnid, pfield = pinfo
            psyn = program.node(pnid).syntax.source
            psp = psyn.node_id.structural_path
            ptag = str(psp[1]) if len(psp) > 1 else ""
            if ptag == "Assignment" and pfield in ("designator", "target", "lhs", "value", "rhs", "expr"):
                continue
            if ptag == "BinaryOp" and source_scalar_str(psyn, "op").strip() in ("+", "-", "*", "/", "**"):
                continue
            if ptag == "UnaryOp" and source_scalar_str(psyn, "op").strip() in ("+", "-"):
                continue
            if ptag == "ParenExpr":
                continue
            if ptag == "Call" and pfield == "actuals":
                if program.call_plan_for_node(pnid) is not None:
                    continue
                return False
            if ptag == "FunctionCall" and pfield == "actuals":
                if program.call_plan_for_node(pnid) is not None:
                    continue
                fname = (source_scalar_str(psyn, "name") or source_scalar_str(psyn, "base_name")).strip().lower()
                if fname in _SMALL_FARRS_SAFE_INTRINSICS:
                    continue
                return False
            return False
        return False
    return True


def _entity_used_as_whole_array(
    program: BoundProgram,
    eid: EntityID,
    rank: int,
) -> bool:
    """Conservative allow-list: True unless every reference to *eid* is a rank-matching scalar element subscript."""
    from alforce.hir.source_model import ActualKeywordToken, SourceActual

    refs_by_eid, _refs_by_file, shared_eids, _ents_by_scope = _program_ref_index(program)
    if eid in shared_eids:
        return True

    def _flatten_sub_items(items: tuple[object, ...]) -> list[object]:
        flat: list[object] = []
        for it in items:
            if isinstance(it, SourceSequenceValue):
                flat.extend(_flatten_sub_items(it.items))
            else:
                flat.append(it)
        return flat

    def _is_scalar_subscript_item(item: object) -> bool:
        if isinstance(item, SourceChild):
            nid = item.node_id
        elif isinstance(item, SourceActual):
            if isinstance(item.keyword, ActualKeywordToken):
                return False
            val = item.value
            if not hasattr(val, "expression_node") or not isinstance(getattr(val, "expression_node"), NodeID):
                return False
            nid = getattr(val, "expression_node")
        else:
            return False
        sub_syn = program.node(nid).syntax.source
        sub_sp = sub_syn.node_id.structural_path
        sub_tag = str(sub_sp[1]) if len(sub_sp) > 1 else ""
        if sub_tag == "Range":
            return False
        return expr_rank_in_domain(program, nid) == 0

    for rid, _ref in refs_by_eid.get(eid, ()):
        syn = program.node(rid.node_id).syntax.source
        sp = syn.node_id.structural_path
        tag = str(sp[1]) if len(sp) > 1 else ""
        fp = rid.field_path
        if tag == "Assignment" and fp == ("name",):
            subs = _flatten_sub_items(source_field(syn, "subscripts"))
            if len(subs) != rank or not all(_is_scalar_subscript_item(it) for it in subs):
                return True
            continue
        if tag == "ArrayRef" and fp == ("name",):
            decoded = source_array_subscripts(syn)
            if decoded is None or len(decoded[1]) != rank:
                return True
            if any(
                sub_spec.is_range or sub_spec.expr_node is None or expr_rank_in_domain(program, sub_spec.expr_node) != 0
                for sub_spec in decoded[1]
            ):
                return True
            continue
        if tag == "FunctionCall" and fp == ("name",):
            subs = _flatten_sub_items(source_field(syn, "subscripts") or source_field(syn, "actuals"))
            if len(subs) != rank or not all(_is_scalar_subscript_item(it) for it in subs):
                return True
            continue
        if tag in ("DataStmt", "ImpliedDo") and fp == ("name",):
            subs = _flatten_sub_items(source_field(syn, "subscripts") or source_field(syn, "actuals"))
            if len(subs) != rank or not all(_is_scalar_subscript_item(it) for it in subs):
                return True
            continue
        return True
    return False


def _entity_is_omp_private(
    program: BoundProgram,
    eid: EntityID,
    state: "BoundLoweringState | None",
) -> bool:
    """True when *eid* is named in an OpenMP ``private(...)`` clause in this unit.

    A private list item is privatized by default-constructing a fresh object
    per thread (OpenMP 5.2 §2.21.3.5).  For a fixed-shape Fortran array the
    bounds are part of the declaration, so they only survive that
    construction when the C++ type carries the shape.
    """
    if state is None:
        return False
    from alforce.lowering.bound_omp import omp_private_entity_ids

    return eid in omp_private_entity_ids(program, state.scope_id)


def _file_input_missing_info(
    program: BoundProgram,
    arena: GuardArena,
    file_id: FileID,
) -> tuple[GuardID, set[GuardID], str]:
    known: list[GuardID] = []
    unknown: set[GuardID] = set()
    first_reason = ""
    for rec in program.invalid_subdomains:
        if rec.status is not ConfigDomainStatus.INPUT_MISSING:
            continue
        if rec.scope_id.file_id != file_id:
            continue
        if not first_reason:
            first_reason = rec.reason
        if arena.satisfiable(rec.guard) is Proof.UNKNOWN:
            unknown.add(rec.guard)
        else:
            known.append(arena.not_(rec.guard))
    not_known = arena.and_(*known) if known else arena.true()
    return not_known, unknown, first_reason


def _is_entity_saved_at_guard(
    program: BoundProgram,
    arena: GuardArena,
    eid: EntityID,
    guard: GuardID,
) -> bool:
    entity = program.entity(eid)
    if not entity.declarations:
        return False
    bdecl = entity.declarations[0]
    for sc in bdecl.storage.cases:
        if isinstance(sc.value, StorageID) and arena.satisfiable(arena.and_(guard, sc.guard)) is not Proof.NO:
            try:
                splan = program.storage_plan(sc.value)
            except MissingBoundRecord:
                continue
            if not isinstance(splan.guarded_lifetime, NoGuardedLifetime):
                for lc in splan.guarded_lifetime.cases:
                    if arena.satisfiable(arena.and_(guard, lc.guard)) is not Proof.NO:
                        return lc.value is StorageLifetime.SAVED
            return splan.lifetime is StorageLifetime.SAVED
    for rc in bdecl.role.cases:
        if arena.satisfiable(arena.and_(guard, rc.guard)) is not Proof.NO:
            return rc.value.save
    return False


def _emit_guarded_var_decls(
    program: BoundProgram,
    arena: GuardArena,
    decl_node_id: NodeID,
    emitted_name: str,
    entries: list[tuple[GuardID, CppType, CppExpression | None, bool, bool]],
    is_param: bool,
    is_module_scope: bool = False,
) -> list[CppStatement]:
    distinct_keys = {
        (_cpp_type_key(cpp_t), init_e.render() if init_e is not None else "", is_fill, is_st)
        for _g, cpp_t, init_e, is_fill, is_st in entries
    }
    if len(distinct_keys) <= 1:
        return [
            _make_cpp_var_decl(
                emitted_name, entries[0][1], entries[0][2], is_param, entries[0][3], entries[0][4],
                is_module_scope=is_module_scope,
            )
        ]

    entry_guards = tuple(g for g, _t, _i, _f, _s in entries)
    group = _matching_conditional_group(program, arena, entry_guards)
    stmts: list[CppStatement] = []
    if group is not None:
        origin, arms = group
        for arm_id, arm_guard in arms:
            _mg, matched_type, matched_init, matched_fill, matched_static = next(
                (g, cpp_t, init_e, is_fill, is_st)
                for g, cpp_t, init_e, is_fill, is_st in entries
                if arena.equivalent(g, arm_guard) is Proof.YES
            )
            stmts.append(CppPreprocDirective(text=program.arm_directive(arm_id)))
            stmts.append(
                _make_cpp_var_decl(
                    emitted_name, matched_type, matched_init, is_param, matched_fill, matched_static,
                    is_module_scope=is_module_scope,
                )
            )
        stmts.append(CppPreprocDirective(text=program.end_directive(origin)))
        return stmts

    group_cover = _matching_conditional_group_cover(program, arena, entry_guards)
    if group_cover is None:
        from alforce.lowering.bound_guards import guarded_statements

        decl_domain = arena.or_(*entry_guards)
        cases: list[tuple[GuardID, list[CppStatement]]] = [
            (
                g,
                [
                    _make_cpp_var_decl(
                        emitted_name,
                        cpp_t,
                        init_e,
                        is_param,
                        is_fill,
                        is_st,
                        is_module_scope=is_module_scope,
                    )
                ],
            )
            for g, cpp_t, init_e, is_fill, is_st in entries
        ]
        try:
            return guarded_statements(program, arena, decl_domain, cases)
        except ValueError as exc:
            raise UnsupportedConstructError(
                "R2",
                "guarded declaration types do not map to source conditional groups",
                node_id=decl_node_id,
            ) from exc

    def emit_type_cases(
        group_index: int, case_indices: tuple[int, ...]
    ) -> list[CppStatement]:
        if not case_indices:
            return []
        if group_index == len(group_cover):
            leaf_keys = {
                (_cpp_type_key(cpp_t), init_e.render() if init_e is not None else "", is_fill, is_st)
                for _g, cpp_t, init_e, is_fill, is_st in (entries[idx] for idx in case_indices)
            }
            if len(leaf_keys) != 1:
                raise UnsupportedConstructError(
                    "R2",
                    "source group product leaves overlapping declaration types",
                    node_id=decl_node_id,
                )
            _, cpp_t, init_e, is_fill, is_st = entries[case_indices[0]]
            return [_make_cpp_var_decl(emitted_name, cpp_t, init_e, is_param, is_fill, is_st)]

        origin, arms, selected_arm_ids = group_cover[group_index]
        result: list[CppStatement] = []
        for arm_id, _arm_guard in arms:
            result.append(CppPreprocDirective(text=program.arm_directive(arm_id)))
            arm_cases = tuple(
                index for index in case_indices
                if selected_arm_ids[index] == arm_id
            )
            result.extend(emit_type_cases(group_index + 1, arm_cases))
        result.append(CppPreprocDirective(text=program.end_directive(origin)))
        return result

    return emit_type_cases(0, tuple(range(len(entries))))


def _lower_declaration(
    program: BoundProgram,
    arena: GuardArena,
    decl_node_id: NodeID,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState,
) -> list[CppStatement]:
    decl_node = program.node(decl_node_id)
    syntax = decl_node.syntax.source
    var_type = source_scalar_str(syntax, "var_type").strip().upper()
    if var_type in ("IMPLICIT", "EXTERNAL", "SAVE"):
        return []

    stmts: list[CppStatement] = []
    for var_item in source_field(syntax, "variables"):
        if not isinstance(var_item, SourceChild):
            continue
        var_bnode = program.node(var_item.node_id)
        if not isinstance(var_bnode.records, tuple):
            continue
        eid = next((rec for rec in var_bnode.records if isinstance(rec, EntityID)), None)
        if eid is None:
            continue
        entity = program.entity(eid)
        if not entity.declarations:
            continue
        bdecl = entity.declarations[0]
        if any(
            (case.value.external and not case.value.pointer) or case.value.intrinsic or case.value.statement_function
            for case in bdecl.role.cases
        ):
            continue
        emitted_name = program.single_name_for(eid).emitted_name
        if eid in emitted_entities and eid not in state.emitted_guards:
            is_param_e = any(case.value.parameter for case in bdecl.role.cases)
            if not is_param_e and not state.is_module_scope and bdecl.initializer.cases:
                st_b = guarded_case_value_or_none(bdecl.storage, var_bnode.source_guard, program.guard_arena())
                from alforce.hir.semantic_values import StorageID, StorageKind as _SK
                if isinstance(st_b, StorageID) and st_b.kind is _SK.EQUIVALENCE:
                    for ic in bdecl.initializer.cases:
                        if (
                            isinstance(ic.value, Initializer)
                            and ic.value.source_nodes
                            and arena.satisfiable(arena.and_(var_bnode.source_guard, ic.guard)) is not Proof.NO
                        ):
                            init_rhs = lower_bound_expr(
                                program, ic.value.source_nodes[0], int_width, real_width,
                                optional_bindings=state.optional_bindings,
                            )
                            assign_s = CppExprStmt(
                                expr_obj=CppBinaryOp(
                                    left=CppVariableRef(name=emitted_name),
                                    op=" = ",
                                    right=init_rhs,
                                )
                            )
                            if _is_entity_saved_at_guard(program, arena, eid, var_bnode.source_guard):
                                eq_flag = f"_f2c_eq_init_{emitted_name}"
                                eq_iife = CppIifeExpr(
                                    stmts=[assign_s, CppReturn(value_expr=CppLiteral(value="true"))],
                                    return_type=CppFundamentalType("bool", 1),
                                )
                                stmts.append(
                                    CppVarDecl(
                                        name=eq_flag,
                                        type=CppFundamentalType("bool", 1),
                                        is_static=True,
                                        is_const=True,
                                        init_expr=eq_iife,
                                    )
                                )
                                stmts.append(
                                    CppExprStmt(expr_obj=CppStaticCast(target_type="void", inner=CppVariableRef(name=eq_flag)))
                                )
                            else:
                                stmts.append(assign_s)
                            break
            continue
        emitted_entities.add(eid)
        if eid in state.hoisted_save_entities:
            stmts.append(
                CppVarDecl(
                    name=emitted_name,
                    type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0)),
                    init_expr=CppVariableRef(name=state.hoisted_save_entities[eid]),
                )
            )
            continue
        var_guard = var_bnode.source_guard
        already_emitted = state.emitted_guards.get(eid, arena.false())
        emit_guard = arena.and_(var_guard, arena.not_(already_emitted))
        if arena.satisfiable(emit_guard) is Proof.NO:
            continue

        active_cases = [
            c for c in bdecl.type.cases
            if arena.satisfiable(arena.and_(emit_guard, c.guard)) is not Proof.NO
        ]
        active_shapes = [
            sc for sc in bdecl.shape.cases
            if arena.satisfiable(arena.and_(emit_guard, sc.guard)) is not Proof.NO
        ]
        if not active_cases:
            continue
        state.emitted_guards[eid] = arena.or_(already_emitted, emit_guard)

        is_param = any(
            c.value.parameter
            for c in bdecl.role.cases
            if arena.satisfiable(arena.and_(emit_guard, c.guard)) is not Proof.NO
        )
        const_gv = program.constant_value(eid) if is_param else None
        cached_init: list[tuple[CppExpression | None, bool]] = []

        def _get_init_node() -> NodeID | None:
            for ic in bdecl.initializer.cases:
                if (
                    isinstance(ic.value, Initializer)
                    and ic.value.source_nodes
                    and arena.satisfiable(arena.and_(emit_guard, ic.guard)) is not Proof.NO
                ):
                    return ic.value.source_nodes[0]
            return None

        def _get_init_expr(target_t: TypeExpr | None = None) -> tuple[CppExpression | None, bool]:
            init_nid = _get_init_node()
            if init_nid is None:
                return None, False
            if (
                isinstance(target_t, IntrinsicTypeExpr)
                and target_t.category is not IntrinsicCategory.CHARACTER
            ):
                init_syn = program.node(init_nid).syntax.source
                init_st = init_syn.node_id.structural_path
                init_tag = str(init_st[1]) if len(init_st) > 1 else ""
                if init_tag == "Literal" and source_scalar_str(init_syn, "lit_type").strip().upper() == "HOLLERITH":
                    from alforce.cpp_ir.emitter import emit_type
                    tcpp = emit_type(type_expr_to_cpp(target_t, int_width, real_width, program=program))
                    raw_h = source_scalar_str(init_syn, "literal")
                    return lower_hollerith_expr(raw_h, tcpp), False
            if cached_init:
                return cached_init[0]
            resolved_init = lower_bound_expr(
                program, init_nid, int_width, real_width, optional_bindings=state.optional_bindings
            )
            is_scalar_fill = expr_rank_in_domain(program, init_nid) == 0
            cached_init.append((resolved_init, is_scalar_fill))
            return resolved_init, is_scalar_fill

        decl_entries: list[tuple[GuardID, CppType, CppExpression | None, bool, bool]] = []
        dyn_char_resize_expr: CppExpression | None = None
        ptr_char_set_len_expr: CppExpression | None = None
        ptr_char_bind_expr: tuple[CppExpression, bool] | None = None
        deferred_comp_ptr_inits: list[CppStatement] = []
        if is_param and const_gv is not None:
            active_consts = [
                cc for cc in const_gv.cases
                if arena.satisfiable(arena.and_(emit_guard, cc.guard)) is not Proof.NO
            ]
            for tc in active_cases:
                elem_cpp = _type_expr_to_cpp(tc.value, int_width, real_width, program=program)
                for sc in active_shapes:
                    ts_guard = arena.and_(emit_guard, tc.guard, sc.guard)
                    if arena.satisfiable(ts_guard) is Proof.NO:
                        continue
                    cpp_t = (
                        shape_to_cpp_array_type(elem_cpp, sc.value)
                        if isinstance(sc.value, ShapeSpec)
                        else elem_cpp
                    )
                    matched_const = False
                    init_nid_p = _get_init_node()
                    use_source_init_param = False
                    if init_nid_p is not None and not state.is_module_scope and not isinstance(sc.value, ShapeSpec):
                        # Check if the PARAMETER initializer contains an ArrayConstructor / ImpliedDo
                        # (e.g. SIZE([( [(i*j, i=1,j)], j=1,2 )])) or is a COMPLEX Literal.
                        from alforce.hir.source_model import SourceChoice, SourceMappingValue, SourceSequenceValue

                        stack_pc: list[object] = [SourceChild(init_nid_p)]
                        while stack_pc:
                            cur_pc = stack_pc.pop()
                            if isinstance(cur_pc, SourceChild):
                                csyn = program.node(cur_pc.node_id).syntax.source
                                csp = csyn.node_id.structural_path
                                ctag = str(csp[1]) if len(csp) > 1 else ""
                                if ctag == "ImpliedDo":
                                    use_source_init_param = True
                                    break
                                for fld_pc in csyn.fields:
                                    stack_pc.extend(fld_pc.items)
                            elif isinstance(cur_pc, (SourceSequenceValue, SourceMappingValue)):
                                stack_pc.extend(getattr(cur_pc, "items", ()) or getattr(cur_pc, "entries", ()))
                            elif isinstance(cur_pc, SourceChoice):
                                for alt_pc in cur_pc.alternatives:
                                    stack_pc.extend(alt_pc.items)
                            elif hasattr(cur_pc, "value"):
                                stack_pc.append(getattr(cur_pc, "value"))
                            elif hasattr(cur_pc, "expression_node") and isinstance(getattr(cur_pc, "expression_node"), NodeID):
                                stack_pc.append(SourceChild(getattr(cur_pc, "expression_node")))
                    cx_lit_agg: CppExpression | None = None
                    if (
                        init_nid_p is not None
                        and isinstance(tc.value, IntrinsicTypeExpr)
                        and tc.value.category is IntrinsicCategory.COMPLEX
                    ):
                        init_syn_cx = program.node(init_nid_p).syntax.source
                        init_sp_cx = init_syn_cx.node_id.structural_path
                        if (
                            len(init_sp_cx) > 1
                            and str(init_sp_cx[1]) == "Literal"
                            and source_scalar_str(init_syn_cx, "lit_type").strip().upper() in ("COMPLEX", "DOUBLE_COMPLEX")
                        ):
                            comp_nodes_cx = [
                                it.node_id for it in source_field(init_syn_cx, "value") if isinstance(it, SourceChild)
                            ]
                            if len(comp_nodes_cx) == 2:
                                from alforce.lowering._stmt_constructs import _collect_expr_ident_names

                                ident_cx: set[str] = set()
                                _collect_expr_ident_names(program, comp_nodes_cx[0], ident_cx)
                                _collect_expr_ident_names(program, comp_nodes_cx[1], ident_cx)
                                if not ident_cx:
                                    from alforce.abi.names import complex_ctor_name
                                    from alforce.cpp_ir.expressions import CppAggregateInit
                                    from alforce.lowering.bound_array import explicit_kind_width

                                    r_cx = lower_bound_expr(program, comp_nodes_cx[0], int_width, real_width)
                                    i_cx = lower_bound_expr(program, comp_nodes_cx[1], int_width, real_width)
                                    w_cx = explicit_kind_width(tc.value) or real_width
                                    cx_lit_agg = CppAggregateInit(type_name=complex_ctor_name(w_cx), elements=[r_cx, i_cx])
                    for cc in active_consts:
                        inter = arena.and_(ts_guard, cc.guard)
                        if arena.satisfiable(inter) is not Proof.NO:
                            matched_const = True
                            val_expr_p: CppExpression | None
                            if isinstance(cc.value, BuildConstantExpression):
                                val_expr_p = lower_bound_expr(
                                    program, cc.value.node_id, int_width, real_width,
                                    optional_bindings=state.optional_bindings,
                                    arena=arena, active_guard=inter,
                                )
                                isf_p = isinstance(cpp_t, CppArrayType) and expr_rank_in_domain(program, cc.value.node_id) == 0
                            elif use_source_init_param:
                                val_expr_p, isf_p = _get_init_expr(tc.value)
                            elif cx_lit_agg is not None:
                                val_expr_p, isf_p = cx_lit_agg, False
                            else:
                                val_expr_p = _const_value_to_cpp(cc.value, tc.value, int_width, real_width, program=program)
                                isf_p = isinstance(cpp_t, CppArrayType) and not isinstance(cc.value, ConstArrayValue)
                            decl_entries.append((inter, cpp_t, val_expr_p, isf_p, False))
                    if not matched_const:
                        ie, isf = _get_init_expr()
                        decl_entries.append((ts_guard, cpp_t, ie, isinstance(cpp_t, CppArrayType) and isf, False))
        else:
            decl_role = next(
                (
                    rc.value
                    for rc in bdecl.role.cases
                    if arena.satisfiable(arena.and_(emit_guard, rc.guard)) is not Proof.NO
                ),
                None,
            )
            for tc in active_cases:
                init_expr, is_scalar_fill = _get_init_expr(tc.value)
                for sc in active_shapes:
                    ts_guard = arena.and_(emit_guard, tc.guard, sc.guard)
                    if arena.satisfiable(ts_guard) is Proof.NO:
                        continue
                    is_decl_alloc = bool(decl_role and decl_role.allocatable)
                    is_decl_ptr = bool(decl_role and decl_role.pointer)
                    is_st_entry = (
                        not is_param
                        and not state.is_module_scope
                        and _is_entity_saved_at_guard(program, arena, eid, ts_guard)
                    )
                    use_init: CppExpression | None
                    local_scalar_fill = is_scalar_fill
                    if (
                        isinstance(tc.value, IntrinsicTypeExpr)
                        and tc.value.category is IntrinsicCategory.CHARACTER
                        and isinstance(tc.value.character_length, SpecificationCharacterLength)
                        and not (is_decl_alloc or is_decl_ptr)
                        and isinstance(sc.value, NoShape)
                    ):
                        from alforce.type_mapping import fstring_dyn_type_name
                        dyn_t = fstring_dyn_type_name()
                        cpp_t = CppNamedType(name=dyn_t)
                        len_e = lower_bound_expr(
                            program,
                            tc.value.character_length.expression_node,
                            int_width,
                            real_width,
                            optional_bindings=state.optional_bindings,
                        )
                        use_init = init_expr if init_expr is not None else CppFunctionCall(name=dyn_t, args=[len_e])
                    else:
                        if (
                            isinstance(tc.value, IntrinsicTypeExpr)
                            and tc.value.category is IntrinsicCategory.CHARACTER
                            and isinstance(tc.value.character_length, SpecificationCharacterLength)
                            and isinstance(sc.value, ShapeSpec)
                            and not (is_decl_alloc or is_decl_ptr)
                        ):
                            from alforce.type_mapping import fstring_dyn_type_name
                            cpp_t = shape_to_cpp_array_type(
                                CppNamedType(name=fstring_dyn_type_name()),
                                sc.value,
                            )
                            dyn_char_resize_expr = lower_bound_expr(
                                program,
                                tc.value.character_length.expression_node,
                                int_width,
                                real_width,
                                optional_bindings=state.optional_bindings,
                            )
                        else:
                            cpp_t = decl_cpp_type(
                                tc.value, sc.value, decl_role, int_width, real_width, program=program
                            )
                            if (
                                is_decl_ptr
                                and isinstance(sc.value, NoShape)
                                and not state.is_module_scope
                                and isinstance(cpp_t, CppStringType)
                                and cpp_t.pointer_view
                                and not cpp_t.deferred
                            ):
                                from alforce.abi.names import char_length_fn_name as _clfn_pview

                                if (
                                    isinstance(tc.value, IntrinsicTypeExpr)
                                    and tc.value.category is IntrinsicCategory.CHARACTER
                                    and isinstance(tc.value.character_length, SpecificationCharacterLength)
                                ):
                                    ptr_char_set_len_expr = CppFunctionCall(
                                        name=_clfn_pview(),
                                        args=[
                                            lower_bound_expr(
                                                program,
                                                tc.value.character_length.expression_node,
                                                int_width,
                                                real_width,
                                                optional_bindings=state.optional_bindings,
                                            )
                                        ],
                                    )
                                elif cpp_t.length > 0:
                                    ptr_char_set_len_expr = CppLiteral(value=str(cpp_t.length))
                        if (
                            isinstance(sc.value, ShapeSpec)
                            and isinstance(cpp_t, CppArrayType)
                            and not (is_decl_alloc or is_decl_ptr)
                            and any(
                                not dim.lower_value.cases or not dim.upper_value.cases
                                for dim in sc.value.dimensions
                            )
                        ):
                            dyn_exts: list[str] = []
                            dyn_lbs: list[str] = []
                            for dim in sc.value.dimensions:
                                if dim.lower_value.cases:
                                    lo_v = int(uniform_guarded_value(dim.lower_value))
                                    lo_s = str(lo_v)
                                elif isinstance(dim.lower_expression, BoundExpression):
                                    lo_src = dim.lower_expression.source
                                    lo_s = lower_bound_expr(
                                        program,
                                        lo_src if isinstance(lo_src, NodeID) else lo_src.node_id,
                                        int_width,
                                        real_width,
                                        local_vars=state.local_vars or None,
                                        optional_bindings=state.optional_bindings,
                                    ).render()
                                else:
                                    lo_s = "1"
                                lo_is_one = (
                                    (bool(dim.lower_value.cases) and int(uniform_guarded_value(dim.lower_value)) == 1)
                                    or (not dim.lower_value.cases and not isinstance(dim.lower_expression, BoundExpression))
                                )
                                if dim.lower_value.cases and dim.upper_value.cases:
                                    hi_v = int(uniform_guarded_value(dim.upper_value))
                                    ext_s = str(min(2147483647, max(0, hi_v - int(lo_s) + 1)))
                                else:
                                    if dim.upper_value.cases:
                                        hi_s = str(int(uniform_guarded_value(dim.upper_value)))
                                    elif isinstance(dim.upper_expression, BoundExpression):
                                        hi_src = dim.upper_expression.source
                                        hi_s = lower_bound_expr(
                                            program,
                                            hi_src if isinstance(hi_src, NodeID) else hi_src.node_id,
                                            int_width,
                                            real_width,
                                            local_vars=state.local_vars or None,
                                            optional_bindings=state.optional_bindings,
                                        ).render()
                                    else:
                                        hi_s = "0"
                                    ext_s = (
                                        f"{ext_fn_name()}({hi_s})"
                                        if lo_is_one
                                        else f"{ext_fn_name()}({lo_s}, {hi_s})"
                                    )
                                dyn_exts.append(ext_s)
                                dyn_lbs.append(lo_s)
                            cpp_t = replace(
                                cpp_t,
                                extents=dyn_exts,
                                lower_bounds=dyn_lbs,
                            )
                        use_init = init_expr
                        local_scalar_fill = is_scalar_fill
                        if is_decl_alloc and isinstance(cpp_t, CppArrayType):
                            from alforce.cpp_ir.cpp_types import CppTemplateType, KIND_CLASS_DESC, KIND_POLY
                            if (
                                isinstance(cpp_t.element_type, CppTemplateType)
                                and cpp_t.element_type.kind in (KIND_CLASS_DESC, KIND_POLY)
                            ):
                                use_init = None
                            else:
                                use_init = CppInitializerList(elements=[])
                        elif is_decl_ptr or is_decl_alloc:
                            if is_decl_ptr and decl_role and decl_role.entity_kind is EntityKind.PROCEDURE:
                                p_init_v = guarded_case_value_or_none(bdecl.initializer, ts_guard, program.guard_arena()) if bdecl.initializer.cases else None
                                if isinstance(p_init_v, Initializer) and p_init_v.source_nodes:
                                    use_init = lower_proc_target_expr(
                                        program, p_init_v.source_nodes[0], int_width, real_width,
                                    )
                                else:
                                    use_init = CppLiteral(value="nullptr")
                            elif is_decl_ptr and init_expr is not None:
                                from alforce.cpp_ir.cpp_types import is_scalar_ptr_like

                                init_nid_p = _get_init_node()
                                if init_nid_p is not None:
                                    in_syn_p = program.node(init_nid_p).syntax.source
                                    in_st_p = in_syn_p.node_id.structural_path
                                    in_tag_p = str(in_st_p[1]) if len(in_st_p) > 1 else ""
                                    in_fn_p = (source_scalar_str(in_syn_p, "name") or source_scalar_str(in_syn_p, "base_name")).strip().lower()
                                    if in_tag_p == "FunctionCall" and in_fn_p == "null":
                                        use_init = None
                                    elif isinstance(sc.value, NoShape) and is_scalar_ptr_like(cpp_t):
                                        use_init = CppUnaryOp(op="&", operand=init_expr)
                                    elif isinstance(sc.value, NoShape) and isinstance(cpp_t, CppStringType) and cpp_t.pointer_view:
                                        if state.is_module_scope:
                                            use_init = init_expr
                                        else:
                                            use_init = None
                                            ptr_char_bind_expr = (init_expr, bool(cpp_t.deferred))
                                    else:
                                        use_init = None
                                else:
                                    use_init = None
                            else:
                                use_init = None
                        elif (
                            not (decl_role and decl_role.dummy)
                            and not state.is_module_scope
                            and use_init is None
                            and isinstance(cpp_t, CppArrayType)
                        ):
                            from alforce.cpp_ir.cpp_types import is_zero_fillable_local_element_type
                            from alforce.type_mapping import _array_shape_is_compile_time

                            is_omp_priv = _entity_is_omp_private(program, eid, state)
                            if (
                                isinstance(cpp_t.element_type, CppFundamentalType)
                                and _array_shape_is_compile_time(cpp_t)
                                and (
                                    not _entity_used_as_whole_array(program, eid, len(cpp_t.extents))
                                    or _entity_small_whole_array_farrs_ok(program, eid, tc.value, cpp_t, decl_role)
                                    or is_omp_priv
                                )
                            ):
                                cpp_t.local_inline_storage = True
                                # F2018 8.5.16(4): main PROGRAM variables implicitly
                                # have the SAVE attribute. Placing trivially-destructible
                                # inline farrs in static (.bss) storage preserves both
                                # implicit SAVE and zero-initialization without stack
                                # runtime memset or redundant ``= {}``.
                                if (
                                    state.is_program_scope
                                    and eid.scope.kind is ScopeKind.PROGRAM
                                    and not is_omp_priv
                                ):
                                    is_st_entry = True
                            if (
                                is_st_entry
                                or state.finit_local_zero
                                or (state.is_program_scope and eid.scope.kind is ScopeKind.PROGRAM)
                            ) and is_zero_fillable_local_element_type(
                                cpp_t.element_type
                            ):
                                cpp_t.zero_init = True
                        elif (
                            not state.is_module_scope
                            and not (decl_role and decl_role.dummy)
                            and use_init is None
                            and not isinstance(cpp_t, CppArrayType)
                            and isinstance(tc.value, IntrinsicTypeExpr)
                            and (
                                tc.value.category in (
                                    IntrinsicCategory.INTEGER,
                                    IntrinsicCategory.REAL,
                                    IntrinsicCategory.COMPLEX,
                                    IntrinsicCategory.LOGICAL,
                                )
                                or (
                                    tc.value.category is IntrinsicCategory.CHARACTER
                                    and (is_st_entry or state.finit_local_zero)
                                    and isinstance(cpp_t, CppStringType)
                                    and not cpp_t.deferred
                                    and not cpp_t.pointer_view
                                )
                            )
                        ):
                            use_init = (
                                CppLiteral(value="{}")
                                if tc.value.category is IntrinsicCategory.CHARACTER
                                else CppLiteral(value="{0}")
                            )
                    decl_entries.append(
                        (ts_guard, cpp_t, use_init, isinstance(cpp_t, CppArrayType) and local_scalar_fill, is_st_entry)
                    )
                    if (
                        not is_decl_ptr
                        and not is_decl_alloc
                        and not state.is_module_scope
                        and isinstance(sc.value, NoShape)
                        and isinstance(tc.value, DerivedTypeExpr)
                        and not tc.value.polymorphic
                        and program.has_type_layout(tc.value.type_id)
                    ):
                        ly_d = program.type_layout(tc.value.type_id)
                        for mc_d in ly_d.members:
                            mc_val = guarded_case_value_or_none(mc_d, ts_guard, arena)
                            if mc_val is None:
                                continue
                            comp_eid = mc_val.entity
                            comp_decls = program.entity(comp_eid).declarations
                            if not comp_decls:
                                continue
                            comp_role = guarded_case_value_or_none(comp_decls[0].role, ts_guard, arena)
                            comp_shape = guarded_case_value_or_none(comp_decls[0].shape, ts_guard, arena)
                            if not (
                                comp_role
                                and comp_role.pointer
                                and comp_role.entity_kind is not EntityKind.PROCEDURE
                                and isinstance(comp_shape, NoShape)
                                and comp_decls[0].initializer.cases
                            ):
                                continue
                            comp_init = guarded_case_value_or_none(comp_decls[0].initializer, ts_guard, arena)
                            if not (isinstance(comp_init, Initializer) and comp_init.source_nodes):
                                continue
                            ci_nid = comp_init.source_nodes[0]
                            ci_node = program.node(ci_nid)
                            ci_syn = ci_node.syntax.source
                            ci_st = ci_syn.node_id.structural_path
                            ci_tag = str(ci_st[1]) if len(ci_st) > 1 else ""
                            ci_fn = (source_scalar_str(ci_syn, "name") or source_scalar_str(ci_syn, "base_name")).strip().lower()
                            if ci_tag == "FunctionCall" and ci_fn == "null":
                                continue
                            ci_ref = (
                                next((r for r in ci_node.records if isinstance(r, ReferenceID)), None)
                                if isinstance(ci_node.records, tuple)
                                else None
                            )
                            if ci_ref is None or not program.reference(ci_ref).targets.cases:
                                continue
                            ptgt_eid = guarded_case_value_or_none(program.reference(ci_ref).targets, ts_guard, arena)
                            if ptgt_eid is None or ptgt_eid.scope.kind is ScopeKind.MODULE:
                                continue
                            comp_name = program.single_name_for(comp_eid).emitted_name
                            lhs_comp = CppMemberAccess(
                                target=CppVariableRef(name=emitted_name), member=comp_name
                            )
                            rhs_comp = lower_bound_expr(
                                program, ci_nid, int_width, real_width, optional_bindings=state.optional_bindings
                            )
                            comp_t = guarded_case_value_or_none(comp_decls[0].type, ts_guard, arena)
                            if isinstance(comp_t, IntrinsicTypeExpr) and comp_t.category is IntrinsicCategory.CHARACTER:
                                deferred_comp_ptr_inits.append(
                                    CppExprStmt(
                                        expr_obj=CppMethodCall(
                                            target=lhs_comp,
                                            method=(
                                                "bind_to"
                                                if isinstance(comp_t.character_length, DeferredCharacterLength)
                                                else "bind_address"
                                            ),
                                            args=[rhs_comp],
                                        )
                                    )
                                )
                            else:
                                deferred_comp_ptr_inits.append(
                                    CppExprStmt(
                                        expr_obj=CppBinaryOp(
                                            left=lhs_comp,
                                            op=" = ",
                                            right=CppUnaryOp(op="&", operand=rhs_comp),
                                        )
                                    )
                                )

        var_decls = _emit_guarded_var_decls(
            program, arena, decl_node_id, emitted_name, decl_entries, is_param,
            is_module_scope=state.is_module_scope,
        )
        if dyn_char_resize_expr is not None:
            var_decls = [
                *var_decls,
                CppExprStmt(
                    expr_obj=CppMethodCall(
                        target=CppVariableRef(name=emitted_name),
                        method="resize_each",
                        args=[dyn_char_resize_expr],
                    )
                ),
            ]
        elif ptr_char_set_len_expr is not None:
            var_decls = [
                *var_decls,
                CppExprStmt(
                    expr_obj=CppMethodCall(
                        target=CppVariableRef(name=emitted_name),
                        method="set_len",
                        args=[ptr_char_set_len_expr],
                    )
                ),
            ]
        if ptr_char_bind_expr is not None:
            bind_e, is_def_b = ptr_char_bind_expr
            var_decls = [
                *var_decls,
                CppExprStmt(
                    expr_obj=CppMethodCall(
                        target=CppVariableRef(name=emitted_name),
                        method="bind_to" if is_def_b else "bind_address",
                        args=[bind_e],
                    )
                ),
            ]
        if deferred_comp_ptr_inits:
            if is_st_entry:
                cinit_flag = f"_f2c_cinit_{emitted_name}"
                cinit_iife = CppIifeExpr(
                    stmts=[*deferred_comp_ptr_inits, CppReturn(value_expr=CppLiteral(value="true"))],
                    return_type=CppFundamentalType("bool", 1),
                )
                var_decls = [
                    *var_decls,
                    CppVarDecl(
                        name=cinit_flag,
                        type=CppFundamentalType("bool", 1),
                        is_static=True,
                        is_const=True,
                        init_expr=cinit_iife,
                    ),
                    CppExprStmt(expr_obj=CppStaticCast(target_type="void", inner=CppVariableRef(name=cinit_flag))),
                ]
            else:
                var_decls = [*var_decls, *deferred_comp_ptr_inits]
        if (
            arena.satisfiable(already_emitted) is not Proof.NO
            and arena.satisfiable(arena.and_(var_guard, arena.not_(emit_guard))) is not Proof.NO
        ):
            from alforce.lowering.bound_guards import guarded_statements

            stmts.extend(
                guarded_statements(
                    program,
                    arena,
                    var_guard,
                    [
                        (emit_guard, var_decls),
                        (arena.and_(var_guard, arena.not_(emit_guard)), []),
                    ],
                )
            )
        else:
            stmts.extend(var_decls)
    return stmts


def lower_bound_implicit_decls(
    program: BoundProgram,
    unit_node_id: NodeID,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState | None = None,
) -> list[CppStatement]:
    """Emit CppVarDecls for implicit entities not covered by an explicit Declaration."""
    arena = program.guard_arena()
    stmts: list[CppStatement] = []
    unit = program.node(unit_node_id)
    export_id = (next((record for record in unit.records
                       if isinstance(record, PlanID) and record.family is PlanFamily.EXPORT), None)
                 if isinstance(unit.records, tuple) else None)
    if export_id is None:
        raise ValueError(f"unit has no export plan: {unit_node_id}")
    for entity_id in program.export_plan(export_id).declarations:
        entity = program.entity(entity_id)
        eid = entity.entity_id
        if eid in emitted_entities:
            continue
        emitted_entities.add(eid)
        bdecl = entity.declarations[0]
        if any(
            isinstance(ic.value, Initializer) and not isinstance(ic.value, NoInitializer)
            for ic in bdecl.initializer.cases
        ):
            pass
        emitted_name = program.single_name_for(eid).emitted_name
        if state is not None and eid in state.hoisted_save_entities:
            stmts.append(
                CppVarDecl(
                    name=emitted_name,
                    type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0)),
                    init_expr=CppVariableRef(name=state.hoisted_save_entities[eid]),
                )
            )
            continue
        entries: list[tuple[GuardID, CppType, CppExpression | None, bool, bool]] = []
        is_dummy_or_ext_i = any(
            rc.value.dummy or rc.value.external or rc.value.intrinsic
            for rc in bdecl.role.cases
        )
        is_local_imp = not (state is not None and state.is_module_scope) and not is_dummy_or_ext_i
        init_z = bool(
            state is not None
            and (
                state.finit_local_zero
                or (state.is_program_scope and eid.scope.kind is ScopeKind.PROGRAM)
            )
            and is_local_imp
        )
        for c in bdecl.type.cases:
            elem_cpp = _type_expr_to_cpp(c.value, int_width, real_width, program=program)
            for sc in bdecl.shape.cases:
                inter = arena.and_(c.guard, sc.guard)
                if arena.satisfiable(inter) is Proof.NO:
                    continue
                cpp_t = (
                    shape_to_cpp_array_type(elem_cpp, sc.value)
                    if isinstance(sc.value, ShapeSpec)
                    else elem_cpp
                )
                is_st_entry = not (state is not None and state.is_module_scope) and _is_entity_saved_at_guard(
                    program, arena, eid, inter
                )
                z_expr: CppExpression | None = None
                if isinstance(cpp_t, CppArrayType):
                    from alforce.cpp_ir.cpp_types import is_zero_fillable_local_element_type
                    from alforce.type_mapping import _array_shape_is_compile_time

                    is_omp_priv_i = _entity_is_omp_private(program, eid, state)
                    if (
                        is_local_imp
                        and isinstance(cpp_t.element_type, CppFundamentalType)
                        and _array_shape_is_compile_time(cpp_t)
                        and (
                            not _entity_used_as_whole_array(program, eid, len(cpp_t.extents))
                            or _entity_small_whole_array_farrs_ok(program, eid, c.value, cpp_t, None)
                            or is_omp_priv_i
                        )
                    ):
                        cpp_t.local_inline_storage = True
                        if (
                            state is not None
                            and state.is_program_scope
                            and eid.scope.kind is ScopeKind.PROGRAM
                            and not is_omp_priv_i
                        ):
                            is_st_entry = True
                    if (init_z or is_st_entry) and is_zero_fillable_local_element_type(cpp_t.element_type):
                        cpp_t.zero_init = True
                elif (
                    is_local_imp
                    and isinstance(c.value, IntrinsicTypeExpr)
                    and (
                        c.value.category in (
                            IntrinsicCategory.INTEGER,
                            IntrinsicCategory.REAL,
                            IntrinsicCategory.COMPLEX,
                            IntrinsicCategory.LOGICAL,
                        )
                        or (
                            c.value.category is IntrinsicCategory.CHARACTER
                            and (init_z or is_st_entry)
                            and isinstance(cpp_t, CppStringType)
                            and not cpp_t.deferred
                            and not cpp_t.pointer_view
                        )
                    )
                ):
                    z_expr = (
                        CppLiteral(value="{}")
                        if c.value.category is IntrinsicCategory.CHARACTER
                        else CppLiteral(value="{0}")
                    )
                entries.append((inter, cpp_t, z_expr, False, is_st_entry))
        if not entries:
            continue
        stmts.extend(
            _emit_guarded_var_decls(
                program, arena, eid.declaration_node, emitted_name, entries, False
            )
        )
    return stmts
