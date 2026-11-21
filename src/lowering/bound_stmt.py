"""Post-seal statement and declaration lowering from BoundProgram to CppIR."""

from __future__ import annotations

from src.abi.names import (
    default_int_type_name,
    default_logical_type_name,
    default_real_type_name,
)
from src.cpp_ir.cpp_types import CppFundamentalType
from src.cpp_ir.expressions import CppBinaryOp, CppExpression, CppFunctionCall
from src.cpp_ir.nodes import (
    CppExprStmt,
    CppPreprocDirective,
    CppStatement,
    CppVarDecl,
    CppWriteStmt,
)
from src.hir.bound_program import BoundProgram
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_builder import (
    UnsupportedConstructError,
    source_field,
    source_scalar_str,
    source_single_field,
)
from src.hir.semantic_plans import Initializer, NoInitializer
from src.hir.semantic_values import (
    EntityID,
    ExplicitKind,
    GuardID,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    OriginID,
    PlanID,
    TypeExpr,
)
from src.hir.source_model import ArmID, SourceChild
from src.intrinsics import runtime_name
from src.lowering.bound_expr import lower_bound_expr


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


def _type_expr_to_cpp(type_expr: TypeExpr, int_width: int, real_width: int) -> CppFundamentalType:
    if not isinstance(type_expr, IntrinsicTypeExpr):
        raise ValueError(f"unsupported TypeExpr in M2 bound lowering: {type_expr!r}")
    kw = (
        type_expr.kind.expression.value
        if isinstance(type_expr.kind, ExplicitKind)
        and isinstance(type_expr.kind.expression, IntegerLiteral)
        else 0
    )
    if type_expr.category is IntrinsicCategory.INTEGER:
        w = kw if kw > 0 else int_width
        return CppFundamentalType(name=default_int_type_name(w), size=w)
    if type_expr.category is IntrinsicCategory.REAL:
        w = kw if kw > 0 else real_width
        return CppFundamentalType(name=default_real_type_name(w), size=w)
    w = kw if kw > 0 else int_width
    return CppFundamentalType(name=default_logical_type_name(w), size=w)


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


def _lower_declaration(
    program: BoundProgram,
    arena: GuardArena,
    decl_node_id: NodeID,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
) -> list[CppStatement]:
    decl_node = program.node(decl_node_id)
    syntax = decl_node.syntax.source
    var_type = source_scalar_str(syntax, "var_type").strip().upper()
    if var_type == "IMPLICIT":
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
        emitted_entities.add(eid)
        entity = program.entity(eid)
        bdecl = entity.declarations[0]
        emitted_name = program.names_for(eid)[0].emitted_name
        var_guard = var_bnode.source_guard

        active_cases = [
            c for c in bdecl.type.cases
            if arena.satisfiable(arena.and_(var_guard, c.guard)) is not Proof.NO
        ]
        cpp_types = [_type_expr_to_cpp(c.value, int_width, real_width) for c in active_cases]
        distinct_type_names = {t.name for t in cpp_types}

        is_param = any(
            c.value.parameter
            for c in bdecl.role.cases
            if arena.satisfiable(arena.and_(var_guard, c.guard)) is not Proof.NO
        )
        init_expr: CppExpression | None = None
        for ic in bdecl.initializer.cases:
            if (
                isinstance(ic.value, Initializer)
                and ic.value.source_nodes
                and arena.satisfiable(arena.and_(var_guard, ic.guard)) is not Proof.NO
            ):
                init_expr = lower_bound_expr(
                    program, ic.value.source_nodes[0], int_width, real_width
                )
                break

        if len(distinct_type_names) <= 1:
            stmts.append(
                CppVarDecl(
                    name=emitted_name,
                    type=cpp_types[0],
                    init_expr=init_expr,
                    is_constexpr=is_param,
                )
            )
            continue

        group = _matching_conditional_group(
            program, arena, tuple(c.guard for c in active_cases)
        )
        if group is not None:
            origin, arms = group
            for arm_id, arm_guard in arms:
                matched_type = next(
                    _type_expr_to_cpp(c.value, int_width, real_width)
                    for c in active_cases
                    if arena.equivalent(c.guard, arm_guard) is Proof.YES
                )
                stmts.append(CppPreprocDirective(text=program.arm_directive(arm_id)))
                stmts.append(
                    CppVarDecl(
                        name=emitted_name,
                        type=matched_type,
                        init_expr=init_expr,
                        is_constexpr=is_param,
                    )
                )
            stmts.append(CppPreprocDirective(text=program.end_directive(origin)))
        else:
            group_cover = _matching_conditional_group_cover(
                program, arena, tuple(c.guard for c in active_cases)
            )
            if group_cover is None:
                raise UnsupportedConstructError(
                    "R2",
                    "guarded declaration types do not map to source conditional groups",
                    node_id=decl_node_id,
                )
            case_types = [
                _type_expr_to_cpp(c.value, int_width, real_width)
                for c in active_cases
            ]

            def emit_type_cases(
                group_index: int, case_indices: tuple[int, ...]
            ) -> list[CppStatement]:
                if not case_indices:
                    return []
                if group_index == len(group_cover):
                    leaf_types = {case_types[index].name for index in case_indices}
                    if len(leaf_types) != 1:
                        raise UnsupportedConstructError(
                            "R2",
                            "source group product leaves overlapping declaration types",
                            node_id=decl_node_id,
                        )
                    return [CppVarDecl(
                        name=emitted_name,
                        type=case_types[case_indices[0]],
                        init_expr=init_expr,
                        is_constexpr=is_param,
                    )]

                origin, arms, selected_arm_ids = group_cover[group_index]
                result: list[CppStatement] = []
                for arm_id, _arm_guard in arms:
                    result.append(CppPreprocDirective(
                        text=program.arm_directive(arm_id)))
                    arm_cases = tuple(
                        index for index in case_indices
                        if selected_arm_ids[index] == arm_id
                    )
                    result.extend(emit_type_cases(group_index + 1, arm_cases))
                result.append(CppPreprocDirective(
                    text=program.end_directive(origin)))
                return result

            stmts.extend(emit_type_cases(0, tuple(range(len(active_cases)))))
    return stmts


def lower_bound_implicit_decls(
    program: BoundProgram,
    unit_node_id: NodeID,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
) -> list[CppStatement]:
    """Emit CppVarDecls for implicit scalar entities not covered by an explicit Declaration."""
    _ = unit_node_id
    stmts: list[CppStatement] = []
    for entity in program.entities:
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
        cpp_t = _type_expr_to_cpp(bdecl.type.cases[0].value, int_width, real_width)
        emitted_name = program.names_for(eid)[0].emitted_name
        stmts.append(CppVarDecl(name=emitted_name, type=cpp_t))
    return stmts


def lower_bound_stmt(
    program: BoundProgram,
    arena: GuardArena,
    node_id: NodeID,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
) -> list[CppStatement]:
    """Lower one sealed BoundNode declaration or executable statement to CppStatements."""
    bnode = program.node(node_id)
    syntax = bnode.syntax.source
    st = syntax.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""

    if tag == "Declaration":
        return _lower_declaration(
            program, arena, node_id, int_width, real_width, emitted_entities
        )

    if tag == "Assignment":
        tgt = source_single_field(syntax, "target")
        val = source_single_field(syntax, "value")
        assert isinstance(tgt, SourceChild) and isinstance(val, SourceChild)
        lhs = lower_bound_expr(program, tgt.node_id, int_width, real_width)
        rhs = lower_bound_expr(program, val.node_id, int_width, real_width)
        return [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]

    if tag == "IoStatement":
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
        item_exprs = [
            lower_bound_expr(program, item.node_id, int_width, real_width)
            for item in source_field(syntax, "io_list")
            if isinstance(item, SourceChild)
        ]
        return [
            CppWriteStmt(
                unit=cpp_unit,
                fmt=cpp_fmt,
                items=item_exprs,
                int_width=int_width,
                real_width=real_width,
                namelist_items=[],
            )
        ]

    if tag == "Stop":
        stop_code = source_single_field(syntax, "message")
        if not isinstance(stop_code, SourceChild):
            stop_code = source_single_field(syntax, "code_expr")
        args = (
            [lower_bound_expr(program, stop_code.node_id, int_width, real_width)]
            if isinstance(stop_code, SourceChild)
            else []
        )
        return [CppExprStmt(expr_obj=CppFunctionCall(
            name=runtime_name("stop"), args=args))]

    raise ValueError(f"unsupported statement in M2 bound lowering: {tag!r}")
