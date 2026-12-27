"""Emit independent guarded CppIR choices from sealed source guard domains."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TypeVar

from alforce.cpp_ir.cpp_types import CppFundamentalType, CppType
from alforce.cpp_ir.expressions import CppExpression, CppPreprocessorArgArm, CppPreprocessorArgChoice
from alforce.cpp_ir.nodes import (CppFunction, CppParam, CppPreprocessorArm, CppPreprocessorChoice,
                              CppPreprocessorFunctionArm, CppPreprocessorParamArm, CppStatement,
                              CppStructBinding, CppStructMember)
from alforce.hir.bound_program import BoundProgram
from alforce.hir.guards import GuardArena, Proof, select_guarded_case
from alforce.hir.semantic_plans import NoShape, ShapeSpec, ShapeState
from alforce.hir.semantic_values import (
    DerivedTypeExpr,
    GuardedValue,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    OriginID,
    SemanticConstValue,
    TypeExpr,
)

_T = TypeVar("_T")


def _active_cases(arena: GuardArena, domain: GuardID, cases: Sequence[tuple[GuardID, _T]]) -> list[tuple[GuardID, _T]]:
    return [(guard, value) for guard, value in cases if arena.satisfiable(arena.and_(domain, guard)) is not Proof.NO]


def _coalesce_cases(arena: GuardArena, domain: GuardID, cases: Sequence[tuple[GuardID, _T]]) -> list[tuple[GuardID, _T]]:
    """Merge active (guard, value) pairs that share identical values."""
    active = _active_cases(arena, domain, cases)
    if len(active) <= 1:
        return active
    groups: list[tuple[list[GuardID], _T]] = []
    for guard, value in active:
        for gs, gv in groups:
            if type(gv) is type(value) and gv == value:
                gs.append(guard)
                break
        else:
            groups.append(([guard], value))
    if len(groups) == len(active):
        return active
    return [(gs[0] if len(gs) == 1 else arena.or_(*gs), value) for gs, value in groups]


def _uniform(arena: GuardArena, domain: GuardID, cases: Sequence[tuple[GuardID, _T]]) -> tuple[bool, _T | None]:
    active = _active_cases(arena, domain, cases)
    if not active:
        return False, None
    first = active[0][1]
    if all(value == first for _, value in active) and arena.implies(domain, arena.or_(*(guard for guard, _ in active))) is Proof.YES:
        return True, first
    return False, None


def _split(program: BoundProgram, arena: GuardArena, domain: GuardID,
           cases: Sequence[tuple[GuardID, _T]], visited: frozenset[OriginID]
           ) -> tuple[OriginID, list[tuple[str, GuardID]]]:
    for origin, arms in program.conditional_groups:
        if origin in visited or arena.implies(domain, arena.or_(*(guard for _, guard in arms))) is not Proof.YES:
            continue
        active_arms = [(program.arm_directive(arm), arena.and_(domain, guard)) for arm, guard in arms]
        signatures = [tuple(index for index, (guard, _) in enumerate(cases)
                            if arena.satisfiable(arena.and_(active, guard)) is not Proof.NO)
                      for _, active in active_arms if arena.satisfiable(active) is not Proof.NO]
        if len(set(signatures)) > 1:
            return origin, active_arms
    for origin, arms in program.conditional_groups:
        if origin in visited:
            continue
        covered = arena.or_(*(guard for _, guard in arms))
        remainder = arena.and_(domain, arena.not_(covered))
        if arena.satisfiable(remainder) is Proof.NO:
            continue
        active_arms = [(program.arm_directive(arm), arena.and_(domain, guard)) for arm, guard in arms]
        if any(d.strip().startswith("#else") for d, _ in active_arms):
            continue
        active_arms.append(("#else", remainder))
        signatures = [tuple(index for index, (guard, _) in enumerate(cases)
                            if arena.satisfiable(arena.and_(active, guard)) is not Proof.NO)
                      for _, active in active_arms if arena.satisfiable(active) is not Proof.NO]
        if len(set(signatures)) > 1:
            return origin, active_arms
    for origin, arms in program.conditional_groups:
        if origin in visited or arena.implies(domain, arena.or_(*(guard for _, guard in arms))) is not Proof.YES:
            continue
        active_arms = [(program.arm_directive(arm), arena.and_(domain, guard)) for arm, guard in arms]
        if sum(1 for _, active in active_arms if arena.satisfiable(active) is not Proof.NO) > 1:
            return origin, active_arms
    raise ValueError("guarded CppIR cases cannot be represented by source conditional groups")


def guarded_statements(program: BoundProgram, arena: GuardArena, domain: GuardID,
                       cases: Sequence[tuple[GuardID, list[CppStatement]]],
                       visited: frozenset[OriginID] = frozenset()) -> list[CppStatement]:
    if not visited:
        cases = _coalesce_cases(arena, domain, cases)
    uniform, value = _uniform(arena, domain, cases)
    if uniform:
        return list(value) if value else []
    if not _active_cases(arena, domain, cases):
        return []
    origin, arms = _split(program, arena, domain, cases, visited)
    result = [CppPreprocessorArm(directive,
              guarded_statements(program, arena, branch, cases, visited | {origin})
              if arena.satisfiable(branch) is not Proof.NO else [],
              condition=branch.expression_key) for directive, branch in arms]
    if all(not arm.body for arm in result):
        return []
    return [CppPreprocessorChoice(arms=result, end_directive=program.end_directive(origin))]


def guarded_parameter(program: BoundProgram, arena: GuardArena, domain: GuardID,
                      cases: Sequence[tuple[GuardID, CppParam | None]],
                      visited: frozenset[OriginID] = frozenset()) -> CppParam | None:
    if not visited:
        cases = _coalesce_cases(arena, domain, cases)
    uniform, value = _uniform(arena, domain, cases)
    if uniform:
        return value
    if not _active_cases(arena, domain, cases):
        return None
    origin, arms = _split(program, arena, domain, cases, visited)
    result = [CppPreprocessorParamArm(directive,
              guarded_parameter(program, arena, branch, cases, visited | {origin})
              if arena.satisfiable(branch) is not Proof.NO else None) for directive, branch in arms]
    return CppParam(type=CppFundamentalType("void", 0), is_void_ptr=False,
                    guard_arms=result, guard_end_directive=program.end_directive(origin))


def _param_has_missing_arm(param: CppParam | None) -> bool:
    if param is None:
        return True
    if not param.guard_arms:
        return False
    return any(_param_has_missing_arm(arm.param) for arm in param.guard_arms)


def guard_function_if_partial_return(
    program: BoundProgram,
    arena: GuardArena,
    domain: GuardID,
    fn: CppFunction,
    return_cases: Sequence[tuple[GuardID, CppType]],
) -> CppFunction:
    """Wrap *fn* in ``guarded_function`` when its guarded return type omits an arm.

    A present C++ function cannot omit its return type under a preprocessor
    guard (enforced by ``_emit_stmts._render_guarded_return_type``). When an
    invalid subdomain (e.g. an unsupported imported kind) removes the return
    type on one arm, the function itself is absent on that arm and emitted
    only across the valid return-type arms.
    """
    if fn.guarded_return_type is None or not _param_has_missing_arm(fn.guarded_return_type):
        return fn
    from dataclasses import replace as _dc_replace

    fn_cases: list[tuple[GuardID, CppFunction | None]] = [
        (g, _dc_replace(fn, return_type=typ, guarded_return_type=None))
        for g, typ in return_cases
    ]
    wrapped = guarded_function(program, arena, domain, fn_cases)
    return wrapped if wrapped is not None else fn


def guarded_function(program: BoundProgram, arena: GuardArena, domain: GuardID,
                     cases: Sequence[tuple[GuardID, CppFunction | None]],
                     visited: frozenset[OriginID] = frozenset()) -> CppFunction | None:
    if not visited:
        cases = _coalesce_cases(arena, domain, cases)
    uniform, value = _uniform(arena, domain, cases)
    if uniform:
        return value
    active = _active_cases(arena, domain, cases)
    if not active:
        return None
    origin, arms = _split(program, arena, domain, cases, visited)
    template = next((value for _, value in active if value is not None), None)
    if template is None:
        return None
    return CppFunction(name=template.name, is_program=template.is_program,
        module_name=template.module_name, is_bind_c=template.is_bind_c,
        source_file=template.source_file, source_unit=template.source_unit,
        guard_arms=[CppPreprocessorFunctionArm(directive,
            guarded_function(program, arena, branch, cases, visited | {origin})
            if arena.satisfiable(branch) is not Proof.NO else None) for directive, branch in arms],
        guard_end_directive=program.end_directive(origin))


def guarded_argument(program: BoundProgram, arena: GuardArena, domain: GuardID,
                     cases: Sequence[tuple[GuardID, CppExpression | None]],
                     visited: frozenset[OriginID] = frozenset()) -> CppExpression | None:
    if not visited:
        cases = _coalesce_cases(arena, domain, cases)
    uniform, value = _uniform(arena, domain, cases)
    if uniform:
        return value
    if not _active_cases(arena, domain, cases):
        return None
    origin, arms = _split(program, arena, domain, cases, visited)
    result = [CppPreprocessorArgArm(directive,
              guarded_argument(program, arena, branch, cases, visited | {origin})
              if arena.satisfiable(branch) is not Proof.NO else None) for directive, branch in arms]
    if all(arm.expr is None for arm in result):
        return None
    return CppPreprocessorArgChoice(arms=result, end_directive=program.end_directive(origin))


def shape_state_rank(
    shape: ShapeState,
    guard: GuardID | None = None,
    arena: GuardArena | None = None,
) -> int:
    """Return the scalar/array rank for *shape*, resolving guarded ranks when needed."""
    if isinstance(shape, NoShape):
        return 0
    if isinstance(shape, ShapeSpec):
        if guard is not None and arena is not None:
            return select_guarded_case(shape.rank, guard, arena)
        vals = {case.value for case in shape.rank.cases}
        if len(vals) == 1:
            return next(iter(vals))
        raise ValueError("ambiguous guarded ShapeSpec rank without active guard")
    return 0


def expr_type_in_domain(
    program: BoundProgram,
    node_id: NodeID,
    guard: GuardID | None = None,
    arena: GuardArena | None = None,
) -> TypeExpr | None:
    """Read the guarded TypeExpr for *node_id* (exact under *guard* or uniform across arms)."""
    gv = program.expr_guarded_type(node_id)
    if gv is None or not gv.cases:
        return None
    if guard is not None and arena is not None:
        return select_guarded_case(gv, guard, arena)
    vals = {case.value for case in gv.cases}
    if len(vals) == 1:
        return next(iter(vals))
    return None


def expr_is_character_in_domain(
    program: BoundProgram,
    node_id: NodeID,
    guard: GuardID | None = None,
    arena: GuardArena | None = None,
) -> bool:
    """True if every active guarded TypeExpr case for *node_id* is CHARACTER."""
    gv = program.expr_guarded_type(node_id)
    if gv is None or not gv.cases:
        return False
    if guard is not None and arena is not None:
        active = [
            case.value
            for case in gv.cases
            if arena.satisfiable(arena.and_(guard, case.guard)) is not Proof.NO
        ]
    else:
        active = [case.value for case in gv.cases]
    return bool(active) and all(
        isinstance(t, IntrinsicTypeExpr) and t.category is IntrinsicCategory.CHARACTER
        for t in active
    )


def expr_rank_in_domain(
    program: BoundProgram,
    node_id: NodeID,
    guard: GuardID | None = None,
    arena: GuardArena | None = None,
) -> int:
    """Read the guarded rank for *node_id* from expr_guarded_shapes."""
    gv = program.expr_guarded_shape(node_id)
    if gv is None or not gv.cases:
        return 0
    if guard is not None and arena is not None:
        shape = select_guarded_case(gv, guard, arena)
        return shape_state_rank(shape, guard, arena)
    ranks = {shape_state_rank(case.value) for case in gv.cases}
    if len(ranks) == 1:
        return next(iter(ranks))
    return 0


def expr_const_in_domain(
    program: BoundProgram,
    node_id: NodeID,
    guard: GuardID | None = None,
    arena: GuardArena | None = None,
) -> SemanticConstValue | None:
    """Read the guarded SemanticConstValue for *node_id* from expr_guarded_constants."""
    gv = program.expr_guarded_constant(node_id)
    if gv is None or not gv.cases:
        return None
    if guard is not None and arena is not None:
        return select_guarded_case(gv, guard, arena)
    vals = {case.value for case in gv.cases}
    if len(vals) == 1:
        return next(iter(vals))
    return None


def _type_category_key(t: TypeExpr) -> tuple[object, ...]:
    if isinstance(t, IntrinsicTypeExpr):
        return (IntrinsicTypeExpr, t.category)
    if isinstance(t, DerivedTypeExpr):
        return (DerivedTypeExpr, t.type_id, t.polymorphic)
    return (type(t),)


def uniform_guarded_value(gv: GuardedValue[_T]) -> _T:
    """Return the single guard-independent value of *gv*, or raise ValueError if multi-arm."""
    it = iter(gv.cases)
    first = next(it).value
    if all(case.value == first for case in it):
        return first
    raise ValueError(f"ambiguous multi-arm GuardedValue with {len(gv.cases)} cases")


def uniform_guarded_value_or_none(gv: GuardedValue[_T]) -> _T | None:
    """Return the single guard-independent value of *gv*, or None if empty."""
    if not gv.cases:
        return None
    return uniform_guarded_value(gv)


def guarded_case_value(
    gv: GuardedValue[_T],
    guard: GuardID,
    arena: GuardArena,
) -> _T:
    """Return the unique active case value of *gv* under *guard* in *arena*."""
    return select_guarded_case(gv, guard, arena)


def guarded_case_value_or_none(
    gv: GuardedValue[_T],
    guard: GuardID,
    arena: GuardArena,
) -> _T | None:
    """Return the unique active case value of *gv* under *guard*, or None if empty."""
    if not gv.cases:
        return None
    return select_guarded_case(gv, guard, arena)


def guarded_comp_type_or_none(
    gv: GuardedValue[TypeExpr],
    guard: GuardID | None,
    arena: GuardArena,
) -> TypeExpr | None:
    """Return the active TypeExpr for a component, checking structural consistency across kind variants."""
    if not gv.cases:
        return None
    if guard is not None:
        active = [
            c.value for c in gv.cases
            if arena.satisfiable(arena.and_(c.guard, guard)) is not Proof.NO
        ]
    else:
        active = [c.value for c in gv.cases]
    if not active:
        return None
    unique_vals = list(dict.fromkeys(active))
    if len(unique_vals) == 1:
        return unique_vals[0]
    keys = {_type_category_key(t) for t in unique_vals}
    if len(keys) > 1:
        raise ValueError(f"conflicting component TypeExpr categories: {unique_vals!r}")
    return min(unique_vals, key=repr)


def guarded_struct_members(
    program: BoundProgram,
    arena: GuardArena,
    domain: GuardID,
    cases: Sequence[tuple[GuardID, list[CppStructMember]]],
    visited: frozenset[OriginID] = frozenset(),
) -> list[CppStructMember]:
    if not visited:
        cases = _coalesce_cases(arena, domain, cases)
    uniform, value = _uniform(arena, domain, cases)
    if uniform:
        return list(value) if value else []
    if not _active_cases(arena, domain, cases):
        return []
    origin, arms = _split(program, arena, domain, cases, visited)
    arm_pairs = [
        (
            directive,
            guarded_struct_members(program, arena, branch, cases, visited | {origin})
            if arena.satisfiable(branch) is not Proof.NO
            else [],
        )
        for directive, branch in arms
    ]
    if all(not body for _, body in arm_pairs):
        return []
    return [CppStructMember(guarded_arms=arm_pairs)]


def guarded_struct_bindings(
    program: BoundProgram,
    arena: GuardArena,
    domain: GuardID,
    cases: Sequence[tuple[GuardID, list[CppStructBinding]]],
    visited: frozenset[OriginID] = frozenset(),
) -> list[CppStructBinding]:
    if not visited:
        cases = _coalesce_cases(arena, domain, cases)
    uniform, value = _uniform(arena, domain, cases)
    if uniform:
        return list(value) if value else []
    if not _active_cases(arena, domain, cases):
        return []
    origin, arms = _split(program, arena, domain, cases, visited)
    arm_pairs = [
        (
            directive,
            guarded_struct_bindings(program, arena, branch, cases, visited | {origin})
            if arena.satisfiable(branch) is not Proof.NO
            else [],
        )
        for directive, branch in arms
    ]
    if all(not body for _, body in arm_pairs):
        return []
    return [CppStructBinding(guarded_arms=arm_pairs)]
