"""Post-seal PROGRAM translation-unit lowering from BoundProgram into CppTranslationUnit."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from alforce.diagnostics import DiagnosticCollector

from alforce.abi.calling import param_void_ptr_name
from alforce.abi.names import default_int_type_name, raw_byte_buffer_type_name
from alforce.cpp_ir.emitter import emit_fwd_decl
from alforce.cpp_ir.cpp_types import CppArrayType, CppFundamentalType, CppNamedType, CppReferenceType, CppStringType, CppTemplateType
from alforce.cpp_ir.expressions import CppBinaryOp, CppExpression, CppFunctionCall, CppIifeExpr, CppLiteral, CppMethodCall, CppUnaryOp, CppVariableRef
from alforce.cpp_ir.nodes import (
    CppCommonBlock,
    CppExprStmt,
    CppExternBlock,
    CppFunction,
    CppGlobalVar,
    CppPreprocDirective,
    CppReturn,
    CppStatement,
    CppStructBinding,
    CppStructDef,
    CppStructMember,
    CppTranslationUnit,
    CppVarDecl,
)
from alforce.cpp_ir.validation import validate_translation_unit
from alforce.hir.bound_program import BoundProgram
from alforce.hir.guards import GuardArena, GuardID, Proof
from alforce.hir.semantic_builder import is_assignment_shaped_data_stmt, source_scalar_str, source_single_field
from alforce.hir.semantic_values import ConfigDomainStatus, DerivedTypeExpr, EntityID, EntityKind, FileID, IntrinsicCategory, IntrinsicTypeExpr, NodeID, OperationID, ReferenceID, ScalarConstValue, ScopeID, ScopeKind, StorageKind, TypeExpr, TypeID
from alforce.hir.semantic_plans import CallPlan, Initializer, LinkageKind, NoShape, ProcedurePlan, ShapeSpec, StaticByteExtent, StorageLifetime, StoragePlan, TypeLayout
from alforce.hir.source_model import (
    SourceChild,
    SourceSyntaxClass,
    SourceUnitBodyPhase,
    SourceUnitBodySyntax,
)
from alforce.lowering.bound_array import decl_cpp_type
from alforce.lowering.bound_context import EmissionContext
from alforce.lowering.bound_expr import lower_bound_expr, lower_scalar_const_value
from alforce.lowering.bound_guards import (
    expr_const_in_domain,
    expr_rank_in_domain,
    guarded_case_value,
    guarded_case_value_or_none,
    guarded_function,
    guarded_struct_bindings,
    guarded_struct_members,
)
from alforce.lowering.bound_proc import lower_bound_internal_lambdas, lower_bound_procedure
from alforce.lowering.bound_stmt import (
    BoundLoweringState,
    abi_target_for_program,
    collect_unit_assign_labels,
    collect_unit_labels,
    common_abi_symbol,
    lower_bound_body_item,
    lower_bound_implicit_decls,
    lower_scope_data_initializations,
    lower_scope_storage_bindings,
)


_CONDITIONAL_DIRECTIVE_RE = re.compile(r"^\s*#\s*(?:if|elif)\b(.*)$", re.IGNORECASE)
_DEFINED_OPERAND_RE = re.compile(r"\bdefined\s*(?:\(\s*[A-Za-z_]\w*\s*\)|[A-Za-z_]\w*)")
_IDENTIFIER_RE = re.compile(r"\b[A-Za-z_]\w*\b")
_QUOTED_LITERAL_RE = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"")
_C_COMMENT_RE = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)


def _value_referenced_macro_names(directive: str) -> set[str]:
    """Macro names a ``#if``/``#elif`` directive reads as values.

    ``#ifdef X`` / ``#ifndef X`` and ``defined(X)`` only test whether *X* is
    defined in the C++ preprocessor.  Every other identifier in a condition is
    evaluated as a macro value (0 when undefined).  Only the latter needs its
    source ``#define`` replayed in the generated translation unit: replaying
    a definedness-tested macro's own ``#define`` at file scope makes the
    emitted ``#ifndef X`` guard false and hides the code that guard protects
    (e.g. an include guard ``#ifndef H / #define H / ... / #endif`` whose arm
    carries the procedure definitions).
    """
    match = _CONDITIONAL_DIRECTIVE_RE.match(directive)
    if match is None:
        return set()
    expression = _C_COMMENT_RE.sub(" ", match.group(1))
    expression = _QUOTED_LITERAL_RE.sub(" ", expression)
    expression = _DEFINED_OPERAND_RE.sub(" ", expression)
    return set(_IDENTIFIER_RE.findall(expression))


def _procedure_symbol_key(fn: CppFunction) -> tuple[str, ...]:
    """Match ``cpp_ir.validation._validate_function_names`` identity key."""
    if fn.is_constructor:
        return ("ctor", fn.name)
    if fn.module_name:
        return ("mod", fn.module_name.lower(), fn.name)
    if fn.is_program:
        from alforce.abi.target import DEFAULT_TARGET

        return ("prog", DEFAULT_TARGET.program_entry_symbol())
    return ("fn", fn.name)


def _wrap_single_guarded_function(
    program: BoundProgram, arena: GuardArena, guard: GuardID, fn: CppFunction
) -> CppFunction | None:
    """Wrap one guarded C++ function in ``#if guard ... #endif`` when non-trivial."""
    if guard == arena.true():
        return fn
    return guarded_function(
        program, arena, arena.true(), ((guard, fn), (arena.not_(guard), None))
    )


def _finalize_guarded_functions(
    program: BoundProgram,
    arena: GuardArena,
    pending: Sequence[tuple[GuardID, CppFunction]],
) -> list[CppFunction]:
    """Coalesce pairwise-disjoint alternatives of the same ABI symbol into one CppFunction."""
    grouped: dict[tuple[str, ...], list[tuple[GuardID, CppFunction]]] = {}
    ordered_keys: list[tuple[str, ...]] = []
    for guard, fn in pending:
        skey = _procedure_symbol_key(fn)
        if skey not in grouped:
            ordered_keys.append(skey)
            grouped[skey] = [(guard, fn)]
        else:
            grouped[skey].append((guard, fn))

    result: list[CppFunction] = []
    for skey in ordered_keys:
        group = grouped[skey]
        if len(group) == 1:
            wrapped = _wrap_single_guarded_function(program, arena, group[0][0], group[0][1])
            if wrapped is not None:
                result.append(wrapped)
            continue
        all_disjoint = all(
            arena.disjoint(group[i][0], group[j][0]) is Proof.YES
            for i in range(len(group))
            for j in range(i + 1, len(group))
        )
        if all_disjoint:
            cases: list[tuple[GuardID, CppFunction | None]] = list(group)
            remainder = arena.not_(arena.or_(*(g for g, _ in group)))
            if arena.satisfiable(remainder) is not Proof.NO:
                cases.append((remainder, None))
            wrapped = guarded_function(program, arena, arena.true(), cases)
            if wrapped is not None:
                result.append(wrapped)
        else:
            for guard, fn in group:
                wrapped = _wrap_single_guarded_function(program, arena, guard, fn)
                if wrapped is not None:
                    result.append(wrapped)
    return result


def _prune_and_collapse_global_vars(items: list[CppGlobalVar]) -> list[CppGlobalVar]:
    """Prune empty #ifdef/#endif groups and collapse identical 2-arm module variable defs."""
    stack: list[list[tuple[str, list[CppGlobalVar]]]] = []
    root: list[CppGlobalVar] = []

    def _emit_to_current(item: CppGlobalVar) -> None:
        if stack:
            stack[-1][-1][1].append(item)
        else:
            root.append(item)

    def _gv_sig(gv: CppGlobalVar) -> tuple[object, ...]:
        return (gv.name, gv.type, gv.is_extern, gv.is_static, gv.module_name, gv.init)

    for item in items:
        d = item.preproc_directive.strip()
        if d.startswith("#if"):
            stack.append([(item.preproc_directive, [])])
        elif d.startswith(("#elif", "#else")) and stack:
            stack[-1].append((item.preproc_directive, []))
        elif d.startswith("#endif") and stack:
            arms = stack.pop()
            non_dir_arms = [
                [x for x in arm_items if not x.preproc_directive]
                for _dir_text, arm_items in arms
            ]
            if all(not nd for nd in non_dir_arms):
                continue
            if (
                len(arms) == 2
                and arms[1][0].strip().startswith("#else")
                and len(arms[0][1]) == 1
                and len(arms[1][1]) == 1
                and not arms[0][1][0].preproc_directive
                and not arms[1][1][0].preproc_directive
                and _gv_sig(arms[0][1][0]) == _gv_sig(arms[1][1][0])
            ):
                _emit_to_current(arms[0][1][0])
                continue
            for dir_text, arm_items in arms:
                _emit_to_current(CppGlobalVar(preproc_directive=dir_text, is_extern=False))
                for sub in arm_items:
                    _emit_to_current(sub)
            _emit_to_current(item)
        else:
            _emit_to_current(item)

    while stack:
        arms = stack.pop()
        for dir_text, arm_items in arms:
            _emit_to_current(CppGlobalVar(preproc_directive=dir_text, is_extern=False))
            for sub in arm_items:
                _emit_to_current(sub)
    return root


def _try_lower_entry_impl_and_stubs(
    program: BoundProgram,
    arena: GuardArena,
    root_id: NodeID,
    proc: ProcedurePlan,
    entry_items: list[SourceChild],
    int_width: int,
    real_width: int,
    source_path: str,
    hoisted_map: Mapping[EntityID, str],
    hoisted_equiv_map: Mapping[object, str],
    hoisted_assign_map: Mapping[str, str],
    finit_local_zero: bool,
) -> list[tuple[GuardID, CppFunction]] | None:
    """Lower an eligible ENTRY subroutine to one static ``_impl`` plus 1-line stubs."""

    from alforce.abi.calling import param_void_ptr_name
    from alforce.cpp_ir.cpp_types import (
        is_poly_cpp_type,
        is_ptr_array_descriptor_type,
        is_scalar_descriptor_type,
        is_void_cpp_type,
    )
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import CppFunctionCall
    from alforce.cpp_ir.nodes import CppParam
    from alforce.hir.semantic_plans import ResultProtocol

    if any(isinstance(rc.value, ResultProtocol) for rc in proc.result.cases):
        return None
    entry_plans: list[tuple[int, str, ProcedurePlan]] = []
    for e_idx, e_item in enumerate(entry_items):
        ep = program.procedure_plan_for_node(e_item.node_id)
        if ep is None or any(isinstance(rc.value, ResultProtocol) for rc in ep.result.cases):
            return None
        enode = program.node(e_item.node_id).syntax.source
        ename = source_scalar_str(enode, "name").strip().lower()
        entry_plans.append((e_idx, ename, ep))
    if not entry_plans:
        return None

    prim_sig = lower_bound_procedure(
        program, arena, root_id, proc, int_width, real_width, source_path, skip_body=True
    )
    if prim_sig.guard_arms or prim_sig.guarded_return_type is not None or prim_sig.is_bind_c:
        return None
    prim_ret_s = emit_type(prim_sig.return_type)

    all_sigs: list[tuple[int, GuardID, CppFunction]] = [(-1, proc.guard, prim_sig)]
    for ei, ename, ep in entry_plans:
        esig = lower_bound_procedure(
            program,
            arena,
            root_id,
            proc,
            int_width,
            real_width,
            source_path,
            entry_plan=ep,
            entry_index=ei,
            entry_name=ename,
            skip_body=True,
        )
        if (
            esig.guard_arms
            or esig.guarded_return_type is not None
            or esig.is_bind_c
            or emit_type(esig.return_type) != prim_ret_s
        ):
            return None
        all_sigs.append((ei, ep.guard, esig))

    union_keys: list[tuple[bool, str]] = []
    union_by_key: dict[tuple[bool, str], CppParam] = {}
    key_counts: dict[tuple[bool, str], int] = {}
    sig_key_sets: list[set[tuple[bool, str]]] = []

    for _, _, sig in all_sigs:
        skeys: set[tuple[bool, str]] = set()
        for p in sig.params:
            if (
                p.guard_arms
                or p.alloc_char_len_name
                or p.alloc_char_dummy_len_name
                or p.is_optional
                or p.is_bind_c_byaddr
                or p.is_proc_pointer
                or p.is_value
                or p.resets_default_init
                or p.is_intent_out
                or p.is_allocatable
                or is_scalar_descriptor_type(p.type)
                or is_ptr_array_descriptor_type(p.type)
                or is_poly_cpp_type(p.type)
            ):
                return None
            k = (p.is_void_ptr, param_void_ptr_name(p) if p.is_void_ptr else (p.cpp_name or p.name))
            if k in skeys:
                return None
            skeys.add(k)
            if k not in union_by_key:
                union_keys.append(k)
                union_by_key[k] = p
                key_counts[k] = 1
            else:
                prev = union_by_key[k]
                if (
                    emit_type(prev.type) != emit_type(p.type)
                    or prev.is_value_copy != p.is_value_copy
                    or prev.is_const != p.is_const
                ):
                    return None
                key_counts[k] += 1
        sig_key_sets.append(skeys)

    total_entries = len(all_sigs)
    seen_dummy_eids: set[EntityID] = set()
    dummy_eid_counts: dict[EntityID, int] = {}
    extra_slot_groups: list[object] = []

    for sg in proc.formal_slots:
        if len(sg.cases) != 1:
            return None
        (sc,) = sg.cases
        deid = sc.value.dummy_entity
        seen_dummy_eids.add(deid)
        dummy_eid_counts[deid] = dummy_eid_counts.get(deid, 0) + 1

    for _, _, ep in entry_plans:
        for sg in ep.formal_slots:
            if len(sg.cases) != 1:
                return None
            (sc,) = sg.cases
            deid = sc.value.dummy_entity
            dummy_eid_counts[deid] = dummy_eid_counts.get(deid, 0) + 1
            if deid not in seen_dummy_eids:
                seen_dummy_eids.add(deid)
                extra_slot_groups.append(sg)

    nullable_dummy_eids = {
        eid for eid, cnt in dummy_eid_counts.items() if cnt < total_entries
    }

    proc_lname = program.single_name_for(proc.procedure).emitted_name
    impl_name = f"_f2c_impl_{proc_lname}"
    impl_fn = lower_bound_procedure(
        program,
        arena,
        root_id,
        proc,
        int_width,
        real_width,
        source_path,
        hoisted_save_entities=hoisted_map,
        hoisted_equiv_buffers=hoisted_equiv_map,
        hoisted_assign_vars=hoisted_assign_map,
        finit_local_zero=finit_local_zero,
        entry_impl_name=impl_name,
        entry_extra_slot_groups=extra_slot_groups,
        entry_nullable_dummy_eids=nullable_dummy_eids,
        entry_dispatch_indices=[ei for ei, _, _ in entry_plans],
    )

    out_fns: list[tuple[GuardID, CppFunction]] = [(proc.guard, impl_fn)]
    for (ei, guard, sig), skeys in zip(all_sigs, sig_key_sets):
        call_args: list[CppExpression] = [CppLiteral(value=str(ei), lit_type="INTEGER")]
        for up in impl_fn.params[1:]:
            k = (up.is_void_ptr, param_void_ptr_name(up) if up.is_void_ptr else (up.cpp_name or up.name))
            if k in skeys:
                call_args.append(CppVariableRef(name=k[1]))
            elif up.is_void_ptr:
                call_args.append(CppLiteral(value="nullptr", lit_type="OTHER"))
            else:
                call_args.append(CppLiteral(value="0", lit_type="INTEGER"))
        call_expr = CppFunctionCall(name=impl_name, args=call_args)
        stub_stmt: CppStatement = (
            CppExprStmt(expr_obj=call_expr)
            if is_void_cpp_type(sig.return_type)
            else CppReturn(value_expr=call_expr)
        )
        out_fns.append((guard, CppFunction(
            name=sig.name,
            module_name=sig.module_name,
            return_type=sig.return_type,
            params=sig.params,
            body=[stub_stmt],
            early_decls=[],
            is_program=False,
            is_bind_c=False,
            skip_void_deref=True,
            source_file=source_path,
            source_unit=sig.source_unit,
        )))
    return out_fns


def lower_bound_program(
    emit_ctx: EmissionContext,
    *,
    int_width: int,
    real_width: int,
    output_dirs: Mapping[Path, str],
    f2cmod_headers: Mapping[FileID, str] | None = None,
    gfortran_vtab_orders: Mapping[tuple[str, str], Sequence[str]] | None = None,
    diagnostics: DiagnosticCollector | None = None,
) -> list[CppTranslationUnit]:
    """Lower all root PROGRAM units in a sealed BoundProgram into CppTranslationUnits."""
    return _lower_bound_program_impl(
        emit_ctx,
        int_width=int_width,
        real_width=real_width,
        output_dirs=output_dirs,
        f2cmod_headers=f2cmod_headers,
        gfortran_vtab_orders=gfortran_vtab_orders,
        diagnostics=diagnostics,
    )


def _lower_bound_program_impl(
    emit_ctx: EmissionContext,
    *,
    int_width: int,
    real_width: int,
    output_dirs: Mapping[Path, str],
    f2cmod_headers: Mapping[FileID, str] | None = None,
    gfortran_vtab_orders: Mapping[tuple[str, str], Sequence[str]] | None = None,
    diagnostics: DiagnosticCollector | None = None,
) -> list[CppTranslationUnit]:
    default_int_width = int_width
    default_real_width = real_width
    program = emit_ctx.bound_program
    arena = program.guard_arena()
    external_file_set = frozenset(program.external_file_ids)
    f2cmod_headers_map = f2cmod_headers or {}
    by_path: dict[str, tuple[FileID, set[FileID], list[NodeID]]] = {}
    ext_by_file: dict[FileID, list[NodeID]] = {}
    file_has_module_unit = {}
    for root_node in program.root_nodes():
        fid = root_node.node_id.origin.file_id
        r_tag = root_node.node_id.structural_path[1] if len(root_node.node_id.structural_path) > 1 else ""
        if r_tag in ("Module", "Submodule"):
            file_has_module_unit[fid] = True
        if fid in external_file_set:
            ext_by_file.setdefault(fid, []).append(root_node.node_id)
        else:
            spath = program.source_path(fid)
            if spath not in by_path:
                by_path[spath] = (fid, {fid}, [root_node.node_id])
            else:
                _pfid, fset, rids = by_path[spath]
                fset.add(fid)
                rids.append(root_node.node_id)
    ext_structs = {}
    ext_globals = {}
    ext_fwd_decls = {}
    ext_deps = {}
    file_header_deps: dict[FileID, set[FileID]] = {}
    for _eid_exp, exp_plan in program.exports:
        f_exp = exp_plan.owner.owner_node.origin.file_id
        file_header_deps.setdefault(f_exp, set()).update(exp_plan.header_dependencies)

    max_common_bytes: dict[str, int] = {}
    common_storage_by_file: dict[FileID, list[StoragePlan]] = {}
    storage_by_owner_scope: dict[ScopeID, list[StoragePlan]] = {}
    first_owner_by_node: dict[NodeID, ScopeID] = {}
    for splan in program.storage:
        storage_by_owner_scope.setdefault(splan.owner, []).append(splan)
        first_owner_by_node.setdefault(splan.owner.owner_node, splan.owner)
        if splan.storage_id.kind is StorageKind.COMMON:
            common_storage_by_file.setdefault(splan.owner.file_id, []).append(splan)
            sz = max(
                (int(c.value.byte_count) for c in splan.byte_size.cases if isinstance(c.value, StaticByteExtent)),
                default=1,
            )
            max_common_bytes[splan.common_block_name] = max(
                max_common_bytes.get(splan.common_block_name, 0),
                max(1, sz),
            )

    omp_lib_guards_by_file: dict[FileID, list[GuardID]] = {}
    for bn in program.nodes:
        if (
            bn.syntax.source.syntax_class is SourceSyntaxClass.USESTMT
            and source_scalar_str(bn.syntax.source, "module_name", "").strip().lower() == "omp_lib"
        ):
            omp_lib_guards_by_file.setdefault(bn.node_id.origin.file_id, []).append(bn.source_guard)

    call_ops_by_file: dict[FileID, list[CallPlan]] = {}
    for plan_id, operation in program.operations:
        if isinstance(operation, CallPlan) and isinstance(plan_id.owner, OperationID):
            call_ops_by_file.setdefault(plan_id.owner.node_id.origin.file_id, []).append(operation)

    cond_macro_names: set[str] = set()
    for _aid_m, _dtext_m in program.arm_directives:
        cond_macro_names.update(_value_referenced_macro_names(_dtext_m))

    layouts_by_file: dict[FileID, list[TypeLayout]] = {}
    for ly in program.layouts:
        if ly.type_id.defining_entity.kind is EntityKind.DERIVED_TYPE:
            layouts_by_file.setdefault(ly.type_id.defining_entity.scope.file_id, []).append(ly)

    source_invalid_by_scope: dict[ScopeID, list[GuardID]] = {}
    file_invalid_recs: dict[FileID, list[GuardID]] = {}
    for rec in program.invalid_subdomains:
        if rec.status is ConfigDomainStatus.SOURCE_INVALID:
            source_invalid_by_scope.setdefault(rec.scope_id, []).append(rec.guard)
        if rec.status in (
            ConfigDomainStatus.INPUT_MISSING,
            ConfigDomainStatus.SOURCE_INVALID,
        ):
            file_invalid_recs.setdefault(rec.scope_id.file_id, []).append(rec.guard)

    units: list[CppTranslationUnit] = []
    ordered_files: list[tuple[FileID, set[FileID], list[NodeID]]] = [
        (fid, {fid}, rids) for fid, rids in ext_by_file.items()
    ] + list(by_path.values())
    for file_id, tu_file_ids, root_ids in ordered_files:
        if file_id in f2cmod_headers_map:
            continue
        is_ext_file = file_id in external_file_set
        fopts = program.compile_options_or_none(file_id)
        if fopts is not None:
            int_width = fopts.int_width
            real_width = fopts.real_width
            finit_local_zero = fopts.finit_local_zero
        else:
            int_width = default_int_width
            real_width = default_real_width
            finit_local_zero = False
        source_path = program.source_path(file_id)
        pending_functions: list[tuple[GuardID, CppFunction]] = []

        def append_procedure(guard: GuardID, fn: CppFunction) -> None:
            # Signatures and bodies are lowered within the procedure domain;
            # file-scope coalescing merges mutually exclusive alternatives once
            # every procedure in the TU has been lowered.
            pending_functions.append((guard, fn))

        global_vars: list[CppGlobalVar] = []
        has_module_unit = False

        if not is_ext_file:
            _emitted_macro_lines: list[str] = []
            _seen_md: set[tuple[tuple[str, ...], str]] = set()
            _open_conds: list[str] = []
            for fid_u in tu_file_ids:
                for md_conds, md_name, md_text in program.macro_directives_for_file(fid_u):
                    if md_name not in cond_macro_names and not program.is_macro_operand_name(md_name):
                        continue
                    # Only emit when all enclosing conditions are standalone #if/#ifdef/#ifndef
                    # (skip #elif/#else arms whose preceding arm isn't reconstructed here).
                    if any(
                        c.lstrip().startswith(("#elif", "#else"))
                        for c in md_conds
                    ):
                        continue
                    if (md_conds, md_text) in _seen_md:
                        continue
                    _seen_md.add((md_conds, md_text))
                    # Keep shared enclosing #if/#ifndef prefix open (critical for
                    # header include guards like #if !defined PRIMA_PPF_H / #define PRIMA_PPF_H).
                    shared = 0
                    while (
                        shared < len(_open_conds)
                        and shared < len(md_conds)
                        and _open_conds[shared] == md_conds[shared]
                    ):
                        shared += 1
                    while len(_open_conds) > shared:
                        _emitted_macro_lines.append("#endif")
                        _open_conds.pop()
                    for c in md_conds[shared:]:
                        _emitted_macro_lines.append(c)
                        _open_conds.append(c)
                    _emitted_macro_lines.append(md_text)
            while _open_conds:
                _emitted_macro_lines.append("#endif")
                _open_conds.pop()
            if _emitted_macro_lines:
                global_vars.append(
                    CppGlobalVar(
                        preproc_directive="\n".join(_emitted_macro_lines),
                        is_extern=False,
                        is_static=False,
                    )
                )

            omp_guards = [
                g
                for fid_u in tu_file_ids
                for g in omp_lib_guards_by_file.get(fid_u, ())
            ]
            if omp_guards:
                omp_g = arena.or_(*omp_guards)
                if omp_g == arena.true():
                    global_vars.append(CppGlobalVar(preproc_directive="#include <omp.h>", is_extern=False, is_static=True))
                else:
                    from alforce.lowering.bound_guards import guarded_statements
                    from alforce.cpp_ir.emitter import _emit_statement

                    g_stmts = guarded_statements(
                        program,
                        arena,
                        arena.true(),
                        [(omp_g, [CppPreprocDirective(text="#include <omp.h>")]), (arena.not_(omp_g), [])],
                    )
                    rendered_lines: list[str] = []
                    for gs in g_stmts:
                        _emit_statement(gs, rendered_lines, indent=0)
                    if rendered_lines:
                        global_vars.append(
                            CppGlobalVar(preproc_directive="\n".join(rendered_lines), is_extern=False, is_static=True)
                        )

        tu_common_blocks: list[CppCommonBlock] = []
        if not is_ext_file and max_common_bytes:
            proc_abi_syms: set[str] = set()
            for rid in root_ids:
                p_plan = program.procedure_plan_for_node(rid)
                if p_plan is not None and not p_plan.module_name:
                    proc_abi_syms.add(p_plan.fixed_abi_name)
            tu_commons: dict[str, str] = {}
            abi_t_cb = abi_target_for_program(program)
            for fid_u in tu_file_ids:
                for splan in common_storage_by_file.get(fid_u, ()):
                    sym = splan.common_abi_name or common_abi_symbol(splan.common_block_name, target=abi_t_cb)
                    if sym not in proc_abi_syms:
                        tu_commons.setdefault(sym, splan.common_block_name)
            for sym, bname in sorted(tu_commons.items()):
                cb_sz = max_common_bytes.get(bname, 1)
                tu_common_blocks.append(CppCommonBlock(name=bname, cpp_name=sym, size=cb_sz))
                global_vars.append(
                    CppGlobalVar(
                        preproc_directive=(
                            f"#ifndef F2C_COMMON_DEF_{sym}\n"
                            f"#define F2C_COMMON_DEF_{sym}\n"
                            f'extern "C" {{ alignas(16) F2C_ATTR_COMMON_BA char {sym}[{cb_sz}]; }}\n'
                            f"#endif"
                        ),
                        is_extern=False,
                    )
                )
        for root_id in root_ids:
            emitted_entities: set[EntityID] = set()
            bnode = program.node(root_id)
            emit_ctx.emitted_nodes.add(root_id)
            emit_ctx.node_position = root_id
            unit_tag = bnode.node_id.structural_path[1] if len(bnode.node_id.structural_path) > 1 else ""
            if unit_tag == "BlockData":
                if not is_ext_file:
                    bd_scope = first_owner_by_node.get(root_id)
                    if bd_scope is not None:
                        bd_bindings = lower_scope_storage_bindings(
                            program,
                            arena,
                            bd_scope,
                            int_width,
                            real_width,
                            emitted_entities,
                            include_entry_shared_results=False,
                            iife_capture="&",
                        )
                        bd_data_stmts = lower_scope_data_initializations(
                            program,
                            arena,
                            bd_scope,
                            int_width,
                            real_width,
                            wrap_static_once=False,
                        )
                        if bd_data_stmts:
                            bd_init_iife = CppIifeExpr(
                                stmts=[*bd_bindings, *bd_data_stmts, CppReturn(value_expr=CppLiteral(value="true"))],
                                return_type=CppFundamentalType("bool", 1),
                                capture="",
                            )
                            global_vars.append(
                                CppGlobalVar(
                                    name=f"_f2c_blockdata_init_{len(global_vars)}",
                                    type=CppFundamentalType("bool", 1),
                                    is_extern=False,
                                    is_static=True,
                                    init=bd_init_iife.render(),
                                )
                            )
                continue
            if unit_tag in ("Module", "Submodule"):
                has_module_unit = True
                unit_syntax = bnode.syntax.source
                mod_name = source_scalar_str(unit_syntax, "name", "").lower()
                mod_state = BoundLoweringState(unit_name=mod_name, is_function=False, is_module_scope=True)
                mod_body = source_single_field(unit_syntax, "unit_body")
                mod_gvs: list[CppGlobalVar] = []
                mod_scope_early = first_owner_by_node.get(root_id)
                if mod_scope_early is not None:
                    mod_eq_prefix = f"_f2c_mod_{mod_name}_equiv_"
                    for ms in lower_scope_storage_bindings(
                        program,
                        arena,
                        mod_scope_early,
                        int_width,
                        real_width,
                        emitted_entities,
                        include_entry_shared_results=False,
                        iife_capture="",
                        equiv_prefix=mod_eq_prefix,
                    ):
                        if isinstance(ms, CppVarDecl):
                            if is_ext_file:
                                if isinstance(ms.type, CppReferenceType):
                                    mod_gvs.append(
                                        CppGlobalVar(
                                            name=ms.name,
                                            type=ms.type,
                                            is_extern=True,
                                            is_static=False,
                                            module_name=mod_name,
                                            init=None,
                                            ref_init=None,
                                        )
                                    )
                                continue
                            is_equiv_buf = (
                                (isinstance(ms.type, CppTemplateType) and ms.type.kind == "raw_byte_buffer")
                                or (
                                    isinstance(ms.type, CppArrayType)
                                    and ms.type.is_c_array
                                    and ms.name.startswith(mod_eq_prefix)
                                )
                            )
                            if isinstance(ms.type, CppReferenceType):
                                from alforce.lowering.bound_stmt import _modules_with_preproc_decls

                                is_view_only = (
                                    unit_tag == "Module"
                                    and not is_ext_file
                                    and mod_name not in _modules_with_preproc_decls(program)
                                    and bool(ms.common_block_sym)
                                )
                                mod_gvs.append(
                                    CppGlobalVar(
                                        name=ms.name,
                                        type=ms.type,
                                        is_extern=(unit_tag != "Submodule"),
                                        is_static=(unit_tag == "Submodule"),
                                        module_name="" if unit_tag == "Submodule" else mod_name,
                                        alignas=ms.alignas,
                                        init=None,
                                        ref_init=ms.init_expr,
                                        is_common_view_only=is_view_only,
                                        common_block_sym=ms.common_block_sym,
                                        common_byte_offset=ms.common_byte_offset,
                                    )
                                )
                            else:
                                gv_init_m = ms.init_expr.render() if ms.init_expr is not None else "{}"
                                mod_gvs.append(
                                    CppGlobalVar(
                                        name=ms.name,
                                        type=ms.type,
                                        is_extern=False if is_equiv_buf else (unit_tag != "Submodule"),
                                        is_static=True if is_equiv_buf else (unit_tag == "Submodule"),
                                        module_name="" if (is_equiv_buf or unit_tag == "Submodule") else mod_name,
                                        alignas=ms.alignas,
                                        init=gv_init_m,
                                    )
                                )
                mod_decl_init_stmts: list[CppStatement] = []
                mod_local_static_names: set[str] = (
                    {
                        np_ms.emitted_name
                        for np_ms in program.names
                        if np_ms.entity.kind is EntityKind.DATA
                        and np_ms.entity.scope.owner_node == root_id
                        and not np_ms.module_name
                        and np_ms.emitted_name
                        and not (
                            program.has_entity(np_ms.entity)
                            and any(
                                rc.value.component
                                for decl in program.entity(np_ms.entity).declarations
                                for rc in decl.role.cases
                            )
                        )
                    }
                    if not is_ext_file
                    else set()
                )
                seen_constexpr_gvs: set[str] = {
                    gv.name
                    for gv in (*global_vars, *mod_gvs)
                    if gv.is_constexpr or gv.is_constexpr_def
                }
                if isinstance(mod_body, SourceUnitBodySyntax):
                    for body_item in mod_body.source_order:
                        if body_item.phase is SourceUnitBodyPhase.SPECIFICATION:
                            mod_stmts: list[CppStatement] = []
                            lower_bound_body_item(
                                program, arena, body_item.child,
                                int_width, real_width, emitted_entities, mod_stmts,
                                state=mod_state,
                            )
                            for ms in mod_stmts:
                                if isinstance(ms, CppPreprocDirective):
                                    mod_gvs.append(
                                        CppGlobalVar(
                                            preproc_directive=ms.text,
                                            is_extern=False,
                                        )
                                    )
                                elif isinstance(ms, CppVarDecl) and ms.is_constexpr and not is_ext_file:
                                    from alforce.abi.mangle import safe_ident as _safe_ident_gv
                                    safe_gv_name = _safe_ident_gv(ms.name)
                                    if ms.init_expr is not None and safe_gv_name not in seen_constexpr_gvs:
                                        seen_constexpr_gvs.add(safe_gv_name)
                                        mod_gvs.append(
                                            CppGlobalVar(
                                                name=safe_gv_name,
                                                type=ms.type,
                                                is_extern=False,
                                                is_static=False,
                                                is_constexpr=False,
                                                is_constexpr_def=True,
                                                module_name="",
                                                init=ms.init_expr.render(),
                                            )
                                        )
                                elif isinstance(ms, CppVarDecl) and not ms.is_constexpr:
                                    if is_ext_file:
                                        mod_gvs.append(
                                            CppGlobalVar(
                                                name=ms.name,
                                                type=ms.type,
                                                is_extern=True,
                                                is_static=False,
                                                module_name=mod_name,
                                                init=None,
                                            )
                                        )
                                        continue
                                    gv_init = ms.init
                                    if not gv_init:
                                        if ms.init_expr is not None:
                                            rendered_init = ms.init_expr.render()
                                            if (
                                                isinstance(ms.type, CppArrayType)
                                                and not ms.init_is_scalar_fill
                                                and "{" in rendered_init
                                                and not rendered_init.startswith("{")
                                                and (rendered_init.endswith("}") or rendered_init.endswith("})"))
                                                and "[" not in rendered_init[:rendered_init.index("{")]
                                            ):
                                                gv_init = rendered_init[
                                                    rendered_init.index("{"):rendered_init.rindex("}") + 1
                                                ]
                                            else:
                                                gv_init = rendered_init
                                        else:
                                            gv_init = "{}"
                                    from alforce.type_mapping import module_array_is_farrs

                                    is_file_static = (
                                        unit_tag == "Submodule" or ms.name in mod_local_static_names
                                    )
                                    eff_gv_mod = "" if is_file_static else mod_name
                                    if (
                                        isinstance(ms.type, CppArrayType)
                                        and ms.type.extents
                                        and not ms.init_is_scalar_fill
                                        and module_array_is_farrs(ms.type)
                                        and gv_init
                                        and not gv_init.lstrip().startswith("{")
                                    ):
                                        mod_decl_init_stmts.append(
                                            CppExprStmt(
                                                expr_obj=CppBinaryOp(
                                                    left=CppVariableRef(
                                                        name=ms.name,
                                                        module_name=eff_gv_mod,
                                                    ),
                                                    op=" = ",
                                                    right=(
                                                        ms.init_expr
                                                        if ms.init_expr is not None
                                                        else CppLiteral(value=gv_init)
                                                    ),
                                                )
                                            )
                                        )
                                        gv_init = "{}"
                                    elif (
                                        isinstance(ms.type, CppStringType)
                                        and ms.type.pointer_view
                                        and ms.init_expr is not None
                                    ):
                                        mod_decl_init_stmts.append(
                                            CppExprStmt(
                                                expr_obj=CppMethodCall(
                                                    target=CppVariableRef(
                                                        name=ms.name,
                                                        module_name=eff_gv_mod,
                                                    ),
                                                    method="bind_to" if ms.type.deferred else "bind_address",
                                                    args=[ms.init_expr],
                                                )
                                            )
                                        )
                                        gv_init = "{}"
                                    mod_gvs.append(
                                        CppGlobalVar(
                                            name=ms.name,
                                            type=ms.type,
                                            is_extern=(not is_file_static),
                                            is_static=is_file_static,
                                            module_name=eff_gv_mod,
                                            init=gv_init,
                                        )
                                    )
                for ms in lower_bound_implicit_decls(
                    program, root_id, int_width, real_width, emitted_entities, state=mod_state
                ):
                    if isinstance(ms, CppVarDecl) and not ms.is_constexpr:
                        mod_gvs.append(
                            CppGlobalVar(
                                name=ms.name,
                                type=ms.type,
                                is_extern=(unit_tag != "Submodule"),
                                is_static=(unit_tag == "Submodule"),
                                module_name="" if unit_tag == "Submodule" else mod_name,
                                init=None if is_ext_file else (ms.init or (ms.init_expr.render() if ms.init_expr is not None else "{}")),
                            )
                        )
                global_vars.extend(_prune_and_collapse_global_vars(mod_gvs))
                if not is_ext_file:
                    mod_scope = first_owner_by_node.get(root_id)
                    if mod_scope is not None:
                        seen_init_eids: set[EntityID] = set()
                        for sp in storage_by_owner_scope.get(mod_scope, ()):
                            if sp.storage_id.kind not in (
                                StorageKind.EQUIVALENCE,
                                StorageKind.COMMON,
                            ):
                                continue
                            for mem in sp.members:
                                if mem.entity in seen_init_eids:
                                    continue
                                seen_init_eids.add(mem.entity)
                                m_ent = program.entity(mem.entity)
                                if not m_ent.declarations:
                                    continue
                                mb = m_ent.declarations[0]
                                if any(c.value.parameter for c in mb.role.cases):
                                    continue
                                init_v = guarded_case_value_or_none(mb.initializer, mb.guard, program.guard_arena())
                                if isinstance(init_v, Initializer) and init_v.source_nodes:
                                    m_rhs = lower_bound_expr(program, init_v.source_nodes[0], int_width, real_width)
                                    m_np = program.single_name_for(mem.entity)
                                    from alforce.lowering.bound_stmt import module_var_ref_expr

                                    mod_decl_init_stmts.append(
                                        CppExprStmt(
                                            expr_obj=CppBinaryOp(
                                                left=module_var_ref_expr(program, mem.entity, m_np),
                                                op=" = ",
                                                right=m_rhs,
                                            )
                                        )
                                    )
                    mod_data_stmts = (
                        lower_scope_data_initializations(
                            program, arena, mod_scope, int_width, real_width, wrap_static_once=False
                        )
                        if mod_scope is not None
                        else []
                    )
                    if mod_decl_init_stmts or mod_data_stmts:
                        mod_init_iife = CppIifeExpr(
                            stmts=[*mod_decl_init_stmts, *mod_data_stmts, CppReturn(value_expr=CppLiteral(value="true"))],
                            return_type=CppFundamentalType("bool", 1),
                            capture="",
                        )
                        global_vars.append(
                            CppGlobalVar(
                                name=f"_f2c_tu_data_init_{len(global_vars)}",
                                type=CppFundamentalType("bool", 1),
                                is_extern=False,
                                is_static=True,
                                init=mod_init_iife.render(),
                            )
                        )
                continue
            proc = program.procedure_plan_for_node(root_id)
            if proc is not None:
                if proc.linkage is LinkageKind.INTERNAL:
                    continue
                # A procedure whose entire guard is proven SOURCE_INVALID in its
                # own scope (e.g. unsupported imported kind on its result or a
                # dummy parameter) has no valid ABI in this build target.
                if proc.guard != arena.true():
                    inv_gs = source_invalid_by_scope.get(proc.owner)
                    if inv_gs:
                        invalid = arena.or_(*inv_gs)
                        if invalid != arena.false() and arena.implies(proc.guard, invalid) is Proof.YES:
                            continue

                def _collect_entry_items() -> list[SourceChild]:
                    from alforce.hir.semantic_builder import (
                        source_field as _sf,
                        source_scalar_bool as _ssb,
                        source_single_field as _ssf,
                    )

                    items = [
                        e_item for e_item in _sf(bnode.syntax.source, "entries")
                        if isinstance(e_item, SourceChild)
                    ]
                    if not items:
                        ub = _ssf(bnode.syntax.source, "unit_body")
                        if isinstance(ub, SourceUnitBodySyntax):
                            items = [
                                bi.child for bi in ub.source_order
                                if bi.phase is SourceUnitBodyPhase.CONTAINED_UNIT
                                and isinstance(bi.child, SourceChild)
                                and program.node(bi.child.node_id).syntax.source.syntax_class in (
                                    SourceSyntaxClass.SUBROUTINE,
                                    SourceSyntaxClass.FUNCTION,
                                )
                                and _ssb(program.node(bi.child.node_id).syntax.source, "is_entry", False)
                            ]
                    return items

                if is_ext_file:
                    append_procedure(
                        proc.guard,
                        lower_bound_procedure(
                            program,
                            arena,
                            root_id,
                            proc,
                            int_width,
                            real_width,
                            source_path,
                            skip_body=True,
                        )
                    )
                    if proc.entry_entities:
                        for e_idx, e_item in enumerate(_collect_entry_items()):
                            ep = program.procedure_plan_for_node(e_item.node_id)
                            if ep is None:
                                continue
                            enode = program.node(e_item.node_id).syntax.source
                            ename = source_scalar_str(enode, "name").strip().lower()
                            append_procedure(
                                ep.guard,
                                lower_bound_procedure(
                                    program,
                                    arena,
                                    root_id,
                                    proc,
                                    int_width,
                                    real_width,
                                    source_path,
                                    entry_plan=ep,
                                    entry_index=e_idx,
                                    entry_name=ename,
                                    skip_body=True,
                                )
                            )
                    continue
                hoisted_map: dict[EntityID, str] = {}
                hoisted_equiv_map: dict[object, str] = {}
                if proc.entry_entities:
                    proc_lname = program.single_name_for(proc.procedure).emitted_name
                    for splan in storage_by_owner_scope.get(proc.owner, ()):
                        if splan.lifetime is not StorageLifetime.SAVED:
                            continue
                        if splan.storage_id.kind is StorageKind.EQUIVALENCE:
                            eq_hname = f"_f2c_save_equiv_{proc_lname}_{len(hoisted_equiv_map)}"
                            hoisted_equiv_map[splan.storage_id] = eq_hname
                            eq_sz = max(
                                (int(c.value.byte_count) for c in splan.byte_size.cases if isinstance(c.value, StaticByteExtent)),
                                default=1,
                            )
                            eq_al = max((int(c.value) for c in splan.alignment.cases), default=1)
                            global_vars.append(
                                CppGlobalVar(
                                    name=eq_hname,
                                    type=CppTemplateType(
                                        kind="raw_byte_buffer",
                                        name=raw_byte_buffer_type_name(eq_sz),
                                    ),
                                    is_extern=False,
                                    is_static=True,
                                    alignas=str(eq_al) if eq_al > 1 else "",
                                    init="{}",
                                )
                            )
                            continue
                        if not splan.members:
                            continue
                        seid = splan.members[0].entity
                        sent = program.entity(seid)
                        if not sent.declarations:
                            continue
                        sbdecl = sent.declarations[0]
                        if not sbdecl.type.cases:
                            continue
                        s_role = guarded_case_value_or_none(sbdecl.role, sbdecl.guard, program.guard_arena())
                        s_shape = guarded_case_value_or_none(sbdecl.shape, sbdecl.guard, program.guard_arena()) or NoShape()
                        s_cpp_t = decl_cpp_type(
                            guarded_case_value(sbdecl.type, sbdecl.guard, program.guard_arena()), s_shape, s_role, int_width, real_width, program=program
                        )
                        s_emitted = program.single_name_for(seid).emitted_name
                        h_name = f"_f2c_save_{proc_lname}_{s_emitted}"
                        hoisted_map[seid] = h_name
                        # Leave init empty when there is no explicit initializer so _emit_global_var
                        # constructs explicit-shape CppArrayType globals with their (extents[, lbs])
                        # instead of `= {}` (empty 0-element array), while non-arrays still emit `= {}`.
                        s_init = ""
                        s_init_val = guarded_case_value_or_none(sbdecl.initializer, sbdecl.guard, program.guard_arena())
                        if isinstance(s_init_val, Initializer):
                            inodes = s_init_val.source_nodes
                            if inodes and not (s_role and (s_role.pointer or s_role.allocatable)):
                                s_init = lower_bound_expr(program, inodes[0], int_width, real_width).render()
                        global_vars.append(
                            CppGlobalVar(
                                name=h_name,
                                type=s_cpp_t,
                                is_extern=False,
                                is_static=True,
                                init=s_init,
                            )
                        )
                    if hoisted_map or hoisted_equiv_map:
                        hoisted_eq_emitted: set[EntityID] = set()
                        hoisted_eq_bindings = lower_scope_storage_bindings(
                            program,
                            arena,
                            proc.owner,
                            int_width,
                            real_width,
                            hoisted_eq_emitted,
                            hoisted_equiv_buffers=hoisted_equiv_map,
                            include_entry_shared_results=False,
                            iife_capture="&",
                        )
                        entry_data_stmts = lower_scope_data_initializations(
                            program,
                            arena,
                            proc.owner,
                            int_width,
                            real_width,
                            name_overrides=hoisted_map,
                            wrap_static_once=False,
                        )
                        if entry_data_stmts:
                            entry_init_iife = CppIifeExpr(
                                stmts=[*hoisted_eq_bindings, *entry_data_stmts, CppReturn(value_expr=CppLiteral(value="true"))],
                                return_type=CppFundamentalType("bool", 1),
                                capture="",
                            )
                            global_vars.append(
                                CppGlobalVar(
                                    name=f"_f2c_tu_data_init_{len(global_vars)}",
                                    type=CppFundamentalType("bool", 1),
                                    is_extern=False,
                                    is_static=True,
                                    init=entry_init_iife.render(),
                                )
                            )
                if not (hoisted_map or hoisted_equiv_map):
                    common_bindings = lower_scope_storage_bindings(
                        program,
                        arena,
                        proc.owner,
                        int_width,
                        real_width,
                        set(),
                        only_common=True,
                        include_entry_shared_results=False,
                        iife_capture="&",
                    )
                    common_data_stmts = lower_scope_data_initializations(
                        program,
                        arena,
                        proc.owner,
                        int_width,
                        real_width,
                        only_common=True,
                        wrap_static_once=False,
                    )
                    if common_data_stmts:
                        common_init_iife = CppIifeExpr(
                            stmts=[*common_bindings, *common_data_stmts, CppReturn(value_expr=CppLiteral(value="true"))],
                            return_type=CppFundamentalType("bool", 1),
                            capture="",
                        )
                        global_vars.append(
                            CppGlobalVar(
                                name=f"_f2c_tu_data_init_{len(global_vars)}",
                                type=CppFundamentalType("bool", 1),
                                is_extern=False,
                                is_static=True,
                                init=common_init_iife.render(),
                            )
                        )
                hoisted_assign_map: dict[str, str] = {}
                if proc.entry_entities and not (program.fortran_compiler == "ifort" and int_width == 8):
                    proc_lname = program.single_name_for(proc.procedure).emitted_name
                    entry_assign_labels = collect_unit_assign_labels(program, bnode.syntax.source)
                    if entry_assign_labels:
                        saved_names_in_hoist = {
                            program.single_name_for(eid).emitted_name
                            for eid in hoisted_map
                        }
                        for vname in sorted(entry_assign_labels):
                            if vname in saved_names_in_hoist:
                                assign_gname = f"_f2c_save_{proc_lname}__assign_{vname}"
                                hoisted_assign_map[vname] = assign_gname
                                global_vars.append(
                                    CppGlobalVar(
                                        name=assign_gname,
                                        type=CppFundamentalType(default_int_type_name(int_width), int_width),
                                        is_extern=False,
                                        is_static=True,
                                        init="0",
                                    )
                                )
                if proc.entry_entities:
                    entry_items = _collect_entry_items()
                    grouped = _try_lower_entry_impl_and_stubs(
                        program,
                        arena,
                        root_id,
                        proc,
                        entry_items,
                        int_width,
                        real_width,
                        source_path,
                        hoisted_map,
                        hoisted_equiv_map,
                        hoisted_assign_map,
                        finit_local_zero,
                    )
                    if grouped is not None:
                        for fn_guard, grouped_fn in grouped:
                            append_procedure(fn_guard, grouped_fn)
                        continue
                lowered_proc = lower_bound_procedure(
                    program,
                    arena,
                    root_id,
                    proc,
                    int_width,
                    real_width,
                    source_path,
                    hoisted_save_entities=hoisted_map,
                    hoisted_equiv_buffers=hoisted_equiv_map,
                    hoisted_assign_vars=hoisted_assign_map,
                    finit_local_zero=finit_local_zero,
                )
                if (
                    proc.linkage is LinkageKind.FORTRAN_ABI
                    and bool(proc.module_name)
                    and not proc.entry_entities
                    and proc.guard == arena.true()
                    and not lowered_proc.is_program
                    and not lowered_proc.is_static_helper
                    and not lowered_proc.guard_arms
                ):
                    from alforce.hir.semantic_plans import Visibility

                    p_np = program.single_name_for(proc.procedure)
                    if guarded_case_value_or_none(p_np.visibility, proc.guard, arena) is Visibility.PRIVATE:
                        lowered_proc = replace(lowered_proc, is_internal_linkage=True)
                append_procedure(proc.guard, lowered_proc)
                if proc.entry_entities:
                    for e_idx, e_item in enumerate(entry_items):
                        ep = program.procedure_plan_for_node(e_item.node_id)
                        if ep is None:
                            continue
                        enode = program.node(e_item.node_id).syntax.source
                        ename = source_scalar_str(enode, "name").strip().lower()
                        append_procedure(
                            ep.guard,
                            lower_bound_procedure(
                                program, arena, root_id, proc,
                                int_width, real_width, source_path,
                                entry_plan=ep, entry_index=e_idx, entry_name=ename,
                                hoisted_save_entities=hoisted_map,
                                hoisted_equiv_buffers=hoisted_equiv_map,
                                hoisted_assign_vars=hoisted_assign_map,
                                finit_local_zero=finit_local_zero,
                            )
                        )
                continue
            unit_syntax = bnode.syntax.source
            unit_name = source_scalar_str(unit_syntax, "name", "main").lower()
            spec_stmts: list[CppStatement] = []
            exec_stmts: list[CppStatement] = []
            unit_assign_lbls, unit_format_lbls, unit_exit_lbls = collect_unit_labels(program, unit_syntax)
            state = BoundLoweringState(
                unit_name=unit_name,
                is_function=False,
                assign_labels=unit_assign_lbls,
                format_labels=unit_format_lbls,
                reserved_exit_labels=unit_exit_lbls,
                finit_local_zero=finit_local_zero,
                is_program_scope=True,
                scope_id=first_owner_by_node.get(root_id),
            )
            prog_scope = first_owner_by_node.get(root_id)
            if prog_scope is not None:
                if not is_ext_file:
                    prog_common_bindings = lower_scope_storage_bindings(
                        program,
                        arena,
                        prog_scope,
                        int_width,
                        real_width,
                        set(),
                        only_common=True,
                        include_entry_shared_results=False,
                        iife_capture="&",
                    )
                    prog_common_data = lower_scope_data_initializations(
                        program,
                        arena,
                        prog_scope,
                        int_width,
                        real_width,
                        only_common=True,
                        wrap_static_once=False,
                    )
                    if prog_common_data:
                        prog_init_iife = CppIifeExpr(
                            stmts=[*prog_common_bindings, *prog_common_data, CppReturn(value_expr=CppLiteral(value="true"))],
                            return_type=CppFundamentalType("bool", 1),
                            capture="",
                        )
                        global_vars.append(
                            CppGlobalVar(
                                name=f"_f2c_tu_data_init_{len(global_vars)}",
                                type=CppFundamentalType("bool", 1),
                                is_extern=False,
                                is_static=True,
                                init=prog_init_iife.render(),
                            )
                        )
                from alforce.lowering.bound_stmt import emit_use_module_var_aliases

                spec_stmts.extend(
                    emit_use_module_var_aliases(program, root_id, prog_scope, state)
                )
                spec_stmts.extend(
                    lower_scope_storage_bindings(
                        program,
                        arena,
                        prog_scope,
                        int_width,
                        real_width,
                        emitted_entities,
                        include_entry_shared_results=False,
                        iife_capture="&",
                        state=state,
                    )
                )

            body = source_single_field(unit_syntax, "unit_body")
            if isinstance(body, SourceUnitBodySyntax):
                for body_item in body.source_order:
                    if body_item.phase is SourceUnitBodyPhase.CONTAINED_UNIT:
                        continue
                    is_spec_data_assign = False
                    if (
                        body_item.phase is SourceUnitBodyPhase.SPECIFICATION
                        and isinstance(body_item.child, SourceChild)
                    ):
                        b_syn = program.node(body_item.child.node_id).syntax.source
                        b_sp = b_syn.node_id.structural_path
                        is_spec_data_assign = (
                            len(b_sp) > 1
                            and str(b_sp[1]) == "DataStmt"
                            and is_assignment_shaped_data_stmt(b_syn)
                        )
                    target = (
                        spec_stmts
                        if body_item.phase is SourceUnitBodyPhase.SPECIFICATION and not is_spec_data_assign
                        else exec_stmts
                    )
                    lower_bound_body_item(
                        program,
                        arena,
                        body_item.child,
                        int_width,
                        real_width,
                        emitted_entities,
                        target,
                        state=state,
                        enclosing_guard=bnode.source_guard,
                    )
            else:
                for fname, target in (("specification", spec_stmts), ("execution", exec_stmts)):
                    fld_val = source_single_field(unit_syntax, fname)
                    lower_bound_body_item(
                        program,
                        arena,
                        fld_val,
                        int_width,
                        real_width,
                        emitted_entities,
                        target,
                        state=state,
                    )

            from alforce.lowering.bound_omp import (
                build_omp_scope_context,
                reattach_pending_omp_directives,
            )
            exec_stmts = reattach_pending_omp_directives(
                exec_stmts,
                scope_ctx=build_omp_scope_context(program, state.scope_id),
            )
            from alforce.lowering.bound_stmt import (
                collect_numeric_alloc_array_names,
                fuse_alloc_zero_stmts,
            )
            exec_stmts = fuse_alloc_zero_stmts(
                exec_stmts,
                collect_numeric_alloc_array_names(program, emitted_entities),
            )

            implicit_stmts = lower_bound_implicit_decls(
                program, root_id, int_width, real_width, emitted_entities, state=state
            )
            prog_scope = first_owner_by_node.get(root_id)
            prog_data_stmts = (
                lower_scope_data_initializations(
                    program,
                    arena,
                    prog_scope,
                    int_width,
                    real_width,
                    init_id_suffix=unit_name or "main",
                    exclude_common=True,
                )
                if prog_scope is not None
                else []
            )
            from alforce.lowering.bound_call import lower_bound_stmt_func_decl
            from alforce.lowering.bound_guards import guarded_statements
            stmt_funcs: list[CppStatement] = []
            for export in program.exports_for_owner_node(root_id):
                for sf in program.stmt_func_plans_for_scope(export.owner):
                    stmt_funcs.extend(guarded_statements(program, arena, export.guard, [
                        (sf.guard, [lower_bound_stmt_func_decl(program, arena, sf, int_width, real_width)]),
                        (arena.and_(export.guard, arena.not_(sf.guard)), []),
                    ]))
            internal_lambdas = lower_bound_internal_lambdas(
                program, arena, root_id, int_width, real_width, source_path,
                finit_local_zero=finit_local_zero,
            )
            assign_decls: list[CppStatement] = (
                []
                if program.fortran_compiler == "ifort" and int_width == 8
                else [
                    CppVarDecl(
                        name=f"_f2c_assign_{vname}",
                        type=CppFundamentalType(default_int_type_name(int_width), int_width),
                        init_expr=CppLiteral(value="0", lit_type="INTEGER"),
                    )
                    for vname in sorted(state.assign_labels)
                ]
            )
            append_procedure(
                bnode.source_guard,
                CppFunction(
                    name=unit_name,
                    return_type=CppFundamentalType(name="void", size=0),
                    params=[],
                    body=[*assign_decls, *spec_stmts, *implicit_stmts, *prog_data_stmts, *stmt_funcs, *internal_lambdas, *exec_stmts],
                    early_decls=[],
                    is_program=True,
                    source_file=source_path,
                    source_unit=unit_name,
                )
            )
        file_layouts = [
            ly
            for fid_l in tu_file_ids
            for ly in layouts_by_file.get(fid_l, ())
        ]
        layout_by_tid = {ly.type_id: ly for ly in file_layouts}
        ordered_layouts: list[TypeLayout] = []
        visited_tids: set[object] = set()

        def _visit_layout(ly: TypeLayout) -> None:
            if ly.type_id in visited_tids:
                return
            visited_tids.add(ly.type_id)
            for p_gv in ly.parent_types:
                for pc in p_gv.cases:
                    if pc.value in layout_by_tid:
                        _visit_layout(layout_by_tid[pc.value])
            # Scalar pointer/allocatable subcomponents only require a forward
            # declaration of the pointee struct; only parent and value/array
            # edges constrain struct definition ordering.
            for m_gv in ly.members:
                for mc in m_gv.cases:
                    mdecls = program.entity(mc.value.entity).declarations
                    ly_arena = program.guard_arena()
                    m_dom = ly_arena.and_(ly.guard, mc.guard)
                    role_cases = [
                        rc
                        for rc in (mdecls[0].role.cases if mdecls else ())
                        if ly_arena.satisfiable(ly_arena.and_(m_dom, rc.guard)) is not Proof.NO
                    ]
                    shape_cases = [
                        sc
                        for sc in mc.value.shape.cases
                        if ly_arena.satisfiable(ly_arena.and_(m_dom, sc.guard)) is not Proof.NO
                    ]
                    is_weak_ptr = bool(
                        role_cases
                        and all(rc.value.pointer or rc.value.allocatable for rc in role_cases)
                        and all(not isinstance(sc.value, ShapeSpec) for sc in shape_cases)
                    )
                    if is_weak_ptr:
                        continue
                    for tc in mc.value.type.cases:
                        if isinstance(tc.value, DerivedTypeExpr) and tc.value.type_id in layout_by_tid:
                            _visit_layout(layout_by_tid[tc.value.type_id])
            ordered_layouts.append(ly)

        for ly in file_layouts:
            _visit_layout(ly)

        struct_defs: list[CppStructDef] = []

        def _layout_zero_sized(tid: TypeID) -> bool:
            """True when *tid*'s emitted C++ struct is an empty class."""
            # Program-wide HIR authority: the parent may be declared in another
            # source file whose struct lands in a separate header, so this must
            # not consult only the structs already emitted in THIS TU
            # (measured: gap_empty_abstract_parent_cross_file_layout).
            return program.derived_type_is_empty_layout(tid)

        for ly in ordered_layouts:
            def_eid = ly.type_id.defining_entity
            s_name = program.single_name_for(def_eid).emitted_name
            mod_name_str = ""
            if def_eid.scope.kind is ScopeKind.MODULE:
                owner_node = program.node(def_eid.scope.owner_node)
                mod_name_str = source_scalar_str(owner_node.syntax.source, "name", "").lower()
            eff_ly_guard = ly.size.domain
            cpp_members: list[CppStructMember] = []
            def _build_cpp_member_for_case(
                comp: Any, comp_t: TypeExpr, case_guard: GuardID,
            ) -> CppStructMember:
                comp_name = source_scalar_str(
                    program.node(comp.entity.declaration_node).syntax.source, "name"
                ).strip().lower()
                comp_decls = program.entity(comp.entity).declarations
                comp_role = guarded_case_value_or_none(comp_decls[0].role, case_guard, arena) if comp_decls else None
                comp_shape = guarded_case_value_or_none(comp.shape, case_guard, arena) or NoShape()
                m_cpp_type = decl_cpp_type(
                    comp_t, comp_shape, comp_role, int_width, real_width, program=program
                )
                init_str: str | None = None
                init_expr = None
                init_is_scalar_fill = False
                is_comp_alloc = bool(comp_role and comp_role.allocatable)
                is_comp_ptr = bool(comp_role and comp_role.pointer)
                is_comp_proc_ptr = bool(is_comp_ptr and comp_role and comp_role.entity_kind is EntityKind.PROCEDURE)
                is_comp_zero_sized = bool(
                    isinstance(comp_t, DerivedTypeExpr)
                    and isinstance(comp_shape, NoShape)
                    and not is_comp_alloc
                    and not is_comp_ptr
                    and isinstance(m_cpp_type, CppNamedType)
                    and _layout_zero_sized(comp_t.type_id)
                )
                if is_comp_proc_ptr:
                    if comp_decls and comp_decls[0].initializer.cases:
                        init_val = guarded_case_value_or_none(comp_decls[0].initializer, case_guard, arena)
                        if isinstance(init_val, Initializer) and init_val.source_nodes:
                            from alforce.lowering.bound_stmt import lower_proc_target_expr
                            init_expr = lower_proc_target_expr(
                                program, init_val.source_nodes[0], int_width, real_width,
                            )
                elif (
                    is_comp_alloc
                    or (is_comp_ptr and getattr(m_cpp_type, "owning_descriptor", False))
                ) and isinstance(m_cpp_type, CppArrayType):
                    init_str = "{}"
                elif (
                    is_comp_ptr
                    and not is_comp_proc_ptr
                    and isinstance(comp_shape, NoShape)
                    and comp_decls
                    and comp_decls[0].initializer.cases
                ):
                    p_init_val = guarded_case_value_or_none(comp_decls[0].initializer, case_guard, arena)
                    if isinstance(p_init_val, Initializer) and p_init_val.source_nodes:
                        ptgt_nid = p_init_val.source_nodes[0]
                        ptgt_bnode = program.node(ptgt_nid)
                        ptgt_ref = (
                            next((r for r in ptgt_bnode.records if isinstance(r, ReferenceID)), None)
                            if isinstance(ptgt_bnode.records, tuple)
                            else None
                        )
                        ptgt_eid = (
                            guarded_case_value_or_none(program.reference(ptgt_ref).targets, case_guard, arena)
                            if ptgt_ref is not None
                            else None
                        )
                        if ptgt_eid is not None and ptgt_eid.scope.kind is ScopeKind.MODULE:
                            ptgt_expr = lower_bound_expr(
                                program, ptgt_nid, int_width, real_width,
                                arena=arena, active_guard=case_guard,
                            )
                            if not (isinstance(comp_t, IntrinsicTypeExpr) and comp_t.category is IntrinsicCategory.CHARACTER):
                                init_expr = CppUnaryOp(op="&", operand=ptgt_expr)
                    if (
                        init_expr is None
                        and isinstance(m_cpp_type, CppStringType)
                        and m_cpp_type.pointer_view
                        and not m_cpp_type.deferred
                        and m_cpp_type.length > 0
                    ):
                        from alforce.type_mapping import fstring_view_type_name

                        init_expr = CppFunctionCall(
                            name=f"{fstring_view_type_name()}::fixed",
                            args=[CppLiteral(value=str(m_cpp_type.length))],
                        )
                elif (
                    is_comp_ptr
                    and not is_comp_proc_ptr
                    and isinstance(comp_shape, NoShape)
                    and isinstance(m_cpp_type, CppStringType)
                    and m_cpp_type.pointer_view
                    and not m_cpp_type.deferred
                    and m_cpp_type.length > 0
                ):
                    from alforce.type_mapping import fstring_view_type_name

                    init_expr = CppFunctionCall(
                        name=f"{fstring_view_type_name()}::fixed",
                        args=[CppLiteral(value=str(m_cpp_type.length))],
                    )
                elif (
                    not is_comp_alloc
                    and not is_comp_ptr
                    and comp_decls
                    and comp_decls[0].initializer.cases
                ):
                    init_val = guarded_case_value_or_none(comp_decls[0].initializer, case_guard, arena)
                    if isinstance(init_val, Initializer) and init_val.source_nodes:
                        init_nid = init_val.source_nodes[0]
                        seen_init_nids: set[object] = set()
                        while init_nid not in seen_init_nids:
                            seen_init_nids.add(init_nid)
                            in_bnode = program.node(init_nid)
                            in_src = in_bnode.syntax.source
                            in_tag = str(in_src.node_id.structural_path[1]) if len(in_src.node_id.structural_path) > 1 else ""
                            if in_tag != "Identifier" or not isinstance(in_bnode.records, tuple):
                                break
                            in_ref = next((r for r in in_bnode.records if isinstance(r, ReferenceID)), None)
                            if in_ref is None:
                                break
                            p_eid = guarded_case_value_or_none(program.reference(in_ref).targets, case_guard, arena)
                            if p_eid is None or p_eid.scope.kind is ScopeKind.MODULE or not program.has_entity(p_eid):
                                break
                            p_decls = program.entity(p_eid).declarations
                            if not p_decls:
                                break
                            p_role = guarded_case_value_or_none(p_decls[0].role, case_guard, arena)
                            p_init = guarded_case_value_or_none(p_decls[0].initializer, case_guard, arena) if p_decls[0].initializer.cases else None
                            if p_role is None or not p_role.parameter or not isinstance(p_init, Initializer) or not p_init.source_nodes:
                                break
                            init_nid = p_init.source_nodes[0]
                        cval = expr_const_in_domain(program, init_nid)
                        is_scalar_init = False
                        if isinstance(cval, ScalarConstValue):
                            init_expr = lower_scalar_const_value(cval, comp_t, real_width, int_width=int_width)
                            is_scalar_init = True
                        else:
                            from alforce.hir.semantic_values import ConstArrayValue
                            if isinstance(cval, ConstArrayValue):
                                from alforce.lowering.bound_stmt import _const_value_to_cpp

                                init_expr = _const_value_to_cpp(cval, comp_t, int_width, real_width, program=program)
                            else:
                                in2_src = program.node(init_nid).syntax.source
                                in2_tag = str(in2_src.node_id.structural_path[1]) if len(in2_src.node_id.structural_path) > 1 else ""
                                if in2_tag == "ArrayConstructor":
                                    from alforce.lowering.bound_array import lower_array_constructor

                                    init_expr = lower_array_constructor(
                                        program,
                                        init_nid,
                                        in2_src,
                                        int_width,
                                        real_width,
                                        lambda p, nid, iw, rw, lv: lower_bound_expr(
                                            p, nid, iw, rw, lv, arena=arena, active_guard=case_guard,
                                        ),
                                        elem_type_override=comp_t,
                                        for_var_decl=isinstance(m_cpp_type, CppArrayType),
                                    )
                                else:
                                    init_expr = lower_bound_expr(
                                        program, init_nid, int_width, real_width,
                                        arena=arena, active_guard=case_guard,
                                    )
                                    is_scalar_init = (
                                        expr_rank_in_domain(program, init_nid, case_guard, arena) == 0
                                    )
                        if (
                            is_scalar_init
                            and init_expr is not None
                            and isinstance(m_cpp_type, CppArrayType)
                            and isinstance(comp_shape, ShapeSpec)
                            and comp_shape.dimensions
                        ):
                            init_is_scalar_fill = True
                return CppStructMember(
                    name=comp_name,
                    type=m_cpp_type,
                    init=init_str,
                    init_expr=init_expr,
                    init_is_scalar_fill=init_is_scalar_fill,
                    is_allocatable=is_comp_alloc,
                    is_zero_sized=is_comp_zero_sized,
                )

            for m_gv in ly.members:
                active_mc = [
                    (arena.and_(mc.guard, eff_ly_guard), mc.value)
                    for mc in m_gv.cases
                    if arena.satisfiable(arena.and_(mc.guard, eff_ly_guard)) is not Proof.NO
                ]
                if not active_mc:
                    continue
                m_cases: list[tuple[GuardID, list[CppStructMember]]] = []
                for comp_g, comp in active_mc:
                    comp_decls_m = program.entity(comp.entity).declarations
                    role_guards_m = (
                        [
                            rc.guard
                            for rc in comp_decls_m[0].role.cases
                            if arena.satisfiable(arena.and_(comp_g, rc.guard)) is not Proof.NO
                        ]
                        if comp_decls_m and comp_decls_m[0].role.cases
                        else [comp_g]
                    )
                    shape_guards_m = (
                        [
                            sc.guard
                            for sc in comp.shape.cases
                            if arena.satisfiable(arena.and_(comp_g, sc.guard)) is not Proof.NO
                        ]
                        if comp.shape.cases
                        else [comp_g]
                    )
                    for tc in comp.type.cases:
                        tg = arena.and_(comp_g, tc.guard)
                        if arena.satisfiable(tg) is Proof.NO:
                            continue
                        for rg in role_guards_m:
                            trg = arena.and_(tg, rg)
                            if arena.satisfiable(trg) is Proof.NO:
                                continue
                            for sg in shape_guards_m:
                                cg = arena.and_(trg, sg)
                                if arena.satisfiable(cg) is not Proof.NO:
                                    m_cases.append((cg, [_build_cpp_member_for_case(comp, tc.value, cg)]))
                if not m_cases:
                    continue
                if len(m_cases) == 1 and arena.implies(eff_ly_guard, m_cases[0][0]) is Proof.YES:
                    cpp_members.extend(m_cases[0][1])
                else:
                    for gm in guarded_struct_members(program, arena, eff_ly_guard, m_cases):
                        if (
                            gm.guarded_arms is not None
                            and cpp_members
                            and cpp_members[-1].guarded_arms is not None
                            and [d for d, _ in cpp_members[-1].guarded_arms]
                            == [d for d, _ in gm.guarded_arms]
                        ):
                            cpp_members[-1].guarded_arms = [
                                (d, [*prev_arm, *cur_arm])
                                for (d, prev_arm), (_, cur_arm) in zip(
                                    cpp_members[-1].guarded_arms, gm.guarded_arms
                                )
                            ]
                        else:
                            cpp_members.append(gm)
            extends_name = ""
            extends_zero_sized = False
            if ly.parent_types and ly.parent_types[0].cases:
                p_tid = guarded_case_value(ly.parent_types[0], ly.guard, program.guard_arena())
                extends_name = program.single_name_for(p_tid.defining_entity).emitted_name
                extends_zero_sized = _layout_zero_sized(p_tid)
            from alforce.hir.semantic_builder import source_field, source_scalar_bool
            from alforce.hir.source_model import SourceChoice, SourceScalarValue, SourceSequenceValue
            dt_syntax = program.node(ly.type_id.declaration_node).syntax.source
            dt_fortran_name = source_scalar_str(dt_syntax, "name", "").strip().lower()
            abi_t_dt = abi_target_for_program(program)
            cpp_bindings: list[CppStructBinding] = []
            binding_eids_by_name: dict[str, str] = {}
            from alforce.hir.bound_program import MissingBoundRecord as _MBR_bu
            for bgv in ly.bindings:
                for bc in bgv.cases:
                    bnp = program.single_name_for(bc.value)
                    binding_eids_by_name[bnp.emitted_name.lower()] = bnp.module_name
                    try:
                        decl_syn = program.node(bc.value.declaration_node).syntax.source
                    except _MBR_bu:
                        decl_syn = None
                    if decl_syn is not None:
                        decl_fname = (
                            source_scalar_str(decl_syn, "name") or source_scalar_str(decl_syn, "base_name")
                        ).strip().lower()
                        if decl_fname:
                            binding_eids_by_name.setdefault(decl_fname, bnp.module_name)

            if ly.binding_specs:
                spec_groups: dict[tuple[Any, ...], tuple[Any, list[GuardID]]] = {}
                for bsgv in ly.binding_specs:
                    for bsc in bsgv.cases:
                        bspec = bsc.value
                        bkey = (
                            bspec.name,
                            bspec.target,
                            bspec.nopass,
                            bspec.pass_arg,
                            bspec.generics,
                            bspec.iface,
                            bspec.deferred,
                            bspec.non_overridable,
                        )
                        if bkey not in spec_groups:
                            spec_groups[bkey] = (bspec, [bsc.guard])
                        else:
                            spec_groups[bkey][1].append(bsc.guard)
                for bspec, bguards in spec_groups.values():
                    eff_bg = arena.and_(
                        eff_ly_guard,
                        bguards[0] if len(bguards) == 1 else arena.or_(*bguards),
                    )
                    if arena.satisfiable(eff_bg) is Proof.NO:
                        continue
                    tmod = binding_eids_by_name.get(bspec.target, mod_name_str) if bspec.target else ""
                    tabsym = (
                        abi_t_dt.procedure_symbol(bspec.target, tmod)
                        if (bspec.target and not bspec.deferred and not bspec.generics)
                        else ""
                    )
                    binding = CppStructBinding(
                        name=bspec.name,
                        target=bspec.target,
                        nopass=bspec.nopass,
                        pass_arg=bspec.pass_arg,
                        generics=list(bspec.generics),
                        iface=bspec.iface,
                        deferred=bspec.deferred,
                        non_overridable=bspec.non_overridable,
                        target_module=tmod,
                        target_abi_symbol=tabsym,
                    )
                    if arena.implies(eff_ly_guard, eff_bg) is Proof.YES:
                        cpp_bindings.append(binding)
                    else:
                        cpp_bindings.extend(
                            guarded_struct_bindings(
                                program,
                                arena,
                                eff_ly_guard,
                                [
                                    (eff_bg, [binding]),
                                    (arena.and_(eff_ly_guard, arena.not_(eff_bg)), []),
                                ],
                            )
                        )
            else:
                saw_empty_tbp = False

                def _collect_cpp_bindings(item: object) -> None:
                    nonlocal saw_empty_tbp
                    if isinstance(item, SourceChild):
                        bnode = program.node(item.node_id).syntax.source
                        bname = source_scalar_str(bnode, "name").strip().lower()
                        if not bname:
                            saw_empty_tbp = True
                            return
                        btarget = source_scalar_str(bnode, "target").strip().lower() or bname
                        gens: list[str] = []
                        for g_item in source_field(bnode, "generics"):
                            if isinstance(g_item, SourceScalarValue) and g_item.value:
                                gens.append(str(g_item.value).strip().lower())
                            elif isinstance(g_item, SourceSequenceValue):
                                for gs in g_item.items:
                                    if isinstance(gs, SourceScalarValue) and gs.value:
                                        gens.append(str(gs.value).strip().lower())
                        if gens:
                            btarget = source_scalar_str(bnode, "target").strip().lower()
                        tmod = binding_eids_by_name.get(btarget, mod_name_str) if btarget else ""
                        b_def = source_scalar_bool(bnode, "deferred", False)
                        tabsym = (
                            abi_t_dt.procedure_symbol(btarget, tmod)
                            if (btarget and not b_def and not gens)
                            else ""
                        )
                        cpp_bindings.append(
                            CppStructBinding(
                                name=bname,
                                target=btarget,
                                nopass=source_scalar_bool(bnode, "nopass", False),
                                pass_arg=source_scalar_str(bnode, "pass_arg").strip().lower(),
                                generics=gens,
                                iface=source_scalar_str(bnode, "iface").strip().lower(),
                                deferred=b_def,
                                non_overridable=source_scalar_bool(bnode, "non_overridable", False),
                                target_module=tmod,
                                target_abi_symbol=tabsym,
                            )
                        )
                    elif isinstance(item, SourceSequenceValue):
                        for s in item.items:
                            _collect_cpp_bindings(s)
                    elif isinstance(item, SourceChoice):
                        for alt in item.alternatives:
                            for s in alt.items:
                                _collect_cpp_bindings(s)

                for b_item in source_field(dt_syntax, "bindings"):
                    _collect_cpp_bindings(b_item)
                if saw_empty_tbp or (not cpp_bindings and binding_eids_by_name):
                    seen_cb = {(cb.name, cb.target) for cb in cpp_bindings}
                    for b_name_k, b_mod_v in binding_eids_by_name.items():
                        if (b_name_k, b_name_k) in seen_cb:
                            continue
                        seen_cb.add((b_name_k, b_name_k))
                        cpp_bindings.append(
                            CppStructBinding(
                                name=b_name_k,
                                target=b_name_k,
                                nopass=False,
                                pass_arg="",
                                generics=[],
                                iface="",
                                deferred=False,
                                non_overridable=False,
                                target_module=b_mod_v,
                                target_abi_symbol=abi_t_dt.procedure_symbol(b_name_k, b_mod_v),
                            )
                        )

            finals_list: list[str] = []
            scalar_final = ""
            scalar_final_mod = ""
            array_finals: list[tuple[str, int]] = []
            array_finals_mod = ""
            for f_item in source_field(dt_syntax, "finals"):
                if isinstance(f_item, SourceScalarValue) and f_item.value:
                    finals_list.append(str(f_item.value).strip().lower())
                elif isinstance(f_item, SourceSequenceValue):
                    for fs in f_item.items:
                        if isinstance(fs, SourceScalarValue) and fs.value:
                            finals_list.append(str(fs.value).strip().lower())
            for fgv in ly.finals:
                for fc in fgv.cases:
                    feid = fc.value
                    fnp = program.single_name_for(feid)
                    fname = fnp.emitted_name
                    fmod = fnp.module_name
                    f_rank = 0
                    f_elem = False
                    f_op = program.procedure_plan_for_entity(feid)
                    if f_op is not None and f_op.procedure == feid:
                        f_elem = f_op.is_elemental
                        if f_op.formal_slots and f_op.formal_slots[0].cases:
                            fd_eid = guarded_case_value(f_op.formal_slots[0], f_op.guard, program.guard_arena()).dummy_entity
                            fd_decls = program.entity(fd_eid).declarations
                            fd_shape = guarded_case_value_or_none(fd_decls[0].shape, f_op.guard, program.guard_arena()) if fd_decls else None
                            if isinstance(fd_shape, ShapeSpec):
                                f_rank = len(fd_shape.dimensions)
                    if (f_rank == 0 or f_elem) and not scalar_final:
                        scalar_final = fname
                        scalar_final_mod = fmod
                    elif f_rank > 0:
                        array_finals.append((fname, f_rank))
                        if not array_finals_mod:
                            array_finals_mod = fmod

            struct_defs.append(
                CppStructDef(
                    name=s_name,
                    members=cpp_members,
                    bindings=cpp_bindings,
                    finals=finals_list,
                    scalar_final=scalar_final,
                    scalar_final_module=scalar_final_mod,
                    array_finals=array_finals,
                    array_finals_module=array_finals_mod,
                    extends=extends_name,
                    extends_zero_sized=extends_zero_sized,
                    module=mod_name_str,
                    fortran_name=dt_fortran_name,
                    gfortran_vtab_order=list(
                        (gfortran_vtab_orders or {}).get(
                            (mod_name_str, dt_fortran_name), ()
                        )
                    ),
                    is_sequence=source_scalar_bool(dt_syntax, "is_sequence", False),
                )
            )

        dependency_ids = {
            dependency
            for rid in root_ids
            for export in program.exports_for_owner_node(rid)
            for dependency in export.header_dependencies
        }
        functions = _finalize_guarded_functions(program, arena, pending_functions)
        if is_ext_file:
            ext_structs[file_id] = struct_defs
            ext_globals[file_id] = global_vars
            ext_fwd_decls[file_id] = [emit_fwd_decl(fn, param_void_ptr_name) for fn in functions if not fn.is_program]
            ext_deps[file_id] = tuple(sorted(dependency_ids, key=lambda item: repr(item.key)))
            continue
        from alforce.abi.target import DEFAULT_TARGET
        from alforce.lowering.bound_call import build_external_contract_fwd_decl
        # Defense-in-depth: never mark a procedure static if any struct definition
        # emitted in the header references it as a TBP, FINAL, or member initializer.
        if any(fn.is_internal_linkage for fn in functions):
            hdr_refs: set[str] = set()
            for sd in struct_defs:
                def _walk_sd_bindings(bseq: Sequence[CppStructBinding]) -> None:
                    for b in bseq:
                        if b.guarded_arms is not None:
                            for _d, ab in b.guarded_arms:
                                _walk_sd_bindings(ab)
                            continue
                        if b.target:
                            hdr_refs.add(b.target.lower())
                _walk_sd_bindings(sd.bindings)
                if sd.scalar_final:
                    hdr_refs.add(sd.scalar_final.lower())
                for af_n, _af_r in sd.array_finals:
                    if af_n:
                        hdr_refs.add(af_n.lower())
                for sd_mem in sd.members:
                    if sd_mem.init:
                        hdr_refs.add(sd_mem.init)
                    if sd_mem.init_expr is not None:
                        hdr_refs.add(sd_mem.init_expr.render())
            functions = [
                replace(fn, is_internal_linkage=False)
                if (
                    fn.is_internal_linkage
                    and (
                        fn.name.lower() in hdr_refs
                        or any(
                            DEFAULT_TARGET.declared_symbol(
                                fn.name, fn.module_name, fn.is_bind_c, fn.is_program
                            ) in r
                            for r in hdr_refs
                        )
                    )
                )
                else fn
                for fn in functions
            ]
        own_dir = output_dirs.get(Path(source_path).resolve(), "")
        tu_header_name = f"{Path(source_path).stem}.h" if (has_module_unit or any(not fn.is_program for fn in functions) or bool(struct_defs)) else ""
        tu = CppTranslationUnit(
            source_path=source_path,
            header_name=tu_header_name,
            header_guard_path=(Path(own_dir) / tu_header_name).as_posix() if (tu_header_name and own_dir) else "",
            includes=[],
            cpp_includes=[],
            extern_c_blocks=[CppExternBlock(functions=functions)] if functions else [],
            global_vars=global_vars,
            common_blocks=tu_common_blocks,
            forward_decls=[
                emit_fwd_decl(fn, param_void_ptr_name)
                for fn in functions
                if not fn.is_program and not fn.is_static_helper and not fn.is_internal_linkage
            ],
            constructor_functions=[],
            struct_defs=struct_defs,
        )
        visited_ext: set[FileID] = set()
        ordered_ext_deps: list[FileID] = []

        def _collect_ext_closure(dep_fid: FileID) -> None:
            if dep_fid in visited_ext:
                return
            visited_ext.add(dep_fid)
            for sub_dep in ext_deps.get(dep_fid, ()):
                if sub_dep in external_file_set:
                    _collect_ext_closure(sub_dep)
            ordered_ext_deps.append(dep_fid)

        for dependency in sorted(dependency_ids, key=lambda item: repr(item.key)):
            if dependency.key and dependency.key[0] == "intrinsic_module":
                continue
            if dependency in f2cmod_headers_map:
                header = f2cmod_headers_map[dependency]
                if not header:
                    dependency_path = Path(program.source_path(dependency)).resolve()
                    directory = output_dirs.get(dependency_path, "")
                    header = (Path(directory) / f"{dependency_path.stem}.h").as_posix()
                if header not in tu.cpp_includes:
                    tu.cpp_includes.append(header)
                if (
                    tu.header_name
                    and (has_module_unit or bool(struct_defs))
                    and dependency not in tu_file_ids
                    and file_has_module_unit.get(dependency, False)
                    and not (tu_file_ids & file_header_deps.get(dependency, set()))
                    and header not in tu.includes
                ):
                    tu.includes.append(header)
                continue
            if dependency in external_file_set:
                _collect_ext_closure(dependency)
                continue
            dependency_path = Path(program.source_path(dependency)).resolve()
            directory = output_dirs.get(dependency_path, "")
            header = (Path(directory) / f"{dependency_path.stem}.h").as_posix()
            if header not in tu.cpp_includes:
                tu.cpp_includes.append(header)
            if (
                tu.header_name
                and (has_module_unit or bool(struct_defs))
                and dependency not in tu_file_ids
                and file_has_module_unit.get(dependency, False)
                and not (tu_file_ids & file_header_deps.get(dependency, set()))
                and header not in tu.includes
            ):
                tu.includes.append(header)
        if ordered_ext_deps:
            seen_struct_names = {s.name for s in tu.struct_defs}
            prepended_structs: list[CppStructDef] = []
            seen_gv_keys = {(g.module_name, g.name) for g in tu.global_vars if g.name}
            pending_ext_fwds: list[str] = []
            for ext_fid in ordered_ext_deps:
                for sd in ext_structs.get(ext_fid, ()):
                    if sd.name not in seen_struct_names:
                        seen_struct_names.add(sd.name)
                        prepended_structs.append(replace(sd, is_ext_module_stub=True))
                for gv in ext_globals.get(ext_fid, ()):
                    key = (gv.module_name, gv.name)
                    if not gv.name or key not in seen_gv_keys:
                        if gv.name:
                            seen_gv_keys.add(key)
                        tu.global_vars.append(replace(gv, is_ext_module_stub=True))
                pending_ext_fwds.extend(ext_fwd_decls.get(ext_fid, ()))
            if prepended_structs:
                tu.struct_defs = [*prepended_structs, *tu.struct_defs]
            header_proc_names: set[str] = set()
            def _collect_header_binding_procs(bindings_seq: Sequence[CppStructBinding]) -> None:
                for b in bindings_seq:
                    if b.guarded_arms is not None:
                        for _dir, arm_bs in b.guarded_arms:
                            _collect_header_binding_procs(arm_bs)
                        continue
                    if b.name and b.target and not getattr(b, "deferred", False):
                        header_proc_names.add(b.target.lower())
                        header_proc_names.add(
                            DEFAULT_TARGET.module_symbol(b.target_module or "", b.target)
                            if (b.target_module or "")
                            else DEFAULT_TARGET.mangle(b.target)
                        )

            for sd in tu.struct_defs:
                _collect_header_binding_procs(sd.bindings)
                if sd.scalar_final:
                    header_proc_names.add(
                        DEFAULT_TARGET.module_symbol(sd.scalar_final_module or "", sd.scalar_final)
                        if (sd.scalar_final_module or "")
                        else DEFAULT_TARGET.mangle(sd.scalar_final)
                    )
                for af_name, _af_rank in sd.array_finals:
                    if af_name:
                        header_proc_names.add(
                            DEFAULT_TARGET.module_symbol(sd.array_finals_module or "", af_name)
                            if (sd.array_finals_module or "")
                            else DEFAULT_TARGET.mangle(af_name)
                        )
            for fd in pending_ext_fwds:
                if not fd:
                    continue
                if any(sym in fd for sym in header_proc_names):
                    if fd not in tu.forward_decls:
                        tu.forward_decls.append(fd)
                elif fd not in tu.cpp_forward_decls and fd not in tu.forward_decls:
                    tu.cpp_forward_decls.append(fd)
        defined_fn_names = {
            fn.name
            for blk in tu.extern_c_blocks
            for fn in blk.functions
            if isinstance(fn, CppFunction) and not fn.module_name
        }
        not_file_inv_g = arena.true()
        unknown_file_inv: set[GuardID] = set()
        if file_invalid_recs:
            inv_parts: list[GuardID] = []
            for fid_i in tu_file_ids:
                for rec_g in file_invalid_recs.get(fid_i, ()):
                    if arena.satisfiable(rec_g) is Proof.UNKNOWN:
                        unknown_file_inv.add(rec_g)
                    else:
                        inv_parts.append(arena.not_(rec_g))
            if inv_parts:
                not_file_inv_g = arena.and_(*inv_parts)

        def _c_decl_symbol(decl_str: str) -> str:
            if "F2C_ABI_PROC(" in decl_str:
                after = decl_str.split("F2C_ABI_PROC(", 1)[1]
                return DEFAULT_TARGET.mangle(after.split(")", 1)[0].strip())
            head = decl_str.split("(", 1)[0].strip()
            return head.rsplit(None, 1)[-1] if head else decl_str

        seen_cpp_fwd_syms = {_c_decl_symbol(d) for d in tu.cpp_forward_decls}
        for blk in tu.extern_c_blocks:
            for fn in blk.functions:
                if isinstance(fn, CppFunction) and fn.is_internal_linkage:
                    seen_cpp_fwd_syms.add(
                        DEFAULT_TARGET.module_symbol(fn.module_name, fn.name)
                        if fn.module_name
                        else DEFAULT_TARGET.mangle(fn.name)
                    )
        # Included procedures keep their origin FileID but share the
        # translation unit's declarations with the enclosing source.
        tu_calls = [
            call
            for fid in sorted(tu_file_ids, key=lambda item: repr(item.key))
            for call in call_ops_by_file.get(fid, ())
        ]
        for operation in tu_calls:
            op_guard = operation.guard
            if op_guard in unknown_file_inv:
                continue
            eff_op_guard = (
                arena.and_(op_guard, not_file_inv_g)
                if not_file_inv_g != arena.true()
                else op_guard
            )
            if arena.satisfiable(eff_op_guard) is Proof.NO:
                continue
            declaration = build_external_contract_fwd_decl(
                program, operation, int_width, real_width, valid_guard=eff_op_guard
            )
            if not declaration:
                continue
            sym_key = _c_decl_symbol(declaration)
            if (
                not any(f" {fn_n}(" in declaration or declaration.startswith(f"{fn_n}(") for fn_n in defined_fn_names)
                and sym_key not in seen_cpp_fwd_syms
                and declaration not in tu.cpp_forward_decls
                and declaration not in tu.forward_decls
            ):
                seen_cpp_fwd_syms.add(sym_key)
                tu.cpp_forward_decls.append(declaration)

        from alforce.hir.semantic_plans import ProcedureActualInfo

        for operation in tu_calls:
            op_guard = operation.guard
            if op_guard in unknown_file_inv or (
                not_file_inv_g != arena.true()
                and arena.satisfiable(arena.and_(op_guard, not_file_inv_g)) is Proof.NO
            ):
                continue
            for slot in operation.argument_slots:
                for acase in slot.cases:
                    pinfo = acase.value.procedure_actual
                    if isinstance(pinfo, ProcedureActualInfo) and pinfo.needs_forward_decl:
                        p_sym = pinfo.fixed_abi_name
                        if p_sym not in defined_fn_names and p_sym not in seen_cpp_fwd_syms:
                            seen_cpp_fwd_syms.add(p_sym)
                            tu.cpp_forward_decls.append(f"void {p_sym}();")
        diags = validate_translation_unit(tu)
        if diags:
            if diagnostics is not None:
                for d in diags:
                    diagnostics.emit(d)
                continue
            raise ValueError("; ".join(d.message for d in diags))
        units.append(tu)
    return units
