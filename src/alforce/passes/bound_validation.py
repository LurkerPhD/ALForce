"""WP2.7 Pass 2: validate sealed BoundProgram and enforce post-seal legacy isolation."""

from __future__ import annotations

import ast
from pathlib import Path
import re
from typing import Any

from alforce.hir.bound_program import BoundProgram, MissingBoundRecord, _verify_sealed_immutable
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_plans import (
    AccessPlan,
    BoundProcedureTarget,
    CallPlan,
    DefaultInitAction,
    ExpressionFormat,
    ExternalContract,
    IntrinsicCallPlan,
    IODefaultControl,
    IOExpressionControl,
    IOFormatStringControl,
    IOIntegerControl,
    IOLabelControl,
    IOLiteralControl,
    IOPlan,
    IOReferenceControl,
    IOStarControl,
    LabelFormat,
    LifecycleCall,
    LifecyclePlan,
    LiteralFormat,
    PassedObject,
    ProcedureActualInfo,
    ProcedurePlan,
    StatementFunctionPlan,
    StatementFunctionTarget,
)
from alforce.hir.semantic_builder import BoundValidationError
from alforce.hir.semantic_values import (
    CompilationID,
    ConfigDomainStatus,
    EntityID,
    EntityKind,
    FileID,
    GuardID,
    NodeID,
    GuardedValue,
    NoPlan,
    OperationID,
    OperationKind,
    PlanFamily,
    PlanID,
    ReferenceID,
    StorageID,
    StorageKind,
    TypeID,
)
from alforce.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)

_FORBIDDEN_CTX_ATTRS = frozenset({
    "global_symbols",
    "hir_units",
    "implicit_types",
    "param_values",
    "common_layouts",
    "equiv_groups",
    "callee_signatures",
    "type_decls",
    "struct_defs",
    "interface_map",
    "entry_info",
    "blockdata_inits",
    "cray_pointer_names",
    "cray_pointee_names",
    "_cray_pointer_map",
    "common_blocks_ir",
    "file_common_blocks",
    "_common_data_init",
    "format_labels",
    "namelists",
})

_FORBIDDEN_LEGACY_MODULE_PREFIXES = (
    "alforce.symbol_table",
    "alforce.param_expr",
    "alforce.const_extent",
    "alforce.cpp_ir.blockdata",
    "alforce.hir.array_use",
    "alforce.hir.bindings",
    "alforce.hir.block_scope",
    "alforce.hir.bound_dummies",
    "alforce.hir.branch_scope",
    "alforce.hir.call_args",
    "alforce.hir.call_counts",
    "alforce.hir.callee_sig",
    "alforce.hir.const_expr",
    "alforce.hir.cray",
    "alforce.hir.dim_expr",
    "alforce.hir.entries",
    "alforce.hir.finalize",
    "alforce.hir.iface_dummies",
    "alforce.hir.iface_result_shape",
    "alforce.hir.implicit",
    "alforce.hir.keyword_args",
    "alforce.hir.nodes",
    "alforce.hir.owning",
    "alforce.hir.params",
    "alforce.hir.proc_owner",
    "alforce.hir.storage_size",
    "alforce.hir.struct_ctor",
    "alforce.hir.struct_members",
    "alforce.hir.subscripts",
    "alforce.hir.type_identity",
    "alforce.hir.type_renames",
    "alforce.hir.use_visibility",
    "alforce.hir.validation",
    "alforce.lowering.call_hir",
    "alforce.lowering.common_hir",
    "alforce.lowering.decl_hir",
    "alforce.lowering.entry_hir",
    "alforce.lowering.equiv_hir",
    "alforce.lowering.expr_hir",
    "alforce.lowering.final_hir",
    "alforce.lowering.intent_hir",
    "alforce.lowering.io_hir",
    "alforce.lowering.stmt_hir",
    "alforce.lowering.unit_hir",
    "alforce.passes.array_result_pass",
    "alforce.passes.blockdata_gen_pass",
    "alforce.passes.blockdata_pass",
    "alforce.passes.call_abi_classifier",
    "alforce.passes.call_arg_count",
    "alforce.passes.callee_signature_pass",
    "alforce.passes.char_len",
    "alforce.passes.char_len_resolution",
    "alforce.passes.char_to_hollerith",
    "alforce.passes.common_data_init",
    "alforce.passes.common_layout",
    "alforce.passes.common_lowering",
    "alforce.passes.cray_fixup",
    "alforce.passes.cray_pointer_resolver",
    "alforce.passes.cross_file",
    "alforce.passes.cross_file_map",
    "alforce.passes.decl_resolution",
    "alforce.passes.entry_expander",
    "alforce.passes.equiv_analyzer",
    "alforce.passes.expr_type_resolution",
    "alforce.passes.flow_analysis",
    "alforce.passes.format_collector",
    "alforce.passes.forward_decls",
    "alforce.passes.generic_interface_resolve",
    "alforce.passes.hir_utils",
    "alforce.passes.hir_validation",
    "alforce.passes.hollerith_resolve_pass",
    "alforce.passes.implicit_resolver",
    "alforce.passes.kind_resolution",
    "alforce.passes.lower_to_cppir",
    "alforce.passes.module_type_snapshots",
    "alforce.passes.module_use_pass",
    "alforce.passes.namelist_resolve_pass",
    "alforce.passes.operator_overload_resolve",
    "alforce.passes.param_collect_pass",
    "alforce.passes.param_resolution",
    "alforce.passes.save_param_pass",
    "alforce.passes.stmt_func_detect",
    "alforce.passes.symbol_collector",
    "alforce.passes.type_decl_pass",
    "alforce.passes.write_hoist",
)


_FORBIDDEN_CTX_RE = re.compile(
    r"\bctx\s*\.\s*(?:" + "|".join(sorted(_FORBIDDEN_CTX_ATTRS)) + r")\b"
)

_VERIFIED_POST_SEAL_SOURCES: set[str] = set()


def assert_no_legacy_post_seal_access(
    target: str,
    *,
    assume_valid_syntax: bool = False,
) -> None:
    """Verify post-seal consumer code does not reference legacy AST/symbol-table state."""
    if target in _VERIFIED_POST_SEAL_SOURCES:
        return
    if (
        _FORBIDDEN_CTX_RE.search(target) is None
        and not any(p in target for p in _FORBIDDEN_LEGACY_MODULE_PREFIXES)
    ):
        if not assume_valid_syntax:
            try:
                compile(target, "<post-seal>", "exec", ast.PyCF_ONLY_AST)
            except SyntaxError as exc:
                raise BoundValidationError(f"invalid Python syntax in post-seal consumer: {exc}") from exc
        if len(target) <= 8192:
            _VERIFIED_POST_SEAL_SOURCES.add(target)
        return
    try:
        tree = ast.parse(target)
    except SyntaxError as exc:
        raise BoundValidationError(f"invalid Python syntax in post-seal consumer: {exc}") from exc

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                for prefix in _FORBIDDEN_LEGACY_MODULE_PREFIXES:
                    if alias.name == prefix or alias.name.startswith(prefix + "."):
                        raise BoundValidationError(
                            f"forbidden legacy post-seal import: {alias.name}"
                        )
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            for prefix in _FORBIDDEN_LEGACY_MODULE_PREFIXES:
                if mod == prefix or mod.startswith(prefix + "."):
                    raise BoundValidationError(
                        f"forbidden legacy post-seal import from {mod}"
                    )
        elif isinstance(node, ast.Attribute):
            if (
                isinstance(node.value, ast.Name)
                and node.value.id == "ctx"
                and node.attr in _FORBIDDEN_CTX_ATTRS
            ):
                raise BoundValidationError(
                    f"forbidden legacy post-seal context access: ctx.{node.attr}"
                )
    _VERIFIED_POST_SEAL_SOURCES.add(target)


def validate_bound_program(
    program: BoundProgram,
    *,
    expected_compilation_id: CompilationID | None = None,
) -> None:
    """Verify every ID, GuardedValue coverage invariant, immutability, and reference in BoundProgram."""
    if expected_compilation_id is not None and program.compilation_id != expected_compilation_id:
        raise MissingBoundRecord(expected_compilation_id)

    if not program._immutable_verified:
        verified_ids: set[int] = set()
        try:
            for attr_val in (
                program.nodes,
                program.root_node_ids,
                program.entities,
                program.references,
                program.operations,
                program.layouts,
                program.storage,
                program.names,
                program.exports,
                program.guard_domain,
                program.constant_values,
                program.expr_guarded_types,
                program.expr_guarded_shapes,
                program.expr_guarded_constants,
                program.invalid_subdomains,
            ):
                _verify_sealed_immutable(attr_val, verified_ids)
        except (TypeError, ValueError) as exc:
            raise BoundValidationError(f"mutable state in sealed BoundProgram: {exc}") from exc
        object.__setattr__(program, "_immutable_verified", True)

    for root_id in program.root_node_ids:
        program.node(root_id)

    arena = GuardArena.from_snapshot(program.guard_domain)
    false_g = arena.false()
    true_g = arena.true()
    for node in program.nodes:
        if not isinstance(node.records, tuple):
            continue
        for rec_id in node.records:
            if isinstance(rec_id, EntityID):
                program.entity(rec_id)
            elif isinstance(rec_id, ReferenceID):
                try:
                    program.reference(rec_id)
                except MissingBoundRecord:
                    inv_g = program.invalid_guard_for_node(rec_id.node_id, arena)
                    if arena.satisfiable(arena.and_(node.source_guard, arena.not_(inv_g))) is not Proof.NO:
                        raise
            elif isinstance(rec_id, TypeID):
                program.type_layout(rec_id)
            elif isinstance(rec_id, StorageID):
                program.storage_plan(rec_id)
            elif isinstance(rec_id, PlanID):
                if rec_id.family is PlanFamily.EXPORT:
                    program.export_plan(rec_id)
                elif rec_id.family is PlanFamily.NAME:
                    if isinstance(rec_id.owner, EntityID):
                        program.names_for(rec_id.owner)
                    else:
                        raise MissingBoundRecord(rec_id)
                else:
                    program.operation(rec_id)

    _file_inv_cache: dict[FileID, tuple[GuardID, set[GuardID]]] = {}
    _inv_by_file: dict[FileID, list[GuardID]] = {}
    _inv_by_node: dict[NodeID, list[GuardID]] = {}
    for rec in program.invalid_subdomains:
        if rec.status not in (
            ConfigDomainStatus.SOURCE_INVALID,
            ConfigDomainStatus.INPUT_MISSING,
        ):
            continue
        _inv_by_file.setdefault(rec.scope_id.file_id, []).append(rec.guard)
        if rec.node_id is not None:
            _inv_by_node.setdefault(rec.node_id, []).append(rec.guard)

    def _file_invalid_guards(file_id: FileID) -> tuple[GuardID, set[GuardID]]:
        cached = _file_inv_cache.get(file_id)
        if cached is not None:
            return cached
        guards_for_file = _inv_by_file.get(file_id)
        if not guards_for_file:
            result: tuple[GuardID, set[GuardID]] = (arena.true(), set())
            _file_inv_cache[file_id] = result
            return result
        parts: list[GuardID] = []
        unknowns: set[GuardID] = set()
        for g in guards_for_file:
            if arena.satisfiable(g) is Proof.UNKNOWN:
                unknowns.add(g)
            else:
                parts.append(arena.not_(g))
        result = (arena.and_(*parts) if parts else arena.true(), unknowns)
        _file_inv_cache[file_id] = result
        return result

    def escapes_invalid(
        missing: GuardID,
        not_inv_g: GuardID,
        unknown_inv: set[GuardID],
    ) -> bool:
        """Whether any point of *missing* lies outside every invalid configuration.

        An invalid subdomain is a build configuration in which the construct is
        illegal -- a kind selector whose arm value this target does not
        represent, an input the build never supplies -- not a coverage defect of
        the declaration.  A declaration is fully covered in every *valid*
        configuration when its uncovered domain is contained in the union of
        those subdomains.

        ``unknown_inv`` holds the records whose guard the arena cannot prove
        false or true; a record's guard and the uncovered domain it explains are
        often complements built through different intersections of the same
        atoms (the coverage gap is ``domain & !covered``, the record is the
        arm guard itself), so their ``GuardID``s are not equal even when they
        denote one configuration.  Ask the arena -- the guard algebra is the
        authority on containment -- instead of comparing IDs, exactly as
        ``validate_expr_facts`` does for expression facts.
        """
        unexplained = arena.and_(missing, not_inv_g)
        if arena.satisfiable(unexplained) is Proof.NO:
            return False
        if not unknown_inv:
            return True
        return arena.satisfiable(
            arena.and_(unexplained, *(arena.not_(g) for g in unknown_inv))
        ) is not Proof.NO

    def validate_expr_facts(node_id: NodeID, value: GuardedValue[Any]) -> None:
        program.node(node_id)
        if not value.cases:
            raise BoundValidationError(f"incomplete or conflicting expression facts {node_id}")
        if value.missing == false_g and value.conflict == false_g and value.unknown == false_g:
            return
        if value.missing != false_g:
            inv_g = program.invalid_guard_for_node(node_id, arena)
            effective_missing = (
                value.missing if inv_g == false_g else arena.and_(value.missing, arena.not_(inv_g))
            )
            not_file_inv_g, unknown_file_inv = _file_invalid_guards(node_id.origin.file_id)
            if escapes_invalid(effective_missing, not_file_inv_g, unknown_file_inv):
                raise BoundValidationError(f"incomplete or conflicting expression facts {node_id}")
        if (value.conflict != false_g and arena.satisfiable(value.conflict) is not Proof.NO) or (
            value.unknown != false_g and arena.satisfiable(value.unknown) is not Proof.NO
        ):
            raise BoundValidationError(f"incomplete or conflicting expression facts {node_id}")
    for node_id, type_facts in program.expr_guarded_types:
        validate_expr_facts(node_id, type_facts)
    for node_id, shape_facts in program.expr_guarded_shapes:
        validate_expr_facts(node_id, shape_facts)
    for node_id, const_facts in program.expr_guarded_constants:
        validate_expr_facts(node_id, const_facts)
    for _plan_id, plan in program.operations:
        if isinstance(plan, ProcedurePlan):
            program.entity(plan.procedure)
            for entry_case in plan.entry_entities:
                for ec in entry_case.cases:
                    program.entity(ec.value)
            for dep_id in plan.dependencies:
                program.operation(dep_id)
            for hs_gv in plan.hidden_slots:
                for hs_c in hs_gv.cases:
                    if isinstance(hs_c.value.source, ReferenceID):
                        program.reference(hs_c.value.source)
                    elif (
                        isinstance(hs_c.value.source, NodeID)
                        and not (
                            hs_c.value.source.structural_path
                            and hs_c.value.source.structural_path[0] == "dummy-argument"
                        )
                    ):
                        program.node(hs_c.value.source)
            values: tuple[GuardedValue[Any], ...] = (plan.result, *plan.formal_slots, *plan.hidden_slots)
        elif isinstance(plan, StatementFunctionPlan):
            program.entity(plan.entity)
            program.node(plan.stmt_node_id)
            program.node(plan.body_node_id)
            for entity_id in plan.dummy_entities:
                program.entity(entity_id)
            values = (plan.return_type, *plan.dummy_types)
        elif isinstance(plan, CallPlan):
            values = (plan.variant, *plan.argument_slots)
            for call_case in plan.variant.cases:
                target = call_case.value.target
                if isinstance(target, BoundProcedureTarget):
                    program.entity(target.entity)
                    if not isinstance(program.operation(target.procedure_plan), ProcedurePlan):
                        raise BoundValidationError(f"invalid procedure call target {target.procedure_plan}")
                elif isinstance(target, StatementFunctionTarget):
                    program.entity(target.entity)
                    if not isinstance(program.operation(target.plan_id), StatementFunctionPlan):
                        raise BoundValidationError(f"invalid statement function target {target.plan_id}")
                elif isinstance(target, ExternalContract):
                    if isinstance(target.known_procedure, PlanID):
                        program.operation(target.known_procedure)
                    elif isinstance(target.known_procedure, EntityID):
                        program.entity(target.known_procedure)
                for dep_id in call_case.value.dependencies:
                    program.operation(dep_id)
                if isinstance(call_case.value.passed_object, PassedObject):
                    po = call_case.value.passed_object
                    if not isinstance(program.operation(po.object_access), AccessPlan):
                        raise BoundValidationError(f"invalid passed-object access plan {po.object_access}")
                for hs_gv in call_case.value.hidden_slots:
                    for hs_c in hs_gv.cases:
                        if isinstance(hs_c.value.source, ReferenceID):
                            program.reference(hs_c.value.source)
                        elif isinstance(hs_c.value.source, NodeID):
                            program.node(hs_c.value.source)
            for arg_gv in plan.argument_slots:
                for arg_c in arg_gv.cases:
                    arg_plan = arg_c.value
                    actual = arg_plan.actual_binding.actual
                    if isinstance(actual, ReferenceID):
                        program.reference(actual)
                    elif isinstance(actual, NodeID):
                        program.node(actual)
                    if isinstance(arg_plan.actual_binding.dummy_entity, EntityID):
                        program.entity(arg_plan.actual_binding.dummy_entity)
                    if isinstance(arg_plan.actual_binding.optional_source_entity, EntityID):
                        program.entity(arg_plan.actual_binding.optional_source_entity)
                    if not isinstance(arg_plan.expression_access, NoPlan):
                        if not isinstance(program.operation(arg_plan.expression_access), AccessPlan):
                            raise BoundValidationError(
                                f"invalid argument expression access plan {arg_plan.expression_access}"
                            )
                    for pfx_id in arg_plan.prefix_actions:
                        program.operation(pfx_id)
                    if isinstance(arg_plan.procedure_actual, ProcedureActualInfo):
                        program.entity(arg_plan.procedure_actual.entity)
        elif isinstance(plan, AccessPlan):
            for ec in plan.entity.cases:
                program.entity(ec.value)
            values = (plan.entity, plan.kind, plan.component_path, plan.rank, plan.dimensions, plan.descriptor, plan.writable)
        elif isinstance(plan, IntrinsicCallPlan):
            values = (plan.variant,)
        elif isinstance(plan, IOPlan):
            stmt_nid = plan.plan_id.owner.node_id if isinstance(plan.plan_id.owner, OperationID) else None
            for ctrl_gv in plan.controls:
                for ctrl_c in ctrl_gv.cases:
                    cval = ctrl_c.value.value
                    if isinstance(cval, IOReferenceControl):
                        program.reference(cval.reference)
                    elif isinstance(cval, IOLiteralControl):
                        if stmt_nid is not None and cval.literal == stmt_nid:
                            raise BoundValidationError(
                                f"IOPlan {plan.plan_id} uses statement node {stmt_nid} as placeholder IOLiteralControl"
                            )
                        program.node(cval.literal)
                    elif isinstance(cval, IOExpressionControl):
                        if stmt_nid is not None and cval.expression == stmt_nid:
                            raise BoundValidationError(
                                f"IOPlan {plan.plan_id} uses statement node {stmt_nid} as placeholder IOExpressionControl"
                            )
                        program.node(cval.expression)
                    elif isinstance(cval, IOFormatStringControl):
                        if not cval.text:
                            raise BoundValidationError(
                                f"IOPlan {plan.plan_id} has empty IOFormatStringControl text"
                            )
                    elif isinstance(cval, (IOStarControl, IODefaultControl, IOIntegerControl)):
                        pass
                    elif isinstance(cval, IOLabelControl):
                        if cval.label.kind is EntityKind.SYNTHETIC:
                            program.node(cval.label.declaration_node)
                        else:
                            program.entity(cval.label)
            for item_gv in plan.items:
                for item_c in item_gv.cases:
                    program.reference(item_c.value.reference)
                    if not isinstance(item_c.value.access_plan, NoPlan):
                        if not isinstance(program.operation(item_c.value.access_plan), AccessPlan):
                            raise BoundValidationError(
                                f"invalid IOItem access plan {item_c.value.access_plan}"
                            )
            for fmt_c in plan.format_source.cases:
                fsrc = fmt_c.value
                if isinstance(fsrc, LabelFormat):
                    if fsrc.label.kind is EntityKind.SYNTHETIC:
                        program.node(fsrc.label.declaration_node)
                    else:
                        program.entity(fsrc.label)
                elif isinstance(fsrc, ExpressionFormat):
                    program.reference(fsrc.reference)
                elif isinstance(fsrc, LiteralFormat):
                    program.node(fsrc.source_node)
            for nml_gv in plan.namelist_entities:
                for nml_c in nml_gv.cases:
                    program.entity(nml_c.value)
            for op_id in plan.operation_plans:
                if (
                    op_id.family is PlanFamily.ACCESS
                    and isinstance(op_id.owner, OperationID)
                    and op_id.owner.kind is OperationKind.IO
                ):
                    program.node(op_id.owner.node_id)
                else:
                    program.operation(op_id)
            for _kw, _txt, ent_ref in plan.extra_char_specs:
                if isinstance(ent_ref, EntityID):
                    program.entity(ent_ref)
            for dt in plan.dtio_items:
                if isinstance(dt.proc_entity, EntityID):
                    program.entity(dt.proc_entity)
                program.type_layout(dt.declared_type_id)
            continue
        elif isinstance(plan, LifecyclePlan):
            for st_c in plan.storage.cases:
                program.storage_plan(st_c.value)
            for act_gv in plan.actions:
                for act_c in act_gv.cases:
                    for eid in act_c.value.object_path:
                        program.entity(eid)
                    for op_c in act_c.value.operation.cases:
                        if isinstance(op_c.value, LifecycleCall):
                            if not isinstance(program.operation(op_c.value.call_plan), CallPlan):
                                raise BoundValidationError(
                                    f"invalid LifecycleCall target {op_c.value.call_plan}"
                                )
                        elif isinstance(op_c.value, DefaultInitAction):
                            for nid in op_c.value.source_nodes:
                                program.node(nid)
            continue
        else:
            continue
        from alforce.hir.semantic_values import OperationID as _PlanOpID

        not_plan_inv_g = arena.true()
        file_unknown_inv_guards: set[GuardID] = set()
        if isinstance(_plan_id.owner, _PlanOpID) and (_inv_by_file or _inv_by_node):
            op_nid = _plan_id.owner.node_id
            op_fid = op_nid.origin.file_id
            plan_file_ids: set[FileID] | None = None
            if isinstance(plan, CallPlan):
                for _cc in plan.variant.cases:
                    _ct = _cc.value.target
                    if isinstance(_ct, (BoundProcedureTarget, StatementFunctionTarget)):
                        tfid = _ct.entity.scope.file_id
                        if tfid != op_fid:
                            if plan_file_ids is None:
                                plan_file_ids = {op_fid}
                            plan_file_ids.add(tfid)
            node_invs = _inv_by_node.get(op_nid)
            if plan_file_ids is None and not node_invs:
                not_plan_inv_g, file_unknown_inv_guards = _file_invalid_guards(op_fid)
                if file_unknown_inv_guards:
                    not_plan_inv_g = arena.and_(
                        not_plan_inv_g,
                        *(arena.not_(g) for g in file_unknown_inv_guards),
                    )
            else:
                inv_parts: list[GuardID] = []
                fids_iter = plan_file_ids if plan_file_ids is not None else (op_fid,)
                for fid_p in fids_iter:
                    f_not_inv, f_unk = _file_invalid_guards(fid_p)
                    if f_not_inv != arena.true():
                        inv_parts.append(f_not_inv)
                    if f_unk:
                        file_unknown_inv_guards.update(f_unk)
                        for g in f_unk:
                            inv_parts.append(arena.not_(g))
                if node_invs:
                    for g in node_invs:
                        if arena.satisfiable(g) is Proof.UNKNOWN:
                            file_unknown_inv_guards.add(g)
                        inv_parts.append(arena.not_(g))
                if inv_parts:
                    not_plan_inv_g = arena.and_(*inv_parts)
        for value in values:
            if not file_unknown_inv_guards and not_plan_inv_g == true_g:
                if (
                    value.cases
                    and value.missing == false_g
                    and value.conflict == false_g
                ):
                    continue
            if value.domain in file_unknown_inv_guards or value.missing in file_unknown_inv_guards:
                continue
            effective_domain = value.domain if not_plan_inv_g == true_g else arena.and_(value.domain, not_plan_inv_g)
            if arena.satisfiable(effective_domain) is Proof.NO:
                continue
            effective_missing = value.missing if not_plan_inv_g == true_g else arena.and_(value.missing, not_plan_inv_g)
            if (not value.cases
                    or (effective_missing != false_g and arena.satisfiable(effective_missing) is not Proof.NO)
                    or (value.conflict != false_g and arena.satisfiable(value.conflict) is not Proof.NO)):
                raise BoundValidationError(f"incomplete or conflicting plan {plan.plan_id}")
    for _plan_id, export in program.exports:
        for prototype in export.prototypes:
            if not isinstance(program.operation(prototype), ProcedurePlan):
                raise BoundValidationError(f"prototype is not a procedure plan: {prototype}")
    for entity in program.entities:
        program.names_for(entity.entity_id)
        not_ent_inv_g, unknown_ent_inv = _file_invalid_guards(entity.entity_id.scope.file_id)
        no_ent_inv = (not_ent_inv_g == true_g and not unknown_ent_inv)
        for decl in entity.declarations:
            if not no_ent_inv and not escapes_invalid(decl.guard, not_ent_inv_g, unknown_ent_inv):
                continue
            if no_ent_inv and decl.guard == false_g:
                continue
            if not decl.type.cases:
                raise BoundValidationError(f"entity {entity.entity_id} has empty type cases")
            if decl.type.conflict != false_g and arena.satisfiable(decl.type.conflict) is not Proof.NO:
                raise BoundValidationError(f"entity {entity.entity_id} has conflicting types")
            if decl.type.missing != false_g and escapes_invalid(decl.type.missing, not_ent_inv_g, unknown_ent_inv):
                raise BoundValidationError(f"entity {entity.entity_id} has uncovered type domain")
            if not decl.shape.cases:
                raise BoundValidationError(f"entity {entity.entity_id} has empty shape cases")
            if decl.shape.conflict != false_g and arena.satisfiable(decl.shape.conflict) is not Proof.NO:
                raise BoundValidationError(f"entity {entity.entity_id} has conflicting shapes")
            if decl.shape.missing != false_g and escapes_invalid(decl.shape.missing, not_ent_inv_g, unknown_ent_inv):
                raise BoundValidationError(f"entity {entity.entity_id} has uncovered shape domain")

    for _ref_id, bref in program.references:
        if not isinstance(bref.access_plan_id, NoPlan):
            if not isinstance(program.operation(bref.access_plan_id), AccessPlan):
                raise BoundValidationError(
                    f"reference {bref.reference_id} points to non-AccessPlan {bref.access_plan_id}"
                )
        if bref.targets.missing != false_g and arena.satisfiable(bref.targets.missing) is not Proof.NO:
            from alforce.hir.semantic_values import OperationID as _ValOperationID

            ref_nid = (
                bref.access_plan_id.owner.node_id
                if isinstance(bref.access_plan_id, PlanID)
                and isinstance(bref.access_plan_id.owner, _ValOperationID)
                else bref.reference_id.node_id
            )
            inv_g = program.invalid_guard_for_node(ref_nid, arena)
            not_ref_file_inv_g, unknown_ref_file_inv = _file_invalid_guards(
                bref.reference_id.owner.file_id
            )
            uncovered = arena.and_(bref.targets.missing, arena.not_(inv_g))
            if escapes_invalid(uncovered, not_ref_file_inv_g, unknown_ref_file_inv):
                raise BoundValidationError(
                    f"unbound reference {bref.reference_id}: missing target coverage"
                )
        for case in bref.targets.cases:
            program.entity(case.value)

    from alforce.hir.semantic_plans import (
        DataTargetDesignator,
        DynamicByteExtent,
        NoGuardedLifetime,
        StaticByteExtent,
        StorageLifetime,
        StoragePlan,
    )
    from alforce.hir.semantic_values import EntityKind as _ValEntityKind, StorageID as _ValStorageID

    for layout in program.layouts:
        program.entity(layout.type_id.defining_entity)
        for member_gv in layout.members:
            for mc in member_gv.cases:
                program.entity(mc.value.entity)
        for gv in (layout.size, layout.alignment):
            if (
                not gv.cases
                or arena.satisfiable(gv.missing) is not Proof.NO
                or arena.satisfiable(gv.conflict) is not Proof.NO
            ):
                raise BoundValidationError(f"incomplete or conflicting type layout {layout.type_id}")
        if layout.type_id.defining_entity.kind is _ValEntityKind.DERIVED_TYPE:
            for sz_c in layout.size.cases:
                if not isinstance(sz_c.value, StaticByteExtent):
                    raise BoundValidationError(
                        f"derived type layout {layout.type_id} requires StaticByteExtent, got {sz_c.value!r}"
                    )

    seen_entity_guards: dict[EntityID, list[tuple[StorageID, GuardID]]] = {}
    for splan in program.storage:
        assert isinstance(splan, StoragePlan)
        if splan.storage_id.kind is StorageKind.COMMON:
            for bc in splan.byte_size.cases:
                if not isinstance(bc.value, StaticByteExtent):
                    raise BoundValidationError(
                        f"COMMON storage {splan.storage_id} requires StaticByteExtent, got {bc.value!r}"
                    )
        plan_static_sizes = [
            bc.value.byte_count for bc in splan.byte_size.cases if isinstance(bc.value, StaticByteExtent)
        ]
        max_plan_bytes = max(plan_static_sizes) if plan_static_sizes else None
        for mem in splan.members:
            program.entity(mem.entity)
            for prev_sid, prev_g in seen_entity_guards.get(mem.entity, ()):
                if prev_sid != splan.storage_id and arena.satisfiable(arena.and_(prev_g, mem.guard)) is not Proof.NO:
                    raise BoundValidationError(
                        f"entity {mem.entity} owned by multiple StoragePlans ({prev_sid} and {splan.storage_id})"
                    )
            seen_entity_guards.setdefault(mem.entity, []).append((splan.storage_id, mem.guard))
            for oc in mem.byte_offset.cases:
                if oc.value < 0:
                    raise BoundValidationError(
                        f"storage member {mem.entity} in {splan.storage_id} has negative byte_offset {oc.value}"
                    )
                if max_plan_bytes is not None:
                    for m_sz_c in mem.byte_size.cases:
                        if isinstance(m_sz_c.value, StaticByteExtent) and oc.value + m_sz_c.value.byte_count > max_plan_bytes:
                            raise BoundValidationError(
                                f"storage member {mem.entity} exceeds StoragePlan {splan.storage_id} bounds"
                            )
        for gv in (splan.byte_size, splan.alignment):
            if (
                not gv.cases
                or arena.satisfiable(gv.missing) is not Proof.NO
                or arena.satisfiable(gv.conflict) is not Proof.NO
            ):
                raise BoundValidationError(f"incomplete or conflicting storage layout {splan.storage_id}")
        if splan.lifetime in (StorageLifetime.MODULE, StorageLifetime.COMMON) or bool(splan.initialization):
            for bc in splan.byte_size.cases:
                if isinstance(bc.value, DynamicByteExtent):
                    raise BoundValidationError(
                        f"static/initialized storage {splan.storage_id} cannot have DynamicByteExtent"
                    )
        if not isinstance(splan.guarded_lifetime, NoGuardedLifetime):
            for lt_c in splan.guarded_lifetime.cases:
                if lt_c.value is StorageLifetime.AUTOMATIC:
                    continue
                for bc in splan.byte_size.cases:
                    if isinstance(bc.value, DynamicByteExtent) and (
                        arena.satisfiable(arena.and_(lt_c.guard, bc.guard)) is not Proof.NO
                    ):
                        raise BoundValidationError(
                            f"non-automatic storage arm {splan.storage_id} cannot have DynamicByteExtent"
                        )
        for init_gv in splan.initialization:
            for init_c in init_gv.cases:
                program.entity(init_c.value.entity)
                for wr in init_c.value.writes:
                    program.entity(wr.target.base_entity)
                    if isinstance(wr.pointer_target, DataTargetDesignator):
                        program.entity(wr.pointer_target.base_entity)

    for entity in program.entities:
        not_ent_inv_g, unknown_ent_inv = _file_invalid_guards(entity.entity_id.scope.file_id)
        for decl in entity.declarations:
            if not escapes_invalid(decl.guard, not_ent_inv_g, unknown_ent_inv):
                continue
            for sc in decl.storage.cases:
                if isinstance(sc.value, _ValStorageID):
                    program.storage_plan(sc.value)

    from alforce.hir.semantic_plans import NameKind as _NameKind
    seen_alloc_names: dict[tuple[object, str], list[tuple[EntityID, GuardID]]] = {}
    for np in program.names:
        if np.name_kind is not _NameKind.ALLOCATED:
            continue
        if np.entity.kind in (_ValEntityKind.DERIVED_TYPE, _ValEntityKind.SYNTHETIC):
            continue
        ent_n = program.entity(np.entity)
        if any(rc.value.component for d in ent_n.declarations for rc in d.role.cases):
            continue
        not_np_inv_g, _ = _file_invalid_guards(np.entity.scope.file_id)
        ns_key = (np.namespace_scope, np.emitted_name)
        for prev_eid, prev_g in seen_alloc_names.get(ns_key, ()):
            if (
                prev_eid != np.entity
                and arena.satisfiable(arena.and_(prev_g, np.guard, not_np_inv_g)) is not Proof.NO
            ):
                raise BoundValidationError(
                    f"duplicate NamePlan emitted_name '{np.emitted_name}' in scope {np.namespace_scope}"
                )
        seen_alloc_names.setdefault(ns_key, []).append((np.entity, np.guard))


def iter_post_seal_consumer_paths(src_root: Path) -> list[Path]:
    """Return every post-seal consumer Python module that must obey legacy isolation."""
    paths = [src_root / "passes" / "bound_lowering.py"]
    emit_pass = src_root / "passes" / "emit_pass.py"
    if emit_pass.is_file():
        paths.append(emit_pass)
    lowering_dir = src_root / "lowering"
    if lowering_dir.is_dir():
        paths.extend(sorted(lowering_dir.glob("*.py")))
    cpp_ir_dir = src_root / "cpp_ir"
    if cpp_ir_dir.is_dir():
        paths.extend(sorted(cpp_ir_dir.glob("*.py")))
    return paths


class BoundValidationPass(Pass):
    """Validate sealed BoundProgram invariants before post-seal BoundLoweringPass."""

    name = "bound-validation"
    description = "Validate sealed BoundProgram completeness and guard coverage"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "bound_program", "guard_domain"}
    produces = {"bound_validated"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder = ctx.semantic_builder
        program: BoundProgram | None = ctx.bound_program
        if builder is None or program is None or not getattr(builder, "is_sealed", False):
            ctx.bound_validated = False
            dc.error("E_BOUND", "bound-validation requires a sealed BoundProgram")
            return PassResult.failure(dc, partial_output=input_data)

        try:
            validate_bound_program(program, expected_compilation_id=builder.compilation_id)
        except (MissingBoundRecord, BoundValidationError) as exc:
            ctx.bound_validated = False
            dc.error("E_BOUND", str(exc))
            return PassResult.failure(dc, partial_output=input_data)

        ctx.bound_validated = True
        return PassResult.success(input_data, diagnostics=dc)
