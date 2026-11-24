"""Post-seal statement and declaration lowering from BoundProgram to CppIR."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import re

from src.abi.names import default_int_type_name
from src.ast_nodes import NodeType
from src.cpp_ir.analysis import body_defines_label, body_has_goto_to
from src.cpp_ir.cpp_types import (
    CppArrayType,
    CppFundamentalType,
    CppStringType,
    CppType,
    is_complex_cpp_type,
)
from src.cpp_ir.expressions import (
    CppBinaryOp,
    CppExpression,
    CppFortranArrayRef,
    CppFunctionCall,
    CppInitializerList,
    CppLiteral,
    CppMemberAccess,
    CppMethodCall,
    CppStringLiteral,
    CppStaticCast,
    CppSubstringRef,
    CppSubstringWrite,
    CppUnaryOp,
    CppVariableRef,
)
from src.cpp_ir.nodes import (
    CppBreak,
    CppCase,
    CppCompound,
    CppContinue,
    CppExprStmt,
    CppFor,
    CppGoto,
    CppIf,
    CppLabel,
    CppPreprocDirective,
    CppReturn,
    CppStatement,
    CppSwitch,
    CppVarDecl,
    CppWhile,
    CppWriteStmt,
)
from src.hir.bound_program import BoundProgram
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_builder import (
    UnsupportedConstructError,
    source_field,
    source_scalar_bool,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
)
from src.hir.semantic_plans import Initializer, NoInitializer, ShapeForm, ShapeSpec
from src.hir.semantic_values import (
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
    TypeExpr,
)
from src.hir.source_model import (
    ArmID,
    SourceChild,
    SourceChoice,
    SourceFieldValueChoice,
    SourceMappingValue,
    SourceNode,
    SourceSequenceValue,
    SourceTypeSelectorSyntax,
)
from src.intrinsics import runtime_name
from src.lowering.bound_array import (
    const_array_to_cpp,
    decl_cpp_type,
    shape_to_cpp_array_type,
    type_expr_to_cpp,
)
from src.lowering.bound_expr import lower_bound_expr, lower_scalar_const_value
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
) -> None:
    """Lower one SourceChild, SourceChoice, SourceFieldValueChoice, or SourceSequenceValue."""
    active_state = state if state is not None else BoundLoweringState()
    if isinstance(item, SourceChild):
        body_stmts.extend(
            lower_bound_stmt(
                program,
                arena,
                item.node_id,
                int_width,
                real_width,
                emitted_entities,
                state=active_state,
            )
        )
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
            )
        body_stmts.append(CppPreprocDirective(text=program.end_directive(origin)))
        return
    if isinstance(item, SourceChoice):
        if not item.alternatives:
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
    return out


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
) -> CppExpression:
    if isinstance(val, ConstArrayValue):
        return const_array_to_cpp(
            val,
            type_expr,
            int_width,
            real_width,
            lower_scalar_const_value,
            for_var_decl=True,
        )
    return lower_scalar_const_value(val, type_expr, real_width)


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
) -> CppVarDecl:
    if isinstance(cpp_t, CppArrayType):
        has_custom_lb = any(lb != "1" for lb in cpp_t.lower_bounds)
        return CppVarDecl(
            name=emitted_name,
            type=cpp_t,
            init_expr=init_expr,
            is_constexpr=False,
            is_const=(is_param and not has_custom_lb),
            init_is_scalar_fill=init_is_scalar_fill,
        )
    use_constexpr = (
        is_param
        and not isinstance(cpp_t, CppStringType)
        and not is_complex_cpp_type(cpp_t)
    )
    use_const = is_param and not use_constexpr
    return CppVarDecl(
        name=emitted_name,
        type=cpp_t,
        init_expr=init_expr,
        is_constexpr=use_constexpr,
        is_const=use_const,
    )


def _emit_guarded_var_decls(
    program: BoundProgram,
    arena: GuardArena,
    decl_node_id: NodeID,
    emitted_name: str,
    entries: list[tuple[GuardID, CppType, CppExpression | None, bool]],
    is_param: bool,
) -> list[CppStatement]:
    distinct_keys = {
        (_cpp_type_key(cpp_t), init_e.render() if init_e is not None else "", is_fill)
        for _g, cpp_t, init_e, is_fill in entries
    }
    if len(distinct_keys) <= 1:
        return [
            _make_cpp_var_decl(
                emitted_name, entries[0][1], entries[0][2], is_param, entries[0][3]
            )
        ]

    entry_guards = tuple(g for g, _t, _i, _f in entries)
    group = _matching_conditional_group(program, arena, entry_guards)
    stmts: list[CppStatement] = []
    if group is not None:
        origin, arms = group
        for arm_id, arm_guard in arms:
            _mg, matched_type, matched_init, matched_fill = next(
                (g, cpp_t, init_e, is_fill)
                for g, cpp_t, init_e, is_fill in entries
                if arena.equivalent(g, arm_guard) is Proof.YES
            )
            stmts.append(CppPreprocDirective(text=program.arm_directive(arm_id)))
            stmts.append(
                _make_cpp_var_decl(
                    emitted_name, matched_type, matched_init, is_param, matched_fill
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
                (_cpp_type_key(cpp_t), init_e.render() if init_e is not None else "", is_fill)
                for _g, cpp_t, init_e, is_fill in (entries[idx] for idx in case_indices)
            }
            if len(leaf_keys) != 1:
                raise UnsupportedConstructError(
                    "R2",
                    "source group product leaves overlapping declaration types",
                    node_id=decl_node_id,
                )
            _, cpp_t, init_e, is_fill = entries[case_indices[0]]
            return [_make_cpp_var_decl(emitted_name, cpp_t, init_e, is_param, is_fill)]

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
    if var_type in ("IMPLICIT", "EXTERNAL"):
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
        if eid in emitted_entities and eid not in state.emitted_guards:
            continue
        emitted_entities.add(eid)
        entity = program.entity(eid)
        if not entity.declarations:
            continue
        bdecl = entity.declarations[0]
        if any(
            case.value.external or case.value.intrinsic or case.value.statement_function
            for case in bdecl.role.cases
        ):
            continue
        emitted_name = program.names_for(eid)[0].emitted_name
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

        def _get_init_expr() -> tuple[CppExpression | None, bool]:
            if cached_init:
                return cached_init[0]
            resolved_init: CppExpression | None = None
            is_scalar_fill = False
            for ic in bdecl.initializer.cases:
                if (
                    isinstance(ic.value, Initializer)
                    and ic.value.source_nodes
                    and arena.satisfiable(arena.and_(emit_guard, ic.guard)) is not Proof.NO
                ):
                    init_nid = ic.value.source_nodes[0]
                    resolved_init = lower_bound_expr(
                        program, init_nid, int_width, real_width, optional_bindings=state.optional_bindings
                    )
                    is_scalar_fill = program.expr_rank(init_nid) == 0
                    break
            cached_init.append((resolved_init, is_scalar_fill))
            return resolved_init, is_scalar_fill

        decl_entries: list[tuple[GuardID, CppType, CppExpression | None, bool]] = []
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
                                    _const_value_to_cpp(cc.value, tc.value, int_width, real_width),
                                    isinstance(cpp_t, CppArrayType) and not isinstance(cc.value, ConstArrayValue),
                                )
                            )
                    if not matched_const:
                        ie, isf = _get_init_expr()
                        decl_entries.append((ts_guard, cpp_t, ie, isinstance(cpp_t, CppArrayType) and isf))
        else:
            init_expr, is_scalar_fill = _get_init_expr()
            decl_role = next(
                (
                    rc.value
                    for rc in bdecl.role.cases
                    if arena.satisfiable(arena.and_(emit_guard, rc.guard)) is not Proof.NO
                ),
                None,
            )
            for tc in active_cases:
                for sc in active_shapes:
                    ts_guard = arena.and_(emit_guard, tc.guard, sc.guard)
                    if arena.satisfiable(ts_guard) is Proof.NO:
                        continue
                    cpp_t = decl_cpp_type(
                        tc.value, sc.value, decl_role, int_width, real_width, program=program
                    )
                    use_init = init_expr
                    is_decl_alloc = bool(decl_role and decl_role.allocatable)
                    is_decl_ptr = bool(decl_role and decl_role.pointer)
                    if is_decl_alloc and isinstance(cpp_t, CppArrayType):
                        use_init = CppInitializerList(elements=[])
                    elif is_decl_ptr or is_decl_alloc:
                        use_init = None
                    decl_entries.append(
                        (ts_guard, cpp_t, use_init, isinstance(cpp_t, CppArrayType) and is_scalar_fill)
                    )

        stmts.extend(
            _emit_guarded_var_decls(
                program, arena, decl_node_id, emitted_name, decl_entries, is_param
            )
        )
    return stmts


def lower_bound_implicit_decls(
    program: BoundProgram,
    unit_node_id: NodeID,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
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
        emitted_name = program.names_for(eid)[0].emitted_name
        entries: list[tuple[GuardID, CppType, CppExpression | None, bool]] = []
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
                entries.append((inter, cpp_t, None, False))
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
    while len(s) >= 2 and s.startswith("(") and s.endswith(")"):
        s = s[1:-1].strip()
    compact = re.sub(r"\s+", "", s)
    return int(compact) if re.match(r"^[+-]?\d+$", compact) else None


def _do_end_can_reach_model(end_s: str | None, step_s: str | None, int_width: int) -> bool:
    cls = _step_sign_class(step_s)
    if cls == "runtime":
        return False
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
    cond = lower_bound_expr(program, cond_fld.node_id, int_width, real_width, optional_bindings=state.optional_bindings)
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
        eif_cond = lower_bound_expr(program, eif_cond_fld.node_id, int_width, real_width, optional_bindings=state.optional_bindings)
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
            lower_bound_expr(program, wcond_fld.node_id, int_width, real_width, optional_bindings=state.optional_bindings)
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
    target_eid = bref.targets.cases[0].value
    var_cpp = program.names_for(target_eid)[0].emitted_name
    loop_type_expr = bref.value_type.cases[0].value
    loop_cpp_type = _type_expr_to_cpp(loop_type_expr, int_width, real_width, program=program)

    start_fld = source_single_field(syntax, "start")
    end_fld = source_single_field(syntax, "end")
    step_fld = source_single_field(syntax, "step")
    start_s = (
        lower_bound_expr(program, start_fld.node_id, int_width, real_width, optional_bindings=state.optional_bindings).render()
        if isinstance(start_fld, SourceChild)
        else "1"
    )
    end_expr = (
        lower_bound_expr(program, end_fld.node_id, int_width, real_width, optional_bindings=state.optional_bindings)
        if isinstance(end_fld, SourceChild)
        else CppLiteral(value="1")
    )
    end_s = end_expr.render()
    step_s = (
        lower_bound_expr(program, step_fld.node_id, int_width, real_width, optional_bindings=state.optional_bindings).render()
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
        int_t = default_int_type_name(int_width)
        count_t = CppFundamentalType(name=int_t, size=int_width)
        trip_src = f"(({end_s}) - ({start_s}) + {step_n}) / {step_n}"
        if is_real_var:
            trip_src = f"static_cast<{int_t}>(({trip_src}))"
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
        loop = CppFor(
            init=f"{var_cpp} = {start_s}, {it_n} = 0",
            cond_obj=CppBinaryOp(
                left=CppVariableRef(name=it_n),
                op=" < ",
                right=CppVariableRef(name=trip_n),
            ),
            incr=f"++{it_n}, {var_cpp} += {step_n}",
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
    texpr = program.expr_type(node_id)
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
    expr_obj = lower_bound_expr(program, expr_fld.node_id, int_width, real_width, optional_bindings=state.optional_bindings)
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
                    lower_bound_expr(program, low_id, int_width, real_width, optional_bindings=state.optional_bindings)
                    if low_id is not None
                    else None
                )
                hi = (
                    lower_bound_expr(program, high_id, int_width, real_width, optional_bindings=state.optional_bindings)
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
                lo_txt = lower_bound_expr(program, low_id, int_width, real_width, optional_bindings=state.optional_bindings).render()
                hi_txt = lower_bound_expr(program, high_id, int_width, real_width, optional_bindings=state.optional_bindings).render()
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
                eid = program.reference(rec).targets.cases[0].value
                np = program.names_for(eid)[0]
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
) -> tuple[CppExpression | None, CppType | None, Role | None]:
    from src.hir.semantic_values import DerivedTypeExpr

    tgt_v = entries.get("target")
    if isinstance(tgt_v, SourceChild):
        tgt_expr = lower_bound_expr(
            program, tgt_v.node_id, int_width, real_width,
            is_lhs=True, optional_bindings=state.optional_bindings,
        )
        t_node = program.node(tgt_v.node_id)
        t_syn = t_node.syntax.source
        t_st = t_syn.node_id.structural_path
        t_tag = str(t_st[1]) if len(t_st) > 1 else ""
        if t_tag in ("MemberAccess", "MemberArrayRef"):
            base_f = source_single_field(t_syn, "target")
            mem_name = source_scalar_str(t_syn, "member").strip().lower()
            if isinstance(base_f, SourceChild):
                base_t = program.expr_type(base_f.node_id)
                if isinstance(base_t, DerivedTypeExpr):
                    ly = program.type_layout(base_t.type_id)
                    for mgv in ly.members:
                        if not mgv.cases:
                            continue
                        comp = mgv.cases[0].value
                        cname = source_scalar_str(
                            program.node(comp.entity.declaration_node).syntax.source, "name"
                        ).strip().lower()
                        if cname == mem_name:
                            cdecls = program.entity(comp.entity).declarations
                            if cdecls:
                                c_t = cdecls[0].type.cases[0].value
                                c_s = cdecls[0].shape.cases[0].value
                                c_r = cdecls[0].role.cases[0].value
                                return tgt_expr, decl_cpp_type(c_t, c_s, c_r, int_width, real_width, program=program), c_r
        if isinstance(t_node.records, tuple):
            ref_id = next((r for r in t_node.records if isinstance(r, ReferenceID)), None)
            if ref_id is not None:
                eid = program.reference(ref_id).targets.cases[0].value
                decls = program.entity(eid).declarations
                if decls:
                    e_t = decls[0].type.cases[0].value
                    e_s = decls[0].shape.cases[0].value
                    e_r = decls[0].role.cases[0].value
                    return tgt_expr, decl_cpp_type(e_t, e_s, e_r, int_width, real_width, program=program), e_r
        return tgt_expr, None, None

    bnode = program.node(node_id)
    if isinstance(bnode.records, tuple):
        for rec in bnode.records:
            if isinstance(rec, ReferenceID) and rec.field_path == ("allocations", str(idx), "name"):
                eid = program.reference(rec).targets.cases[0].value
                np = program.names_for(eid)[0]
                decls = program.entity(eid).declarations
                e_t = decls[0].type.cases[0].value
                e_s = decls[0].shape.cases[0].value
                e_r = decls[0].role.cases[0].value
                return (
                    CppVariableRef(name=np.emitted_name, module_name=np.module_name),
                    decl_cpp_type(e_t, e_s, e_r, int_width, real_width, program=program),
                    e_r,
                )
    return None, None, None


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
        lower_bound_expr(program, opt_node, int_width, real_width, optional_bindings=state.optional_bindings)
        if opt_node is not None
        else None
    )
    opt_is_array = opt_node is not None and program.expr_rank(opt_node) > 0
    source_copy = isinstance(src_f, SourceChild) and opt_cpp is not None

    # Statement-level length selector (e.g., ALLOCATE(CHARACTER(LEN=n) :: str))
    stmt_len_expr: CppExpression | None = None
    ls_f = source_single_field(syntax, "length_selector")
    if isinstance(ls_f, SourceTypeSelectorSyntax):
        ex = ls_f.expression
        first = ex.items[0] if isinstance(ex, SourceSequenceValue) and ex.items else ex
        if isinstance(first, SourceChild):
            stmt_len_expr = lower_bound_expr(
                program, first.node_id, int_width, real_width, optional_bindings=state.optional_bindings
            )

    for idx, item in enumerate(source_field(syntax, "allocations")):
        if not isinstance(item, SourceMappingValue):
            continue
        entries = {e.key: e.value for e in item.entries}
        tgt_expr, obj_cpp, obj_role = _resolve_alloc_item_target(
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
                        lower_bound_expr(program, sp.node_id, int_width, real_width, optional_bindings=state.optional_bindings)
                    )
                elif isinstance(sp, SourceSequenceValue) and len(sp.items) >= 2:
                    lo_v, hi_v = sp.items[0], sp.items[1]
                    lo_e = (
                        lower_bound_expr(program, lo_v.node_id, int_width, real_width, optional_bindings=state.optional_bindings)
                        if isinstance(lo_v, SourceChild)
                        else CppLiteral(value="1", lit_type="INTEGER")
                    )
                    hi_e = (
                        lower_bound_expr(program, hi_v.node_id, int_width, real_width, optional_bindings=state.optional_bindings)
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
        item_len_expr = (
            lower_bound_expr(program, char_len_v.node_id, int_width, real_width, optional_bindings=state.optional_bindings)
            if isinstance(char_len_v, SourceChild)
            else stmt_len_expr
        )
        is_ptr = obj_role is not None and obj_role.pointer
        is_alloc = obj_role is not None and obj_role.allocatable
        is_scalar_char_desc = isinstance(obj_cpp, CppStringType) and obj_cpp.deferred and obj_cpp.allocatable

        if item_len_expr is not None:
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
            if is_alloc and is_scalar_ptr_like(obj_cpp):
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize_alloc", args=[]))
            elif is_ptr and is_scalar_ptr_like(obj_cpp):
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize_ptr", args=[]))
            else:
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize", args=[]))

        if source_copy and opt_cpp is not None:
            stmts.append(_guarded(CppExprStmt(expr_obj=CppBinaryOp(left=tgt_expr, op=" = ", right=opt_cpp))))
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
        tgt_expr, _obj_cpp, _obj_role = _resolve_alloc_item_target(
            program, node_id, idx, entries, int_width, real_width, state
        )
        if tgt_expr is None:
            continue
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
            is_lhs=True, optional_bindings=state.optional_bindings,
        )
        if program.expr_rank(item.node_id) > 0:
            stmts.append(CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="nullify", args=[])))
        else:
            stmts.append(CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=CppLiteral(value="nullptr"))))
    return stmts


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
    lhs = lower_bound_expr(
        program, tgt_f.node_id, int_width, real_width,
        is_lhs=True, optional_bindings=state.optional_bindings,
    )
    lhs_rank = program.expr_rank(tgt_f.node_id)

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
        program, val_f.node_id, int_width, real_width, optional_bindings=state.optional_bindings
    )

    if lhs_rank > 0:
        from src.hir.semantic_builder import source_array_subscripts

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
                        b_eid = program.reference(ref_id).targets.cases[0].value
                        b_np = program.names_for(b_eid)[0]
                        b_ref = CppVariableRef(name=b_np.emitted_name, module_name=b_np.module_name)
                        return [CppExprStmt(expr_obj=CppFunctionCall(
                            name=runtime_name("PTR_ARRAY_BIND_WHOLE"), args=[lhs, b_ref], is_intrinsic=True
                        ))]
                has_range = any(s.is_range for s in specs)
                if has_range:
                    is_desc = False
                    if isinstance(val_node.records, tuple):
                        ref_id = next((r for r in val_node.records if isinstance(r, ReferenceID)), None)
                        if ref_id is not None:
                            b_eid = program.reference(ref_id).targets.cases[0].value
                            b_decls = program.entity(b_eid).declarations
                            if b_decls:
                                b_role = b_decls[0].role.cases[0].value
                                b_shape = b_decls[0].shape.cases[0].value
                                is_desc = b_role.allocatable or b_role.pointer or (
                                    isinstance(b_shape, ShapeSpec)
                                    and any(fc.value is ShapeForm.ASSUMED_SHAPE for fc in b_shape.form.cases)
                                )
                    fn_key = "PTR_ARRAY_BIND_SEC_DESIGNATOR" if is_desc else "PTR_ARRAY_BIND_SECTION"
                    return [CppExprStmt(expr_obj=CppFunctionCall(
                        name=runtime_name(fn_key), args=[lhs, rhs], is_intrinsic=True
                    ))]
        return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_to", args=[rhs]))]

    # Scalar pointer assignment
    lhs_t = program.expr_type(tgt_f.node_id)
    if isinstance(lhs_t, IntrinsicTypeExpr) and lhs_t.category is IntrinsicCategory.CHARACTER:
        if isinstance(lhs_t.character_length, DeferredCharacterLength):
            return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_to", args=[rhs]))]
        return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_address", args=[rhs]))]

    rhs_is_ptr_obj = False
    if val_tag == "Identifier" and isinstance(val_node.records, tuple):
        ref_id = next((r for r in val_node.records if isinstance(r, ReferenceID)), None)
        if ref_id is not None:
            r_eid = program.reference(ref_id).targets.cases[0].value
            r_decls = program.entity(r_eid).declarations
            if r_decls and r_decls[0].role.cases:
                r_role = r_decls[0].role.cases[0].value
                rhs_is_ptr_obj = r_role.pointer or r_role.allocatable
    if rhs_is_ptr_obj:
        return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_ptr", args=[rhs]))]
    return [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=CppUnaryOp(op="&", operand=rhs)))]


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
    stmts: list[CppStatement]

    if tag == "Call":
        from src.lowering.bound_call import lower_bound_call_stmt
        call_plan = program.call_plan_for_node(node_id)
        if call_plan is None:
            from src.intrinsics import BUILTIN_ARG_STRATEGY, FORTRAN_INTRINSIC_TO_C
            from src.lowering.bound_expr import _extract_call_actuals
            fn_name = source_scalar_str(syntax, "name").strip().upper()
            if fn_name in FORTRAN_INTRINSIC_TO_C or fn_name.lower() in BUILTIN_ARG_STRATEGY:
                actual_pairs = _extract_call_actuals(syntax)
                actual_nodes = [nid for _kw, nid in actual_pairs]
                call_args: list[CppExpression] = [
                    lower_bound_expr(
                        program, nid, int_width, real_width,
                        optional_bindings=active_state.optional_bindings,
                    )
                    for nid in actual_nodes
                ]
                if BUILTIN_ARG_STRATEGY.get(fn_name.lower()) == "addr_for_scalar":
                    call_args = [
                        (
                            CppMethodCall(target=a, method="data")
                            if program.expr_rank(nid) > 0
                            else CppUnaryOp(op="&", operand=a)
                        )
                        for nid, a in zip(actual_nodes, call_args)
                    ]
                stmts = [
                    CppExprStmt(
                        expr_obj=CppFunctionCall(
                            name=runtime_name(fn_name, int_width, real_width),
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
        tgt = source_single_field(syntax, "target")
        val = source_single_field(syntax, "value")
        assert isinstance(tgt, SourceChild) and isinstance(val, SourceChild)
        lhs = lower_bound_expr(program, tgt.node_id, int_width, real_width, is_lhs=True, optional_bindings=active_state.optional_bindings)
        rhs = lower_bound_expr(program, val.node_id, int_width, real_width, optional_bindings=active_state.optional_bindings)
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
                        lo=lo_w,
                        hi=hi_w,
                        value=rhs,
                        indices=list(lhs.indices),
                    )
                )
            ]
        else:
            stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]

    elif tag == "IoStatement":
        plan_id = next(
            (rec for rec in bnode.records if isinstance(rec, PlanID)),
            None,
        ) if isinstance(bnode.records, tuple) else None
        if plan_id is not None:
            program.operation(plan_id)
        io_type = source_scalar_str(syntax, "io_type").strip().upper()
        raw_unit = "*" if io_type == "PRINT" else source_scalar_str(syntax, "unit", "*").strip()
        cpp_unit = "6" if raw_unit in ("", "*", "6") else raw_unit
        raw_fmt = source_scalar_str(syntax, "fmt", "*").strip()
        cpp_fmt = "*" if raw_fmt in ("", "*") else _fortran_fmt_to_cpp(raw_fmt)
        def _expand_io_expr(expr_c: CppExpression, tex: TypeExpr | None, rk: int) -> list[CppExpression]:
            if isinstance(tex, DerivedTypeExpr) and rk == 0:
                ly = program.type_layout(tex.type_id)
                out_e: list[CppExpression] = []
                for m_gv in sorted(
                    ly.members,
                    key=lambda g: g.cases[0].value.source_order if g.cases else 0,
                ):
                    if not m_gv.cases:
                        continue
                    comp = m_gv.cases[0].value
                    cname = program.names_for(comp.entity)[0].emitted_name
                    c_t = comp.type.cases[0].value if comp.type.cases else None
                    c_s = comp.shape.cases[0].value if comp.shape.cases else None
                    c_rk = len(c_s.dimensions) if isinstance(c_s, ShapeSpec) else 0
                    out_e.extend(
                        _expand_io_expr(CppMemberAccess(target=expr_c, member=cname), c_t, c_rk)
                    )
                return out_e
            return [expr_c]

        item_exprs: list[CppExpression] = []
        for item in source_field(syntax, "io_list"):
            if isinstance(item, SourceChild):
                item_e = lower_bound_expr(
                    program,
                    item.node_id,
                    int_width,
                    real_width,
                    in_io_list=True,
                    optional_bindings=active_state.optional_bindings,
                )
                item_exprs.extend(
                    _expand_io_expr(item_e, program.expr_type(item.node_id), program.expr_rank(item.node_id))
                )
        stmts = [
            CppWriteStmt(
                unit=cpp_unit,
                fmt=cpp_fmt,
                items=item_exprs,
                int_width=int_width,
                real_width=real_width,
                namelist_items=[],
            )
        ]

    elif tag == "Stop":
        stop_code = source_single_field(syntax, "message")
        if not isinstance(stop_code, SourceChild):
            stop_code = source_single_field(syntax, "code_expr")
        args = (
            [lower_bound_expr(program, stop_code.node_id, int_width, real_width, optional_bindings=active_state.optional_bindings)]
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

    elif tag == "Goto":
        target_label = source_scalar_int(syntax, "target_label", 0)
        stmts = [CppGoto(label=target_label)] if target_label > 0 else []

    elif tag == "ComputedGoto":
        expr_fld = source_single_field(syntax, "expression")
        assert isinstance(expr_fld, SourceChild)
        idx_expr = lower_bound_expr(program, expr_fld.node_id, int_width, real_width, optional_bindings=active_state.optional_bindings)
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
        cond_expr = lower_bound_expr(program, expr_fld.node_id, int_width, real_width, optional_bindings=active_state.optional_bindings)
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
            name = program.names_for(ref.targets.cases[0].value)[0].emitted_name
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
        stmts = [CppCompound(stmts=blk_stmts)]
        if blk_name:
            stmts.append(CppLabel(name=f"f2c_exit_{blk_name}"))

    else:
        raise ValueError(f"unsupported statement in bound lowering: {tag!r}")

    if stmt_label > 0:
        return [CppLabel(label=stmt_label), *stmts]
    return stmts
