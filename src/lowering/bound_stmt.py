"""Post-seal statement and declaration lowering from BoundProgram to CppIR."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, fields, is_dataclass, replace
import re

from src.abi.call_lowering import class_descriptor_arg, descriptor_value_expr
from src.abi.mangle import safe_ident
from src.abi.names import (
    absent_char_out_fn_name,
    default_int_type_name,
    default_logical_type_name,
    do_add_fn_name,
    do_trip_fn_name,
    ext_fn_name,
    make_char_out_slot_fn_name,
    module_namespace_name,
    raw_byte_buffer_type_name,
)
from src.abi.target import DEFAULT_TARGET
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
    CppConditional,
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
    CppDefinedIoWriteStmt,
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
    CppUsingStmt,
    CppVarDecl,
    CppWhereStmt,
    CppWhile,
    CppWriteStmt,
)
from src.hir.bound_program import BoundProgram, BoundReference, MissingBoundRecord
from src.hir.semantic_values import ConfigDomainStatus, EntityKind, InvalidSubdomainRecord
from src.lowering.bound_guards import (
    expr_const_in_domain,
    expr_rank_in_domain,
    expr_type_in_domain,
    guarded_case_value,
    guarded_case_value_or_none,
    guarded_comp_type_or_none,
)
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_builder import (
    UnsupportedConstructError,
    is_assignment_shaped_data_stmt,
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
    DtioItemPlan,
    IOPlan,
    Initializer,
    IntrinsicCallPlan,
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
    StorageMember,
)
from src.hir.semantic_values import (
    AssumedCharacterLength,
    ConstArrayValue,
    DeferredCharacterLength,
    DerivedTypeExpr,
    EntityID,
    FileID,
    GuardID,
    IntentMode,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    OriginID,
    PlanID,
    PlanFamily,
    ReferenceID,
    Role,
    ScopeID,
    ScopeKind,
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
    assumed_rank_vars: frozenset[str] = frozenset()
    select_assoc_entities: Mapping[str, EntityID] = field(default_factory=dict)
    local_vars: dict[str, str] = field(default_factory=dict)
    hoisted_save_entities: Mapping[EntityID, str] = field(default_factory=dict)
    is_module_scope: bool = False
    data_init_counter: int = 0
    where_tmp_counter: int = 0
    forall_tmp_counter: int = 0
    assign_labels: dict[str, tuple[int, ...]] = field(default_factory=dict)
    format_labels: Mapping[int, str] = field(default_factory=dict)
    assoc_entities: frozenset[str] = frozenset()
    assoc_conform_entities: frozenset[str] = frozenset()
    finit_local_zero: bool = False
    exit_cleanup_stmts: list[CppStatement] = field(default_factory=list)
    res_tmp_counter: list[int] = field(default_factory=lambda: [0])


def _assign_label_code_map(labels: tuple[int, ...]) -> dict[int, int]:
    """Map assigned label numbers to 1-based codes (ifort -i8 stores codes directly in the var)."""
    return {lbl: idx + 1 for idx, lbl in enumerate(labels)}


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


def collect_unit_format_labels(
    program: BoundProgram,
    unit: SourceNode,
) -> dict[int, str]:
    """Collect ``FORMAT`` label -> C++ format string mappings within *unit*."""
    ub = source_single_field(unit, "unit_body")
    if not isinstance(ub, SourceUnitBodySyntax):
        return {}
    formats_by_label: dict[int, str] = {}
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
        if stag == "Format":
            lbl = source_scalar_int(sn, "label", 0)
            fmt_s = source_scalar_str(sn, "format_string")
            if lbl > 0 and fmt_s:
                formats_by_label[lbl] = _fortran_fmt_to_cpp(fmt_s, from_format_stmt=True)
            return
        for fld in sn.fields:
            for it in fld.items:
                _walk_val(it)

    for bi in ub.source_order:
        if bi.phase is SourceUnitBodyPhase.CONTAINED_UNIT:
            continue
        _walk_val(bi.child)

    return formats_by_label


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
        arm_results: list[tuple[ArmID, list[CppStatement]]] = []
        for alt in item.alternatives:
            assert isinstance(alt.arm_id, ArmID)
            arm_stmts: list[CppStatement] = []
            for sub in alt.items:
                lower_bound_body_item(
                    program,
                    arena,
                    sub,
                    int_width,
                    real_width,
                    emitted_entities,
                    arm_stmts,
                    state=active_state,
                    enclosing_guard=alt.guard,
                )
            arm_results.append((alt.arm_id, arm_stmts))
        if not any(arm_stmts for _arm_id, arm_stmts in arm_results):
            return
        for arm_id, arm_stmts in arm_results:
            body_stmts.append(CppPreprocDirective(text=program.arm_directive(arm_id)))
            body_stmts.extend(arm_stmts)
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


def _decode_fortran_str_text(raw: str, *, escape_cpp: bool = True) -> tuple[bool, str]:
    """Decode a Fortran delimited string literal; return ``(was_quoted, text)``."""
    s = raw.strip()
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        inner = s[1:-1].replace("''", "'")
    elif len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        inner = s[1:-1].replace('""', '"')
    else:
        return False, s
    if escape_cpp:
        inner = inner.replace("\\", "\\\\").replace('"', '\\"')
    return True, inner


def _fortran_fmt_to_cpp(fmt: str, *, from_format_stmt: bool = False) -> str:
    if not fmt or fmt == "*":
        return "*"
    if not from_format_stmt:
        was_quoted, decoded = _decode_fortran_str_text(fmt, escape_cpp=True)
        if was_quoted:
            return f'"{decoded}"'
    escaped = fmt.replace("\\", "\\\\").replace('"', '\\"')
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


_LAST_REF_IDX_CID: object = None
_LAST_REF_IDX_VAL: tuple[
    dict[EntityID, list[tuple[ReferenceID, BoundReference]]],
    dict[object, list[tuple[ReferenceID, BoundReference]]],
    frozenset[EntityID],
    dict[object, list[EntityID]],
] | None = None


def _program_ref_index(
    program: BoundProgram,
) -> tuple[
    dict[EntityID, list[tuple[ReferenceID, BoundReference]]],
    dict[object, list[tuple[ReferenceID, BoundReference]]],
    frozenset[EntityID],
    dict[object, list[EntityID]],
]:
    """Build single-entry cached reference/storage/entity indices for *program*."""
    global _LAST_REF_IDX_CID, _LAST_REF_IDX_VAL
    if _LAST_REF_IDX_CID == program.compilation_id and _LAST_REF_IDX_VAL is not None:
        return _LAST_REF_IDX_VAL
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
    val = (refs_by_eid, refs_by_file, frozenset(shared_eids), entities_by_scope)
    _LAST_REF_IDX_CID = program.compilation_id
    _LAST_REF_IDX_VAL = val
    return val


def _entity_used_as_whole_array(
    program: BoundProgram,
    eid: EntityID,
    rank: int,
) -> bool:
    """Conservative allow-list: True unless every reference to *eid* is a rank-matching scalar element subscript."""
    from src.hir.semantic_builder import source_array_subscripts
    from src.hir.source_model import ActualKeywordToken, SourceActual, SourceSequenceValue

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
        from src.lowering.bound_guards import guarded_statements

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
                        from src.hir.source_model import SourceChoice, SourceMappingValue, SourceSequenceValue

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
                                ident_cx: set[str] = set()
                                _collect_expr_ident_names(program, comp_nodes_cx[0], ident_cx)
                                _collect_expr_ident_names(program, comp_nodes_cx[1], ident_cx)
                                if not ident_cx:
                                    from src.abi.names import complex_ctor_name
                                    from src.cpp_ir.expressions import CppAggregateInit
                                    from src.lowering.bound_array import explicit_kind_width

                                    r_cx = lower_bound_expr(program, comp_nodes_cx[0], int_width, real_width)
                                    i_cx = lower_bound_expr(program, comp_nodes_cx[1], int_width, real_width)
                                    w_cx = explicit_kind_width(tc.value) or real_width
                                    cx_lit_agg = CppAggregateInit(type_name=complex_ctor_name(w_cx), elements=[r_cx, i_cx])
                    for cc in active_consts:
                        inter = arena.and_(ts_guard, cc.guard)
                        if arena.satisfiable(inter) is not Proof.NO:
                            matched_const = True
                            if use_source_init_param:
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
                                        local_vars=state.local_vars or None,
                                        optional_bindings=state.optional_bindings,
                                    ).render()
                                else:
                                    lo_s = "1"
                                lo_is_one = (
                                    (bool(dim.lower_value.cases) and int(guarded_case_value(dim.lower_value)) == 1)
                                    or (not dim.lower_value.cases and not isinstance(dim.lower_expression, BoundExpression))
                                )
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
                            from src.cpp_ir.cpp_types import is_zero_fillable_local_element_type
                            from src.type_mapping import _array_shape_is_compile_time

                            if (
                                isinstance(cpp_t.element_type, CppFundamentalType)
                                and _array_shape_is_compile_time(cpp_t)
                                and not _entity_used_as_whole_array(program, eid, len(cpp_t.extents))
                            ):
                                cpp_t.local_inline_storage = True
                            elif (is_st_entry or state.finit_local_zero) and is_zero_fillable_local_element_type(
                                cpp_t.element_type
                            ):
                                cpp_t.zero_init = True
                        elif (
                            not state.is_module_scope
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
                            use_init = CppLiteral(value="{0}")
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
            and state.finit_local_zero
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
                    from src.cpp_ir.cpp_types import is_zero_fillable_local_element_type
                    from src.type_mapping import _array_shape_is_compile_time

                    if (
                        is_local_imp
                        and isinstance(cpp_t.element_type, CppFundamentalType)
                        and _array_shape_is_compile_time(cpp_t)
                        and not _entity_used_as_whole_array(program, eid, len(cpp_t.extents))
                    ):
                        cpp_t.local_inline_storage = True
                    elif (init_z or is_st_entry) and is_zero_fillable_local_element_type(cpp_t.element_type):
                        cpp_t.zero_init = True
                elif (
                    is_local_imp
                    and isinstance(c.value, IntrinsicTypeExpr)
                    and c.value.category in (
                        IntrinsicCategory.INTEGER,
                        IntrinsicCategory.REAL,
                        IntrinsicCategory.COMPLEX,
                        IntrinsicCategory.LOGICAL,
                    )
                ):
                    z_expr = CppLiteral(value="{0}")
                entries.append((inter, cpp_t, z_expr, False, is_st_entry))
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


def _toks_unit_step(st_toks: Sequence[str] | None) -> int | None:
    if not st_toks:
        return 1
    toks = [t.strip() for t in st_toks if t and t.strip()]
    if toks == ["1"]:
        return 1
    if toks == ["-1"] or toks == ["-", "1"]:
        return -1
    return None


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


def _collect_lhs_subscript_names(program: BoundProgram, nid: NodeID, out: set[str]) -> None:
    """Collect variable/array names referenced inside LHS subscript/member indices."""
    syn = program.node(nid).syntax.source
    sp = syn.node_id.structural_path
    tag = str(sp[1]) if len(sp) > 1 else ""
    if tag == "ArrayRef":
        arr_parts = source_array_subscripts(syn)
        if arr_parts is not None:
            for sub in arr_parts[1]:
                for child_s in (sub.expr_node, sub.lower_node, sub.upper_node, sub.step_node):
                    if child_s is not None:
                        _collect_expr_ident_names(program, child_s, out)
        return
    if tag in ("MemberAccess", "MemberArrayRef"):
        tgt_m = source_single_field(syn, "target")
        if isinstance(tgt_m, SourceChild):
            _collect_lhs_subscript_names(program, tgt_m.node_id, out)
        arr_parts_m = source_array_subscripts(syn)
        if arr_parts_m is not None:
            for sub in arr_parts_m[1]:
                for child_s in (sub.expr_node, sub.lower_node, sub.upper_node, sub.step_node):
                    if child_s is not None:
                        _collect_expr_ident_names(program, child_s, out)


def _swap_forall_outer_lhs_name(expr: CppExpression, snap_to_lhs: Mapping[str, str]) -> CppExpression:
    """Restore outer target container name from snapshot temp back to live LHS array."""
    from dataclasses import replace as _dc_replace_lhs
    if isinstance(expr, CppArrayRef):
        if expr.name in snap_to_lhs:
            return _dc_replace_lhs(expr, name=snap_to_lhs[expr.name])
    elif isinstance(expr, (CppFortranArrayRef, CppVariableRef, CppSubstringRef, CppSliceRef)):
        snap_key = expr.safe_name or expr.name
        if snap_key in snap_to_lhs:
            orig_n = snap_to_lhs[snap_key]
            return _dc_replace_lhs(expr, name=orig_n, safe_name=orig_n)
    if isinstance(expr, CppMemberAccess) and expr.target is not None:
        return _dc_replace_lhs(expr, target=_swap_forall_outer_lhs_name(expr.target, snap_to_lhs))
    if isinstance(expr, CppMethodCall) and expr.target is not None:
        return _dc_replace_lhs(expr, target=_swap_forall_outer_lhs_name(expr.target, snap_to_lhs))
    return expr


def _parse_toks_to_cpp(
    toks: Sequence[str],
    program: BoundProgram,
    scope_id: ScopeID | None,
    state: BoundLoweringState,
    int_width: int,
    real_width: int,
    *,
    where_loop_var: str | None = None,
    where_size_owner: list[CppExpression] | None = None,
) -> CppExpression:
    """Parse a recovered Fortran token slice (from ConstructTokenHeader) into a CppExpression."""
    from src.intrinsics import FORTRAN_INTRINSIC_TO_C, runtime_name
    from src.type_mapping import literal_to_cpp

    clean_toks = [t for t in toks if t and not t.isspace()]
    pos = [0]

    # Build quick entity lookup for scope_id + parent scopes + visible entities
    scope_entities: dict[str, tuple[EntityID, str, str, int]] = {}
    if scope_id is not None:
        walk_s: ScopeID | None = scope_id
        ordered_scopes: list[ScopeID] = []
        while walk_s is not None:
            ordered_scopes.append(walk_s)
            walk_s = walk_s.parent
        scope_depth = {s: i for i, s in enumerate(ordered_scopes)}
        best_depth: dict[str, int] = {}
        for ent in program.entities:
            eid = ent.entity_id
            d_s = scope_depth.get(eid.scope, 999)
            try:
                np = program.single_name_for(eid)
            except (MissingBoundRecord, ValueError):
                continue
            try:
                v_key = source_scalar_str(program.node(eid.declaration_node).syntax.source, "name").strip().lower() if eid.declaration_node is not None else np.emitted_name.lower()
            except MissingBoundRecord:
                v_key = np.emitted_name.lower()
            v_key = v_key or np.emitted_name.lower()
            rk = 0
            if ent.declarations and ent.declarations[0].shape.cases:
                sh = guarded_case_value_or_none(ent.declarations[0].shape)
                if isinstance(sh, ShapeSpec):
                    rk = len(sh.dimensions)
            prev_d = best_depth.get(v_key, 1000)
            if d_s < prev_d:
                best_depth[v_key] = d_s
                scope_entities[v_key] = (eid, np.emitted_name, np.module_name, rk)

    def _peek() -> str | None:
        return clean_toks[pos[0]] if pos[0] < len(clean_toks) else None

    def _peek_low() -> str | None:
        t = _peek()
        return t.lower() if t is not None else None

    def _consume() -> str:
        t = clean_toks[pos[0]]
        pos[0] += 1
        return t

    # Handle dotted operators split across tokens: ['.', 'and', '.'] -> '.and.'
    merged_toks: list[str] = []
    mi = 0
    while mi < len(clean_toks):
        if (
            clean_toks[mi] == "."
            and mi + 2 < len(clean_toks)
            and clean_toks[mi + 1].isalpha()
            and clean_toks[mi + 2] == "."
        ):
            merged_toks.append("." + clean_toks[mi + 1].lower() + ".")
            mi += 3
        elif (
            clean_toks[mi] in ("/", "=", "<", ">", "*")
            and mi + 1 < len(clean_toks)
            and clean_toks[mi] + clean_toks[mi + 1] in ("/=", "==", "<=", ">=", "**")
        ):
            merged_toks.append(clean_toks[mi] + clean_toks[mi + 1])
            mi += 2
        else:
            merged_toks.append(clean_toks[mi])
            mi += 1
    clean_toks = merged_toks

    def _parse_expr(min_prec: int = 0) -> CppExpression:
        lhs = _parse_unary()
        op_table: dict[str, tuple[int, str, bool]] = {
            ".eqv.": (1, " == ", False),
            ".neqv.": (1, " != ", False),
            ".or.": (2, " || ", False),
            ".and.": (3, " && ", False),
            "==": (4, " == ", False),
            ".eq.": (4, " == ", False),
            "/=": (4, " != ", False),
            ".ne.": (4, " != ", False),
            "<": (4, " < ", False),
            ".lt.": (4, " < ", False),
            "<=": (4, " <= ", False),
            ".le.": (4, " <= ", False),
            ">": (4, " > ", False),
            ".gt.": (4, " > ", False),
            ">=": (4, " >= ", False),
            ".ge.": (4, " >= ", False),
            "+": (5, " + ", False),
            "-": (5, " - ", False),
            "*": (6, " * ", False),
            "/": (6, " / ", False),
            "**": (7, "**", True),
        }
        while True:
            olow = _peek_low()
            if olow is None or olow not in op_table:
                break
            prec, cpp_op, right_assoc = op_table[olow]
            if prec < min_prec:
                break
            _consume()
            rhs = _parse_expr(prec if right_assoc else prec + 1)
            if cpp_op == "**":
                lhs = CppFunctionCall(name=runtime_name("POW", int_width, real_width), args=[lhs, rhs], is_intrinsic=True)
            else:
                lhs = CppBinaryOp(left=lhs, op=cpp_op, right=rhs)
        return lhs

    def _parse_unary() -> CppExpression:
        olow = _peek_low()
        if olow == "-":
            _consume()
            return CppUnaryOp(op="-", operand=_parse_unary())
        if olow == "+":
            _consume()
            return _parse_unary()
        if olow == ".not.":
            _consume()
            return CppUnaryOp(op="!", operand=_parse_unary())
        return _parse_primary()

    def _parse_primary() -> CppExpression:
        t = _peek()
        if t is None:
            return CppLiteral(value="0", lit_type="INTEGER")
        if t == "(":
            _consume()
            inner = _parse_expr(0)
            if _peek() == ")":
                _consume()
            return CppParenExpr(inner=inner)
        _consume()
        tl = t.lower()
        if tl in (".true.", ".false."):
            return CppLiteral(value="true" if tl == ".true." else "false", lit_type="LOGICAL")
        if (t.startswith("'") and t.endswith("'")) or (t.startswith('"') and t.endswith('"')):
            cv = literal_to_cpp("CHARACTER", t) or '""'
            return CppStringLiteral(value=cv)
        if t[0].isdigit() or t[0] == ".":
            lit_cpp = literal_to_cpp("DOUBLE" if "d" in tl else ("REAL" if ("." in t or "e" in tl) else "INTEGER"), t.replace("d", "e").replace("D", "E"))
            return CppLiteral(value=lit_cpp or t, lit_type="REAL" if ("." in t or "e" in tl or "d" in tl) else "INTEGER")
        ident_l = tl
        if _peek() == "(":
            _consume()
            args_e: list[CppExpression] = []
            if _peek() != ")":
                while True:
                    args_e.append(_parse_expr(0))
                    if _peek() == ",":
                        _consume()
                    else:
                        break
            if _peek() == ")":
                _consume()
            if ident_l in state.local_vars:
                vname_m = state.local_vars[ident_l]
                return CppFortranArrayRef(name=vname_m, safe_name=vname_m, indices=args_e)
            ent_info = scope_entities.get(ident_l)
            if ent_info is not None and ent_info[3] > 0:
                _, en_m, mod_m, _ = ent_info
                return CppFortranArrayRef(name=en_m, safe_name=en_m, module_name=mod_m, indices=args_e)
            intr_up = ident_l.upper()
            if intr_up in FORTRAN_INTRINSIC_TO_C or intr_up in ("REAL", "INT", "ABS", "MOD", "MIN", "MAX"):
                return CppFunctionCall(name=runtime_name(intr_up, int_width, real_width), args=args_e, is_intrinsic=True)
            return CppFunctionCall(name=ident_l, args=args_e)
        if ident_l in state.local_vars:
            vref: CppExpression = CppVariableRef(name=state.local_vars[ident_l])
            rk_v = 0
        elif ident_l in scope_entities:
            _, en_v, mod_v, rk_v = scope_entities[ident_l]
            vref = CppVariableRef(name=en_v, module_name=mod_v)
        else:
            vref = CppVariableRef(name=ident_l)
            rk_v = 0
        if where_loop_var is not None and rk_v > 0:
            if where_size_owner is not None and not where_size_owner:
                where_size_owner.append(vref)
            return CppMethodCall(
                target=vref,
                method="flat_elem",
                args=[CppBinaryOp(left=CppVariableRef(name=where_loop_var), op=" - ", right=CppLiteral(value="1", lit_type="INTEGER"))],
            )
        return vref

    return _parse_expr(0)


def _cpp_node_refs_var(node: object, var_name: str) -> bool:
    """Return True if *node* references variable *var_name*."""
    stack: list[object] = [node]
    while stack:
        cur = stack.pop()
        if cur is None or isinstance(cur, (str, int, float, bool, bytes)):
            continue
        if isinstance(cur, CppVariableRef):
            if cur.name == var_name:
                return True
            continue
        if isinstance(cur, CppLiteral):
            if re.search(rf"\b{re.escape(var_name)}\b", cur.value):
                return True
            continue
        if isinstance(cur, (tuple, list)):
            stack.extend(cur)
        elif is_dataclass(cur):
            for f in fields(cur):
                stack.append(getattr(cur, f.name))
    return False


def _cpp_expr_or_stmts_may_modify(stmts: Sequence[CppStatement], var_name: str) -> bool:
    """Conservatively return True if any lowered statement/expression in *stmts* may modify *var_name*."""
    var_pat = re.compile(rf"\b{re.escape(var_name)}\b")
    stack: list[object] = list(stmts)
    while stack:
        cur = stack.pop()
        if cur is None or isinstance(cur, (str, int, float, bool, bytes)):
            continue
        if isinstance(cur, (CppReadStmt, CppInquireStmt, CppOpenStmt, CppCloseStmt, CppIolengthStmt)):
            return True
        if isinstance(cur, CppFor):
            if (cur.init and var_pat.search(cur.init)) or (cur.incr and var_pat.search(cur.incr)):
                return True
        elif isinstance(cur, CppBinaryOp):
            if cur.op.strip() in ("=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>="):
                if _cpp_node_refs_var(cur.left, var_name):
                    return True
        elif isinstance(cur, CppUnaryOp):
            if cur.op.strip() in ("++", "--", "&"):
                if _cpp_node_refs_var(cur.operand, var_name):
                    return True
        elif isinstance(cur, (CppF2CArg, CppF2CAbiCall)):
            if _cpp_node_refs_var(cur, var_name):
                return True
        elif isinstance(cur, CppFunctionCall) and not cur.is_intrinsic:
            if _cpp_node_refs_var(cur.args, var_name):
                return True
        elif isinstance(cur, CppLiteral):
            if var_pat.search(cur.value):
                return True
        if isinstance(cur, (tuple, list)):
            stack.extend(cur)
        elif is_dataclass(cur):
            for f in fields(cur):
                stack.append(getattr(cur, f.name))
    return False


def _is_loop_invariant_end(
    program: BoundProgram,
    arena: GuardArena,
    end_fld: object,
    end_expr: CppExpression,
    body: Sequence[CppStatement],
    var_cpp: str,
) -> bool:
    """Return True if *end_expr* is a scalar variable guaranteed invariant across *body*."""
    if not isinstance(end_expr, CppVariableRef) or end_expr.name == var_cpp:
        return False
    if not isinstance(end_fld, SourceChild):
        return False
    bnode = program.node(end_fld.node_id)
    if not isinstance(bnode.records, tuple):
        return False
    ref_id = next((rec for rec in bnode.records if isinstance(rec, ReferenceID)), None)
    if ref_id is None:
        return False
    bref = program.reference(ref_id)
    if len(bref.targets.cases) != 1:
        return False
    target_eid = guarded_case_value(bref.targets)
    if not program.has_entity(target_eid):
        return False
    decls = program.entity(target_eid).declarations
    if len(decls) != 1:
        return False
    role = guarded_case_value_or_none(decls[0].role, arena.true(), arena)
    if role is None:
        return False
    if role.parameter:
        return True
    if role.pointer or role.target or role.allocatable or role.volatile:
        return False
    if role.dummy:
        return role.intent is IntentMode.IN and not role.optional
    if role.entity_kind is not EntityKind.DATA or target_eid.scope.kind is not ScopeKind.PROCEDURE:
        return False
    if role.save:
        return False
    if any(m.entity == target_eid for sp in program.storage_for_scope(target_eid.scope) for m in sp.members):
        return False
    return not _cpp_expr_or_stmts_may_modify(body, end_expr.name)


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

    hdr_do = program.construct_header(syntax.node_id)
    if hdr_do is not None and hdr_do.do_concurrent_controls:
        ref_id_dc = next(
            (rec for rec in bnode_records if isinstance(rec, ReferenceID)),
            None,
        ) if isinstance(bnode_records, tuple) else None
        bref_dc = program.reference(ref_id_dc) if ref_id_dc is not None else None
        dc_scope = guarded_case_value(bref_dc.targets).scope if (bref_dc is not None and bref_dc.targets.cases) else None
        if hdr_do.do_concurrent_mask:
            mask_cpp = _parse_toks_to_cpp(hdr_do.do_concurrent_mask, program, dc_scope, state, int_width, real_width)
            body = [CppIf(cond_obj=mask_cpp, then_body=body)]
        for ctrl_var, s_toks, e_toks, st_toks in reversed(hdr_do.do_concurrent_controls):
            ctrl_cpp = state.local_vars.get(ctrl_var, ctrl_var)
            if ctrl_var not in state.local_vars and dc_scope is not None:
                for ent in program.entities:
                    if ent.entity_id.scope == dc_scope and ent.entity_id.declaration_node is not None:
                        try:
                            dname_e = source_scalar_str(program.node(ent.entity_id.declaration_node).syntax.source, "name").strip().lower()
                        except MissingBoundRecord:
                            continue
                        if dname_e == ctrl_var:
                            ctrl_cpp = program.single_name_for(ent.entity_id).emitted_name
                            break
            s_expr = _parse_toks_to_cpp(s_toks, program, dc_scope, state, int_width, real_width).render()
            e_expr = _parse_toks_to_cpp(e_toks, program, dc_scope, state, int_width, real_width).render()
            st_expr = _parse_toks_to_cpp(st_toks, program, dc_scope, state, int_width, real_width).render() if st_toks else None
            st_unit = _toks_unit_step(st_toks)
            st_cls = _step_sign_class(st_expr)
            if st_cls == "pos":
                incr_dc = f"++{ctrl_cpp}" if st_unit == 1 else f"{ctrl_cpp} += {st_expr}"
                cond_dc: CppExpression = CppBinaryOp(left=CppVariableRef(name=ctrl_cpp), op=" <= ", right=CppLiteral(value=e_expr))
                body = [CppFor(init=f"{ctrl_cpp} = {s_expr}", cond_obj=cond_dc, incr=incr_dc, body=body)]
            elif st_cls == "neg":
                incr_dc = f"--{ctrl_cpp}" if st_unit == -1 else f"{ctrl_cpp} += ({st_expr})"
                cond_dc = CppBinaryOp(left=CppVariableRef(name=ctrl_cpp), op=" >= ", right=CppLiteral(value=e_expr))
                body = [CppFor(init=f"{ctrl_cpp} = {s_expr}", cond_obj=cond_dc, incr=incr_dc, body=body)]
            else:
                st_val = st_expr or "1"
                cond_dc = CppLiteral(value=f"(({st_val}) > 0 ? {ctrl_cpp} <= ({e_expr}) : {ctrl_cpp} >= ({e_expr}))")
                body = [CppFor(init=f"{ctrl_cpp} = {s_expr}", cond_obj=cond_dc, incr=f"{ctrl_cpp} += ({st_val})", body=body)]
        return _wrap_construct_name_for(body, cname)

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
    loop_type_expr: object
    if len(bref.value_type.cases) == 1:
        loop_type_expr = guarded_case_value(bref.value_type)
        loop_cpp_type = _type_expr_to_cpp(loop_type_expr, int_width, real_width, program=program)
    else:
        loop_type_expr = guarded_comp_type_or_none(bref.value_type, program.node(syntax.node_id).source_guard, arena)
        _case_sizes = [
            getattr(_type_expr_to_cpp(c.value, int_width, real_width, program=program), "size", 0) or int_width
            for c in bref.value_type.cases
        ]
        loop_cpp_type = CppFundamentalType(name=f"decltype({var_cpp})", size=min(_case_sizes))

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
                f"{do_trip_fn_name()}(static_cast<{var_c_t}>({start_s}), "
                f"static_cast<{var_c_t}>({end_s}), {step_n})"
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
            incr_s = f"++{it_n}, {var_cpp} = {do_add_fn_name()}({var_cpp}, {step_n})"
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
    if not _is_compile_time_constant_str(end_s) and not _is_loop_invariant_end(
        program, arena, end_fld, end_expr, body, var_cpp
    ):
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

    def _eval_case_const(bound_nid: NodeID) -> int | bool | None:
        cv = expr_const_in_domain(program, bound_nid)
        if isinstance(cv, (bool, int)):
            return cv
        bn = program.node(bound_nid)
        syn = bn.syntax.source
        sp = syn.node_id.structural_path
        t_tag = str(sp[1]) if len(sp) > 1 else ""
        if t_tag == "Literal":
            lt = source_scalar_str(syn, "lit_type").strip().upper()
            raw_v = source_scalar_str(syn, "value").strip()
            if lt == "INTEGER":
                try:
                    return int(raw_v.split("_", 1)[0])
                except ValueError:
                    return None
            if lt == "LOGICAL":
                low_v = raw_v.lower()
                if low_v in (".true.", "true"):
                    return True
                if low_v in (".false.", "false"):
                    return False
        elif t_tag == "Identifier":
            ref_id = (
                next((r for r in bn.records if isinstance(r, ReferenceID)), None)
                if isinstance(bn.records, tuple)
                else None
            )
            if ref_id is not None:
                eid = guarded_case_value_or_none(program.reference(ref_id).targets, bn.source_guard, arena)
                if eid is not None and program.has_entity(eid):
                    ent = program.entity(eid)
                    if ent.declarations:
                        d_role = guarded_case_value_or_none(ent.declarations[0].role, bn.source_guard, arena)
                        d_cv_gv = program.constant_value(eid)
                        d_cv = (
                            guarded_case_value_or_none(d_cv_gv, bn.source_guard, arena)
                            if d_cv_gv is not None and d_cv_gv.cases
                            else None
                        )
                        if d_role is not None and d_role.parameter and isinstance(d_cv, (bool, int)):
                            return d_cv
        elif t_tag == "UnaryOp":
            op_s = source_scalar_str(syn, "op").strip()
            op_fld = source_single_field(syn, "operand")
            if isinstance(op_fld, SourceChild):
                sub_v = _eval_case_const(op_fld.node_id)
                if type(sub_v) is int:
                    if op_s == "-":
                        return -sub_v
                    if op_s == "+":
                        return sub_v
        elif t_tag == "BinaryOp":
            op_s = source_scalar_str(syn, "op").strip()
            lf = source_single_field(syn, "left")
            rf = source_single_field(syn, "right")
            if isinstance(lf, SourceChild) and isinstance(rf, SourceChild):
                lv = _eval_case_const(lf.node_id)
                rv = _eval_case_const(rf.node_id)
                if type(lv) is int and type(rv) is int:
                    if op_s == "+":
                        return lv + rv
                    if op_s == "-":
                        return lv - rv
                    if op_s == "*":
                        return lv * rv
                    if op_s == "/" and rv != 0:
                        return int(lv / rv)
        return None

    has_nonconst_case = any(
        _eval_case_const(b) is None
        for sels, _ in case_pairs
        for low_id, high_id in sels
        for b in (low_id, high_id)
        if b is not None
    )

    result: list[CppStatement]
    if has_open or is_char or has_nonconst_case:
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

            def _case_bound_text(bound_nid: NodeID) -> str:
                cv = _eval_case_const(bound_nid)
                if isinstance(cv, bool):
                    return "true" if cv else "false"
                if isinstance(cv, int):
                    return str(cv)
                return lower_bound_expr(
                    program,
                    bound_nid,
                    int_width,
                    real_width,
                    local_vars=state.local_vars or None,
                    optional_bindings=state.optional_bindings,
                ).render()

            labels: list[str] = []
            for low_id, high_id in sels:
                assert low_id is not None and high_id is not None
                lo_txt = _case_bound_text(low_id)
                hi_txt = _case_bound_text(high_id)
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
        if arr_parts is not None and arr_parts[0] and arr_parts[0].strip():
            out.add(arr_parts[0].strip().lower())
    elif tag == "SubstringRef":
        from src.hir.semantic_builder import source_substring_parts
        sub_parts = source_substring_parts(syn)
        if sub_parts is not None and sub_parts[0] and sub_parts[0].strip():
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
            assign_plan = program.call_plan_for_node(val.node_id)
            if assign_plan is not None and assign_plan.variant.cases:
                from src.hir.semantic_plans import (
                    BoundProcedureTarget,
                    CallVariant,
                    ExternalContract,
                    LinkageKind,
                    PassingKind,
                    ProcedurePlan,
                )
                var_case = guarded_case_value_or_none(assign_plan.variant, bnode.source_guard)
                if isinstance(var_case, CallVariant):
                    slot_vals = [lhs_elem, rhs_elem]
                    call_args_w: list[CppExpression] = []
                    len_args_w: list[CppExpression] = []
                    for s_idx, sgv in enumerate(assign_plan.argument_slots):
                        if s_idx >= len(slot_vals):
                            break
                        ac = guarded_case_value_or_none(sgv, bnode.source_guard)
                        sv = slot_vals[s_idx]
                        if ac is not None and ac.representation is PassingKind.BY_VALUE:
                            call_args_w.append(sv)
                        else:
                            if not isinstance(sv, (CppVariableRef, CppArrayRef, CppMemberAccess)) and not (
                                isinstance(sv, CppMethodCall) and sv.method == "flat_elem"
                            ):
                                state.where_tmp_counter += 1
                                r_tmp = f"_f2c_wrhs_{state.where_tmp_counter}"
                                tmp_t: CppType = CppFundamentalType("auto", 0)
                                if ac is not None and ac.dummy_rank == 0:
                                    ft_w = ac.dummy_type
                                    if (
                                        isinstance(ft_w, (IntrinsicTypeExpr, DerivedTypeExpr))
                                        and not (
                                            isinstance(ft_w, IntrinsicTypeExpr)
                                            and ft_w.category is IntrinsicCategory.CHARACTER
                                        )
                                        and not (isinstance(ft_w, DerivedTypeExpr) and ft_w.polymorphic)
                                    ):
                                        tmp_t = type_expr_to_cpp(ft_w, int_width, real_width, program=program)
                                out.append(
                                    CppVarDecl(
                                        name=r_tmp,
                                        type=tmp_t,
                                        init_expr=sv,
                                    )
                                )
                                sv = CppVariableRef(name=r_tmp)
                            call_args_w.append(CppF2CArg(inner=sv, int_width=int_width, real_width=real_width))
                        if ac is not None and ac.hidden_char_len_needed:
                            from src.type_mapping import f2c_len_type_name
                            len_args_w.append(
                                CppStaticCast(
                                    target_type=f2c_len_type_name(),
                                    inner=CppMethodCall(target=sv, method="size", args=[]),
                                )
                            )
                    all_w_args = [*call_args_w, *len_args_w]
                    if isinstance(var_case.target, BoundProcedureTarget):
                        pplan_w = program.operation(var_case.target.procedure_plan)
                        if isinstance(pplan_w, ProcedurePlan) and pplan_w.linkage is LinkageKind.INTERNAL:
                            inv_w: CppExpression = CppFunctionCall(
                                name=program.single_name_for(var_case.target.entity).emitted_name,
                                args=all_w_args,
                            )
                        else:
                            abi_n_w = pplan_w.fixed_abi_name if isinstance(pplan_w, ProcedurePlan) else program.single_name_for(var_case.target.entity).emitted_name
                            inv_w = CppF2CAbiCall(name="", symbol=DEFAULT_TARGET.source_symbol(abi_n_w), args=all_w_args)
                    elif isinstance(var_case.target, ExternalContract):
                        inv_w = CppF2CAbiCall(name="", symbol=DEFAULT_TARGET.source_symbol(var_case.target.fixed_abi_name), args=all_w_args)
                    else:
                        inv_w = CppBinaryOp(left=lhs_elem, op=" = ", right=rhs_elem)
                    if isinstance(inv_w, (CppFunctionCall, CppF2CAbiCall)):
                        out.append(CppExprStmt(expr_obj=inv_w))
                        return
            out.append(CppExprStmt(expr_obj=CppBinaryOp(left=lhs_elem, op=" = ", right=rhs_elem)))
            return
        lower_bound_body_item(program, arena, val, int_width, real_width, emitted_entities, out, state=state)

    for it in items:
        _visit(it)
    return out


def _find_descendant_scope(program: BoundProgram, root: object) -> ScopeID | None:
    """Find the enclosing ScopeID from any ReferenceID under *root*."""
    stack: list[object] = [root]
    while stack:
        cur = stack.pop()
        if isinstance(cur, SourceChild):
            bn = program.node(cur.node_id)
            if isinstance(bn.records, tuple):
                for rec in bn.records:
                    if isinstance(rec, ReferenceID) and program.reference(rec).targets.cases:
                        return guarded_case_value(program.reference(rec).targets).scope
            for fld in bn.syntax.source.fields:
                stack.extend(fld.items)
        elif isinstance(cur, SourceSequenceValue):
            stack.extend(cur.items)
        elif isinstance(cur, SourceChoice):
            for alt in cur.alternatives:
                stack.extend(alt.items)
        elif isinstance(cur, SourceFieldValueChoice):
            for valt in cur.alternatives:
                stack.append(valt.value)
        elif isinstance(cur, SourceMappingValue):
            for me in cur.entries:
                stack.append(me.value)
    return None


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
    hdr_w = program.construct_header(syntax.node_id)
    if hdr_w is not None and hdr_w.where_elsewhere_headers:
        w_scope = _find_descendant_scope(program, mask_f)
        if w_scope is None:
            for b_it in source_field(syntax, "body"):
                w_scope = _find_descendant_scope(program, b_it)
                if w_scope is not None:
                    break
        ew_hdrs = sorted(hdr_w.where_elsewhere_headers, key=lambda x: x[0])
        grouped: list[list[object]] = [[] for _ in ew_hdrs]

        def _item_start_line(ew_obj: object) -> int:
            if isinstance(ew_obj, SourceChild):
                return program.node(ew_obj.node_id).syntax.source.origin.source_span.start_line
            if isinstance(ew_obj, SourceSequenceValue):
                for sub_o in ew_obj.items:
                    ln_o = _item_start_line(sub_o)
                    if ln_o > 0:
                        return ln_o
            return 0

        for ew_item in source_field(syntax, "elsewhere_body"):
            ln_it = _item_start_line(ew_item)
            tgt_grp = 0
            for gi, (hdr_ln, _hdr_toks) in enumerate(ew_hdrs):
                if ln_it >= hdr_ln:
                    tgt_grp = gi
            grouped[tgt_grp].append(ew_item)

        for (_hdr_ln, hdr_toks), grp_items in zip(ew_hdrs, grouped):
            ew_stmts = _lower_where_branch_stmts(
                program, arena, grp_items, loop_var, prelude, int_width, real_width, emitted_entities, state
            )
            if hdr_toks:
                owner_box: list[CppExpression] = []
                ew_mask_expr = _parse_toks_to_cpp(
                    hdr_toks,
                    program,
                    w_scope,
                    state,
                    int_width,
                    real_width,
                    where_loop_var=loop_var,
                    where_size_owner=owner_box,
                )
                if size_owner is None and owner_box:
                    size_owner = owner_box[0]
                elsewhere_list.append(CppElsewhere(mask=ew_mask_expr.render(), body=ew_stmts))
            else:
                elsewhere_list.append(CppElsewhere(mask=None, body=ew_stmts))
    else:
        unmasked_ew_items: list[SourceChild] = []

        def _flush_unmasked_ew() -> None:
            if unmasked_ew_items:
                ew_stmts = _lower_where_branch_stmts(
                    program, arena, unmasked_ew_items, loop_var, prelude, int_width, real_width, emitted_entities, state
                )
                elsewhere_list.append(CppElsewhere(mask=None, body=ew_stmts))
                unmasked_ew_items.clear()

        for ew_item in source_field(syntax, "elsewhere_body"):
            if isinstance(ew_item, SourceChild):
                unmasked_ew_items.append(ew_item)
            elif isinstance(ew_item, SourceSequenceValue) and len(ew_item.items) >= 2:
                cond_v, ew_body_v = ew_item.items[0], ew_item.items[1]
                if isinstance(cond_v, SourceChild):
                    _flush_unmasked_ew()
                    ew_mask_e, ew_owner = _lower_where_elem(
                        program, cond_v.node_id, loop_var, prelude, state, int_width, real_width
                    )
                    if size_owner is None:
                        size_owner = ew_owner
                    ew_stmts = _lower_where_branch_stmts(
                        program, arena, (ew_body_v,), loop_var, prelude, int_width, real_width, emitted_entities, state
                    )
                    elsewhere_list.append(CppElsewhere(mask=ew_mask_e.render(), body=ew_stmts))
                elif isinstance(ew_body_v, SourceChild):
                    unmasked_ew_items.append(ew_body_v)
                else:
                    _flush_unmasked_ew()
                    ew_stmts = _lower_where_branch_stmts(
                        program, arena, (ew_body_v,), loop_var, prelude, int_width, real_width, emitted_entities, state
                    )
                    elsewhere_list.append(CppElsewhere(mask=None, body=ew_stmts))
        _flush_unmasked_ew()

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


def _try_lower_elem_substr_write(
    program: BoundProgram,
    tgt_syn_raw: SourceNode,
    val_node_id: NodeID,
    lhs_lvars: Mapping[str, str] | None,
    rhs_lvars: Mapping[str, str] | None,
    int_width: int,
    real_width: int,
    active_state: BoundLoweringState,
) -> list[CppStatement] | None:
    """Lower CHARACTER array-section substring assignment to ``ELEM_SUBSTR_WRITE``."""
    from src.hir.semantic_builder import source_substring_parts

    sp_parts = source_substring_parts(tgt_syn_raw)
    if sp_parts is None or sp_parts[1] is None or expr_rank_in_domain(program, sp_parts[1]) <= 0:
        return None
    _bn, base_tid, lo_nid, hi_nid = sp_parts
    assert base_tid is not None
    sec_e = lower_bound_expr(
        program,
        base_tid,
        int_width,
        real_width,
        local_vars=lhs_lvars,
        is_lhs=True,
        optional_bindings=active_state.optional_bindings,
        non_ptr_shadows=active_state.non_ptr_shadows,
    )
    lo_e = (
        lower_bound_expr(program, lo_nid, int_width, real_width, local_vars=lhs_lvars, optional_bindings=active_state.optional_bindings)
        if lo_nid is not None
        else CppLiteral(value="1", lit_type="INTEGER")
    )
    hi_e = (
        lower_bound_expr(program, hi_nid, int_width, real_width, local_vars=lhs_lvars, optional_bindings=active_state.optional_bindings)
        if hi_nid is not None
        else CppLiteral(value="-1", lit_type="INTEGER")
    )
    rhs_es = lower_bound_expr(
        program,
        val_node_id,
        int_width,
        real_width,
        local_vars=rhs_lvars,
        optional_bindings=active_state.optional_bindings,
        non_ptr_shadows=active_state.non_ptr_shadows,
    )
    return [
        CppExprStmt(
            expr_obj=CppFunctionCall(
                name=runtime_name("ELEM_SUBSTR_WRITE", int_width, real_width),
                args=[sec_e, lo_e, hi_e, rhs_es],
                is_intrinsic=True,
            )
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
    hdr_fa = program.construct_header(syntax.node_id)
    if hdr_fa is not None and hdr_fa.forall_controls:
        fa_scope: ScopeID | None = None
        for b_item in source_field(syntax, "body"):
            if isinstance(b_item, SourceChild):
                b_recs = program.node(b_item.node_id).records
                for rec_f in (b_recs if isinstance(b_recs, tuple) else ()):
                    if isinstance(rec_f, ReferenceID) and program.reference(rec_f).targets.cases:
                        fa_scope = guarded_case_value(program.reference(rec_f).targets).scope
                        break
            if fa_scope is not None:
                break
        for vname, s_toks, e_toks, st_toks in hdr_fa.forall_controls:
            start_s = _parse_toks_to_cpp(s_toks, program, fa_scope, state, int_width, real_width).render() if s_toks else "1"
            end_s = _parse_toks_to_cpp(e_toks, program, fa_scope, state, int_width, real_width).render() if e_toks else "1"
            step_s = _parse_toks_to_cpp(st_toks, program, fa_scope, state, int_width, real_width).render() if st_toks else "1"
            indices.append(CppForallIndex(var=vname, start=start_s, end=end_s, step=step_s))
            fa_lvars[vname] = vname
    else:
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
                    lhs_sub_names: set[str] = set()
                    rhs_names: set[str] = set()
                    _collect_expr_ident_names(program, tgt_f.node_id, lhs_names)
                    _collect_lhs_subscript_names(program, tgt_f.node_id, lhs_sub_names)
                    _collect_expr_ident_names(program, val_f.node_id, rhs_names)
                    alias_names = sorted(
                        n for n in (lhs_names & (rhs_names | lhs_sub_names))
                        if n not in snap_map and n not in fa_lvars
                    )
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
                        snap_rev = {v: fa_lvars.get(k, k) for k, v in snap_map.items()}
                        tgt_sn_fa = program.node(tgt_f.node_id).syntax.source
                        tgt_sp_fa = tgt_sn_fa.node_id.structural_path
                        if str(tgt_sp_fa[1] if len(tgt_sp_fa) > 1 else "") == "SubstringRef":
                            esw = _try_lower_elem_substr_write(
                                program,
                                tgt_sn_fa,
                                val_f.node_id,
                                fa_lvars or None,
                                rhs_lvars or None,
                                int_width,
                                real_width,
                                active_state=fa_state,
                            )
                            if esw is not None:
                                body_stmts.extend(esw)
                                continue
                        lhs_e = _swap_forall_outer_lhs_name(
                            lower_bound_expr(
                                program, tgt_f.node_id, int_width, real_width,
                                local_vars=rhs_lvars or None, is_lhs=True,
                                optional_bindings=state.optional_bindings,
                            ),
                            snap_rev,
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
    tsyn = program.node(tgt_id).syntax.source
    if source_scalar_bool(anode, "selector_parenthesized", False) or source_scalar_bool(
        tsyn, "parenthesized", False
    ):
        return False
    tsp = tsyn.node_id.structural_path
    ttag = str(tsp[1]) if len(tsp) > 1 else ""
    if ttag == "Identifier":
        return True
    if ttag == "MemberAccess":
        return True
    if ttag == "ArrayRef":
        arr_parts = source_array_subscripts(tsyn)
        if arr_parts is not None and any(sub.is_range or getattr(sub, "is_vector", False) for sub in arr_parts[1]):
            return False
        tgt_t_ar = expr_type_in_domain(program, tgt_id)
        if isinstance(tgt_t_ar, UnlimitedPolymorphicTypeExpr) or (
            isinstance(tgt_t_ar, DerivedTypeExpr) and tgt_t_ar.polymorphic
        ):
            return False
        return True
    if ttag == "FunctionCall":
        bnode = program.node(tgt_id)
        if isinstance(bnode.records, tuple) and any(isinstance(r, ReferenceID) for r in bnode.records):
            tgt_t_fc = expr_type_in_domain(program, tgt_id)
            if isinstance(tgt_t_fc, UnlimitedPolymorphicTypeExpr) or (
                isinstance(tgt_t_fc, DerivedTypeExpr) and tgt_t_fc.polymorphic
            ):
                return False
            return expr_rank_in_domain(program, tgt_id) == 0
        return False
    return False


def _is_scalar_ptr_selector(
    program: BoundProgram,
    tgt_id: NodeID,
    source_guard: GuardID,
    non_ptr_shadows: frozenset[str],
) -> bool:
    """Return True if *tgt_id* evaluates to an un-dereferenced ``f2c::scalar_ptr<T>``."""
    if expr_rank_in_domain(program, tgt_id) != 0:
        return False
    tgt_t = expr_type_in_domain(program, tgt_id)
    if isinstance(tgt_t, UnlimitedPolymorphicTypeExpr) or (
        isinstance(tgt_t, DerivedTypeExpr) and tgt_t.polymorphic
    ):
        return False
    if isinstance(tgt_t, IntrinsicTypeExpr) and tgt_t.category is IntrinsicCategory.CHARACTER:
        return False
    bnode = program.node(tgt_id)
    syn = bnode.syntax.source
    sp = syn.node_id.structural_path
    tag = str(sp[1]) if len(sp) > 1 else ""
    if tag == "Identifier":
        iname = (source_scalar_str(syn, "name") or source_scalar_str(syn, "base_name")).strip().lower()
        if iname in non_ptr_shadows:
            return False
        ref_id = (
            next((r for r in bnode.records if isinstance(r, ReferenceID)), None)
            if isinstance(bnode.records, tuple)
            else None
        )
        if ref_id is None:
            return False
        bref = program.reference(ref_id)
        if not bref.targets.cases:
            return False
        eid = guarded_case_value(bref.targets, source_guard)
        decls = program.entity(eid).declarations
        if not decls:
            return False
        role = guarded_case_value_or_none(decls[0].role, source_guard)
        return bool(role is not None and (role.allocatable or role.pointer))
    if tag == "MemberAccess":
        base_f = source_single_field(syn, "target")
        mname = source_scalar_str(syn, "member").strip().lower()
        if not isinstance(base_f, SourceChild) or not mname:
            return False
        base_t = expr_type_in_domain(program, base_f.node_id)
        if not isinstance(base_t, DerivedTypeExpr):
            return False
        comp = None
        queue = [base_t.type_id]
        seen_t: set[TypeID] = set()
        while queue and comp is None:
            tid = queue.pop(0)
            if tid in seen_t:
                continue
            seen_t.add(tid)
            layout = program.type_layout(tid)
            comp = next(
                (
                    mc.value
                    for mgv in layout.members
                    for mc in mgv.cases
                    if source_scalar_str(
                        program.node(mc.value.entity.declaration_node).syntax.source, "name"
                    ).strip().lower() == mname
                ),
                None,
            )
            for p_gv in layout.parent_types:
                if p_gv.cases:
                    queue.append(guarded_case_value(p_gv, source_guard))
        if comp is None:
            return False
        decls = program.entity(comp.entity).declarations
        if not decls:
            return False
        role = guarded_case_value_or_none(decls[0].role, source_guard)
        return bool(role is not None and (role.allocatable or role.pointer) and not role.polymorphic)
    return False


def _collect_selector_ref_names(program: BoundProgram, root_id: NodeID) -> set[str]:
    names: set[str] = set()
    stack: list[object] = [SourceChild(root_id)]
    while stack:
        it = stack.pop()
        if isinstance(it, SourceChild):
            sn = program.node(it.node_id).syntax.source
            sp = sn.node_id.structural_path
            stag = str(sp[1]) if len(sp) > 1 else ""
            if stag in ("Identifier", "ArrayRef", "FunctionCall"):
                raw_n = (source_scalar_str(sn, "name") or source_scalar_str(sn, "base_name")).strip().lower()
                if raw_n:
                    names.add(raw_n)
            for fld in sn.fields:
                stack.extend(fld.items)
        elif isinstance(it, SourceSequenceValue):
            stack.extend(it.items)
        elif isinstance(it, SourceMappingValue):
            stack.extend(me.value for me in it.entries)
        elif isinstance(it, SourceChoice):
            for alt in it.alternatives:
                stack.extend(alt.items)
        elif isinstance(it, SourceFieldValueChoice):
            for valt in it.alternatives:
                stack.append(valt.value)
    return names


def _as_elem_substr_view(expr: CppExpression, int_width: int, real_width: int) -> CppExpression:
    """Convert owning ``ELEM_SUBSTR``/``ELEM_SUBSTR_FROM`` calls to ``ELEM_SUBSTR_VIEW``."""
    elem_sub_name = runtime_name("ELEM_SUBSTR", int_width, real_width)
    elem_sub_from_name = runtime_name("ELEM_SUBSTR_FROM", int_width, real_width)
    if isinstance(expr, CppFunctionCall) and expr.name in (elem_sub_name, elem_sub_from_name):
        view_args = (
            list(expr.args)
            if expr.name == elem_sub_name
            else [expr.args[0], expr.args[1], CppLiteral(value="-1", lit_type="INTEGER")]
        )
        return CppFunctionCall(
            name=runtime_name("ELEM_SUBSTR_VIEW", int_width, real_width),
            args=view_args,
            is_intrinsic=True,
        )
    return expr


def _expr_descriptor_info(
    program: BoundProgram,
    arena: GuardArena,
    guard: GuardID,
    nid_d: NodeID,
) -> tuple[bool, bool, bool]:
    """Return ``(is_allocatable, is_pointer, is_assumed_shape_dummy)`` for *nid_d*."""
    bn_d = program.node(nid_d)
    syn_d = bn_d.syntax.source
    tag_d = str(syn_d.node_id.structural_path[1]) if len(syn_d.node_id.structural_path) > 1 else ""
    t_eids: list[EntityID] = []
    if tag_d == "Identifier":
        r_id = next((r for r in bn_d.records if isinstance(r, ReferenceID)), None) if isinstance(bn_d.records, tuple) else None
        if r_id is not None and program.reference(r_id).targets.cases:
            for tc in program.reference(r_id).targets.cases:
                if arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO:
                    t_eids.append(tc.value)
    elif tag_d in ("MemberAccess", "MemberArrayRef"):
        m_eid = _member_component_entity(program, syn_d, guard)
        if m_eid is not None:
            t_eids.append(m_eid)
    elif tag_d == "FunctionCall":
        cp_d = program.call_plan_for_node(nid_d)
        if cp_d is not None and cp_d.variant.cases:
            for vc in cp_d.variant.cases:
                if arena.satisfiable(arena.and_(guard, vc.guard)) is not Proof.NO:
                    res_ent = getattr(vc.value.result, "entity", None)
                    if isinstance(res_ent, EntityID):
                        t_eids.append(res_ent)
    is_alloc = False
    is_ptr = False
    is_ashape_dummy = False
    for t_eid in t_eids:
        if not program.has_entity(t_eid):
            continue
        decls_d = program.entity(t_eid).declarations
        if not decls_d:
            continue
        role_cases = [
            rc for rc in decls_d[0].role.cases
            if arena.satisfiable(arena.and_(guard, rc.guard)) is not Proof.NO
        ]
        shape_cases = [
            sc for sc in decls_d[0].shape.cases
            if arena.satisfiable(arena.and_(guard, sc.guard)) is not Proof.NO
        ]
        if any(rc.value.allocatable for rc in role_cases):
            is_alloc = True
        if any(rc.value.pointer for rc in role_cases):
            is_ptr = True
        if any(rc.value.dummy for rc in role_cases) and any(
            isinstance(sc.value, ShapeSpec)
            and any(
                fc.value is ShapeForm.ASSUMED_SHAPE
                and arena.satisfiable(arena.and_(arena.and_(guard, sc.guard), fc.guard)) is not Proof.NO
                for fc in sc.value.form.cases
            )
            for sc in shape_cases
        ):
            is_ashape_dummy = True
    return is_alloc, is_ptr, is_ashape_dummy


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
    assoc_non_ptr_shadows = set(state.non_ptr_shadows)
    assoc_entity_names = set(state.assoc_entities)
    assoc_conform_names = set(state.assoc_conform_entities)
    assoc_pairs: list[tuple[str, SourceNode, NodeID]] = []
    selector_names: set[str] = set()
    for assoc_item in source_field(syntax, "associations"):
        if not isinstance(assoc_item, SourceChild):
            continue
        anode = program.node(assoc_item.node_id).syntax.source
        aname = source_scalar_str(anode, "name").strip().lower()
        tgt_f = source_single_field(anode, "target")
        if not aname or not isinstance(tgt_f, SourceChild):
            continue
        assoc_pairs.append((aname, anode, tgt_f.node_id))
        selector_names.update(_collect_selector_ref_names(program, tgt_f.node_id))

    for idx, (aname, anode, tgt_nid) in enumerate(assoc_pairs):
        tgt_expr = lower_bound_expr(
            program,
            tgt_nid,
            int_width,
            real_width,
            local_vars=state.local_vars or None,
            optional_bindings=state.optional_bindings,
            non_ptr_shadows=state.non_ptr_shadows,
        )
        is_paren_sel = source_scalar_bool(anode, "selector_parenthesized", False) or source_scalar_bool(
            program.node(tgt_nid).syntax.source, "parenthesized", False
        )
        is_lv = _is_associate_lvalue_target(program, anode, tgt_nid) and not isinstance(
            tgt_expr, (CppFunctionCall, CppSliceRef, CppSubstringRef)
        )
        if not is_paren_sel:
            tgt_expr = _as_elem_substr_view(tgt_expr, int_width, real_width)
        elif expr_rank_in_domain(program, tgt_nid) > 0:
            tgt_t_sel = expr_type_in_domain(program, tgt_nid)
            if not (
                isinstance(tgt_t_sel, UnlimitedPolymorphicTypeExpr)
                or (isinstance(tgt_t_sel, DerivedTypeExpr) and tgt_t_sel.polymorphic)
            ):
                tgt_expr = CppMethodCall(target=tgt_expr, method="to_arr", args=[])
        if is_lv and _is_scalar_ptr_selector(
            program, tgt_nid, program.node(tgt_nid).source_guard, state.non_ptr_shadows
        ):
            tgt_expr = CppUnaryOp(
                op="*",
                operand=CppMethodCall(target=tgt_expr, method="data", args=[]),
            )
            assoc_non_ptr_shadows.add(aname)
        else:
            assoc_non_ptr_shadows.discard(aname)
        safe_aname = (
            f"_f2c_assoc_{aname}_{idx}"
            if (aname in selector_names or aname in state.local_vars)
            else aname
        )
        decl_type: CppType = (
            CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
            if is_lv
            else CppFundamentalType("auto", 0)
        )
        decls.append(
            CppVarDecl(
                name=safe_aname,
                type=decl_type,
                is_shadow=True,
                init_expr=tgt_expr,
            )
        )
        assoc_lvars[aname] = safe_aname
        assoc_entity_names.add(aname)
        assoc_entity_names.add(safe_aname)
        sel_alloc, sel_ptr, sel_ashape = _expr_descriptor_info(program, arena, program.node(tgt_nid).source_guard, tgt_nid)
        sel_t_cf = expr_type_in_domain(program, tgt_nid)
        sel_is_poly = isinstance(sel_t_cf, UnlimitedPolymorphicTypeExpr) or (
            isinstance(sel_t_cf, DerivedTypeExpr) and sel_t_cf.polymorphic
        )
        if (
            is_lv
            and not is_paren_sel
            and expr_rank_in_domain(program, tgt_nid) > 0
            and not sel_is_poly
            and (sel_alloc or sel_ptr or sel_ashape)
        ):
            assoc_conform_names.add(aname)
            assoc_conform_names.add(safe_aname)

    assoc_state = _dc_replace_as(
        state,
        local_vars=assoc_lvars,
        non_ptr_shadows=frozenset(assoc_non_ptr_shadows),
        assoc_entities=frozenset(assoc_entity_names),
        assoc_conform_entities=frozenset(assoc_conform_names),
    )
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
                                c_t = guarded_comp_type_or_none(cdecls[0].type, t_node.source_guard, program.guard_arena())
                                c_s = guarded_case_value(cdecls[0].shape, t_node.source_guard)
                                c_r = guarded_case_value(cdecls[0].role, t_node.source_guard)
                                if c_t is not None:
                                    return tgt_expr, decl_cpp_type(c_t, c_s, c_r, int_width, real_width, program=program), c_r, c_t
        if isinstance(t_node.records, tuple):
            ref_id = next((r for r in t_node.records if isinstance(r, ReferenceID)), None)
            if ref_id is not None:
                eid = guarded_case_value(program.reference(ref_id).targets, t_node.source_guard)
                decls = program.entity(eid).declarations
                if decls:
                    e_t = guarded_comp_type_or_none(decls[0].type, t_node.source_guard, program.guard_arena())
                    e_s = guarded_case_value(decls[0].shape, t_node.source_guard)
                    e_r = guarded_case_value(decls[0].role, t_node.source_guard)
                    if e_t is not None:
                        return tgt_expr, decl_cpp_type(e_t, e_s, e_r, int_width, real_width, program=program), e_r, e_t
        if t_tag == "Identifier":
            t_ident = source_scalar_str(t_syn, "name").strip().lower()
            if t_ident in state.select_assoc_entities:
                sa_eid = state.select_assoc_entities[t_ident]
                sa_decls = program.entity(sa_eid).declarations
                if sa_decls:
                    e_t = guarded_comp_type_or_none(sa_decls[0].type, t_node.source_guard, program.guard_arena())
                    e_s = guarded_case_value(sa_decls[0].shape, t_node.source_guard)
                    e_r = guarded_case_value(sa_decls[0].role, t_node.source_guard)
                    if e_t is not None:
                        return tgt_expr, decl_cpp_type(e_t, e_s, e_r, int_width, real_width, program=program), e_r, e_t
        return tgt_expr, None, None, None

    bnode = program.node(node_id)
    if isinstance(bnode.records, tuple):
        for rec in bnode.records:
            if isinstance(rec, ReferenceID) and rec.field_path == ("allocations", str(idx), "name"):
                eid = guarded_case_value(program.reference(rec).targets, bnode.source_guard)
                np = program.single_name_for(eid)
                decls = program.entity(eid).declarations
                e_t = guarded_comp_type_or_none(decls[0].type, bnode.source_guard, program.guard_arena())
                e_s = guarded_case_value(decls[0].shape, bnode.source_guard)
                e_r = guarded_case_value(decls[0].role, bnode.source_guard)
                if e_t is not None:
                    return (
                        CppVariableRef(name=np.emitted_name, module_name=np.module_name),
                        decl_cpp_type(e_t, e_s, e_r, int_width, real_width, program=program),
                        e_r,
                        e_t,
                    )
    name_v = entries.get("name")
    if isinstance(name_v, SourceScalarValue) and isinstance(name_v.value, str):
        raw_n = name_v.value.strip().lower()
        if raw_n in state.select_assoc_entities or raw_n in state.local_vars:
            tgt_ref = CppVariableRef(name=state.local_vars.get(raw_n, raw_n))
            if raw_n in state.select_assoc_entities:
                sa_eid = state.select_assoc_entities[raw_n]
                sa_decls = program.entity(sa_eid).declarations
                if sa_decls:
                    e_t = guarded_comp_type_or_none(sa_decls[0].type, bnode.source_guard, program.guard_arena())
                    e_s = guarded_case_value(sa_decls[0].shape, bnode.source_guard)
                    e_r = guarded_case_value(sa_decls[0].role, bnode.source_guard)
                    if e_t is not None:
                        return tgt_ref, decl_cpp_type(e_t, e_s, e_r, int_width, real_width, program=program), e_r, e_t
            return tgt_ref, None, None, None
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
        except (KeyError, ValueError, TypeError, AttributeError):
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
        if val_tag == "ArrayRef" or (
            val_tag == "MemberArrayRef"
            and not (isinstance(rhs, CppFunctionCall) and rhs.name == runtime_name("PART_REF"))
        ):
            arr_parts = source_array_subscripts(val_syn)
            if arr_parts is not None:
                specs = arr_parts[1]
                all_elided = all(
                    s.is_range and s.lower_node is None and s.upper_node is None and s.step_node is None
                    for s in specs
                )
                if val_tag == "ArrayRef" and all_elided and isinstance(val_node.records, tuple):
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
                    if val_tag == "ArrayRef" and len(specs) == 1 and isinstance(val_node.records, tuple):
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
        rhs = _as_elem_substr_view(rhs, int_width, real_width)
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
    if (
        val_tag == "Identifier"
        and isinstance(val_node.records, tuple)
        and source_scalar_str(val_syn, "name").strip().lower() not in state.non_ptr_shadows
    ):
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

    rhs_t = expr_type_in_domain(program, val_f.node_id)
    if rhs_t is None:
        _rcp = program.call_plan_for_node(val_f.node_id)
        if _rcp is not None and _rcp.variant.cases:
            _rcv = guarded_case_value(_rcp.variant, val_node.source_guard)
            if isinstance(_rcv.result, ResultProtocol) and program.has_entity(_rcv.result.entity):
                _rdecls = program.entity(_rcv.result.entity).declarations
                if _rdecls and _rdecls[0].type.cases:
                    rhs_t = guarded_case_value_or_none(_rdecls[0].type, val_node.source_guard)

    if isinstance(lhs_t, UnlimitedPolymorphicTypeExpr):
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
        ct = guarded_comp_type_or_none(comp.type, layout.guard, program.guard_arena())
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
            c_type = guarded_comp_type_or_none(comp.type, layout.guard, program.guard_arena())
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
            call_e = CppF2CAbiCall(name="", symbol=DEFAULT_TARGET.source_symbol(proc.fixed_abi_name), args=args_c)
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
    via_pointer: bool = False,
    _seen_types: frozenset[TypeID] = frozenset(),
) -> list[CppExpression]:
    if isinstance(tex, DerivedTypeExpr) and rk > 0 and not tex.polymorphic:
        leaf_paths: list[tuple[str, ...]] = []

        def _collect_leaf_paths(tid: TypeID, prefix: tuple[str, ...]) -> None:
            if tid in _seen_types:
                return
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
                c_t = guarded_comp_type_or_none(comp.type, source_guard, program.guard_arena())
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
        if tex.type_id in _seen_types:
            return []
        next_seen = _seen_types | {tex.type_id}
        ly = program.type_layout(tex.type_id)
        out_e: list[CppExpression] = []
        for pgv in ly.parent_types:
            ptid = guarded_case_value_or_none(pgv, source_guard)
            if ptid is not None:
                pname = program.single_name_for(ptid.defining_entity).emitted_name
                out_e.extend(_expand_io_expr_iter(
                    program,
                    source_guard,
                    CppMemberAccess(target=expr_c, member=pname, via_pointer=via_pointer),
                    DerivedTypeExpr(type_id=ptid, polymorphic=False, parameters=()),
                    0,
                    logical_wrapper=logical_wrapper,
                    _seen_types=next_seen,
                ))
        io_comps = [
            comp
            for m_gv in ly.members
            if (comp := guarded_case_value_or_none(m_gv, source_guard)) is not None
        ]
        io_comps.sort(key=lambda comp: comp.source_order)
        for comp in io_comps:
            cname = program.single_name_for(comp.entity).emitted_name
            c_t = guarded_comp_type_or_none(comp.type, source_guard, program.guard_arena())
            c_s = guarded_case_value_or_none(comp.shape, source_guard)
            c_rk = len(c_s.dimensions) if isinstance(c_s, ShapeSpec) else 0
            c_decl = program.entity(comp.entity).declarations[0] if program.entity(comp.entity).declarations else None
            c_role = guarded_case_value_or_none(c_decl.role, source_guard) if c_decl else None
            if (c_role and (c_role.pointer or c_role.allocatable)) and isinstance(c_t, DerivedTypeExpr) and c_t.type_id in next_seen:
                continue
            sub_ptr = bool(c_rk == 0 and isinstance(c_t, DerivedTypeExpr) and (c_t.polymorphic or (c_role and (c_role.pointer or c_role.allocatable))))
            out_e.extend(_expand_io_expr_iter(
                program, source_guard, CppMemberAccess(target=expr_c, member=cname, via_pointer=via_pointer), c_t, c_rk,
                logical_wrapper=logical_wrapper,
                via_pointer=sub_ptr,
                _seen_types=next_seen,
            ))
        return out_e
    if logical_wrapper is not None:
        return [logical_wrapper(expr_c, tex)]
    return [expr_c]


def _fortran_nml_key(emitted_name: str) -> str:
    """Restore unescaped Fortran identifier spelling for NAMELIST external keys."""
    if emitted_name.endswith("_") and safe_ident(emitted_name[:-1]) == emitted_name:
        return emitted_name[:-1]
    return emitted_name


def _build_nml_member_nodes(
    program: BoundProgram,
    source_guard: GuardID,
    tid: TypeID,
    prefix: tuple[str, ...] = (),
    *,
    _seen_types: frozenset[TypeID] = frozenset(),
) -> list[CppExpression]:
    """Build nested ``f2c::nml_member_of(...)`` nodes for an array of derived type."""
    if tid in _seen_types:
        return []
    next_seen = _seen_types | {tid}
    out_nodes: list[CppExpression] = []

    def _visit_layout_comps(cur_tid: TypeID, cur_prefix: tuple[str, ...]) -> None:
        cur_ly = program.type_layout(cur_tid)
        for pgv in cur_ly.parent_types[:1]:
            ptid = guarded_case_value_or_none(pgv, source_guard)
            if ptid is not None:
                pname = program.single_name_for(ptid.defining_entity).emitted_name
                _visit_layout_comps(ptid, (*cur_prefix, pname))
        comps = [
            comp
            for m_gv in cur_ly.members
            if (comp := guarded_case_value_or_none(m_gv, source_guard)) is not None
        ]
        comps.sort(key=lambda comp: comp.source_order)
        for comp in comps:
            cname = program.single_name_for(comp.entity).emitted_name
            c_t = guarded_comp_type_or_none(comp.type, source_guard, program.guard_arena())
            c_s = guarded_case_value_or_none(comp.shape, source_guard)
            c_rk = len(c_s.dimensions) if isinstance(c_s, ShapeSpec) else 0
            path = (*cur_prefix, cname)
            key_path = tuple(_fortran_nml_key(p) for p in path)
            if isinstance(c_t, DerivedTypeExpr) and not c_t.polymorphic:
                if c_rk > 0:
                    acc = CppLiteral(value=f"[&](auto& _e) -> decltype(auto) {{ return (_e.{'.'.join(path)}); }}")
                    sub_nodes = _build_nml_member_nodes(program, source_guard, c_t.type_id, (), _seen_types=next_seen)
                    out_nodes.append(
                        CppFunctionCall(
                            name=runtime_name("NML_MEMBER_OF"),
                            args=[CppLiteral(value=f'"{'%'.join(key_path)}"'), acc, *sub_nodes],
                            is_intrinsic=True,
                        )
                    )
                else:
                    _visit_layout_comps(c_t.type_id, path)
            else:
                acc = CppLiteral(value=f"[&](auto& _e) -> decltype(auto) {{ return (_e.{'.'.join(path)}); }}")
                out_nodes.append(
                    CppFunctionCall(
                        name=runtime_name("NML_MEMBER_OF"),
                        args=[CppLiteral(value=f'"{'%'.join(key_path)}"'), acc],
                        is_intrinsic=True,
                    )
                )

    _visit_layout_comps(tid, prefix)
    return out_nodes


def _expand_nml_pairs_iter(
    program: BoundProgram,
    source_guard: GuardID,
    name_prefix: str,
    expr_c: CppExpression,
    tex: TypeExpr | None,
    rk: int,
    *,
    via_pointer: bool = False,
) -> list[tuple[str, CppExpression]]:
    if isinstance(tex, DerivedTypeExpr) and rk > 0 and not tex.polymorphic:
        member_nodes = _build_nml_member_nodes(program, source_guard, tex.type_id)
        if member_nodes:
            return [
                (
                    name_prefix,
                    CppFunctionCall(
                        name=runtime_name("NML_ROWS"),
                        args=[expr_c, *member_nodes],
                        is_intrinsic=True,
                    ),
                )
            ]
    if isinstance(tex, DerivedTypeExpr) and rk == 0:
        ly = program.type_layout(tex.type_id)
        out_p: list[tuple[str, CppExpression]] = []
        for pgv in ly.parent_types[:1]:
            ptid = guarded_case_value_or_none(pgv, source_guard)
            if ptid is not None:
                pname = program.single_name_for(ptid.defining_entity).emitted_name
                out_p.extend(_expand_nml_pairs_iter(
                    program,
                    source_guard,
                    name_prefix,
                    CppMemberAccess(target=expr_c, member=pname, via_pointer=via_pointer),
                    DerivedTypeExpr(type_id=ptid, polymorphic=False, parameters=()),
                    0,
                ))
        nml_comps = [
            comp
            for m_gv in ly.members
            if (comp := guarded_case_value_or_none(m_gv, source_guard)) is not None
        ]
        nml_comps.sort(key=lambda comp: comp.source_order)
        for comp in nml_comps:
            cname = program.single_name_for(comp.entity).emitted_name
            c_t = guarded_comp_type_or_none(comp.type, source_guard, program.guard_arena())
            c_s = guarded_case_value_or_none(comp.shape, source_guard)
            c_rk = len(c_s.dimensions) if isinstance(c_s, ShapeSpec) else 0
            c_decl = program.entity(comp.entity).declarations[0] if program.entity(comp.entity).declarations else None
            c_role = guarded_case_value_or_none(c_decl.role, source_guard) if c_decl else None
            sub_ptr = bool(c_rk == 0 and isinstance(c_t, DerivedTypeExpr) and (c_t.polymorphic or (c_role and (c_role.pointer or c_role.allocatable))))
            out_p.extend(_expand_nml_pairs_iter(
                program, source_guard, f"{name_prefix}%{_fortran_nml_key(cname)}",
                CppMemberAccess(target=expr_c, member=cname, via_pointer=via_pointer), c_t, c_rk,
                via_pointer=sub_ptr,
            ))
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
                from src.lowering.bound_expr import _bind_call_args
                actual_pairs = _extract_call_actuals(syntax)

                def _opt_ptr_name(nid: NodeID) -> str | None:
                    if active_state.optional_bindings is None:
                        return None
                    bnode = program.node(nid)
                    if not isinstance(bnode.records, tuple):
                        return None
                    ref_id = next((r for r in bnode.records if isinstance(r, ReferenceID)), None)
                    if ref_id is None:
                        return None
                    ref = program.reference(ref_id)
                    if not ref.targets.cases:
                        return None
                    eid = guarded_case_value(ref.targets, bnode.source_guard, arena)
                    return active_state.optional_bindings.optional_ptr_names.get(eid)

                def _char_slot_arg(nid: NodeID | None) -> CppExpression:
                    if nid is None:
                        return CppFunctionCall(name=absent_char_out_fn_name(), args=[], is_intrinsic=True)
                    expr = lower_bound_expr(
                        program,
                        nid,
                        int_width,
                        real_width,
                        local_vars=active_state.local_vars or None,
                        is_lhs=True,
                        optional_bindings=active_state.optional_bindings,
                        non_ptr_shadows=active_state.non_ptr_shadows,
                    )
                    mc = CppFunctionCall(name=make_char_out_slot_fn_name(), args=[expr], is_intrinsic=True)
                    ptr_name = _opt_ptr_name(nid)
                    if ptr_name is None:
                        return mc
                    return CppConditional(
                        condition=CppBinaryOp(
                            left=CppVariableRef(name=ptr_name),
                            op=" != ",
                            right=CppLiteral(value="nullptr"),
                        ),
                        when_true=mc,
                        when_false=CppFunctionCall(name=absent_char_out_fn_name(), args=[], is_intrinsic=True),
                    )

                def _scalar_ptr_arg(
                    nid: NodeID | None,
                    *,
                    is_out: bool = True,
                    null_cpp_type: str | None = None,
                ) -> CppExpression:
                    eff_null_type = null_cpp_type or default_int_type_name(int_width)
                    if nid is None:
                        return CppLiteral(value=f"static_cast<{eff_null_type}*>(nullptr)")
                    expr = lower_bound_expr(
                        program,
                        nid,
                        int_width,
                        real_width,
                        local_vars=active_state.local_vars or None,
                        is_lhs=is_out,
                        optional_bindings=active_state.optional_bindings,
                        non_ptr_shadows=active_state.non_ptr_shadows,
                    )
                    addr = CppUnaryOp(op="&", operand=expr)
                    ptr_name = _opt_ptr_name(nid)
                    if ptr_name is None:
                        return addr
                    return CppConditional(
                        condition=CppBinaryOp(
                            left=CppVariableRef(name=ptr_name),
                            op=" != ",
                            right=CppLiteral(value="nullptr"),
                        ),
                        when_true=addr,
                        when_false=CppLiteral(value=f"static_cast<decltype({addr.render()})>(nullptr)"),
                    )

                if fn_name == "DATE_AND_TIME":
                    bound_dt = _bind_call_args(actual_pairs, ("date", "time", "zone", "values"))
                    v_nid = bound_dt.get("values")
                    if v_nid is not None:
                        v_expr = lower_bound_expr(
                            program,
                            v_nid,
                            int_width,
                            real_width,
                            local_vars=active_state.local_vars or None,
                            is_lhs=True,
                            optional_bindings=active_state.optional_bindings,
                            non_ptr_shadows=active_state.non_ptr_shadows,
                        )
                        values_arg: CppExpression = (
                            CppMethodCall(target=v_expr, method="data")
                            if expr_rank_in_domain(program, v_nid) > 0
                            else CppUnaryOp(op="&", operand=v_expr)
                        )
                    else:
                        values_arg = CppLiteral(value=f"static_cast<{default_int_type_name(int_width)}*>(nullptr)")
                    stmts = [
                        CppExprStmt(
                            expr_obj=CppFunctionCall(
                                name=runtime_name(fn_name, int_width, real_width),
                                args=[
                                    _char_slot_arg(bound_dt.get("date")),
                                    _char_slot_arg(bound_dt.get("time")),
                                    _char_slot_arg(bound_dt.get("zone")),
                                    values_arg,
                                ],
                                is_intrinsic=True,
                            )
                        )
                    ]
                elif fn_name == "GET_COMMAND_ARGUMENT":
                    bound_gca = _bind_call_args(actual_pairs, ("number", "value", "length", "status", "errmsg"))
                    num_nid = bound_gca["number"]
                    num_expr = lower_bound_expr(
                        program,
                        num_nid,
                        int_width,
                        real_width,
                        local_vars=active_state.local_vars or None,
                        optional_bindings=active_state.optional_bindings,
                        non_ptr_shadows=active_state.non_ptr_shadows,
                    )
                    stmts = [
                        CppExprStmt(
                            expr_obj=CppFunctionCall(
                                name=runtime_name(fn_name, int_width, real_width),
                                args=[
                                    num_expr,
                                    _char_slot_arg(bound_gca.get("value")),
                                    _scalar_ptr_arg(bound_gca.get("length")),
                                    _scalar_ptr_arg(bound_gca.get("status")),
                                    _char_slot_arg(bound_gca.get("errmsg")),
                                ],
                                is_intrinsic=True,
                            )
                        )
                    ]
                elif fn_name == "GET_ENVIRONMENT_VARIABLE":
                    bound_gev = _bind_call_args(
                        actual_pairs, ("name", "value", "length", "status", "trim_name", "errmsg")
                    )
                    name_nid = bound_gev["name"]
                    name_expr = lower_bound_expr(
                        program,
                        name_nid,
                        int_width,
                        real_width,
                        local_vars=active_state.local_vars or None,
                        optional_bindings=active_state.optional_bindings,
                        non_ptr_shadows=active_state.non_ptr_shadows,
                    )
                    stmts = [
                        CppExprStmt(
                            expr_obj=CppFunctionCall(
                                name=runtime_name(fn_name, int_width, real_width),
                                args=[
                                    name_expr,
                                    _char_slot_arg(bound_gev.get("value")),
                                    _scalar_ptr_arg(bound_gev.get("length")),
                                    _scalar_ptr_arg(bound_gev.get("status")),
                                    _scalar_ptr_arg(
                                        bound_gev.get("trim_name"),
                                        is_out=False,
                                        null_cpp_type=f"const {default_logical_type_name(4)}",
                                    ),
                                    _char_slot_arg(bound_gev.get("errmsg")),
                                ],
                                is_intrinsic=True,
                            )
                        )
                    ]
                elif fn_name == "SYSTEM_CLOCK" and any(kw is not None for kw, _ in actual_pairs):
                    bound_sc = _bind_call_args(actual_pairs, ("count", "count_rate", "count_max"))
                    int_t = default_int_type_name(int_width)
                    stmts = [
                        CppExprStmt(
                            expr_obj=CppFunctionCall(
                                name=runtime_name(fn_name, int_width, real_width),
                                args=[
                                    _scalar_ptr_arg(bound_sc.get("count"), null_cpp_type=int_t),
                                    _scalar_ptr_arg(bound_sc.get("count_rate"), null_cpp_type=int_t),
                                    _scalar_ptr_arg(bound_sc.get("count_max"), null_cpp_type=int_t),
                                ],
                                is_intrinsic=True,
                            )
                        )
                    ]
                else:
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
                    callee_c = BUILTIN_RUNTIME_NAME.get(fn_name.lower()) or runtime_name(fn_name, int_width, real_width)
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
                    elif strat == "deref_array":
                        call_args = [
                            (
                                CppMethodCall(target=a, method="data")
                                if expr_rank_in_domain(program, nid) > 0
                                else a
                            )
                            for nid, a in zip(actual_nodes, call_args)
                        ]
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
                _ic_call_var = None
                if isinstance(bnode.records, tuple):
                    for _ic_rec in bnode.records:
                        if isinstance(_ic_rec, PlanID) and _ic_rec.family is PlanFamily.INTRINSIC_CALL:
                            _ic_call_plan = program.operation(_ic_rec)
                            if isinstance(_ic_call_plan, IntrinsicCallPlan):
                                _ic_call_var = guarded_case_value_or_none(
                                    _ic_call_plan.variant, bnode.source_guard, arena
                                )
                            break
                if _ic_call_var is None or not _ic_call_var.runtime_target:
                    raise ValueError("CALL statement has no sealed call plan")
                ic_actuals = _extract_call_actuals(syntax)
                stmts = [
                    CppExprStmt(
                        expr_obj=CppFunctionCall(
                            name=_ic_call_var.runtime_target,
                            args=[
                                lower_bound_expr(
                                    program,
                                    nid,
                                    int_width,
                                    real_width,
                                    local_vars=active_state.local_vars or None,
                                    optional_bindings=active_state.optional_bindings,
                                    non_ptr_shadows=active_state.non_ptr_shadows,
                                )
                                for _kw_ic, nid in ic_actuals
                            ],
                            is_intrinsic=True,
                        )
                    )
                ]
        else:
            stmts = lower_bound_call_stmt(program, arena, node_id, call_plan,
                                          int_width, real_width, active_state)

    elif tag == "Assignment" or (tag == "DataStmt" and is_assignment_shaped_data_stmt(syntax)):
        assign_plan = program.call_plan_for_node(node_id)
        if assign_plan is not None:
            from src.lowering.bound_call import lower_bound_call_stmt
            stmts = lower_bound_call_stmt(
                program, arena, node_id, assign_plan, int_width, real_width, active_state
            )
        else:
            if tag == "DataStmt":
                data_tgts = source_field(syntax, "targets")
                tgt = data_tgts[0]
                val = data_tgts[2]
            else:
                tgt = source_single_field(syntax, "target")
                val = source_single_field(syntax, "value")
            assert isinstance(tgt, SourceChild) and isinstance(val, SourceChild)
            tgt_syn_raw = program.node(tgt.node_id).syntax.source
            tgt_sp_raw = tgt_syn_raw.node_id.structural_path
            tgt_tag_raw = str(tgt_sp_raw[1]) if len(tgt_sp_raw) > 1 else ""
            if tag == "Assignment" and source_scalar_bool(syntax, "is_assign_stmt", False):
                assign_var = source_scalar_str(tgt_syn_raw, "name").strip().lower()
                if program.fortran_compiler == "ifort" and int_width == 8:
                    code_map = _assign_label_code_map(active_state.assign_labels.get(assign_var, ()))
                    val_syn_a = program.node(val.node_id).syntax.source
                    lbl_num = source_scalar_int(val_syn_a, "value", 0)
                    code_val = code_map.get(lbl_num, lbl_num)
                    lhs_assign = CppVariableRef(name=active_state.local_vars.get(assign_var, assign_var))
                    rhs_assign: CppExpression = CppLiteral(value=str(code_val), lit_type="INTEGER")
                else:
                    lhs_assign = CppVariableRef(name=f"_f2c_assign_{assign_var}")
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
                            left=lhs_assign,
                            op=" = ",
                            right=rhs_assign,
                        )
                    )
                ]
            elif tgt_tag_raw == "SubstringRef":
                stmts = _try_lower_elem_substr_write(
                    program,
                    tgt_syn_raw,
                    val.node_id,
                    active_state.local_vars or None,
                    active_state.local_vars or None,
                    int_width,
                    real_width,
                    active_state=active_state,
                ) or []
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
                elif (
                    isinstance(lhs, CppFunctionCall)
                    and lhs.name
                    in (
                        runtime_name("SUBSTRING_VALUE", int_width, real_width),
                        runtime_name("SUBSTRING_FROM_VALUE", int_width, real_width),
                    )
                    and len(lhs.args) >= 2
                ):
                    sub_target = lhs.args[0]
                    lo_w = lhs.args[1]
                    hi_w = (
                        lhs.args[2]
                        if lhs.name == runtime_name("SUBSTRING_VALUE", int_width, real_width)
                        and len(lhs.args) >= 3
                        else CppFunctionCall(
                            name="static_cast<int>",
                            args=[CppMethodCall(target=sub_target, method="len")],
                            is_intrinsic=True,
                        )
                    )
                    stmts = [
                        CppExprStmt(
                            expr_obj=CppMethodCall(
                                target=sub_target,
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
                        if val_tag == "Literal" and val_lit_t in ("HOLLERITH", "CHARACTER", "STRING"):
                            from src.cpp_ir.emitter import emit_type
                            from src.lowering.bound_expr import lower_hollerith_expr
                            raw_hv = source_single_field(val_syn, "value")
                            raw_hs = raw_hv.value if isinstance(raw_hv, SourceScalarValue) and isinstance(raw_hv.value, str) else ""
                            if val_lit_t != "HOLLERITH" and len(raw_hs) >= 2 and raw_hs[0] == raw_hs[-1] and raw_hs[0] in ("'", '"'):
                                raw_hs = raw_hs[1:-1].replace(raw_hs[0] * 2, raw_hs[0])
                            tcpp = emit_type(type_expr_to_cpp(lt_a, int_width, real_width, program=program))
                            rhs = lower_hollerith_expr(raw_hs, tcpp)
                    def _expr_descriptor_flags(nid_d: NodeID) -> tuple[bool, bool]:
                        a_d, p_d, _ = _expr_descriptor_info(program, arena, bnode.source_guard, nid_d)
                        return a_d, p_d

                    orig_l_alloc_da, orig_l_ptr_da, lhs_is_ashape_dummy = _expr_descriptor_info(
                        program, arena, bnode.source_guard, tgt.node_id
                    )
                    lhs_ident_name = (
                        source_scalar_str(tgt_syn_raw, "name").strip().lower()
                        if tgt_tag_raw == "Identifier"
                        else ""
                    )
                    is_assoc_lhs = lhs_ident_name in active_state.assoc_entities
                    is_assoc_conform = (
                        lhs_ident_name in active_state.assoc_conform_entities
                        or (is_assoc_lhs and (orig_l_alloc_da or orig_l_ptr_da or lhs_is_ashape_dummy))
                    )
                    l_alloc_da = False if is_assoc_lhs else orig_l_alloc_da
                    l_ptr_da = False if is_assoc_lhs else orig_l_ptr_da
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
                            r_alloc_da, r_ptr_da = _expr_descriptor_flags(val.node_id)
                            val_tag_pa = str(program.node(val.node_id).syntax.source.node_id.structural_path[1]) if len(program.node(val.node_id).syntax.source.node_id.structural_path) > 1 else ""
                            if is_assoc_conform and lr_a > 0:
                                stmts = [
                                    CppExprStmt(
                                        expr_obj=CppMethodCall(target=lhs, method="assign_conforming", args=[rhs])
                                    )
                                ]
                            elif (
                                lr_a > 0
                                and rr_a > 0
                                and l_ptr_da
                                and r_ptr_da
                                and val_tag_pa in ("Identifier", "MemberAccess", "MemberArrayRef")
                            ):
                                stmts = [
                                    CppExprStmt(
                                        expr_obj=CppMethodCall(target=lhs, method="assign_elements", args=[rhs])
                                    )
                                ]
                            elif (
                                isinstance(lhs, CppSliceRef)
                                and len(lhs.slices) == 1
                                and lhs.slices[0].kind == "range"
                                and lhs.slices[0].step is None
                                and isinstance(lt_a, IntrinsicTypeExpr)
                                and lt_a.category is IntrinsicCategory.CHARACTER
                                and rr_a == 0
                            ):
                                from src.abi.names import default_int_type_name as _ditn_csa
                                from src.intrinsics import runtime_name as _rn_csa

                                _sl0 = lhs.slices[0]
                                _tgt_var = CppVariableRef(
                                    name=lhs.name, safe_name=lhs.safe_name, module_name=lhs.module_name
                                )
                                _lo_s = _sl0.lo or "1"
                                _hi_s = _sl0.hi or CppFunctionCall(
                                    name=_rn_csa("UBOUND"),
                                    args=[_tgt_var, CppLiteral(value="1", lit_type="INTEGER")],
                                    is_intrinsic=True,
                                ).render()
                                _lv_t = _ditn_csa(int_width)
                                _elem_lhs = CppFortranArrayRef(
                                    name=lhs.name,
                                    safe_name=lhs.safe_name,
                                    indices=[CppVariableRef(name="_lv0")],
                                    module_name=lhs.module_name,
                                )
                                stmts = [
                                    CppFor(
                                        init=f"{_lv_t} _lv0 = {_lo_s}",
                                        cond_obj=CppBinaryOp(
                                            left=CppVariableRef(name="_lv0"),
                                            op=" <= ",
                                            right=CppLiteral(value=_hi_s),
                                        ),
                                        incr="++_lv0",
                                        body=[CppExprStmt(expr_obj=CppBinaryOp(left=_elem_lhs, op=" = ", right=rhs))],
                                    )
                                ]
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
            (rec for rec in bnode.records if isinstance(rec, PlanID) and rec.family is PlanFamily.IO),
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

        def _resolve_io_var_name(fld_name: str, raw_name: str) -> str:
            low_n = raw_name.strip().lower()
            if not low_n:
                return ""
            if low_n in active_state.local_vars:
                return active_state.local_vars[low_n]
            refs_io = bnode.records if isinstance(bnode.records, tuple) else ()
            ref_io = next(
                (
                    r for r in refs_io
                    if isinstance(r, ReferenceID)
                    and (r.field_path == (fld_name,) or (r.field_path and r.field_path[-1] == fld_name))
                ),
                None,
            )
            if ref_io is not None and program.reference(ref_io).targets.cases:
                eid_io = guarded_case_value(program.reference(ref_io).targets, bnode.source_guard)
                np_io = program.single_name_for(eid_io)
                return module_var_ref_expr(program, eid_io, np_io).render()
            from src.abi.target import DEFAULT_TARGET
            return DEFAULT_TARGET.safe_ident(low_n)

        def _io_spec_var_name(fld_name: str) -> str:
            fv = source_single_field(syntax, fld_name)
            if isinstance(fv, SourceChild):
                return lower_bound_expr(
                    program, fv.node_id, int_width, real_width,
                    local_vars=active_state.local_vars or None,
                    optional_bindings=active_state.optional_bindings,
                    non_ptr_shadows=active_state.non_ptr_shadows,
                ).render()
            if isinstance(fv, SourceScalarValue) and isinstance(fv.value, int) and not isinstance(fv.value, bool):
                return str(fv.value)
            raw_sv = source_scalar_str(syntax, fld_name).strip()
            if not raw_sv:
                return ""
            if raw_sv.lstrip("+-").isdigit():
                return raw_sv
            return _resolve_io_var_name(fld_name, raw_sv)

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
            ru = "*" if io_type in ("PRINT", "TYPE") else source_scalar_str(syntax, "unit", "").strip()
            if ru in ("", "*") and io_type in ("REWIND", "BACKSPACE", "ENDFILE", "FLUSH"):
                io_items_raw = [it for it in source_field(syntax, "io_list") if isinstance(it, SourceChild)]
                if io_items_raw:
                    return lower_bound_expr(
                        program, io_items_raw[0].node_id, int_width, real_width,
                        local_vars=active_state.local_vars or None,
                        optional_bindings=active_state.optional_bindings,
                        non_ptr_shadows=active_state.non_ptr_shadows,
                    ).render()
            if ru in ("", "*"):
                return default_unit
            if ru.lstrip("+-").isdigit():
                return ru
            return _resolve_io_var_name("unit", ru)

        extra_spec_map: dict[str, tuple[str, CppExpression | None]] = {}
        if isinstance(io_plan, IOPlan) and io_plan.extra_char_specs:
            for sp_k, sp_val, sp_eid in io_plan.extra_char_specs:
                if not isinstance(sp_eid, EntityID):
                    extra_spec_map[sp_k] = (sp_val, None)
                else:
                    if sp_val in active_state.local_vars:
                        extra_spec_map[sp_k] = ("", CppVariableRef(name=active_state.local_vars[sp_val]))
                    else:
                        sp_np = program.single_name_for(sp_eid)
                        extra_spec_map[sp_k] = ("", CppVariableRef(name=sp_np.emitted_name, module_name=sp_np.module_name))

        def _io_char_spec(fld_name: str) -> tuple[str, CppExpression | None]:
            if fld_name in extra_spec_map:
                return extra_spec_map[fld_name]
            fv = source_single_field(syntax, fld_name)
            if isinstance(fv, SourceChild):
                fn = program.node(fv.node_id).syntax.source
                f_sp = fn.node_id.structural_path
                f_tag = str(f_sp[1]) if len(f_sp) > 1 else ""
                if f_tag == "Literal":
                    lt = source_scalar_str(fn, "lit_type").strip().upper()
                    if lt in ("CHARACTER", "STRING"):
                        raw_lit = source_scalar_str(fn, "literal")
                        was_q, decoded = _decode_fortran_str_text(raw_lit, escape_cpp=True)
                        return (decoded if was_q else raw_lit.replace("\\", "\\\\").replace('"', '\\"')), None
                return "", lower_bound_expr(
                    program, fv.node_id, int_width, real_width,
                    local_vars=active_state.local_vars or None,
                    optional_bindings=active_state.optional_bindings,
                    non_ptr_shadows=active_state.non_ptr_shadows,
                )
            raw_s = source_scalar_str(syntax, fld_name).strip()
            if not raw_s:
                return "", None
            was_q, decoded = _decode_fortran_str_text(raw_s, escape_cpp=True)
            if was_q:
                return decoded, None
            refs = bnode.records if isinstance(bnode.records, tuple) else ()
            ref_id = next(
                (r for r in refs if isinstance(r, ReferenceID) and r.field_path == (fld_name,)),
                None,
            )
            low_s = raw_s.lower()
            if low_s in active_state.local_vars:
                return "", CppVariableRef(name=active_state.local_vars[low_s])
            if ref_id is not None and program.reference(ref_id).targets.cases:
                eid = guarded_case_value(program.reference(ref_id).targets, bnode.source_guard)
                np = program.single_name_for(eid)
                return "", CppVariableRef(name=np.emitted_name, module_name=np.module_name)
            return "", CppVariableRef(name=low_s)

        iostat_e = _io_spec_expr("iostat_var")
        iostat_val: str | CppExpression = iostat_e if iostat_e is not None else _io_spec_var_name("iostat_var")
        iomsg_e = _io_spec_expr("iomsg_var")
        iomsg_val: str | CppExpression = iomsg_e if iomsg_e is not None else _io_spec_var_name("iomsg_var")
        err_lbl = source_scalar_int(syntax, "err_label", 0) or None
        end_lbl = source_scalar_int(syntax, "end_label", 0) or None
        eor_lbl = source_scalar_int(syntax, "eor_label", 0) or None

        if io_type == "OPEN":
            nu_var = ""
            for fld in syntax.fields:
                for sub in fld.items:
                    if isinstance(sub, SourceMappingValue):
                        for me in sub.entries:
                            if me.key in ("newunit", "newunit_var") and isinstance(me.value, SourceScalarValue) and isinstance(me.value.value, str):
                                nu_var = _resolve_io_var_name(me.key, me.value.value)
            file_s, file_e = _io_char_spec("file")
            status_s, status_e = _io_char_spec("status")
            access_s, access_e = _io_char_spec("access")
            form_s, form_e = _io_char_spec("form")
            action_s, action_e = _io_char_spec("action")
            position_s, position_e = _io_char_spec("position")
            delim_s, delim_e = _io_char_spec("delim")
            sign_s, sign_e = _io_char_spec("sign")
            pad_s, pad_e = _io_char_spec("pad")
            blank_s, blank_e = _io_char_spec("blank")
            stmts = [
                CppOpenStmt(
                    unit=_io_unit_str("6") if not nu_var else "",
                    file=file_s,
                    file_expr=file_e,
                    status=status_s,
                    status_expr=status_e,
                    access=access_s,
                    access_expr=access_e,
                    form=form_s,
                    form_expr=form_e,
                    recl=_io_spec_var_name("recl") or None,
                    action=action_s,
                    action_expr=action_e,
                    position=position_s,
                    position_expr=position_e,
                    delim=delim_s,
                    delim_expr=delim_e,
                    sign=sign_s,
                    sign_expr=sign_e,
                    pad=pad_s,
                    pad_expr=pad_e,
                    blank=blank_s,
                    blank_expr=blank_e,
                    iostat_var=iostat_val,
                    newunit_var=nu_var,
                    err_label=err_lbl,
                )
            ]
        elif io_type == "CLOSE":
            close_status_s, close_status_e = _io_char_spec("status")
            stmts = [
                CppCloseStmt(
                    unit=_io_unit_str("6"),
                    status=close_status_s,
                    status_expr=close_status_e,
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
                iol_items: list[CppExpression] = []
                for it in source_field(syntax, "io_list"):
                    if not isinstance(it, SourceChild):
                        continue
                    it_e = lower_bound_expr(
                        program, it.node_id, int_width, real_width,
                        local_vars=active_state.local_vars or None,
                        in_io_list=True,
                        optional_bindings=active_state.optional_bindings,
                    )
                    iol_items.extend(
                        _expand_io_expr_iter(
                            program,
                            bnode.source_guard,
                            it_e,
                            expr_type_in_domain(program, it.node_id),
                            expr_rank_in_domain(program, it.node_id),
                        )
                    )
                iol_int_t = default_int_type_name(int_width)
                iol_len_fn = runtime_name("_IO_ITEM_LENGTH")
                iol_terms = [
                    CppStaticCast(
                        target_type=iol_int_t,
                        inner=CppFunctionCall(name=iol_len_fn, args=[it_e], is_intrinsic=True),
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
                inq_file_s, inq_file_e = _io_char_spec("file")
                stmts = [
                    CppInquireStmt(
                        unit=_io_unit_str(""),
                        file=inq_file_s,
                        file_expr=inq_file_e,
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
            nml_group = (
                io_plan.resolved_nml_group
                if isinstance(io_plan, IOPlan) and io_plan.resolved_nml_group
                else source_scalar_str(syntax, "nml_group").strip().lower()
            )
            fmt_expr_f = source_single_field(syntax, "fmt_expr")
            fmt_expr_c: CppExpression | None = None
            fmt_expr_is_char = True
            fmt_expr_is_array = False
            raw_fmt = source_scalar_str(syntax, "fmt", "").strip()
            if io_plan is not None and io_plan.resolved_format_text:
                cpp_fmt = _fortran_fmt_to_cpp(io_plan.resolved_format_text, from_format_stmt=True)
            elif not nml_group and isinstance(fmt_expr_f, SourceChild):
                fn_syn = program.node(fmt_expr_f.node_id).syntax.source
                fn_sp = fn_syn.node_id.structural_path
                fn_tag = str(fn_sp[1]) if len(fn_sp) > 1 else ""
                if (
                    fn_tag == "Literal"
                    and source_scalar_str(fn_syn, "lit_type").strip().upper() in ("CHARACTER", "STRING")
                ):
                    cpp_fmt = _fortran_fmt_to_cpp(source_scalar_str(fn_syn, "literal"))
                elif (
                    fn_tag == "Identifier"
                    and source_scalar_str(fn_syn, "name").strip().lower() in active_state.assign_labels
                    and active_state.format_labels
                ):
                    id_name = source_scalar_str(fn_syn, "name").strip().lower()
                    matched_lbls = [
                        lbl for lbl in active_state.assign_labels[id_name]
                        if lbl in active_state.format_labels
                    ]
                    if matched_lbls:
                        fmt_sel: CppExpression
                        if len(matched_lbls) == 1:
                            fmt_sel = CppStringLiteral(value=active_state.format_labels[matched_lbls[0]])
                        else:
                            fmt_sel = CppStringLiteral(value='""')
                            is_ifort_i8_fmt = program.fortran_compiler == "ifort" and int_width == 8
                            fmt_codes = _assign_label_code_map(active_state.assign_labels[id_name]) if is_ifort_i8_fmt else {}
                            assign_ref = CppVariableRef(
                                name=active_state.local_vars.get(id_name, id_name) if is_ifort_i8_fmt else f"_f2c_assign_{id_name}"
                            )
                            for lbl in reversed(matched_lbls):
                                cmp_val = fmt_codes.get(lbl, lbl) if is_ifort_i8_fmt else lbl
                                fmt_sel = CppConditional(
                                    condition=CppBinaryOp(
                                        left=assign_ref,
                                        op=" == ",
                                        right=CppLiteral(value=str(cmp_val), lit_type="INTEGER"),
                                    ),
                                    when_true=CppStringLiteral(value=active_state.format_labels[lbl]),
                                    when_false=fmt_sel,
                                )
                        fmt_expr_c = fmt_sel
                        fmt_expr_is_char = True
                        fmt_expr_is_array = False
                        cpp_fmt = "*"
                    else:
                        fmt_expr_c = lower_bound_expr(
                            program, fmt_expr_f.node_id, int_width, real_width,
                            local_vars=active_state.local_vars or None,
                            optional_bindings=active_state.optional_bindings,
                            non_ptr_shadows=active_state.non_ptr_shadows,
                        )
                        ft = expr_type_in_domain(program, fmt_expr_f.node_id)
                        fmt_expr_is_char = isinstance(ft, IntrinsicTypeExpr) and ft.category is IntrinsicCategory.CHARACTER
                        fmt_expr_is_array = expr_rank_in_domain(program, fmt_expr_f.node_id) > 0
                        cpp_fmt = _fortran_fmt_to_cpp(raw_fmt) if raw_fmt else "*"
                else:
                    fmt_expr_c = lower_bound_expr(
                        program, fmt_expr_f.node_id, int_width, real_width,
                        local_vars=active_state.local_vars or None,
                        optional_bindings=active_state.optional_bindings,
                        non_ptr_shadows=active_state.non_ptr_shadows,
                    )
                    ft = expr_type_in_domain(program, fmt_expr_f.node_id)
                    fmt_expr_is_char = isinstance(ft, IntrinsicTypeExpr) and ft.category is IntrinsicCategory.CHARACTER
                    fmt_expr_is_array = expr_rank_in_domain(program, fmt_expr_f.node_id) > 0
                    cpp_fmt = _fortran_fmt_to_cpp(raw_fmt) if raw_fmt else "*"
            elif raw_fmt == "*":
                cpp_fmt = "*"
            elif raw_fmt:
                cpp_fmt = _fortran_fmt_to_cpp(raw_fmt)
            else:
                cpp_fmt = "*"

            internal_file_name: str | None = None
            internal_file_array = False
            internal_file_lo: int | CppExpression | None = None
            internal_file_hi: int | CppExpression | None = None
            is_std_unit = False
            ifile_f = source_single_field(syntax, "internal_file")
            if not isinstance(ifile_f, SourceChild):
                uf_cand = source_single_field(syntax, "unit")
                if isinstance(uf_cand, SourceChild):
                    ut_cand = expr_type_in_domain(program, uf_cand.node_id)
                    if isinstance(ut_cand, IntrinsicTypeExpr) and ut_cand.category is IntrinsicCategory.CHARACTER:
                        ifile_f = uf_cand
            if isinstance(ifile_f, SourceChild):
                ifile_e = lower_bound_expr(
                    program, ifile_f.node_id, int_width, real_width,
                    local_vars=active_state.local_vars or None,
                    optional_bindings=active_state.optional_bindings,
                    non_ptr_shadows=active_state.non_ptr_shadows,
                )
                ifile_t = expr_type_in_domain(program, ifile_f.node_id)
                if isinstance(ifile_t, IntrinsicTypeExpr) and ifile_t.category is IntrinsicCategory.CHARACTER:
                    if io_type in ("WRITE", "PRINT", "TYPE"):
                        ifile_e = _as_elem_substr_view(ifile_e, int_width, real_width)
                    if isinstance(ifile_e, CppSubstringRef):
                        if io_type == "READ":
                            internal_file_name = ifile_e.render()
                        else:
                            internal_file_name = replace(ifile_e, base_only=True).render()
                            internal_file_lo = ifile_e.lo
                            internal_file_hi = ifile_e.hi
                    else:
                        internal_file_name = ifile_e.render()
                        internal_file_array = expr_rank_in_domain(program, ifile_f.node_id) > 0
                        if not internal_file_array:
                            from src.hir.semantic_plans import ShapeSpec as _SS_if
                            from src.hir.semantic_values import StorageKind
                            if_bnode = program.node(ifile_f.node_id)
                            if_sp_io = if_bnode.node_id.structural_path
                            if_is_ident = len(if_sp_io) > 1 and str(if_sp_io[1]) == "Identifier"
                            if_ref = next(
                                (r for r in (if_bnode.records if isinstance(if_bnode.records, tuple) else ()) if isinstance(r, ReferenceID)),
                                None,
                            )
                            if if_is_ident and if_ref is not None and program.reference(if_ref).targets.cases:
                                if_eid = guarded_case_value(program.reference(if_ref).targets, bnode.source_guard)
                                if_decls = program.entity(if_eid).declarations
                                if if_decls:
                                    if_st = guarded_case_value_or_none(if_decls[0].storage, bnode.source_guard)
                                    if_shp = guarded_case_value_or_none(if_decls[0].shape, bnode.source_guard)
                                    if (
                                        not isinstance(if_shp, _SS_if)
                                        and isinstance(if_st, StorageID)
                                        and if_st.kind == StorageKind.COMMON
                                        and not is_uncond_module_common_scalar(
                                            program, if_st, if_eid, bnode.source_guard
                                        )
                                    ):
                                        internal_file_name = f"(*({internal_file_name})._ptr)"
                else:
                    cpp_unit = ifile_e.render()
            elif source_scalar_str(syntax, "internal_file"):
                raw_if_name = source_scalar_str(syntax, "internal_file").strip().lower()
                internal_file_name = active_state.local_vars.get(raw_if_name, raw_if_name)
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
                and not isinstance(fmt_expr_f, SourceChild)
                and (io_plan is None or not io_plan.resolved_format_text)
                and raw_fmt == ""
                and not is_std_unit
                and internal_file_name is None
            )

            nml_pairs: list[tuple[str, CppExpression]] = []
            if io_plan is not None and io_plan.namelist_entities:
                for ent_gv in io_plan.namelist_entities:
                    neid = guarded_case_value_or_none(ent_gv, bnode.source_guard)
                    if neid is None:
                        continue
                    n_np = program.single_name_for(neid)
                    nname = n_np.emitted_name
                    n_decl = program.entity(neid).declarations[0] if program.entity(neid).declarations else None
                    n_t = guarded_case_value_or_none(n_decl.type, bnode.source_guard) if n_decl else None
                    n_s = guarded_case_value_or_none(n_decl.shape, bnode.source_guard) if n_decl else None
                    n_role = guarded_case_value_or_none(n_decl.role, bnode.source_guard) if n_decl else None
                    n_rk = len(n_s.dimensions) if isinstance(n_s, ShapeSpec) else 0
                    base_is_ptr = bool(
                        n_rk == 0
                        and isinstance(n_t, DerivedTypeExpr)
                        and (n_t.polymorphic or (n_role and (n_role.pointer or n_role.allocatable)))
                    )
                    nml_pairs.extend(
                        _expand_nml_pairs_iter(
                            program,
                            bnode.source_guard,
                            _fortran_nml_key(nname),
                            CppVariableRef(name=nname, module_name=n_np.module_name),
                            n_t,
                            n_rk,
                            via_pointer=base_is_ptr,
                        )
                    )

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
            rec_str = _io_spec_var_name("rec") or None
            pos_str = _io_spec_var_name("pos") or None
            adv_raw_s, adv_raw_e = _io_char_spec("advance")
            adv_str = adv_raw_s.strip().upper() if adv_raw_s else ""
            dec_raw_s, dec_raw_e = _io_char_spec("decimal")
            dec_str = dec_raw_s.strip().upper() if dec_raw_s else ""
            hoist_stmts: list[CppStatement] = []
            hoist_set = set(io_plan.hoisted_item_indices) if io_plan is not None else set()
            item_exprs: list[CppExpression] = []
            flat_io_nodes = flatten_io_group_node_ids(
                source_field(syntax, "io_list"),
                lambda nid: program.node(nid).syntax.source,
                lambda nid: expr_const_in_domain(program, nid) is not None,
            )
            dtio_by_idx: dict[int, DtioItemPlan] = (
                {d.item_index: d for d in io_plan.dtio_items}
                if isinstance(io_plan, IOPlan) and io_plan.dtio_items
                else {}
            )

            def _emit_one_dtio(
                dtio_nid: NodeID,
                dtio_plan: DtioItemPlan,
                *,
                adv_arg: str,
                term_arg: bool,
            ) -> list[CppStatement]:
                obj_e = lower_bound_expr(
                    program,
                    dtio_nid,
                    int_width,
                    real_width,
                    local_vars=active_state.local_vars or None,
                    in_io_list=True,
                    is_read_io=is_read_io,
                    logical_io_tag="",
                    optional_bindings=active_state.optional_bindings,
                    non_ptr_shadows=active_state.non_ptr_shadows,
                )
                if dtio_plan.dispatch_binding:
                    proc_sym = ""
                elif isinstance(dtio_plan.proc_entity, EntityID):
                    p_np = program.single_name_for(dtio_plan.proc_entity)
                    proc_sym = DEFAULT_TARGET.call_symbol(p_np.emitted_name, p_np.module_name)
                else:
                    proc_sym = DEFAULT_TARGET.call_symbol(dtio_plan.proc_name, dtio_plan.module_name)
                dt_np = program.single_name_for(dtio_plan.declared_type_id.defining_entity)
                dt_cpp_t = CppNamedType(name=dt_np.emitted_name)
                iomsg_s = (iomsg_val if isinstance(iomsg_val, str) else iomsg_val.render()) or None
                iostat_s = iostat_val or None
                if dtio_plan.item_rank == 0:
                    if dtio_plan.dtv_is_polymorphic and dtio_plan.item_is_polymorphic:
                        dt_obj_e: CppExpression = CppF2CArg(
                            inner=obj_e, int_width=int_width, real_width=real_width
                        )
                        obj_is_abi = True
                        obj_is_desc = False
                    elif dtio_plan.dtv_is_polymorphic:
                        base_dt_e = (
                            descriptor_value_expr(obj_e)
                            if dtio_plan.item_is_pointer_or_alloc_scalar
                            else obj_e
                        )
                        dt_obj_e = class_descriptor_arg(
                            base_dt_e,
                            int_width,
                            real_width,
                            tagged=True,
                            actual_cpp_type=dt_cpp_t,
                        )
                        obj_is_abi = True
                        obj_is_desc = False
                    else:
                        dt_obj_e = obj_e
                        obj_is_abi = False
                        obj_is_desc = dtio_plan.item_is_pointer_or_alloc_scalar
                    return [
                        CppDefinedIoWriteStmt(
                            proc_symbol=proc_sym,
                            dispatch_binding=dtio_plan.dispatch_binding,
                            dispatch_expr=(obj_e if dtio_plan.dispatch_binding else None),
                            object_expr=dt_obj_e,
                            object_is_descriptor=obj_is_desc,
                            object_is_abi_arg=obj_is_abi,
                            unit=cpp_unit,
                            internal_file=internal_file_name or None,
                            iotype=dtio_plan.iotype,
                            iostat_var=iostat_s,
                            iomsg_var=iomsg_s,
                            int_width=int_width,
                            advance=adv_arg,
                            terminate=term_arg,
                            is_read=is_read_io,
                        )
                    ]
                active_state.select_counter += 1
                idx_v = f"_f2c_dtio_i_{active_state.select_counter}"
                idx_ref = CppVariableRef(name=idx_v)
                if dtio_plan.dtv_is_polymorphic and dtio_plan.item_is_polymorphic:
                    elem_dt_e: CppExpression = CppF2CArg(
                        inner=CppMethodCall(target=obj_e, method="flat_elem_desc", args=[idx_ref]),
                        int_width=int_width,
                        real_width=real_width,
                    )
                elif dtio_plan.dtv_is_polymorphic:
                    elem_dt_e = class_descriptor_arg(
                        CppMethodCall(target=obj_e, method="flat_elem", args=[idx_ref]),
                        int_width,
                        real_width,
                        tagged=True,
                        actual_cpp_type=dt_cpp_t,
                    )
                else:
                    elem_dt_e = CppMethodCall(target=obj_e, method="flat_elem", args=[idx_ref])
                loop_dtio = CppFor(
                    init=f"{default_int_type_name(int_width)} {idx_v} = 0",
                    cond_obj=CppBinaryOp(
                        left=idx_ref,
                        op=" < ",
                        right=CppMethodCall(target=obj_e, method="size", args=[]),
                    ),
                    incr=f"++{idx_v}",
                    body=[
                        CppDefinedIoWriteStmt(
                            proc_symbol=proc_sym,
                            dispatch_binding=dtio_plan.dispatch_binding,
                            dispatch_expr=(
                                CppMethodCall(target=obj_e, method="flat_elem_desc", args=[idx_ref])
                                if dtio_plan.dispatch_binding and dtio_plan.item_is_polymorphic
                                else (obj_e if dtio_plan.dispatch_binding else None)
                            ),
                            object_expr=elem_dt_e,
                            object_is_descriptor=False,
                            object_is_abi_arg=dtio_plan.dtv_is_polymorphic,
                            unit=cpp_unit,
                            internal_file=internal_file_name or None,
                            iotype=dtio_plan.iotype,
                            iostat_var=iostat_s,
                            iomsg_var=iomsg_s,
                            int_width=int_width,
                            advance=adv_arg,
                            terminate=False,
                            is_read=is_read_io,
                        )
                    ],
                )
                out_arr_dtio: list[CppStatement] = [loop_dtio]
                if term_arg and adv_arg.upper() != "NO" and not internal_file_name:
                    out_arr_dtio.append(
                        CppExprStmt(
                            expr_obj=CppFunctionCall(
                                name=runtime_name("_LISTDIRECTED_END"),
                                args=[CppVariableRef(name=cpp_unit or "6")],
                                is_intrinsic=True,
                            )
                        )
                    )
                return out_arr_dtio

            handled_dtio = False
            if (
                dtio_by_idx
                and fmt_expr_c is None
                and not err_lbl
                and not end_lbl
                and not rec_str
                and not pos_str
                and len(flat_io_nodes) == 1
                and 0 in dtio_by_idx
            ):
                stmts = _emit_one_dtio(
                    flat_io_nodes[0],
                    dtio_by_idx[0],
                    adv_arg=adv_str,
                    term_arg=True,
                )
                handled_dtio = True
            elif (
                dtio_by_idx
                and not is_read_io
                and cpp_fmt == "*"
                and fmt_expr_c is None
                and internal_file_name is None
                and not adv_str
                and not err_lbl
                and not end_lbl
                and not rec_str
                and not pos_str
                and len(flat_io_nodes) >= 2
            ):
                stmts = []
                run_start = 0
                n_nodes_io = len(flat_io_nodes)
                for idx_r in range(n_nodes_io + 1):
                    at_end_r = idx_r == n_nodes_io
                    same_r = (not at_end_r) and ((idx_r in dtio_by_idx) == (run_start in dtio_by_idx))
                    if at_end_r or not same_r:
                        adv_r = "" if at_end_r else "NO"
                        if run_start in dtio_by_idx:
                            for k_r in range(run_start, idx_r):
                                stmts.extend(
                                    _emit_one_dtio(
                                        flat_io_nodes[k_r],
                                        dtio_by_idx[k_r],
                                        adv_arg=adv_r,
                                        term_arg=(k_r == idx_r - 1 and at_end_r),
                                    )
                                )
                        else:
                            run_exprs: list[CppExpression] = []
                            for k_r in range(run_start, idx_r):
                                r_nid = flat_io_nodes[k_r]
                                r_e = lower_bound_expr(
                                    program,
                                    r_nid,
                                    int_width,
                                    real_width,
                                    local_vars=active_state.local_vars or None,
                                    in_io_list=True,
                                    is_read_io=False,
                                    logical_io_tag=logical_io_tag,
                                    optional_bindings=active_state.optional_bindings,
                                    non_ptr_shadows=active_state.non_ptr_shadows,
                                )
                                r_st = program.node(r_nid).syntax.source.node_id.structural_path
                                r_tag = str(r_st[1]) if len(r_st) > 1 else ""
                                run_exprs.extend(
                                    _expand_io_expr_iter(
                                        program,
                                        bnode.source_guard,
                                        r_e,
                                        expr_type_in_domain(program, r_nid),
                                        expr_rank_in_domain(program, r_nid),
                                        logical_wrapper=(
                                            _wrap_io_logical
                                            if (logical_io_tag and r_tag != "ImpliedDo")
                                            else None
                                        ),
                                    )
                                )
                            stmts.append(
                                CppWriteStmt(
                                    unit=cpp_unit,
                                    fmt="*",
                                    fmt_expr=None,
                                    fmt_expr_is_char=True,
                                    fmt_expr_is_array=False,
                                    items=run_exprs,
                                    int_width=int_width,
                                    real_width=real_width,
                                    iostat_var=iostat_val or None,
                                    iomsg_var=iomsg_val or None,
                                    err_label=err_lbl,
                                    end_label=end_lbl,
                                    advance=adv_r,
                                    rec=rec_str,
                                    pos=pos_str,
                                    internal_file=None,
                                    internal_file_array=False,
                                    internal_file_lo=None,
                                    internal_file_hi=None,
                                    nml_group="",
                                    namelist_items=[],
                                    unformatted=False,
                                )
                            )
                        run_start = idx_r
                handled_dtio = True

            if not handled_dtio:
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

                if io_type == "READ":
                    size_e = _io_spec_expr("size_out_var")
                    size_val: str | CppExpression = size_e if size_e is not None else _io_spec_var_name("size_out_var")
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
                            decimal=dec_str,
                            decimal_expr=dec_raw_e,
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
        sel_t = expr_type_in_domain(program, sel_fld.node_id)
        sel_is_assumed_rank = False
        sel_ident_name = ""
        sel_src = program.node(sel_fld.node_id).syntax.source
        if len(sel_src.node_id.structural_path) > 1 and sel_src.node_id.structural_path[1] == "Identifier":
            sel_ident_name = (
                source_scalar_str(sel_src, "name") or source_scalar_str(sel_src, "base_name")
            ).strip().lower()
        if sel_ident_name and sel_ident_name in active_state.assumed_rank_vars:
            sel_is_assumed_rank = True
        sel_bnode = program.node(sel_fld.node_id)
        sel_eid: EntityID | None = None
        if isinstance(sel_bnode.records, tuple):
            for _sr in sel_bnode.records:
                if isinstance(_sr, ReferenceID):
                    for _src in program.reference(_sr).targets.cases:
                        if sel_eid is None:
                            sel_eid = _src.value
                        for _sd in program.entity(_src.value).declarations:
                            for _ssc in _sd.shape.cases:
                                if isinstance(_ssc.value, ShapeSpec) and any(
                                    _sfc.value is ShapeForm.ASSUMED_RANK for _sfc in _ssc.value.form.cases
                                ):
                                    sel_is_assumed_rank = True
        if sel_eid is None and sel_ident_name:
            sel_eid = active_state.select_assoc_entities.get(sel_ident_name)
        explicit_assoc_name = source_scalar_str(syntax, "name").strip().lower()
        assoc_name = explicit_assoc_name if (explicit_assoc_name and explicit_assoc_name != sel_ident_name) else ""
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

        if sel_is_assumed_rank:
            from dataclasses import replace as _dc_replace_sr
            from src.abi.names import poly_rank0_sync_fn_name as _r0_sync

            bind_name_sr = explicit_assoc_name or sel_ident_name
            base_ar_vars = set(active_state.assumed_rank_vars)
            def_ar_vars = frozenset(base_ar_vars | ({bind_name_sr} if bind_name_sr else set()))
            case_ar_vars = frozenset(base_ar_vars - ({bind_name_sr} if bind_name_sr else set()))
            sa_entities_sr = (
                {**active_state.select_assoc_entities, bind_name_sr: sel_eid}
                if bind_name_sr and sel_eid is not None
                else active_state.select_assoc_entities
            )
            br_state = active_state
            prelude_sr: list[CppStatement] = []
            if assoc_name:
                br_state = _dc_replace_sr(
                    active_state,
                    local_vars={**active_state.local_vars, assoc_name: assoc_name},
                    select_assoc_entities=sa_entities_sr,
                )
                prelude_sr.append(
                    CppVarDecl(
                        name=assoc_name,
                        type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0)),
                        is_shadow=True,
                        init_expr=sel_expr,
                    )
                )
            elif sa_entities_sr is not active_state.select_assoc_entities:
                br_state = _dc_replace_sr(active_state, select_assoc_entities=sa_entities_sr)
            def_state = _dc_replace_sr(br_state, assumed_rank_vars=def_ar_vars)
            case_state = _dc_replace_sr(br_state, assumed_rank_vars=case_ar_vars)
            sel_var_ref = CppVariableRef(name=assoc_name) if assoc_name else sel_expr
            rank_call = CppFunctionCall(name=runtime_name("RANK"), args=[sel_var_ref], is_intrinsic=True)
            tail_sr: list[CppStatement] = _lower_body_fields(
                program, arena, source_field(syntax, "default_body"),
                int_width, real_width, emitted_entities, def_state,
            )
            sel_is_poly = isinstance(sel_t, UnlimitedPolymorphicTypeExpr) or (
                isinstance(sel_t, DerivedTypeExpr) and sel_t.polymorphic
            )
            for br_map in reversed(sr_branches_raw):
                entries = {e.key: e.value for e in br_map.entries}
                g_val = entries.get("guard")
                b_val = entries.get("body")
                if not isinstance(g_val, SourceMappingValue):
                    continue
                g_entries = {ge.key: ge.value for ge in g_val.entries}
                kv = g_entries.get("kind")
                rv = g_entries.get("rank")
                g_kind = str(kv.value).strip().lower() if isinstance(kv, SourceScalarValue) else ""
                g_rank = rv.value if isinstance(rv, SourceScalarValue) and isinstance(rv.value, int) else -99
                if g_kind != "rank" or g_rank < 0:
                    continue
                body_case = _lower_body_fields(
                    program, arena, (b_val,) if b_val is not None else (),
                    int_width, real_width, emitted_entities, case_state,
                )
                if bind_name_sr and g_rank == 0:
                    active_state.select_counter += 1
                    sc_name = f"_f2c_rank0_{bind_name_sr}_{active_state.select_counter}"
                    sc_type: CppType = (
                        CppFundamentalType("auto", 0)
                        if sel_is_poly
                        else CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
                    )
                    r0_prelude: list[CppStatement] = []
                    src_for_scalar: CppExpression = sel_var_ref
                    if sel_is_poly:
                        desc_alias = f"{sc_name}_sel"
                        r0_prelude.append(
                            CppVarDecl(
                                name=desc_alias,
                                type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0)),
                                init_expr=sel_var_ref,
                            )
                        )
                        src_for_scalar = CppVariableRef(name=desc_alias)
                    r0_prelude.extend([
                        CppVarDecl(
                            name=sc_name,
                            type=sc_type,
                            init_expr=CppMethodCall(target=src_for_scalar, method="scalar", args=[]),
                        ),
                        CppVarDecl(
                            name=bind_name_sr,
                            type=sc_type,
                            is_shadow=True,
                            init_expr=CppVariableRef(name=sc_name),
                        ),
                    ])
                    body_case = r0_prelude + body_case
                    if sel_is_poly:
                        body_case.append(
                            CppExprStmt(
                                expr_obj=CppFunctionCall(
                                    name=_r0_sync(),
                                    args=[CppVariableRef(name=bind_name_sr), CppVariableRef(name=f"{sc_name}_sel")],
                                )
                            )
                        )
                cond_sr = CppBinaryOp(
                    left=rank_call,
                    op=" == ",
                    right=CppLiteral(value=str(g_rank), lit_type="INTEGER"),
                )
                tail_sr = [CppIf(cond_obj=cond_sr, then_body=body_case, else_body=tail_sr)]
            stmts = [CppCompound(stmts=prelude_sr + tail_sr)] if (prelude_sr or tail_sr) else []
        else:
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
            prelude_sr = []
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
                type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0), is_rvalue=True),
                init_expr=sel_expr,
            )
        ]
        sel_ref = CppVariableRef(name=sel_tmp)
        safe_explicit_assoc = safe_ident(explicit_assoc_name) if explicit_assoc_name else ""
        safe_assoc = safe_ident(assoc_name) if assoc_name else ""
        sel_scope: ScopeID | None = None

        def _find_sel_scope(nid: NodeID) -> ScopeID | None:
            nd_s = program.node(nid)
            if isinstance(nd_s.records, tuple):
                rid_s = next((r for r in nd_s.records if isinstance(r, ReferenceID)), None)
                if rid_s is not None:
                    return rid_s.owner
            for fld_s in nd_s.syntax.source.fields:
                for it_s in fld_s.items:
                    if isinstance(it_s, SourceChild):
                        res_s = _find_sel_scope(it_s.node_id)
                        if res_s is not None:
                            return res_s
            return None

        sel_scope = _find_sel_scope(sel_fld.node_id)
        scope_rank_st: dict[ScopeID, int] = {}
        _sc_cur = sel_scope
        _sc_depth = 0
        while _sc_cur is not None:
            scope_rank_st[_sc_cur] = _sc_depth
            _sc_depth += 1
            _sc_cur = _sc_cur.parent

        default_state = active_state
        if explicit_assoc_name:
            from dataclasses import replace as _dc_replace_st
            default_state = _dc_replace_st(
                active_state,
                local_vars={**active_state.local_vars, explicit_assoc_name: safe_explicit_assoc},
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
                    name=safe_explicit_assoc,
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
                    local_vars={**br_state.local_vars, explicit_assoc_name: safe_explicit_assoc},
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
                    from src.hir.bound_program import MissingBoundRecord as _MBR_st
                    best_ly = None
                    best_rank_ly = (2, 10**9)
                    for ly in program.layouts:
                        emit_tname = program.single_name_for(ly.type_id.defining_entity).emitted_name.lower()
                        try:
                            td_src = program.node(ly.type_id.defining_entity.declaration_node).syntax.source
                            raw_tname = source_scalar_str(td_src, "name").strip().lower()
                        except _MBR_st:
                            raw_tname = emit_tname
                        if raw_tname == g_spec:
                            name_tier = 0
                        elif emit_tname == g_spec:
                            name_tier = 1
                        else:
                            continue
                        dist = scope_rank_st.get(ly.type_id.defining_entity.scope, 10**6)
                        rank_ly = (name_tier, dist)
                        if rank_ly < best_rank_ly:
                            best_rank_ly = rank_ly
                            best_ly = ly
                    if best_ly is not None:
                        br_cpp = type_expr_to_cpp(
                            DerivedTypeExpr(type_id=best_ly.type_id, polymorphic=False, parameters=()),
                            int_width, real_width, program=program,
                        )
                if br_cpp is not None:
                    gname = type_to_string(br_cpp)
                    if assoc_name:
                        if sel_rank > 0:
                            is_char_guard = isinstance(br_t, IntrinsicTypeExpr) and br_t.category is IntrinsicCategory.CHARACTER
                            bind_decl: CppStatement = CppVarDecl(
                                name=safe_assoc,
                                type=CppFundamentalType("auto", 0),
                                is_shadow=True,
                                init_expr=CppMethodCall(
                                    target=sel_ref,
                                    method="char_view" if is_char_guard else f"view<{gname}, {sel_rank}>",
                                    args=[],
                                ),
                            )
                        elif g_kind == "class_is":
                            from src.type_mapping import class_desc_type_name
                            tag_mem = "type_info" if isinstance(sel_t, DerivedTypeExpr) else "type"
                            cd_name = class_desc_type_name(gname)
                            bind_decl = CppVarDecl(
                                name=safe_assoc,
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
                                    name=safe_assoc,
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
                                    name=safe_assoc,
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
                    tag_kind = str(tag_info[1]) if tag_info is not None else "0"
                    cond = CppFunctionCall(
                        name=fn_is,
                        args=[sel_ref, CppLiteral(value=tag_expr), CppLiteral(value=tag_kind)],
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
            if program.fortran_compiler == "ifort" and int_width == 8:
                code_map = _assign_label_code_map(active_state.assign_labels.get(label_var, ()))
                selector_name = active_state.local_vars.get(label_var, label_var)
                cases = [
                    CppCase(
                        value=str(code_map.get(lbl, lbl)),
                        body=[CppGoto(label=lbl), CppExprStmt(expr_obj=CppLiteral(value="break"))],
                    )
                    for lbl in lbl_vals
                ]
            else:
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
        is_simple_diff = (
            isinstance(cond_expr, CppBinaryOp)
            and cond_expr.op == " - "
            and isinstance(cond_expr.left, (CppVariableRef, CppLiteral))
            and isinstance(cond_expr.right, (CppVariableRef, CppLiteral))
        )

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

        if neg_label == zero_label == pos_label:
            if isinstance(cond_expr, (CppVariableRef, CppLiteral)):
                stmts = [CppGoto(label=pos_label)]
            else:
                stmts = [
                    CppExprStmt(expr_obj=CppStaticCast(target_type="void", inner=cond_expr)),
                    CppGoto(label=pos_label),
                ]
        elif neg_label == zero_label:
            if (
                is_simple_diff
                and isinstance(cond_expr, CppBinaryOp)
                and cond_expr.left is not None
                and cond_expr.right is not None
            ):
                nz_cond: CppExpression = CppBinaryOp(
                    left=CppFunctionCall(
                        name=runtime_name("ARITH_IF_NEG"), args=[cond_expr.left, cond_expr.right]
                    ),
                    op=" || ",
                    right=CppFunctionCall(
                        name=runtime_name("ARITH_IF_ZERO"), args=[cond_expr.left, cond_expr.right]
                    ),
                )
            else:
                nz_cond = CppBinaryOp(left=cond_expr, op=" <= ", right=CppLiteral(value="0"))
            stmts = [
                CppIf(
                    cond_obj=nz_cond,
                    then_body=[CppGoto(label=neg_label)],
                    else_body=[CppGoto(label=pos_label)],
                )
            ]
        elif zero_label == pos_label:
            if (
                is_simple_diff
                and isinstance(cond_expr, CppBinaryOp)
                and cond_expr.left is not None
                and cond_expr.right is not None
            ):
                zp_cond: CppExpression = CppFunctionCall(
                    name=runtime_name("ARITH_IF_NEG"), args=[cond_expr.left, cond_expr.right]
                )
            else:
                zp_cond = CppBinaryOp(left=cond_expr, op=" < ", right=CppLiteral(value="0"))
            stmts = [
                CppIf(
                    cond_obj=zp_cond,
                    then_body=[CppGoto(label=neg_label)],
                    else_body=[CppGoto(label=pos_label)],
                )
            ]
        elif neg_label == pos_label:
            if (
                is_simple_diff
                and isinstance(cond_expr, CppBinaryOp)
                and cond_expr.left is not None
                and cond_expr.right is not None
            ):
                np_cond: CppExpression = CppFunctionCall(
                    name=runtime_name("ARITH_IF_ZERO"), args=[cond_expr.left, cond_expr.right]
                )
            else:
                np_cond = CppBinaryOp(left=cond_expr, op=" == ", right=CppLiteral(value="0"))
            stmts = [
                CppIf(
                    cond_obj=np_cond,
                    then_body=[CppGoto(label=zero_label)],
                    else_body=[CppGoto(label=pos_label)],
                )
            ]
        else:
            pre: list[CppStatement] = []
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
            neg_if = _arith_cmp(" < ", "ARITH_IF_NEG", neg_label)
            zero_if = _arith_cmp(" == ", "ARITH_IF_ZERO", zero_label)
            zero_if.else_body = [CppGoto(label=pos_label)]
            neg_if.else_body = [zero_if]
            stmts = [CppCompound(stmts=[*pre, neg_if])] if pre else [neg_if]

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

    stmt_label = source_scalar_int(syntax, "stmt_label" if tag == "DoLoop" else "label", 0)
    if program.invalid_subdomains:
        not_im_g, unknown_im, im_reason = _file_input_missing_info(
            program, arena, node_id.origin.file_id
        )
        if bnode.source_guard in unknown_im or (
            not_im_g != arena.true()
            and arena.satisfiable(arena.and_(bnode.source_guard, not_im_g)) is Proof.NO
        ):
            from src.cpp_ir.nodes import CppPreprocDirective

            err_msg = (im_reason or "unresolved input dependency").replace('"', '\\"')
            im_err_stmt: CppStatement = CppPreprocDirective(text=f'#error "{err_msg}"')
            if tag != "Declaration" and stmt_label > 0:
                return [CppLabel(label=stmt_label), im_err_stmt]
            return [im_err_stmt]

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

    inv_recs: tuple[InvalidSubdomainRecord, ...] = ()
    known_inv: list[GuardID] = []
    not_known_inv = arena.true()
    if program.invalid_subdomains:
        inv_recs = _collect_invalid_subdomains_in_syntax(program, syntax)
        if inv_recs:
            unknown_inv = {
                r.guard for r in inv_recs if arena.satisfiable(r.guard) is Proof.UNKNOWN
            }
            known_inv = [
                r.guard for r in inv_recs if arena.satisfiable(r.guard) is not Proof.UNKNOWN
            ]
            if known_inv:
                not_known_inv = arena.and_(*(arena.not_(g) for g in known_inv))
            pre_valid_g = arena.and_(bnode.source_guard, not_known_inv)
            if bnode.source_guard in unknown_inv or arena.satisfiable(pre_valid_g) is Proof.NO:
                from src.cpp_ir.nodes import CppPreprocDirective

                err_msg = inv_recs[0].reason.replace('"', '\\"')
                err_stmt: CppStatement = CppPreprocDirective(text=f'#error "{err_msg}"')
                return [CppLabel(label=stmt_label), err_stmt] if stmt_label > 0 else [err_stmt]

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
    if inv_recs and stmts and known_inv:
        inv_g = arena.or_(*known_inv)
        valid_g = arena.and_(bnode.source_guard, not_known_inv)
        if arena.satisfiable(inv_g) is not Proof.NO:
            from src.cpp_ir.nodes import CppPreprocDirective
            from src.lowering.bound_guards import guarded_statements

            err_msg = inv_recs[0].reason.replace('"', '\\"')
            post_err_stmt: CppStatement = CppPreprocDirective(text=f'#error "{err_msg}"')
            if arena.satisfiable(valid_g) is not Proof.NO:
                stmts = guarded_statements(
                    program,
                    arena,
                    bnode.source_guard,
                    [
                        (valid_g, stmts),
                        (inv_g, [post_err_stmt]),
                    ],
                )
            else:
                stmts = [post_err_stmt]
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
        if rec.status in (ConfigDomainStatus.SOURCE_INVALID, ConfigDomainStatus.INPUT_MISSING):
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
        expr = module_var_ref_expr(program, base_eid, np)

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
    target_var_decls: Sequence[CppStatement] | None = None,
) -> list[CppStatement]:
    """Lower all StoragePlan DATA_INITIALIZE actions in *scope_id*."""
    from src.cpp_ir.expressions import CppAddrOf
    from src.hir.semantic_values import StorageKind
    from src.lowering.bound_guards import guarded_statements

    static_scalar_by_name: dict[str, CppVarDecl] = {}
    if target_var_decls:
        for d in target_var_decls:
            if (
                isinstance(d, CppVarDecl)
                and d.is_static
                and not d.is_const
                and not isinstance(d.type, (CppArrayType, CppTemplateType, CppStringType))
            ):
                static_scalar_by_name[d.name] = d
    _refs_e, _refs_f, shared_storage_eids, _ents_s = _program_ref_index(program)

    collected: list[tuple[int, int, GuardID, DataWrite]] = []
    for splan in program.storage_for_scope(scope_id):
        if not splan.initialization:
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
            if isinstance(wr.target_type, IntrinsicTypeExpr) and wr.target_type.category is IntrinsicCategory.CHARACTER:
                stmt = CppExprStmt(
                    expr_obj=CppMethodCall(
                        target=lhs,
                        method=(
                            "bind_to"
                            if isinstance(wr.target_type.character_length, DeferredCharacterLength)
                            else "bind_address"
                        ),
                        args=[rhs_tgt],
                    )
                )
            else:
                stmt = CppExprStmt(
                    expr_obj=CppBinaryOp(left=lhs, op=" = ", right=CppAddrOf(inner=rhs_tgt))
                )
        elif wr.kind is DataWriteKind.VALUE and not isinstance(wr.const_value, NoDataConstValue):
            rhs_val = _const_value_to_cpp(
                wr.const_value, wr.target_type, int_width, real_width, program=program
            )
            if (
                static_scalar_by_name
                and wg == arena.true()
                and not wr.target.steps
                and wr.target.base_entity not in shared_storage_eids
            ):
                t_name = (
                    name_overrides[wr.target.base_entity]
                    if name_overrides is not None and wr.target.base_entity in name_overrides
                    else program.single_name_for(wr.target.base_entity).emitted_name
                )
                target_decl = static_scalar_by_name.get(t_name)
                if target_decl is not None:
                    target_decl.init_expr = rhs_val
                    target_decl.init = ""
                    continue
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


_CPP_GLOBAL_CONFLICT_NAMES: frozenset[str] = frozenset({
    "abs", "access", "alarm", "atof", "atoi", "atol", "bsearch", "calloc",
    "chdir", "clock", "close", "cos", "div", "erf", "erfc", "exec", "exit",
    "exp", "fclose", "feof", "ferror", "fflush", "fopen", "fork", "fprintf",
    "fread", "free", "fseek", "ftell", "fwrite", "gamma", "getcwd", "getenv",
    "index", "j0", "j1", "jn", "kill", "ldiv", "lgamma", "link", "log",
    "longjmp", "malloc", "open", "pause", "perror", "pow", "printf", "qsort",
    "raise", "rand", "read", "realloc", "remove", "rename", "rewind", "rindex",
    "scanf", "setjmp", "signal", "sin", "sleep", "sprintf", "sqrt", "srand",
    "sscanf", "stat", "strtod", "strtol", "system", "tan", "time", "tmpfile",
    "tmpnam", "unlink", "wait", "write", "y0", "y1", "yn",
})


def _source_node_tag(sn: object) -> str:
    """Return the syntax tag from a SourceNode's structural_path."""
    nid = getattr(sn, "node_id", None)
    sp = getattr(nid, "structural_path", None)
    return str(sp[1]) if isinstance(sp, tuple) and len(sp) > 1 else ""


def _iter_unit_body_children(
    program: BoundProgram,
    unit_syn: object,
) -> list[object]:
    """Return syntax nodes from a unit's ``unit_body`` field, unwrapping ``SourceUnitBodySyntax``."""
    from src.hir.source_model import SourceChild, SourceNode, SourceUnitBodySyntax

    if not isinstance(unit_syn, SourceNode):
        return []
    out: list[object] = []
    for body in source_field(unit_syn, "unit_body"):
        if isinstance(body, SourceUnitBodySyntax):
            for item in body.source_order:
                ch = item.child
                if isinstance(ch, SourceChild):
                    out.append(program.node(ch.node_id).syntax.source)
                else:
                    out.append(ch)
        else:
            out.append(body)
    return out


def _collect_unit_only_modules(
    program: BoundProgram,
    unit_node_id: NodeID,
) -> set[str]:
    """Return lowercase module names imported with ``ONLY:`` in this unit or host module."""
    from src.hir.source_model import SourceNode

    only_mods: set[str] = set()
    unit_syn = program.node(unit_node_id).syntax.source
    unit_syns: list[object] = [unit_syn]
    u_sp = unit_node_id.structural_path
    if len(u_sp) > 3:
        u_file = unit_node_id.origin.file_id
        mod_path = u_sp[:3]
        for rn in program.root_nodes():
            if rn.node_id.origin.file_id == u_file and rn.node_id.structural_path[:3] == mod_path:
                unit_syns.append(rn.syntax.source)
                break
    for usyn in unit_syns:
        for child in _iter_unit_body_children(program, usyn):
            if isinstance(child, SourceNode) and _source_node_tag(child) == "UseStmt":
                if source_scalar_bool(child, "only_flag", False):
                    mname = source_scalar_str(child, "module_name", "").strip().lower()
                    if mname:
                        only_mods.add(mname)
    return only_mods


_LAST_PREPROC_MODS_CID: object = None
_LAST_PREPROC_MODS_VAL: set[str] | None = None


def _modules_with_preproc_decls(program: BoundProgram) -> set[str]:
    """Return lowercase module names whose top-level body contains preprocessor directives."""
    global _LAST_PREPROC_MODS_CID, _LAST_PREPROC_MODS_VAL
    if _LAST_PREPROC_MODS_CID == program.compilation_id and _LAST_PREPROC_MODS_VAL is not None:
        return _LAST_PREPROC_MODS_VAL
    from src.hir.source_model import SourceNode

    preproc_mods: set[str] = set()
    for rn in program.root_nodes():
        syn = rn.syntax.source
        if not isinstance(syn, SourceNode) or _source_node_tag(syn) != "Module":
            continue
        mname = source_scalar_str(syn, "name", "").strip().lower()
        if not mname:
            continue
        for child in _iter_unit_body_children(program, syn):
            if not isinstance(child, SourceNode) or _source_node_tag(child) == "PreprocDirective":
                preproc_mods.add(mname)
                break
    _LAST_PREPROC_MODS_CID = program.compilation_id
    _LAST_PREPROC_MODS_VAL = preproc_mods
    return preproc_mods


def emit_use_module_var_aliases(
    program: BoundProgram,
    unit_node_id: NodeID,
    scope_id: object,
    state: BoundLoweringState,
    *,
    excluded_names: frozenset[str] = frozenset(),
) -> list[CppStatement]:
    """Emit block-scoped ``using`` or alias bindings at procedure head for USE-imported variables."""
    from src.abi.mangle import safe_ident
    from src.hir.semantic_values import ScopeKind

    u_sp = unit_node_id.structural_path
    u_owner_path = u_sp[2:]
    u_file = unit_node_id.origin.file_id
    cray_eids, common_eids, equiv_eids = program.storage_kind_entity_sets()

    _refs_by_eid, refs_by_file, _shared_eids, entities_by_scope = _program_ref_index(program)
    local_declared: set[str] = set(excluded_names)
    local_declared.add(state.unit_name.lower())
    for l_eid in entities_by_scope.get(scope_id, ()):
        for np_l in program.names_for(l_eid):
            local_declared.add(np_l.emitted_name.lower())

    only_modules = _collect_unit_only_modules(program, unit_node_id)
    preproc_modules = _modules_with_preproc_decls(program)
    ext_file_ids = frozenset(program.external_file_ids)

    # Collect per-module imports preserving encounter order.
    # Each entry: (raw_alias, safe_alias, orig_ident, raw_mod_name, raw_emitted_name, is_fallback)
    mod_imports: dict[str, list[tuple[str, str, str, str, str, bool]]] = {}
    mod_scopes: dict[str, object] = {}
    mod_is_ext: dict[str, bool] = {}
    seen_aliases: set[str] = set(state.local_vars.keys())
    for rid, ref in refs_by_file.get(u_file, ()):
        nid = rid.node_id
        if nid.origin.file_id != u_file:
            continue
        r_sp = nid.structural_path
        if len(r_sp) < 2 + len(u_owner_path) or r_sp[2:2 + len(u_owner_path)] != u_owner_path:
            continue
        if "contains" in r_sp[2 + len(u_owner_path):]:
            continue
        if len(ref.targets.cases) != 1:
            continue
        eid = next(iter(ref.targets.cases)).value
        if eid.scope.kind is not ScopeKind.MODULE or eid.scope == scope_id:
            continue
        if eid in cray_eids or not program.has_entity(eid):
            continue
        b_ent = program.entity(eid)
        if not b_ent.declarations:
            continue
        if any(
            rc.value.parameter or rc.value.external or rc.value.entity_kind is not EntityKind.DATA
            for decl in b_ent.declarations
            for rc in decl.role.cases
        ):
            continue
        names = program.names_for(eid)
        if len(names) != 1 or not names[0].module_name:
            continue
        np = names[0]
        syn = program.node(nid).syntax.source
        raw_alias = (source_scalar_str(syn, "name") or source_scalar_str(syn, "base_name")).strip().lower()
        if not raw_alias or raw_alias in seen_aliases or raw_alias in local_declared:
            continue
        seen_aliases.add(raw_alias)
        safe_alias = safe_ident(raw_alias)
        if safe_alias != raw_alias and safe_alias in local_declared:
            continue
        state.local_vars[raw_alias] = safe_alias

        mod_lower = np.module_name.strip().lower()
        orig_ident = safe_ident(np.emitted_name.lower())
        is_ext_ent = eid.scope.file_id in ext_file_ids
        is_fallback = (
            (eid in equiv_eids)
            or (is_ext_ent and eid in common_eids)
            or (mod_lower in preproc_modules)
        )
        mod_imports.setdefault(mod_lower, []).append(
            (raw_alias, safe_alias, orig_ident, np.module_name, np.emitted_name, is_fallback)
        )
        mod_scopes[mod_lower] = eid.scope
        if is_ext_ent:
            mod_is_ext[mod_lower] = True

    if not mod_imports:
        return []

    # Compute exported names per module to detect cross-namespace or C/POSIX collisions.
    mod_all_names: dict[str, set[str]] = {}
    for mod_lower, m_scope in mod_scopes.items():
        exported: set[str] = set()
        for m_eid in entities_by_scope.get(m_scope, ()):
            if m_eid in cray_eids or not program.has_entity(m_eid):
                continue
            m_ent = program.entity(m_eid)
            if not m_ent.declarations:
                continue
            if any(
                rc.value.parameter or rc.value.external or rc.value.entity_kind is not EntityKind.DATA
                for decl in m_ent.declarations
                for rc in decl.role.cases
            ):
                continue
            for m_np in program.names_for(m_eid):
                exported.add(safe_ident(m_np.emitted_name.lower()))
        mod_all_names[mod_lower] = exported

    stmts: list[CppStatement] = []
    fallback_decls: list[CppStatement] = []
    for mod_lower, entries in mod_imports.items():
        safe_mod = safe_ident(mod_lower)
        ns = module_namespace_name(safe_mod)
        other_names: set[str] = set()
        for other_mod, o_names in mod_all_names.items():
            if other_mod != mod_lower:
                other_names.update(o_names)
        own_names = mod_all_names.get(mod_lower, set())
        can_use_namespace = (
            mod_lower not in only_modules
            and mod_lower not in preproc_modules
            and not mod_is_ext.get(mod_lower, False)
            and bool(own_names)
            and not (own_names & _CPP_GLOBAL_CONFLICT_NAMES)
            and not (own_names & other_names)
        )

        direct_names: list[str] = []
        for _raw_alias, safe_alias, orig_ident, raw_mod, raw_emitted, is_fallback in entries:
            if is_fallback:
                fallback_decls.append(
                    CppVarDecl(
                        name=safe_alias,
                        type=CppFundamentalType("auto", 0),
                        init_expr=CppVariableRef(name=raw_emitted, module_name=raw_mod),
                    )
                )
            elif safe_alias != orig_ident:
                fallback_decls.append(
                    CppVarDecl(
                        name=safe_alias,
                        type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0)),
                        init_expr=CppVariableRef(name=f"{ns}::{orig_ident}"),
                    )
                )
            elif not can_use_namespace:
                direct_names.append(orig_ident)

        if can_use_namespace:
            stmts.append(CppUsingStmt(namespace=ns))
        elif direct_names:
            stmts.append(CppUsingStmt(namespace=ns, names=tuple(direct_names)))

    stmts.extend(fallback_decls)
    return stmts


def _storage_member_layout(
    program: BoundProgram,
    mem: StorageMember,
    int_width: int,
    real_width: int,
    guard: GuardID,
    arena: GuardArena,
) -> tuple[int, int, bool] | None:
    """Return (byte_size, natural_align, is_array) for a single-arm storage member, or None."""
    from src.hir.semantic_plans import NoShape, ShapeSpec
    from src.hir.semantic_values import DefaultCharacterLength, ExplicitCharacterLength, IntegerLiteral
    from src.lowering.bound_array import explicit_kind_width

    b_ent = program.entity(mem.entity)
    b_role = (
        guarded_case_value_or_none(b_ent.declarations[0].role, guard, arena)
        if b_ent.declarations
        else None
    )
    if b_role is not None and (b_role.pointer or b_role.allocatable):
        return None
    texpr = guarded_case_value_or_none(mem.type, guard, arena)
    if not isinstance(texpr, IntrinsicTypeExpr):
        return None
    if texpr.category in (IntrinsicCategory.INTEGER, IntrinsicCategory.LOGICAL):
        elem_sz = explicit_kind_width(texpr) or int_width
        elem_align = elem_sz
    elif texpr.category is IntrinsicCategory.REAL:
        elem_sz = explicit_kind_width(texpr) or real_width
        elem_align = elem_sz
    elif texpr.category is IntrinsicCategory.COMPLEX:
        comp_sz = explicit_kind_width(texpr) or real_width
        elem_sz = comp_sz * 2
        elem_align = comp_sz
    elif texpr.category is IntrinsicCategory.CHARACTER:
        clen = texpr.character_length
        if isinstance(clen, DefaultCharacterLength):
            elem_sz = 1
        elif isinstance(clen, ExplicitCharacterLength) and isinstance(clen.expression, IntegerLiteral):
            elem_sz = clen.expression.value
        else:
            return None
        elem_align = 1
    else:
        return None
    shape_v = guarded_case_value_or_none(mem.shape, guard, arena)
    if shape_v is None or isinstance(shape_v, NoShape):
        return (elem_sz, elem_align, False)
    if not isinstance(shape_v, ShapeSpec):
        return None
    total_elems = 1
    for dim in shape_v.dimensions:
        lo_v = guarded_case_value_or_none(dim.lower_value, guard, arena)
        hi_v = guarded_case_value_or_none(dim.upper_value, guard, arena)
        if hi_v is None:
            return None
        lo = int(lo_v) if lo_v is not None else 1
        hi = int(hi_v)
        total_elems *= max(0, hi - lo + 1)
    return (elem_sz * total_elems, elem_align, True)


def is_uncond_module_common_scalar(
    program: BoundProgram,
    storage_id: StorageID,
    entity_id: EntityID,
    guard: GuardID,
    arena: GuardArena | None = None,
) -> bool:
    """Return True if *entity_id* is an unconditional scalar member of a module COMMON block."""
    from src.hir.semantic_plans import ShapeSpec
    from src.hir.semantic_values import ScopeKind, StorageKind

    if storage_id.kind is not StorageKind.COMMON or storage_id.owner.kind is not ScopeKind.MODULE:
        return False
    splan = program.storage_plan_or_none(storage_id)
    if splan is None:
        return False
    mem = next((m for m in splan.members if m.entity == entity_id), None)
    if mem is None:
        return False
    if arena is None:
        arena = program.guard_arena()
    if (
        len(mem.byte_offset.cases) != 1
        or arena.satisfiable(mem.byte_offset.missing) is not Proof.NO
        or arena.satisfiable(arena.and_(splan.guard, arena.not_(mem.guard))) is not Proof.NO
    ):
        return False
    shape_v = guarded_case_value_or_none(mem.shape, guard, arena)
    if isinstance(shape_v, ShapeSpec):
        return False
    b_ent = program.entity(entity_id)
    b_role = (
        guarded_case_value_or_none(b_ent.declarations[0].role, guard, arena)
        if b_ent.declarations
        else None
    )
    return not (b_role is not None and b_role.pointer)


_MOD_COMMON_VIEW_CACHE: dict[object, frozenset[EntityID]] = {}


def module_common_view_only_eids(program: BoundProgram) -> frozenset[EntityID]:
    """Return EntityIDs of module COMMON scalars emitted only as ``f2c_mod::<mod>::<var>`` views."""
    key = program.compilation_id
    cached = _MOD_COMMON_VIEW_CACHE.get(key)
    if cached is not None:
        return cached
    from src.hir.semantic_values import ScopeKind, StorageKind

    ext_file_ids = frozenset(program.external_file_ids)
    preproc_mods = _modules_with_preproc_decls(program)
    module_root_names: dict[object, tuple[str, str]] = {}
    for rn in program.root_nodes():
        syn = rn.syntax.source
        tag = _source_node_tag(syn)
        if tag in ("Module", "Submodule"):
            module_root_names[rn.node_id] = (tag, source_scalar_str(syn, "name", "").strip().lower())

    blocked_eids: set[EntityID] = set()
    for sp_rec in program.storage:
        if sp_rec.storage_id.kind in (StorageKind.EQUIVALENCE, StorageKind.CRAY_POINTEE):
            for m in sp_rec.members:
                blocked_eids.add(m.entity)

    arena = program.guard_arena()
    view_eids: set[EntityID] = set()
    for sp_rec in program.storage:
        if (
            sp_rec.storage_id.kind is not StorageKind.COMMON
            or sp_rec.owner.kind is not ScopeKind.MODULE
            or sp_rec.owner.file_id in ext_file_ids
        ):
            continue
        mod_info = module_root_names.get(sp_rec.owner.owner_node)
        if mod_info is None or mod_info[0] != "Module" or mod_info[1] in preproc_mods:
            continue
        for m in sp_rec.members:
            if m.entity in blocked_eids:
                continue
            if is_uncond_module_common_scalar(program, sp_rec.storage_id, m.entity, sp_rec.guard, arena):
                view_eids.add(m.entity)

    res = frozenset(view_eids)
    if len(_MOD_COMMON_VIEW_CACHE) > 64:
        _MOD_COMMON_VIEW_CACHE.clear()
    _MOD_COMMON_VIEW_CACHE[key] = res
    return res


def module_var_ref_expr(program: BoundProgram, eid: EntityID, np: object) -> CppVariableRef:
    """Return a ``CppVariableRef`` targeting ``f2c_mod::<mod>::<var>`` for view-only COMMON scalars."""
    from src.abi.mangle import safe_ident
    from src.hir.semantic_plans import NamePlan

    assert isinstance(np, NamePlan)
    if np.module_name and eid in module_common_view_only_eids(program):
        ns = module_namespace_name(safe_ident(np.module_name.lower()))
        return CppVariableRef(name=f"{ns}::{safe_ident(np.emitted_name.lower())}")
    return CppVariableRef(name=np.emitted_name, module_name=np.module_name)


def _lower_alias_scalar_ref(
    name: str,
    cpp_t: CppType,
    t_str: str,
    base: str | CppExpression,
    byte_off: int = 0,
) -> CppVarDecl:
    from src.abi.names import alias_fn_name

    base_expr: CppExpression = CppVariableRef(name=base) if isinstance(base, str) else base
    args: list[CppExpression] = [base_expr]
    if byte_off != 0:
        args.append(CppLiteral(value=str(byte_off), lit_type="INTEGER"))
    return CppVarDecl(
        name=name,
        type=CppReferenceType(pointee_type=cpp_t),
        init_expr=CppTemplateInstantiation(
            template_name=alias_fn_name(),
            template_args=[t_str],
            ctor_args=args,
        ),
    )


def _lower_alias_arr_view(
    program: BoundProgram,
    name: str,
    texpr: TypeExpr,
    shape: ShapeSpec,
    base: str | CppExpression,
    byte_off: int,
    int_width: int,
    real_width: int,
) -> CppVarDecl:
    from src.abi.names import alias_arr_fn_name
    from src.cpp_ir.emitter import emit_type
    from src.lowering.bound_array import type_expr_to_cpp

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
    base_expr: CppExpression = CppVariableRef(name=base) if isinstance(base, str) else base
    args: list[CppExpression] = [base_expr]
    if byte_off != 0:
        args.append(CppLiteral(value=str(byte_off), lit_type="INTEGER"))
    args.append(CppInitializerList(elements=[CppLiteral(value=str(e), lit_type="INTEGER") for e in extents]))
    if any(lb != 1 for lb in lbs):
        args.append(CppInitializerList(elements=[CppLiteral(value=str(lb), lit_type="INTEGER") for lb in lbs]))
    return CppVarDecl(
        name=name,
        type=CppNamedType(name="auto"),
        init_expr=CppTemplateInstantiation(
            template_name=alias_arr_fn_name(),
            template_args=[elem_cpp, str(rank)],
            ctor_args=args,
        ),
    )


def _lower_uncond_scalar_ref(
    name: str,
    cpp_t: CppType,
    t_str: str,
    addr_expr: CppExpression,
) -> CppVarDecl:
    return CppVarDecl(
        name=name,
        type=CppReferenceType(pointee_type=cpp_t),
        init_expr=CppUnaryOp(
            op="*",
            operand=CppReinterpretCast(target_type=f"{t_str}*", inner=addr_expr),
        ),
    )


def _lower_uncond_arr_view(
    program: BoundProgram,
    mem: object,
    name: str,
    texpr: TypeExpr,
    shape: ShapeSpec,
    addr_expr: CppExpression,
    int_width: int,
    real_width: int,
) -> CppVarDecl:
    from src.cpp_ir.emitter import emit_type
    from src.lowering.bound_array import type_expr_to_cpp
    from src.type_mapping import ARR_TEMPLATE, arr_type_name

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
            CppReinterpretCast(target_type=f"{elem_cpp}*", inner=addr_expr),
            dims_arg,
            lbs_arg,
        ],
    )
    return CppVarDecl(
        name=name,
        type=CppNamedType(name=arr_type_name(elem_cpp, rank)),
        init_expr=init_expr,
    )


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
    from src.cpp_ir.cpp_types import KIND_COMMON_REF
    from src.cpp_ir.emitter import emit_type
    from src.cpp_ir.expressions import CppF2CCommonBind
    from src.hir.semantic_plans import NoShape, ShapeSpec, StaticByteExtent, StorageLifetime
    from src.hir.semantic_values import StorageKind
    from src.lowering.bound_array import type_expr_to_cpp
    from src.type_mapping import common_ref_type_name

    stmts: list[CppStatement] = []
    eq_idx = 0
    unit_pfx = state.unit_name.lower() if state is not None and state.unit_name else ""
    used_equiv_names: set[str] = set()
    for splan in program.storage_for_scope(scope_id):
        skind = splan.storage_id.kind
        if only_common and skind is not StorageKind.COMMON:
            continue
        if skind is StorageKind.COMMON:
            sym = common_abi_symbol(splan.common_block_name)
            all_uncond = iife_capture != "" and all(
                mem.entity not in emitted
                and len(mem.byte_offset.cases) == 1
                and arena.satisfiable(mem.byte_offset.missing) is Proof.NO
                and arena.satisfiable(arena.and_(splan.guard, arena.not_(mem.guard))) is Proof.NO
                for mem in splan.members
            )
            primaries: list[tuple[StorageMember, int, int, bool]] = []
            aliases: list[tuple[StorageMember, int, str, int, bool]] = []
            if all_uncond and splan.members:
                running_off = 0
                ok_f2c_common = True
                for mem in splan.members:
                    off = int(guarded_case_value(mem.byte_offset, splan.guard, arena))
                    layout = _storage_member_layout(program, mem, int_width, real_width, splan.guard, arena)
                    if layout is not None:
                        msize, malign, is_arr = layout
                        aligned_off = (running_off + malign - 1) // malign * malign
                    else:
                        msize, malign, is_arr, aligned_off = 0, 1, False, -1
                    if layout is not None and msize > 0 and off == aligned_off:
                        primaries.append((mem, off, msize, is_arr))
                        running_off = off + msize
                    else:
                        host = next(
                            (
                                (program.single_name_for(pm.entity).emitted_name, p_off, p_arr)
                                for pm, p_off, p_sz, p_arr in primaries
                                if p_off <= off < p_off + p_sz
                            ),
                            None,
                        )
                        if host is None:
                            ok_f2c_common = False
                            break
                        aliases.append((mem, off, host[0], host[1], host[2]))
                if ok_f2c_common and primaries:
                    prim_names: list[str] = []
                    for pm_obj, _poff, _psz, _parr in primaries:
                        emitted.add(pm_obj.entity)
                        pname = program.single_name_for(pm_obj.entity).emitted_name
                        prim_names.append(pname)
                        texpr = guarded_case_value(pm_obj.type, splan.guard, arena)
                        shape_v = guarded_case_value_or_none(pm_obj.shape, splan.guard, arena)
                        shape = shape_v if shape_v is not None else NoShape()
                        cpp_t = type_expr_to_cpp(texpr, int_width, real_width, program=program)
                        t_str = emit_type(cpp_t)
                        if isinstance(shape, ShapeSpec):
                            extents_c: list[str] = []
                            lbs_c: list[str] = []
                            for dim in shape.dimensions:
                                lo_v = guarded_case_value_or_none(dim.lower_value)
                                hi_v = guarded_case_value_or_none(dim.upper_value)
                                lo = int(lo_v) if lo_v is not None else 1
                                hi = int(hi_v) if hi_v is not None else 1
                                extents_c.append(str(max(0, hi - lo + 1)))
                                lbs_c.append(str(lo))
                            arr_t_c = CppArrayType(
                                element_type=cpp_t,
                                extents=extents_c,
                                lower_bounds=lbs_c,
                                view_base=sym,
                            )
                            stmts.append(CppVarDecl(name=pname, type=arr_t_c))
                        else:
                            creftype = CppTemplateType(
                                kind=KIND_COMMON_REF,
                                name=common_ref_type_name(t_str),
                                element_type=cpp_t,
                            )
                            stmts.append(CppVarDecl(name=pname, type=creftype))
                    block_sz_v = guarded_case_value_or_none(splan.byte_size)
                    block_sz = int(block_sz_v.byte_count) if isinstance(block_sz_v, StaticByteExtent) else running_off
                    stmts.append(
                        CppExprStmt(
                            expr_obj=CppF2CCommonBind(
                                block_name=sym,
                                safe_block=sym[:-1] if sym.endswith("_") else sym,
                                block_size=block_sz,
                                members=prim_names,
                            )
                        )
                    )
                    for al_obj, a_off, h_name, h_off, _h_is_arr in aliases:
                        emitted.add(al_obj.entity)
                        aname = program.single_name_for(al_obj.entity).emitted_name
                        texpr = guarded_case_value(al_obj.type, splan.guard, arena)
                        shape_v = guarded_case_value_or_none(al_obj.shape, splan.guard, arena)
                        shape = shape_v if shape_v is not None else NoShape()
                        cpp_t = type_expr_to_cpp(texpr, int_width, real_width, program=program)
                        t_str = emit_type(cpp_t)
                        delta = a_off - h_off
                        if isinstance(shape, ShapeSpec):
                            stmts.append(
                                _lower_alias_arr_view(
                                    program, aname, texpr, shape, h_name, delta, int_width, real_width
                                )
                            )
                        else:
                            stmts.append(_lower_alias_scalar_ref(aname, cpp_t, t_str, h_name, delta))
                    continue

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
                    if iife_capture == "":
                        from src.lowering.bound_array import type_expr_to_cpp

                        shape_v_cb = guarded_case_value_or_none(mem.shape, splan.guard, arena)
                        b_ent_cb = program.entity(mem.entity)
                        b_role_cb = (
                            guarded_case_value_or_none(b_ent_cb.declarations[0].role, splan.guard, arena)
                            if b_ent_cb.declarations
                            else None
                        )
                        if (
                            not isinstance(shape_v_cb, ShapeSpec)
                            and not (b_role_cb is not None and b_role_cb.pointer)
                        ):
                            m_name_cb = program.single_name_for(mem.entity).emitted_name
                            off_cb_v = guarded_case_value_or_none(mem.byte_offset, splan.guard, arena)
                            off_cb = int(off_cb_v) if off_cb_v is not None else 0
                            texpr_cb = guarded_case_value(mem.type, splan.guard, arena)
                            cpp_t_cb = type_expr_to_cpp(texpr_cb, int_width, real_width, program=program)
                            t_str_cb = emit_type(cpp_t_cb)
                            addr_cb: CppExpression = (
                                CppBinaryOp(
                                    left=CppLiteral(value=f"::{sym}", lit_type="OTHER"),
                                    op=" + ",
                                    right=CppLiteral(value=str(off_cb), lit_type="INTEGER"),
                                )
                                if off_cb
                                else CppLiteral(value=f"::{sym}", lit_type="OTHER")
                            )
                            decl_cb = _lower_uncond_scalar_ref(m_name_cb, cpp_t_cb, t_str_cb, addr_cb)
                            stmts.append(replace(decl_cb, common_block_sym=sym, common_byte_offset=off_cb))
                            continue
                    stmts.append(
                        lower_storage_member_binding(
                            program, mem, f"::{sym}", int_width, real_width, iife_capture=iife_capture
                        )
                    )
        elif skind is StorageKind.EQUIVALENCE:
            buf_name = (hoisted_equiv_buffers or {}).get(splan.storage_id)
            is_hoisted_eq = buf_name is not None
            if buf_name is None:
                first_name = (
                    program.single_name_for(splan.members[0].entity).emitted_name
                    if splan.members
                    else str(eq_idx)
                )
                base_eq = f"{equiv_prefix}{unit_pfx}_{first_name}" if unit_pfx else f"{equiv_prefix}{first_name}"
                buf_name = base_eq if base_eq not in used_equiv_names else f"{base_eq}_{eq_idx}"
                used_equiv_names.add(buf_name)
                eq_idx += 1
                byte_size_v = guarded_case_value_or_none(splan.byte_size)
                sz = int(byte_size_v.byte_count) if isinstance(byte_size_v, StaticByteExtent) else 1
                align_v = guarded_case_value_or_none(splan.alignment)
                align = int(align_v) if align_v is not None else 1
                eff_align = max(align, 16) if sz >= 4 else align
                stmts.append(
                    CppVarDecl(
                        name=buf_name,
                        type=CppArrayType(
                            element_type=CppFundamentalType("char", 1),
                            extents=[str(sz)],
                            is_c_array=True,
                        ),
                        is_static=(splan.lifetime is StorageLifetime.SAVED),
                        alignas=str(eff_align) if eff_align > 1 else "",
                        init_expr=CppInitializerList(elements=[]),
                    )
                )
            eq_dt_inits: list[CppStatement] = []
            offset0_primary: str | None = None
            for mem in splan.members:
                if mem.entity in emitted:
                    continue
                emitted.add(mem.entity)
                mem_ent = program.entity(mem.entity)
                mem_decls = mem_ent.declarations
                mem_shape = (
                    guarded_case_value_or_none(mem_decls[0].shape, mem.guard, arena)
                    if mem_decls and mem_decls[0].shape.cases
                    else NoShape()
                )
                mem_t = guarded_case_value_or_none(mem.type, mem.guard, arena) if mem.type.cases else None
                mem_role = (
                    guarded_case_value_or_none(mem_decls[0].role, mem.guard, arena)
                    if mem_decls and mem_decls[0].role.cases
                    else None
                )
                is_dt_scalar = (
                    isinstance(mem_shape, NoShape)
                    and isinstance(mem_t, DerivedTypeExpr)
                    and not mem_t.polymorphic
                    and program.has_type_layout(mem_t.type_id)
                )
                if (
                    iife_capture != ""
                    and len(mem.byte_offset.cases) == 1
                    and mem_t is not None
                    and not is_dt_scalar
                    and not (mem_role is not None and mem_role.pointer)
                ):
                    mname = program.single_name_for(mem.entity).emitted_name
                    moff = int(guarded_case_value(mem.byte_offset, splan.guard, arena))
                    cpp_t_eq = type_expr_to_cpp(mem_t, int_width, real_width, program=program)
                    t_str_eq = emit_type(cpp_t_eq)
                    buf_base_expr: CppExpression = (
                        CppMethodCall(target=CppVariableRef(name=buf_name), method="data", args=[])
                        if is_hoisted_eq
                        else CppVariableRef(name=buf_name)
                    )
                    if isinstance(mem_shape, ShapeSpec):
                        arr_addr: CppExpression = (
                            CppBinaryOp(
                                left=CppReinterpretCast(target_type="char*", inner=buf_base_expr),
                                op=" + ",
                                right=CppLiteral(value=str(moff), lit_type="INTEGER"),
                            )
                            if moff
                            else CppReinterpretCast(target_type="char*", inner=buf_base_expr)
                        )
                        stmts.append(
                            _lower_uncond_arr_view(
                                program, mem, mname, mem_t, mem_shape, arr_addr, int_width, real_width
                            )
                        )
                    else:
                        if moff == 0 and offset0_primary is None:
                            eq_base_expr: CppExpression = buf_base_expr
                            eq_off = 0
                            offset0_primary = mname
                        elif moff == 0 and offset0_primary is not None:
                            eq_base_expr = CppVariableRef(name=offset0_primary)
                            eq_off = 0
                        else:
                            eq_base_expr = buf_base_expr
                            eq_off = moff
                        stmts.append(
                            _lower_alias_scalar_ref(mname, cpp_t_eq, t_str_eq, eq_base_expr, eq_off)
                        )
                else:
                    stmts.append(
                        lower_storage_member_binding(
                            program,
                            mem,
                            f"{buf_name}.data()" if is_hoisted_eq else buf_name,
                            int_width,
                            real_width,
                            iife_capture=iife_capture,
                        )
                    )
                if is_dt_scalar and isinstance(mem_t, DerivedTypeExpr):
                    mem_name = program.single_name_for(mem.entity).emitted_name
                    ly_eq = program.type_layout(mem_t.type_id)
                    for mc_eq in ly_eq.members:
                        mc_v = guarded_case_value_or_none(mc_eq, mem.guard, arena)
                        if mc_v is None:
                            continue
                        c_eid = mc_v.entity
                        c_decls = program.entity(c_eid).declarations
                        if not c_decls or not c_decls[0].initializer.cases:
                            continue
                        c_role = (
                            guarded_case_value_or_none(c_decls[0].role, mem.guard, arena)
                            if c_decls[0].role.cases
                            else None
                        )
                        if c_role and (c_role.pointer or c_role.allocatable):
                            continue
                        c_init = guarded_case_value_or_none(c_decls[0].initializer, mem.guard, arena)
                        if not (isinstance(c_init, Initializer) and c_init.source_nodes):
                            continue
                        c_name = program.single_name_for(c_eid).emitted_name
                        c_rhs = lower_bound_expr(program, c_init.source_nodes[0], int_width, real_width)
                        eq_dt_inits.append(
                            CppExprStmt(
                                expr_obj=CppBinaryOp(
                                    left=CppMemberAccess(
                                        target=CppMemberAccess(
                                            target=CppVariableRef(name=mem_name),
                                            member="_ptr",
                                        ),
                                        member=c_name,
                                        via_pointer=True,
                                    ),
                                    op=" = ",
                                    right=c_rhs,
                                )
                            )
                        )
            if eq_dt_inits:
                if splan.lifetime is StorageLifetime.SAVED:
                    eq_dt_flag = f"_f2c_eq_dt_init_{buf_name}"
                    eq_dt_iife = CppIifeExpr(
                        stmts=[*eq_dt_inits, CppReturn(value_expr=CppLiteral(value="true"))],
                        return_type=CppFundamentalType("bool", 1),
                    )
                    stmts.append(
                        CppVarDecl(
                            name=eq_dt_flag,
                            type=CppFundamentalType("bool", 1),
                            is_static=True,
                            is_const=True,
                            init_expr=eq_dt_iife,
                        )
                    )
                    stmts.append(
                        CppExprStmt(expr_obj=CppStaticCast(target_type="void", inner=CppVariableRef(name=eq_dt_flag)))
                    )
                else:
                    stmts.extend(eq_dt_inits)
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
