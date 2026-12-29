"""F2018 7.5.6.2-7.5.6.3 finalization and INTENT(OUT) reset lowering for Path A."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Callable, Iterator

from alforce.abi.names import (
    elem_extent_of_fn_name,
    elem_ptr_of_fn_name,
    elem_stride_of_fn_name,
    poly_finalize_fn_name,
    poly_reset_default_fn_name,
)
from alforce.abi.target import DEFAULT_TARGET
from alforce.cpp_ir.cpp_types import CppFundamentalType, CppPointerType, CppReferenceType
from alforce.cpp_ir.emitter import emit_type
from alforce.cpp_ir.expressions import (
    CppBinaryOp,
    CppConditional,
    CppExpression,
    CppF2CArg,
    CppFunctionCall,
    CppInitializerList,
    CppLiteral,
    CppMemberAccess,
    CppMethodCall,
    CppParenExpr,
    CppStaticCast,
    CppUnaryOp,
    CppVariableRef,
)
from alforce.cpp_ir.nodes import (
    CppExprStmt,
    CppFor,
    CppIf,
    CppPreprocessorArm,
    CppPreprocessorChoice,
    CppStatement,
    CppVarDecl,
)
from alforce.hir.bound_program import BoundProgram
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import source_scalar_str
from alforce.hir.semantic_plans import (
    Initializer,
    LinkageKind,
    NoShape,
    ProcedurePlan,
    ShapeForm,
    ShapeSpec,
    ShapeState,
    StorageLifetime,
    TypeComponent,
    TypeLayout,
)
from alforce.hir.semantic_values import (
    DerivedTypeExpr,
    EntityID,
    GuardedValue,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    Role,
    ScopeID,
    TypeExpr,
    TypeID,
    UnlimitedPolymorphicTypeExpr,
)
from alforce.intrinsics import runtime_name
from alforce.lowering.bound_array import type_expr_to_cpp
from alforce.lowering.bound_guards import (
    guarded_case_value_or_none,
    guarded_statements,
    uniform_guarded_value,
)
from alforce.type_mapping import fortran_descriptor_type_name


@dataclass
class StmtResultTempScope:
    """Collects nonpointer finalizable function-result temporaries for one statement."""

    pre_stmts: list[CppStatement] = field(default_factory=list)
    post_stmts: list[CppStatement] = field(default_factory=list)
    counter: list[int] = field(default_factory=lambda: [0])


_STMT_TEMP_SCOPE: ContextVar[StmtResultTempScope | None] = ContextVar(
    "_ba_stmt_result_temp_scope", default=None
)


@contextmanager
def stmt_result_temp_scope(
    active: bool = True,
    counter: list[int] | None = None,
) -> Iterator[StmtResultTempScope | None]:
    """Push a per-statement capture scope for finalizable function result temporaries."""
    if not active:
        token = _STMT_TEMP_SCOPE.set(None)
        try:
            yield None
        finally:
            _STMT_TEMP_SCOPE.reset(token)
        return
    scope = StmtResultTempScope(counter=counter if counter is not None else [0])
    token = _STMT_TEMP_SCOPE.set(scope)
    try:
        yield scope
    finally:
        _STMT_TEMP_SCOPE.reset(token)


def current_stmt_result_temp_scope() -> StmtResultTempScope | None:
    """Return the active statement result-temporary capture scope, if any."""
    return _STMT_TEMP_SCOPE.get()


def capture_finalizable_result_temp(
    program: BoundProgram,
    expr: CppExpression,
    type_expr: TypeExpr,
    rank: int,
    *,
    is_alloc: bool = False,
    is_pointer: bool = False,
    is_poly: bool = False,
    guard: GuardID | None = None,
    int_width: int = 4,
    real_width: int = 4,
) -> CppExpression:
    """If inside a statement result scope and *type_expr* needs F2018 7.5.6.3(5)
    finalization, capture *expr* into a statement temporary and schedule cleanup."""
    scope = _STMT_TEMP_SCOPE.get()
    if scope is None or is_pointer:
        return expr
    poly_flag = (
        is_poly
        or isinstance(type_expr, UnlimitedPolymorphicTypeExpr)
        or (isinstance(type_expr, DerivedTypeExpr) and type_expr.polymorphic)
    )
    needs_fin = (
        poly_flag
        or (is_alloc and rank > 0)
        or (
            isinstance(type_expr, DerivedTypeExpr)
            and (
                is_finalizable_type(program, type_expr.type_id)
                or (is_alloc and has_alloc_or_finalizable_subcomp(program, type_expr.type_id))
            )
        )
    )
    if not needs_fin:
        return expr
    scope.counter[0] += 1
    tname = f"_f2c_fin_res_{scope.counter[0]}"
    scope.pre_stmts.append(
        CppVarDecl(name=tname, type=CppFundamentalType("auto", 0), init_expr=expr)
    )
    tref = CppVariableRef(name=tname)
    fin_stmts = emit_finalize_object(
        program,
        tref,
        type_expr,
        rank,
        is_alloc=is_alloc,
        is_poly=poly_flag,
        expr_is_abi_desc=False,
        expr_is_poly_scalar_desc=(rank == 0 and poly_flag),
        guard=guard,
        int_width=int_width,
        real_width=real_width,
        counter=scope.counter,
    )
    if isinstance(type_expr, DerivedTypeExpr) and not poly_flag:
        fin_stmts.extend(
            emit_finalize_and_dealloc_subcomponents(
                program,
                tref,
                type_expr.type_id,
                rank,
                is_alloc_outer=(is_alloc and rank == 0),
                guard=guard,
                int_width=int_width,
                real_width=real_width,
                counter=scope.counter,
            )
        )
    if is_alloc:
        fin_stmts.append(CppExprStmt(expr_obj=CppMethodCall(target=tref, method="deallocate", args=[])))
        if fin_stmts:
            scope.post_stmts.append(
                CppIf(
                    cond_obj=CppFunctionCall(name=runtime_name("ALLOCATED"), args=[tref], is_intrinsic=True),
                    then_body=fin_stmts,
                )
            )
    else:
        scope.post_stmts.extend(fin_stmts)
    return tref


def _active_roles(program: BoundProgram, entity_id: EntityID, guard: GuardID | None = None) -> list[Role]:
    if not program.has_entity(entity_id):
        return []
    decls = program.entity(entity_id).declarations
    if not decls:
        return []
    arena = program.guard_arena()
    g = guard if guard is not None else decls[0].guard
    out: list[Role] = []
    for rc in decls[0].role.cases:
        if arena.satisfiable(arena.and_(g, decls[0].guard, rc.guard)) is not Proof.NO:
            if rc.value not in out:
                out.append(rc.value)
    return out


def _comp_type_struct_key(t: TypeExpr) -> tuple[object, ...]:
    if isinstance(t, IntrinsicTypeExpr):
        if t.category is IntrinsicCategory.CHARACTER:
            return (IntrinsicTypeExpr, t.category, type(t.character_length))
        return (IntrinsicTypeExpr, t.category)
    if isinstance(t, DerivedTypeExpr):
        return (DerivedTypeExpr, t.type_id, t.polymorphic)
    if isinstance(t, UnlimitedPolymorphicTypeExpr):
        return (UnlimitedPolymorphicTypeExpr,)
    return (type(t), t)


def _shape_rank_key(shape: ShapeState) -> tuple[bool, int]:
    if isinstance(shape, ShapeSpec):
        return (True, len(shape.dimensions))
    return (False, 0)


def _iter_component_cases(
    program: BoundProgram,
    arena: GuardArena,
    mgv: GuardedValue[TypeComponent],
    domain: GuardID,
) -> list[tuple[GuardID, TypeComponent, Role | None, TypeExpr | None, ShapeState]]:
    """Return satisfiable ``(guard, comp, role, type, shape)`` slices of *mgv* under *domain*."""
    result: list[tuple[GuardID, TypeComponent, Role | None, TypeExpr | None, ShapeState]] = []
    for mcase in mgv.cases:
        comp_g = arena.and_(domain, mcase.guard)
        if arena.satisfiable(comp_g) is Proof.NO:
            continue
        comp = mcase.value
        decls = program.entity(comp.entity).declarations if program.has_entity(comp.entity) else ()
        role_groups: list[tuple[list[GuardID], Role | None]] = []
        if decls:
            decl_g = arena.and_(comp_g, decls[0].guard)
            if arena.satisfiable(decl_g) is Proof.NO:
                continue
            if decls[0].role.cases:
                for rc in decls[0].role.cases:
                    rg = arena.and_(decl_g, rc.guard)
                    if arena.satisfiable(rg) is Proof.NO:
                        continue
                    for rgs, rval in role_groups:
                        if rval == rc.value:
                            rgs.append(rg)
                            break
                    else:
                        role_groups.append(([rg], rc.value))
            else:
                role_groups.append(([decl_g], None))
        else:
            role_groups.append(([comp_g], None))
        for rgs, crole in role_groups:
            rg = rgs[0] if len(rgs) == 1 else arena.or_(*rgs)
            shape_groups: list[tuple[list[GuardID], tuple[bool, int], ShapeState]] = []
            if comp.shape.cases:
                for sc in comp.shape.cases:
                    sg = arena.and_(rg, sc.guard)
                    if arena.satisfiable(sg) is Proof.NO:
                        continue
                    skey = _shape_rank_key(sc.value)
                    for sgs, sk, _ in shape_groups:
                        if sk == skey:
                            sgs.append(sg)
                            break
                    else:
                        shape_groups.append(([sg], skey, sc.value))
            else:
                shape_groups.append(([rg], (False, 0), NoShape()))
            for sgs, _skey, cshape in shape_groups:
                sg = sgs[0] if len(sgs) == 1 else arena.or_(*sgs)
                if not comp.type.cases:
                    result.append((sg, comp, crole, None, cshape))
                    continue
                type_groups: list[tuple[list[GuardID], tuple[object, ...], TypeExpr]] = []
                for tc in comp.type.cases:
                    tg = arena.and_(sg, tc.guard)
                    if arena.satisfiable(tg) is Proof.NO:
                        continue
                    tkey = _comp_type_struct_key(tc.value)
                    for tgs, tk, _ in type_groups:
                        if tk == tkey:
                            tgs.append(tg)
                            break
                    else:
                        type_groups.append(([tg], tkey, tc.value))
                for tgs, _tkey, rep_ct in type_groups:
                    tg = tgs[0] if len(tgs) == 1 else arena.or_(*tgs)
                    result.append((tg, comp, crole, rep_ct, cshape))
    return result


def _emit_guarded_cases(
    program: BoundProgram,
    arena: GuardArena,
    domain: GuardID,
    cases: list[tuple[GuardID, list[CppStatement]]],
) -> list[CppStatement]:
    """Wrap *cases* in preprocessor guards relative to *domain*, omitting empty/redundant guards."""
    non_empty = [(cg, stmts) for cg, stmts in cases if stmts]
    if not non_empty:
        return []
    if len(non_empty) == 1 and arena.implies(domain, non_empty[0][0]) is Proof.YES:
        return non_empty[0][1]
    covered = arena.or_(*(cg for cg, _ in non_empty))
    rem = arena.and_(domain, arena.not_(covered))
    full_cases = list(non_empty)
    if arena.satisfiable(rem) is not Proof.NO:
        full_cases.append((rem, []))
    return guarded_statements(program, arena, domain, full_cases)


def _append_guarded_stmts(out: list[CppStatement], extra: list[CppStatement]) -> None:
    """Append *extra* to *out*, merging adjacent identical preprocessor choice blocks."""
    for stmt in extra:
        if (
            isinstance(stmt, CppPreprocessorChoice)
            and out
            and isinstance(out[-1], CppPreprocessorChoice)
            and out[-1].end_directive == stmt.end_directive
            and [(a.directive, a.condition) for a in out[-1].arms]
            == [(a.directive, a.condition) for a in stmt.arms]
        ):
            out[-1] = CppPreprocessorChoice(
                arms=[
                    CppPreprocessorArm(
                        directive=prev.directive,
                        body=[*prev.body, *cur.body],
                        condition=prev.condition,
                    )
                    for prev, cur in zip(out[-1].arms, stmt.arms)
                ],
                end_directive=out[-1].end_directive,
            )
        else:
            out.append(stmt)


def is_finalizable_type(
    program: BoundProgram,
    type_id: TypeID,
    _seen: frozenset[TypeID] = frozenset(),
) -> bool:
    """Return True if *type_id* is finalizable per F2018 7.5.6.1."""
    if type_id in _seen:
        return False
    seen_next = _seen | {type_id}
    try:
        layout = program.type_layout(type_id)
    except (KeyError, ValueError, TypeError, AttributeError):
        return False
    if layout.finals:
        return True
    for mgv in layout.members:
        for mcase in mgv.cases:
            comp = mcase.value
            croles = _active_roles(program, comp.entity, mcase.guard)
            if croles and all(r.pointer or r.allocatable for r in croles):
                continue
            for ct_case in comp.type.cases:
                ct = ct_case.value
                if isinstance(ct, DerivedTypeExpr) and not ct.polymorphic and is_finalizable_type(program, ct.type_id, seen_next):
                    return True
    for pgv in layout.parent_types:
        for pcase in pgv.cases:
            if is_finalizable_type(program, pcase.value, seen_next):
                return True
    return False


def has_alloc_or_finalizable_subcomp(
    program: BoundProgram,
    type_id: TypeID,
    _seen: frozenset[TypeID] = frozenset(),
) -> bool:
    """Return True if *type_id* has any nonpointer allocatable subcomponent (PR111674)."""
    if type_id in _seen:
        return False
    seen_next = _seen | {type_id}
    try:
        layout = program.type_layout(type_id)
    except (KeyError, ValueError, TypeError, AttributeError):
        return False
    for mgv in layout.members:
        for mcase in mgv.cases:
            comp = mcase.value
            croles = _active_roles(program, comp.entity, mcase.guard)
            if croles and all(r.pointer for r in croles):
                continue
            if any(not r.pointer and r.allocatable for r in croles):
                return True
            for ct_case in comp.type.cases:
                ct = ct_case.value
                if isinstance(ct, DerivedTypeExpr) and has_alloc_or_finalizable_subcomp(program, ct.type_id, seen_next):
                    return True
    for pgv in layout.parent_types:
        for pcase in pgv.cases:
            if has_alloc_or_finalizable_subcomp(program, pcase.value, seen_next):
                return True
    return False


def has_finalizable_subcomp(
    program: BoundProgram,
    type_id: TypeID,
    _seen: frozenset[TypeID] = frozenset(),
) -> bool:
    """Return True if *type_id* has any subcomponent requiring user FINAL invocation."""
    if type_id in _seen:
        return False
    seen_next = _seen | {type_id}
    try:
        layout = program.type_layout(type_id)
    except (KeyError, ValueError, TypeError, AttributeError):
        return False
    for mgv in layout.members:
        for mcase in mgv.cases:
            comp = mcase.value
            croles = _active_roles(program, comp.entity, mcase.guard)
            if croles and all(r.pointer for r in croles):
                continue
            has_alloc = any(not r.pointer and r.allocatable for r in croles)
            for ct_case in comp.type.cases:
                ct = ct_case.value
                if isinstance(ct, UnlimitedPolymorphicTypeExpr) or (isinstance(ct, DerivedTypeExpr) and ct.polymorphic):
                    if has_alloc:
                        return True
                elif isinstance(ct, DerivedTypeExpr):
                    if has_alloc and is_finalizable_type(program, ct.type_id):
                        return True
                    if has_finalizable_subcomp(program, ct.type_id, seen_next):
                        return True
    for pgv in layout.parent_types:
        for pcase in pgv.cases:
            if has_finalizable_subcomp(program, pcase.value, seen_next):
                return True
    return False


def _final_proc_plan(program: BoundProgram, eid: EntityID) -> ProcedurePlan | None:
    plan = program.procedure_plan_for_entity(eid)
    return plan if (plan is not None and plan.procedure == eid) else None


def _select_applicable_finals(
    program: BoundProgram,
    arena: GuardArena,
    layout: TypeLayout,
    rank: int,
    domain: GuardID,
) -> list[tuple[EntityID, ProcedurePlan | None, int, bool, GuardID]]:
    """Select rank-matching or elemental FINAL subroutines active under *domain* per F2018 7.5.6.2(1)."""
    candidates: list[tuple[EntityID, ProcedurePlan | None, int, bool, bool, GuardID]] = []
    for fgv in layout.finals:
        for fc in fgv.cases:
            fg = arena.and_(domain, fc.guard)
            if arena.satisfiable(fg) is Proof.NO:
                continue
            feid = fc.value
            pplan = _final_proc_plan(program, feid)
            f_rank = 0
            f_elem = False
            f_assumed_shape = False
            if pplan is not None:
                eff_pg = arena.and_(fg, pplan.guard)
                if arena.satisfiable(eff_pg) is Proof.NO:
                    continue
                fg = eff_pg
                f_elem = pplan.is_elemental
                if pplan.formal_slots and pplan.formal_slots[0].cases:
                    fd_slot = guarded_case_value_or_none(pplan.formal_slots[0], fg, arena)
                    if fd_slot is None:
                        fd_slot = uniform_guarded_value(pplan.formal_slots[0])
                    fd_eid = fd_slot.dummy_entity
                    fd_decls = program.entity(fd_eid).declarations if program.has_entity(fd_eid) else ()
                    fd_shape = guarded_case_value_or_none(fd_decls[0].shape, fg, arena) if fd_decls else None
                    if isinstance(fd_shape, ShapeSpec):
                        f_rank = len(fd_shape.dimensions)
                        f_assumed_shape = any(
                            c.value in (ShapeForm.ASSUMED_SHAPE, ShapeForm.ASSUMED_RANK)
                            for c in fd_shape.form.cases
                        )
            candidates.append((feid, pplan, f_rank, f_elem, f_assumed_shape, fg))
    selected: list[tuple[EntityID, ProcedurePlan | None, int, bool, GuardID]] = []
    covered: GuardID | None = None
    for feid, pplan, f_rank, _f_elem, f_assumed_shape, fguard in candidates:
        if f_rank != rank:
            continue
        rem = fguard if covered is None else arena.and_(fguard, arena.not_(covered))
        if arena.satisfiable(rem) is Proof.NO:
            continue
        selected.append((feid, pplan, f_rank, f_assumed_shape, rem))
        covered = rem if covered is None else arena.or_(covered, rem)
    for feid, pplan, f_rank, f_elem, f_assumed_shape, fguard in candidates:
        if not (f_elem and f_rank == 0):
            continue
        rem = fguard if covered is None else arena.and_(fguard, arena.not_(covered))
        if arena.satisfiable(rem) is Proof.NO:
            continue
        selected.append((feid, pplan, f_rank, f_assumed_shape, rem))
        covered = rem if covered is None else arena.or_(covered, rem)
    return selected


def _final_call_stmt(
    program: BoundProgram,
    feid: EntityID,
    pplan: ProcedurePlan | None,
    arg_expr: CppExpression,
) -> CppStatement:
    fnp = program.single_name_for(feid)
    if pplan is not None and pplan.linkage is LinkageKind.INTERNAL:
        return CppExprStmt(expr_obj=CppFunctionCall(name=fnp.emitted_name, args=[arg_expr]))
    sym = (
        DEFAULT_TARGET.module_symbol(fnp.module_name, fnp.emitted_name)
        if fnp.module_name
        else DEFAULT_TARGET.mangle(fnp.emitted_name)
    )
    return CppExprStmt(expr_obj=CppFunctionCall(name=sym, args=[arg_expr]))


def _wrap_array_descriptor_for_final(
    program: BoundProgram,
    expr: CppExpression,
    type_expr: TypeExpr,
    rank: int,
    expr_is_abi_desc: bool,
    int_width: int,
    real_width: int,
    counter_fn: list[int],
    *,
    parent_chain: tuple[str, ...] = (),
    outer_type_str: str | None = None,
) -> tuple[list[CppStatement], CppExpression]:
    if expr_is_abi_desc and not parent_chain:
        return [], CppF2CArg(inner=expr, int_width=int_width, real_width=real_width)
    elem_s = emit_type(type_expr_to_cpp(type_expr, int_width, real_width, program=program))
    desc_t = fortran_descriptor_type_name(elem_s, rank)
    counter_fn[0] += 1
    k = counter_fn[0]
    tgt_name = f"_f2c_fin_t_{k}"
    dname = f"_f2c_fin_d_{k}"
    tgt_decl = CppVarDecl(
        name=tgt_name,
        type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0), is_rvalue=True),
        init_expr=expr,
    )
    tref = CppVariableRef(name=tgt_name)
    exts = CppInitializerList(
        elements=[
            CppStaticCast(
                target_type="ptrdiff_t",
                inner=CppFunctionCall(name=elem_extent_of_fn_name(), args=[tref, CppLiteral(value=str(d))]),
            )
            for d in range(rank)
        ]
    )
    lbs = CppInitializerList(elements=[CppLiteral(value="1") for _ in range(rank)])
    if parent_chain and outer_type_str:
        ptr_name = f"_f2c_fin_bp_{k}"
        base_decl = CppVarDecl(
            name=ptr_name,
            type=CppPointerType(pointee_type=CppFundamentalType("auto", 0)),
            init_expr=CppFunctionCall(name=elem_ptr_of_fn_name(), args=[tref]),
        )
        member_target: CppExpression = CppMemberAccess(
            target=CppVariableRef(name=ptr_name), member=parent_chain[0], via_pointer=True
        )
        for pm in parent_chain[1:]:
            member_target = CppMemberAccess(target=member_target, member=pm)
        chained_ptr = CppConditional(
            condition=CppVariableRef(name=ptr_name),
            when_true=CppUnaryOp(op="&", operand=member_target),
            when_false=CppLiteral(value="nullptr"),
        )
        decl = CppVarDecl(
            name=dname,
            type=CppFundamentalType("auto", 0),
            init_expr=CppFunctionCall(
                name=f"{desc_t}::from_span",
                args=[
                    chained_ptr,
                    exts,
                    lbs,
                    CppStaticCast(
                        target_type="ptrdiff_t",
                        inner=CppFunctionCall(
                            name="sizeof",
                            args=[CppLiteral(value=outer_type_str)],
                        ),
                    ),
                ],
            ),
        )
        return [tgt_decl, base_decl, decl], CppF2CArg(
            inner=CppVariableRef(name=dname), int_width=int_width, real_width=real_width
        )
    strides = CppInitializerList(
        elements=[
            CppStaticCast(
                target_type="ptrdiff_t",
                inner=CppFunctionCall(name=elem_stride_of_fn_name(d), args=[tref, CppLiteral(value=str(d))]),
            )
            for d in range(rank)
        ]
    )
    decl = CppVarDecl(
        name=dname,
        type=CppFundamentalType("auto", 0),
        init_expr=CppFunctionCall(
            name=f"{desc_t}::from_strides",
            args=[
                CppFunctionCall(name=elem_ptr_of_fn_name(), args=[tref]),
                exts,
                lbs,
                strides,
            ],
        ),
    )
    return [tgt_decl, decl], CppF2CArg(inner=CppVariableRef(name=dname), int_width=int_width, real_width=real_width)


def _flat_elem_loop(
    expr: CppExpression,
    rank: int,
    counter_fn: list[int],
    body_fn: Callable[[CppExpression], list[CppStatement]],
) -> list[CppStatement]:
    counter_fn[0] += 1
    k = counter_fn[0]
    tgt_name = f"_f2c_fin_t_{k}"
    idx_name = f"_f2c_fi_{k}"
    n_name = f"_f2c_fn_{k}"
    tgt_decl = CppVarDecl(
        name=tgt_name,
        type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0), is_rvalue=True),
        init_expr=expr,
    )
    tref = CppVariableRef(name=tgt_name)
    ext_expr: CppExpression = CppFunctionCall(
        name=elem_extent_of_fn_name(), args=[tref, CppLiteral(value="0")]
    )
    for d in range(1, rank):
        ext_expr = CppBinaryOp(
            left=ext_expr,
            op=" * ",
            right=CppFunctionCall(name=elem_extent_of_fn_name(), args=[tref, CppLiteral(value=str(d))]),
        )
    n_decl = CppVarDecl(
        name=n_name,
        type=CppFundamentalType("ptrdiff_t", 0),
        init_expr=CppStaticCast(target_type="ptrdiff_t", inner=ext_expr),
    )
    elem_ref = CppMethodCall(target=tref, method="flat_elem", args=[CppVariableRef(name=idx_name)])
    body = body_fn(elem_ref)
    if not body:
        counter_fn[0] -= 1
        return []
    loop = CppFor(
        init=f"ptrdiff_t {idx_name} = 0",
        cond_obj=CppBinaryOp(left=CppVariableRef(name=idx_name), op=" < ", right=CppVariableRef(name=n_name)),
        incr=f"++{idx_name}",
        body=body,
    )
    return [tgt_decl, n_decl, loop]


def emit_finalize_object(
    program: BoundProgram,
    expr: CppExpression,
    type_expr: TypeExpr,
    rank: int,
    *,
    is_alloc: bool = False,
    is_poly: bool = False,
    expr_is_abi_desc: bool = False,
    expr_is_poly_scalar_desc: bool = False,
    guard: GuardID | None = None,
    int_width: int = 4,
    real_width: int = 4,
    counter: list[int] | None = None,
    parent_chain: tuple[str, ...] = (),
    outer_type_str: str | None = None,
) -> list[CppStatement]:
    """Emit F2018 7.5.6.2 finalization for *expr* without deallocating *expr* itself."""
    ctr = counter if counter is not None else [0]
    poly_flag = (
        is_poly
        or isinstance(type_expr, UnlimitedPolymorphicTypeExpr)
        or (isinstance(type_expr, DerivedTypeExpr) and type_expr.polymorphic)
    )
    if poly_flag:
        return [CppExprStmt(expr_obj=CppFunctionCall(name=poly_finalize_fn_name(), args=[expr], is_intrinsic=True))]
    if not isinstance(type_expr, DerivedTypeExpr):
        return []
    try:
        layout = program.type_layout(type_expr.type_id)
    except (KeyError, ValueError, TypeError, AttributeError):
        return []
    arena = program.guard_arena()
    g = guard if guard is not None else layout.guard
    stmts: list[CppStatement] = []
    cur_outer_type_str = (
        outer_type_str
        if outer_type_str is not None
        else emit_type(type_expr_to_cpp(type_expr, int_width, real_width, program=program))
    )

    def _apply_chain(base_el: CppExpression) -> CppExpression:
        res = base_el
        for pm in parent_chain:
            res = CppMemberAccess(target=res, member=pm)
        return res

    final_cases: list[tuple[GuardID, list[CppStatement]]] = []
    for feid, pplan, f_rank, f_assumed_shape, fguard in _select_applicable_finals(
        program, arena, layout, rank, g
    ):
        case_stmts: list[CppStatement] = []
        if rank == 0:
            base_arg = (
                CppParenExpr(
                    inner=CppUnaryOp(op="*", operand=CppMethodCall(target=expr, method="data", args=[]))
                )
                if (is_alloc and rank == 0)
                else expr
            )
            case_stmts.append(
                _final_call_stmt(
                    program,
                    feid,
                    pplan,
                    CppF2CArg(inner=base_arg, int_width=int_width, real_width=real_width),
                )
            )
        elif f_rank == rank and f_rank > 0:
            if f_assumed_shape:
                pre_d, call_a = _wrap_array_descriptor_for_final(
                    program,
                    expr,
                    type_expr,
                    rank,
                    expr_is_abi_desc,
                    int_width,
                    real_width,
                    ctr,
                    parent_chain=parent_chain,
                    outer_type_str=cur_outer_type_str,
                )
                case_stmts.extend(pre_d)
                case_stmts.append(_final_call_stmt(program, feid, pplan, call_a))
            else:
                case_stmts.append(
                    _final_call_stmt(
                        program,
                        feid,
                        pplan,
                        CppFunctionCall(name=elem_ptr_of_fn_name(), args=[expr]),
                    )
                )
        elif f_rank == 0:
            def _elem_final_body(
                el: CppExpression,
                _feid: EntityID = feid,
                _pplan: ProcedurePlan | None = pplan,
            ) -> list[CppStatement]:
                return [
                    _final_call_stmt(
                        program,
                        _feid,
                        _pplan,
                        CppF2CArg(inner=_apply_chain(el), int_width=int_width, real_width=real_width),
                    )
                ]

            case_stmts.extend(_flat_elem_loop(expr, rank, ctr, _elem_final_body))
        if case_stmts:
            final_cases.append((fguard, case_stmts))
    _append_guarded_stmts(stmts, _emit_guarded_cases(program, arena, g, final_cases))

    def _emit_components_on(
        scalar_expr: CppExpression,
        *,
        include_parents: bool,
        active_guard: GuardID,
    ) -> list[CppStatement]:
        out: list[CppStatement] = []
        for mgv in layout.members:
            member_cases: list[tuple[GuardID, list[CppStatement]]] = []
            for cg, comp, crole, ct, cshape in _iter_component_cases(program, arena, mgv, active_guard):
                if crole is not None and (crole.pointer or crole.allocatable):
                    continue
                if not isinstance(ct, DerivedTypeExpr) or not is_finalizable_type(program, ct.type_id):
                    continue
                mname = DEFAULT_TARGET.safe_ident(
                    source_scalar_str(program.node(comp.entity.declaration_node).syntax.source, "name").strip().lower()
                )
                crank = len(cshape.dimensions) if isinstance(cshape, ShapeSpec) else 0
                sub_stmts = emit_finalize_object(
                    program,
                    CppMemberAccess(target=scalar_expr, member=mname),
                    ct,
                    crank,
                    is_alloc=False,
                    is_poly=ct.polymorphic,
                    guard=cg,
                    int_width=int_width,
                    real_width=real_width,
                    counter=ctr,
                )
                if sub_stmts:
                    member_cases.append((cg, sub_stmts))
            _append_guarded_stmts(out, _emit_guarded_cases(program, arena, active_guard, member_cases))
        if include_parents:
            for pgv in layout.parent_types[:1]:
                parent_cases: list[tuple[GuardID, list[CppStatement]]] = []
                for pcase in pgv.cases:
                    pg = arena.and_(active_guard, pcase.guard)
                    if arena.satisfiable(pg) is Proof.NO:
                        continue
                    ptid = pcase.value
                    if not is_finalizable_type(program, ptid):
                        continue
                    pname = DEFAULT_TARGET.safe_ident(program.single_name_for(ptid.defining_entity).emitted_name)
                    sub_stmts = emit_finalize_object(
                        program,
                        CppMemberAccess(target=scalar_expr, member=pname),
                        DerivedTypeExpr(type_id=ptid, polymorphic=False, parameters=()),
                        0,
                        guard=pg,
                        int_width=int_width,
                        real_width=real_width,
                        counter=ctr,
                    )
                    if sub_stmts:
                        parent_cases.append((pg, sub_stmts))
                _append_guarded_stmts(out, _emit_guarded_cases(program, arena, active_guard, parent_cases))
        return out

    if rank == 0:
        base_s = (
            CppParenExpr(
                inner=CppUnaryOp(op="*", operand=CppMethodCall(target=expr, method="data", args=[]))
            )
            if is_alloc
            else CppParenExpr(
                inner=CppUnaryOp(op="*", operand=CppMethodCall(target=expr, method="ptr", args=[]))
            )
            if expr_is_poly_scalar_desc
            else expr
        )
        _append_guarded_stmts(stmts, _emit_components_on(base_s, include_parents=True, active_guard=g))
    else:
        comp_fin_guards: list[GuardID] = []
        for mgv in layout.members:
            for cg, _comp, crole, ct, _cshape in _iter_component_cases(program, arena, mgv, g):
                if crole is not None and (crole.pointer or crole.allocatable):
                    continue
                if isinstance(ct, DerivedTypeExpr) and is_finalizable_type(program, ct.type_id):
                    comp_fin_guards.append(cg)
        if comp_fin_guards:
            fin_comp_g = arena.and_(g, arena.or_(*comp_fin_guards))
            loop_stmts = _flat_elem_loop(
                expr,
                rank,
                ctr,
                lambda el: _emit_components_on(_apply_chain(el), include_parents=False, active_guard=fin_comp_g),
            )
            _append_guarded_stmts(stmts, _emit_guarded_cases(program, arena, g, [(fin_comp_g, loop_stmts)]))
        for pgv in layout.parent_types[:1]:
            parent_cases_r: list[tuple[GuardID, list[CppStatement]]] = []
            for pcase in pgv.cases:
                pg = arena.and_(g, pcase.guard)
                if arena.satisfiable(pg) is Proof.NO:
                    continue
                ptid = pcase.value
                if not is_finalizable_type(program, ptid):
                    continue
                pname = DEFAULT_TARGET.safe_ident(program.single_name_for(ptid.defining_entity).emitted_name)
                sub_stmts = emit_finalize_object(
                    program,
                    expr,
                    DerivedTypeExpr(type_id=ptid, polymorphic=False, parameters=()),
                    rank,
                    is_alloc=False,
                    is_poly=False,
                    expr_is_abi_desc=False,
                    guard=pg,
                    int_width=int_width,
                    real_width=real_width,
                    counter=ctr,
                    parent_chain=(*parent_chain, pname),
                    outer_type_str=cur_outer_type_str,
                )
                if sub_stmts:
                    parent_cases_r.append((pg, sub_stmts))
            _append_guarded_stmts(stmts, _emit_guarded_cases(program, arena, g, parent_cases_r))
    return stmts


def emit_finalize_and_dealloc_subcomponents(
    program: BoundProgram,
    expr: CppExpression,
    type_id: TypeID,
    rank: int,
    *,
    is_alloc_outer: bool = False,
    guard: GuardID | None = None,
    int_width: int = 4,
    real_width: int = 4,
    counter: list[int] | None = None,
    _seen_types: frozenset[TypeID] = frozenset(),
) -> list[CppStatement]:
    """Finalize and deallocate all nonpointer allocatable subcomponents of *expr*."""
    if type_id in _seen_types:
        return []
    next_seen = _seen_types | {type_id}
    ctr = counter if counter is not None else [0]
    try:
        layout = program.type_layout(type_id)
    except (KeyError, ValueError, TypeError, AttributeError):
        return []
    if not has_alloc_or_finalizable_subcomp(program, type_id):
        return []
    arena = program.guard_arena()
    g = guard if guard is not None else layout.guard

    def _on_scalar(sc_expr: CppExpression, active_guard: GuardID) -> list[CppStatement]:
        out: list[CppStatement] = []
        from alforce.lowering._component_access import wrap_char_component_access as _wcca_bf
        from alforce.lowering.bound_array import decl_cpp_type as _dcpt_bf

        for mgv in layout.members:
            member_cases: list[tuple[GuardID, list[CppStatement]]] = []
            for cg, comp, crole, ct, cshape in _iter_component_cases(program, arena, mgv, active_guard):
                if crole is not None and crole.pointer:
                    continue
                mname = DEFAULT_TARGET.safe_ident(
                    source_scalar_str(program.node(comp.entity.declaration_node).syntax.source, "name").strip().lower()
                )
                m_acc: CppExpression = CppMemberAccess(target=sc_expr, member=mname)
                crank = len(cshape.dimensions) if isinstance(cshape, ShapeSpec) else 0
                # A deferred-length ALLOCATABLE CHARACTER component is split
                # record storage; its DEALLOCATE / ALLOCATED answer through the
                # ``char_component_ref`` adapter, never the raw storage struct.
                if ct is not None:
                    m_acc = _wcca_bf(
                        m_acc,
                        _dcpt_bf(ct, cshape if isinstance(cshape, (ShapeSpec, NoShape)) else NoShape(),
                                 crole, int_width, real_width, program=program),
                        sc_expr, mname, False,
                    )
                if crole is not None and crole.allocatable:
                    sub_fin: list[CppStatement] = []
                    if isinstance(ct, (DerivedTypeExpr, UnlimitedPolymorphicTypeExpr)):
                        if not (isinstance(ct, DerivedTypeExpr) and ct.type_id in next_seen):
                            sub_fin.extend(
                                emit_finalize_object(
                                    program,
                                    m_acc,
                                    ct,
                                    crank,
                                    is_alloc=True,
                                    is_poly=isinstance(ct, UnlimitedPolymorphicTypeExpr) or ct.polymorphic,
                                    expr_is_abi_desc=False,
                                    guard=cg,
                                    int_width=int_width,
                                    real_width=real_width,
                                    counter=ctr,
                                )
                            )
                            if isinstance(ct, DerivedTypeExpr) and not ct.polymorphic:
                                sub_fin.extend(
                                    emit_finalize_and_dealloc_subcomponents(
                                        program, m_acc, ct.type_id, crank,
                                        is_alloc_outer=(crank == 0), guard=cg, int_width=int_width, real_width=real_width, counter=ctr,
                                        _seen_types=next_seen,
                                    )
                                )
                    sub_fin.append(CppExprStmt(expr_obj=CppMethodCall(target=m_acc, method="deallocate", args=[])))
                    member_cases.append(
                        (
                            cg,
                            [
                                CppIf(
                                    cond_obj=CppFunctionCall(name=runtime_name("ALLOCATED"), args=[m_acc], is_intrinsic=True),
                                    then_body=sub_fin,
                                )
                            ],
                        )
                    )
                elif isinstance(ct, DerivedTypeExpr) and ct.type_id not in next_seen and has_alloc_or_finalizable_subcomp(program, ct.type_id):
                    sub_stmts = emit_finalize_and_dealloc_subcomponents(
                        program, m_acc, ct.type_id, crank,
                        guard=cg, int_width=int_width, real_width=real_width, counter=ctr,
                        _seen_types=next_seen,
                    )
                    if sub_stmts:
                        member_cases.append((cg, sub_stmts))
            _append_guarded_stmts(out, _emit_guarded_cases(program, arena, active_guard, member_cases))
        for pgv in layout.parent_types[:1]:
            parent_cases: list[tuple[GuardID, list[CppStatement]]] = []
            for pcase in pgv.cases:
                pg = arena.and_(active_guard, pcase.guard)
                if arena.satisfiable(pg) is Proof.NO:
                    continue
                ptid = pcase.value
                if ptid in next_seen or not has_alloc_or_finalizable_subcomp(program, ptid):
                    continue
                pname = DEFAULT_TARGET.safe_ident(program.single_name_for(ptid.defining_entity).emitted_name)
                sub_stmts = emit_finalize_and_dealloc_subcomponents(
                    program, CppMemberAccess(target=sc_expr, member=pname), ptid, 0,
                    guard=pg, int_width=int_width, real_width=real_width, counter=ctr,
                    _seen_types=next_seen,
                )
                if sub_stmts:
                    parent_cases.append((pg, sub_stmts))
            _append_guarded_stmts(out, _emit_guarded_cases(program, arena, active_guard, parent_cases))
        return out

    if rank == 0:
        return _on_scalar(
            CppParenExpr(
                inner=CppUnaryOp(op="*", operand=CppMethodCall(target=expr, method="data", args=[]))
            )
            if is_alloc_outer
            else expr,
            g,
        )
    cleanup_guards: list[GuardID] = []
    for mgv in layout.members:
        for cg, _comp, crole, ct, _cshape in _iter_component_cases(program, arena, mgv, g):
            if crole is not None and crole.pointer:
                continue
            if (crole is not None and crole.allocatable) or (
                isinstance(ct, DerivedTypeExpr)
                and ct.type_id not in next_seen
                and has_alloc_or_finalizable_subcomp(program, ct.type_id)
            ):
                cleanup_guards.append(cg)
    for pgv in layout.parent_types[:1]:
        for pcase in pgv.cases:
            pg = arena.and_(g, pcase.guard)
            if (
                arena.satisfiable(pg) is not Proof.NO
                and pcase.value not in next_seen
                and has_alloc_or_finalizable_subcomp(program, pcase.value)
            ):
                cleanup_guards.append(pg)
    if not cleanup_guards:
        return []
    cleanup_g = arena.and_(g, arena.or_(*cleanup_guards))
    loop_stmts = _flat_elem_loop(expr, rank, ctr, lambda el: _on_scalar(el, cleanup_g))
    return _emit_guarded_cases(program, arena, g, [(cleanup_g, loop_stmts)])


def _default_init_guard(
    program: BoundProgram,
    arena: GuardArena,
    type_id: TypeID,
    guard: GuardID,
    seen: frozenset[TypeID] = frozenset(),
) -> GuardID | None:
    """Return the guard under *guard* where *type_id* has explicit default init, or None."""
    if type_id in seen:
        return None
    next_seen = seen | {type_id}
    layout = program.type_layout(type_id)
    found: list[GuardID] = []
    for mgv in layout.members:
        for cg, comp, c_role, c_type, _cshape in _iter_component_cases(program, arena, mgv, guard):
            decls = program.entity(comp.entity).declarations if program.has_entity(comp.entity) else ()
            if not decls:
                continue
            comp_decl = decls[0]
            for ic in comp_decl.initializer.cases:
                if isinstance(ic.value, Initializer):
                    ig = arena.and_(cg, ic.guard)
                    if arena.satisfiable(ig) is not Proof.NO:
                        found.append(ig)
            if (
                isinstance(c_type, DerivedTypeExpr)
                and not c_type.polymorphic
                and (c_role is None or (not c_role.pointer and not c_role.allocatable))
            ):
                sub_g = _default_init_guard(program, arena, c_type.type_id, cg, next_seen)
                if sub_g is not None:
                    found.append(sub_g)
    for pgv in layout.parent_types:
        for pcase in pgv.cases:
            pg = arena.and_(guard, pcase.guard)
            if arena.satisfiable(pg) is Proof.NO:
                continue
            sub_g = _default_init_guard(program, arena, pcase.value, pg, next_seen)
            if sub_g is not None:
                found.append(sub_g)
    if not found:
        return None
    return arena.and_(guard, arena.or_(*found))


def allocatable_intent_out_final_stmts(
    program: BoundProgram,
    target_expr: CppExpression,
    type_expr: TypeExpr,
    rank: int,
    *,
    is_poly: bool,
    guard: GuardID | None,
    int_width: int,
    real_width: int,
    counter: list[int] | None = None,
) -> list[CppStatement]:
    """Return finalization statements for an ALLOCATABLE INTENT(OUT) object prior to deallocate."""
    ctr = counter if counter is not None else [0]
    fin_stmts = emit_finalize_object(
        program,
        target_expr,
        type_expr,
        rank,
        is_alloc=True,
        is_poly=is_poly,
        expr_is_abi_desc=(rank > 0 and not is_poly),
        guard=guard,
        int_width=int_width,
        real_width=real_width,
        counter=ctr,
    )
    if isinstance(type_expr, DerivedTypeExpr) and not is_poly:
        fin_stmts.extend(
            emit_finalize_and_dealloc_subcomponents(
                program,
                target_expr,
                type_expr.type_id,
                rank,
                is_alloc_outer=(rank == 0),
                guard=guard,
                int_width=int_width,
                real_width=real_width,
                counter=ctr,
            )
        )
    return fin_stmts


def emit_allocatable_intent_out_dealloc(
    program: BoundProgram,
    target_expr: CppExpression,
    type_expr: TypeExpr,
    rank: int,
    *,
    is_poly: bool,
    optional_guard_ptr: str | None = None,
    guard: GuardID | None,
    int_width: int,
    real_width: int,
    counter: list[int] | None = None,
) -> list[CppStatement]:
    """Emit F2018 9.7.3.2 finalization and deallocation for an ALLOCATABLE INTENT(OUT) object."""
    ctr = counter if counter is not None else [0]
    stmts: list[CppStatement] = []
    fin_stmts = allocatable_intent_out_final_stmts(
        program,
        target_expr,
        type_expr,
        rank,
        is_poly=is_poly,
        guard=guard,
        int_width=int_width,
        real_width=real_width,
        counter=ctr,
    )
    if fin_stmts:
        stmts.append(
            CppIf(
                cond_obj=CppFunctionCall(name=runtime_name("ALLOCATED"), args=[target_expr], is_intrinsic=True),
                then_body=fin_stmts,
            )
        )
    stmts.append(CppExprStmt(expr_obj=CppMethodCall(target=target_expr, method="deallocate", args=[])))
    if optional_guard_ptr:
        return [CppIf(cond_obj=CppVariableRef(name=optional_guard_ptr), then_body=stmts)]
    return stmts


def emit_intent_out_reset(
    program: BoundProgram,
    dummy_name: str,
    type_expr: TypeExpr,
    shape: object,
    role: Role,
    *,
    is_optional: bool,
    ptr_param: str,
    guard: GuardID,
    int_width: int,
    real_width: int,
    counter: list[int] | None = None,
) -> list[CppStatement]:
    """Emit F2018 7.5.6.3(7) / 9.7.3.2 / 19.6.6 INTENT(OUT) finalization & default initialization."""
    if role.pointer:
        return []
    ctr = counter if counter is not None else [0]
    rank = len(shape.dimensions) if isinstance(shape, ShapeSpec) else 0
    is_poly = isinstance(type_expr, UnlimitedPolymorphicTypeExpr) or (
        isinstance(type_expr, DerivedTypeExpr) and type_expr.polymorphic
    )
    var_ref = CppVariableRef(name=dummy_name)
    stmts: list[CppStatement] = []

    if role.allocatable:
        stmts.extend(
            emit_allocatable_intent_out_dealloc(
                program,
                var_ref,
                type_expr,
                rank,
                is_poly=is_poly,
                guard=guard,
                int_width=int_width,
                real_width=real_width,
                counter=ctr,
            )
        )
    elif is_poly:
        stmts.extend(
            emit_finalize_object(
                program,
                var_ref,
                type_expr,
                rank,
                is_alloc=False,
                is_poly=True,
                guard=guard,
                int_width=int_width,
                real_width=real_width,
                counter=ctr,
            )
        )
        stmts.append(
            CppExprStmt(
                expr_obj=CppFunctionCall(
                    name=poly_reset_default_fn_name(),
                    args=[var_ref],
                    is_intrinsic=True,
                )
            )
        )
    elif isinstance(type_expr, DerivedTypeExpr):
        fin_obj = emit_finalize_object(
            program,
            var_ref,
            type_expr,
            rank,
            is_alloc=False,
            is_poly=False,
            expr_is_abi_desc=(rank > 0 and any(
                c.value in (ShapeForm.ASSUMED_SHAPE, ShapeForm.ASSUMED_RANK)
                for c in shape.form.cases
            )) if isinstance(shape, ShapeSpec) else False,
            guard=guard,
            int_width=int_width,
            real_width=real_width,
            counter=ctr,
        )
        stmts.extend(fin_obj)
        stmts.extend(
            emit_finalize_and_dealloc_subcomponents(
                program, var_ref, type_expr.type_id, rank,
                guard=guard, int_width=int_width, real_width=real_width, counter=ctr,
            )
        )
        arena = program.guard_arena()
        init_g = _default_init_guard(program, arena, type_expr.type_id, guard)
        if init_g is not None:
            t_cpp = emit_type(type_expr_to_cpp(type_expr, int_width, real_width, program=program))
            reset_stmts: list[CppStatement]
            if rank == 0:
                reset_stmts = [
                    CppExprStmt(expr_obj=CppBinaryOp(left=var_ref, op=" = ", right=CppFunctionCall(name=t_cpp, args=[])))
                ]
            else:
                reset_stmts = _flat_elem_loop(
                    var_ref,
                    rank,
                    ctr,
                    lambda el: [
                        CppExprStmt(expr_obj=CppBinaryOp(left=el, op=" = ", right=CppFunctionCall(name=t_cpp, args=[])))
                    ],
                )
            _append_guarded_stmts(stmts, _emit_guarded_cases(program, arena, guard, [(init_g, reset_stmts)]))

    if not stmts:
        return []
    if is_optional:
        return [CppIf(cond_obj=CppVariableRef(name=ptr_param), then_body=stmts)]
    return stmts


def emit_scope_exit_cleanup(
    program: BoundProgram,
    arena: GuardArena,
    scope_id: ScopeID,
    entity_ids: list[EntityID] | set[EntityID],
    int_width: int,
    real_width: int,
    *,
    hoisted_save_entities: set[EntityID] | None = None,
    block_locals: set[EntityID] | None = None,
    counter: list[int] | None = None,
) -> list[CppStatement]:
    """Emit F2018 7.5.6.3(2-3) finalization & allocatable deallocation at scope exit."""
    stmts: list[CppStatement] = []
    ctr = counter if counter is not None else [0]
    non_auto_guards_by_eid: dict[EntityID, list[GuardID]] = {}
    for sp in program.storage_for_scope(scope_id):
            if isinstance(sp.guarded_lifetime, GuardedValue):
                for lc in sp.guarded_lifetime.cases:
                    if lc.value is not StorageLifetime.AUTOMATIC:
                        lg = arena.and_(sp.guard, lc.guard)
                        for m_case in sp.members:
                            non_auto_guards_by_eid.setdefault(m_case.entity, []).append(lg)
            elif sp.lifetime is not StorageLifetime.AUTOMATIC:
                for m_case in sp.members:
                    non_auto_guards_by_eid.setdefault(m_case.entity, []).append(sp.guard)

    for eid in entity_ids:
        if hoisted_save_entities and eid in hoisted_save_entities:
            continue
        if block_locals and eid in block_locals:
            continue
        if not program.has_entity(eid):
            continue
        decls = program.entity(eid).declarations
        if not decls:
            continue
        decl = decls[0]
        per_arm_cleanups: list[tuple[GuardID, list[CppStatement]]] = []
        for rc in decl.role.cases:
            role = rc.value
            if role.dummy or role.result or role.save or role.parameter or role.pointer:
                continue
            g_r = arena.and_(decl.guard, rc.guard)
            for nag in non_auto_guards_by_eid.get(eid, ()):
                g_r = arena.and_(g_r, arena.not_(nag))
            if arena.satisfiable(g_r) is Proof.NO:
                continue
            for tc in decl.type.cases:
                texpr = tc.value
                is_intrinsic_alloc = (
                    role.allocatable and isinstance(texpr, IntrinsicTypeExpr)
                )
                if not isinstance(
                    texpr, (DerivedTypeExpr, UnlimitedPolymorphicTypeExpr)
                ) and not is_intrinsic_alloc:
                    continue
                g_rt = arena.and_(g_r, tc.guard)
                if arena.satisfiable(g_rt) is Proof.NO:
                    continue
                shape_pairs: list[tuple[GuardID, ShapeSpec | NoShape]] = (
                    [(sc.guard, sc.value) for sc in decl.shape.cases]
                    if decl.shape.cases
                    else [(g_rt, NoShape())]
                )
                for sg, shape in shape_pairs:
                    g_rts = arena.and_(g_rt, sg)
                    if arena.satisfiable(g_rts) is Proof.NO:
                        continue
                    rank = len(shape.dimensions) if isinstance(shape, ShapeSpec) else 0
                    is_poly = isinstance(texpr, UnlimitedPolymorphicTypeExpr) or (
                        isinstance(texpr, DerivedTypeExpr) and texpr.polymorphic
                    )
                    need_fin = is_poly or (
                        isinstance(texpr, DerivedTypeExpr)
                        and (
                            is_finalizable_type(program, texpr.type_id)
                            or has_alloc_or_finalizable_subcomp(program, texpr.type_id)
                        )
                    )
                    if not need_fin and not role.allocatable:
                        continue
                    vname = program.name_for(eid, g_rts, arena).emitted_name
                    vref = CppVariableRef(name=vname)
                    if is_intrinsic_alloc:
                        item_stmts: list[CppStatement] = []
                    else:
                        item_stmts = emit_finalize_object(
                            program,
                            vref,
                            texpr,
                            rank,
                            is_alloc=role.allocatable,
                            is_poly=is_poly,
                            expr_is_abi_desc=False,
                            guard=g_rts,
                            int_width=int_width,
                            real_width=real_width,
                            counter=ctr,
                        )
                        if isinstance(texpr, DerivedTypeExpr) and not is_poly:
                            item_stmts.extend(
                                emit_finalize_and_dealloc_subcomponents(
                                    program,
                                    vref,
                                    texpr.type_id,
                                    rank,
                                    is_alloc_outer=(role.allocatable and rank == 0),
                                    guard=g_rts,
                                    int_width=int_width,
                                    real_width=real_width,
                                    counter=ctr,
                                )
                            )
                    arm_stmts: list[CppStatement] = []
                    if role.allocatable:
                        item_stmts.append(
                            CppExprStmt(expr_obj=CppMethodCall(target=vref, method="deallocate", args=[]))
                        )
                        if item_stmts:
                            arm_stmts.append(
                                CppIf(
                                    cond_obj=CppFunctionCall(
                                        name=runtime_name("ALLOCATED"),
                                        args=[vref],
                                        is_intrinsic=True,
                                    ),
                                    then_body=item_stmts,
                                )
                            )
                    else:
                        arm_stmts.extend(item_stmts)
                    if arm_stmts:
                        per_arm_cleanups.append((g_rts, arm_stmts))
        if not per_arm_cleanups:
            continue
        _append_guarded_stmts(stmts, _emit_guarded_cases(program, arena, arena.true(), per_arm_cleanups))
    return stmts
