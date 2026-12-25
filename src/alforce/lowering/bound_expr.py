"""Post-seal expression lowering from BoundProgram + SourceNode into CppExpression."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace as _dc_replace
from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from alforce.lowering.bound_context import OptionalBindings

from alforce.abi.names import (
    char_value_fn_name,
    default_int_type_name,
)
from alforce.cpp_ir.cpp_types import CppNamedType
from alforce.cpp_ir.expressions import (
    CppBinaryOp,
    CppExpression,
    CppFunctionCall,
    CppLiteral,
    CppParenExpr,
    CppStaticCast,
    CppStringLiteral,
    CppSubstringRef,
    CppUnaryOp,
    CppVariableRef,
)
from alforce.cpp_ir.transform import constant_fold_string_concat
from alforce.hir.bound_program import BoundProgram
from alforce.hir.guards import GuardArena, Proof
from alforce.lowering.bound_guards import (
    expr_rank_in_domain,
    expr_type_in_domain,
    guarded_case_value,
    guarded_case_value_or_none,
)
from alforce.hir.semantic_builder import (
    source_field,
    source_scalar_bool,
    source_scalar_str,
    source_single_field,
)
from alforce.hir.semantic_values import (
    BuildConstantExpression,
    ConstArrayValue,
    EntityID,
    EntityKind,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    ReferenceID,
    TypeExpr,
)
from alforce.hir.source_model import (
    SourceChild,
    SourceChoice,
    SourceLiteralKindForm,
    SourceLiteralKindSite,
    SourceLiteralKindSyntax,
    SourceNode,
    SourceScalarValue,
)
from alforce.intrinsics import (
    complex_ctor_for_kind,
    runtime_name,
)
from alforce.lowering.bound_context import OptionalBindings
from alforce.lowering.bound_array import (
    lower_array_constructor,
    lower_array_ref_or_call,
    lower_implied_do,
    type_expr_to_cpp,
)

from alforce.lowering._expr_call import _lower_func_call_expr
from alforce.lowering._expr_helpers import (
    _BINARY_OP_MAP,
    _LOCAL_MPA_ENABLED,
    _STR_REL_SUFFIX,
    _bind_call_args,
    _UNARY_OP_MAP,
    _explicit_kind_width,
    _extract_call_actuals,
    _is_unpadded_cpp_str_expr,
    _lower_literal_node,
    _narrow_int_cases,
    local_mod_param_array_eids,
    lower_hollerith_expr,
    lower_scalar_const_value,
)
from alforce.lowering._expr_member import _lower_member_expr

__all__ = [
    "_BINARY_OP_MAP",
    "_LOCAL_MPA_ENABLED",
    "_bind_call_args",
    "_UNARY_OP_MAP",
    "_extract_call_actuals",
    "_lower_literal_node",
    "local_mod_param_array_eids",
    "lower_bound_expr",
    "lower_bound_field_expr",
    "lower_hollerith_expr",
    "lower_proc_target_expr",
    "lower_scalar_const_value",
    "lower_scalar_param_expr",
    "operand_field_arms",
]


def lower_scalar_param_expr(
    program: BoundProgram,
    target_eid: EntityID,
    module_name: str,
    target_guard: GuardID,
    arena: GuardArena,
    int_width: int,
    real_width: int,
    *,
    type_guards: tuple[GuardID, ...] | None = None,
    type_for_guard: Callable[[GuardID], TypeExpr | None] | None = None,
    missing_build_type_label: str = "",
) -> CppExpression | None:
    """Fold a module PARAMETER or SYNTHETIC scalar EntityID to a CppExpression.

    Returns ``None`` when ``target_eid`` is not a scalar PARAMETER/SYNTHETIC
    entity whose value must be folded directly at reference sites.
    """
    is_synth = target_eid.kind is EntityKind.SYNTHETIC
    if not (is_synth or module_name):
        return None
    if not is_synth and not any(
        role.value.parameter
        for decl in program.entity(target_eid).declarations
        for role in decl.role.cases
    ):
        return None
    cv = program.constant_value(target_eid)
    if (
        cv is None
        or not cv.cases
        or any(isinstance(c.value, ConstArrayValue) for c in cv.cases)
    ):
        return None

    def _resolve_type(guard_ctx: GuardID) -> TypeExpr | None:
        if type_for_guard is not None:
            return type_for_guard(guard_ctx)
        for decl in program.entity(target_eid).declarations:
            if decl.type.cases:
                decl_t = guarded_case_value_or_none(decl.type, guard_ctx, arena)
                if decl_t is not None:
                    return decl_t
        return None

    def _const_lit(cval: object, guard_ctx: GuardID) -> CppExpression | None:
        if isinstance(cval, bool):
            return CppLiteral(value="true" if cval else "false", lit_type="LOGICAL")
        if isinstance(cval, int):
            # Route through the scalar-literal authority so an explicitly
            # kind-ed INTEGER keeps its C++ spelling (e.g. kind-16 literals).
            return lower_scalar_const_value(
                cval,
                _resolve_type(guard_ctx),
                real_width,
                int_width=int_width,
            )
        if isinstance(cval, Decimal):
            return lower_scalar_const_value(
                cval,
                _resolve_type(guard_ctx),
                real_width,
                int_width=int_width,
            )
        if isinstance(cval, float):
            return CppLiteral(value=repr(cval), lit_type="REAL")
        if isinstance(cval, str):
            return lower_scalar_const_value(
                cval,
                _resolve_type(guard_ctx),
                real_width,
                int_width=int_width,
            )
        if isinstance(cval, complex):
            return lower_scalar_const_value(
                cval,
                _resolve_type(target_guard),
                real_width,
                int_width=int_width,
            )
        return None

    from alforce.cpp_ir.expressions import CppIifeExpr
    from alforce.cpp_ir.nodes import CppReturn, CppStatement
    from alforce.lowering.bound_guards import guarded_statements

    param_branches: list[tuple[GuardID, list[CppStatement]]] = []
    eff_type_guards = type_guards if type_guards else (target_guard,)
    for ccase in cv.cases:
        for _tg in eff_type_guards:
            active = arena.and_(target_guard, ccase.guard, _tg)
            if arena.satisfiable(active) is Proof.NO:
                continue
            lit: CppExpression | None
            if isinstance(ccase.value, BuildConstantExpression):
                # An inlined initializer still has the declared type of the
                # PARAMETER, not the type of the macro replacement.
                from alforce.cpp_ir.emitter import emit_type

                val = lower_bound_expr(
                    program,
                    ccase.value.node_id,
                    int_width,
                    real_width,
                    arena=arena,
                    active_guard=active,
                )
                declared_type = _resolve_type(active)
                if declared_type is None:
                    label = missing_build_type_label or str(target_eid)
                    raise ValueError(f"build-dependent PARAMETER reference missing type: {label}")
                target_type = type_expr_to_cpp(
                    declared_type, int_width, real_width, program=program,
                )
                lit = CppStaticCast(target_type=emit_type(target_type), inner=val)
            else:
                lit = _const_lit(ccase.value, active)
            if lit is not None:
                param_branches.append((active, [CppReturn(value_expr=lit)]))
    if not param_branches:
        return None
    if len(param_branches) == 1 or all(
        b[1] == param_branches[0][1] for b in param_branches[1:]
    ):
        first_p = param_branches[0][1][0]
        if isinstance(first_p, CppReturn) and first_p.value_expr is not None:
            return first_p.value_expr
    return CppIifeExpr(
        stmts=guarded_statements(program, arena, target_guard, param_branches),
        capture="",
    )


def operand_field_arms(
    program: BoundProgram,
    arena: GuardArena,
    value: object,
    inherited_guard: GuardID,
) -> list[tuple[GuardID, NodeID]]:
    """Resolve one expression operand field into its live guarded node arms.

    A parser-consumed macro-expansion choice inside an expression stays as a
    ``SourceChoice`` on the operand field (it is not lifted around the whole
    expression), so an operand field of a bound expression can be either one
    ``SourceChild`` or a guarded choice of them.  Every arm carries the guard
    under which its node is written, intersected with the enclosing guard.
    """
    if isinstance(value, SourceChild):
        return [(inherited_guard, value.node_id)]
    if isinstance(value, SourceChoice):
        arms: list[tuple[GuardID, NodeID]] = []
        for alternative in value.alternatives:
            arm_guard = arena.and_(inherited_guard, alternative.guard)
            if arena.satisfiable(arm_guard) is Proof.NO:
                continue
            for item in alternative.items:
                for sub_guard, node_id in operand_field_arms(
                        program, arena, item, arm_guard):
                    arms.append((sub_guard, node_id))
        return arms
    return []


_operand_field_arms = operand_field_arms


def lower_bound_field_expr(
    program: BoundProgram,
    arena: GuardArena,
    field_val: object,
    domain_guard: GuardID,
    int_width: int,
    real_width: int,
    local_vars: Mapping[str, str] | None = None,
    *,
    is_lhs: bool = False,
    optional_bindings: OptionalBindings | None = None,
    non_ptr_shadows: frozenset[str] = frozenset(),
) -> CppExpression:
    """Lower a statement/construct expression field that may hold a ``SourceChoice``."""
    if isinstance(field_val, SourceChild):
        return lower_bound_expr(
            program,
            field_val.node_id,
            int_width,
            real_width,
            local_vars,
            is_lhs=is_lhs,
            optional_bindings=optional_bindings,
            non_ptr_shadows=non_ptr_shadows,
        )
    arms = operand_field_arms(program, arena, field_val, domain_guard)
    if not arms:
        raise ValueError(f"expression field under {domain_guard} has no live arm")
    if len(arms) == 1:
        arm_g, arm_nid = arms[0]
        return lower_bound_expr(
            program,
            arm_nid,
            int_width,
            real_width,
            local_vars,
            is_lhs=is_lhs,
            optional_bindings=optional_bindings,
            non_ptr_shadows=non_ptr_shadows,
            arena=arena,
            active_guard=arm_g,
        )
    lowered = [
        (
            arm_g,
            lower_bound_expr(
                program,
                arm_nid,
                int_width,
                real_width,
                local_vars,
                is_lhs=is_lhs,
                optional_bindings=optional_bindings,
                non_ptr_shadows=non_ptr_shadows,
                arena=arena,
                active_guard=arm_g,
            ),
        )
        for arm_g, arm_nid in arms
    ]
    if all(expr == lowered[0][1] for _g, expr in lowered[1:]):
        return lowered[0][1]
    from alforce.cpp_ir.expressions import CppIifeExpr
    from alforce.cpp_ir.nodes import CppReturn
    from alforce.lowering.bound_guards import guarded_statements

    return CppIifeExpr(
        stmts=guarded_statements(
            program,
            arena,
            domain_guard,
            [
                (
                    cg,
                    [
                        CppReturn(
                            value_expr=CppParenExpr(inner=ce)
                            if is_lhs and isinstance(ce, CppVariableRef)
                            else ce
                        )
                    ],
                )
                for cg, ce in lowered
            ],
        ),
        return_type=CppNamedType(name="decltype(auto)") if is_lhs else None,
    )


def lower_bound_expr(
    program: BoundProgram,
    node_id: NodeID,
    int_width: int,
    real_width: int,
    local_vars: Mapping[str, str] | None = None,
    *,
    is_lhs: bool = False,
    in_io_list: bool = False,
    is_read_io: bool = False,
    logical_io_tag: str = "",
    optional_bindings: OptionalBindings | None = None,
    non_ptr_shadows: frozenset[str] = frozenset(),
    _actuals_override: tuple[tuple[str | None, NodeID], ...] | None = None,
    _result_type_override: IntrinsicTypeExpr | None = None,
    _result_rank_override: int | None = None,
    _argument_type_overrides: Mapping[NodeID, IntrinsicTypeExpr] | None = None,
    _argument_rank_overrides: Mapping[NodeID, int] | None = None,
    arena: GuardArena | None = None,
    active_guard: GuardID | None = None,
) -> CppExpression:
    """Lower a sealed BoundNode expression/designator into a CppExpression."""
    def _get_arena() -> GuardArena:
        nonlocal arena
        if arena is None:
            arena = program.guard_arena()
        return arena

    bound_node = program.node(node_id)
    eff_guard = (
        _get_arena().and_(bound_node.source_guard, active_guard)
        if active_guard is not None
        else bound_node.source_guard
    )
    syntax = bound_node.syntax.source
    st = syntax.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""

    if tag in ("ArrayRef", "SubstringRef"):
        return lower_array_ref_or_call(
            program,
            node_id,
            syntax,
            tag,
            int_width,
            real_width,
            lambda p, nid, iw, rw, lv: lower_bound_expr(
                p, nid, iw, rw, lv, optional_bindings=optional_bindings,
                non_ptr_shadows=non_ptr_shadows, arena=arena, active_guard=active_guard,
            ),
            lower_scalar_const_value,
            local_vars,
            is_lhs=is_lhs,
        )

    if tag == "ArrayConstructor":
        et_gv_ac = program.expr_guarded_type(node_id)
        if et_gv_ac is not None and len(et_gv_ac.cases) > 1:
            arena_ac = _get_arena()
            eff_ac_g = eff_guard if active_guard is not None else et_gv_ac.domain
            live_ac = [
                (ag, c.value)
                for c in et_gv_ac.cases
                if arena_ac.satisfiable(ag := arena_ac.and_(eff_ac_g, c.guard)) is not Proof.NO
            ]
            if len(live_ac) == 1:
                return lower_array_constructor(
                    program,
                    node_id,
                    syntax,
                    int_width,
                    real_width,
                    lambda p, nid, iw, rw, lv: lower_bound_expr(
                        p, nid, iw, rw, lv, optional_bindings=optional_bindings,
                        non_ptr_shadows=non_ptr_shadows, arena=arena_ac, active_guard=live_ac[0][0],
                    ),
                    local_vars,
                    elem_type_override=live_ac[0][1],
                )
            if len(live_ac) > 1:
                from alforce.cpp_ir.expressions import CppIifeExpr
                from alforce.cpp_ir.nodes import CppReturn
                from alforce.lowering.bound_guards import guarded_statements

                def _make_ac_lowerer(
                    ag_cap: GuardID,
                ) -> Callable[[BoundProgram, NodeID, int, int, Mapping[str, str] | None], CppExpression]:
                    return lambda p, nid, iw, rw, lv: lower_bound_expr(
                        p, nid, iw, rw, lv, optional_bindings=optional_bindings,
                        non_ptr_shadows=non_ptr_shadows, arena=arena_ac, active_guard=ag_cap,
                    )

                arm_ac_exprs = [
                    lower_array_constructor(
                        program,
                        node_id,
                        syntax,
                        int_width,
                        real_width,
                        _make_ac_lowerer(ag),
                        local_vars,
                        elem_type_override=val,
                    )
                    for ag, val in live_ac
                ]
                if any(ae != arm_ac_exprs[0] for ae in arm_ac_exprs[1:]):
                    body_ac = guarded_statements(
                        program,
                        arena_ac,
                        eff_ac_g,
                        [(ag, [CppReturn(value_expr=ae)]) for (ag, _val), ae in zip(live_ac, arm_ac_exprs)],
                    )
                    return CppIifeExpr(stmts=body_ac)
                return arm_ac_exprs[0]
        return lower_array_constructor(
            program,
            node_id,
            syntax,
            int_width,
            real_width,
            lambda p, nid, iw, rw, lv: lower_bound_expr(
                p, nid, iw, rw, lv, optional_bindings=optional_bindings,
                non_ptr_shadows=non_ptr_shadows, arena=arena, active_guard=active_guard,
            ),
            local_vars,
        )

    if tag == "ImpliedDo":
        return lower_implied_do(
            program,
            node_id,
            syntax,
            int_width,
            real_width,
            lambda p, nid, iw, rw, lv: lower_bound_expr(
                p,
                nid,
                iw,
                rw,
                lv,
                in_io_list=in_io_list,
                is_read_io=is_read_io,
                logical_io_tag=logical_io_tag,
                optional_bindings=optional_bindings,
                non_ptr_shadows=non_ptr_shadows,
                arena=arena,
                active_guard=active_guard,
            ),
            local_vars,
            in_io_list=in_io_list,
            is_read_io=is_read_io,
            logical_io_tag=logical_io_tag,
        )

    if tag == "Identifier":
        raw_name = source_scalar_str(syntax, "name") or source_scalar_str(syntax, "base_name")
        low_ident = raw_name.strip().lower()
        if local_vars is not None and low_ident in local_vars:
            return CppVariableRef(name=raw_name, safe_name=local_vars[low_ident])
        if program.is_macro_operand(node_id):
            # A macro operand keeps its source spelling: the C++ preprocessor
            # substitutes the build's value, exactly as the Fortran build did.
            return CppVariableRef(name=raw_name)
        ref_id = next(
            (rec for rec in bound_node.records if isinstance(rec, ReferenceID)),
            None,
        ) if isinstance(bound_node.records, tuple) else None
        if ref_id is None:
            raise ValueError(f"identifier node missing ReferenceID: {node_id}")
        bref = program.reference(ref_id)
        _arena_id = _get_arena()
        effective_guard = eff_guard
        if program.invalid_subdomains:
            inv_g = program.invalid_guard_for_node(node_id, _arena_id)
            if _arena_id.satisfiable(inv_g) is not Proof.NO:
                effective_guard = _arena_id.and_(effective_guard, _arena_id.not_(inv_g))
        def _lower_id_target(target_eid: EntityID, target_guard: GuardID) -> CppExpression:
            from alforce.lowering.bound_array import cray_pointee_view_expr
            cray_expr = cray_pointee_view_expr(program, target_eid, int_width, real_width)
            if cray_expr is not None:
                return cray_expr
            np = program.name_for(target_eid, target_guard, _arena_id)
            _id_tgv = program.expr_guarded_type(node_id)
            _id_type_guards = (
                tuple(tc.guard for tc in _id_tgv.cases)
                if _id_tgv is not None and len(_id_tgv.cases) > 1
                else None
            )
            folded_param = lower_scalar_param_expr(
                program,
                target_eid,
                np.module_name,
                target_guard,
                _arena_id,
                int_width,
                real_width,
                type_guards=_id_type_guards,
                type_for_guard=lambda g: expr_type_in_domain(program, node_id, g, _arena_id),
                missing_build_type_label=str(node_id),
            )
            if folded_param is not None:
                return folded_param
            safe_name = np.emitted_name
            expr_raw_name = raw_name or safe_name
            is_local_mpa = bool(np.module_name) and target_eid in local_mod_param_array_eids(program)
            if np.module_name and not is_local_mpa:
                from alforce.lowering.bound_stmt import module_var_ref_expr

                return module_var_ref_expr(program, target_eid, np)
            return CppVariableRef(
                name=safe_name if is_local_mpa else expr_raw_name,
                safe_name=safe_name,
                module_name="" if is_local_mpa else np.module_name,
            )

        active_exprs: list[tuple[GuardID, CppExpression]] = []
        for tc in bref.targets.cases:
            active_g = _arena_id.and_(effective_guard, tc.guard)
            if _arena_id.satisfiable(active_g) is Proof.NO:
                continue
            active_exprs.append((active_g, _lower_id_target(tc.value, active_g)))
        if not active_exprs:
            raise ValueError(f"identifier reference has no active target under {effective_guard}: {node_id}")
        if len(active_exprs) == 1 or len({e.render() for _g, e in active_exprs}) == 1:
            return active_exprs[0][1]
        from alforce.cpp_ir.expressions import CppIifeExpr
        from alforce.cpp_ir.nodes import CppReturn
        from alforce.lowering.bound_guards import guarded_statements

        return CppIifeExpr(
            stmts=guarded_statements(
                program,
                _arena_id,
                effective_guard,
                [
                    (
                        g,
                        [
                            CppReturn(
                                value_expr=CppParenExpr(inner=e)
                                if is_lhs and isinstance(e, CppVariableRef)
                                else e
                            )
                        ],
                    )
                    for g, e in active_exprs
                ],
            ),
            return_type=CppNamedType(name="decltype(auto)") if is_lhs else None,
        )

    if tag == "Literal":
        lit_type = source_scalar_str(syntax, "lit_type").strip().upper()
        def _lower_lit_with_type(solved_t: TypeExpr | None) -> CppExpression:
            kw = _explicit_kind_width(solved_t)
            if lit_type in ("COMPLEX", "DOUBLE_COMPLEX"):
                comp_nodes = [
                    it.node_id for it in source_field(syntax, "value") if isinstance(it, SourceChild)
                ]
                assert len(comp_nodes) == 2
                r_expr = lower_bound_expr(program, comp_nodes[0], int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows, arena=arena, active_guard=active_guard)
                i_expr = lower_bound_expr(program, comp_nodes[1], int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows, arena=arena, active_guard=active_guard)
                w = kw if kw is not None else (8 if lit_type == "DOUBLE_COMPLEX" else real_width)
                return CppFunctionCall(
                    name=complex_ctor_for_kind(w),
                    args=[r_expr, i_expr],
                    is_intrinsic=True,
                )
            if kw is None:
                kind_syn = source_single_field(syntax, "kind_syntax")
                if (
                    isinstance(kind_syn, SourceLiteralKindSyntax)
                    and kind_syn.form is SourceLiteralKindForm.NUMERIC
                    and kind_syn.site is SourceLiteralKindSite.SUFFIX
                ):
                    kw = int(kind_syn.spelling[1:])
            val_item = source_single_field(syntax, "value")
            raw_val = val_item.value if isinstance(val_item, SourceScalarValue) else 0
            return _lower_literal_node(raw_val, lit_type, kw, real_width)

        et_gv_lit = program.expr_guarded_type(node_id)
        expr: CppExpression
        if et_gv_lit is not None and len(et_gv_lit.cases) > 1:
            arena_lit = _get_arena()
            eff_lit_g = eff_guard if active_guard is not None else et_gv_lit.domain
            live_lit = [
                (ag, c.value)
                for c in et_gv_lit.cases
                if arena_lit.satisfiable(ag := arena_lit.and_(eff_lit_g, c.guard)) is not Proof.NO
            ]
            if len(live_lit) > 1:
                arm_lit_exprs = [_lower_lit_with_type(val) for _ag, val in live_lit]
                if any(le != arm_lit_exprs[0] for le in arm_lit_exprs[1:]):
                    from alforce.cpp_ir.expressions import CppIifeExpr
                    from alforce.cpp_ir.nodes import CppReturn
                    from alforce.lowering.bound_guards import guarded_statements

                    body_lit = guarded_statements(
                        program,
                        arena_lit,
                        eff_lit_g,
                        [(ag, [CppReturn(value_expr=le)]) for (ag, _val), le in zip(live_lit, arm_lit_exprs)],
                    )
                    expr = CppIifeExpr(stmts=body_lit)
                else:
                    expr = arm_lit_exprs[0]
            else:
                expr = _lower_lit_with_type(live_lit[0][1] if live_lit else expr_type_in_domain(program, node_id))
        else:
            expr = _lower_lit_with_type(expr_type_in_domain(program, node_id))
        if source_scalar_bool(syntax, "parenthesized", False):
            return CppParenExpr(inner=expr)
        return expr

    if tag == "UnaryOp":
        call_plan = program.call_plan_for_node(node_id)
        if call_plan is not None:
            from alforce.lowering.bound_call import lower_bound_user_func_call
            sel_g = _get_arena().and_(call_plan.guard, active_guard) if active_guard is not None else None
            return lower_bound_user_func_call(
                program, _get_arena(), node_id, call_plan,
                int_width, real_width, local_vars, optional_bindings,
                _selected_guard=sel_g, non_ptr_shadows=non_ptr_shadows)
        op = source_scalar_str(syntax, "op").strip().upper()
        cpp_op = _UNARY_OP_MAP[op]
        op_field = source_single_field(syntax, "operand")
        operand_arms = _operand_field_arms(program, _get_arena(), op_field, eff_guard)

        def _lower_unary_body(
            eff_ag: GuardID | None,
            operand_id: NodeID | None = None,
        ) -> tuple[CppExpression, bool]:
            use_id = operand_id if operand_id is not None else operand_arms[0][1]
            inner = lower_bound_expr(
                program, use_id, int_width, real_width, local_vars,
                optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                arena=arena, active_guard=eff_ag,
            )
            if op == "+" and expr_rank_in_domain(program, use_id) > 0:
                return (CppParenExpr(inner=inner) if source_scalar_bool(syntax, "parenthesized", False) else inner), True
            folded_narrowed = False
            if op == "-" and expr_rank_in_domain(program, node_id) == 0:
                if isinstance(inner, CppLiteral) and inner.lit_type == "INTEGER" and inner.value.isdigit() and int(inner.value) <= 2147483647:
                    u_res: CppExpression = CppLiteral(value=f"-{inner.value}", lit_type="INTEGER")
                elif (
                    isinstance(inner, CppLiteral)
                    and inner.lit_type == "INTEGER"
                    and inner.explicit_type
                ):
                    u_res = CppUnaryOp(op=cpp_op, operand=inner)
                    for fn, limit in (("f2c_i1", 127), ("f2c_i2", 32767), ("f2c_i4", 2147483647)):
                        prefix = f"{fn}("
                        if inner.value.startswith(prefix) and inner.value.endswith(")"):
                            arg_s = inner.value[len(prefix):-1]
                            if arg_s.isdigit() and int(arg_s) <= limit:
                                u_res = CppLiteral(
                                    value=f"{fn}(-{arg_s})",
                                    lit_type="INTEGER",
                                    explicit_type=True,
                                )
                                folded_narrowed = True
                            break
                else:
                    u_res = CppUnaryOp(op=cpp_op, operand=inner)
            else:
                u_res = CppUnaryOp(op=cpp_op, operand=inner)
            return u_res, folded_narrowed

        if len(operand_arms) > 1:
            u_choice_arms: list[tuple[GuardID, CppExpression]] = []
            for ug, unode in operand_arms:
                if op == "+" and expr_rank_in_domain(program, unode) > 0:
                    uexpr, _ = _lower_unary_body(ug, unode)
                else:
                    uexpr, _fold = _lower_unary_body(ug, unode)
                    if source_scalar_bool(syntax, "parenthesized", False):
                        uexpr = CppParenExpr(inner=uexpr)
                u_choice_arms.append((ug, uexpr))
            if not u_choice_arms:
                raise ValueError(f"unary operand choice has no live arm under {eff_guard}")
            if all(e == u_choice_arms[0][1] for _g, e in u_choice_arms[1:]):
                return u_choice_arms[0][1]
            from alforce.cpp_ir.expressions import CppIifeExpr
            from alforce.cpp_ir.nodes import CppReturn
            from alforce.lowering.bound_guards import guarded_statements

            return CppIifeExpr(
                stmts=guarded_statements(
                    program, _get_arena(), eff_guard,
                    [(ug, [CppReturn(value_expr=uexpr)]) for ug, uexpr in u_choice_arms],
                ),
                return_type=CppNamedType(name="decltype(auto)") if is_lhs else None,
            )
        if op == "+" and expr_rank_in_domain(program, operand_arms[0][1]) > 0:
            res, _ = _lower_unary_body(active_guard)
            return res
        narrow_u = (
            _narrow_int_cases(
                program, node_id, int_width, _get_arena(),
                active_guard=eff_guard if active_guard is not None else None,
            )
            if op in ("+", "-") and expr_rank_in_domain(program, node_id) == 0
            else None
        )
        if narrow_u is not None:
            u_cases, u_domain = narrow_u
            if len(u_cases) == 1:
                res, folded_narrowed = _lower_unary_body(active_guard)
                kw0 = u_cases[0][1]
                if not folded_narrowed and kw0 in (1, 2):
                    res = CppStaticCast(target_type=default_int_type_name(kw0), inner=res)
            else:
                from alforce.cpp_ir.expressions import CppIifeExpr
                from alforce.cpp_ir.nodes import CppReturn, CppStatement
                from alforce.lowering.bound_guards import guarded_statements

                u_arms: list[tuple[GuardID, list[CppStatement]]] = []
                for cg, kw in u_cases:
                    arm_expr, arm_folded = _lower_unary_body(cg)
                    if kw in (1, 2) and not arm_folded:
                        arm_expr = CppStaticCast(target_type=default_int_type_name(kw), inner=arm_expr)
                    u_arms.append((cg, [CppReturn(value_expr=arm_expr)]))
                res = CppIifeExpr(stmts=guarded_statements(program, _get_arena(), u_domain, u_arms))
        else:
            res, _ = _lower_unary_body(active_guard)
        if source_scalar_bool(syntax, "parenthesized", False):
            return CppParenExpr(inner=res)
        return res

    if tag == "BinaryOp":
        call_plan = program.call_plan_for_node(node_id)
        if call_plan is not None:
            from alforce.lowering.bound_call import lower_bound_user_func_call
            sel_g = _get_arena().and_(call_plan.guard, active_guard) if active_guard is not None else None
            return lower_bound_user_func_call(
                program, _get_arena(), node_id, call_plan,
                int_width, real_width, local_vars, optional_bindings,
                _selected_guard=sel_g, non_ptr_shadows=non_ptr_shadows)
        op = source_scalar_str(syntax, "op").strip().upper()
        lc_field = source_single_field(syntax, "left")
        rc_field = source_single_field(syntax, "right")
        left_arms = _operand_field_arms(program, _get_arena(), lc_field, eff_guard)
        right_arms = _operand_field_arms(program, _get_arena(), rc_field, eff_guard)
        if not left_arms or not right_arms:
            raise ValueError(f"binary operator '{op}' has an operand with no live arm")
        lc = SourceChild(left_arms[0][1])
        rc = SourceChild(right_arms[0][1])

        def _active_type_for_op(nid_op: NodeID, eff_ag: GuardID | None) -> TypeExpr | None:
            t = expr_type_in_domain(program, nid_op)
            if t is not None or eff_ag is None:
                return t
            gv_t = program.expr_guarded_type(nid_op)
            if gv_t is None:
                return None
            ar_t = _get_arena()
            live_vals = {
                c.value for c in gv_t.cases
                if ar_t.satisfiable(ar_t.and_(eff_ag, c.guard)) is not Proof.NO
            }
            return next(iter(live_vals)) if len(live_vals) == 1 else None

        def _lower_binary_body(
            eff_ag: GuardID | None,
            left_id: NodeID | None = None,
            right_id: NodeID | None = None,
        ) -> CppExpression:
            lc_cur = SourceChild(left_id) if left_id is not None else lc
            rc_cur = SourceChild(right_id) if right_id is not None else rc
            left = lower_bound_expr(
                program, lc_cur.node_id, int_width, real_width, local_vars,
                optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                arena=arena, active_guard=eff_ag,
            )
            right = lower_bound_expr(
                program, rc_cur.node_id, int_width, real_width, local_vars,
                optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                arena=arena, active_guard=eff_ag,
            )
            if op == "//":
                if expr_rank_in_domain(program, node_id) > 0:
                    from alforce.abi.names import concat_arrays_fn_name
                    from alforce.lowering.bound_array import _materialize_section_if_needed
                    l_cat = _materialize_section_if_needed(
                        program, lc_cur.node_id, left, expr_rank_in_domain(program, lc_cur.node_id)
                    )
                    r_cat = _materialize_section_if_needed(
                        program, rc_cur.node_id, right, expr_rank_in_domain(program, rc_cur.node_id)
                    )
                    return CppFunctionCall(
                        name=concat_arrays_fn_name(),
                        args=[l_cat, r_cat],
                        is_intrinsic=True,
                    )
                folded = constant_fold_string_concat(left, right, "//")
                if folded is not None:
                    return folded

                def _is_single_char_expr(nid_c: NodeID, e_c: CppExpression) -> bool:
                    if isinstance(e_c, CppStaticCast) and e_c.target_type == "char":
                        return True
                    csyn = program.node(nid_c).syntax.source
                    csp = csyn.node_id.structural_path
                    if len(csp) > 1 and str(csp[1]) == "FunctionCall":
                        cname_c = (source_scalar_str(csyn, "name") or source_scalar_str(csyn, "base_name")).strip().upper()
                        if cname_c in ("CHAR", "ACHAR"):
                            return True
                    return False

                if _is_single_char_expr(lc_cur.node_id, left):
                    left = CppFunctionCall(name=char_value_fn_name(), args=[left], is_intrinsic=True)
                if _is_single_char_expr(rc_cur.node_id, right):
                    right = CppFunctionCall(name=char_value_fn_name(), args=[right], is_intrinsic=True)
                return CppBinaryOp(left=left, op=" + ", right=right)
            if op == "**":
                return CppFunctionCall(
                    name=runtime_name("pow"),
                    args=[left, right],
                    is_intrinsic=True,
                )
            if op in (".EQV.", ".NEQV."):
                if expr_rank_in_domain(program, node_id) > 0:
                    eqv_op = " == " if op == ".EQV." else " != "
                    return CppBinaryOp(left=left, op=eqv_op, right=right)
                bool_op = " == " if op == ".EQV." else " != "
                lhs_b = CppFunctionCall(name="bool", args=[left], is_intrinsic=True)
                rhs_b = CppFunctionCall(name="bool", args=[right], is_intrinsic=True)
                return CppBinaryOp(left=lhs_b, op=bool_op, right=rhs_b)
            lt_b = _active_type_for_op(lc_cur.node_id, eff_ag)
            rt_b = _active_type_for_op(rc_cur.node_id, eff_ag)
            if op in ("==", "/=", ".EQ.", ".NE."):
                lsyn = program.node(lc_cur.node_id).syntax.source
                rsyn = program.node(rc_cur.node_id).syntax.source
                l_lit_t = source_scalar_str(lsyn, "lit_type").strip().upper() if len(lsyn.node_id.structural_path) > 1 and str(lsyn.node_id.structural_path[1]) == "Literal" else ""
                r_lit_t = source_scalar_str(rsyn, "lit_type").strip().upper() if len(rsyn.node_id.structural_path) > 1 and str(rsyn.node_id.structural_path[1]) == "Literal" else ""
                l_is_h = l_lit_t in ("HOLLERITH", "CHARACTER", "STRING")
                r_is_h = r_lit_t in ("HOLLERITH", "CHARACTER", "STRING")

                def _hollerith_payload(syn_n: SourceNode, lit_t: str) -> str:
                    raw_hv = source_single_field(syn_n, "value")
                    raw_hs = raw_hv.value if isinstance(raw_hv, SourceScalarValue) and isinstance(raw_hv.value, str) else ""
                    if lit_t != "HOLLERITH" and len(raw_hs) >= 2 and raw_hs[0] == raw_hs[-1] and raw_hs[0] in ("'", '"'):
                        raw_hs = raw_hs[1:-1].replace(raw_hs[0] * 2, raw_hs[0])
                    return raw_hs

                if r_is_h and isinstance(lt_b, IntrinsicTypeExpr) and lt_b.category in (
                    IntrinsicCategory.INTEGER, IntrinsicCategory.REAL, IntrinsicCategory.LOGICAL
                ):
                    from alforce.cpp_ir.emitter import emit_type
                    tcpp = emit_type(type_expr_to_cpp(lt_b, int_width, real_width, program=program))
                    right = lower_hollerith_expr(_hollerith_payload(rsyn, r_lit_t), tcpp)
                elif l_is_h and isinstance(rt_b, IntrinsicTypeExpr) and rt_b.category in (
                    IntrinsicCategory.INTEGER, IntrinsicCategory.REAL, IntrinsicCategory.LOGICAL
                ):
                    from alforce.cpp_ir.emitter import emit_type
                    tcpp = emit_type(type_expr_to_cpp(rt_b, int_width, real_width, program=program))
                    left = lower_hollerith_expr(_hollerith_payload(lsyn, l_lit_t), tcpp)
            rel_suf = _STR_REL_SUFFIX.get(op)
            if (
                rel_suf is not None
                and expr_rank_in_domain(program, node_id) == 0
                and isinstance(lt_b, IntrinsicTypeExpr)
                and lt_b.category is IntrinsicCategory.CHARACTER
                and isinstance(rt_b, IntrinsicTypeExpr)
                and rt_b.category is IntrinsicCategory.CHARACTER
            ):
                def _single_char_substr(e: CppExpression) -> CppExpression | None:
                    if (
                        isinstance(e, CppSubstringRef)
                        and not e.is_char_array
                        and not e.address_mode
                        and e.step is None
                        and e.lo is not None
                        and e.hi is not None
                        and not e.single_char
                        and e.lo.render() == e.hi.render()
                    ):
                        return _dc_replace(e, single_char=True)
                    return None

                def _as_char_lit(e: CppExpression) -> CppExpression | None:
                    if not isinstance(e, CppStringLiteral):
                        return None
                    interior = e.interior()
                    if len(interior) == 1 and interior != "\\":
                        body = "\\'" if interior == "'" else interior
                        return CppLiteral(value=f"'{body}'", lit_type="CHARACTER")
                    if interior in ("\\\\", "\\'", '\\"', "\\n", "\\t", "\\r", "\\0"):
                        return CppLiteral(value=f"'{interior}'", lit_type="CHARACTER")
                    return None

                lsc = _single_char_substr(left)
                rsc = _single_char_substr(right)
                lcl = _as_char_lit(left)
                rcl = _as_char_lit(right)
                if lsc is not None and rsc is not None:
                    return CppBinaryOp(left=lsc, op=_BINARY_OP_MAP[op], right=rsc)
                if lsc is not None and rcl is not None:
                    return CppBinaryOp(left=lsc, op=_BINARY_OP_MAP[op], right=rcl)
                if lcl is not None and rsc is not None:
                    return CppBinaryOp(left=lcl, op=_BINARY_OP_MAP[op], right=rsc)
                if _is_unpadded_cpp_str_expr(left) and _is_unpadded_cpp_str_expr(right):
                    return CppFunctionCall(
                        name=runtime_name(f"STR_REL_{rel_suf.upper()}"),
                        args=[left, right],
                        is_intrinsic=True,
                    )
                return CppBinaryOp(left=left, op=_BINARY_OP_MAP[op], right=right)
            if (
                op in (".AND.", ".OR.")
                and expr_rank_in_domain(program, node_id) == 0
                and program.fortran_compiler != "ifort"
            ):
                _BOOL_CALL_NAMES = frozenset({
                    "bool",
                    "present_",
                    *(
                        runtime_name(k)
                        for k in (
                            "ALLOCATED",
                            "ASSOCIATED",
                            "PRESENT",
                            "ANY",
                            "ALL",
                            "ISNAN",
                            "IS_CONTIGUOUS",
                            "SAME_TYPE_AS",
                            "EXTENDS_TYPE_OF",
                            "STR_REL_EQ",
                            "STR_REL_NE",
                            "STR_REL_LT",
                            "STR_REL_LE",
                            "STR_REL_GT",
                            "STR_REL_GE",
                        )
                    ),
                })

                def _is_cpp_bool_expr(e: CppExpression) -> bool:
                    cur: CppExpression | None = e
                    while isinstance(cur, CppParenExpr):
                        cur = cur.inner
                    if cur is None:
                        return False
                    if isinstance(cur, CppLiteral):
                        return cur.value in ("true", "false")
                    if isinstance(cur, CppBinaryOp):
                        return cur.op.strip() in ("==", "!=", "<", "<=", ">", ">=", "&&", "||")
                    if isinstance(cur, CppUnaryOp):
                        return cur.op.strip() == "!"
                    if isinstance(cur, CppStaticCast):
                        return cur.target_type == "bool"
                    if isinstance(cur, CppFunctionCall):
                        return cur.name in _BOOL_CALL_NAMES
                    return False

                def _as_bool_sc(e: CppExpression) -> CppExpression:
                    if _is_cpp_bool_expr(e):
                        cur = e
                        while isinstance(cur, CppParenExpr):
                            inner_e = cur.inner
                            if inner_e is None:
                                break
                            if isinstance(inner_e, CppLiteral) and inner_e.value in ("true", "false"):
                                cur = inner_e
                            elif isinstance(inner_e, CppUnaryOp) and inner_e.op.strip() == "!":
                                cur = inner_e
                            elif isinstance(inner_e, CppBinaryOp) and inner_e.op.strip() in ("==", "!=", "<", "<=", ">", ">="):
                                cur = inner_e
                            else:
                                break
                        return cur
                    return CppStaticCast(target_type="bool", inner=e)
                left = _as_bool_sc(left)
                right = _as_bool_sc(right)
            return CppBinaryOp(left=left, op=_BINARY_OP_MAP[op], right=right)

        if len(left_arms) > 1 or len(right_arms) > 1:
            binary_choice_arms: list[tuple[GuardID, CppExpression]] = []
            for lg, lnid in left_arms:
                for rg, rnid in right_arms:
                    cg = _get_arena().and_(lg, rg)
                    if _get_arena().satisfiable(cg) is Proof.NO:
                        continue
                    cexpr = _lower_binary_body(cg, lnid, rnid)
                    if source_scalar_bool(syntax, "parenthesized", False):
                        cexpr = CppParenExpr(inner=cexpr)
                    binary_choice_arms.append((cg, cexpr))
            if not binary_choice_arms:
                raise ValueError(f"binary operator '{op}' has no live operand arm under {eff_guard}")
            if all(e == binary_choice_arms[0][1] for _g, e in binary_choice_arms[1:]):
                return binary_choice_arms[0][1]
            from alforce.cpp_ir.expressions import CppIifeExpr
            from alforce.cpp_ir.nodes import CppReturn
            from alforce.lowering.bound_guards import guarded_statements

            return CppIifeExpr(
                stmts=guarded_statements(
                    program, _get_arena(), eff_guard,
                    [(cg, [CppReturn(value_expr=cexpr)]) for cg, cexpr in binary_choice_arms],
                ),
                return_type=CppNamedType(name="decltype(auto)") if is_lhs else None,
            )
        narrow_b = (
            _narrow_int_cases(
                program, node_id, int_width, _get_arena(),
                active_guard=eff_guard if active_guard is not None else None,
            )
            if op in ("+", "-", "*", "/") and expr_rank_in_domain(program, node_id) == 0
            else None
        )
        if narrow_b is not None:
            b_cases, b_domain = narrow_b
            if len(b_cases) == 1:
                res_b = _lower_binary_body(active_guard, lc.node_id, rc.node_id)
                kw0_b = b_cases[0][1]
                if kw0_b in (1, 2):
                    res_b = CppStaticCast(target_type=default_int_type_name(kw0_b), inner=res_b)
            else:
                from alforce.cpp_ir.expressions import CppIifeExpr
                from alforce.cpp_ir.nodes import CppReturn, CppStatement
                from alforce.lowering.bound_guards import guarded_statements

                b_arms: list[tuple[GuardID, list[CppStatement]]] = [
                    (
                        cg,
                        [
                            CppReturn(
                                value_expr=(
                                    CppStaticCast(target_type=default_int_type_name(kw), inner=_lower_binary_body(cg, lc.node_id, rc.node_id))
                                    if kw in (1, 2)
                                    else _lower_binary_body(cg, lc.node_id, rc.node_id)
                                )
                            )
                        ],
                    )
                    for cg, kw in b_cases
                ]
                if all(a[1] == b_arms[0][1] for a in b_arms[1:]):
                    first_b_ret = b_arms[0][1][0]
                    assert isinstance(first_b_ret, CppReturn) and first_b_ret.value_expr is not None
                    res_b = first_b_ret.value_expr
                else:
                    res_b = CppIifeExpr(stmts=guarded_statements(program, _get_arena(), b_domain, b_arms))
        else:
            res_b = _lower_binary_body(active_guard, lc.node_id, rc.node_id)
        if source_scalar_bool(syntax, "parenthesized", False):
            return CppParenExpr(inner=res_b)
        return res_b

    if tag in ("MemberAccess", "MemberArrayRef"):
        return _lower_member_expr(
            program, node_id, syntax, tag, int_width, real_width,
            local_vars, is_lhs, optional_bindings, non_ptr_shadows,
            _get_arena, lower_bound_expr,
            active_guard=active_guard,
        )

    if tag == "FunctionCall":
        return _lower_func_call_expr(
            program, node_id, syntax, tag, int_width, real_width,
            local_vars, is_lhs, in_io_list, is_read_io, logical_io_tag,
            optional_bindings, non_ptr_shadows, _actuals_override,
            _result_type_override, _result_rank_override,
            _argument_type_overrides, _argument_rank_overrides,
            _get_arena, lower_bound_expr, lower_proc_target_expr,
            active_guard=active_guard,
        )

    raise ValueError(f"unsupported expression syntax in M2 bound lowering: {tag!r}")


def lower_proc_target_expr(
    program: BoundProgram,
    target_nid: object,
    int_width: int,
    real_width: int,
    *,
    local_vars: Mapping[str, str] | None = None,
    optional_bindings: OptionalBindings | None = None,
    non_ptr_shadows: frozenset[str] = frozenset(),
) -> CppExpression:
    """Lower the RHS target of a procedure pointer assignment, ASSOCIATED target, or initializer."""
    from alforce.abi.call_lowering import intrinsic_procedure_address, named_procedure_address
    from alforce.abi.calling import param_void_ptr_name
    from alforce.abi.names import proc_address_fn_name
    from alforce.cpp_ir.expressions import CppAddrOf, CppReinterpretCast
    from alforce.cpp_ir.nodes import CppParam
    from alforce.hir.semantic_plans import LinkageKind, ProcedurePlan
    from alforce.hir.semantic_values import NodeID, ReferenceID

    assert isinstance(target_nid, NodeID)
    val_node = program.node(target_nid)
    val_syn = val_node.syntax.source
    val_st = val_syn.node_id.structural_path
    val_tag = str(val_st[1]) if len(val_st) > 1 else ""
    if val_tag == "FunctionCall" and (
        source_scalar_str(val_syn, "name") or source_scalar_str(val_syn, "base_name")
    ).strip().upper() == "NULL":
        return CppLiteral(value="nullptr")
    if val_tag == "Identifier":
        raw_rname = (source_scalar_str(val_syn, "name") or source_scalar_str(val_syn, "base_name")).strip()
        r_eid: EntityID | None = None
        if isinstance(val_node.records, tuple):
            ref_id = next((r for r in val_node.records if isinstance(r, ReferenceID)), None)
            if ref_id is not None and program.reference(ref_id).targets.cases:
                r_eid = guarded_case_value(program.reference(ref_id).targets, val_node.source_guard, program.guard_arena())
        r_role = None
        if r_eid is not None and program.has_entity(r_eid):
            r_decls = program.entity(r_eid).declarations
            if r_decls and r_decls[0].role.cases:
                r_role = guarded_case_value(r_decls[0].role, val_node.source_guard, program.guard_arena())
        if r_role and r_role.pointer:
            return lower_bound_expr(
                program, target_nid, int_width, real_width,
                local_vars=local_vars or None,
                optional_bindings=optional_bindings,
                non_ptr_shadows=non_ptr_shadows,
            )
        if r_role and r_role.intrinsic:
            intr_e = intrinsic_procedure_address(raw_rname, int_width, real_width, len_by_value=True)
            if intr_e is not None:
                return intr_e
        if r_role and r_role.dummy and r_eid is not None:
            r_np = program.single_name_for(r_eid)
            return CppVariableRef(name=param_void_ptr_name(CppParam(name=r_np.emitted_name, cpp_name=r_np.emitted_name)))
        matched_pplan: ProcedurePlan | None = None
        for _, op in program.operations:
            if not isinstance(op, ProcedurePlan):
                continue
            if r_eid is not None and op.procedure == r_eid:
                matched_pplan = op
                break
            if r_eid is None and program.has_entity(op.procedure):
                if program.single_name_for(op.procedure).emitted_name.lower() == raw_rname.lower() or (
                    op.fixed_abi_name.rstrip("_").lower() == raw_rname.lower()
                ):
                    matched_pplan = op
                    break
        if matched_pplan is None:
            for _, op in program.operations:
                if (
                    isinstance(op, ProcedurePlan)
                    and op.linkage is LinkageKind.BIND_C
                    and op.fixed_abi_name.lower() == raw_rname.lower()
                ):
                    matched_pplan = op
                    break
        if matched_pplan is not None:
            if matched_pplan.linkage is LinkageKind.INTERNAL:
                p_np = program.single_name_for(matched_pplan.procedure)
                return CppFunctionCall(
                    name=proc_address_fn_name(),
                    args=[CppVariableRef(name=p_np.emitted_name)],
                    is_intrinsic=True,
                )
            if matched_pplan.linkage is LinkageKind.BIND_C:
                return CppReinterpretCast(
                    target_type="void*",
                    inner=CppAddrOf(inner=CppVariableRef(name=matched_pplan.fixed_abi_name)),
                )
            if matched_pplan.module_name:
                proc_raw = source_scalar_str(
                    program.node(matched_pplan.procedure.declaration_node).syntax.source, "name"
                ).strip().lower() or raw_rname.lower()
                return named_procedure_address(proc_raw, matched_pplan.module_name)
            return CppReinterpretCast(
                target_type="void*",
                inner=CppAddrOf(inner=CppVariableRef(name=matched_pplan.fixed_abi_name)),
            )
        if raw_rname.upper() in ("ABS", "IABS", "DABS", "SIN", "COS", "TAN", "EXP", "SQRT", "LOG"):
            intr_fallback = intrinsic_procedure_address(raw_rname, int_width, real_width, len_by_value=True)
            if intr_fallback is not None:
                return intr_fallback
        r_np_fb = program.single_name_for(r_eid) if r_eid is not None and program.has_entity(r_eid) else None
        return named_procedure_address(raw_rname, r_np_fb.module_name if r_np_fb is not None else "")
    return lower_bound_expr(
        program, target_nid, int_width, real_width,
        local_vars=local_vars or None,
        optional_bindings=optional_bindings,
        non_ptr_shadows=non_ptr_shadows,
    )
