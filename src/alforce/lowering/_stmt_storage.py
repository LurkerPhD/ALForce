"""DATA initialization and COMMON/EQUIVALENCE/module storage binding lowering."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace

from alforce.abi.mangle import safe_ident
from alforce.abi.names import (
    module_namespace_name,
    raw_byte_buffer_type_name,
)
from alforce.abi.target import AbiTarget, DEFAULT_TARGET
from alforce.cpp_ir.cpp_types import (
    KIND_COMMON_REF,
    CppArrayType,
    CppFundamentalType,
    CppNamedType,
    CppReferenceType,
    CppStringType,
    CppTemplateType,
    CppType,
)
from alforce.cpp_ir.expressions import (
    CppBinaryOp,
    CppExpression,
    CppFunctionCall,
    CppIndirectCall,
    CppInitializerList,
    CppIifeExpr,
    CppLiteral,
    CppMemberAccess,
    CppMethodCall,
    CppReinterpretCast,
    CppSliceRange,
    CppSliceRef,
    CppStaticCast,
    CppTemplateInstantiation,
    CppUnaryOp,
    CppVariableRef,
)
from alforce.cpp_ir.nodes import (
    CppExprStmt,
    CppReturn,
    CppStatement,
    CppUsingStmt,
    CppVarDecl,
)
from alforce.hir.bound_program import BoundProgram
from alforce.hir.semantic_values import ConfigDomainStatus, EntityKind, InvalidSubdomainRecord
from alforce.lowering.bound_guards import (
    guarded_case_value,
    guarded_case_value_or_none,
    uniform_guarded_value,
    uniform_guarded_value_or_none,
)
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import (
    source_field,
    source_scalar_bool,
    source_scalar_str,
)
from alforce.hir.semantic_plans import (
    DataComponentStep,
    DataSubscriptStep,
    DataSubstringStep,
    DataTargetDesignator,
    DataWrite,
    DataWriteKind,
    Initializer,
    NoDataConstValue,
    NoShape,
    ShapeSpec,
    StorageLifetime,
    StorageMember,
)
from alforce.hir.semantic_values import (
    DeferredCharacterLength,
    DerivedTypeExpr,
    EntityID,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    ScopeKind,
    StorageID,
    TypeExpr,
)
from alforce.hir.source_model import (
    SourceChild,
    SourceChoice,
    SourceFieldValueChoice,
    SourceMappingValue,
    SourceNode,
    SourceSequenceValue,
    SourceUnitBodySyntax,
)
from alforce.intrinsics import runtime_name
from alforce.lowering.bound_array import (
    decl_cpp_type,
    type_expr_to_cpp,
)
from alforce.lowering.bound_expr import lower_bound_expr

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from alforce.lowering.bound_stmt import BoundLoweringState
from alforce.lowering._stmt_decls import _const_value_to_cpp, _program_ref_index


def _collect_invalid_subdomains_in_syntax(
    program: BoundProgram,
    syntax: SourceNode,
) -> tuple[InvalidSubdomainRecord, ...]:
    """Return SOURCE_INVALID records on *syntax* or its non-body child expressions."""
    from alforce.hir.source_model import (
        GuardedExpressionActual,
        SOURCE_CONSTRUCT_BODY_FIELDS,
        SourceActual,
        SourceNode,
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
    *,
    guard: GuardID,
    arena: GuardArena,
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
            expr = CppIndirectCall(
                callee=expr,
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
    from alforce.cpp_ir.expressions import CppAddrOf
    from alforce.hir.semantic_values import StorageKind
    from alforce.lowering.bound_guards import guarded_statements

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


def abi_target_for_program(program: BoundProgram) -> AbiTarget:
    """Return the session ``AbiTarget`` derived from ``program.compilation_id``."""
    suffix = str(program.compilation_id.abi_axis_key[2])
    if suffix == DEFAULT_TARGET.name_suffix:
        return DEFAULT_TARGET
    return AbiTarget(name_suffix=suffix)


def common_abi_symbol(block_name: str, *, target: AbiTarget | None = None) -> str:
    """Return the C ABI linker symbol for a named or blank COMMON block."""
    tgt = target or DEFAULT_TARGET
    return tgt.common_symbol(block_name)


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
    from alforce.cpp_ir.emitter import emit_type
    from alforce.hir.semantic_plans import ShapeSpec, StorageMember
    from alforce.lowering.bound_array import type_expr_to_cpp
    from alforce.type_mapping import common_ref_type_name

    assert isinstance(mem, StorageMember)
    eff_arena = arena if arena is not None else program.guard_arena()
    name = program.single_name_for(mem.entity).emitted_name
    offset_v = (
        guarded_case_value_or_none(mem.byte_offset, guard, eff_arena)
        if guard is not None
        else uniform_guarded_value_or_none(mem.byte_offset)
    )
    offset = int(offset_v) if offset_v is not None else 0
    texpr = (
        guarded_case_value(mem.type, guard, eff_arena)
        if guard is not None
        else uniform_guarded_value(mem.type)
    )
    shape_v = (
        guarded_case_value_or_none(mem.shape, guard, eff_arena)
        if guard is not None
        else uniform_guarded_value_or_none(mem.shape)
    )
    shape = shape_v if shape_v is not None else NoShape()
    ptr_expr = f"(({base_expr}) + {offset})" if offset else base_expr

    b_ent = program.entity(mem.entity)
    b_role = (
        (
            guarded_case_value_or_none(b_ent.declarations[0].role, guard, eff_arena)
            if guard is not None
            else uniform_guarded_value_or_none(b_ent.declarations[0].role)
        )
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
        from alforce.abi.names import ALIAS_VIEW_TEMPLATE, alias_view_type_name, farrs_view_type_name

        elem_cpp = emit_type(type_expr_to_cpp(texpr, int_width, real_width, program=program))
        extents: list[int] = []
        lbs: list[int] = []
        for dim in shape.dimensions:
            lo_v = uniform_guarded_value_or_none(dim.lower_value)
            hi_v = uniform_guarded_value_or_none(dim.upper_value)
            lo = int(lo_v) if lo_v is not None else 1
            hi = int(hi_v) if hi_v is not None else 1
            extents.append(max(0, hi - lo + 1))
            lbs.append(lo)
        rank = len(extents)
        if 1 <= rank <= 5 and all(e > 0 for e in extents):
            spec_str = ", ".join([str(e) for e in extents] + [str(lb) for lb in lbs])
            view_t = farrs_view_type_name(elem_cpp, spec_str)
            init_expr: CppExpression = CppFunctionCall(
                name=view_t,
                args=[
                    CppReinterpretCast(
                        target_type=f"{elem_cpp}*",
                        inner=CppLiteral(value=ptr_expr, lit_type="OTHER"),
                    )
                ],
            )
            return CppVarDecl(
                name=name,
                type=CppNamedType(name=view_t),
                init_expr=init_expr,
            )
        dims_arg = CppInitializerList(elements=[CppLiteral(value=str(e), lit_type="INTEGER") for e in extents])
        lbs_arg = CppInitializerList(elements=[CppLiteral(value=str(lb), lit_type="INTEGER") for lb in lbs])
        init_expr = CppTemplateInstantiation(
            template_name=ALIAS_VIEW_TEMPLATE,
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
            type=CppNamedType(name=alias_view_type_name(elem_cpp, rank)),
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
    "sscanf", "stat", "strtod", "strtol", "system", "tan", "time", "timespec",
    "timeval", "tm", "tmpfile", "tmpnam", "unlink", "wait", "write", "y0",
    "y1", "yn",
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
    from alforce.hir.source_model import SourceChild, SourceNode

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
    from alforce.hir.source_model import SourceNode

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


def _modules_with_preproc_decls(program: BoundProgram) -> set[str]:
    """Return lowercase module names whose top-level body contains preprocessor directives."""
    def _compute() -> set[str]:
        from alforce.hir.source_model import SourceNode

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
        return preproc_mods

    return program.cached_analysis("modules_with_preproc_decls", _compute)


def emit_use_module_var_aliases(
    program: BoundProgram,
    unit_node_id: NodeID,
    scope_id: object,
    state: BoundLoweringState,
    *,
    excluded_names: frozenset[str] = frozenset(),
) -> list[CppStatement]:
    """Emit block-scoped ``using`` or alias bindings at procedure head for USE-imported variables."""
    from alforce.hir.semantic_values import ScopeKind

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
        raw_alias = (
            source_scalar_str(syn, "name")
            or source_scalar_str(syn, "base_name")
            or source_scalar_str(syn, "var_name")
        ).strip().lower()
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
    from alforce.hir.semantic_plans import ShapeSpec
    from alforce.hir.semantic_values import DefaultCharacterLength, ExplicitCharacterLength, IntegerLiteral
    from alforce.lowering.bound_array import explicit_kind_width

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
    from alforce.hir.semantic_plans import ShapeSpec
    from alforce.hir.semantic_values import StorageKind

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
    from alforce.hir.semantic_values import StorageKind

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
    from alforce.hir.semantic_plans import NamePlan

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
    from alforce.abi.names import alias_fn_name
    from alforce.type_mapping import common_ref_type_name

    base_expr: CppExpression = CppVariableRef(name=base) if isinstance(base, str) else base
    args: list[CppExpression] = [base_expr]
    if byte_off != 0:
        args.append(CppLiteral(value=str(byte_off), lit_type="INTEGER"))
    creftype = CppTemplateType(
        kind=KIND_COMMON_REF,
        name=common_ref_type_name(t_str),
        element_type=cpp_t,
    )
    return CppVarDecl(
        name=name,
        type=creftype,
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
    from alforce.abi.names import alias_arr_fn_name
    from alforce.cpp_ir.emitter import emit_type

    elem_cpp = emit_type(type_expr_to_cpp(texpr, int_width, real_width, program=program))
    extents: list[int] = []
    lbs: list[int] = []
    for dim in shape.dimensions:
        lo_v = uniform_guarded_value_or_none(dim.lower_value)
        hi_v = uniform_guarded_value_or_none(dim.upper_value)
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
    from alforce.abi.names import ALIAS_VIEW_TEMPLATE, alias_view_type_name, farrs_view_type_name
    from alforce.cpp_ir.emitter import emit_type

    elem_cpp = emit_type(type_expr_to_cpp(texpr, int_width, real_width, program=program))
    extents: list[int] = []
    lbs: list[int] = []
    for dim in shape.dimensions:
        lo_v = uniform_guarded_value_or_none(dim.lower_value)
        hi_v = uniform_guarded_value_or_none(dim.upper_value)
        lo = int(lo_v) if lo_v is not None else 1
        hi = int(hi_v) if hi_v is not None else 1
        extents.append(max(0, hi - lo + 1))
        lbs.append(lo)
    rank = len(extents)
    if 1 <= rank <= 5 and all(e > 0 for e in extents):
        spec_str = ", ".join([str(e) for e in extents] + [str(lb) for lb in lbs])
        view_t = farrs_view_type_name(elem_cpp, spec_str)
        return CppVarDecl(
            name=name,
            type=CppNamedType(name=view_t),
            init_expr=CppFunctionCall(
                name=view_t,
                args=[CppReinterpretCast(target_type=f"{elem_cpp}*", inner=addr_expr)],
            ),
        )
    dims_arg = CppInitializerList(elements=[CppLiteral(value=str(e), lit_type="INTEGER") for e in extents])
    lbs_arg = CppInitializerList(elements=[CppLiteral(value=str(lb), lit_type="INTEGER") for lb in lbs])
    init_expr = CppTemplateInstantiation(
        template_name=ALIAS_VIEW_TEMPLATE,
        template_args=[elem_cpp, str(rank)],
        ctor_args=[
            CppReinterpretCast(target_type=f"{elem_cpp}*", inner=addr_expr),
            dims_arg,
            lbs_arg,
        ],
    )
    return CppVarDecl(
        name=name,
        type=CppNamedType(name=alias_view_type_name(elem_cpp, rank)),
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
    from alforce.cpp_ir.cpp_types import KIND_COMMON_REF
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import CppF2CCommonBind
    from alforce.hir.semantic_plans import ShapeSpec, StaticByteExtent
    from alforce.hir.semantic_values import StorageKind
    from alforce.lowering.bound_array import type_expr_to_cpp
    from alforce.type_mapping import common_ref_type_name

    stmts: list[CppStatement] = []
    eq_idx = 0
    unit_pfx = state.unit_name.lower() if state is not None and state.unit_name else ""
    used_equiv_names: set[str] = set()
    abi_t = abi_target_for_program(program)
    for splan in program.storage_for_scope(scope_id):
        skind = splan.storage_id.kind
        if only_common and skind is not StorageKind.COMMON:
            continue
        if skind is StorageKind.COMMON:
            sym = splan.common_abi_name or common_abi_symbol(splan.common_block_name, target=abi_t)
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
                            from alforce.abi.names import farrs_view_type_name

                            extents_c: list[str] = []
                            lbs_c: list[str] = []
                            extents_int_c: list[int] = []
                            for dim in shape.dimensions:
                                lo_v = uniform_guarded_value_or_none(dim.lower_value)
                                hi_v = uniform_guarded_value_or_none(dim.upper_value)
                                lo = int(lo_v) if lo_v is not None else 1
                                hi = int(hi_v) if hi_v is not None else 1
                                ext_i = max(0, hi - lo + 1)
                                extents_int_c.append(ext_i)
                                extents_c.append(str(ext_i))
                                lbs_c.append(str(lo))
                            if 1 <= len(extents_int_c) <= 5 and all(e > 0 for e in extents_int_c):
                                spec_c = ", ".join(extents_c + lbs_c)
                                stm_type = CppNamedType(name=farrs_view_type_name(t_str, spec_c))
                                stmts.append(CppVarDecl(name=pname, type=stm_type))
                            else:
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
                    block_sz_v = uniform_guarded_value_or_none(splan.byte_size)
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
                    from alforce.lowering.bound_guards import guarded_statements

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
                        from alforce.lowering.bound_array import type_expr_to_cpp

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
                            program,
                            mem,
                            f"::{sym}",
                            int_width,
                            real_width,
                            iife_capture=iife_capture,
                            guard=splan.guard,
                            arena=arena,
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
                byte_size_v = uniform_guarded_value_or_none(splan.byte_size)
                sz = int(byte_size_v.byte_count) if isinstance(byte_size_v, StaticByteExtent) else 1
                align_v = uniform_guarded_value_or_none(splan.alignment)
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
                            guard=mem.guard,
                            arena=arena,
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
            byte_size_v = uniform_guarded_value_or_none(splan.byte_size)
            sz = int(byte_size_v.byte_count) if isinstance(byte_size_v, StaticByteExtent) else 8
            align_v = uniform_guarded_value_or_none(splan.alignment)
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
                        program,
                        mem,
                        f"{buf_name}.data()",
                        int_width,
                        real_width,
                        iife_capture=iife_capture,
                        guard=mem.guard,
                        arena=arena,
                    )
                )
        elif skind is StorageKind.CRAY_POINTEE:
            for mem in splan.members:
                emitted.add(mem.entity)
    return stmts
