"""Post-seal statement and declaration lowering from BoundProgram to CppIR."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from alforce.abi.names import (
    absent_char_out_fn_name,
    default_int_type_name,
    default_logical_type_name,
    make_char_out_slot_fn_name,
)
from alforce.ast_nodes import NodeType
from alforce.cpp_ir.cpp_types import (
    CppFundamentalType,
)
from alforce.cpp_ir.expressions import (
    CppBinaryOp,
    CppConditional,
    CppExpression,
    CppF2CArg,
    CppFortranArrayRef,
    CppFunctionCall,
    CppIndirectCall,
    CppInitializerList,
    CppLiteral,
    CppMemberAccess,
    CppMethodCall,
    CppReinterpretCast,
    CppSliceRef,
    CppStaticCast,
    CppSubstringRef,
    CppSubstringWrite,
    CppUnaryOp,
    CppVariableRef,
)
from alforce.cpp_ir.nodes import (
    CppBreak,
    CppCase,
    CppCompound,
    CppContinue,
    CppExprStmt,
    CppFor,
    CppIf,
    CppGoto,
    CppLabel,
    CppPreprocDirective,
    CppReturn,
    CppStatement,
    CppSwitch,
    CppVarDecl,
)
from alforce.hir.bound_program import BoundProgram
from alforce.hir.semantic_values import InvalidSubdomainRecord
from alforce.pipeline_utils import PipelineError
from alforce.lowering.bound_guards import (
    expr_rank_in_domain,
    expr_type_in_domain,
    guarded_case_value,
    guarded_case_value_or_none,
)
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import (
    is_assignment_shaped_data_stmt,
    source_field,
    source_scalar_bool,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
)
from alforce.hir.semantic_plans import (
    IntrinsicCallPlan,
)
from alforce.hir.semantic_values import (
    DerivedTypeExpr,
    EntityID,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    PlanID,
    PlanFamily,
    ReferenceID,
    ScopeID,
    UnlimitedPolymorphicTypeExpr,
)
from alforce.hir.source_model import (
    ArmID,
    SourceChild,
    SourceScalarValue,
    SourceChoice,
    SourceFieldValueChoice,
    SourceNode,
    SourceNodeKind,
    SourceSequenceValue,
    SourceSyntaxClass,
    SourceUnitBodyPhase,
    SourceUnitBodySyntax,
)
from alforce.intrinsics import runtime_name
from alforce.lowering.bound_array import (
    type_expr_to_cpp,
)
from alforce.lowering.bound_expr import (
    lower_bound_expr,
    lower_bound_field_expr,
    lower_proc_target_expr,
    operand_field_arms,
)
from alforce.lowering.bound_context import OptionalBindings


from alforce.lowering._stmt_alloc_ptr import (
    _has_any_comp_defined_assign,
    _lower_allocate,
    _lower_componentwise_defined_assign,
    _lower_deallocate,
    _lower_nullify,
    _lower_pointer_assignment,
)
from alforce.lowering._stmt_constructs import (
    _expr_descriptor_info,
    _lower_associate_construct,
    _lower_do_loop,
    _lower_forall_construct,
    _lower_if_block,
    _lower_select_case,
    _lower_where_construct,
    _try_lower_elem_substr_write,
)
from alforce.lowering._stmt_decls import (
    _const_value_to_cpp,
    _file_input_missing_info,
    _is_entity_saved_at_guard,
    _lower_declaration,
    _program_ref_index,
    lower_bound_implicit_decls,
)
from alforce.lowering._stmt_storage import (
    _collect_invalid_subdomains_in_syntax,
    _modules_with_preproc_decls,
    abi_target_for_program,
    common_abi_symbol,
    emit_use_module_var_aliases,
    is_uncond_module_common_scalar,
    lower_scope_data_initializations,
    lower_scope_storage_bindings,
    lower_storage_member_binding,
    module_common_view_only_eids,
    module_var_ref_expr,
)

from alforce.lowering._stmt_io import (
    _assign_label_code_map,
    _fortran_fmt_to_cpp,
    _lower_io_statement,
)
from alforce.lowering._stmt_select_type import (
    _lower_select_rank_stmt,
    _lower_select_type_stmt,
)
__all__ = [
    "BoundLoweringState",
    "_const_value_to_cpp",
    "_file_input_missing_info",
    "_is_entity_saved_at_guard",
    "_modules_with_preproc_decls",
    "_program_ref_index",
    "abi_target_for_program",
    "collect_numeric_alloc_array_names",
    "collect_unit_assign_labels",
    "collect_unit_exit_labels",
    "collect_unit_format_labels",
    "collect_unit_labels",
    "common_abi_symbol",
    "emit_use_module_var_aliases",
    "fuse_alloc_zero_stmts",
    "is_uncond_module_common_scalar",
    "lower_bound_body_item",
    "lower_bound_implicit_decls",
    "lower_bound_stmt",
    "lower_proc_target_expr",
    "lower_scope_data_initializations",
    "lower_scope_storage_bindings",
    "lower_storage_member_binding",
    "module_common_view_only_eids",
    "module_var_ref_expr",
]


@dataclass(slots=True)
class _DoExitFrame:
    label: str
    switch_depth: int = 0
    used: bool = False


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
    is_program_scope: bool = False
    data_init_counter: int = 0
    where_tmp_counter: int = 0
    forall_tmp_counter: int = 0
    assign_labels: dict[str, tuple[int, ...]] = field(default_factory=dict)
    format_labels: Mapping[int, str] = field(default_factory=dict)
    assoc_entities: frozenset[str] = frozenset()
    assoc_conform_entities: frozenset[str] = frozenset()
    finit_local_zero: bool = False
    exit_cleanup_label: str = ""
    exit_cleanup_used: list[bool] = field(default_factory=lambda: [False])
    exit_cleanup_alt_ret_var: str = "_f2c_alt_ret"
    res_tmp_counter: list[int] = field(default_factory=lambda: [0])
    omp_tmp_counter: int = 0
    scope_id: ScopeID | None = None
    do_exit_stack: list[_DoExitFrame] = field(default_factory=list)
    do_exit_counter: int = 0
    reserved_exit_labels: set[str] = field(default_factory=set)


_LABEL_WALK_SKIP_KINDS = frozenset({
    SourceNodeKind.DECLARATION,
    SourceNodeKind.EXPRESSION,
    SourceNodeKind.DESIGNATOR,
    SourceNodeKind.TYPE_SPECIFICATION,
    SourceNodeKind.INTERFACE_BLOCK,
    SourceNodeKind.USE_STATEMENT,
    SourceNodeKind.DIRECTIVE,
})
_LABEL_WALK_STOP_CLASSES = frozenset({
    SourceSyntaxClass.SUBROUTINE,
    SourceSyntaxClass.FUNCTION,
    SourceSyntaxClass.MODULE,
    SourceSyntaxClass.SUBMODULE,
    SourceSyntaxClass.BLOCKDATA,
})


def collect_unit_labels(
    program: BoundProgram,
    unit: SourceNode,
) -> tuple[dict[str, tuple[int, ...]], dict[int, str], set[str]]:
    """Collect ASSIGN, FORMAT, and construct-exit labels in one pass, skipping decl/expr subtrees."""
    ub = source_single_field(unit, "unit_body")
    if not isinstance(ub, SourceUnitBodySyntax):
        return ({}, {}, set())
    labels_by_var: dict[str, list[int]] = {}
    formats_by_label: dict[int, str] = {}
    reserved: set[str] = set()
    visited: set[NodeID] = set()
    skip_kinds = _LABEL_WALK_SKIP_KINDS
    stop_classes = _LABEL_WALK_STOP_CLASSES

    def _walk_val(val: object) -> None:
        vt = type(val)
        if vt is SourceChild:
            _walk_node(val.node_id)  # type: ignore[attr-defined]
        elif vt is SourceSequenceValue:
            for el in val.items:  # type: ignore[attr-defined]
                _walk_val(el)
        elif vt is SourceChoice:
            for alt in val.alternatives:  # type: ignore[attr-defined]
                for sub in alt.items:
                    _walk_val(sub)
        elif vt is SourceFieldValueChoice:
            for fv_arm in val.alternatives:  # type: ignore[attr-defined]
                _walk_val(fv_arm.value)

    def _walk_node(nid: NodeID) -> None:
        if nid in visited:
            return
        visited.add(nid)
        sn = program.node(nid).syntax.source
        if sn.kind in skip_kinds or sn.syntax_class in stop_classes:
            return
        sp = sn.node_id.structural_path
        stag = str(sp[1]) if len(sp) > 1 else ""
        if stag == "Assignment":
            if source_scalar_bool(sn, "is_assign_stmt", False):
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
        if stag == "Format":
            lbl = source_scalar_int(sn, "label", 0)
            fmt_s = source_scalar_str(sn, "format_string")
            if lbl > 0 and fmt_s:
                formats_by_label[lbl] = _fortran_fmt_to_cpp(fmt_s, from_format_stmt=True)
            return
        cname = source_scalar_str(sn, "construct_name").strip()
        if not cname and stag == "Block":
            cname = source_scalar_str(sn, "name").strip()
        if cname:
            reserved.add(f"f2c_exit_{cname}".lower())
            reserved.add(f"f2c_continue_{cname}".lower())
        for fld in sn.fields:
            for it in fld.items:
                if isinstance(it, SourceChild):
                    _walk_node(it.node_id)
                elif isinstance(it, (SourceSequenceValue, SourceChoice, SourceFieldValueChoice)):
                    _walk_val(it)

    for bi in ub.source_order:
        if bi.phase is SourceUnitBodyPhase.CONTAINED_UNIT:
            continue
        _walk_val(bi.child)

    return ({k: tuple(v) for k, v in labels_by_var.items()}, formats_by_label, reserved)


def collect_unit_assign_labels(
    program: BoundProgram,
    unit: SourceNode,
) -> dict[str, tuple[int, ...]]:
    """Collect ``ASSIGN label TO var`` label targets per variable within *unit*."""
    return collect_unit_labels(program, unit)[0]


def collect_unit_format_labels(
    program: BoundProgram,
    unit: SourceNode,
) -> dict[int, str]:
    """Collect ``FORMAT`` label -> C++ format string mappings within *unit*."""
    return collect_unit_labels(program, unit)[1]


def collect_unit_exit_labels(
    program: BoundProgram,
    unit: SourceNode,
) -> set[str]:
    """Collect pre-existing ``f2c_exit_<name>`` construct labels within *unit*."""
    return collect_unit_labels(program, unit)[2]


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
            from alforce.lowering.bound_guards import guarded_statements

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
        if not all(isinstance(alt.arm_id, ArmID) for alt in item.alternatives):
            arm_cases: list[tuple[GuardID, list[CppStatement]]] = []
            for macro_alt in item.alternatives:
                macro_stmts: list[CppStatement] = []
                for sub in macro_alt.items:
                    lower_bound_body_item(
                        program,
                        arena,
                        sub,
                        int_width,
                        real_width,
                        emitted_entities,
                        macro_stmts,
                        state=active_state,
                        enclosing_guard=macro_alt.guard,
                    )
                arm_cases.append((macro_alt.guard, macro_stmts))
            if not any(macro_stmts for _g, macro_stmts in arm_cases):
                return
            from alforce.lowering.bound_guards import guarded_statements

            body_stmts.extend(
                guarded_statements(program, arena, active_enclosing, arm_cases)
            )
            return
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


def _optional_presence_cond(
    program: BoundProgram,
    arena: GuardArena,
    nid: NodeID,
    active_state: BoundLoweringState,
) -> CppExpression | None:
    """Return a C++ presence condition if *nid* refers to an OPTIONAL dummy."""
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
    flag_name = active_state.optional_bindings.optional_value_flags.get(eid)
    if flag_name is not None:
        return CppVariableRef(name=flag_name)
    ptr_name = active_state.optional_bindings.optional_ptr_names.get(eid)
    if ptr_name is not None:
        return CppBinaryOp(
            left=CppVariableRef(name=ptr_name),
            op=" != ",
            right=CppLiteral(value="nullptr"),
        )
    return None


def _lower_random_seed_call(
    program: BoundProgram,
    arena: GuardArena,
    actual_pairs: list[tuple[str | None, NodeID]],
    int_width: int,
    real_width: int,
    active_state: BoundLoweringState,
) -> list[CppStatement]:
    """Lower ``CALL RANDOM_SEED([SIZE, PUT, GET])`` via ``KEYWORD_DUMMY_ORDER``."""
    from alforce.intrinsics import KEYWORD_DUMMY_ORDER, runtime_name
    from alforce.lowering.bound_expr import _bind_call_args, lower_bound_expr

    callee = runtime_name("RANDOM_SEED", int_width, real_width)
    if not actual_pairs:
        return [CppExprStmt(expr_obj=CppFunctionCall(name=callee, args=[], is_intrinsic=True))]

    bound_rs = _bind_call_args(actual_pairs, KEYWORD_DUMMY_ORDER["RANDOM_SEED"][0])

    def _slot_arg(slot_key: str, *, is_out: bool, scalar_addr: bool) -> CppExpression:
        nid = bound_rs.get(slot_key)
        if nid is None:
            return CppLiteral(value="nullptr")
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
        cond = _optional_presence_cond(program, arena, nid, active_state)
        if cond is not None:
            return CppConditional(
                condition=cond,
                when_true=CppUnaryOp(op="&", operand=expr),
                when_false=CppLiteral(value="nullptr"),
            )
        return CppUnaryOp(op="&", operand=expr) if scalar_addr else expr

    args = [
        _slot_arg("size", is_out=True, scalar_addr=True),
        _slot_arg("put", is_out=False, scalar_addr=False),
        _slot_arg("get", is_out=True, scalar_addr=False),
    ]
    return [CppExprStmt(expr_obj=CppFunctionCall(name=callee, args=args, is_intrinsic=True))]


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
        from alforce.lowering.bound_call import lower_bound_call_stmt
        call_plan = program.call_plan_for_node(node_id)
        if call_plan is None:
            from alforce.intrinsics import BUILTIN_ARG_STRATEGY, BUILTIN_RUNTIME_NAME, FORTRAN_INTRINSIC_TO_C
            from alforce.lowering.bound_expr import _extract_call_actuals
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
                        r_eid = guarded_case_value(program.reference(recv_ref).targets, recv_bnode.source_guard, program.guard_arena())
                        r_decls = program.entity(r_eid).declarations
                        if r_decls and r_decls[0].role.cases:
                            r_role = guarded_case_value(r_decls[0].role, recv_bnode.source_guard, program.guard_arena())
                            via_ptr = bool(r_role.allocatable or r_role.pointer)
                cv_src = program.node(called_via_fld.node_id).syntax.source
                cv_tag = str(cv_src.node_id.structural_path[1]) if len(cv_src.node_id.structural_path) > 1 else ""
                if (
                    cv_tag in ("MemberAccess", "MemberArrayRef")
                    and source_scalar_str(cv_src, "member").strip().lower() == member_name
                ):
                    fn_acc: CppExpression = recv_expr
                else:
                    fn_acc = CppMemberAccess(target=recv_expr, member=member_name, via_pointer=via_ptr)
                sig_args = ", ".join(["void*"] * len(call_args_via))
                stmts = [
                    CppExprStmt(
                        expr_obj=CppIndirectCall(
                            callee=CppReinterpretCast(
                                target_type=f"void(*)({sig_args})",
                                inner=fn_acc,
                            ),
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
                from alforce.lowering.bound_expr import _bind_call_args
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
                        return CppStaticCast(
                            target_type=f"{eff_null_type}*",
                            inner=CppLiteral(value="nullptr"),
                        )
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
                        when_false=CppStaticCast(
                            target_type=f"decltype({addr.render()})",
                            inner=CppLiteral(value="nullptr"),
                        ),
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
                        values_arg = CppStaticCast(
                            target_type=f"{default_int_type_name(int_width)}*",
                            inner=CppLiteral(value="nullptr"),
                        )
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
                elif fn_name == "EXECUTE_COMMAND_LINE":
                    bound_ecl = _bind_call_args(
                        actual_pairs, ("command", "wait", "exitstat", "cmdstat", "cmdmsg")
                    )
                    cmd_nid = bound_ecl["command"]
                    cmd_expr = lower_bound_expr(
                        program,
                        cmd_nid,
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
                                    cmd_expr,
                                    _scalar_ptr_arg(
                                        bound_ecl.get("wait"),
                                        is_out=False,
                                        null_cpp_type=f"const {default_logical_type_name(4)}",
                                    ),
                                    _scalar_ptr_arg(bound_ecl.get("exitstat")),
                                    _scalar_ptr_arg(bound_ecl.get("cmdstat")),
                                    _char_slot_arg(bound_ecl.get("cmdmsg")),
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
                elif fn_name == "RANDOM_SEED":
                    stmts = _lower_random_seed_call(
                        program,
                        arena,
                        actual_pairs,
                        int_width,
                        real_width,
                        active_state,
                    )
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
                    if strat in (None, "passthrough"):
                        pass
                    elif strat == "passthrough_zero":
                        if not call_args:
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
                    elif strat == "poly_move_alloc":
                        if len(actual_nodes) == 2:
                            from alforce.abi.names import class_move_alloc_fn_name, poly_move_alloc_fn_name
                            from alforce.type_mapping import poly_tag_for_cpp_type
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
                    else:
                        raise PipelineError(f"unknown BUILTIN_ARG_STRATEGY {strat!r} for {fn_name}")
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
            from alforce.lowering.bound_call import lower_bound_call_stmt
            stmts = lower_bound_call_stmt(
                program, arena, node_id, assign_plan, int_width, real_width, active_state
            )
        else:
            def _lower_single_assignment(
                tgt: SourceChild,
                val: SourceChild,
                active_g: GuardID | None = None,
            ) -> list[CppStatement]:
                tgt_syn_raw = program.node(tgt.node_id).syntax.source
                tgt_sp_raw = tgt_syn_raw.node_id.structural_path
                tgt_tag_raw = str(tgt_sp_raw[1]) if len(tgt_sp_raw) > 1 else ""
                expr_arena = arena if active_g is not None else None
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
                            arena=expr_arena,
                            active_guard=active_g,
                        )
                    return [
                        CppExprStmt(
                            expr_obj=CppBinaryOp(
                                left=lhs_assign,
                                op=" = ",
                                right=rhs_assign,
                            )
                        )
                    ]
                pair_stmts: list[CppStatement] = []
                if tgt_tag_raw == "SubstringRef":
                    pair_stmts = _try_lower_elem_substr_write(
                        program,
                        tgt_syn_raw,
                        val.node_id,
                        active_state.local_vars or None,
                        active_state.local_vars or None,
                        int_width,
                        real_width,
                        active_state=active_state,
                    ) or []
                if not pair_stmts and tgt_tag_raw == "Identifier" and tag != "DataStmt":
                    from alforce.lowering._call_user_func import try_lower_direct_array_func_assign

                    eff_assign_g = active_g if active_g is not None else bnode.source_guard
                    pair_stmts = try_lower_direct_array_func_assign(
                        program,
                        arena,
                        eff_assign_g,
                        tgt.node_id,
                        val.node_id,
                        int_width=int_width,
                        real_width=real_width,
                        local_vars=active_state.local_vars or None,
                        optional=active_state.optional_bindings,
                        assoc_entities=frozenset(active_state.assoc_entities),
                        non_ptr_shadows=active_state.non_ptr_shadows,
                        lower_lhs=lambda: lower_bound_expr(
                            program,
                            tgt.node_id,
                            int_width,
                            real_width,
                            local_vars=active_state.local_vars or None,
                            is_lhs=True,
                            optional_bindings=active_state.optional_bindings,
                            non_ptr_shadows=active_state.non_ptr_shadows,
                            arena=expr_arena,
                            active_guard=active_g,
                        ),
                    ) or []
                if not pair_stmts and tgt_tag_raw in ("ArrayRef", "Identifier") and tag != "DataStmt":
                    from alforce.lowering._stmt_array_loop import try_lower_1d_slice_assign

                    eff_assign_g = active_g if active_g is not None else bnode.source_guard
                    pair_stmts = try_lower_1d_slice_assign(
                        program,
                        arena,
                        eff_assign_g,
                        tgt.node_id,
                        val.node_id,
                        int_width=int_width,
                        real_width=real_width,
                        local_vars=active_state.local_vars or None,
                        assoc_entities=frozenset(active_state.assoc_entities),
                        lower_expr=lambda nid_e, is_l: lower_bound_expr(
                            program,
                            nid_e,
                            int_width,
                            real_width,
                            local_vars=active_state.local_vars or None,
                            is_lhs=is_l,
                            optional_bindings=active_state.optional_bindings,
                            non_ptr_shadows=active_state.non_ptr_shadows,
                            arena=expr_arena,
                            active_guard=active_g,
                        ),
                    ) or []
                if not pair_stmts:
                    lhs = lower_bound_expr(
                        program,
                        tgt.node_id,
                        int_width,
                        real_width,
                        local_vars=active_state.local_vars or None,
                        is_lhs=True,
                        optional_bindings=active_state.optional_bindings,
                        non_ptr_shadows=active_state.non_ptr_shadows,
                        arena=expr_arena,
                        active_guard=active_g,
                    )
                    rhs = lower_bound_expr(
                        program,
                        val.node_id,
                        int_width,
                        real_width,
                        local_vars=active_state.local_vars or None,
                        optional_bindings=active_state.optional_bindings,
                        non_ptr_shadows=active_state.non_ptr_shadows,
                        arena=expr_arena,
                        active_guard=active_g,
                    )
                    if isinstance(lhs, CppSubstringRef):
                        lo_w = lhs.lo if lhs.lo is not None else CppLiteral(value="1", lit_type="INTEGER")
                        if lhs.base_expr is not None:
                            hi_w = (
                                lhs.hi
                                if lhs.hi is not None
                                else CppStaticCast(
                                    target_type="int",
                                    inner=CppMethodCall(target=lhs.base_expr, method="len"),
                                )
                            )
                            pair_stmts = [
                                CppExprStmt(
                                    expr_obj=CppMethodCall(
                                        target=lhs.base_expr,
                                        method="write_substr",
                                        args=[lo_w, hi_w, rhs],
                                    )
                                )
                            ]
                        else:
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
                                else CppStaticCast(
                                    target_type="int",
                                    inner=CppMethodCall(target=len_target, method="len"),
                                )
                            )
                            pair_stmts = [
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
                            else CppStaticCast(
                                target_type="int",
                                inner=CppMethodCall(target=lhs.target, method="len"),
                            )
                        )
                        pair_stmts = [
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
                            else CppStaticCast(
                                target_type="int",
                                inner=CppMethodCall(target=sub_target, method="len"),
                            )
                        )
                        pair_stmts = [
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
                                from alforce.cpp_ir.emitter import emit_type
                                from alforce.lowering.bound_expr import lower_hollerith_expr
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
                        from alforce.lowering.bound_final import (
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
                            pair_stmts = _lower_componentwise_defined_assign(
                                program, lt_a.type_id, lhs, rhs, int_width, real_width, active_state.where_tmp_counter,
                                rank=lr_a,
                                lhs_is_allocatable=l_alloc_da,
                                lhs_is_pointer=l_ptr_da,
                                rhs_is_scalar_ptr=(r_alloc_da or r_ptr_da),
                            )
                            if lhs_fin_pre:
                                pair_stmts = [*lhs_fin_pre, *pair_stmts]
                            if poly_rhs_clone_tmp is not None:
                                pair_stmts.append(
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
                                    pair_stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                                elif isinstance(rt_a, DerivedTypeExpr) and rt_a.polymorphic:
                                    pair_stmts = [
                                        CppExprStmt(
                                            expr_obj=CppMethodCall(
                                                target=lhs,
                                                method="assign_tagged",
                                                args=[
                                                    CppMethodCall(target=rhs, method="ptr", args=[]),
                                                    CppMethodCall(target=rhs, method="resolved_tag", args=[]),
                                                    CppLiteral(value="0"),
                                                ],
                                            )
                                        )
                                    ]
                                else:
                                    from alforce.type_mapping import poly_tag_for_cpp_type
                                    rhs_cpp_a = type_expr_to_cpp(rt_a, int_width, real_width, program=program) if rt_a is not None else None
                                    rhs_tag_a = poly_tag_for_cpp_type(rhs_cpp_a) if rhs_cpp_a is not None else None
                                    if rhs_tag_a is not None:
                                        pair_stmts = [
                                            CppExprStmt(
                                                expr_obj=CppMethodCall(
                                                    target=lhs,
                                                    method="assign_value",
                                                    args=[rhs, CppLiteral(value=rhs_tag_a[0])],
                                                )
                                            )
                                        ]
                                    else:
                                        pair_stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                            elif (
                                isinstance(lt_a, UnlimitedPolymorphicTypeExpr)
                                or (isinstance(lt_a, DerivedTypeExpr) and lt_a.polymorphic)
                            ) and lr_a > 0:
                                from alforce.type_mapping import poly_tag_for_cpp_type

                                rhs_cpp_a = type_expr_to_cpp(rt_a, int_width, real_width, program=program) if rt_a is not None else None
                                rhs_tag_a = poly_tag_for_cpp_type(rhs_cpp_a) if rhs_cpp_a is not None else None
                                rhs_is_poly = isinstance(rt_a, UnlimitedPolymorphicTypeExpr) or (
                                    isinstance(rt_a, DerivedTypeExpr) and rt_a.polymorphic
                                )
                                if rr_a == 0:
                                    if isinstance(lt_a, DerivedTypeExpr) and lt_a.polymorphic:
                                        if isinstance(rt_a, DerivedTypeExpr) and rt_a.polymorphic:
                                            pair_stmts = [
                                                CppExprStmt(
                                                    expr_obj=CppMethodCall(target=lhs, method="assign_scalar_class", args=[rhs])
                                                )
                                            ]
                                        elif rhs_tag_a is not None:
                                            pair_stmts = [
                                                CppExprStmt(
                                                    expr_obj=CppMethodCall(
                                                        target=lhs,
                                                        method="assign_scalar",
                                                        args=[rhs, CppLiteral(value=rhs_tag_a[0])],
                                                    )
                                                )
                                            ]
                                        else:
                                            pair_stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                                    else:
                                        pair_stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                                elif rhs_is_poly:
                                    if (
                                        isinstance(lt_a, DerivedTypeExpr)
                                        and isinstance(rt_a, DerivedTypeExpr)
                                        and lt_a.type_id != rt_a.type_id
                                    ):
                                        pair_stmts = [
                                            CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="assign_poly", args=[rhs]))
                                        ]
                                    else:
                                        pair_stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                                elif rhs_tag_a is not None:
                                    pair_stmts = [
                                        CppExprStmt(
                                            expr_obj=CppMethodCall(
                                                target=lhs,
                                                method="assign_from",
                                                args=[rhs, CppLiteral(value=rhs_tag_a[0])],
                                            )
                                        )
                                    ]
                                else:
                                    pair_stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                            else:
                                r_alloc_da, r_ptr_da = _expr_descriptor_flags(val.node_id)
                                val_tag_pa = str(program.node(val.node_id).syntax.source.node_id.structural_path[1]) if len(program.node(val.node_id).syntax.source.node_id.structural_path) > 1 else ""
                                if is_assoc_conform and lr_a > 0:
                                    pair_stmts = [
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
                                    pair_stmts = [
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
                                    from alforce.abi.names import default_int_type_name as _ditn_csa
                                    from alforce.intrinsics import runtime_name as _rn_csa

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
                                    pair_stmts = [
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
                                    pair_stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                            if lhs_fin_pre:
                                pair_stmts = [*lhs_fin_pre, *pair_stmts]
                            if poly_rhs_clone_tmp is not None:
                                pair_stmts.append(
                                    CppExprStmt(
                                        expr_obj=CppMethodCall(
                                            target=CppVariableRef(name=poly_rhs_clone_tmp),
                                            method="deallocate",
                                            args=[],
                                        )
                                    )
                                )
                return pair_stmts

            if tag == "DataStmt":
                data_tgts = source_field(syntax, "targets")
                tgt_f = data_tgts[0]
                val_f = data_tgts[2]
            else:
                tgt_f = source_single_field(syntax, "target")
                val_f = source_single_field(syntax, "value")
            if isinstance(tgt_f, SourceChild) and isinstance(val_f, SourceChild):
                stmts = _lower_single_assignment(tgt_f, val_f)
            else:
                tgt_arms = operand_field_arms(program, arena, tgt_f, bnode.source_guard)
                val_arms = operand_field_arms(program, arena, val_f, bnode.source_guard)
                if not tgt_arms or not val_arms:
                    raise ValueError(f"assignment under {bnode.source_guard} has no live operand arm")
                if len(tgt_arms) == 1 and len(val_arms) == 1:
                    eff_ag = arena.and_(tgt_arms[0][0], val_arms[0][0])
                    stmts = _lower_single_assignment(
                        SourceChild(tgt_arms[0][1]),
                        SourceChild(val_arms[0][1]),
                        eff_ag,
                    )
                else:
                    arm_cases: list[tuple[GuardID, list[CppStatement]]] = []
                    for tg, tn in tgt_arms:
                        for vg, vn in val_arms:
                            cg = arena.and_(tg, vg)
                            if arena.satisfiable(cg) is Proof.NO:
                                continue
                            arm_cases.append((cg, _lower_single_assignment(SourceChild(tn), SourceChild(vn), cg)))
                    if not arm_cases:
                        raise ValueError(f"assignment under {bnode.source_guard} has no satisfiable operand pair")
                    if all(cs == arm_cases[0][1] for _cg, cs in arm_cases[1:]):
                        stmts = arm_cases[0][1]
                    else:
                        from alforce.lowering.bound_guards import guarded_statements

                        stmts = guarded_statements(program, arena, bnode.source_guard, arm_cases)


    elif tag == "IoStatement":
        stmts = _lower_io_statement(
            program, arena, bnode, syntax, int_width, real_width, active_state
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
        # ``error stop`` prints "ERROR STOP ..." and ABORTS (SIGABRT); plain
        # ``stop`` exits with the code (0 for a bare/message stop).  The two
        # are distinct intrinsics in the runtime, so the lowering must pick
        # by the statement's own kind — the parser's frame flag now travels
        # on the AST node.
        is_error_stop = source_scalar_bool(syntax, "is_error_stop", False)
        stmts = [CppExprStmt(expr_obj=CppFunctionCall(
            name=runtime_name("ERROR_STOP" if is_error_stop else "STOP"),
            args=args))]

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
        stmts = _lower_select_rank_stmt(
            program, arena, syntax, int_width, real_width, emitted_entities, active_state
        )

    elif tag == "SelectType":
        stmts = _lower_select_type_stmt(
            program, arena, syntax, int_width, real_width, emitted_entities, active_state
        )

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
        from alforce.lowering.bound_omp import (
            lower_omp_directive,
            resolve_omp_array_reductions,
            resolve_omp_private_arrays,
            resolve_omp_scope_names,
        )
        payload_omp = source_scalar_str(syntax, "payload")
        arr_reds = resolve_omp_array_reductions(
            program, arena, node_id, active_state, payload_omp,
        )
        priv_arrs = resolve_omp_private_arrays(
            program, arena, node_id, active_state, payload_omp,
            int_width, real_width,
        )
        name_map = resolve_omp_scope_names(
            program, arena, node_id, active_state,
        )
        stmts = lower_omp_directive(payload_omp, arr_reds, priv_arrs, name_map=name_map)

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
        idx_expr = lower_bound_field_expr(
            program, arena, expr_fld, bnode.source_guard, int_width, real_width,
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
        cond_expr = lower_bound_field_expr(
            program, arena, expr_fld, bnode.source_guard, int_width, real_width,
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
        loop_name = source_scalar_str(syntax, "loop_name").strip().lower()
        if nt in (NodeType.CONTINUE.value, NodeType.PAUSE.value):
            stmts = []
        elif nt == NodeType.CYCLE.value:
            stmts = (
                [CppGoto(name=f"f2c_continue_{loop_name}")]
                if loop_name
                else [CppContinue()]
            )
        elif nt == NodeType.EXIT.value:
            if loop_name:
                stmts = [CppGoto(name=f"f2c_exit_{loop_name}")]
            elif active_state.do_exit_stack and active_state.do_exit_stack[-1].switch_depth > 0:
                active_state.do_exit_stack[-1].used = True
                stmts = [CppGoto(name=active_state.do_exit_stack[-1].label)]
            else:
                stmts = [CppBreak()]
        else:
            raise ValueError(f"unsupported ASTNode statement type in bound lowering: {nt!r}")

    elif tag == "Return":
        alt_index = source_scalar_int(syntax, "alternate_index", 0)
        alt_var = source_scalar_str(syntax, "alternate_var").strip()
        alt_ret_expr: CppExpression | None = None
        if alt_index:
            if active_state.has_alternate_returns:
                alt_ret_expr = CppStaticCast(
                    target_type=default_int_type_name(4),
                    inner=CppLiteral(value=str(alt_index)),
                )
        elif alt_var:
            refs = bnode.records if isinstance(bnode.records, tuple) else ()
            ref = next((program.reference(r) for r in refs if isinstance(r, ReferenceID)
                        and r.field_path == ("alternate_var",)), None)
            if ref is None or not ref.targets.cases:
                raise ValueError("alternate RETURN variable has no bound reference")
            alt_eid = guarded_case_value(ref.targets, bnode.source_guard, program.guard_arena())
            name = program.single_name_for(alt_eid).emitted_name
            if active_state.has_alternate_returns:
                alt_ret_expr = CppStaticCast(
                    target_type=default_int_type_name(4),
                    inner=CppVariableRef(name=name),
                )
        elif active_state.has_alternate_returns:
            alt_ret_expr = CppLiteral(value="0", lit_type="INTEGER")

        if active_state.exit_cleanup_label:
            # Jump to the procedure-level exit epilogue so cleanup always runs in
            # the procedure scope, never against a shadowing construct entity
            # (e.g. SELECT TYPE / ASSOCIATE / SELECT RANK / BLOCK).
            active_state.exit_cleanup_used[0] = True
            exit_goto: CppStatement = CppGoto(name=active_state.exit_cleanup_label)
            if alt_ret_expr is not None:
                stmts = [
                    CppExprStmt(
                        expr_obj=CppBinaryOp(
                            left=CppVariableRef(name=active_state.exit_cleanup_alt_ret_var),
                            op=" = ",
                            right=alt_ret_expr,
                        )
                    ),
                    exit_goto,
                ]
            else:
                stmts = [exit_goto]
        elif alt_ret_expr is not None:
            stmts = [CppReturn(value_expr=alt_ret_expr)]
        elif active_state.return_var_name:
            ret_name = active_state.return_var_name
            stmts = [CppReturn(value=ret_name, value_expr=CppVariableRef(name=ret_name))]
        else:
            stmts = [CppReturn(value="")]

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
        blk_scope_here = next(
            (
                rec for rec in (bnode.records if isinstance(bnode.records, tuple) else ())
                if isinstance(rec, ScopeID)
            ),
            active_state.scope_id,
        )
        blk_state = (
            replace(active_state, scope_id=blk_scope_here)
            if blk_scope_here is not None
            else active_state
        )
        for b_item in source_field(syntax, "unit_body"):
            lower_bound_body_item(
                program,
                arena,
                b_item,
                int_width,
                real_width,
                blk_emitted,
                blk_stmts,
                state=blk_state,
            )
        if blk_name:
            blk_stmts.append(CppLabel(name=f"f2c_exit_{blk_name}"))
        if blk_emitted:
            from alforce.lowering.bound_final import emit_scope_exit_cleanup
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
            from alforce.cpp_ir.nodes import CppPreprocDirective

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
                from alforce.cpp_ir.nodes import CppPreprocDirective

                err_msg = inv_recs[0].reason.replace('"', '\\"')
                err_stmt: CppStatement = CppPreprocDirective(text=f'#error "{err_msg}"')
                return [CppLabel(label=stmt_label), err_stmt] if stmt_label > 0 else [err_stmt]

    use_res_temp_scope = tag not in ("PointerAssignment", "Deallocate") and not (
        tag == "DoLoop" and source_scalar_bool(syntax, "is_do_while", False)
    )
    from alforce.lowering.bound_final import stmt_result_temp_scope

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
        if stmts and (
            isinstance(stmts[-1], CppReturn)
            or (
                active_state.exit_cleanup_label
                and isinstance(stmts[-1], CppGoto)
                and stmts[-1].name == active_state.exit_cleanup_label
            )
        ):
            stmts = [*res_scope.pre_stmts, *stmts[:-1], *res_scope.post_stmts, stmts[-1]]
        else:
            stmts = [*res_scope.pre_stmts, *stmts, *res_scope.post_stmts]

    if stmt_label > 0:
        stmts = [CppLabel(label=stmt_label), *stmts]
    if inv_recs and stmts and known_inv:
        inv_g = arena.or_(*known_inv)
        valid_g = arena.and_(bnode.source_guard, not_known_inv)
        if arena.satisfiable(inv_g) is not Proof.NO:
            from alforce.cpp_ir.nodes import CppPreprocDirective
            from alforce.lowering.bound_guards import guarded_statements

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


def collect_numeric_alloc_array_names(
    program: BoundProgram,
    entity_ids: list[EntityID] | set[EntityID],
) -> frozenset[str]:
    """Return emitted C++ names of ALLOCATABLE numeric intrinsic arrays among *entity_ids*."""
    from alforce.hir.semantic_plans import ShapeSpec
    from alforce.hir.semantic_values import IntrinsicCategory, IntrinsicTypeExpr

    names: set[str] = set()
    for eid in entity_ids:
        if not program.has_entity(eid):
            continue
        decls = program.entity(eid).declarations
        if not decls:
            continue
        decl = decls[0]
        if not decl.role.cases or not decl.type.cases or not decl.shape.cases:
            continue
        ok = all(
            rc.value.allocatable and not rc.value.pointer and not rc.value.dummy
            for rc in decl.role.cases
        )
        if not ok:
            continue
        ok = all(
            isinstance(tc.value, IntrinsicTypeExpr)
            and tc.value.category
            in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL, IntrinsicCategory.COMPLEX)
            for tc in decl.type.cases
        )
        if not ok:
            continue
        ok = all(
            isinstance(sc.value, ShapeSpec) and len(sc.value.dimensions) > 0
            for sc in decl.shape.cases
        )
        if not ok:
            continue
        try:
            nm = program.single_name_for(eid).emitted_name
        except (KeyError, ValueError):
            continue
        if nm:
            names.add(nm)
    return frozenset(names)


_ZERO_CAST_FNS: frozenset[str] = frozenset({
    "f2c_i1", "f2c_i2", "f2c_i4", "f2c_i8",
    "f2c_r4", "f2c_r8", "f2c_r16", "f2c_c8", "f2c_c16",
})


def _is_all_bits_zero_expr(expr: CppExpression | None) -> bool:
    """Return True iff *expr* is a positive/unsigned all-bits-zero numeric constant."""
    from alforce.cpp_ir.expressions import CppParenExpr

    if expr is None:
        return False
    if isinstance(expr, CppParenExpr):
        return _is_all_bits_zero_expr(expr.inner)
    if isinstance(expr, CppStaticCast):
        return _is_all_bits_zero_expr(expr.inner)
    if isinstance(expr, CppLiteral):
        raw = expr.value.strip()
        if not raw or raw.startswith("-") or raw.startswith('"') or raw.startswith("'"):
            return False
        cleaned = raw.rstrip("fFlLuU")
        try:
            return float(cleaned) == 0.0
        except ValueError:
            return False
    if isinstance(expr, CppFunctionCall) and expr.name in _ZERO_CAST_FNS and expr.args:
        return all(_is_all_bits_zero_expr(a) for a in expr.args)
    return False


def _expr_mentions_var(expr: object, name: str) -> bool:
    if isinstance(expr, CppVariableRef):
        return expr.name == name
    if isinstance(expr, (list, tuple)):
        return any(_expr_mentions_var(x, name) for x in expr)
    if isinstance(expr, CppExpression):
        for val in expr.__dict__.values():
            if _expr_mentions_var(val, name):
                return True
    return False


def _match_resize_call(
    stmt: CppStatement,
    numeric_alloc_names: frozenset[str],
) -> tuple[str, CppMethodCall] | None:
    if not isinstance(stmt, CppExprStmt) or not isinstance(stmt.expr_obj, CppMethodCall):
        return None
    mc = stmt.expr_obj
    if mc.method != "resize" or not mc.args:
        return None
    if isinstance(mc.target, CppVariableRef) and mc.target.name in numeric_alloc_names:
        return mc.target.name, mc
    return None


def _match_set_lbound_call(
    stmt: CppStatement,
    numeric_alloc_names: frozenset[str],
) -> str | None:
    if not isinstance(stmt, CppExprStmt) or not isinstance(stmt.expr_obj, CppMethodCall):
        return None
    mc = stmt.expr_obj
    if mc.method != "set_lbound":
        return None
    if isinstance(mc.target, CppVariableRef) and mc.target.name in numeric_alloc_names:
        return mc.target.name
    return None


def _match_zero_assign(
    stmt: CppStatement,
    numeric_alloc_names: frozenset[str],
) -> str | None:
    if not isinstance(stmt, CppExprStmt) or not isinstance(stmt.expr_obj, CppBinaryOp):
        return None
    bop = stmt.expr_obj
    if bop.op.strip() != "=" or not _is_all_bits_zero_expr(bop.right):
        return None
    if isinstance(bop.left, CppVariableRef) and bop.left.name in numeric_alloc_names:
        return bop.left.name
    return None


def fuse_alloc_zero_stmts(
    stmts: list[CppStatement],
    numeric_alloc_names: frozenset[str],
) -> list[CppStatement]:
    """Fuse ``x.resize(dims...)`` + subsequent ``x = 0`` into ``x.resize_zero(dims...)``.

    Mirrors gfortran's ``malloc + memset(0) -> calloc`` fusion so large zeroed
    allocatable arrays stay demand-paged by the OS without faulting untouched
    pages.  Only fuses across benign intervening ``y.resize(...)`` /
    ``y.set_lbound(...)`` / ``y = 0`` statements that do not mention ``x``.
    """
    if not stmts or not numeric_alloc_names:
        return stmts

    from alforce.cpp_ir.nodes import (
        CppCompound,
        CppFor,
        CppIf,
        CppPreprocessorChoice,
        CppSwitch,
        CppWhile,
    )

    rebuilt: list[CppStatement] = []
    for st in stmts:
        if isinstance(st, CppCompound):
            rebuilt.append(CppCompound(stmts=fuse_alloc_zero_stmts(st.stmts, numeric_alloc_names)))
        elif isinstance(st, CppIf):
            st.then_body = fuse_alloc_zero_stmts(st.then_body, numeric_alloc_names)
            st.else_body = fuse_alloc_zero_stmts(st.else_body, numeric_alloc_names)
            rebuilt.append(st)
        elif isinstance(st, CppFor):
            st.body = fuse_alloc_zero_stmts(st.body, numeric_alloc_names)
            rebuilt.append(st)
        elif isinstance(st, CppWhile):
            st.body = fuse_alloc_zero_stmts(st.body, numeric_alloc_names)
            rebuilt.append(st)
        elif isinstance(st, CppSwitch):
            for c in st.cases:
                c.body = fuse_alloc_zero_stmts(c.body, numeric_alloc_names)
            rebuilt.append(st)
        elif isinstance(st, CppPreprocessorChoice):
            for arm in st.arms:
                arm.body = fuse_alloc_zero_stmts(arm.body, numeric_alloc_names)
            rebuilt.append(st)
        else:
            rebuilt.append(st)

    drop_indices: set[int] = set()
    n = len(rebuilt)
    for i in range(n):
        if i in drop_indices:
            continue
        m = _match_resize_call(rebuilt[i], numeric_alloc_names)
        if m is None:
            continue
        var_name, mc = m
        for j in range(i + 1, n):
            if j in drop_indices:
                continue
            cand = rebuilt[j]
            zname = _match_zero_assign(cand, numeric_alloc_names)
            if zname == var_name:
                rebuilt[i] = CppExprStmt(
                    expr_obj=CppMethodCall(target=mc.target, method="resize_zero", args=mc.args)
                )
                drop_indices.add(j)
                break
            if zname is not None:
                continue
            lb_name = _match_set_lbound_call(cand, numeric_alloc_names)
            if lb_name is not None:
                if (
                    lb_name != var_name
                    and isinstance(cand, CppExprStmt)
                    and _expr_mentions_var(cand.expr_obj, var_name)
                ):
                    break
                continue
            r_other = _match_resize_call(cand, numeric_alloc_names)
            if r_other is not None:
                if r_other[0] == var_name or _expr_mentions_var(r_other[1].args, var_name):
                    break
                continue
            break

    if not drop_indices:
        return rebuilt
    return [st for idx, st in enumerate(rebuilt) if idx not in drop_indices]
