"""Post-seal statement and declaration lowering from BoundProgram to CppIR."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
import re

from src.abi.names import default_int_type_name, raw_byte_buffer_type_name
from src.ast_nodes import NodeType
from src.cpp_ir.analysis import body_defines_label, body_has_goto_to
from src.cpp_ir.cpp_types import (
    KIND_COMMON_REF,
    CppArrayType,
    CppFundamentalType,
    CppNamedType,
    CppReferenceType,
    CppStringType,
    CppTemplateType,
    CppType,
    is_aliased_logical_cpp_type,
    is_complex_cpp_type,
)
from src.cpp_ir.expressions import (
    CppArrayRef,
    CppAsLogical,
    CppBinaryOp,
    CppExpression,
    CppF2CAbiCall,
    CppF2CArg,
    CppFortranArrayRef,
    CppFunctionCall,
    CppInitializerList,
    CppIifeExpr,
    CppLiteral,
    CppMemberAccess,
    CppMethodCall,
    CppParenExpr,
    CppReinterpretCast,
    CppSliceRange,
    CppSliceRef,
    CppStringLiteral,
    CppStaticCast,
    CppSubstringRef,
    CppSubstringWrite,
    CppTemplateInstantiation,
    CppUnaryOp,
    CppVariableRef,
)
from src.cpp_ir.nodes import (
    CppBackspaceStmt,
    CppBreak,
    CppCase,
    CppCloseStmt,
    CppCompound,
    CppContinue,
    CppElsewhere,
    CppEndfileStmt,
    CppExprStmt,
    CppFor,
    CppForallIndex,
    CppIf,
    CppForallStmt,
    CppGoto,
    CppInquireStmt,
    CppIolengthStmt,
    CppLabel,
    CppOpenStmt,
    CppPreprocDirective,
    CppReadStmt,
    CppReturn,
    CppRewindStmt,
    CppStatement,
    CppSwitch,
    CppVarDecl,
    CppWhereStmt,
    CppWhile,
    CppWriteStmt,
)
from src.hir.bound_program import BoundProgram
from src.hir.semantic_values import ConfigDomainStatus, EntityKind, InvalidSubdomainRecord
from src.lowering.bound_guards import (
    expr_const_in_domain,
    expr_rank_in_domain,
    expr_type_in_domain,
    guarded_case_value,
    guarded_case_value_or_none,
)
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_builder import (
    UnsupportedConstructError,
    source_array_subscripts,
    source_field,
    source_scalar_bool,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
)
from src.hir.semantic_plans import (
    BoundExpression,
    DataComponentStep,
    DataSubscriptStep,
    DataSubstringStep,
    DataTargetDesignator,
    DataWrite,
    DataWriteKind,
    Initializer,
    NoDataConstValue,
    NoGuardedLifetime,
    NoInitializer,
    NoResult,
    NoShape,
    ProcedurePlan,
    ResultProtocol,
    ShapeForm,
    ShapeSpec,
    StorageLifetime,
)
from src.hir.semantic_values import (
    AssumedCharacterLength,
    ConstArrayValue,
    DeferredCharacterLength,
    DerivedTypeExpr,
    EntityID,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    OriginID,
    PlanID,
    PlanFamily,
    ReferenceID,
    Role,
    SemanticConstValue,
    SpecificationCharacterLength,
    StorageID,
    StructureConstructor,
    TypeExpr,
    TypeID,
    UnlimitedPolymorphicTypeExpr,
)
from src.hir.source_model import (
    ArmID,
    SourceChild,
    SourceScalarValue,
    SourceChoice,
    SourceFieldValueChoice,
    SourceMappingValue,
    SourceNode,
    SourceSequenceValue,
    SourceSyntaxClass,
    SourceTypeSelectorSyntax,
    SourceUnitBodyPhase,
    SourceUnitBodySyntax,
)
from src.intrinsics import runtime_name
from src.lowering.bound_array import (
    const_array_to_cpp,
    decl_cpp_type,
    shape_to_cpp_array_type,
    type_expr_to_cpp,
)
from src.lowering.bound_expr import lower_bound_expr, lower_hollerith_expr, lower_proc_target_expr, lower_scalar_const_value
from src.lowering.bound_context import OptionalBindings


@dataclass(slots=True)
class BoundLoweringState:
    """Mutable per-unit counters for synthetic control-flow temporaries."""

    unit_name: str = ""
    is_function: bool = False
    return_var_name: str | None = None
    optional_bindings: OptionalBindings | None = None
    has_alternate_returns: bool = False
    call_temp_counter: int = 0
    do_trip_counter: int = 0
    select_counter: int = 0
    emitted_guards: dict[EntityID, GuardID] = field(default_factory=dict)
    non_ptr_shadows: frozenset[str] = frozenset()
    local_vars: dict[str, str] = field(default_factory=dict)
    hoisted_save_entities: Mapping[EntityID, str] = field(default_factory=dict)
    is_module_scope: bool = False
    data_init_counter: int = 0
    where_tmp_counter: int = 0
    forall_tmp_counter: int = 0
    assign_labels: dict[str, tuple[int, ...]] = field(default_factory=dict)
    finit_local_zero: bool = False
    exit_cleanup_stmts: list[CppStatement] = field(default_factory=list)
    res_tmp_counter: list[int] = field(default_factory=lambda: [0])


def collect_unit_assign_labels(
    program: BoundProgram,
    unit: SourceNode,
) -> dict[str, tuple[int, ...]]:
    """Collect ``ASSIGN label TO var`` label targets per variable within *unit*."""
    ub = source_single_field(unit, "unit_body")
    if not isinstance(ub, SourceUnitBodySyntax):
        return {}
    labels_by_var: dict[str, list[int]] = {}
    visited: set[NodeID] = set()

    def _walk_val(val: object) -> None:
        if isinstance(val, SourceChild):
            _walk_node(val.node_id)
        elif isinstance(val, SourceSequenceValue):
            for el in val.items:
                _walk_val(el)
        elif isinstance(val, SourceChoice):
            for alt in val.alternatives:
                for sub in alt.items:
                    _walk_val(sub)
        elif isinstance(val, SourceFieldValueChoice):
            for fv_arm in val.alternatives:
                _walk_val(fv_arm.value)

    def _walk_node(nid: NodeID) -> None:
        if nid in visited:
            return
        visited.add(nid)
        sn = program.node(nid).syntax.source
        if sn.syntax_class in (
            SourceSyntaxClass.SUBROUTINE,
            SourceSyntaxClass.FUNCTION,
            SourceSyntaxClass.MODULE,
            SourceSyntaxClass.SUBMODULE,
            SourceSyntaxClass.BLOCKDATA,
        ):
            return
        sp = sn.node_id.structural_path
        stag = str(sp[1]) if len(sp) > 1 else ""
        if stag == "Assignment" and source_scalar_bool(sn, "is_assign_stmt", False):
            tf = source_single_field(sn, "target")
            vf = source_single_field(sn, "value")
            if isinstance(tf, SourceChild) and isinstance(vf, SourceChild):
                tn = program.node(tf.node_id).syntax.source
                vn = program.node(vf.node_id).syntax.source
                vname = source_scalar_str(tn, "name").strip().lower()
                vv = source_single_field(vn, "value")
                lbl_val: int | None = None
                if isinstance(vv, SourceScalarValue) and isinstance(vv.value, int) and not isinstance(vv.value, bool):
                    lbl_val = vv.value
                else:
                    lit_s = source_scalar_str(vn, "literal").strip()
                    if lit_s.isdigit():
                        lbl_val = int(lit_s)
                if vname and lbl_val is not None:
                    bucket = labels_by_var.setdefault(vname, [])
                    if lbl_val not in bucket:
                        bucket.append(lbl_val)
            return
        for fld in sn.fields:
            for it in fld.items:
                _walk_val(it)

    for bi in ub.source_order:
        if bi.phase is SourceUnitBodyPhase.CONTAINED_UNIT:
            continue
        _walk_val(bi.child)

    return {k: tuple(v) for k, v in labels_by_var.items()}


def lower_bound_body_item(
    program: BoundProgram,
    arena: GuardArena,
    item: object,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    body_stmts: list[CppStatement],
    *,
    state: BoundLoweringState | None = None,
    enclosing_guard: GuardID | None = None,
) -> None:
    """Lower one SourceChild, SourceChoice, SourceFieldValueChoice, or SourceSequenceValue."""
    active_state = state if state is not None else BoundLoweringState()
    active_enclosing = enclosing_guard if enclosing_guard is not None else arena.true()
    if isinstance(item, SourceChild):
        if program.node(item.node_id).syntax.source.syntax_class in (
            SourceSyntaxClass.PROGRAM,
            SourceSyntaxClass.SUBROUTINE,
            SourceSyntaxClass.FUNCTION,
            SourceSyntaxClass.BLOCKDATA,
            SourceSyntaxClass.MODULE,
            SourceSyntaxClass.SUBMODULE,
        ):
            return
        child_stmts = lower_bound_stmt(
            program,
            arena,
            item.node_id,
            int_width,
            real_width,
            emitted_entities,
            state=active_state,
        )
        child_g = program.node(item.node_id).source_guard
        if (
            child_stmts
            and arena.satisfiable(child_g) is not Proof.NO
            and arena.implies(active_enclosing, child_g) is not Proof.YES
        ):
            from src.lowering.bound_guards import guarded_statements

            child_stmts = guarded_statements(
                program,
                arena,
                active_enclosing,
                [(child_g, child_stmts), (arena.not_(child_g), [])],
            )
        body_stmts.extend(child_stmts)
        return
    if isinstance(item, SourceSequenceValue):
        for sub in item.items:
            lower_bound_body_item(
                program,
                arena,
                sub,
                int_width,
                real_width,
                emitted_entities,
                body_stmts,
                state=active_state,
                enclosing_guard=active_enclosing,
            )
        return
    if isinstance(item, SourceFieldValueChoice):
        if not item.alternatives:
            return
        first_val_arm = item.alternatives[0].arm_id
        assert isinstance(first_val_arm, ArmID)
        origin = first_val_arm.conditional_origin
        for val_alt in item.alternatives:
            assert isinstance(val_alt.arm_id, ArmID)
            body_stmts.append(CppPreprocDirective(text=program.arm_directive(val_alt.arm_id)))
            lower_bound_body_item(
                program,
                arena,
                val_alt.value,
                int_width,
                real_width,
                emitted_entities,
                body_stmts,
                state=active_state,
                enclosing_guard=val_alt.guard,
            )
        body_stmts.append(CppPreprocDirective(text=program.end_directive(origin)))
        return
    if isinstance(item, SourceChoice):
        if not item.alternatives:
            return
        sat_alts = [
            alt
            for alt in item.alternatives
            if arena.satisfiable(arena.and_(active_enclosing, alt.guard)) is not Proof.NO
        ]
        if not sat_alts:
            return
        if len(sat_alts) == 1 and arena.implies(active_enclosing, sat_alts[0].guard) is Proof.YES:
            for sub in sat_alts[0].items:
                lower_bound_body_item(
                    program,
                    arena,
                    sub,
                    int_width,
                    real_width,
                    emitted_entities,
                    body_stmts,
                    state=active_state,
                    enclosing_guard=active_enclosing,
                )
            return
        first_arm = item.alternatives[0].arm_id
        assert isinstance(first_arm, ArmID)
        origin = first_arm.conditional_origin
        for alt in item.alternatives:
            assert isinstance(alt.arm_id, ArmID)
            body_stmts.append(CppPreprocDirective(text=program.arm_directive(alt.arm_id)))
            for sub in alt.items:
                lower_bound_body_item(
                    program,
                    arena,
                    sub,
                    int_width,
                    real_width,
                    emitted_entities,
                    body_stmts,
                    state=active_state,
                    enclosing_guard=alt.guard,
                )
        body_stmts.append(CppPreprocDirective(text=program.end_directive(origin)))


def _lower_body_fields(
    program: BoundProgram,
    arena: GuardArena,
    items: tuple[object, ...],
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState,
) -> list[CppStatement]:
    out: list[CppStatement] = []
    for item in items:
        lower_bound_body_item(
            program,
            arena,
            item,
            int_width,
            real_width,
            emitted_entities,
            out,
            state=state,
        )
    from src.lowering.bound_omp import reattach_pending_omp_directives
    return reattach_pending_omp_directives(out)


def _fortran_fmt_to_cpp(fmt: str) -> str:
    if not fmt or fmt == "*":
        return "*"
    if fmt.startswith('"') and fmt.endswith('"'):
        return fmt
    inner = fmt
    if len(inner) >= 2 and inner[0] == "'" and inner[-1] == "'":
        inner = inner[1:-1].replace("''", "'")
    elif len(inner) >= 2 and inner[0] == '"' and inner[-1] == '"':
        inner = inner[1:-1]
    escaped = inner.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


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
                    mc = guarded_case_value_or_none(m_gv)
                    if mc is not None and mc.type.cases:
                        comp_types[mc.entity] = guarded_case_value(mc.type)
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
) -> CppVarDecl:
    if isinstance(cpp_t, CppArrayType):
        has_custom_lb = any(lb != "1" for lb in cpp_t.lower_bounds)
        return CppVarDecl(
            name=emitted_name,
            type=cpp_t,
            init_expr=init_expr,
            is_static=is_static and not is_param,
            is_constexpr=False,
            is_const=(is_param and not has_custom_lb),
            init_is_scalar_fill=init_is_scalar_fill,
        )
    use_constexpr = (
        is_param
        and not isinstance(cpp_t, (CppStringType, CppNamedType, CppTemplateType))
        and not is_complex_cpp_type(cpp_t)
    )
    use_const = is_param and not use_constexpr
    return CppVarDecl(
        name=emitted_name,
        type=cpp_t,
        init_expr=init_expr,
        is_static=is_static and not is_param,
        is_constexpr=use_constexpr,
        is_const=use_const,
    )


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
            splan = program.storage_plan(sc.value)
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
) -> list[CppStatement]:
    distinct_keys = {
        (_cpp_type_key(cpp_t), init_e.render() if init_e is not None else "", is_fill, is_st)
        for _g, cpp_t, init_e, is_fill, is_st in entries
    }
    if len(distinct_keys) <= 1:
        return [
            _make_cpp_var_decl(
                emitted_name, entries[0][1], entries[0][2], is_param, entries[0][3], entries[0][4]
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
                    emitted_name, matched_type, matched_init, is_param, matched_fill, matched_static
                )
            )
        stmts.append(CppPreprocDirective(text=program.end_directive(origin)))
        return stmts

    group_cover = _matching_conditional_group_cover(program, arena, entry_guards)
    if group_cover is None:
        raise UnsupportedConstructError(
            "R2",
            "guarded declaration types do not map to source conditional groups",
            node_id=decl_node_id,
        )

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
                st_b = guarded_case_value_or_none(bdecl.storage, var_bnode.source_guard)
                from src.hir.semantic_values import StorageID, StorageKind as _SK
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
                    from src.cpp_ir.emitter import emit_type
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
                    for cc in active_consts:
                        inter = arena.and_(ts_guard, cc.guard)
                        if arena.satisfiable(inter) is not Proof.NO:
                            matched_const = True
                            decl_entries.append(
                                (
                                    inter,
                                    cpp_t,
                                    _const_value_to_cpp(cc.value, tc.value, int_width, real_width, program=program),
                                    isinstance(cpp_t, CppArrayType) and not isinstance(cc.value, ConstArrayValue),
                                    False,
                                )
                            )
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
                        from src.type_mapping import fstring_dyn_type_name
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
                            from src.type_mapping import fstring_dyn_type_name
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
                                from src.abi.names import char_length_fn_name as _clfn_pview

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
                                    lo_v = int(guarded_case_value(dim.lower_value))
                                    lo_s = str(lo_v)
                                elif isinstance(dim.lower_expression, BoundExpression):
                                    lo_src = dim.lower_expression.source
                                    lo_s = lower_bound_expr(
                                        program,
                                        lo_src if isinstance(lo_src, NodeID) else lo_src.node_id,
                                        int_width,
                                        real_width,
                                        optional_bindings=state.optional_bindings,
                                    ).render()
                                else:
                                    lo_s = "1"
                                if dim.lower_value.cases and dim.upper_value.cases:
                                    hi_v = int(guarded_case_value(dim.upper_value))
                                    ext_s = str(min(2147483647, max(0, hi_v - int(lo_s) + 1)))
                                else:
                                    if dim.upper_value.cases:
                                        hi_s = str(int(guarded_case_value(dim.upper_value)))
                                    elif isinstance(dim.upper_expression, BoundExpression):
                                        hi_src = dim.upper_expression.source
                                        hi_s = lower_bound_expr(
                                            program,
                                            hi_src if isinstance(hi_src, NodeID) else hi_src.node_id,
                                            int_width,
                                            real_width,
                                            optional_bindings=state.optional_bindings,
                                        ).render()
                                    else:
                                        hi_s = "0"
                                    ext_s = (
                                        f"static_cast<int>(std::max<long long>(0LL, std::min<long long>(2147483647LL, "
                                        f"static_cast<long long>({hi_s}) - static_cast<long long>({lo_s}) + 1LL)))"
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
                            from src.cpp_ir.cpp_types import CppTemplateType, KIND_CLASS_DESC, KIND_POLY
                            if (
                                isinstance(cpp_t.element_type, CppTemplateType)
                                and cpp_t.element_type.kind in (KIND_CLASS_DESC, KIND_POLY)
                            ):
                                use_init = None
                            else:
                                use_init = CppInitializerList(elements=[])
                        elif is_decl_ptr or is_decl_alloc:
                            if is_decl_ptr and decl_role and decl_role.entity_kind is EntityKind.PROCEDURE:
                                p_init_v = guarded_case_value_or_none(bdecl.initializer, ts_guard) if bdecl.initializer.cases else None
                                if isinstance(p_init_v, Initializer) and p_init_v.source_nodes:
                                    use_init = lower_proc_target_expr(
                                        program, p_init_v.source_nodes[0], int_width, real_width,
                                    )
                                else:
                                    use_init = CppLiteral(value="nullptr")
                            elif is_decl_ptr and init_expr is not None:
                                from src.cpp_ir.cpp_types import is_scalar_ptr_like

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
                                    else:
                                        use_init = None
                                else:
                                    use_init = None
                            else:
                                use_init = None
                        elif (
                            (is_st_entry or (state.finit_local_zero and not (decl_role and decl_role.dummy) and not state.is_module_scope))
                            and use_init is None
                            and isinstance(cpp_t, CppArrayType)
                            and isinstance(tc.value, IntrinsicTypeExpr)
                            and tc.value.category in (
                                IntrinsicCategory.INTEGER,
                                IntrinsicCategory.REAL,
                                IntrinsicCategory.COMPLEX,
                                IntrinsicCategory.LOGICAL,
                            )
                        ):
                            use_init = CppLiteral(
                                value="false" if tc.value.category is IntrinsicCategory.LOGICAL else "0"
                            )
                            local_scalar_fill = True
                        elif (
                            state.finit_local_zero
                            and not state.is_module_scope
                            and not (decl_role and decl_role.dummy)
                            and use_init is None
                            and not isinstance(cpp_t, CppArrayType)
                            and isinstance(tc.value, IntrinsicTypeExpr)
                            and tc.value.category in (
                                IntrinsicCategory.INTEGER,
                                IntrinsicCategory.REAL,
                                IntrinsicCategory.COMPLEX,
                                IntrinsicCategory.LOGICAL,
                            )
                        ):
                            use_init = CppLiteral(
                                value="false" if tc.value.category is IntrinsicCategory.LOGICAL else "0"
                            )
                    decl_entries.append(
                        (ts_guard, cpp_t, use_init, isinstance(cpp_t, CppArrayType) and local_scalar_fill, is_st_entry)
                    )

        var_decls = _emit_guarded_var_decls(
            program, arena, decl_node_id, emitted_name, decl_entries, is_param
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
        if (
            arena.satisfiable(already_emitted) is not Proof.NO
            and arena.satisfiable(arena.and_(var_guard, arena.not_(emit_guard))) is not Proof.NO
        ):
            from src.lowering.bound_guards import guarded_statements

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
    arena = GuardArena.from_snapshot(program.guard_domain)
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
        init_z = bool(
            state is not None
            and state.finit_local_zero
            and not state.is_module_scope
            and not is_dummy_or_ext_i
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
                if (
                    init_z
                    and isinstance(c.value, IntrinsicTypeExpr)
                    and c.value.category in (
                        IntrinsicCategory.INTEGER,
                        IntrinsicCategory.REAL,
                        IntrinsicCategory.COMPLEX,
                        IntrinsicCategory.LOGICAL,
                    )
                ):
                    z_expr = CppLiteral(
                        value="false" if c.value.category is IntrinsicCategory.LOGICAL else "0"
                    )
                entries.append((inter, cpp_t, z_expr, isinstance(cpp_t, CppArrayType) and z_expr is not None, is_st_entry))
        if not entries:
            continue
        stmts.extend(
            _emit_guarded_var_decls(
                program, arena, eid.declaration_node, emitted_name, entries, False
            )
        )
    return stmts


def _step_sign_class(step_s: str | None) -> str:
    if step_s is None:
        return "pos"
    s = str(step_s).strip()
    while len(s) >= 2 and s.startswith("(") and s.endswith(")"):
        s = s[1:-1].strip()
    if not s:
        return "runtime"
    compact = re.sub(r"\s+", "", s)
    if re.match(r"^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$", compact):
        return "neg" if compact.startswith("-") else "pos"
    if compact.startswith("-(") and compact.endswith(")"):
        inner = compact[2:-1]
        if re.match(r"^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$", inner):
            return "neg"
    return "runtime"


def _is_compile_time_constant_str(rendered: str | None) -> bool:
    if rendered is None:
        return False
    s = str(rendered).strip()
    while len(s) >= 2 and s.startswith("(") and s.endswith(")"):
        s = s[1:-1].strip()
    compact = re.sub(r"\s+", "", s)
    return bool(re.match(r"^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$", compact))


def _literal_int_value(rendered: str | None) -> int | None:
    if rendered is None:
        return None
    s = str(rendered).strip()
    changed = True
    while changed:
        changed = False
        while len(s) >= 2 and s.startswith("(") and s.endswith(")"):
            s = s[1:-1].strip()
            changed = True
        m_cast = re.match(r"^(?:f2c_i[1248]|static_cast<[^>]+>)\((.+)\)$", s)
        if m_cast:
            s = m_cast.group(1).strip()
            changed = True
    compact = re.sub(r"\s+", "", s)
    compact = re.sub(r"(?:ULL|ull|LL|ll|UL|ul|LU|lu|[ULul])$", "", compact)
    return int(compact) if re.match(r"^[+-]?\d+$", compact) else None


def _do_end_can_reach_model(end_s: str | None, step_s: str | None, int_width: int) -> bool:
    cls = _step_sign_class(step_s)
    if cls == "runtime":
        return False
    if end_s and ("numeric_limits" in end_s or "::max()" in end_s or "::min()" in end_s):
        return True
    mag = _literal_int_value(step_s)
    if mag is None:
        mag = 1
    mag = abs(mag) or 1
    tmax = 2 ** (8 * int_width - 1) - 1
    tmin = -tmax - 1
    value = _literal_int_value(end_s)
    if value is not None:
        return (value > tmax - mag) if cls == "pos" else (value < tmin + mag)
    return False


def _wrap_construct_name_for(stmts: list[CppStatement], cname: str) -> list[CppStatement]:
    if not cname:
        return stmts
    for s in stmts:
        if isinstance(s, CppFor):
            s.body.append(CppLabel(name=f"f2c_continue_{cname}"))
    scope_body = [
        *stmts,
        CppLabel(name=f"f2c_exit_{cname}"),
        CppExprStmt(expr_obj=CppLiteral(value="")),
    ]
    return [CppCompound(stmts=scope_body)]


def _wrap_construct_name_while(stmts: list[CppStatement], cname: str) -> list[CppStatement]:
    if not cname:
        return stmts
    return [
        CppLabel(name=f"f2c_continue_{cname}"),
        *stmts,
        CppLabel(name=f"f2c_exit_{cname}"),
        CppExprStmt(expr_obj=CppLiteral(value="")),
    ]


def _lower_if_block(
    program: BoundProgram,
    arena: GuardArena,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState,
) -> list[CppStatement]:
    cond_fld = source_single_field(syntax, "condition")
    assert isinstance(cond_fld, SourceChild)
    cond = lower_bound_expr(
        program, cond_fld.node_id, int_width, real_width,
        local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
        non_ptr_shadows=state.non_ptr_shadows,
    )
    then_body = _lower_body_fields(
        program, arena, source_field(syntax, "then_body"), int_width, real_width, emitted_entities, state
    )
    else_body = _lower_body_fields(
        program, arena, source_field(syntax, "else_body"), int_width, real_width, emitted_entities, state
    )

    for eif_item in reversed(source_field(syntax, "else_if_blocks")):
        if not isinstance(eif_item, SourceChild):
            continue
        eif_syntax = program.node(eif_item.node_id).syntax.source
        eif_cond_fld = source_single_field(eif_syntax, "condition")
        assert isinstance(eif_cond_fld, SourceChild)
        eif_cond = lower_bound_expr(
            program, eif_cond_fld.node_id, int_width, real_width,
            local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
            non_ptr_shadows=state.non_ptr_shadows,
        )
        eif_body = _lower_body_fields(
            program, arena, source_field(eif_syntax, "then_body"), int_width, real_width, emitted_entities, state
        )
        else_body = [CppIf(cond_obj=eif_cond, then_body=eif_body, else_body=else_body)]

    result: list[CppStatement] = [
        CppIf(cond_obj=cond, then_body=then_body, else_body=else_body)
    ]
    endif_label = source_scalar_int(syntax, "endif_label", 0)
    if endif_label > 0:
        result.append(CppLabel(label=endif_label))
    return result


def _lower_do_loop(
    program: BoundProgram,
    arena: GuardArena,
    bnode_records: object,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState,
) -> list[CppStatement]:
    body = _lower_body_fields(
        program, arena, source_field(syntax, "body"), int_width, real_width, emitted_entities, state
    )
    terminal_label = source_scalar_int(syntax, "label", 0)
    if terminal_label > 0:
        if not body_has_goto_to(body, terminal_label):
            body = [
                s for s in body
                if not (isinstance(s, CppLabel) and s.label == terminal_label)
            ]
        elif not body_defines_label(body, terminal_label):
            body.append(CppLabel(label=terminal_label))

    cname = source_scalar_str(syntax, "construct_name").strip()
    is_while = source_scalar_bool(syntax, "is_do_while", False)
    if is_while:
        wcond_fld = source_single_field(syntax, "while_condition")
        cond_expr = (
            lower_bound_expr(
                program, wcond_fld.node_id, int_width, real_width,
                local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
                non_ptr_shadows=state.non_ptr_shadows,
            )
            if isinstance(wcond_fld, SourceChild)
            else CppLiteral(value="true")
        )
        return _wrap_construct_name_while([CppWhile(cond_obj=cond_expr, body=body)], cname)

    var_name = source_scalar_str(syntax, "var_name").strip()
    if not var_name:
        return _wrap_construct_name_while(
            [CppWhile(cond_obj=CppLiteral(value="true"), body=body)], cname
        )

    ref_id = next(
        (rec for rec in bnode_records if isinstance(rec, ReferenceID)),
        None,
    ) if isinstance(bnode_records, tuple) else None
    assert ref_id is not None
    bref = program.reference(ref_id)
    target_eid = guarded_case_value(bref.targets)
    var_cpp = program.single_name_for(target_eid).emitted_name
    loop_type_expr = guarded_case_value(bref.value_type)
    loop_cpp_type = _type_expr_to_cpp(loop_type_expr, int_width, real_width, program=program)

    start_fld = source_single_field(syntax, "start")
    end_fld = source_single_field(syntax, "end")
    step_fld = source_single_field(syntax, "step")
    start_s = (
        lower_bound_expr(
            program, start_fld.node_id, int_width, real_width,
            local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
            non_ptr_shadows=state.non_ptr_shadows,
        ).render()
        if isinstance(start_fld, SourceChild)
        else "1"
    )
    end_expr = (
        lower_bound_expr(
            program, end_fld.node_id, int_width, real_width,
            local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
            non_ptr_shadows=state.non_ptr_shadows,
        )
        if isinstance(end_fld, SourceChild)
        else CppLiteral(value="1")
    )
    end_s = end_expr.render()
    step_s = (
        lower_bound_expr(
            program, step_fld.node_id, int_width, real_width,
            local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
            non_ptr_shadows=state.non_ptr_shadows,
        ).render()
        if isinstance(step_fld, SourceChild)
        else None
    )

    step_cls = _step_sign_class(step_s)
    is_real_var = (
        isinstance(loop_type_expr, IntrinsicTypeExpr)
        and loop_type_expr.category is IntrinsicCategory.REAL
    )
    loop_var_size = (
        loop_cpp_type.size
        if isinstance(loop_cpp_type, CppFundamentalType) and loop_cpp_type.size
        else int_width
    )
    eff_int_w = max(int_width, loop_var_size)
    if (
        step_cls == "runtime"
        or is_real_var
        or _do_end_can_reach_model(end_s, step_s, loop_var_size)
    ):
        state.do_trip_counter += 1
        uniq = state.do_trip_counter
        step_n = f"_do_step_{uniq}"
        trip_n = f"_do_trip_{uniq}"
        it_n = f"_do_it_{uniq}"
        step_val_s = step_s if step_s is not None else "1"
        if is_real_var:
            int_t = default_int_type_name(eff_int_w)
            count_t = CppFundamentalType(name=int_t, size=eff_int_w)
            trip_src = f"static_cast<{int_t}>((({end_s}) - ({start_s}) + {step_n}) / {step_n})"
            pre: list[CppStatement] = [
                CppVarDecl(name=it_n, type=count_t),
                CppVarDecl(name=step_n, type=loop_cpp_type),
                CppExprStmt(
                    expr_obj=CppBinaryOp(
                        left=CppVariableRef(name=step_n),
                        op=" = ",
                        right=CppLiteral(value=f"({step_val_s})"),
                    )
                ),
                CppVarDecl(name=trip_n, type=count_t),
                CppExprStmt(
                    expr_obj=CppBinaryOp(
                        left=CppVariableRef(name=trip_n),
                        op=" = ",
                        right=CppLiteral(value=trip_src),
                    )
                ),
                CppIf(
                    cond_obj=CppBinaryOp(
                        left=CppVariableRef(name=trip_n),
                        op=" < ",
                        right=CppLiteral(value="0"),
                    ),
                    then_body=[
                        CppExprStmt(
                            expr_obj=CppBinaryOp(
                                left=CppVariableRef(name=trip_n),
                                op=" = ",
                                right=CppLiteral(value="0"),
                            )
                        )
                    ],
                ),
            ]
            incr_s = f"++{it_n}, {var_cpp} += {step_n}"
        else:
            from src.cpp_ir.emitter import emit_type
            count_t = CppFundamentalType(name="std::uint64_t", size=8)
            var_c_t = emit_type(loop_cpp_type) if isinstance(loop_cpp_type, CppFundamentalType) else default_int_type_name(eff_int_w)
            trip_src = (
                f"({step_n} > 0 ? (static_cast<{var_c_t}>({end_s}) >= static_cast<{var_c_t}>({start_s}) ? "
                f"(static_cast<std::uint64_t>(static_cast<{var_c_t}>({end_s})) - static_cast<std::uint64_t>(static_cast<{var_c_t}>({start_s}))) / static_cast<std::uint64_t>({step_n}) + 1ULL : 0ULL) : "
                f"({step_n} < 0 ? (static_cast<{var_c_t}>({start_s}) >= static_cast<{var_c_t}>({end_s}) ? "
                f"(static_cast<std::uint64_t>(static_cast<{var_c_t}>({start_s})) - static_cast<std::uint64_t>(static_cast<{var_c_t}>({end_s}))) / (0ULL - static_cast<std::uint64_t>({step_n})) + 1ULL : 0ULL) : 0ULL))"
            )
            pre = [
                CppVarDecl(name=it_n, type=count_t),
                CppVarDecl(name=step_n, type=loop_cpp_type),
                CppExprStmt(
                    expr_obj=CppBinaryOp(
                        left=CppVariableRef(name=step_n),
                        op=" = ",
                        right=CppLiteral(value=f"({step_val_s})"),
                    )
                ),
                CppVarDecl(name=trip_n, type=count_t),
                CppExprStmt(
                    expr_obj=CppBinaryOp(
                        left=CppVariableRef(name=trip_n),
                        op=" = ",
                        right=CppLiteral(value=trip_src),
                    )
                ),
            ]
            incr_s = f"++{it_n}, {var_cpp} = static_cast<{var_c_t}>(static_cast<std::uint64_t>({var_cpp}) + static_cast<std::uint64_t>({step_n}))"
        loop = CppFor(
            init=f"{var_cpp} = {start_s}, {it_n} = 0",
            cond_obj=CppBinaryOp(
                left=CppVariableRef(name=it_n),
                op=" < ",
                right=CppVariableRef(name=trip_n),
            ),
            incr=incr_s,
            body=body,
        )
        return _wrap_construct_name_for([*pre, loop], cname)

    comp_op = " >= " if step_cls == "neg" else " <= "
    incr = f"{var_cpp} += {step_s}" if step_s is not None else f"++{var_cpp}"
    pre_fast: list[CppStatement] = []
    bound_ref: CppExpression = end_expr
    if not _is_compile_time_constant_str(end_s):
        state.do_trip_counter += 1
        end_n = f"_do_end_{state.do_trip_counter}"
        pre_fast = [
            CppVarDecl(
                name=end_n,
                type=CppFundamentalType(name=default_int_type_name(int_width), size=int_width),
            ),
            CppExprStmt(
                expr_obj=CppBinaryOp(
                    left=CppVariableRef(name=end_n),
                    op=" = ",
                    right=end_expr,
                )
            ),
        ]
        bound_ref = CppVariableRef(name=end_n)

    fast_loop = CppFor(
        init=f"{var_cpp} = {start_s}",
        cond_obj=CppBinaryOp(left=CppVariableRef(name=var_cpp), op=comp_op, right=bound_ref),
        incr=incr,
        body=body,
    )
    return _wrap_construct_name_for([*pre_fast, fast_loop], cname)


def _node_is_character_expr(program: BoundProgram, node_id: NodeID) -> bool:
    texpr = expr_type_in_domain(program, node_id)
    if isinstance(texpr, IntrinsicTypeExpr) and texpr.category is IntrinsicCategory.CHARACTER:
        return True
    bnode = program.node(node_id)
    if isinstance(bnode.records, tuple):
        ref_id = next((rec for rec in bnode.records if isinstance(rec, ReferenceID)), None)
        if ref_id is not None:
            bref = program.reference(ref_id)
            if any(
                isinstance(c.value, IntrinsicTypeExpr)
                and c.value.category is IntrinsicCategory.CHARACTER
                for c in bref.value_type.cases
            ):
                return True
    syntax = bnode.syntax.source
    st = syntax.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""

    if tag == "Literal":
        return source_scalar_str(syntax, "lit_type").strip().upper() in ("CHARACTER", "STRING")
    return False


def _unpack_selector_bounds(mapping: SourceMappingValue) -> tuple[NodeID | None, NodeID | None]:
    low_id: NodeID | None = None
    high_id: NodeID | None = None
    for entry in mapping.entries:
        if entry.key == "low" and isinstance(entry.value, SourceChild):
            low_id = entry.value.node_id
        elif entry.key == "high" and isinstance(entry.value, SourceChild):
            high_id = entry.value.node_id
    return low_id, high_id


def _unpack_case_pairs(
    items: tuple[object, ...],
) -> list[tuple[list[tuple[NodeID | None, NodeID | None]], tuple[object, ...]]]:
    pairs: list[tuple[list[tuple[NodeID | None, NodeID | None]], tuple[object, ...]]] = []
    for item in items:
        if not isinstance(item, SourceSequenceValue) or len(item.items) < 2:
            continue
        sel_seq, body_seq = item.items[0], item.items[1]
        sel_nodes = sel_seq.items if isinstance(sel_seq, SourceSequenceValue) else (sel_seq,)
        sels = [
            _unpack_selector_bounds(m)
            for m in sel_nodes
            if isinstance(m, SourceMappingValue)
        ]
        body_items = body_seq.items if isinstance(body_seq, SourceSequenceValue) else (body_seq,)
        pairs.append((sels, body_items))
    return pairs


def _lower_select_case(
    program: BoundProgram,
    arena: GuardArena,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState,
) -> list[CppStatement]:
    expr_fld = source_single_field(syntax, "expression")
    assert isinstance(expr_fld, SourceChild)
    expr_obj = lower_bound_expr(
        program,
        expr_fld.node_id,
        int_width,
        real_width,
        local_vars=state.local_vars or None,
        optional_bindings=state.optional_bindings,
        non_ptr_shadows=state.non_ptr_shadows,
    )
    case_pairs = _unpack_case_pairs(source_field(syntax, "cases"))
    default_items = source_field(syntax, "default_body")

    has_open = any(
        low_id is None or high_id is None
        for sels, _ in case_pairs
        for low_id, high_id in sels
    )
    is_char = _node_is_character_expr(program, expr_fld.node_id) or any(
        (low_id is not None and _node_is_character_expr(program, low_id))
        or (high_id is not None and _node_is_character_expr(program, high_id))
        for sels, _ in case_pairs
        for low_id, high_id in sels
    )

    result: list[CppStatement]
    if has_open or is_char:
        state.select_counter += 1
        temp_name = f"_f2c_sw_val_{state.select_counter}"
        temp_type = (
            CppFundamentalType(name="auto", size=0)
            if is_char
            else CppFundamentalType(name=default_int_type_name(int_width), size=int_width)
        )
        temp_decl = CppVarDecl(name=temp_name, type=temp_type, init_expr=expr_obj)
        expr_ref = CppVariableRef(name=temp_name)
        inner_else: list[CppStatement] = (
            _lower_body_fields(
                program, arena, default_items, int_width, real_width, emitted_entities, state
            )
            if default_items
            else []
        )
        for sels, body_items in reversed(case_pairs):
            body_stmts = _lower_body_fields(
                program, arena, body_items, int_width, real_width, emitted_entities, state
            )
            clauses: list[CppExpression] = []
            for low_id, high_id in sels:
                lo = (
                    lower_bound_expr(
                        program,
                        low_id,
                        int_width,
                        real_width,
                        local_vars=state.local_vars or None,
                        optional_bindings=state.optional_bindings,
                    )
                    if low_id is not None
                    else None
                )
                hi = (
                    lower_bound_expr(
                        program,
                        high_id,
                        int_width,
                        real_width,
                        local_vars=state.local_vars or None,
                        optional_bindings=state.optional_bindings,
                    )
                    if high_id is not None
                    else None
                )
                if lo is not None and hi is not None:
                    if low_id == high_id or lo.render() == hi.render():
                        clauses.append(CppBinaryOp(left=expr_ref, op=" == ", right=lo))
                    else:
                        clauses.append(
                            CppBinaryOp(
                                left=CppBinaryOp(left=expr_ref, op=" >= ", right=lo),
                                op=" && ",
                                right=CppBinaryOp(left=expr_ref, op=" <= ", right=hi),
                            )
                        )
                elif lo is None and hi is not None:
                    clauses.append(CppBinaryOp(left=expr_ref, op=" <= ", right=hi))
                elif lo is not None and hi is None:
                    clauses.append(CppBinaryOp(left=expr_ref, op=" >= ", right=lo))
            if not clauses:
                continue
            cond = clauses[0]
            for cl in clauses[1:]:
                cond = CppBinaryOp(left=cond, op=" || ", right=cl)
            inner_else = [CppIf(cond_obj=cond, then_body=body_stmts, else_body=inner_else)]
        result = [temp_decl, *inner_else]
    else:
        cpp_cases: list[CppCase] = []
        for sels, body_items in case_pairs:
            body_stmts = _lower_body_fields(
                program, arena, body_items, int_width, real_width, emitted_entities, state
            )
            body_stmts.append(CppBreak())
            labels: list[str] = []
            for low_id, high_id in sels:
                assert low_id is not None and high_id is not None
                lo_txt = lower_bound_expr(
                    program,
                    low_id,
                    int_width,
                    real_width,
                    local_vars=state.local_vars or None,
                    optional_bindings=state.optional_bindings,
                ).render()
                hi_txt = lower_bound_expr(
                    program,
                    high_id,
                    int_width,
                    real_width,
                    local_vars=state.local_vars or None,
                    optional_bindings=state.optional_bindings,
                ).render()
                labels.append(lo_txt if hi_txt == lo_txt else f"{lo_txt} ... {hi_txt}")
            if labels:
                cpp_cases.append(CppCase(value=labels[0], body=body_stmts, extra_labels=labels[1:]))
        if default_items:
            def_stmts = _lower_body_fields(
                program, arena, default_items, int_width, real_width, emitted_entities, state
            )
            cpp_cases.append(CppCase(value="", body=def_stmts, is_default=True))
        result = [CppSwitch(cases=cpp_cases, expr_obj=expr_obj)]

    end_label = source_scalar_int(syntax, "end_label", 0)
    if end_label > 0:
        result.append(CppLabel(label=end_label))
    return result


def _collect_expr_ident_names(program: BoundProgram, nid: NodeID, out: set[str]) -> None:
    """Collect lowercased variable/array names referenced inside *nid*."""
    syn = program.node(nid).syntax.source
    sp = syn.node_id.structural_path
    tag = str(sp[1]) if len(sp) > 1 else ""
    if tag == "ArrayRef":
        arr_parts = source_array_subscripts(syn)
        if arr_parts is not None and arr_parts[0].strip():
            out.add(arr_parts[0].strip().lower())
    elif tag == "SubstringRef":
        from src.hir.semantic_builder import source_substring_parts
        sub_parts = source_substring_parts(syn)
        if sub_parts is not None and sub_parts[0].strip():
            out.add(sub_parts[0].strip().lower())
    elif tag == "Identifier":
        nm = (source_scalar_str(syn, "name") or source_scalar_str(syn, "base_name")).strip().lower()
        if nm:
            out.add(nm)
    elif tag == "FunctionCall":
        nm = source_scalar_str(syn, "name").strip().lower()
        if nm:
            out.add(nm)

    def _visit(val: object) -> None:
        if isinstance(val, SourceChild):
            _collect_expr_ident_names(program, val.node_id, out)
        elif isinstance(val, SourceChoice):
            for alt in val.alternatives:
                for sub in alt.items:
                    _visit(sub)
        elif isinstance(val, SourceFieldValueChoice):
            for val_alt in val.alternatives:
                _visit(val_alt.value)
        elif isinstance(val, SourceSequenceValue):
            for seq_sub in val.items:
                _visit(seq_sub)
        elif isinstance(val, SourceMappingValue):
            for entry in val.entries:
                _visit(entry.value)

    for fld in syn.fields:
        for it in fld.items:
            _visit(it)


def _lower_where_elem(
    program: BoundProgram,
    nid: NodeID,
    loop_var: str,
    prelude_stmts: list[CppStatement],
    state: BoundLoweringState,
    int_width: int,
    real_width: int,
    *,
    force_hoist_names: frozenset[str] = frozenset(),
) -> tuple[CppExpression, CppExpression | None]:
    """Lower an expression inside WHERE to an element-wise expression and optional size owner."""
    rank = expr_rank_in_domain(program, nid)
    lvars = state.local_vars or None
    if rank == 0:
        expr = lower_bound_expr(
            program,
            nid,
            int_width,
            real_width,
            local_vars=lvars,
            optional_bindings=state.optional_bindings,
            non_ptr_shadows=state.non_ptr_shadows,
        )
        return expr, None

    syn = program.node(nid).syntax.source
    sp = syn.node_id.structural_path
    tag = str(sp[1]) if len(sp) > 1 else ""

    if tag == "UnaryOp":
        from src.lowering.bound_expr import _UNARY_OP_MAP
        op = source_scalar_str(syn, "op").strip().upper()
        op_child = source_single_field(syn, "operand")
        assert isinstance(op_child, SourceChild)
        inner_e, owner = _lower_where_elem(
            program, op_child.node_id, loop_var, prelude_stmts, state, int_width, real_width,
            force_hoist_names=force_hoist_names,
        )
        return CppUnaryOp(op=_UNARY_OP_MAP[op], operand=inner_e), owner

    if tag == "BinaryOp":
        from src.lowering.bound_expr import _BINARY_OP_MAP
        op = source_scalar_str(syn, "op").strip().upper()
        lc = source_single_field(syn, "left")
        rc = source_single_field(syn, "right")
        assert isinstance(lc, SourceChild) and isinstance(rc, SourceChild)
        le, lo = _lower_where_elem(
            program, lc.node_id, loop_var, prelude_stmts, state, int_width, real_width,
            force_hoist_names=force_hoist_names,
        )
        re_e, ro = _lower_where_elem(
            program, rc.node_id, loop_var, prelude_stmts, state, int_width, real_width,
            force_hoist_names=force_hoist_names,
        )
        owner = lo or ro
        if op == "**":
            return CppFunctionCall(name=runtime_name("POW"), args=[le, re_e], is_intrinsic=True), owner
        return CppBinaryOp(left=le, op=_BINARY_OP_MAP[op], right=re_e), owner

    arr_e = lower_bound_expr(
        program,
        nid,
        int_width,
        real_width,
        local_vars=lvars,
        optional_bindings=state.optional_bindings,
        non_ptr_shadows=state.non_ptr_shadows,
    )
    flat_idx = CppBinaryOp(left=CppVariableRef(name=loop_var), op=" - ", right=CppLiteral(value="1", lit_type="INTEGER"))
    ident_name = (source_scalar_str(syn, "name") or source_scalar_str(syn, "base_name")).strip().lower()
    if tag == "Identifier" and ident_name not in force_hoist_names:
        return CppMethodCall(target=arr_e, method="flat_elem", args=[flat_idx]), arr_e

    state.where_tmp_counter += 1
    tmp_name = f"_f2c_wtmp_{state.where_tmp_counter}"
    nt = expr_type_in_domain(program, nid)
    if nt is not None:
        from src.cpp_ir.emitter import emit_type
        from src.type_mapping import arr_type_name
        elem_cpp = emit_type(type_expr_to_cpp(nt, int_width, real_width, program=program))
        tmp_type: CppType = CppNamedType(name=arr_type_name(elem_cpp, rank))
    else:
        tmp_type = CppFundamentalType("auto", 0)
    prelude_stmts.append(
        CppVarDecl(
            name=tmp_name,
            type=tmp_type,
            init_expr=arr_e,
        )
    )
    tmp_ref = CppVariableRef(name=tmp_name)
    return CppMethodCall(target=tmp_ref, method="flat_elem", args=[flat_idx]), tmp_ref


def _lower_where_branch_stmts(
    program: BoundProgram,
    arena: GuardArena,
    items: Sequence[object],
    loop_var: str,
    prelude_stmts: list[CppStatement],
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState,
) -> list[CppStatement]:
    """Lower statements inside a WHERE or ELSEWHERE branch."""
    out: list[CppStatement] = []
    flat_idx = CppBinaryOp(left=CppVariableRef(name=loop_var), op=" - ", right=CppLiteral(value="1", lit_type="INTEGER"))

    def _visit(val: object) -> None:
        if isinstance(val, SourceSequenceValue):
            for s in val.items:
                _visit(s)
            return
        if not isinstance(val, SourceChild):
            return
        bnode = program.node(val.node_id)
        syn = bnode.syntax.source
        sp = syn.node_id.structural_path
        tag = str(sp[1]) if len(sp) > 1 else ""
        if tag == "WhereConstruct":
            out.extend(
                _lower_where_construct(
                    program, arena, syn, int_width, real_width, emitted_entities, state, nested=True
                )
            )
            return
        if tag == "Assignment":
            tgt = source_single_field(syn, "target")
            rhs_f = source_single_field(syn, "value")
            assert isinstance(tgt, SourceChild) and isinstance(rhs_f, SourceChild)
            lhs_syn = program.node(tgt.node_id).syntax.source
            lhs_sp = lhs_syn.node_id.structural_path
            lhs_tag = str(lhs_sp[1]) if len(lhs_sp) > 1 else ""
            lhs_names: set[str] = set()
            _collect_expr_ident_names(program, tgt.node_id, lhs_names)
            rhs_names: set[str] = set()
            _collect_expr_ident_names(program, rhs_f.node_id, rhs_names)
            hoist_names = frozenset(lhs_names & rhs_names)
            rhs_elem, _ = _lower_where_elem(
                program, rhs_f.node_id, loop_var, prelude_stmts, state, int_width, real_width,
                force_hoist_names=hoist_names,
            )
            lhs_arr = lower_bound_expr(
                program,
                tgt.node_id,
                int_width,
                real_width,
                local_vars=state.local_vars or None,
                is_lhs=True,
                optional_bindings=state.optional_bindings,
                non_ptr_shadows=state.non_ptr_shadows,
            )
            if lhs_tag == "Identifier":
                lhs_elem: CppExpression = CppMethodCall(target=lhs_arr, method="flat_elem", args=[flat_idx])
            else:
                state.where_tmp_counter += 1
                lhs_tmp = f"_f2c_wlhs_{state.where_tmp_counter}"
                prelude_stmts.append(
                    CppVarDecl(
                        name=lhs_tmp,
                        type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0), is_rvalue=True),
                        init_expr=lhs_arr,
                    )
                )
                lhs_elem = CppMethodCall(target=CppVariableRef(name=lhs_tmp), method="flat_elem", args=[flat_idx])
            out.append(CppExprStmt(expr_obj=CppBinaryOp(left=lhs_elem, op=" = ", right=rhs_elem)))
            return
        lower_bound_body_item(program, arena, val, int_width, real_width, emitted_entities, out, state=state)

    for it in items:
        _visit(it)
    return out


def _lower_where_construct(
    program: BoundProgram,
    arena: GuardArena,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState,
    *,
    nested: bool = False,
) -> list[CppStatement]:
    """Lower a WHERE / ELSEWHERE construct to CppWhereStmt."""
    loop_var = "_f2c_wi"
    prelude: list[CppStatement] = []
    mask_f = source_single_field(syntax, "mask_expr")
    assert isinstance(mask_f, SourceChild)
    mask_elem, size_owner = _lower_where_elem(
        program, mask_f.node_id, loop_var, prelude, state, int_width, real_width
    )
    body_stmts = _lower_where_branch_stmts(
        program, arena, source_field(syntax, "body"), loop_var, prelude, int_width, real_width, emitted_entities, state
    )
    elsewhere_list: list[CppElsewhere] = []
    for ew_item in source_field(syntax, "elsewhere_body"):
        if isinstance(ew_item, SourceSequenceValue) and len(ew_item.items) >= 2:
            cond_v, ew_body_v = ew_item.items[0], ew_item.items[1]
            ew_mask_s: str | None = None
            if isinstance(cond_v, SourceChild):
                ew_mask_e, ew_owner = _lower_where_elem(
                    program, cond_v.node_id, loop_var, prelude, state, int_width, real_width
                )
                ew_mask_s = ew_mask_e.render()
                if size_owner is None:
                    size_owner = ew_owner
            ew_stmts = _lower_where_branch_stmts(
                program, arena, (ew_body_v,), loop_var, prelude, int_width, real_width, emitted_entities, state
            )
            elsewhere_list.append(CppElsewhere(mask=ew_mask_s, body=ew_stmts))

    loop_bound = ""
    if not nested and size_owner is not None:
        loop_bound = CppFunctionCall(
            name="static_cast<int>",
            args=[CppMethodCall(target=size_owner, method="size")],
            is_intrinsic=True,
        ).render()

    return [
        CppWhereStmt(
            loop_bound=loop_bound,
            mask_var=mask_elem.render(),
            loop_var=loop_var,
            prelude=prelude,
            int_width=int_width,
            body=body_stmts,
            elsewhere=elsewhere_list,
        )
    ]


def _lower_forall_construct(
    program: BoundProgram,
    arena: GuardArena,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState,
) -> list[CppStatement]:
    """Lower a FORALL construct/statement to CppForallStmt with self-aliasing snapshot."""
    from dataclasses import replace as _dc_replace_fa

    indices: list[CppForallIndex] = []
    fa_lvars = dict(state.local_vars)
    for idx_item in source_field(syntax, "indices"):
        if not isinstance(idx_item, SourceSequenceValue):
            continue
        parts = idx_item.items
        if not parts or not isinstance(parts[0], SourceScalarValue) or not isinstance(parts[0].value, str):
            continue
        vname = parts[0].value.strip().lower()
        start_s = (
            lower_bound_expr(program, parts[1].node_id, int_width, real_width, local_vars=state.local_vars or None, optional_bindings=state.optional_bindings).render()
            if len(parts) > 1 and isinstance(parts[1], SourceChild)
            else "1"
        )
        end_s = (
            lower_bound_expr(program, parts[2].node_id, int_width, real_width, local_vars=state.local_vars or None, optional_bindings=state.optional_bindings).render()
            if len(parts) > 2 and isinstance(parts[2], SourceChild)
            else "1"
        )
        step_s = (
            lower_bound_expr(program, parts[3].node_id, int_width, real_width, local_vars=state.local_vars or None, optional_bindings=state.optional_bindings).render()
            if len(parts) > 3 and isinstance(parts[3], SourceChild)
            else "1"
        )
        indices.append(CppForallIndex(var=vname, start=start_s, end=end_s, step=step_s))
        fa_lvars[vname] = vname

    fa_state = _dc_replace_fa(state, local_vars=fa_lvars)
    mask_s: str | None = None
    mask_f = source_single_field(syntax, "mask")
    if isinstance(mask_f, SourceChild):
        mask_s = lower_bound_expr(
            program, mask_f.node_id, int_width, real_width, local_vars=fa_lvars or None, optional_bindings=state.optional_bindings
        ).render()

    prelude_snaps: list[CppStatement] = []
    snap_map: dict[str, str] = {}
    body_stmts: list[CppStatement] = []
    for item in source_field(syntax, "body"):
        if isinstance(item, SourceChild):
            sn = program.node(item.node_id).syntax.source
            sp = sn.node_id.structural_path
            stag = str(sp[1]) if len(sp) > 1 else ""
            if stag == "Assignment":
                tgt_f = source_single_field(sn, "target")
                val_f = source_single_field(sn, "value")
                if isinstance(tgt_f, SourceChild) and isinstance(val_f, SourceChild):
                    lhs_names: set[str] = set()
                    rhs_names: set[str] = set()
                    _collect_expr_ident_names(program, tgt_f.node_id, lhs_names)
                    _collect_expr_ident_names(program, val_f.node_id, rhs_names)
                    alias_names = sorted(n for n in (lhs_names & rhs_names) if n not in snap_map and n not in fa_lvars)
                    for aname in alias_names:
                        state.forall_tmp_counter += 1
                        sname = f"_f2c_fa_{aname}_{state.forall_tmp_counter}"
                        snap_map[aname] = sname
                        prelude_snaps.append(
                            CppVarDecl(
                                name=sname,
                                type=CppFundamentalType("auto", 0),
                                init_expr=CppVariableRef(name=aname),
                            )
                        )
                    if snap_map:
                        rhs_lvars = {**fa_lvars, **snap_map}
                        lhs_e = lower_bound_expr(
                            program, tgt_f.node_id, int_width, real_width,
                            local_vars=fa_lvars or None, is_lhs=True,
                            optional_bindings=state.optional_bindings,
                        )
                        rhs_e = lower_bound_expr(
                            program, val_f.node_id, int_width, real_width,
                            local_vars=rhs_lvars or None,
                            optional_bindings=state.optional_bindings,
                        )
                        body_stmts.append(CppExprStmt(expr_obj=CppBinaryOp(left=lhs_e, op=" = ", right=rhs_e)))
                        continue
        lower_bound_body_item(program, arena, item, int_width, real_width, emitted_entities, body_stmts, state=fa_state)

    fa_stmt = CppForallStmt(indices=indices, mask_var=mask_s, body=body_stmts, int_width=int_width)
    if prelude_snaps:
        return [CppCompound(stmts=[*prelude_snaps, fa_stmt])]
    return [fa_stmt]


def _is_associate_lvalue_target(program: BoundProgram, anode: SourceNode, tgt_id: NodeID) -> bool:
    """Return True if an ASSOCIATE selector denotes a modifiable variable/element."""
    if source_scalar_bool(anode, "selector_parenthesized", False):
        return False
    tsyn = program.node(tgt_id).syntax.source
    tsp = tsyn.node_id.structural_path
    ttag = str(tsp[1]) if len(tsp) > 1 else ""
    if ttag == "Identifier":
        return True
    if ttag == "MemberAccess":
        return True
    if ttag == "ArrayRef":
        arr_parts = source_array_subscripts(tsyn)
        if arr_parts is not None and any(sub.is_range or sub.is_vector for sub in arr_parts[1]):
            return False
        return True
    if ttag == "FunctionCall":
        bnode = program.node(tgt_id)
        if isinstance(bnode.records, tuple) and any(isinstance(r, ReferenceID) for r in bnode.records):
            return expr_rank_in_domain(program, tgt_id) == 0
        return False
    return False


def _lower_associate_construct(
    program: BoundProgram,
    arena: GuardArena,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState,
) -> list[CppStatement]:
    """Lower an ASSOCIATE ... END ASSOCIATE construct to a CppCompound scope."""
    from dataclasses import replace as _dc_replace_as

    decls: list[CppStatement] = []
    assoc_lvars = dict(state.local_vars)
    for assoc_item in source_field(syntax, "associations"):
        if not isinstance(assoc_item, SourceChild):
            continue
        anode = program.node(assoc_item.node_id).syntax.source
        aname = source_scalar_str(anode, "name").strip().lower()
        tgt_f = source_single_field(anode, "target")
        if not aname or not isinstance(tgt_f, SourceChild):
            continue
        tgt_expr = lower_bound_expr(
            program,
            tgt_f.node_id,
            int_width,
            real_width,
            local_vars=state.local_vars or None,
            optional_bindings=state.optional_bindings,
            non_ptr_shadows=state.non_ptr_shadows,
        )
        is_lv = _is_associate_lvalue_target(program, anode, tgt_f.node_id)
        decl_type: CppType = (
            CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
            if is_lv
            else CppFundamentalType("auto", 0)
        )
        decls.append(
            CppVarDecl(
                name=aname,
                type=decl_type,
                is_shadow=True,
                init_expr=tgt_expr,
            )
        )
        assoc_lvars[aname] = aname

    assoc_state = _dc_replace_as(state, local_vars=assoc_lvars)
    body_stmts = _lower_body_fields(
        program, arena, source_field(syntax, "body"), int_width, real_width, emitted_entities, assoc_state
    )
    out: list[CppStatement] = [CppCompound(stmts=decls + body_stmts)]
    end_label = source_scalar_int(syntax, "end_label", 0)
    if end_label > 0:
        out.append(CppLabel(label=end_label))
    return out


def _resolve_stat_ref(
    program: BoundProgram,
    node_id: NodeID,
    stat_name: str,
) -> CppVariableRef | None:
    if not stat_name:
        return None
    bnode = program.node(node_id)
    if isinstance(bnode.records, tuple):
        for rec in bnode.records:
            if isinstance(rec, ReferenceID) and rec.field_path == ("stat_var",):
                eid = guarded_case_value(program.reference(rec).targets, bnode.source_guard)
                np = program.single_name_for(eid)
                return CppVariableRef(name=np.emitted_name, module_name=np.module_name)
    return CppVariableRef(name=stat_name.lower())


def _resolve_alloc_item_target(
    program: BoundProgram,
    node_id: NodeID,
    idx: int,
    entries: Mapping[str, object],
    int_width: int,
    real_width: int,
    state: BoundLoweringState,
) -> tuple[CppExpression | None, CppType | None, Role | None, TypeExpr | None]:
    tgt_v = entries.get("target")
    if isinstance(tgt_v, SourceChild):
        tgt_expr = lower_bound_expr(
            program, tgt_v.node_id, int_width, real_width,
            local_vars=state.local_vars or None, is_lhs=True, optional_bindings=state.optional_bindings,
        )
        t_node = program.node(tgt_v.node_id)
        t_syn = t_node.syntax.source
        t_st = t_syn.node_id.structural_path
        t_tag = str(t_st[1]) if len(t_st) > 1 else ""
        if t_tag in ("MemberAccess", "MemberArrayRef"):
            base_f = source_single_field(t_syn, "target")
            mem_name = source_scalar_str(t_syn, "member").strip().lower()
            if isinstance(base_f, SourceChild):
                base_t = expr_type_in_domain(program, base_f.node_id)
                if isinstance(base_t, DerivedTypeExpr):
                    ly = program.type_layout(base_t.type_id)
                    for mgv in ly.members:
                        if not mgv.cases:
                            continue
                        comp = guarded_case_value(mgv, t_node.source_guard)
                        cname = source_scalar_str(
                            program.node(comp.entity.declaration_node).syntax.source, "name"
                        ).strip().lower()
                        if cname == mem_name:
                            cdecls = program.entity(comp.entity).declarations
                            if cdecls:
                                c_t = guarded_case_value(cdecls[0].type, t_node.source_guard)
                                c_s = guarded_case_value(cdecls[0].shape, t_node.source_guard)
                                c_r = guarded_case_value(cdecls[0].role, t_node.source_guard)
                                return tgt_expr, decl_cpp_type(c_t, c_s, c_r, int_width, real_width, program=program), c_r, c_t
        if isinstance(t_node.records, tuple):
            ref_id = next((r for r in t_node.records if isinstance(r, ReferenceID)), None)
            if ref_id is not None:
                eid = guarded_case_value(program.reference(ref_id).targets, t_node.source_guard)
                decls = program.entity(eid).declarations
                if decls:
                    e_t = guarded_case_value(decls[0].type, t_node.source_guard)
                    e_s = guarded_case_value(decls[0].shape, t_node.source_guard)
                    e_r = guarded_case_value(decls[0].role, t_node.source_guard)
                    return tgt_expr, decl_cpp_type(e_t, e_s, e_r, int_width, real_width, program=program), e_r, e_t
        return tgt_expr, None, None, None

    bnode = program.node(node_id)
    if isinstance(bnode.records, tuple):
        for rec in bnode.records:
            if isinstance(rec, ReferenceID) and rec.field_path == ("allocations", str(idx), "name"):
                eid = guarded_case_value(program.reference(rec).targets, bnode.source_guard)
                np = program.single_name_for(eid)
                decls = program.entity(eid).declarations
                e_t = guarded_case_value(decls[0].type, bnode.source_guard)
                e_s = guarded_case_value(decls[0].shape, bnode.source_guard)
                e_r = guarded_case_value(decls[0].role, bnode.source_guard)
                return (
                    CppVariableRef(name=np.emitted_name, module_name=np.module_name),
                    decl_cpp_type(e_t, e_s, e_r, int_width, real_width, program=program),
                    e_r,
                    e_t,
                )
    return None, None, None, None


def _emit_alloc_errmsg(
    program: BoundProgram,
    syntax: SourceNode,
    stat_ref: CppExpression | None,
    int_width: int,
    real_width: int,
    state: BoundLoweringState,
    stmts: list[CppStatement],
) -> None:
    err_f = source_single_field(syntax, "errmsg")
    if not isinstance(err_f, SourceChild) or stat_ref is None:
        return
    from src.abi.names import alloc_stat_msg_fn_name
    msg_tgt = lower_bound_expr(
        program, err_f.node_id, int_width, real_width,
        local_vars=state.local_vars or None, is_lhs=True, optional_bindings=state.optional_bindings,
    )
    stmts.append(
        CppIf(
            cond_obj=CppBinaryOp(left=stat_ref, op=" != ", right=CppLiteral(value="0")),
            then_body=[
                CppExprStmt(
                    expr_obj=CppBinaryOp(
                        left=msg_tgt,
                        op=" = ",
                        right=CppFunctionCall(name=alloc_stat_msg_fn_name(), args=[stat_ref]),
                    )
                )
            ],
        )
    )


def _lower_allocate(
    program: BoundProgram,
    node_id: NodeID,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    state: BoundLoweringState,
) -> list[CppStatement]:
    from src.abi.names import alloc_stat_scope_fn_name, resize_like_fn_name
    from src.cpp_ir.cpp_types import is_scalar_ptr_like

    stmts: list[CppStatement] = []
    stat_ref = _resolve_stat_ref(program, node_id, source_scalar_str(syntax, "stat_var").strip())
    stat_assigned = False

    def _guarded(stmt: CppStatement) -> CppStatement:
        if stat_ref is None:
            return stmt
        return CppIf(
            cond_obj=CppBinaryOp(left=stat_ref, op=" == ", right=CppLiteral(value="0")),
            then_body=[stmt],
        )

    def _emit_resize(expr: CppExpression) -> None:
        nonlocal stat_assigned
        if stat_ref is None:
            stmts.append(CppExprStmt(expr_obj=expr))
            return
        scoped = CppBinaryOp(
            left=CppFunctionCall(name=alloc_stat_scope_fn_name(), args=[CppLiteral(value="true")]),
            op=", ",
            right=expr,
        )
        assign = CppExprStmt(expr_obj=CppBinaryOp(left=stat_ref, op=" = ", right=scoped))
        if not stat_assigned:
            stat_assigned = True
            stmts.append(assign)
        else:
            stmts.append(_guarded(assign))

    src_f = source_single_field(syntax, "source")
    mold_f = source_single_field(syntax, "mold")
    opt_node = src_f.node_id if isinstance(src_f, SourceChild) else (mold_f.node_id if isinstance(mold_f, SourceChild) else None)
    opt_cpp = (
        lower_bound_expr(program, opt_node, int_width, real_width, local_vars=state.local_vars or None, optional_bindings=state.optional_bindings)
        if opt_node is not None
        else None
    )
    opt_is_array = opt_node is not None and expr_rank_in_domain(program, opt_node) > 0
    source_copy = isinstance(src_f, SourceChild) and opt_cpp is not None
    if source_copy and opt_node is not None and opt_cpp is not None and not isinstance(opt_cpp, (CppVariableRef, CppLiteral, CppInitializerList)):
        src_st = program.node(opt_node).syntax.source.node_id.structural_path
        src_tag = str(src_st[1]) if len(src_st) > 1 else ""
        if src_tag not in ("Identifier", "Literal"):
            state.do_trip_counter += 1
            src_tmp_name = f"_f2c_alloc_src_{state.do_trip_counter}"
            stmts.append(CppVarDecl(name=src_tmp_name, type=CppFundamentalType("auto", 0), init_expr=opt_cpp))
            opt_cpp = CppVariableRef(name=src_tmp_name)

    # Statement-level length selector (e.g., ALLOCATE(CHARACTER(LEN=n) :: str))
    stmt_len_expr: CppExpression | None = None
    ls_f = source_single_field(syntax, "length_selector")
    if isinstance(ls_f, SourceTypeSelectorSyntax):
        ex = ls_f.expression
        first = ex.items[0] if isinstance(ex, SourceSequenceValue) and ex.items else ex
        if isinstance(first, SourceChild):
            stmt_len_expr = lower_bound_expr(
                program, first.node_id, int_width, real_width, local_vars=state.local_vars or None, optional_bindings=state.optional_bindings
            )

    for idx, item in enumerate(source_field(syntax, "allocations")):
        if not isinstance(item, SourceMappingValue):
            continue
        entries = {e.key: e.value for e in item.entries}
        tgt_expr, obj_cpp, obj_role, obj_texpr = _resolve_alloc_item_target(
            program, node_id, idx, entries, int_width, real_width, state
        )
        if tgt_expr is None:
            continue

        dim_exprs: list[CppExpression] = []
        bound_sets: list[tuple[int, CppExpression]] = []
        shp_v = entries.get("shape")
        if isinstance(shp_v, SourceSequenceValue):
            for dim_i, sp in enumerate(shp_v.items):
                if isinstance(sp, SourceChild):
                    dim_exprs.append(
                        lower_bound_expr(program, sp.node_id, int_width, real_width, local_vars=state.local_vars or None, optional_bindings=state.optional_bindings)
                    )
                elif isinstance(sp, SourceSequenceValue) and len(sp.items) >= 2:
                    lo_v, hi_v = sp.items[0], sp.items[1]
                    lo_e = (
                        lower_bound_expr(program, lo_v.node_id, int_width, real_width, local_vars=state.local_vars or None, optional_bindings=state.optional_bindings)
                        if isinstance(lo_v, SourceChild)
                        else CppLiteral(value="1", lit_type="INTEGER")
                    )
                    hi_e = (
                        lower_bound_expr(program, hi_v.node_id, int_width, real_width, local_vars=state.local_vars or None, optional_bindings=state.optional_bindings)
                        if isinstance(hi_v, SourceChild)
                        else lo_e
                    )
                    dim_exprs.append(
                        CppBinaryOp(
                            left=CppBinaryOp(left=hi_e, op=" + ", right=CppLiteral(value="1", lit_type="INTEGER")),
                            op=" - ",
                            right=lo_e,
                        )
                    )
                    bound_sets.append((dim_i, lo_e))

        char_len_v = entries.get("char_len")
        item_len_expr = stmt_len_expr
        if item_len_expr is None and isinstance(char_len_v, SourceChild):
            item_len_expr = lower_bound_expr(
                program, char_len_v.node_id, int_width, real_width,
                local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
            )
        if (
            item_len_expr is None
            and isinstance(obj_texpr, IntrinsicTypeExpr)
            and obj_texpr.category is IntrinsicCategory.CHARACTER
            and isinstance(obj_texpr.character_length, SpecificationCharacterLength)
        ):
            item_len_expr = lower_bound_expr(
                program, obj_texpr.character_length.expression_node, int_width, real_width,
                local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
            )
        if (
            item_len_expr is None
            and dim_exprs
            and obj_role is not None
            and obj_role.dummy
            and isinstance(obj_texpr, IntrinsicTypeExpr)
            and obj_texpr.category is IntrinsicCategory.CHARACTER
            and isinstance(obj_cpp, CppArrayType)
            and isinstance(obj_cpp.element_type, CppStringType)
        ):
            from src.abi.calling import hidden_len_param_name
            from src.hir.semantic_values import (
                AssumedCharacterLength,
                ExplicitCharacterLength,
                IntegerLiteral,
            )

            clen_alloc = obj_texpr.character_length
            if isinstance(clen_alloc, ExplicitCharacterLength) and isinstance(
                clen_alloc.expression, IntegerLiteral
            ):
                item_len_expr = CppLiteral(
                    value=str(clen_alloc.expression.value), lit_type="INTEGER"
                )
            elif isinstance(clen_alloc, AssumedCharacterLength):
                tgt_n_al = entries.get("target")
                len_param_base = (
                    tgt_expr.name if isinstance(tgt_expr, CppVariableRef) else ""
                )
                if isinstance(tgt_n_al, SourceChild) and not len_param_base:
                    b_tgt = program.node(tgt_n_al.node_id)
                    if isinstance(b_tgt.records, tuple):
                        r_id_al = next(
                            (r for r in b_tgt.records if isinstance(r, ReferenceID)),
                            None,
                        )
                        if r_id_al is not None and program.reference(r_id_al).targets.cases:
                            ent_al = guarded_case_value(
                                program.reference(r_id_al).targets,
                                b_tgt.source_guard,
                            )
                            nps_al = program.names_for(ent_al)
                            if nps_al:
                                len_param_base = nps_al[0].emitted_name
                if len_param_base:
                    item_len_expr = CppVariableRef(
                        name=hidden_len_param_name(len_param_base)
                    )
        is_ptr = obj_role is not None and obj_role.pointer
        is_alloc = obj_role is not None and obj_role.allocatable
        is_scalar_char_desc = isinstance(obj_cpp, CppStringType) and obj_cpp.deferred and obj_cpp.allocatable
        from src.abi.names import class_descriptor_mould_from_poly_fn_name, class_descriptor_tag_of_fn_name
        from src.cpp_ir.cpp_types import CppTemplateType, KIND_CLASS_DESC, KIND_POLY
        from src.cpp_ir.emitter import emit_type
        from src.type_mapping import poly_tag_for_cpp_type, poly_tag_for_guard_spec
        is_poly_scalar = isinstance(obj_cpp, CppTemplateType) and obj_cpp.kind in (KIND_CLASS_DESC, KIND_POLY)
        is_poly_array = (
            isinstance(obj_cpp, CppArrayType)
            and isinstance(obj_cpp.element_type, CppTemplateType)
            and obj_cpp.element_type.kind in (KIND_CLASS_DESC, KIND_POLY)
        )
        from src.hir.source_model import SourceScalarValue as _SSV_al
        alloc_type_v = entries.get("alloc_type")
        alloc_type_str = str(alloc_type_v.value).strip() if isinstance(alloc_type_v, _SSV_al) and alloc_type_v.value else ""
        poly_tag_expr: str | None = None
        if is_poly_scalar or is_poly_array:
            if alloc_type_str:
                parsed_tag = poly_tag_for_guard_spec(alloc_type_str, int_width, real_width)
                if parsed_tag is not None:
                    poly_tag_expr = parsed_tag[0]
                else:
                    dt_cpp = alloc_type_str.lower()
                    for ly in program.layouts:
                        nps = program.names_for(ly.type_id.defining_entity)
                        if nps and nps[0].emitted_name.lower() == dt_cpp:
                            dt_cpp = nps[0].emitted_name
                            break
                    poly_tag_expr = f"{class_descriptor_tag_of_fn_name()}<{dt_cpp}>()"
            else:
                poly_inner = obj_cpp.element_type if is_poly_array else obj_cpp  # type: ignore[union-attr]
                if isinstance(poly_inner, CppTemplateType) and poly_inner.kind == KIND_CLASS_DESC and poly_inner.element_type is not None:
                    poly_tag_expr = f"{class_descriptor_tag_of_fn_name()}<{emit_type(poly_inner.element_type)}>()"

        is_mold = isinstance(mold_f, SourceChild) and opt_cpp is not None and not source_copy
        is_poly_source_direct = (
            is_poly_scalar
            and isinstance(obj_texpr, UnlimitedPolymorphicTypeExpr)
            and source_copy
            and opt_cpp is not None
            and not opt_is_array
        )
        if is_poly_source_direct and opt_cpp is not None:
            from src.abi.names import poly_assign_fn_name
            if stat_ref is not None and not stat_assigned:
                stat_assigned = True
                stmts.append(CppExprStmt(expr_obj=CppBinaryOp(left=stat_ref, op=" = ", right=CppLiteral(value="0"))))
            opt_t_src = expr_type_in_domain(program, opt_node) if opt_node is not None else None
            if isinstance(opt_t_src, UnlimitedPolymorphicTypeExpr) or (
                isinstance(opt_t_src, DerivedTypeExpr) and opt_t_src.polymorphic
            ):
                pa_args = [tgt_expr, opt_cpp]
            else:
                src_cpp_p = type_expr_to_cpp(opt_t_src, int_width, real_width, program=program) if opt_t_src is not None else None
                src_tag_p = poly_tag_for_cpp_type(src_cpp_p) if src_cpp_p is not None else None
                pa_args = [tgt_expr, opt_cpp, CppLiteral(value=src_tag_p[0])] if src_tag_p is not None else [tgt_expr, opt_cpp]
            stmts.append(_guarded(CppExprStmt(expr_obj=CppFunctionCall(
                name=poly_assign_fn_name(), args=pa_args, is_intrinsic=True,
            ))))
            continue

        if is_mold and opt_cpp is not None and (is_poly_scalar or is_poly_array):
            mold_t = expr_type_in_domain(program, opt_node) if opt_node is not None else None
            if is_poly_array and dim_exprs and not opt_is_array:
                if isinstance(mold_t, UnlimitedPolymorphicTypeExpr):
                    m_tag_e: CppExpression = CppMemberAccess(target=opt_cpp, member="type")
                elif isinstance(mold_t, DerivedTypeExpr) and mold_t.polymorphic:
                    m_decl_cpp = emit_type(type_expr_to_cpp(mold_t, int_width, real_width, program=program))
                    m_fallback = f"{class_descriptor_tag_of_fn_name()}<{m_decl_cpp}>()"
                    opt_s = opt_cpp.render()
                    m_tag_e = CppLiteral(value=f"({opt_s}.type_info ? {opt_s}.type_info : {m_fallback})")
                else:
                    mold_cpp = type_expr_to_cpp(mold_t, int_width, real_width, program=program) if mold_t is not None else None
                    mold_tag = poly_tag_for_cpp_type(mold_cpp) if mold_cpp is not None else None
                    m_tag_e = CppLiteral(value=mold_tag[0] if mold_tag is not None else (poly_tag_expr or ""))
                _emit_resize(CppMethodCall(
                    target=tgt_expr,
                    method="resize_as",
                    args=[m_tag_e, CppInitializerList(elements=dim_exprs)],
                ))
                for d_i, lb_e in bound_sets:
                    stmts.append(_guarded(CppExprStmt(expr_obj=CppMethodCall(
                        target=tgt_expr, method="set_lbound", args=[CppLiteral(value=str(d_i)), lb_e]
                    ))))
            elif is_poly_scalar and isinstance(mold_t, UnlimitedPolymorphicTypeExpr):
                _emit_resize(CppFunctionCall(name=class_descriptor_mould_from_poly_fn_name(), args=[tgt_expr, opt_cpp]))
            elif isinstance(mold_t, UnlimitedPolymorphicTypeExpr) or (isinstance(mold_t, DerivedTypeExpr) and mold_t.polymorphic):
                _emit_resize(CppMethodCall(target=tgt_expr, method="mould_from", args=[opt_cpp]))
            else:
                mold_cpp = type_expr_to_cpp(mold_t, int_width, real_width, program=program) if mold_t is not None else None
                mold_tag = poly_tag_for_cpp_type(mold_cpp) if mold_cpp is not None else None
                if mold_tag is not None:
                    _emit_resize(CppMethodCall(target=tgt_expr, method="mould_from", args=[opt_cpp, CppLiteral(value=mold_tag[0])]))
                else:
                    _emit_resize(CppMethodCall(target=tgt_expr, method="mould_from", args=[opt_cpp]))
        elif item_len_expr is not None:
            if dim_exprs:
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize", args=dim_exprs))
                for d_i, lb_e in bound_sets:
                    stmts.append(_guarded(CppExprStmt(expr_obj=CppMethodCall(
                        target=tgt_expr, method="set_lbound", args=[CppLiteral(value=str(d_i)), lb_e]
                    ))))
                stmts.append(_guarded(CppExprStmt(expr_obj=CppMethodCall(
                    target=tgt_expr, method="resize_each", args=[item_len_expr]
                ))))
            else:
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize", args=[item_len_expr]))
        elif dim_exprs:
            if is_poly_array and poly_tag_expr is not None:
                _emit_resize(CppMethodCall(
                    target=tgt_expr,
                    method="resize_as",
                    args=[CppLiteral(value=poly_tag_expr), CppInitializerList(elements=dim_exprs)],
                ))
            else:
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize", args=dim_exprs))
            for d_i, lb_e in bound_sets:
                stmts.append(_guarded(CppExprStmt(expr_obj=CppMethodCall(
                    target=tgt_expr, method="set_lbound", args=[CppLiteral(value=str(d_i)), lb_e]
                ))))
            if (
                isinstance(obj_cpp, CppArrayType)
                and isinstance(obj_cpp.element_type, CppStringType)
                and obj_cpp.element_type.deferred
                and opt_cpp is not None
                and not opt_is_array
            ):
                stmts.append(_guarded(CppExprStmt(expr_obj=CppMethodCall(
                    target=tgt_expr,
                    method="resize_each",
                    args=[CppFunctionCall(name=runtime_name("LEN", int_width, real_width), args=[opt_cpp], is_intrinsic=True)],
                ))))
        elif opt_cpp is not None and (opt_is_array or is_scalar_char_desc):
            _emit_resize(CppFunctionCall(name=resize_like_fn_name(), args=[tgt_expr, opt_cpp]))
        else:
            if is_poly_scalar and alloc_type_str and poly_tag_expr is not None:
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize_as", args=[CppLiteral(value=poly_tag_expr)]))
            elif is_alloc and is_scalar_ptr_like(obj_cpp):
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize_alloc", args=[]))
            elif is_ptr and isinstance(obj_cpp, CppStringType) and obj_cpp.pointer_view:
                ptr_len_args: list[CppExpression] = (
                    [CppLiteral(value=str(obj_cpp.length), lit_type="INTEGER")] if obj_cpp.length > 0 else []
                )
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize_ptr", args=ptr_len_args))
            elif is_ptr and is_scalar_ptr_like(obj_cpp):
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize_ptr", args=[]))
            elif isinstance(obj_cpp, CppStringType) and obj_cpp.allocatable and obj_cpp.length > 0:
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize", args=[CppLiteral(value=str(obj_cpp.length), lit_type="INTEGER")]))
            else:
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize", args=[]))

        if source_copy and opt_cpp is not None:
            opt_t_src = expr_type_in_domain(program, opt_node) if opt_node is not None else None
            if is_poly_array and not opt_is_array:
                if isinstance(opt_t_src, DerivedTypeExpr) and opt_t_src.polymorphic:
                    stmts.append(_guarded(CppExprStmt(expr_obj=CppMethodCall(target=tgt_expr, method="assign_scalar_class", args=[opt_cpp]))))
                else:
                    src_cpp_s = type_expr_to_cpp(opt_t_src, int_width, real_width, program=program) if opt_t_src is not None else None
                    src_tag_s = poly_tag_for_cpp_type(src_cpp_s) if src_cpp_s is not None else None
                    sc_args: list[CppExpression] = [opt_cpp, CppLiteral(value=src_tag_s[0])] if src_tag_s is not None else [opt_cpp]
                    stmts.append(_guarded(CppExprStmt(expr_obj=CppMethodCall(target=tgt_expr, method="assign_scalar", args=sc_args))))
            elif is_poly_array and opt_is_array and isinstance(obj_texpr, UnlimitedPolymorphicTypeExpr):
                if isinstance(opt_t_src, UnlimitedPolymorphicTypeExpr) or (isinstance(opt_t_src, DerivedTypeExpr) and opt_t_src.polymorphic):
                    stmts.append(_guarded(CppExprStmt(expr_obj=CppMethodCall(target=tgt_expr, method="assign_poly", args=[opt_cpp]))))
                else:
                    src_cpp_a = type_expr_to_cpp(opt_t_src, int_width, real_width, program=program) if opt_t_src is not None else None
                    src_tag_a = poly_tag_for_cpp_type(src_cpp_a) if src_cpp_a is not None else None
                    af_args: list[CppExpression] = [opt_cpp, CppLiteral(value=src_tag_a[0])] if src_tag_a is not None else [opt_cpp]
                    stmts.append(_guarded(CppExprStmt(expr_obj=CppMethodCall(target=tgt_expr, method="assign_from", args=af_args))))
            else:
                stmts.append(_guarded(CppExprStmt(expr_obj=CppBinaryOp(left=tgt_expr, op=" = ", right=opt_cpp))))
    _emit_alloc_errmsg(program, syntax, stat_ref, int_width, real_width, state, stmts)
    return stmts


def _lower_deallocate(
    program: BoundProgram,
    node_id: NodeID,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    state: BoundLoweringState,
) -> list[CppStatement]:
    stmts: list[CppStatement] = []
    stat_ref = _resolve_stat_ref(program, node_id, source_scalar_str(syntax, "stat_var").strip())
    stat_assigned = False

    for idx, item in enumerate(source_field(syntax, "allocations")):
        if not isinstance(item, SourceMappingValue):
            continue
        entries = {e.key: e.value for e in item.entries}
        tgt_expr, obj_cpp, obj_role, obj_texpr = _resolve_alloc_item_target(
            program, node_id, idx, entries, int_width, real_width, state
        )
        if tgt_expr is None:
            continue
        fin_pre: list[CppStatement] = []
        if isinstance(obj_texpr, (DerivedTypeExpr, UnlimitedPolymorphicTypeExpr)):
            from src.lowering.bound_final import (
                emit_finalize_and_dealloc_subcomponents,
                emit_finalize_object,
                has_alloc_or_finalizable_subcomp,
                is_finalizable_type,
            )
            fin_rank = expr_rank_in_domain(program, node_id)
            tgt_nid_item = entries.get("target")
            if isinstance(tgt_nid_item, SourceChild):
                fin_rank = expr_rank_in_domain(program, tgt_nid_item.node_id)
            elif tgt_nid_item is not None and isinstance(getattr(tgt_nid_item, "node_id", None), NodeID):
                fin_rank = expr_rank_in_domain(program, tgt_nid_item.node_id)  # type: ignore[union-attr]
            is_p_d = isinstance(obj_texpr, UnlimitedPolymorphicTypeExpr) or (
                isinstance(obj_texpr, DerivedTypeExpr) and obj_texpr.polymorphic
            )
            need_fin_d = is_p_d or (
                isinstance(obj_texpr, DerivedTypeExpr)
                and (
                    is_finalizable_type(program, obj_texpr.type_id)
                    or has_alloc_or_finalizable_subcomp(program, obj_texpr.type_id)
                )
            )
            if need_fin_d:
                fin_body_d = emit_finalize_object(
                    program,
                    tgt_expr,
                    obj_texpr,
                    fin_rank,
                    is_alloc=True,
                    is_poly=is_p_d,
                    expr_is_abi_desc=False,
                    int_width=int_width,
                    real_width=real_width,
                    counter=state.res_tmp_counter,
                )
                if isinstance(obj_texpr, DerivedTypeExpr) and not is_p_d:
                    fin_body_d.extend(
                        emit_finalize_and_dealloc_subcomponents(
                            program,
                            tgt_expr,
                            obj_texpr.type_id,
                            fin_rank,
                            is_alloc_outer=(fin_rank == 0),
                            int_width=int_width,
                            real_width=real_width,
                            counter=state.res_tmp_counter,
                        )
                    )
                if fin_body_d:
                    is_ptr_d = bool(obj_role and obj_role.pointer)
                    cond_d: CppExpression = (
                        CppFunctionCall(name=runtime_name("ASSOCIATED"), args=[tgt_expr], is_intrinsic=True)
                        if is_ptr_d
                        else CppFunctionCall(name=runtime_name("ALLOCATED"), args=[tgt_expr], is_intrinsic=True)
                    )
                    fin_pre.append(CppIf(cond_obj=cond_d, then_body=fin_body_d))
        stmts.extend(fin_pre)
        call_expr = CppMethodCall(target=tgt_expr, method="deallocate", args=[])
        if stat_ref is None:
            stmts.append(CppExprStmt(expr_obj=call_expr))
        else:
            assign = CppExprStmt(expr_obj=CppBinaryOp(left=stat_ref, op=" = ", right=call_expr))
            if not stat_assigned:
                stat_assigned = True
                stmts.append(assign)
            else:
                stmts.append(
                    CppIf(
                        cond_obj=CppBinaryOp(left=stat_ref, op=" == ", right=CppLiteral(value="0")),
                        then_body=[assign],
                    )
                )
    _emit_alloc_errmsg(program, syntax, stat_ref, int_width, real_width, state, stmts)
    return stmts


def _lower_nullify(
    program: BoundProgram,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    state: BoundLoweringState,
) -> list[CppStatement]:
    stmts: list[CppStatement] = []
    for item in source_field(syntax, "targets"):
        if not isinstance(item, SourceChild):
            continue
        lhs = lower_bound_expr(
            program, item.node_id, int_width, real_width,
            local_vars=state.local_vars or None, is_lhs=True, optional_bindings=state.optional_bindings,
        )
        if expr_rank_in_domain(program, item.node_id) > 0:
            stmts.append(CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="nullify", args=[])))
        else:
            stmts.append(CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=CppLiteral(value="nullptr"))))
    return stmts


def _member_component_entity(
    program: BoundProgram,
    mem_syn: SourceNode,
    guard: GuardID,
) -> EntityID | None:
    """Resolve the component ``EntityID`` named by a ``MemberAccess`` or ``MemberArrayRef``."""
    tgt_f = source_single_field(mem_syn, "target")
    mname = source_scalar_str(mem_syn, "member").strip().lower()
    if not (isinstance(tgt_f, SourceChild) and mname):
        return None
    rec_t = expr_type_in_domain(program, tgt_f.node_id)
    if not isinstance(rec_t, DerivedTypeExpr):
        return None

    def _walk(tid: TypeID) -> EntityID | None:
        try:
            ly = program.type_layout(tid)
        except Exception:
            return None
        for mgv in ly.members:
            mc = guarded_case_value_or_none(mgv, guard)
            if mc is None:
                continue
            mn = source_scalar_str(
                program.node(mc.entity.declaration_node).syntax.source, "name"
            ).strip().lower()
            if mn == mname:
                return mc.entity
        for pt_gv in ly.parent_types:
            pt = guarded_case_value_or_none(pt_gv, guard)
            if pt is not None:
                hit = _walk(pt)
                if hit is not None:
                    return hit
        return None

    return _walk(rec_t.type_id)


def _lower_pointer_assignment(
    program: BoundProgram,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    state: BoundLoweringState,
) -> list[CppStatement]:
    tgt_f = source_single_field(syntax, "target")
    val_f = source_single_field(syntax, "value")
    if not (isinstance(tgt_f, SourceChild) and isinstance(val_f, SourceChild)):
        return []
    from src.hir.semantic_builder import source_array_subscripts

    lhs_lb_remaps: list[tuple[int, CppExpression]] = []
    tgt_bnode = program.node(tgt_f.node_id)
    tgt_syn = tgt_bnode.syntax.source
    tgt_st = tgt_syn.node_id.structural_path
    tgt_tag = str(tgt_st[1]) if len(tgt_st) > 1 else ""
    lhs: CppExpression | None = None
    if tgt_tag == "ArrayRef":
        t_parts = source_array_subscripts(tgt_syn)
        if t_parts is not None and any(s.is_range for s in t_parts[1]):
            for dim_i, sub in enumerate(t_parts[1]):
                if sub.is_range and sub.lower_node is not None:
                    lhs_lb_remaps.append((
                        dim_i,
                        lower_bound_expr(
                            program, sub.lower_node, int_width, real_width,
                            local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
                            non_ptr_shadows=state.non_ptr_shadows,
                        ),
                    ))
            raw_tname = source_scalar_str(tgt_syn, "name").strip().lower()
            if raw_tname and raw_tname in state.local_vars:
                lhs = CppVariableRef(name=state.local_vars[raw_tname])
            elif isinstance(tgt_bnode.records, tuple):
                t_ref_id = next((r for r in tgt_bnode.records if isinstance(r, ReferenceID)), None)
                if t_ref_id is not None:
                    t_eid = guarded_case_value(program.reference(t_ref_id).targets, tgt_bnode.source_guard)
                    t_np = program.single_name_for(t_eid)
                    lhs = CppVariableRef(name=t_np.emitted_name, module_name=t_np.module_name)
    if lhs is None:
        lhs = lower_bound_expr(
            program, tgt_f.node_id, int_width, real_width,
            local_vars=state.local_vars or None, is_lhs=True, optional_bindings=state.optional_bindings,
            non_ptr_shadows=state.non_ptr_shadows,
        )
    lhs_rank = expr_rank_in_domain(program, tgt_f.node_id)

    def _with_lb_remaps(stmts_out: list[CppStatement]) -> list[CppStatement]:
        for dim_i, lb_e in lhs_lb_remaps:
            stmts_out.append(CppExprStmt(expr_obj=CppMethodCall(
                target=lhs, method="set_lbound", args=[CppLiteral(value=str(dim_i)), lb_e],
            )))
        return stmts_out

    val_node = program.node(val_f.node_id)
    val_syn = val_node.syntax.source
    val_st = val_syn.node_id.structural_path
    val_tag = str(val_st[1]) if len(val_st) > 1 else ""
    if val_tag == "FunctionCall" and (
        source_scalar_str(val_syn, "name") or source_scalar_str(val_syn, "base_name")
    ).strip().upper() == "NULL":
        if lhs_rank > 0:
            return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="nullify", args=[]))]
        return [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=CppLiteral(value="nullptr")))]

    rhs = lower_bound_expr(
        program, val_f.node_id, int_width, real_width,
        local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
        non_ptr_shadows=state.non_ptr_shadows,
    )

    lhs_t = expr_type_in_domain(program, tgt_f.node_id)
    is_poly_lhs = isinstance(lhs_t, UnlimitedPolymorphicTypeExpr) or (
        isinstance(lhs_t, DerivedTypeExpr) and lhs_t.polymorphic
    )

    if lhs_rank > 0:
        if is_poly_lhs:
            val_t_arr = expr_type_in_domain(program, val_f.node_id)
            val_is_poly_arr = isinstance(val_t_arr, UnlimitedPolymorphicTypeExpr) or (
                isinstance(val_t_arr, DerivedTypeExpr) and val_t_arr.polymorphic
            )
            if val_tag == "ArrayRef":
                arr_parts = source_array_subscripts(val_syn)
                if arr_parts is not None:
                    specs = arr_parts[1]
                    all_elided = all(
                        s.is_range and s.lower_node is None and s.upper_node is None and s.step_node is None
                        for s in specs
                    )
                    if all_elided and isinstance(val_node.records, tuple):
                        ref_id = next((r for r in val_node.records if isinstance(r, ReferenceID)), None)
                        if ref_id is not None:
                            b_eid = guarded_case_value(program.reference(ref_id).targets, val_node.source_guard)
                            b_np = program.single_name_for(b_eid)
                            b_ref = CppVariableRef(name=b_np.emitted_name, module_name=b_np.module_name)
                            if val_is_poly_arr:
                                return _with_lb_remaps([CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_from", args=[b_ref]))])
                            from src.type_mapping import poly_tag_for_cpp_type
                            rhs_cpp_t = type_expr_to_cpp(val_t_arr, int_width, real_width, program=program) if val_t_arr is not None else None
                            rhs_tag = poly_tag_for_cpp_type(rhs_cpp_t) if rhs_cpp_t is not None else None
                            pb_args = [lhs, b_ref, CppLiteral(value=rhs_tag[0])] if rhs_tag is not None else [lhs, b_ref]
                            return _with_lb_remaps([CppExprStmt(expr_obj=CppFunctionCall(
                                name=runtime_name("POLY_BIND_PTR"), args=pb_args, is_intrinsic=True,
                            ))])
                    has_range = any(s.is_range for s in specs)
                    if has_range and val_is_poly_arr and len(specs) == 1 and isinstance(val_node.records, tuple):
                        rhs_ref_id = next((r for r in val_node.records if isinstance(r, ReferenceID)), None)
                        if rhs_ref_id is not None:
                            from src.abi.names import sec_elided_name
                            rhs_eid = guarded_case_value(program.reference(rhs_ref_id).targets, val_node.source_guard)
                            rhs_np = program.single_name_for(rhs_eid)
                            raw_vname = source_scalar_str(val_syn, "name").strip().lower()
                            rhs_base_ref = (
                                CppVariableRef(name=state.local_vars[raw_vname])
                                if raw_vname and raw_vname in state.local_vars
                                else CppVariableRef(name=rhs_np.emitted_name, module_name=rhs_np.module_name)
                            )
                            def _poly_sec_b(bnd: NodeID | None) -> CppExpression:
                                if bnd is None:
                                    return CppLiteral(value=sec_elided_name())
                                return lower_bound_expr(
                                    program, bnd, int_width, real_width,
                                    local_vars=state.local_vars or None,
                                    optional_bindings=state.optional_bindings,
                                    non_ptr_shadows=state.non_ptr_shadows,
                                )
                            st_expr = (
                                _poly_sec_b(specs[0].step_node)
                                if specs[0].step_node is not None
                                else CppLiteral(value="1")
                            )
                            return _with_lb_remaps([CppExprStmt(expr_obj=CppFunctionCall(
                                name=runtime_name("POLY_BIND_PTR_SECTION"),
                                args=[
                                    lhs,
                                    rhs_base_ref,
                                    _poly_sec_b(specs[0].lower_node),
                                    _poly_sec_b(specs[0].upper_node),
                                    st_expr,
                                ],
                                is_intrinsic=True,
                            ))])
            if val_is_poly_arr:
                return _with_lb_remaps([CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_from", args=[rhs]))])
            from src.type_mapping import poly_tag_for_cpp_type
            rhs_cpp_t = type_expr_to_cpp(val_t_arr, int_width, real_width, program=program) if val_t_arr is not None else None
            rhs_tag = poly_tag_for_cpp_type(rhs_cpp_t) if rhs_cpp_t is not None else None
            pb_args = [lhs, rhs, CppLiteral(value=rhs_tag[0])] if rhs_tag is not None else [lhs, rhs]
            return _with_lb_remaps([CppExprStmt(expr_obj=CppFunctionCall(
                name=runtime_name("POLY_BIND_PTR"), args=pb_args, is_intrinsic=True,
            ))])
        if val_tag == "ArrayRef":
            arr_parts = source_array_subscripts(val_syn)
            if arr_parts is not None:
                specs = arr_parts[1]
                all_elided = all(
                    s.is_range and s.lower_node is None and s.upper_node is None and s.step_node is None
                    for s in specs
                )
                if all_elided and isinstance(val_node.records, tuple):
                    ref_id = next((r for r in val_node.records if isinstance(r, ReferenceID)), None)
                    if ref_id is not None:
                        b_eid = guarded_case_value(program.reference(ref_id).targets, val_node.source_guard)
                        b_np = program.single_name_for(b_eid)
                        b_ref = CppVariableRef(name=b_np.emitted_name, module_name=b_np.module_name)
                        return _with_lb_remaps([CppExprStmt(expr_obj=CppFunctionCall(
                            name=runtime_name("PTR_ARRAY_BIND_WHOLE"), args=[lhs, b_ref], is_intrinsic=True
                        ))])
                has_range = any(s.is_range for s in specs)
                if has_range:
                    if len(specs) == 1 and isinstance(val_node.records, tuple):
                        rhs_ref_id = next((r for r in val_node.records if isinstance(r, ReferenceID)), None)
                        if rhs_ref_id is not None:
                            rhs_eid = guarded_case_value(program.reference(rhs_ref_id).targets, val_node.source_guard)
                            rhs_decls = program.entity(rhs_eid).declarations
                            rhs_is_ptr = bool(
                                rhs_decls
                                and rhs_decls[0].role.cases
                                and guarded_case_value(rhs_decls[0].role, val_node.source_guard).pointer
                            )
                            val_t_sec = expr_type_in_domain(program, val_f.node_id)
                            val_is_poly = isinstance(val_t_sec, UnlimitedPolymorphicTypeExpr) or (
                                isinstance(val_t_sec, DerivedTypeExpr) and val_t_sec.polymorphic
                            )
                            if rhs_is_ptr and not val_is_poly:
                                from src.abi.names import sec_elided_name
                                rhs_np = program.single_name_for(rhs_eid)
                                rhs_base_name = rhs_np.emitted_name
                                raw_vname = source_scalar_str(val_syn, "name").strip().lower()
                                rhs_base_ref = (
                                    CppVariableRef(name=state.local_vars[raw_vname])
                                    if raw_vname and raw_vname in state.local_vars
                                    else CppVariableRef(name=rhs_base_name, module_name=rhs_np.module_name)
                                )
                                def _ptr_sec_b(bnd: NodeID | None) -> CppExpression:
                                    if bnd is None:
                                        return CppLiteral(value=sec_elided_name())
                                    return lower_bound_expr(
                                        program, bnd, int_width, real_width,
                                        local_vars=state.local_vars or None,
                                        optional_bindings=state.optional_bindings,
                                        non_ptr_shadows=state.non_ptr_shadows,
                                    )
                                st_expr = (
                                    _ptr_sec_b(specs[0].step_node)
                                    if specs[0].step_node is not None
                                    else CppLiteral(value="1")
                                )
                                return _with_lb_remaps([CppExprStmt(expr_obj=CppFunctionCall(
                                    name=runtime_name("PTR_ARRAY_BIND_PTR_SECTION"),
                                    args=[
                                        lhs,
                                        rhs_base_ref,
                                        _ptr_sec_b(specs[0].lower_node),
                                        _ptr_sec_b(specs[0].upper_node),
                                        st_expr,
                                    ],
                                    is_intrinsic=True,
                                ))])
                    return _with_lb_remaps([CppExprStmt(expr_obj=CppFunctionCall(
                        name=runtime_name("PTR_ARRAY_BIND_SECTION"), args=[lhs, rhs], is_intrinsic=True
                    ))])
        return _with_lb_remaps([CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_to", args=[rhs]))])

    # Scalar pointer assignment
    tgt_is_proc_ptr = False
    if tgt_tag in ("MemberAccess", "MemberArrayRef"):
        c_eid = _member_component_entity(program, tgt_syn, tgt_bnode.source_guard)
        if c_eid is not None and c_eid.kind is EntityKind.PROCEDURE:
            tgt_is_proc_ptr = True
    if not tgt_is_proc_ptr and isinstance(tgt_bnode.records, tuple):
        t_ref_pp = next((r for r in tgt_bnode.records if isinstance(r, ReferenceID)), None)
        if t_ref_pp is not None and program.reference(t_ref_pp).targets.cases:
            t_eid_pp = guarded_case_value(program.reference(t_ref_pp).targets, tgt_bnode.source_guard)
            if t_eid_pp.kind is EntityKind.PROCEDURE:
                tgt_is_proc_ptr = True
            elif program.has_entity(t_eid_pp) and program.entity(t_eid_pp).declarations:
                _tr_pp = guarded_case_value_or_none(program.entity(t_eid_pp).declarations[0].role, tgt_bnode.source_guard)
                tgt_is_proc_ptr = bool(_tr_pp and _tr_pp.entity_kind is EntityKind.PROCEDURE)
    if tgt_is_proc_ptr:
        return [
            CppExprStmt(
                expr_obj=CppBinaryOp(
                    left=lhs,
                    op=" = ",
                    right=lower_proc_target_expr(
                        program,
                        val_f.node_id,
                        int_width,
                        real_width,
                        local_vars=state.local_vars or None,
                        optional_bindings=state.optional_bindings,
                        non_ptr_shadows=state.non_ptr_shadows,
                    ),
                )
            )
        ]

    rhs_is_ptr_obj = False
    if val_tag == "Identifier" and isinstance(val_node.records, tuple):
        ref_id = next((r for r in val_node.records if isinstance(r, ReferenceID)), None)
        if ref_id is not None:
            r_eid = guarded_case_value(program.reference(ref_id).targets, val_node.source_guard)
            r_decls = program.entity(r_eid).declarations
            if r_decls and r_decls[0].role.cases:
                r_role = guarded_case_value(r_decls[0].role, val_node.source_guard)
                rhs_is_ptr_obj = r_role.pointer or r_role.allocatable
    elif val_tag in ("MemberAccess", "MemberArrayRef"):
        vc_eid = _member_component_entity(program, val_syn, val_node.source_guard)
        if vc_eid is not None and program.has_entity(vc_eid):
            vc_decls = program.entity(vc_eid).declarations
            if vc_decls and vc_decls[0].role.cases:
                vc_role = guarded_case_value(vc_decls[0].role, val_node.source_guard)
                vc_has_shape = any(isinstance(sc.value, ShapeSpec) for sc in vc_decls[0].shape.cases)
                rhs_is_ptr_obj = (
                    (vc_role.pointer or vc_role.allocatable)
                    and not (val_tag == "MemberArrayRef" and vc_has_shape)
                )
    if not rhs_is_ptr_obj:
        val_cp = program.call_plan_for_node(val_f.node_id)
        if val_cp is not None and val_cp.variant.cases:
            val_cv = guarded_case_value(val_cp.variant, val_node.source_guard)
            if isinstance(val_cv.result, ResultProtocol) and val_cv.result.is_pointer:
                rhs_is_ptr_obj = True

    if isinstance(lhs_t, UnlimitedPolymorphicTypeExpr):
        rhs_t = expr_type_in_domain(program, val_f.node_id)
        if isinstance(rhs_t, UnlimitedPolymorphicTypeExpr):
            return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_from", args=[rhs]))]
        if isinstance(rhs_t, DerivedTypeExpr) and rhs_t.polymorphic:
            return [CppExprStmt(expr_obj=CppMethodCall(
                target=lhs,
                method="bind_ptr",
                args=[CppMethodCall(target=rhs, method="ptr", args=[]), CppMemberAccess(target=rhs, member="type_info")],
            ))]
        from src.type_mapping import poly_tag_for_cpp_type
        rhs_cpp = type_expr_to_cpp(rhs_t, int_width, real_width, program=program) if rhs_t is not None else None
        rhs_tag = poly_tag_for_cpp_type(rhs_cpp) if rhs_cpp is not None else None
        if rhs_tag is not None:
            tag_lit = CppLiteral(value=rhs_tag[0])
            if isinstance(rhs_t, IntrinsicTypeExpr) and rhs_t.category is IntrinsicCategory.CHARACTER:
                raw_ch: CppExpression = CppMethodCall(target=rhs, method="data", args=[])
                if rhs_is_ptr_obj:
                    raw_ch = CppMethodCall(target=raw_ch, method="data", args=[])
                addr_ch = CppFunctionCall(name="const_cast<char*>", args=[raw_ch])
                len_ch = CppFunctionCall(name=runtime_name("LEN", int_width, real_width), args=[rhs], is_intrinsic=True)
                return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_ptr", args=[addr_ch, tag_lit, len_ch]))]
            addr_p: CppExpression = (
                CppMethodCall(target=rhs, method="data", args=[])
                if rhs_is_ptr_obj
                else CppUnaryOp(op="&", operand=rhs)
            )
            return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_ptr", args=[addr_p, tag_lit]))]

    if isinstance(lhs_t, DerivedTypeExpr) and lhs_t.polymorphic:
        rhs_t = expr_type_in_domain(program, val_f.node_id)
        if isinstance(rhs_t, DerivedTypeExpr) and rhs_t.polymorphic:
            return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_ptr", args=[rhs]))]
        from src.type_mapping import poly_tag_for_cpp_type
        rhs_cpp = type_expr_to_cpp(rhs_t, int_width, real_width, program=program) if rhs_t is not None else None
        rhs_tag = poly_tag_for_cpp_type(rhs_cpp) if rhs_cpp is not None else None
        if rhs_tag is not None:
            tag_lit = CppLiteral(value=rhs_tag[0])
            if rhs_is_ptr_obj:
                return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_ptr", args=[rhs, tag_lit]))]
            return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_ptr", args=[CppUnaryOp(op="&", operand=rhs), tag_lit]))]
    elif isinstance(lhs_t, DerivedTypeExpr) and not lhs_t.polymorphic:
        rhs_t = expr_type_in_domain(program, val_f.node_id)
        if isinstance(rhs_t, DerivedTypeExpr) and rhs_t.polymorphic:
            return [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=CppMethodCall(target=rhs, method="ptr", args=[])))]

    if isinstance(lhs_t, IntrinsicTypeExpr) and lhs_t.category is IntrinsicCategory.CHARACTER:
        if isinstance(lhs_t.character_length, DeferredCharacterLength):
            return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_to", args=[rhs]))]
        return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_address", args=[rhs]))]

    if rhs_is_ptr_obj:
        return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_ptr", args=[rhs]))]
    return [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=CppUnaryOp(op="&", operand=rhs)))]


def _defined_assign_proc_names(program: BoundProgram, comp_tid: TypeID) -> set[str]:
    """Return specific procedure names bound to type-bound ASSIGNMENT(=) for *comp_tid*."""
    names: set[str] = set()
    td_node = program.node(comp_tid.defining_entity.declaration_node).syntax.source
    def _collect_tbp(item: object) -> None:
        if isinstance(item, SourceChild):
            bsn = program.node(item.node_id).syntax.source
            bname = (source_scalar_str(bsn, "name") or source_scalar_str(bsn, "binding_name")).strip().lower()
            if bname == "assignment(=)":
                for fld_n in ("generics", "specifics", "targets"):
                    for g_it in source_field(bsn, fld_n):
                        if hasattr(g_it, "value") and isinstance(g_it.value, str):
                            names.add(g_it.value.strip().lower())
                        elif isinstance(g_it, SourceSequenceValue):
                            for sub in g_it.items:
                                if hasattr(sub, "value") and isinstance(sub.value, str):
                                    names.add(sub.value.strip().lower())
                t_s = source_scalar_str(bsn, "target").strip().lower()
                if t_s:
                    names.add(t_s)
        elif isinstance(item, SourceSequenceValue):
            for sub in item.items:
                _collect_tbp(sub)
        elif isinstance(item, SourceChoice):
            for alt in item.alternatives:
                for sub in alt.items:
                    _collect_tbp(sub)
    for b_item in source_field(td_node, "bindings"):
        _collect_tbp(b_item)
    return names


def _find_defined_assign_proc(
    program: BoundProgram,
    comp_tid: TypeID,
    *,
    comp_rank: int = 0,
) -> ProcedurePlan | None:
    """Find a defined ASSIGNMENT(=) subroutine for derived type *comp_tid* compatible with *comp_rank*."""
    cand_names = _defined_assign_proc_names(program, comp_tid)
    if not cand_names:
        return None
    for _op_id, op in program.operations:
        if not isinstance(op, ProcedurePlan) or len(op.formal_slots) != 2:
            continue
        res_v = guarded_case_value_or_none(op.result, op.guard)
        if res_v is not None and not isinstance(res_v, NoResult):
            continue
        pname = program.single_name_for(op.procedure).emitted_name.lower()
        if pname not in cand_names:
            continue
        slot0 = guarded_case_value(op.formal_slots[0], op.guard)
        f0 = guarded_case_value(slot0.type, op.guard)
        f1 = guarded_case_value(guarded_case_value(op.formal_slots[1], op.guard).type, op.guard)
        if not (
            isinstance(f0, DerivedTypeExpr)
            and isinstance(f1, DerivedTypeExpr)
            and f0.type_id == comp_tid
            and f1.type_id == comp_tid
        ):
            continue
        decls0 = program.entity(slot0.dummy_entity).declarations if program.has_entity(slot0.dummy_entity) else ()
        s0 = guarded_case_value_or_none(decls0[0].shape, op.guard) if decls0 else None
        d0_rank = len(s0.dimensions) if isinstance(s0, ShapeSpec) else 0
        if (comp_rank == 0 and d0_rank == 0) or (comp_rank > 0 and (op.is_elemental or d0_rank == comp_rank)):
            return op
    return None


def _has_any_comp_defined_assign(
    program: BoundProgram,
    tid: TypeID,
    _seen: frozenset[TypeID] = frozenset(),
) -> bool:
    """Return True if *tid* or any ancestor/component has a defined ASSIGNMENT(=)."""
    if tid in _seen:
        return False
    seen_next = _seen | {tid}
    layout = program.type_layout(tid)
    for p_gv in layout.parent_types:
        p_tid = guarded_case_value_or_none(p_gv, layout.guard)
        if p_tid is not None:
            if (
                _find_defined_assign_proc(program, p_tid) is not None
                or _has_any_comp_defined_assign(program, p_tid, seen_next)
            ):
                return True
    for m_gv in layout.members:
        comp = guarded_case_value_or_none(m_gv, layout.guard)
        if comp is None:
            continue
        ct = guarded_case_value_or_none(comp.type, layout.guard)
        if ct is None:
            continue
        if isinstance(ct, DerivedTypeExpr):
            cs = guarded_case_value_or_none(comp.shape, layout.guard)
            c_rk = len(cs.dimensions) if isinstance(cs, ShapeSpec) else 0
            if (
                _find_defined_assign_proc(program, ct.type_id, comp_rank=c_rk) is not None
                or _has_any_comp_defined_assign(program, ct.type_id, seen_next)
            ):
                return True
    return False


def _lower_componentwise_defined_assign(
    program: BoundProgram,
    tid: TypeID,
    lhs: CppExpression,
    rhs: CppExpression,
    int_width: int,
    real_width: int,
    seq: int,
    *,
    rank: int = 0,
    lhs_is_allocatable: bool = False,
    lhs_is_pointer: bool = False,
    rhs_is_scalar_ptr: bool = False,
) -> list[CppStatement]:
    """Emit component-wise assignment invoking defined ASSIGNMENT(=) for matching components."""
    from src.abi.call_lowering import class_descriptor_arg
    from src.hir.semantic_plans import LinkageKind

    rhs_tmp = f"_f2c_rhs_dt_{seq}"
    init_rhs: CppExpression
    if rank == 0 and rhs_is_scalar_ptr:
        init_rhs = CppParenExpr(inner=CppUnaryOp(op="*", operand=CppMethodCall(target=rhs, method="data")))
    elif rank > 0:
        init_rhs = CppMethodCall(target=rhs, method="to_arr", args=[])
    else:
        init_rhs = rhs
    stmts: list[CppStatement] = [
        CppVarDecl(
            name=rhs_tmp,
            type=CppFundamentalType("auto", 0),
            init_expr=init_rhs,
        )
    ]
    rhs_ref = CppVariableRef(name=rhs_tmp)
    comp_loop_counter = 0

    def _emit_struct_assign(
        cur_tid: TypeID,
        cur_lhs: CppExpression,
        cur_rhs: CppExpression,
        target_stmts: list[CppStatement],
    ) -> None:
        nonlocal comp_loop_counter
        layout = program.type_layout(cur_tid)
        for p_gv in layout.parent_types:
            p_tid = guarded_case_value_or_none(p_gv, layout.guard)
            if p_tid is None:
                continue
            p_name = program.single_name_for(p_tid.defining_entity).emitted_name
            p_lhs = CppMemberAccess(target=cur_lhs, member=p_name)
            p_rhs = CppMemberAccess(target=cur_rhs, member=p_name)
            p_proc = _find_defined_assign_proc(program, p_tid)
            if p_proc is not None:
                _emit_proc_assign(p_proc, p_lhs, p_rhs, p_tid, target_stmts)
            elif _has_any_comp_defined_assign(program, p_tid):
                _emit_struct_assign(p_tid, p_lhs, p_rhs, target_stmts)
            else:
                target_stmts.append(CppExprStmt(expr_obj=CppBinaryOp(left=p_lhs, op=" = ", right=p_rhs)))

        comps = [
            comp
            for m_gv in layout.members
            if (comp := guarded_case_value_or_none(m_gv, layout.guard)) is not None
        ]
        comps.sort(key=lambda comp: comp.source_order)
        for comp in comps:
            cname = program.single_name_for(comp.entity).emitted_name
            c_lhs = CppMemberAccess(target=cur_lhs, member=cname)
            c_rhs = CppMemberAccess(target=cur_rhs, member=cname)
            c_type = guarded_case_value_or_none(comp.type, layout.guard)
            c_shape = guarded_case_value_or_none(comp.shape, layout.guard)
            if isinstance(c_type, DerivedTypeExpr):
                c_rk = len(c_shape.dimensions) if isinstance(c_shape, ShapeSpec) else 0
                c_proc = _find_defined_assign_proc(program, c_type.type_id, comp_rank=c_rk)
                c_sub = _has_any_comp_defined_assign(program, c_type.type_id)
                if c_proc is not None or c_sub:
                    if c_rk == 0:
                        if c_proc is not None:
                            _emit_proc_assign(c_proc, c_lhs, c_rhs, c_type.type_id, target_stmts)
                        else:
                            _emit_struct_assign(c_type.type_id, c_lhs, c_rhs, target_stmts)
                        continue
                    if c_proc is not None and not c_proc.is_elemental:
                        _emit_proc_assign(c_proc, c_lhs, c_rhs, c_type.type_id, target_stmts)
                        continue
                    comp_loop_counter += 1
                    ci_var = f"_dc_i_{seq}_{comp_loop_counter}"
                    ci_lhs = CppMethodCall(target=c_lhs, method="flat_elem", args=[CppVariableRef(name=ci_var)])
                    ci_rhs = CppMethodCall(target=c_rhs, method="flat_elem", args=[CppVariableRef(name=ci_var)])
                    ci_body: list[CppStatement] = []
                    if c_proc is not None:
                        _emit_proc_assign(c_proc, ci_lhs, ci_rhs, c_type.type_id, ci_body)
                    else:
                        _emit_struct_assign(c_type.type_id, ci_lhs, ci_rhs, ci_body)
                    target_stmts.append(
                        CppFor(
                            init=f"ptrdiff_t {ci_var} = 0",
                            cond_obj=CppBinaryOp(
                                left=CppVariableRef(name=ci_var),
                                op=" < ",
                                right=CppMethodCall(target=c_lhs, method="size"),
                            ),
                            incr=f"++{ci_var}",
                            body=ci_body,
                        )
                    )
                    continue
            target_stmts.append(CppExprStmt(expr_obj=CppBinaryOp(left=c_lhs, op=" = ", right=c_rhs)))

    def _emit_proc_assign(
        proc: ProcedurePlan,
        a_lhs: CppExpression,
        a_rhs: CppExpression,
        comp_tid: TypeID,
        target_stmts: list[CppStatement],
    ) -> None:
        args_c: list[CppExpression] = []
        for idx, expr_a in enumerate((a_lhs, a_rhs)):
            f_t = guarded_case_value(guarded_case_value(proc.formal_slots[idx], proc.guard).type, proc.guard)
            if isinstance(f_t, DerivedTypeExpr) and f_t.polymorphic:
                comp_cpp = type_expr_to_cpp(DerivedTypeExpr(comp_tid, False, ()), int_width, real_width, program=program)
                args_c.append(class_descriptor_arg(expr_a, int_width, real_width, tagged=True, actual_cpp_type=comp_cpp))
            else:
                args_c.append(CppF2CArg(inner=expr_a, int_width=int_width, real_width=real_width))
        if proc.linkage is LinkageKind.INTERNAL:
            call_e: CppExpression = CppFunctionCall(
                name=program.single_name_for(proc.procedure).emitted_name, args=args_c
            )
        else:
            call_e = CppF2CAbiCall(name="", symbol=proc.fixed_abi_name, args=args_c)
        target_stmts.append(CppExprStmt(expr_obj=call_e))

    if rank == 0:
        if lhs_is_allocatable:
            stmts.append(
                CppIf(
                    cond_obj=CppUnaryOp(op="!", operand=CppMethodCall(target=lhs, method="data")),
                    then_body=[CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="resize"))],
                )
            )
        root_lhs = (
            CppParenExpr(inner=CppUnaryOp(op="*", operand=CppMethodCall(target=lhs, method="data")))
            if (lhs_is_allocatable or lhs_is_pointer)
            else lhs
        )
        _emit_struct_assign(tid, root_lhs, rhs_ref, stmts)
    else:
        if lhs_is_allocatable:
            stmts.append(
                CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="_realloc_like", args=[rhs_ref]))
            )
        da_var = f"_da_i_{seq}"
        da_body: list[CppStatement] = []
        _emit_struct_assign(
            tid,
            CppMethodCall(target=lhs, method="flat_elem", args=[CppVariableRef(name=da_var)]),
            CppMethodCall(target=rhs_ref, method="flat_elem", args=[CppVariableRef(name=da_var)]),
            da_body,
        )
        stmts.append(
            CppFor(
                init=f"ptrdiff_t {da_var} = 0",
                cond_obj=CppBinaryOp(
                    left=CppVariableRef(name=da_var),
                    op=" < ",
                    right=CppMethodCall(target=rhs_ref, method="size"),
                ),
                incr=f"++{da_var}",
                body=da_body,
            )
        )
    return [CppCompound(stmts=stmts)]


def _expand_io_expr_iter(
    program: BoundProgram,
    source_guard: GuardID,
    expr_c: CppExpression,
    tex: TypeExpr | None,
    rk: int,
    *,
    logical_wrapper: Callable[[CppExpression, TypeExpr | None], CppExpression] | None = None,
) -> list[CppExpression]:
    if isinstance(tex, DerivedTypeExpr) and rk > 0 and not tex.polymorphic:
        leaf_paths: list[tuple[str, ...]] = []

        def _collect_leaf_paths(tid: TypeID, prefix: tuple[str, ...]) -> None:
            ly = program.type_layout(tid)
            for pgv in ly.parent_types:
                ptid = guarded_case_value_or_none(pgv, source_guard)
                if ptid is not None:
                    pname = program.single_name_for(ptid.defining_entity).emitted_name
                    _collect_leaf_paths(ptid, (*prefix, pname))
            comps = [
                comp
                for m_gv in ly.members
                if (comp := guarded_case_value_or_none(m_gv, source_guard)) is not None
            ]
            comps.sort(key=lambda comp: comp.source_order)
            for comp in comps:
                cname = program.single_name_for(comp.entity).emitted_name
                c_t = guarded_case_value_or_none(comp.type, source_guard)
                c_s = guarded_case_value_or_none(comp.shape, source_guard)
                c_rk = len(c_s.dimensions) if isinstance(c_s, ShapeSpec) else 0
                c_decl = program.entity(comp.entity).declarations[0] if program.entity(comp.entity).declarations else None
                c_role = guarded_case_value_or_none(c_decl.role, source_guard) if c_decl else None
                if (
                    isinstance(c_t, DerivedTypeExpr)
                    and c_rk == 0
                    and not c_t.polymorphic
                    and not (c_role and (c_role.pointer or c_role.allocatable))
                ):
                    _collect_leaf_paths(c_t.type_id, (*prefix, cname))
                else:
                    leaf_paths.append((*prefix, cname))

        _collect_leaf_paths(tex.type_id, ())
        if leaf_paths:
            accs = [
                CppLiteral(value=f"[&](auto& _e) -> decltype(auto) {{ return (_e.{'.'.join(p)}); }}")
                for p in leaf_paths
            ]
            return [
                CppFunctionCall(
                    name=runtime_name("PART_REF_ROWS"),
                    args=[expr_c, *accs],
                    is_intrinsic=True,
                )
            ]
    if isinstance(tex, DerivedTypeExpr) and rk == 0:
        ly = program.type_layout(tex.type_id)
        out_e: list[CppExpression] = []
        io_comps = [
            comp
            for m_gv in ly.members
            if (comp := guarded_case_value_or_none(m_gv, source_guard)) is not None
        ]
        io_comps.sort(key=lambda comp: comp.source_order)
        for comp in io_comps:
            cname = program.single_name_for(comp.entity).emitted_name
            c_t = guarded_case_value_or_none(comp.type, source_guard)
            c_s = guarded_case_value_or_none(comp.shape, source_guard)
            c_rk = len(c_s.dimensions) if isinstance(c_s, ShapeSpec) else 0
            out_e.extend(_expand_io_expr_iter(
                program, source_guard, CppMemberAccess(target=expr_c, member=cname), c_t, c_rk,
                logical_wrapper=logical_wrapper,
            ))
        return out_e
    if logical_wrapper is not None:
        return [logical_wrapper(expr_c, tex)]
    return [expr_c]


def _expand_nml_pairs_iter(
    program: BoundProgram,
    source_guard: GuardID,
    name_prefix: str,
    expr_c: CppExpression,
    tex: TypeExpr | None,
    rk: int,
) -> list[tuple[str, CppExpression]]:
    if isinstance(tex, DerivedTypeExpr) and rk == 0:
        ly = program.type_layout(tex.type_id)
        out_p: list[tuple[str, CppExpression]] = []
        nml_comps = [
            comp
            for m_gv in ly.members
            if (comp := guarded_case_value_or_none(m_gv, source_guard)) is not None
        ]
        nml_comps.sort(key=lambda comp: comp.source_order)
        for comp in nml_comps:
            cname = program.single_name_for(comp.entity).emitted_name
            c_t = guarded_case_value_or_none(comp.type, source_guard)
            c_s = guarded_case_value_or_none(comp.shape, source_guard)
            c_rk = len(c_s.dimensions) if isinstance(c_s, ShapeSpec) else 0
            out_p.extend(_expand_nml_pairs_iter(
                program, source_guard, f"{name_prefix}%{cname}",
                CppMemberAccess(target=expr_c, member=cname), c_t, c_rk))
        return out_p
    return [(name_prefix, expr_c)]


def _lower_bound_stmt_body(
    program: BoundProgram,
    arena: GuardArena,
    node_id: NodeID,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    active_state: BoundLoweringState,
) -> list[CppStatement]:
    """Lower one executable statement body inside an active stmt_result_temp_scope."""
    bnode = program.node(node_id)
    syntax = bnode.syntax.source
    st = syntax.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""
    stmts: list[CppStatement]

    if tag == "Call":
        from src.lowering.bound_call import lower_bound_call_stmt
        call_plan = program.call_plan_for_node(node_id)
        if call_plan is None:
            from src.intrinsics import BUILTIN_ARG_STRATEGY, BUILTIN_RUNTIME_NAME, FORTRAN_INTRINSIC_TO_C
            from src.lowering.bound_expr import _extract_call_actuals
            called_via_fld = source_single_field(syntax, "called_via")
            if isinstance(called_via_fld, SourceChild):
                recv_expr = lower_bound_expr(
                    program,
                    called_via_fld.node_id,
                    int_width,
                    real_width,
                    local_vars=active_state.local_vars or None,
                    optional_bindings=active_state.optional_bindings,
                    non_ptr_shadows=active_state.non_ptr_shadows,
                )
                member_name = (
                    source_scalar_str(syntax, "base_name").strip().lower()
                    or source_scalar_str(syntax, "name").strip().lower()
                )
                actual_pairs = _extract_call_actuals(syntax)
                call_args_via = [
                    lower_bound_expr(
                        program,
                        nid,
                        int_width,
                        real_width,
                        local_vars=active_state.local_vars or None,
                        optional_bindings=active_state.optional_bindings,
                        non_ptr_shadows=active_state.non_ptr_shadows,
                    )
                    for _kw, nid in actual_pairs
                ]
                recv_type = expr_type_in_domain(program, called_via_fld.node_id)
                via_ptr = isinstance(recv_type, DerivedTypeExpr) and recv_type.polymorphic
                if not via_ptr:
                    recv_bnode = program.node(called_via_fld.node_id)
                    recv_ref = (
                        next((r for r in recv_bnode.records if isinstance(r, ReferenceID)), None)
                        if isinstance(recv_bnode.records, tuple)
                        else None
                    )
                    if recv_ref is not None and program.reference(recv_ref).targets.cases:
                        r_eid = guarded_case_value(program.reference(recv_ref).targets, recv_bnode.source_guard)
                        r_decls = program.entity(r_eid).declarations
                        if r_decls and r_decls[0].role.cases:
                            r_role = guarded_case_value(r_decls[0].role, recv_bnode.source_guard)
                            via_ptr = bool(r_role.allocatable or r_role.pointer)
                cv_src = program.node(called_via_fld.node_id).syntax.source
                cv_tag = str(cv_src.node_id.structural_path[1]) if len(cv_src.node_id.structural_path) > 1 else ""
                if (
                    cv_tag in ("MemberAccess", "MemberArrayRef")
                    and source_scalar_str(cv_src, "member").strip().lower() == member_name
                ):
                    fn_acc = recv_expr.render()
                else:
                    fn_acc = CppMemberAccess(target=recv_expr, member=member_name, via_pointer=via_ptr).render()
                sig_args = ", ".join(["void*"] * len(call_args_via))
                stmts = [
                    CppExprStmt(
                        expr_obj=CppFunctionCall(
                            name=f"reinterpret_cast<void(*)({sig_args})>({fn_acc})",
                            args=[CppF2CArg(inner=a, int_width=int_width, real_width=real_width) for a in call_args_via],
                        )
                    )
                ]
                fn_name = ""
            else:
                fn_name = source_scalar_str(syntax, "name").strip().upper()
            if not fn_name:
                pass
            elif fn_name in FORTRAN_INTRINSIC_TO_C or fn_name.lower() in BUILTIN_ARG_STRATEGY or fn_name.lower() in BUILTIN_RUNTIME_NAME:
                actual_pairs = _extract_call_actuals(syntax)
                actual_nodes = [nid for _kw, nid in actual_pairs]
                call_args: list[CppExpression] = [
                    lower_bound_expr(
                        program, nid, int_width, real_width,
                        local_vars=active_state.local_vars or None,
                        optional_bindings=active_state.optional_bindings,
                    )
                    for nid in actual_nodes
                ]
                strat = BUILTIN_ARG_STRATEGY.get(fn_name.lower())
                if strat == "passthrough_zero" and not call_args:
                    call_args = [CppLiteral(value="0", lit_type="INTEGER")]
                elif strat == "addr_for_scalar":
                    call_args = [
                        (
                            CppMethodCall(target=a, method="data")
                            if expr_rank_in_domain(program, nid) > 0
                            else CppUnaryOp(op="&", operand=a)
                        )
                        for nid, a in zip(actual_nodes, call_args)
                    ]
                elif strat == "poly_move_alloc" and len(actual_nodes) == 2:
                    from src.abi.names import class_move_alloc_fn_name, poly_move_alloc_fn_name
                    from src.type_mapping import poly_tag_for_cpp_type
                    from_nid, to_nid = actual_nodes
                    from_t = expr_type_in_domain(program, from_nid)
                    to_t = expr_type_in_domain(program, to_nid)
                    from_is_poly = isinstance(from_t, UnlimitedPolymorphicTypeExpr) or (
                        isinstance(from_t, DerivedTypeExpr) and from_t.polymorphic
                    )
                    if isinstance(to_t, DerivedTypeExpr) and to_t.polymorphic:
                        callee_c = class_move_alloc_fn_name()
                        if not from_is_poly and from_t is not None:
                            from_cpp = type_expr_to_cpp(from_t, int_width, real_width, program=program)
                            from_tag = poly_tag_for_cpp_type(from_cpp)
                            if from_tag is not None:
                                call_args = [call_args[0], call_args[1], CppLiteral(value=from_tag[0])]
                    elif isinstance(to_t, UnlimitedPolymorphicTypeExpr):
                        callee_c = poly_move_alloc_fn_name()
                        if not from_is_poly and from_t is not None:
                            from_cpp = type_expr_to_cpp(from_t, int_width, real_width, program=program)
                            from_tag = poly_tag_for_cpp_type(from_cpp)
                            if from_tag is not None:
                                call_args = [call_args[0], call_args[1], CppLiteral(value=from_tag[0])]
                    else:
                        callee_c = BUILTIN_RUNTIME_NAME.get(fn_name.lower()) or runtime_name(fn_name, int_width, real_width)
                elif strat == "deref_array":
                    callee_c = BUILTIN_RUNTIME_NAME.get(fn_name.lower()) or runtime_name(fn_name, int_width, real_width)
                    call_args = [
                        (
                            CppMethodCall(target=a, method="data")
                            if expr_rank_in_domain(program, nid) > 0
                            else a
                        )
                        for nid, a in zip(actual_nodes, call_args)
                    ]
                else:
                    callee_c = BUILTIN_RUNTIME_NAME.get(fn_name.lower()) or runtime_name(fn_name, int_width, real_width)
                stmts = [
                    CppExprStmt(
                        expr_obj=CppFunctionCall(
                            name=callee_c,
                            args=call_args,
                            is_intrinsic=True,
                        )
                    )
                ]
            else:
                raise ValueError("CALL statement has no sealed call plan")
        else:
            stmts = lower_bound_call_stmt(program, arena, node_id, call_plan,
                                          int_width, real_width, active_state)

    elif tag == "Assignment":
        assign_plan = program.call_plan_for_node(node_id)
        if assign_plan is not None:
            from src.lowering.bound_call import lower_bound_call_stmt
            stmts = lower_bound_call_stmt(
                program, arena, node_id, assign_plan, int_width, real_width, active_state
            )
        else:
            tgt = source_single_field(syntax, "target")
            val = source_single_field(syntax, "value")
            assert isinstance(tgt, SourceChild) and isinstance(val, SourceChild)
            tgt_syn_raw = program.node(tgt.node_id).syntax.source
            tgt_sp_raw = tgt_syn_raw.node_id.structural_path
            tgt_tag_raw = str(tgt_sp_raw[1]) if len(tgt_sp_raw) > 1 else ""
            if source_scalar_bool(syntax, "is_assign_stmt", False):
                assign_var = source_scalar_str(tgt_syn_raw, "name").strip().lower()
                rhs_assign = lower_bound_expr(
                    program,
                    val.node_id,
                    int_width,
                    real_width,
                    local_vars=active_state.local_vars or None,
                    optional_bindings=active_state.optional_bindings,
                )
                stmts = [
                    CppExprStmt(
                        expr_obj=CppBinaryOp(
                            left=CppVariableRef(name=f"_f2c_assign_{assign_var}"),
                            op=" = ",
                            right=rhs_assign,
                        )
                    )
                ]
            elif tgt_tag_raw == "SubstringRef":
                from src.hir.semantic_builder import source_substring_parts
                sp_parts = source_substring_parts(tgt_syn_raw)
                if sp_parts is not None and sp_parts[1] is not None and expr_rank_in_domain(program, sp_parts[1]) > 0:
                    _bn, base_tid, lo_nid, hi_nid = sp_parts
                    sec_e = lower_bound_expr(
                        program,
                        base_tid,
                        int_width,
                        real_width,
                        local_vars=active_state.local_vars or None,
                        is_lhs=True,
                        optional_bindings=active_state.optional_bindings,
                        non_ptr_shadows=active_state.non_ptr_shadows,
                    )
                    lo_e = (
                        lower_bound_expr(program, lo_nid, int_width, real_width, local_vars=active_state.local_vars or None, optional_bindings=active_state.optional_bindings)
                        if lo_nid is not None
                        else CppLiteral(value="1", lit_type="INTEGER")
                    )
                    hi_e = (
                        lower_bound_expr(program, hi_nid, int_width, real_width, local_vars=active_state.local_vars or None, optional_bindings=active_state.optional_bindings)
                        if hi_nid is not None
                        else CppLiteral(value="-1", lit_type="INTEGER")
                    )
                    rhs_es = lower_bound_expr(
                        program,
                        val.node_id,
                        int_width,
                        real_width,
                        local_vars=active_state.local_vars or None,
                        optional_bindings=active_state.optional_bindings,
                        non_ptr_shadows=active_state.non_ptr_shadows,
                    )
                    stmts = [
                        CppExprStmt(
                            expr_obj=CppFunctionCall(
                                name=runtime_name("ELEM_SUBSTR_WRITE", int_width, real_width),
                                args=[sec_e, lo_e, hi_e, rhs_es],
                                is_intrinsic=True,
                            )
                        )
                    ]
                else:
                    stmts = []
            else:
                stmts = []
            if not stmts:
                lhs = lower_bound_expr(
                    program,
                    tgt.node_id,
                    int_width,
                    real_width,
                    local_vars=active_state.local_vars or None,
                    is_lhs=True,
                    optional_bindings=active_state.optional_bindings,
                    non_ptr_shadows=active_state.non_ptr_shadows,
                )
                rhs = lower_bound_expr(
                    program,
                    val.node_id,
                    int_width,
                    real_width,
                    local_vars=active_state.local_vars or None,
                    optional_bindings=active_state.optional_bindings,
                    non_ptr_shadows=active_state.non_ptr_shadows,
                )
                if isinstance(lhs, CppSubstringRef):
                    lo_w = lhs.lo if lhs.lo is not None else CppLiteral(value="1", lit_type="INTEGER")
                    len_target: CppExpression = (
                        CppFortranArrayRef(
                            name=lhs.name,
                            safe_name=lhs.safe_name,
                            indices=lhs.indices,
                            module_name=lhs.module_name,
                        )
                        if lhs.indices
                        else CppVariableRef(
                            name=lhs.name,
                            safe_name=lhs.safe_name,
                            module_name=lhs.module_name,
                        )
                    )
                    hi_w = (
                        lhs.hi
                        if lhs.hi is not None
                        else CppFunctionCall(
                            name="static_cast<int>",
                            args=[CppMethodCall(target=len_target, method="len")],
                            is_intrinsic=True,
                        )
                    )
                    stmts = [
                        CppExprStmt(
                            expr_obj=CppSubstringWrite(
                                name=lhs.name,
                                safe_name=lhs.safe_name,
                                module_name=lhs.module_name,
                                lo=lo_w,
                                hi=hi_w,
                                value=rhs,
                                indices=list(lhs.indices),
                                fortran_style_indices=lhs.fortran_style_indices,
                                flat_0based_indices=lhs.flat_0based_indices,
                                elem_form=lhs.elem_form,
                                raw_array_elem=lhs.raw_array_elem,
                                raw_array_lb=lhs.raw_array_lb,
                            )
                        )
                    ]
                elif (
                    isinstance(lhs, CppMethodCall)
                    and lhs.method in ("substr", "substr_from")
                    and lhs.args
                ):
                    lo_w = lhs.args[0]
                    hi_w = (
                        lhs.args[1]
                        if lhs.method == "substr" and len(lhs.args) >= 2
                        else CppFunctionCall(
                            name="static_cast<int>",
                            args=[CppMethodCall(target=lhs.target, method="len")],
                            is_intrinsic=True,
                        )
                    )
                    stmts = [
                        CppExprStmt(
                            expr_obj=CppMethodCall(
                                target=lhs.target,
                                method="write_substr",
                                args=[lo_w, hi_w, rhs],
                            )
                        )
                    ]
                else:
                    lt_a = expr_type_in_domain(program, tgt.node_id)
                    rt_a = expr_type_in_domain(program, val.node_id)
                    lr_a = expr_rank_in_domain(program, tgt.node_id)
                    rr_a = expr_rank_in_domain(program, val.node_id)
                    if (
                        isinstance(lt_a, IntrinsicTypeExpr)
                        and lt_a.category is not IntrinsicCategory.CHARACTER
                    ):
                        val_syn = program.node(val.node_id).syntax.source
                        val_st = val_syn.node_id.structural_path
                        val_tag = str(val_st[1]) if len(val_st) > 1 else ""
                        val_lit_t = source_scalar_str(val_syn, "lit_type").strip().upper()
                        if val_tag == "Literal" and val_lit_t == "HOLLERITH":
                            from src.cpp_ir.emitter import emit_type
                            from src.lowering.bound_expr import lower_hollerith_expr
                            raw_hv = source_single_field(val_syn, "value")
                            raw_hs = raw_hv.value if isinstance(raw_hv, SourceScalarValue) else ""
                            tcpp = emit_type(type_expr_to_cpp(lt_a, int_width, real_width, program=program))
                            rhs = lower_hollerith_expr(raw_hs, tcpp)
                    def _expr_descriptor_flags(nid_d: NodeID) -> tuple[bool, bool]:
                        bn_d = program.node(nid_d)
                        syn_d = bn_d.syntax.source
                        tag_d = str(syn_d.node_id.structural_path[1]) if len(syn_d.node_id.structural_path) > 1 else ""
                        t_eid: EntityID | None = None
                        if tag_d == "Identifier":
                            r_id = next((r for r in bn_d.records if isinstance(r, ReferenceID)), None) if isinstance(bn_d.records, tuple) else None
                            if r_id is not None and program.reference(r_id).targets.cases:
                                t_eid = guarded_case_value(program.reference(r_id).targets, bnode.source_guard)
                        elif tag_d in ("MemberAccess", "MemberArrayRef"):
                            t_eid = _member_component_entity(program, syn_d, bn_d.source_guard)
                        elif tag_d == "FunctionCall":
                            cp_d = program.call_plan_for_node(nid_d)
                            if cp_d is not None and cp_d.variant.cases:
                                cv_d = guarded_case_value(cp_d.variant, bnode.source_guard)
                                if hasattr(cv_d.result, "entity") and isinstance(cv_d.result.entity, EntityID):
                                    t_eid = cv_d.result.entity
                        if t_eid is not None and program.has_entity(t_eid):
                            decls_d = program.entity(t_eid).declarations
                            if decls_d:
                                r_d = guarded_case_value_or_none(decls_d[0].role, bnode.source_guard)
                                if r_d is not None:
                                    return r_d.allocatable, r_d.pointer
                        return False, False

                    l_alloc_da, l_ptr_da = _expr_descriptor_flags(tgt.node_id)
                    from src.lowering.bound_final import (
                        emit_finalize_and_dealloc_subcomponents,
                        emit_finalize_object,
                        has_finalizable_subcomp,
                        is_finalizable_type,
                    )
                    is_poly_lhs_f = isinstance(lt_a, UnlimitedPolymorphicTypeExpr) or (
                        isinstance(lt_a, DerivedTypeExpr) and lt_a.polymorphic
                    )
                    need_lhs_obj_fin = not l_ptr_da and (
                        is_poly_lhs_f
                        or (isinstance(lt_a, DerivedTypeExpr) and is_finalizable_type(program, lt_a.type_id))
                    )
                    need_lhs_sub_fin = (
                        not l_ptr_da
                        and isinstance(lt_a, DerivedTypeExpr)
                        and not lt_a.polymorphic
                        and has_finalizable_subcomp(program, lt_a.type_id)
                    )
                    lhs_fin_pre: list[CppStatement] = []
                    poly_rhs_clone_tmp: str | None = None
                    if need_lhs_obj_fin or need_lhs_sub_fin:
                        if rr_a > 0:
                            val_bnode_f = program.node(val.node_id)
                            val_sp_f = val_bnode_f.syntax.source.node_id.structural_path
                            val_tag_f = str(val_sp_f[1]) if len(val_sp_f) > 1 else ""
                            is_poly_rhs_f = (
                                (
                                    isinstance(rt_a, UnlimitedPolymorphicTypeExpr)
                                    or (isinstance(rt_a, DerivedTypeExpr) and rt_a.polymorphic)
                                )
                                and val_tag_f != "ArrayConstructor"
                                and (val_tag_f != "FunctionCall" or program.call_plan_for_node(val.node_id) is not None)
                            )
                            active_state.call_temp_counter += 1
                            rtmp_n = f"_f2c_asgn_rhs_{active_state.call_temp_counter}"
                            lhs_fin_pre.append(
                                CppVarDecl(
                                    name=rtmp_n,
                                    type=CppFundamentalType("auto", 0),
                                    init_expr=CppMethodCall(
                                        target=rhs,
                                        method="clone" if is_poly_rhs_f else "to_arr",
                                        args=[],
                                    ),
                                )
                            )
                            if is_poly_rhs_f:
                                poly_rhs_clone_tmp = rtmp_n
                            rhs = CppVariableRef(name=rtmp_n)
                        elif not isinstance(rhs, (CppLiteral, CppInitializerList)):
                            active_state.call_temp_counter += 1
                            rtmp_n = f"_f2c_asgn_rhs_{active_state.call_temp_counter}"
                            lhs_fin_pre.append(
                                CppVarDecl(name=rtmp_n, type=CppFundamentalType("auto", 0), init_expr=rhs)
                            )
                            rhs = CppVariableRef(name=rtmp_n)
                        fin_body_a: list[CppStatement] = []
                        if need_lhs_obj_fin and lt_a is not None:
                            fin_body_a.extend(
                                emit_finalize_object(
                                    program,
                                    lhs,
                                    lt_a,
                                    lr_a,
                                    is_alloc=l_alloc_da,
                                    is_poly=is_poly_lhs_f,
                                    expr_is_abi_desc=False,
                                    expr_is_poly_scalar_desc=(lr_a == 0 and is_poly_lhs_f),
                                    int_width=int_width,
                                    real_width=real_width,
                                    counter=active_state.res_tmp_counter,
                                )
                            )
                        if need_lhs_sub_fin and isinstance(lt_a, DerivedTypeExpr):
                            fin_body_a.extend(
                                emit_finalize_and_dealloc_subcomponents(
                                    program,
                                    lhs,
                                    lt_a.type_id,
                                    lr_a,
                                    is_alloc_outer=(l_alloc_da and lr_a == 0),
                                    int_width=int_width,
                                    real_width=real_width,
                                    counter=active_state.res_tmp_counter,
                                )
                            )
                        if fin_body_a:
                            if l_alloc_da:
                                lhs_fin_pre.append(
                                    CppIf(
                                        cond_obj=CppFunctionCall(
                                            name=runtime_name("ALLOCATED"), args=[lhs], is_intrinsic=True
                                        ),
                                        then_body=fin_body_a,
                                    )
                                )
                            else:
                                lhs_fin_pre.extend(fin_body_a)

                    if (
                        isinstance(lt_a, DerivedTypeExpr)
                        and isinstance(rt_a, DerivedTypeExpr)
                        and lt_a.type_id == rt_a.type_id
                        and not lt_a.polymorphic
                        and (lr_a == rr_a or (lr_a > 0 and rr_a == 0))
                        and lr_a == rr_a
                        and _has_any_comp_defined_assign(program, lt_a.type_id)
                    ):
                        r_alloc_da, r_ptr_da = _expr_descriptor_flags(val.node_id)
                        active_state.where_tmp_counter += 1
                        stmts = _lower_componentwise_defined_assign(
                            program, lt_a.type_id, lhs, rhs, int_width, real_width, active_state.where_tmp_counter,
                            rank=lr_a,
                            lhs_is_allocatable=l_alloc_da,
                            lhs_is_pointer=l_ptr_da,
                            rhs_is_scalar_ptr=(r_alloc_da or r_ptr_da),
                        )
                        if lhs_fin_pre:
                            stmts = [*lhs_fin_pre, *stmts]
                        if poly_rhs_clone_tmp is not None:
                            stmts.append(
                                CppExprStmt(
                                    expr_obj=CppMethodCall(
                                        target=CppVariableRef(name=poly_rhs_clone_tmp),
                                        method="deallocate",
                                        args=[],
                                    )
                                )
                            )
                    else:

                        if isinstance(lt_a, UnlimitedPolymorphicTypeExpr) and lr_a == 0:
                            if isinstance(rt_a, UnlimitedPolymorphicTypeExpr):
                                stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                            elif isinstance(rt_a, DerivedTypeExpr) and rt_a.polymorphic:
                                stmts = [
                                    CppExprStmt(
                                        expr_obj=CppMethodCall(
                                            target=lhs,
                                            method="assign_tagged",
                                            args=[
                                                CppMethodCall(target=rhs, method="ptr", args=[]),
                                                CppMemberAccess(target=rhs, member="type_info"),
                                                CppLiteral(value="0"),
                                            ],
                                        )
                                    )
                                ]
                            else:
                                from src.type_mapping import poly_tag_for_cpp_type
                                rhs_cpp_a = type_expr_to_cpp(rt_a, int_width, real_width, program=program) if rt_a is not None else None
                                rhs_tag_a = poly_tag_for_cpp_type(rhs_cpp_a) if rhs_cpp_a is not None else None
                                if rhs_tag_a is not None:
                                    stmts = [
                                        CppExprStmt(
                                            expr_obj=CppMethodCall(
                                                target=lhs,
                                                method="assign_value",
                                                args=[rhs, CppLiteral(value=rhs_tag_a[0])],
                                            )
                                        )
                                    ]
                                else:
                                    stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                        elif (
                            isinstance(lt_a, UnlimitedPolymorphicTypeExpr)
                            or (isinstance(lt_a, DerivedTypeExpr) and lt_a.polymorphic)
                        ) and lr_a > 0:
                            from src.type_mapping import poly_tag_for_cpp_type

                            rhs_cpp_a = type_expr_to_cpp(rt_a, int_width, real_width, program=program) if rt_a is not None else None
                            rhs_tag_a = poly_tag_for_cpp_type(rhs_cpp_a) if rhs_cpp_a is not None else None
                            rhs_is_poly = isinstance(rt_a, UnlimitedPolymorphicTypeExpr) or (
                                isinstance(rt_a, DerivedTypeExpr) and rt_a.polymorphic
                            )
                            if rr_a == 0:
                                if isinstance(lt_a, DerivedTypeExpr) and lt_a.polymorphic:
                                    if isinstance(rt_a, DerivedTypeExpr) and rt_a.polymorphic:
                                        stmts = [
                                            CppExprStmt(
                                                expr_obj=CppMethodCall(target=lhs, method="assign_scalar_class", args=[rhs])
                                            )
                                        ]
                                    elif rhs_tag_a is not None:
                                        stmts = [
                                            CppExprStmt(
                                                expr_obj=CppMethodCall(
                                                    target=lhs,
                                                    method="assign_scalar",
                                                    args=[rhs, CppLiteral(value=rhs_tag_a[0])],
                                                )
                                            )
                                        ]
                                    else:
                                        stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                                else:
                                    stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                            elif rhs_is_poly:
                                if (
                                    isinstance(lt_a, DerivedTypeExpr)
                                    and isinstance(rt_a, DerivedTypeExpr)
                                    and lt_a.type_id != rt_a.type_id
                                ):
                                    stmts = [
                                        CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="assign_poly", args=[rhs]))
                                    ]
                                else:
                                    stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                            elif rhs_tag_a is not None:
                                stmts = [
                                    CppExprStmt(
                                        expr_obj=CppMethodCall(
                                            target=lhs,
                                            method="assign_from",
                                            args=[rhs, CppLiteral(value=rhs_tag_a[0])],
                                        )
                                    )
                                ]
                            else:
                                stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                        else:
                            stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                        if lhs_fin_pre:
                            stmts = [*lhs_fin_pre, *stmts]
                        if poly_rhs_clone_tmp is not None:
                            stmts.append(
                                CppExprStmt(
                                    expr_obj=CppMethodCall(
                                        target=CppVariableRef(name=poly_rhs_clone_tmp),
                                        method="deallocate",
                                        args=[],
                                    )
                                )
                            )

    elif tag == "IoStatement":
        from src.hir.semantic_plans import IOPlan

        plan_id = next(
            (rec for rec in bnode.records if isinstance(rec, PlanID)),
            None,
        ) if isinstance(bnode.records, tuple) else None
        io_plan: IOPlan | None = None
        if plan_id is not None:
            op_rec = program.operation(plan_id)
            if isinstance(op_rec, IOPlan):
                io_plan = op_rec
        io_type = (io_plan.io_type if io_plan is not None and io_plan.io_type else source_scalar_str(syntax, "io_type")).strip().upper()

        def _io_spec_expr(fld_name: str) -> CppExpression | None:
            fv = source_single_field(syntax, fld_name)
            if isinstance(fv, SourceChild):
                return lower_bound_expr(
                    program, fv.node_id, int_width, real_width,
                    local_vars=active_state.local_vars or None,
                    optional_bindings=active_state.optional_bindings,
                    non_ptr_shadows=active_state.non_ptr_shadows,
                )
            return None

        def _io_spec_var_name(fld_name: str) -> str:
            fv = source_single_field(syntax, fld_name)
            if isinstance(fv, SourceChild):
                return lower_bound_expr(
                    program, fv.node_id, int_width, real_width,
                    local_vars=active_state.local_vars or None,
                    optional_bindings=active_state.optional_bindings,
                    non_ptr_shadows=active_state.non_ptr_shadows,
                ).render()
            return source_scalar_str(syntax, fld_name).strip().lower()

        def _io_unit_str(default_unit: str) -> str:
            uf = source_single_field(syntax, "unit")
            if isinstance(uf, SourceChild):
                return lower_bound_expr(
                    program, uf.node_id, int_width, real_width,
                    local_vars=active_state.local_vars or None,
                    optional_bindings=active_state.optional_bindings,
                    non_ptr_shadows=active_state.non_ptr_shadows,
                ).render()
            if isinstance(uf, SourceScalarValue) and isinstance(uf.value, int) and not isinstance(uf.value, bool):
                return str(uf.value)
            ru = "*" if io_type == "PRINT" else source_scalar_str(syntax, "unit", default_unit).strip()
            if ru in ("", "*"):
                return default_unit
            return ru

        iostat_e = _io_spec_expr("iostat_var")
        iostat_val: str | CppExpression = iostat_e if iostat_e is not None else source_scalar_str(syntax, "iostat_var").strip().lower()
        iomsg_e = _io_spec_expr("iomsg_var")
        iomsg_val: str | CppExpression = iomsg_e if iomsg_e is not None else source_scalar_str(syntax, "iomsg_var").strip().lower()
        err_lbl = source_scalar_int(syntax, "err_label", 0) or None
        end_lbl = source_scalar_int(syntax, "end_label", 0) or None
        eor_lbl = source_scalar_int(syntax, "eor_label", 0) or None

        if io_type == "OPEN":
            nu_var = ""
            for fld in syntax.fields:
                for sub in fld.items:
                    if isinstance(sub, SourceMappingValue):
                        for me in sub.entries:
                            if me.key == "newunit" and isinstance(me.value, SourceScalarValue) and isinstance(me.value.value, str):
                                nu_var = me.value.value.strip().lower()
            stmts = [
                CppOpenStmt(
                    unit=_io_unit_str("6") if not nu_var else "",
                    file=source_scalar_str(syntax, "file"),
                    file_expr=_io_spec_expr("file"),
                    status=source_scalar_str(syntax, "status"),
                    status_expr=_io_spec_expr("status"),
                    access=source_scalar_str(syntax, "access"),
                    access_expr=_io_spec_expr("access"),
                    form=source_scalar_str(syntax, "form"),
                    form_expr=_io_spec_expr("form"),
                    recl=_io_spec_var_name("recl") or None,
                    action=source_scalar_str(syntax, "action"),
                    action_expr=_io_spec_expr("action"),
                    position=source_scalar_str(syntax, "position"),
                    position_expr=_io_spec_expr("position"),
                    delim=source_scalar_str(syntax, "delim"),
                    delim_expr=_io_spec_expr("delim"),
                    sign=source_scalar_str(syntax, "sign"),
                    sign_expr=_io_spec_expr("sign"),
                    pad=source_scalar_str(syntax, "pad"),
                    pad_expr=_io_spec_expr("pad"),
                    blank=source_scalar_str(syntax, "blank"),
                    blank_expr=_io_spec_expr("blank"),
                    iostat_var=iostat_val,
                    newunit_var=nu_var,
                    err_label=err_lbl,
                )
            ]
        elif io_type == "CLOSE":
            stmts = [
                CppCloseStmt(
                    unit=_io_unit_str("6"),
                    status=source_scalar_str(syntax, "status"),
                    status_expr=_io_spec_expr("status"),
                    iostat_var=iostat_val,
                    err_label=err_lbl,
                )
            ]
        elif io_type == "REWIND":
            stmts = [
                CppRewindStmt(
                    unit=_io_unit_str("6"),
                    err_label=err_lbl,
                    iostat_var=iostat_val,
                    iomsg_var=iomsg_val if isinstance(iomsg_val, str) else iomsg_val.render(),
                )
            ]
        elif io_type == "BACKSPACE":
            stmts = [
                CppBackspaceStmt(
                    unit=_io_unit_str("6"),
                    err_label=err_lbl,
                    iostat_var=iostat_val,
                    iomsg_var=iomsg_val if isinstance(iomsg_val, str) else iomsg_val.render(),
                )
            ]
        elif io_type == "ENDFILE":
            stmts = [
                CppEndfileStmt(
                    unit=_io_unit_str("6"),
                    err_label=err_lbl,
                    iostat_var=iostat_val,
                    iomsg_var=iomsg_val if isinstance(iomsg_val, str) else iomsg_val.render(),
                )
            ]
        elif io_type == "FLUSH":
            u_s = _io_unit_str("6")
            stmts = [
                CppExprStmt(
                    expr_obj=CppFunctionCall(
                        name=runtime_name("flush"),
                        args=[CppLiteral(value=u_s, lit_type="OTHER")],
                        is_intrinsic=True,
                    )
                )
            ]
            if iostat_e is not None:
                stmts.append(CppExprStmt(expr_obj=CppBinaryOp(left=iostat_e, op=" = ", right=CppLiteral(value="0", lit_type="INTEGER"))))
            elif isinstance(iostat_val, str) and iostat_val:
                stmts.append(CppExprStmt(expr_obj=CppBinaryOp(left=CppVariableRef(name=iostat_val), op=" = ", right=CppLiteral(value="0", lit_type="INTEGER"))))
        elif io_type == "INQUIRE":
            iol_target_str = _io_spec_var_name("iolength_expr")
            if iol_target_str:
                iol_items = [
                    lower_bound_expr(
                        program, it.node_id, int_width, real_width,
                        local_vars=active_state.local_vars or None,
                        in_io_list=True,
                        optional_bindings=active_state.optional_bindings,
                    )
                    for it in source_field(syntax, "io_list")
                    if isinstance(it, SourceChild)
                ]
                iol_terms = [
                    CppStaticCast(
                        target_type="int",
                        inner=CppFunctionCall(name="sizeof", args=[it_e], is_intrinsic=True),
                    )
                    for it_e in iol_items
                ]
                iol_len_expr: CppExpression = (
                    iol_terms[0] if len(iol_terms) == 1 else
                    CppLiteral(value="0", lit_type="INTEGER") if not iol_terms else
                    CppBinaryOp(
                        left=iol_terms[0],
                        op=" + ",
                        right=CppLiteral(
                            value=" + ".join(t.render() for t in iol_terms[1:]),
                            lit_type="OTHER",
                        ),
                    )
                )
                stmts = [CppIolengthStmt(target=iol_target_str, length=iol_len_expr, int_width=int_width)]
            else:
                stmts = [
                    CppInquireStmt(
                        unit=_io_unit_str(""),
                        file=source_scalar_str(syntax, "file"),
                        file_expr=_io_spec_expr("file"),
                        exist_var=_io_spec_var_name("exist_var"),
                        opened_var=_io_spec_var_name("opened_var"),
                        named_var=_io_spec_var_name("named_var"),
                        number_var=_io_spec_var_name("number_var"),
                        recl_var=_io_spec_var_name("recl_var"),
                        nextrec_var=_io_spec_var_name("nextrec_var"),
                        pos_var=_io_spec_var_name("pos_var"),
                        size_var=_io_spec_var_name("size_var"),
                        name_var=_io_spec_var_name("name_var"),
                        sequential_var=_io_spec_var_name("sequential_var"),
                        direct_var=_io_spec_var_name("direct_var"),
                        access_var=_io_spec_var_name("access_var"),
                        blank_var=_io_spec_var_name("blank_var"),
                        formatted_var=_io_spec_var_name("formatted_var"),
                        form_var=_io_spec_var_name("form_var"),
                        action_var=_io_spec_var_name("action_var"),
                        position_var=_io_spec_var_name("position_var"),
                        delim_var=_io_spec_var_name("delim_var"),
                        pad_var=_io_spec_var_name("pad_var"),
                        unformatted_var=_io_spec_var_name("unformatted_var"),
                        stream_var=_io_spec_var_name("stream_var"),
                        err_label=err_lbl,
                        iostat_var=iostat_val,
                    )
                ]
        else:
            default_u = "5" if io_type == "READ" else "6"
            cpp_unit = _io_unit_str(default_u)
            fmt_expr_f = source_single_field(syntax, "fmt_expr")
            fmt_expr_c: CppExpression | None = None
            fmt_expr_is_char = True
            fmt_expr_is_array = False
            if isinstance(fmt_expr_f, SourceChild):
                fmt_expr_c = lower_bound_expr(
                    program, fmt_expr_f.node_id, int_width, real_width,
                    local_vars=active_state.local_vars or None,
                    optional_bindings=active_state.optional_bindings,
                )
                ft = expr_type_in_domain(program, fmt_expr_f.node_id)
                fmt_expr_is_char = isinstance(ft, IntrinsicTypeExpr) and ft.category is IntrinsicCategory.CHARACTER
                fmt_expr_is_array = expr_rank_in_domain(program, fmt_expr_f.node_id) > 0
            raw_fmt = source_scalar_str(syntax, "fmt", "").strip()
            if io_plan is not None and io_plan.resolved_format_text:
                cpp_fmt = _fortran_fmt_to_cpp(io_plan.resolved_format_text)
            elif raw_fmt == "*":
                cpp_fmt = "*"
            elif raw_fmt:
                cpp_fmt = _fortran_fmt_to_cpp(raw_fmt)
            else:
                cpp_fmt = "*"

            nml_group = source_scalar_str(syntax, "nml_group").strip().lower()
            internal_file_name: str | None = None
            internal_file_array = False
            internal_file_lo: int | CppExpression | None = None
            internal_file_hi: int | CppExpression | None = None
            is_std_unit = False
            ifile_f = source_single_field(syntax, "internal_file")
            if isinstance(ifile_f, SourceChild):
                ifile_e = lower_bound_expr(
                    program, ifile_f.node_id, int_width, real_width,
                    local_vars=active_state.local_vars or None,
                    optional_bindings=active_state.optional_bindings,
                )
                ifile_t = expr_type_in_domain(program, ifile_f.node_id)
                if isinstance(ifile_t, IntrinsicTypeExpr) and ifile_t.category is IntrinsicCategory.CHARACTER:
                    if isinstance(ifile_e, CppSubstringRef):
                        if io_type == "READ":
                            internal_file_name = ifile_e.render()
                        else:
                            internal_file_name = ifile_e.name
                            internal_file_lo = ifile_e.lo
                            internal_file_hi = ifile_e.hi
                    else:
                        internal_file_name = ifile_e.render()
                        internal_file_array = expr_rank_in_domain(program, ifile_f.node_id) > 0
                else:
                    cpp_unit = ifile_e.render()
            elif source_scalar_str(syntax, "internal_file"):
                internal_file_name = source_scalar_str(syntax, "internal_file").strip().lower()
            else:
                uf_chk = source_single_field(syntax, "unit")
                if isinstance(uf_chk, SourceScalarValue):
                    if isinstance(uf_chk.value, int):
                        is_std_unit = uf_chk.value in (5, 6)
                    elif isinstance(uf_chk.value, str):
                        is_std_unit = uf_chk.value.strip() in ("", "*", "5", "6")
                else:
                    is_std_unit = default_u in ("5", "6")

            is_unformatted = (
                io_type in ("WRITE", "READ")
                and not nml_group
                and fmt_expr_c is None
                and (io_plan is None or not io_plan.resolved_format_text)
                and raw_fmt == ""
                and not is_std_unit
                and internal_file_name is None
            )

            _expand_nml_pairs = lambda name_prefix, expr_c, tex, rk: _expand_nml_pairs_iter(program, bnode.source_guard, name_prefix, expr_c, tex, rk)  # noqa: E731

            nml_pairs: list[tuple[str, CppExpression]] = []
            if io_plan is not None and io_plan.namelist_entities:
                for ent_gv in io_plan.namelist_entities:
                    neid = guarded_case_value_or_none(ent_gv, bnode.source_guard)
                    if neid is None:
                        continue
                    nname = program.single_name_for(neid).emitted_name
                    n_decl = program.entity(neid).declarations[0] if program.entity(neid).declarations else None
                    n_t = guarded_case_value_or_none(n_decl.type, bnode.source_guard) if n_decl else None
                    n_s = guarded_case_value_or_none(n_decl.shape, bnode.source_guard) if n_decl else None
                    n_rk = len(n_s.dimensions) if isinstance(n_s, ShapeSpec) else 0
                    nml_pairs.extend(_expand_nml_pairs(nname, CppVariableRef(name=nname), n_t, n_rk))

            is_read_io = io_type == "READ"
            logical_io_tag = (
                ("all" if internal_file_name is not None else "aliased")
                if (not is_read_io and cpp_fmt == "*" and fmt_expr_c is None and not is_unformatted)
                else ""
            )
            def _wrap_io_logical(exp_e: CppExpression, tex_e: TypeExpr | None) -> CppExpression:
                if (
                    logical_io_tag
                    and isinstance(tex_e, IntrinsicTypeExpr)
                    and tex_e.category is IntrinsicCategory.LOGICAL
                    and (
                        logical_io_tag == "all"
                        or is_aliased_logical_cpp_type(
                            type_expr_to_cpp(tex_e, int_width, real_width, program=program)
                        )
                    )
                ):
                    return CppAsLogical(inner=exp_e)
                return exp_e
            from src.hir.semantic_builder import flatten_io_group_node_ids
            hoist_stmts: list[CppStatement] = []
            hoist_set = set(io_plan.hoisted_item_indices) if io_plan is not None else set()
            item_exprs: list[CppExpression] = []
            flat_io_nodes = flatten_io_group_node_ids(
                source_field(syntax, "io_list"),
                lambda nid: program.node(nid).syntax.source,
                lambda nid: expr_const_in_domain(program, nid) is not None,
            )
            for idx, item_nid in enumerate(flat_io_nodes):
                item_e = lower_bound_expr(
                    program,
                    item_nid,
                    int_width,
                    real_width,
                    local_vars=active_state.local_vars or None,
                    in_io_list=True,
                    is_read_io=is_read_io,
                    logical_io_tag=logical_io_tag,
                    optional_bindings=active_state.optional_bindings,
                    non_ptr_shadows=active_state.non_ptr_shadows,
                )
                if idx in hoist_set:
                    tmp_name = f"_f2c_io_tmp_{len(hoist_stmts)}"
                    hoist_stmts.append(
                        CppVarDecl(
                            name=tmp_name,
                            type=CppNamedType(name="auto"),
                            init_expr=item_e,
                        )
                    )
                    item_e = CppVariableRef(name=tmp_name)
                it_st = program.node(item_nid).syntax.source.node_id.structural_path
                it_tag = str(it_st[1]) if len(it_st) > 1 else ""
                item_exprs.extend(
                    _expand_io_expr_iter(
                        program,
                        bnode.source_guard,
                        item_e,
                        expr_type_in_domain(program, item_nid),
                        expr_rank_in_domain(program, item_nid),
                        logical_wrapper=(_wrap_io_logical if (logical_io_tag and it_tag != "ImpliedDo") else None),
                    )
                )

            rec_str = _io_spec_var_name("rec") or None
            pos_str = _io_spec_var_name("pos") or None
            adv_str = source_scalar_str(syntax, "advance").strip().upper()
            if io_type == "READ":
                size_e = _io_spec_expr("size_out_var")
                size_val: str | CppExpression = size_e if size_e is not None else source_scalar_str(syntax, "size_out_var").strip().lower()
                stmts = [
                    CppReadStmt(
                        unit=cpp_unit,
                        fmt=cpp_fmt,
                        fmt_expr=fmt_expr_c,
                        fmt_expr_is_char=fmt_expr_is_char,
                        fmt_expr_is_array=fmt_expr_is_array,
                        items=item_exprs,
                        int_width=int_width,
                        real_width=real_width,
                        iostat_var=iostat_val or None,
                        iomsg_var=iomsg_val if isinstance(iomsg_val, str) else iomsg_val.render(),
                        err_label=err_lbl,
                        end_label=end_lbl,
                        eor_label=eor_lbl,
                        size_var=size_val,
                        advance=adv_str,
                        decimal=source_scalar_str(syntax, "decimal").strip().upper(),
                        rec=rec_str,
                        pos=pos_str,
                        internal_file=internal_file_name,
                        internal_file_array=internal_file_array,
                        nml_group=nml_group,
                        namelist_items=nml_pairs,
                        unformatted=is_unformatted,
                    )
                ]
            else:
                write_stmt = CppWriteStmt(
                        unit=cpp_unit,
                        fmt=cpp_fmt,
                        fmt_expr=fmt_expr_c,
                        fmt_expr_is_char=fmt_expr_is_char,
                        fmt_expr_is_array=fmt_expr_is_array,
                        items=item_exprs,
                        int_width=int_width,
                        real_width=real_width,
                        iostat_var=iostat_val or None,
                        iomsg_var=iomsg_val or None,
                        err_label=err_lbl,
                        end_label=end_lbl,
                        advance=adv_str,
                        rec=rec_str,
                        pos=pos_str,
                        internal_file=internal_file_name,
                        internal_file_array=internal_file_array,
                        internal_file_lo=internal_file_lo,
                        internal_file_hi=internal_file_hi,
                        nml_group=nml_group,
                        namelist_items=nml_pairs,
                        unformatted=is_unformatted,
                )
                stmts = (
                    [CppCompound(stmts=[*hoist_stmts, write_stmt])] if hoist_stmts else [write_stmt]
                )

    elif tag == "Stop":
        stop_code = source_single_field(syntax, "message")
        if not isinstance(stop_code, SourceChild):
            stop_code = source_single_field(syntax, "code_expr")
        args = (
            [lower_bound_expr(
                program, stop_code.node_id, int_width, real_width,
                local_vars=active_state.local_vars or None,
                optional_bindings=active_state.optional_bindings,
            )]
            if isinstance(stop_code, SourceChild)
            else []
        )
        stmts = [CppExprStmt(expr_obj=CppFunctionCall(
            name=runtime_name("stop"), args=args))]

    elif tag == "IfBlock":
        stmts = _lower_if_block(
            program, arena, syntax, int_width, real_width, emitted_entities, active_state
        )

    elif tag == "DoLoop":
        stmts = _lower_do_loop(
            program,
            arena,
            bnode.records,
            syntax,
            int_width,
            real_width,
            emitted_entities,
            active_state,
        )

    elif tag == "SelectCase":
        stmts = _lower_select_case(
            program, arena, syntax, int_width, real_width, emitted_entities, active_state
        )

    elif tag == "SelectType" and source_scalar_bool(syntax, "is_rank", False):
        sel_fld = source_single_field(syntax, "selector")
        assert isinstance(sel_fld, SourceChild)
        sel_expr = lower_bound_expr(
            program,
            sel_fld.node_id,
            int_width,
            real_width,
            local_vars=active_state.local_vars or None,
            optional_bindings=active_state.optional_bindings,
        )
        sel_rank = expr_rank_in_domain(program, sel_fld.node_id)
        assoc_name = source_scalar_str(syntax, "name").strip().lower()
        if not assoc_name:
            sel_src = program.node(sel_fld.node_id).syntax.source
            if len(sel_src.node_id.structural_path) > 1 and sel_src.node_id.structural_path[1] == "Identifier":
                assoc_name = source_scalar_str(sel_src, "name").strip().lower()
        sr_branches_raw: list[SourceMappingValue] = []

        def _collect_sr_branches(val: object) -> None:
            if isinstance(val, SourceMappingValue):
                sr_branches_raw.append(val)
            elif isinstance(val, SourceSequenceValue):
                for s in val.items:
                    _collect_sr_branches(s)
            elif isinstance(val, SourceChoice):
                for alt in val.alternatives:
                    for s in alt.items:
                        _collect_sr_branches(s)

        for br_item in source_field(syntax, "branches"):
            _collect_sr_branches(br_item)

        matched_body_val: object = None
        star_body_val: object = None
        for br_map in sr_branches_raw:
            entries = {e.key: e.value for e in br_map.entries}
            g_val = entries.get("guard")
            b_val = entries.get("body")
            if isinstance(g_val, SourceMappingValue):
                g_entries = {ge.key: ge.value for ge in g_val.entries}
                kv = g_entries.get("kind")
                rv = g_entries.get("rank")
                g_kind = str(kv.value).strip().lower() if isinstance(kv, SourceScalarValue) else ""
                g_rank = rv.value if isinstance(rv, SourceScalarValue) and isinstance(rv.value, int) else -99
                if g_kind == "rank":
                    if g_rank == sel_rank:
                        matched_body_val = b_val
                        break
                    if g_rank == -1 and star_body_val is None:
                        star_body_val = b_val

        chosen_val = matched_body_val if matched_body_val is not None else (
            star_body_val if (star_body_val is not None and sel_rank > 0) else None
        )
        br_state = active_state
        prelude_sr: list[CppStatement] = []
        if assoc_name:
            from dataclasses import replace as _dc_replace_sr
            br_state = _dc_replace_sr(
                active_state,
                local_vars={**active_state.local_vars, assoc_name: assoc_name},
            )
            prelude_sr.append(
                CppVarDecl(
                    name=assoc_name,
                    type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0)),
                    is_shadow=True,
                    init_expr=sel_expr,
                )
            )
        if chosen_val is not None:
            body_sr = _lower_body_fields(
                program, arena, (chosen_val,), int_width, real_width, emitted_entities, br_state
            )
        else:
            body_sr = _lower_body_fields(
                program, arena, source_field(syntax, "default_body"), int_width, real_width, emitted_entities, br_state
            )
        stmts = [CppCompound(stmts=prelude_sr + body_sr)]

    elif tag == "SelectType":
        sel_fld = source_single_field(syntax, "selector")
        assert isinstance(sel_fld, SourceChild)
        sel_expr = lower_bound_expr(
            program, sel_fld.node_id, int_width, real_width,
            local_vars=active_state.local_vars or None,
            optional_bindings=active_state.optional_bindings,
            non_ptr_shadows=active_state.non_ptr_shadows,
        )
        sel_t = expr_type_in_domain(program, sel_fld.node_id)
        sel_rank = expr_rank_in_domain(program, sel_fld.node_id)
        explicit_assoc_name = source_scalar_str(syntax, "name").strip().lower()
        assoc_name = explicit_assoc_name
        if not assoc_name:
            sel_src = program.node(sel_fld.node_id).syntax.source
            if len(sel_src.node_id.structural_path) > 1 and sel_src.node_id.structural_path[1] == "Identifier":
                assoc_name = source_scalar_str(sel_src, "name").strip().lower()
        from src.abi.names import poly_class_is_fn_name, poly_type_is_fn_name
        from src.abi.types import type_to_string
        from src.cpp_ir.expressions import CppDeref, CppReinterpretCast
        from src.type_mapping import poly_tag_for_cpp_type

        active_state.select_counter += 1
        sel_tmp = f"_f2c_dynsel_{active_state.select_counter}"
        prelude: list[CppStatement] = [
            CppVarDecl(
                name=sel_tmp,
                type=CppFundamentalType("auto", 0),
                init_expr=sel_expr,
            )
        ]
        sel_ref = CppVariableRef(name=sel_tmp)
        default_state = active_state
        if explicit_assoc_name:
            from dataclasses import replace as _dc_replace_st
            default_state = _dc_replace_st(
                active_state,
                local_vars={**active_state.local_vars, explicit_assoc_name: explicit_assoc_name},
            )
        chain: list[CppStatement] = _lower_body_fields(
            program,
            arena,
            source_field(syntax, "default_body"),
            int_width,
            real_width,
            emitted_entities,
            default_state,
        )
        if chain and explicit_assoc_name:
            chain = [
                CppVarDecl(
                    name=explicit_assoc_name,
                    type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0)),
                    is_shadow=True,
                    init_expr=sel_ref,
                ),
                *chain,
            ]
        branches_raw: list[SourceMappingValue] = []

        def _collect_st_branches(val: object) -> None:
            if isinstance(val, SourceMappingValue):
                branches_raw.append(val)
            elif isinstance(val, SourceSequenceValue):
                for s in val.items:
                    _collect_st_branches(s)
            elif isinstance(val, SourceChoice):
                for alt in val.alternatives:
                    for s in alt.items:
                        _collect_st_branches(s)

        for br_item in source_field(syntax, "branches"):
            _collect_st_branches(br_item)

        for br_map in reversed(branches_raw):
            entries = {e.key: e.value for e in br_map.entries}
            g_val = entries.get("guard")
            b_val = entries.get("body")
            g_kind = ""
            g_spec = ""
            if isinstance(g_val, SourceMappingValue):
                g_entries = {ge.key: ge.value for ge in g_val.entries}
                kv = g_entries.get("kind")
                sv = g_entries.get("spec")
                from src.hir.source_model import SourceScalarValue as _SSV_st
                g_kind = str(kv.value).strip().lower() if isinstance(kv, _SSV_st) else ""
                g_spec = str(sv.value).strip().lower() if isinstance(sv, _SSV_st) and sv.value else ""
            br_state = active_state
            if explicit_assoc_name:
                from dataclasses import replace as _dc_replace
                br_state = _dc_replace(
                    br_state,
                    local_vars={**br_state.local_vars, explicit_assoc_name: explicit_assoc_name},
                )
            if assoc_name and g_kind == "type_is" and sel_rank == 0:
                from dataclasses import replace as _dc_replace
                br_state = _dc_replace(br_state, non_ptr_shadows=br_state.non_ptr_shadows | {assoc_name})
            br_body = (
                _lower_body_fields(
                    program, arena, (b_val,), int_width, real_width, emitted_entities, br_state
                )
                if b_val is not None
                else []
            )
            if g_kind in ("type_is", "class_is") and g_spec:
                from src.hir.semantic_builder import interface_type_str_to_expr
                br_t = interface_type_str_to_expr(g_spec)
                br_cpp: CppType | None = None
                if br_t is not None:
                    br_cpp = type_expr_to_cpp(br_t, int_width, real_width, program=program)
                else:
                    for ly in program.layouts:
                        if program.single_name_for(ly.type_id.defining_entity).emitted_name.lower() == g_spec:
                            br_cpp = type_expr_to_cpp(
                                DerivedTypeExpr(type_id=ly.type_id, polymorphic=False, parameters=()),
                                int_width, real_width, program=program,
                            )
                            break
                if br_cpp is not None:
                    gname = type_to_string(br_cpp)
                    if assoc_name:
                        if sel_rank > 0:
                            is_char_guard = isinstance(br_t, IntrinsicTypeExpr) and br_t.category is IntrinsicCategory.CHARACTER
                            bind_decl: CppStatement = CppVarDecl(
                                name=assoc_name,
                                type=CppFundamentalType("auto", 0),
                                is_shadow=True,
                                init_expr=CppMethodCall(
                                    target=sel_ref,
                                    method="char_view" if is_char_guard else f"view<{gname}>",
                                    args=[],
                                ),
                            )
                        elif g_kind == "class_is":
                            from src.type_mapping import class_desc_type_name
                            tag_mem = "type_info" if isinstance(sel_t, DerivedTypeExpr) else "type"
                            cd_name = class_desc_type_name(gname)
                            bind_decl = CppVarDecl(
                                name=assoc_name,
                                type=CppNamedType(name=cd_name),
                                is_shadow=True,
                                init_expr=CppFunctionCall(
                                    name=cd_name,
                                    args=[
                                        CppReinterpretCast(
                                            target_type=f"{gname}*",
                                            inner=CppMemberAccess(target=sel_ref, member="data"),
                                        ),
                                        CppMemberAccess(target=sel_ref, member=tag_mem),
                                    ],
                                ),
                            )
                        else:
                            if (
                                isinstance(br_t, IntrinsicTypeExpr)
                                and br_t.category is IntrinsicCategory.CHARACTER
                                and isinstance(br_t.character_length, AssumedCharacterLength)
                            ):
                                from src.type_mapping import fstring_view_type_name
                                fv_name = fstring_view_type_name()
                                bind_decl = CppVarDecl(
                                    name=assoc_name,
                                    type=CppNamedType(name=fv_name),
                                    is_shadow=True,
                                    init_expr=CppFunctionCall(
                                        name=fv_name,
                                        args=[
                                            CppStaticCast(
                                                target_type="char*",
                                                inner=CppMemberAccess(target=sel_ref, member="data"),
                                            ),
                                            CppMemberAccess(target=sel_ref, member="len"),
                                        ],
                                    ),
                                )
                            else:
                                cast_cls = (
                                    CppReinterpretCast
                                    if isinstance(sel_t, (DerivedTypeExpr, UnlimitedPolymorphicTypeExpr))
                                    else CppStaticCast
                                )
                                bind_decl = CppVarDecl(
                                    name=assoc_name,
                                    type=CppReferenceType(pointee_type=br_cpp),
                                    is_shadow=True,
                                    init_expr=CppDeref(
                                        inner=cast_cls(
                                            target_type=f"{gname}*",
                                            inner=CppMemberAccess(target=sel_ref, member="data"),
                                        )
                                    ),
                                )
                        br_body = [bind_decl, *br_body]
                    fn_is = poly_class_is_fn_name() if g_kind == "class_is" else poly_type_is_fn_name()
                    tag_info = poly_tag_for_cpp_type(br_cpp)
                    tag_expr = tag_info[0] if tag_info is not None else "nullptr"
                    cond = CppFunctionCall(
                        name=fn_is,
                        args=[sel_ref, CppLiteral(value=tag_expr), CppLiteral(value="0")],
                    )
                    chain = [CppIf(cond_obj=cond, then_body=br_body, else_body=chain)]
                else:
                    chain = br_body
            else:
                chain = br_body
        stmts = prelude + chain

    elif tag == "WhereConstruct":
        stmts = _lower_where_construct(
            program, arena, syntax, int_width, real_width, emitted_entities, active_state, nested=False
        )

    elif tag == "ForallConstruct":
        stmts = _lower_forall_construct(
            program, arena, syntax, int_width, real_width, emitted_entities, active_state
        )

    elif tag == "AssociateConstruct":
        stmts = _lower_associate_construct(
            program, arena, syntax, int_width, real_width, emitted_entities, active_state
        )

    elif tag == "OmpDirective":
        from src.lowering.bound_omp import lower_omp_directive
        stmts = lower_omp_directive(source_scalar_str(syntax, "payload"))

    elif tag == "Goto":
        if source_scalar_bool(syntax, "is_assigned", False):
            label_var = source_scalar_str(syntax, "label_variable").strip().lower()
            lbl_vals: list[int] = [
                int(item.value)
                for item in source_field(syntax, "allowed_labels")
                if isinstance(item, SourceScalarValue) and isinstance(item.value, int)
            ]
            if not lbl_vals:
                lbl_vals = list(active_state.assign_labels.get(label_var, ()))
            selector_name = (
                f"_f2c_assign_{label_var}"
                if label_var in active_state.assign_labels
                else active_state.local_vars.get(label_var, label_var)
            )
            cases = [
                CppCase(
                    value=str(lbl),
                    body=[CppGoto(label=lbl), CppExprStmt(expr_obj=CppLiteral(value="break"))],
                )
                for lbl in lbl_vals
            ]
            stmts = [CppSwitch(expr_obj=CppVariableRef(name=selector_name), cases=cases)]
        else:
            target_label = source_scalar_int(syntax, "target_label", 0)
            stmts = [CppGoto(label=target_label)] if target_label > 0 else []

    elif tag == "ComputedGoto":
        expr_fld = source_single_field(syntax, "expression")
        assert isinstance(expr_fld, SourceChild)
        idx_expr = lower_bound_expr(
            program, expr_fld.node_id, int_width, real_width,
            local_vars=active_state.local_vars or None,
            optional_bindings=active_state.optional_bindings,
        )
        lbl_vals = [
            item.value
            for item in source_field(syntax, "labels")
            if hasattr(item, "value") and type(item.value) is int
        ]
        cases = [
            CppCase(
                value=str(idx),
                body=[CppGoto(label=lbl), CppExprStmt(expr_obj=CppLiteral(value="break"))],
            )
            for idx, lbl in enumerate(lbl_vals, start=1)
        ]
        stmts = [CppSwitch(expr_obj=idx_expr, cases=cases)]

    elif tag == "ArithmeticIf":
        expr_fld = source_single_field(syntax, "expression")
        assert isinstance(expr_fld, SourceChild)
        cond_expr = lower_bound_expr(
            program, expr_fld.node_id, int_width, real_width,
            local_vars=active_state.local_vars or None,
            optional_bindings=active_state.optional_bindings,
        )
        neg_label = source_scalar_int(syntax, "neg_label", 0)
        zero_label = source_scalar_int(syntax, "zero_label", 0)
        pos_label = source_scalar_int(syntax, "pos_label", 0)
        pre: list[CppStatement] = []
        is_simple_diff = (
            isinstance(cond_expr, CppBinaryOp)
            and cond_expr.op == " - "
            and isinstance(cond_expr.left, (CppVariableRef, CppLiteral))
            and isinstance(cond_expr.right, (CppVariableRef, CppLiteral))
        )
        if not isinstance(cond_expr, (CppVariableRef, CppLiteral)) and not is_simple_diff:
            active_state.select_counter += 1
            temp = f"_f2c_ai_val_{active_state.select_counter}"
            pre.append(
                CppVarDecl(
                    name=temp,
                    type=CppFundamentalType(name="auto", size=0),
                    init_expr=cond_expr,
                )
            )
            cond_expr = CppVariableRef(name=temp)

        def _arith_cmp(op: str, fn: str, lbl: int) -> CppIf:
            if (
                isinstance(cond_expr, CppBinaryOp)
                and cond_expr.op == " - "
                and cond_expr.left is not None
                and cond_expr.right is not None
            ):
                return CppIf(
                    cond_obj=CppFunctionCall(
                        name=runtime_name(fn), args=[cond_expr.left, cond_expr.right]
                    ),
                    then_body=[CppGoto(label=lbl)],
                )
            return CppIf(
                cond_obj=CppBinaryOp(
                    left=cond_expr, op=op, right=CppLiteral(value="0")
                ),
                then_body=[CppGoto(label=lbl)],
            )

        branches: list[CppStatement] = [
            _arith_cmp(" < ", "ARITH_IF_NEG", neg_label),
            _arith_cmp(" == ", "ARITH_IF_ZERO", zero_label),
            CppGoto(label=pos_label),
        ]
        stmts = [CppCompound(stmts=[*pre, *branches])] if pre else branches

    elif tag == "ASTNode":
        nt = source_scalar_int(syntax, "node_type", -1)
        loop_name = source_scalar_str(syntax, "loop_name").strip()
        if nt in (NodeType.CONTINUE.value, NodeType.PAUSE.value):
            stmts = []
        elif nt == NodeType.CYCLE.value:
            stmts = (
                [CppGoto(name=f"f2c_continue_{loop_name}")]
                if loop_name
                else [CppContinue()]
            )
        elif nt == NodeType.EXIT.value:
            stmts = (
                [CppGoto(name=f"f2c_exit_{loop_name}")]
                if loop_name
                else [CppBreak()]
            )
        else:
            raise ValueError(f"unsupported ASTNode statement type in bound lowering: {nt!r}")

    elif tag == "Return":
        alt_index = source_scalar_int(syntax, "alternate_index", 0)
        alt_var = source_scalar_str(syntax, "alternate_var").strip()
        if alt_index:
            stmts = (
                [CppReturn(value_expr=CppStaticCast(
                    target_type=default_int_type_name(4), inner=CppLiteral(value=str(alt_index))))]
                if active_state.has_alternate_returns
                else [CppReturn(value="")]
            )
        elif alt_var:
            refs = bnode.records if isinstance(bnode.records, tuple) else ()
            ref = next((program.reference(r) for r in refs if isinstance(r, ReferenceID)
                        and r.field_path == ("alternate_var",)), None)
            if ref is None or not ref.targets.cases:
                raise ValueError("alternate RETURN variable has no bound reference")
            alt_eid = guarded_case_value(ref.targets, bnode.source_guard)
            name = program.single_name_for(alt_eid).emitted_name
            stmts = (
                [CppReturn(value_expr=CppStaticCast(
                    target_type=default_int_type_name(4), inner=CppVariableRef(name=name)))]
                if active_state.has_alternate_returns
                else [CppReturn(value="")]
            )
        elif active_state.has_alternate_returns:
            stmts = [CppReturn(value_expr=CppLiteral(value="0", lit_type="INTEGER"))]
        elif active_state.return_var_name:
            ret_name = active_state.return_var_name
            stmts = [CppReturn(value=ret_name, value_expr=CppVariableRef(name=ret_name))]
        else:
            stmts = [CppReturn(value="")]
        if active_state.exit_cleanup_stmts:
            stmts = [CppCompound(stmts=list(active_state.exit_cleanup_stmts)), *stmts]

    elif tag == "Allocate":
        stmts = _lower_allocate(program, node_id, syntax, int_width, real_width, active_state)

    elif tag == "Deallocate":
        stmts = _lower_deallocate(program, node_id, syntax, int_width, real_width, active_state)

    elif tag == "NullifyStmt":
        stmts = _lower_nullify(program, syntax, int_width, real_width, active_state)

    elif tag == "PointerAssignment":
        stmts = _lower_pointer_assignment(program, syntax, int_width, real_width, active_state)

    elif tag in (
        "UseStmt",
        "AccessibilityStmt",
        "ImportStmt",
        "InterfaceBlock",
        "Subroutine",
        "Function",
        "DataStmt",
    ):
        stmts = []

    elif tag == "BlockConstruct":
        blk_name = source_scalar_str(syntax, "name", "").strip().lower()
        blk_emitted: set[EntityID] = set()
        blk_stmts: list[CppStatement] = []
        for b_item in source_field(syntax, "unit_body"):
            lower_bound_body_item(
                program,
                arena,
                b_item,
                int_width,
                real_width,
                blk_emitted,
                blk_stmts,
                state=active_state,
            )
        if blk_name:
            blk_stmts.append(CppLabel(name=f"f2c_exit_{blk_name}"))
        if blk_emitted:
            from src.lowering.bound_final import emit_scope_exit_cleanup
            first_blk_eid = next(iter(blk_emitted))
            blk_scope_id = first_blk_eid.scope
            blk_stmts.extend(
                emit_scope_exit_cleanup(
                    program,
                    arena,
                    blk_scope_id,
                    list(blk_emitted),
                    int_width,
                    real_width,
                    counter=active_state.res_tmp_counter,
                )
            )
        stmts = [CppCompound(stmts=blk_stmts)]

    elif tag in ("Equivalence", "PointerStmt", "Format"):
        stmts = []

    else:
        raise ValueError(f"unsupported statement in bound lowering: {tag!r}")

    return stmts


def lower_bound_stmt(
    program: BoundProgram,
    arena: GuardArena,
    node_id: NodeID,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    *,
    state: BoundLoweringState | None = None,
) -> list[CppStatement]:
    """Lower one sealed BoundNode declaration or executable statement to CppStatements."""
    active_state = state if state is not None else BoundLoweringState()
    bnode = program.node(node_id)
    syntax = bnode.syntax.source
    st = syntax.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""

    if tag == "Assignment" and program.stmt_func_plan_for_node(node_id) is not None:
        return []

    if tag in ("TypeDeclaration", "StructureDeclaration"):
        return []

    if tag == "Declaration":
        return _lower_declaration(
            program,
            arena,
            node_id,
            int_width,
            real_width,
            emitted_entities,
            active_state,
        )

    stmt_label = source_scalar_int(syntax, "stmt_label" if tag == "DoLoop" else "label", 0)
    use_res_temp_scope = tag not in ("PointerAssignment", "Deallocate") and not (
        tag == "DoLoop" and source_scalar_bool(syntax, "is_do_while", False)
    )
    from src.lowering.bound_final import stmt_result_temp_scope

    with stmt_result_temp_scope(
        active=use_res_temp_scope,
        counter=active_state.res_tmp_counter,
    ) as res_scope:
        stmts = _lower_bound_stmt_body(
            program,
            arena,
            node_id,
            int_width,
            real_width,
            emitted_entities,
            active_state,
        )
    if res_scope is not None and (res_scope.pre_stmts or res_scope.post_stmts):
        if stmts and isinstance(stmts[-1], CppReturn):
            stmts = [*res_scope.pre_stmts, *stmts[:-1], *res_scope.post_stmts, stmts[-1]]
        else:
            stmts = [*res_scope.pre_stmts, *stmts, *res_scope.post_stmts]

    if stmt_label > 0:
        stmts = [CppLabel(label=stmt_label), *stmts]
    if program.invalid_subdomains and stmts:
        inv_recs = _collect_invalid_subdomains_in_syntax(program, syntax)
        if inv_recs:
            inv_g = arena.or_(*(r.guard for r in inv_recs))
            valid_g = arena.and_(bnode.source_guard, arena.not_(inv_g))
            if arena.satisfiable(inv_g) is not Proof.NO:
                from src.cpp_ir.nodes import CppPreprocDirective
                from src.lowering.bound_guards import guarded_statements

                err_msg = inv_recs[0].reason.replace('"', '\\"')
                err_stmt: CppStatement = CppPreprocDirective(text=f'#error "{err_msg}"')
                if arena.satisfiable(valid_g) is not Proof.NO:
                    stmts = guarded_statements(
                        program,
                        arena,
                        bnode.source_guard,
                        [
                            (valid_g, stmts),
                            (inv_g, [err_stmt]),
                        ],
                    )
                else:
                    stmts = [err_stmt]
    return stmts


def _collect_invalid_subdomains_in_syntax(
    program: BoundProgram,
    syntax: SourceNode,
) -> tuple[InvalidSubdomainRecord, ...]:
    """Return SOURCE_INVALID records on *syntax* or its non-body child expressions."""
    from src.hir.source_model import (
        GuardedExpressionActual,
        SOURCE_CONSTRUCT_BODY_FIELDS,
        SourceActual,
        SourceChoice,
        SourceFieldValueChoice,
        SourceMappingValue,
        SourceNode,
        SourceSequenceValue,
    )

    by_node: dict[NodeID, list[InvalidSubdomainRecord]] = {}
    for rec in program.invalid_subdomains:
        if rec.status is ConfigDomainStatus.SOURCE_INVALID:
            by_node.setdefault(rec.node_id, []).append(rec)
    if not by_node:
        return ()
    found: list[InvalidSubdomainRecord] = []
    stack: list[object] = [syntax]
    while stack:
        cur = stack.pop()
        if isinstance(cur, SourceNode):
            found.extend(by_node.get(cur.node_id, ()))
            cur_st = cur.node_id.structural_path
            cur_tag = str(cur_st[1]) if len(cur_st) > 1 else ""
            skip_fields = set(SOURCE_CONSTRUCT_BODY_FIELDS.get(cur_tag, ()))
            for fld in cur.fields:
                if fld.name.value not in skip_fields:
                    stack.extend(fld.items)
        elif isinstance(cur, SourceActual):
            if isinstance(cur.value, GuardedExpressionActual):
                stack.append(cur.value.choice)
            else:
                try:
                    stack.append(program.node(cur.value.expression_node).syntax.source)
                except KeyError:
                    if cur.value.expression_node in by_node:
                        found.extend(by_node[cur.value.expression_node])
        elif isinstance(cur, SourceChild):
            try:
                stack.append(program.node(cur.node_id).syntax.source)
            except KeyError:
                if cur.node_id in by_node:
                    found.extend(by_node[cur.node_id])
        elif isinstance(cur, SourceChoice):
            for alt in cur.alternatives:
                stack.extend(alt.items)
        elif isinstance(cur, SourceFieldValueChoice):
            for val_alt in cur.alternatives:
                stack.append(val_alt.value)
        elif isinstance(cur, SourceSequenceValue):
            stack.extend(cur.items)
        elif isinstance(cur, SourceMappingValue):
            for entry in cur.entries:
                stack.append(entry.value)
    return tuple(found)


def _lower_data_designator_expr(
    program: BoundProgram,
    desig: DataTargetDesignator,
    name_overrides: Mapping[EntityID, str] | None = None,
    guard: GuardID | None = None,
    arena: GuardArena | None = None,
) -> CppExpression:
    base_eid = desig.base_entity
    if name_overrides and base_eid in name_overrides:
        expr: CppExpression = CppVariableRef(name=name_overrides[base_eid])
    else:
        np = program.single_name_for(base_eid)
        expr = CppVariableRef(name=np.emitted_name, module_name=np.module_name)

    cur_type: TypeExpr | None = None
    b_ent = program.entity(base_eid)
    if b_ent.declarations and b_ent.declarations[0].type.cases:
        cur_type = guarded_case_value_or_none(b_ent.declarations[0].type, guard, arena)
        b_role = guarded_case_value_or_none(b_ent.declarations[0].role, guard, arena)
        if b_role is not None and b_role.polymorphic and not desig.steps:
            pass

    for step in desig.steps:
        if isinstance(step, DataSubscriptStep):
            expr = CppFunctionCall(
                name=expr.render(),
                args=[CppLiteral(value=str(idx), lit_type="INTEGER") for idx in step.indices],
            )
        elif isinstance(step, DataComponentStep):
            comp_name = program.single_name_for(step.component).emitted_name
            if isinstance(cur_type, DerivedTypeExpr):
                cur_tid = cur_type.type_id
                found_direct = False
                ly = next((tly for tly in program.layouts if tly.type_id == cur_tid), None)
                if ly is not None:
                    for m_gv in ly.members:
                        m_val = guarded_case_value_or_none(m_gv, guard, arena)
                        if m_val is not None and m_val.entity == step.component:
                            found_direct = True
                            c_t = guarded_case_value_or_none(m_val.type, guard, arena)
                            if c_t is not None:
                                cur_type = c_t
                            break
                    if not found_direct:
                        for p_gv in ly.parent_types:
                            p_tid = guarded_case_value_or_none(p_gv, guard, arena)
                            if p_tid is not None:
                                p_name = program.single_name_for(p_tid.defining_entity).emitted_name
                                p_ly = next((tly for tly in program.layouts if tly.type_id == p_tid), None)
                                if p_ly is not None:
                                    for pm in p_ly.members:
                                        pm_val = guarded_case_value_or_none(pm, guard, arena)
                                        if pm_val is not None and pm_val.entity == step.component:
                                            expr = CppMemberAccess(target=expr, member=p_name)
                                            pm_t = guarded_case_value_or_none(pm_val.type, guard, arena)
                                            if pm_t is not None:
                                                cur_type = pm_t
                                            break
                                    else:
                                        continue
                                    break
            expr = CppMemberAccess(target=expr, member=comp_name)
        elif isinstance(step, DataSubstringStep):
            expr = CppSliceRef(
                name=expr.render(),
                slices=[
                    CppSliceRange(
                        kind="range",
                        lo=str(step.start),
                        hi=str(step.end),
                    )
                ],
            )
    return expr


def lower_scope_data_initializations(
    program: BoundProgram,
    arena: GuardArena,
    scope_id: object,
    int_width: int,
    real_width: int,
    *,
    name_overrides: Mapping[EntityID, str] | None = None,
    wrap_static_once: bool = True,
    init_id_suffix: str = "0",
    only_common: bool = False,
    exclude_common: bool = False,
) -> list[CppStatement]:
    """Lower all StoragePlan DATA_INITIALIZE actions in *scope_id*."""
    from src.cpp_ir.expressions import CppAddrOf
    from src.hir.semantic_values import StorageKind
    from src.lowering.bound_guards import guarded_statements

    collected: list[tuple[int, int, GuardID, DataWrite]] = []
    for splan in program.storage:
        if splan.owner != scope_id or not splan.initialization:
            continue
        is_common = splan.storage_id.kind is StorageKind.COMMON
        if only_common and not is_common:
            continue
        if exclude_common and is_common:
            continue
        for act_gv in splan.initialization:
            for act_case in act_gv.cases:
                if arena.satisfiable(act_case.guard) is Proof.NO:
                    continue
                act = act_case.value
                for wr in act.writes:
                    collected.append((act.ordinal, wr.ordinal, act_case.guard, wr))

    if not collected:
        return []

    collected.sort(key=lambda item: (item[0], item[1]))
    body_stmts: list[CppStatement] = []
    for _aord, _word, wg, wr in collected:
        lhs = _lower_data_designator_expr(program, wr.target, name_overrides=name_overrides, guard=wg, arena=arena)
        if wr.kind is DataWriteKind.POINTER_NULL:
            stmt: CppStatement = CppExprStmt(
                expr_obj=CppBinaryOp(left=lhs, op=" = ", right=CppFunctionCall(name=runtime_name("NULL"), args=[], is_intrinsic=True))
            )
        elif wr.kind is DataWriteKind.POINTER_TARGET and isinstance(wr.pointer_target, DataTargetDesignator):
            rhs_tgt = _lower_data_designator_expr(program, wr.pointer_target, name_overrides=name_overrides, guard=wg, arena=arena)
            stmt = CppExprStmt(
                expr_obj=CppBinaryOp(left=lhs, op=" = ", right=CppAddrOf(inner=rhs_tgt))
            )
        elif wr.kind is DataWriteKind.VALUE and not isinstance(wr.const_value, NoDataConstValue):
            rhs_val = _const_value_to_cpp(
                wr.const_value, wr.target_type, int_width, real_width, program=program
            )
            stmt = CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs_val))
        else:
            continue

        if wg == arena.true():
            body_stmts.append(stmt)
        else:
            body_stmts.extend(
                guarded_statements(
                    program,
                    arena,
                    arena.true(),
                    [(wg, [stmt]), (arena.not_(wg), [])],
                )
            )

    if not body_stmts:
        return []
    if not wrap_static_once:
        return body_stmts

    flag_name = f"_f2c_data_init_{init_id_suffix}"
    init_iife = CppIifeExpr(
        stmts=[*body_stmts, CppReturn(value_expr=CppLiteral(value="true"))],
        return_type=CppFundamentalType("bool", 1),
    )
    return [
        CppVarDecl(
            name=flag_name,
            type=CppFundamentalType("bool", 1),
            is_static=True,
            is_const=True,
            init_expr=init_iife,
        ),
        CppExprStmt(expr_obj=CppStaticCast(target_type="void", inner=CppVariableRef(name=flag_name))),
    ]


def common_abi_symbol(block_name: str) -> str:
    """Return the C ABI linker symbol for a named or blank COMMON block."""
    from src.cpp_ir.emitter import emit_abi_func_name

    if not block_name:
        return "__BLNK__"
    return emit_abi_func_name(block_name)


def lower_storage_member_binding(
    program: BoundProgram,
    mem: object,
    base_expr: str,
    int_width: int,
    real_width: int,
    *,
    iife_capture: str = "&",
    guard: GuardID | None = None,
    arena: GuardArena | None = None,
) -> CppVarDecl:
    """Lower one StorageMember to a non-owning common_ref<T> or arr<T, R> view."""
    from src.cpp_ir.emitter import emit_type
    from src.hir.semantic_plans import NoShape, ShapeSpec, StorageMember
    from src.lowering.bound_array import decl_cpp_type, type_expr_to_cpp
    from src.type_mapping import ARR_TEMPLATE, arr_type_name, common_ref_type_name

    assert isinstance(mem, StorageMember)
    name = program.single_name_for(mem.entity).emitted_name
    offset_v = guarded_case_value_or_none(mem.byte_offset, guard, arena)
    offset = int(offset_v) if offset_v is not None else 0
    texpr = guarded_case_value(mem.type, guard, arena)
    shape_v = guarded_case_value_or_none(mem.shape, guard, arena)
    shape = shape_v if shape_v is not None else NoShape()
    ptr_expr = f"(({base_expr}) + {offset})" if offset else base_expr

    b_ent = program.entity(mem.entity)
    b_role = (
        guarded_case_value_or_none(b_ent.declarations[0].role, guard, arena)
        if b_ent.declarations
        else None
    )
    if b_role is not None and b_role.pointer and iife_capture != "":
        ptr_cpp_t = decl_cpp_type(texpr, shape, b_role, int_width, real_width, program=program)
        ptr_t_str = emit_type(ptr_cpp_t)
        return CppVarDecl(
            name=name,
            type=CppReferenceType(pointee_type=ptr_cpp_t),
            init_expr=CppUnaryOp(
                op="*",
                operand=CppReinterpretCast(
                    target_type=f"{ptr_t_str}*",
                    inner=CppLiteral(value=ptr_expr, lit_type="OTHER"),
                ),
            ),
        )

    if isinstance(shape, ShapeSpec):
        elem_cpp = emit_type(type_expr_to_cpp(texpr, int_width, real_width, program=program))
        extents: list[int] = []
        lbs: list[int] = []
        for dim in shape.dimensions:
            lo_v = guarded_case_value_or_none(dim.lower_value)
            hi_v = guarded_case_value_or_none(dim.upper_value)
            lo = int(lo_v) if lo_v is not None else 1
            hi = int(hi_v) if hi_v is not None else 1
            extents.append(max(0, hi - lo + 1))
            lbs.append(lo)
        rank = len(extents)
        dims_arg = CppInitializerList(elements=[CppLiteral(value=str(e), lit_type="INTEGER") for e in extents])
        lbs_arg = CppInitializerList(elements=[CppLiteral(value=str(lb), lit_type="INTEGER") for lb in lbs])
        init_expr = CppTemplateInstantiation(
            template_name=ARR_TEMPLATE,
            template_args=[elem_cpp, str(rank)],
            ctor_args=[
                CppReinterpretCast(
                    target_type=f"{elem_cpp}*",
                    inner=CppLiteral(value=ptr_expr, lit_type="OTHER"),
                ),
                dims_arg,
                lbs_arg,
            ],
        )
        return CppVarDecl(
            name=name,
            type=CppNamedType(name=arr_type_name(elem_cpp, rank)),
            init_expr=init_expr,
        )

    cpp_t = type_expr_to_cpp(texpr, int_width, real_width, program=program)
    t_str = emit_type(cpp_t)
    creftype = CppTemplateType(
        kind=KIND_COMMON_REF,
        name=common_ref_type_name(t_str),
        element_type=cpp_t,
    )
    init_iife = CppIifeExpr(
        stmts=[
            CppVarDecl(name="_r", type=creftype),
            CppExprStmt(
                expr_obj=CppBinaryOp(
                    left=CppLiteral(value="_r._ptr", lit_type="OTHER"),
                    op=" = ",
                    right=CppReinterpretCast(
                        target_type=f"{t_str}*",
                        inner=CppLiteral(value=ptr_expr, lit_type="OTHER"),
                    ),
                )
            ),
            CppReturn(value_expr=CppVariableRef(name="_r")),
        ],
        return_type=creftype,
        capture=iife_capture,
    )
    return CppVarDecl(name=name, type=creftype, init_expr=init_iife)


def lower_scope_storage_bindings(
    program: BoundProgram,
    arena: GuardArena,
    scope_id: object,
    int_width: int,
    real_width: int,
    emitted: set[EntityID],
    *,
    hoisted_equiv_buffers: Mapping[object, str] | None = None,
    include_entry_shared_results: bool = True,
    iife_capture: str = "&",
    state: BoundLoweringState | None = None,
    only_common: bool = False,
    equiv_prefix: str = "_f2c_equiv_",
) -> list[CppStatement]:
    """Emit local COMMON, EQUIVALENCE, and multi-member ENTRY_SHARED bindings in *scope_id*."""
    from src.hir.semantic_plans import StaticByteExtent, StorageLifetime
    from src.hir.semantic_values import StorageKind

    stmts: list[CppStatement] = []
    eq_idx = 0
    for splan in program.storage:
        if splan.owner != scope_id:
            continue
        skind = splan.storage_id.kind
        if only_common and skind is not StorageKind.COMMON:
            continue
        if skind is StorageKind.COMMON:
            sym = common_abi_symbol(splan.common_block_name)
            for mem in splan.members:
                if mem.entity in emitted:
                    continue
                emitted.add(mem.entity)
                non_common_g = arena.and_(splan.guard, arena.not_(mem.guard))
                has_non_common_arm = arena.satisfiable(non_common_g) is not Proof.NO
                if (
                    len(mem.byte_offset.cases) > 1
                    or arena.satisfiable(mem.byte_offset.missing) is not Proof.NO
                    or has_non_common_arm
                ):
                    from src.lowering.bound_guards import guarded_statements

                    mem_cases: list[tuple[GuardID, list[CppStatement]]] = [
                        (
                            oc.guard,
                            [
                                lower_storage_member_binding(
                                    program,
                                    mem,
                                    f"::{sym}",
                                    int_width,
                                    real_width,
                                    iife_capture=iife_capture,
                                    guard=oc.guard,
                                    arena=arena,
                                )
                            ],
                        )
                        for oc in mem.byte_offset.cases
                    ]
                    if arena.satisfiable(mem.byte_offset.missing) is not Proof.NO:
                        mem_cases.append((mem.byte_offset.missing, []))
                    if has_non_common_arm:
                        mem_cases.append((non_common_g, []))
                    stmts.extend(guarded_statements(program, arena, splan.guard, mem_cases))
                    if state is not None and has_non_common_arm:
                        prev_g = state.emitted_guards.get(mem.entity, arena.false())
                        state.emitted_guards[mem.entity] = arena.or_(prev_g, mem.guard)
                else:
                    stmts.append(
                        lower_storage_member_binding(
                            program, mem, f"::{sym}", int_width, real_width, iife_capture=iife_capture
                        )
                    )
        elif skind is StorageKind.EQUIVALENCE:
            buf_name = (hoisted_equiv_buffers or {}).get(splan.storage_id)
            if buf_name is None:
                buf_name = f"{equiv_prefix}{eq_idx}"
                eq_idx += 1
                byte_size_v = guarded_case_value_or_none(splan.byte_size)
                sz = int(byte_size_v.byte_count) if isinstance(byte_size_v, StaticByteExtent) else 1
                align_v = guarded_case_value_or_none(splan.alignment)
                align = int(align_v) if align_v is not None else 1
                stmts.append(
                    CppVarDecl(
                        name=buf_name,
                        type=CppTemplateType(kind="raw_byte_buffer", name=raw_byte_buffer_type_name(sz)),
                        is_static=(splan.lifetime is StorageLifetime.SAVED),
                        alignas=str(align) if align > 1 else "",
                        init_expr=CppInitializerList(elements=[]),
                    )
                )
            for mem in splan.members:
                if mem.entity in emitted:
                    continue
                emitted.add(mem.entity)
                stmts.append(
                    lower_storage_member_binding(
                        program, mem, f"{buf_name}.data()", int_width, real_width, iife_capture=iife_capture
                    )
                )
        elif skind is StorageKind.ENTRY_SHARED and len(splan.members) >= 2 and include_entry_shared_results:
            buf_name = "_f2c_entry_res"
            byte_size_v = guarded_case_value_or_none(splan.byte_size)
            sz = int(byte_size_v.byte_count) if isinstance(byte_size_v, StaticByteExtent) else 8
            align_v = guarded_case_value_or_none(splan.alignment)
            align = int(align_v) if align_v is not None else 1
            stmts.append(
                CppVarDecl(
                    name=buf_name,
                    type=CppTemplateType(kind="raw_byte_buffer", name=raw_byte_buffer_type_name(sz)),
                    alignas=str(align) if align > 1 else "",
                    init_expr=CppInitializerList(elements=[]),
                )
            )
            for mem in splan.members:
                if mem.entity in emitted:
                    continue
                emitted.add(mem.entity)
                stmts.append(
                    lower_storage_member_binding(
                        program, mem, f"{buf_name}.data()", int_width, real_width, iife_capture=iife_capture
                    )
                )
        elif skind is StorageKind.CRAY_POINTEE:
            for mem in splan.members:
                emitted.add(mem.entity)
    return stmts
