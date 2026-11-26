"""WP2.7 Pass 2: validate sealed BoundProgram and enforce post-seal legacy isolation."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from src.hir.bound_program import BoundProgram, MissingBoundRecord
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_plans import (
    AccessPlan,
    BoundProcedureTarget,
    CallPlan,
    IntrinsicCallPlan,
    ProcedurePlan,
    StatementFunctionPlan,
    StatementFunctionTarget,
)
from src.hir.semantic_builder import BoundValidationError
from src.hir.semantic_values import (
    CompilationID,
    EntityID,
    GuardID,
    NodeID,
    GuardedValue,
    NoPlan,
    PlanFamily,
    PlanID,
    ReferenceID,
    StorageID,
    StorageKind,
    TypeID,
)
from src.passes.infrastructure import (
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
    "src.symbol_table",
    "src.lowering.call_hir",
    "src.lowering.common_hir",
    "src.lowering.decl_hir",
    "src.lowering.entry_hir",
    "src.lowering.equiv_hir",
    "src.lowering.expr_hir",
    "src.lowering.final_hir",
    "src.lowering.intent_hir",
    "src.lowering.io_hir",
    "src.lowering.stmt_hir",
    "src.lowering.unit_hir",
    "src.passes.callee_signature_pass",
    "src.passes.call_abi_classifier",
    "src.passes.call_arg_count",
    "src.passes.forward_decls",
    "src.passes.stmt_func_detect",
    "src.passes.module_use_pass",
    "src.passes.cross_file_map",
    "src.passes.cross_file",
    "src.passes.generic_interface_resolve",
    "src.passes.entry_expander",
    "src.passes.char_len",
    "src.passes.array_result_pass",
    "src.passes.type_decl_pass",
    "src.passes.operator_overload_resolve",
    "src.hir.finalize",
    "src.passes.save_param_pass",
    "src.passes.param_collect_pass",
    "src.passes.common_layout",
    "src.passes.common_lowering",
    "src.passes.equiv_analyzer",
    "src.passes.blockdata_pass",
    "src.passes.blockdata_gen_pass",
    "src.passes.cray_pointer_resolver",
    "src.passes.cray_fixup",
    "src.passes.common_data_init",
    "src.passes.format_collector",
    "src.passes.namelist_resolve_pass",
    "src.passes.write_hoist",
    "src.passes.flow_analysis",
    "src.passes.char_to_hollerith",
    "src.passes.hollerith_resolve_pass",
)


_VERIFIED_POST_SEAL_SOURCES: set[str] = set()


def assert_no_legacy_post_seal_access(target: str) -> None:
    """Verify post-seal consumer code does not reference legacy AST/symbol-table state."""
    if target in _VERIFIED_POST_SEAL_SOURCES:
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
    """Verify every ID, GuardedValue coverage invariant, and reference in BoundProgram."""
    if expected_compilation_id is not None and program.compilation_id != expected_compilation_id:
        raise MissingBoundRecord(expected_compilation_id)

    for root_id in program.root_node_ids:
        program.node(root_id)

    for node in program.nodes:
        if not isinstance(node.records, tuple):
            continue
        for rec_id in node.records:
            if isinstance(rec_id, EntityID):
                program.entity(rec_id)
            elif isinstance(rec_id, ReferenceID):
                program.reference(rec_id)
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

    arena = GuardArena.from_snapshot(program.guard_domain)
    def validate_expr_facts(node_id: NodeID, value: GuardedValue[Any]) -> None:
        program.node(node_id)
        inv_g = program.invalid_guard_for_node(node_id, arena)
        effective_missing = arena.and_(value.missing, arena.not_(inv_g))
        if (not value.cases or arena.satisfiable(effective_missing) is not Proof.NO
                or arena.satisfiable(value.conflict) is not Proof.NO
                or arena.satisfiable(value.unknown) is not Proof.NO):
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
            values: tuple[GuardedValue[Any], ...] = (plan.result, *plan.formal_slots, *plan.hidden_slots)
        elif isinstance(plan, StatementFunctionPlan):
            program.entity(plan.entity)
            for entity_id in plan.dummy_entities:
                program.entity(entity_id)
            values = (plan.return_type, *plan.dummy_types)
        elif isinstance(plan, CallPlan):
            values = (plan.variant, *plan.argument_slots)
            for call_case in plan.variant.cases:
                target = call_case.value.target
                if isinstance(target, BoundProcedureTarget):
                    if not isinstance(program.operation(target.procedure_plan), ProcedurePlan):
                        raise BoundValidationError(f"invalid procedure call target {target.procedure_plan}")
                elif isinstance(target, StatementFunctionTarget):
                    if not isinstance(program.operation(target.plan_id), StatementFunctionPlan):
                        raise BoundValidationError(f"invalid statement function target {target.plan_id}")
        elif isinstance(plan, AccessPlan):
            values = (plan.entity, plan.kind, plan.component_path, plan.rank, plan.dimensions, plan.descriptor, plan.writable)
        elif isinstance(plan, IntrinsicCallPlan):
            values = (plan.variant,)
        else:
            continue
        from src.hir.semantic_values import OperationID as _PlanOpID

        plan_inv_g = (
            program.invalid_guard_for_node(_plan_id.owner.node_id, arena)
            if isinstance(_plan_id.owner, _PlanOpID)
            else arena.false()
        )
        for value in values:
            effective_missing = arena.and_(value.missing, arena.not_(plan_inv_g))
            if (not value.cases or arena.satisfiable(effective_missing) is not Proof.NO
                    or arena.satisfiable(value.conflict) is not Proof.NO):
                raise BoundValidationError(f"incomplete or conflicting plan {plan.plan_id}")
    for _plan_id, export in program.exports:
        for prototype in export.prototypes:
            if not isinstance(program.operation(prototype), ProcedurePlan):
                raise BoundValidationError(f"prototype is not a procedure plan: {prototype}")
    for entity in program.entities:
        program.names_for(entity.entity_id)
        for decl in entity.declarations:
            if not decl.type.cases:
                raise BoundValidationError(f"entity {entity.entity_id} has empty type cases")
            if arena.satisfiable(decl.type.conflict) is not Proof.NO:
                raise BoundValidationError(f"entity {entity.entity_id} has conflicting types")
            if arena.satisfiable(decl.type.missing) is not Proof.NO:
                raise BoundValidationError(f"entity {entity.entity_id} has uncovered type domain")
            if not decl.shape.cases:
                raise BoundValidationError(f"entity {entity.entity_id} has empty shape cases")
            if arena.satisfiable(decl.shape.conflict) is not Proof.NO:
                raise BoundValidationError(f"entity {entity.entity_id} has conflicting shapes")
            if arena.satisfiable(decl.shape.missing) is not Proof.NO:
                raise BoundValidationError(f"entity {entity.entity_id} has uncovered shape domain")

    for _ref_id, bref in program.references:
        if not isinstance(bref.access_plan_id, NoPlan):
            program.operation(bref.access_plan_id)
        if arena.satisfiable(bref.targets.missing) is not Proof.NO:
            from src.hir.semantic_values import OperationID as _ValOperationID

            ref_nid = (
                bref.access_plan_id.owner.node_id
                if isinstance(bref.access_plan_id, PlanID)
                and isinstance(bref.access_plan_id.owner, _ValOperationID)
                else None
            )
            inv_g = (
                program.invalid_guard_for_node(ref_nid, arena)
                if ref_nid is not None
                else arena.false()
            )
            uncovered = arena.and_(bref.targets.missing, arena.not_(inv_g))
            if arena.satisfiable(uncovered) is not Proof.NO:
                raise BoundValidationError(
                    f"unbound reference {bref.reference_id}: missing target coverage"
                )
        for case in bref.targets.cases:
            program.entity(case.value)

    from src.hir.semantic_plans import (
        DataTargetDesignator,
        DynamicByteExtent,
        NoGuardedLifetime,
        StaticByteExtent,
        StorageLifetime,
        StoragePlan,
    )
    from src.hir.semantic_values import EntityKind as _ValEntityKind, StorageID as _ValStorageID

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
        for act_gv in splan.initialization:
            for act_c in act_gv.cases:
                program.entity(act_c.value.entity)
                for wr in act_c.value.writes:
                    program.entity(wr.target.base_entity)
                    if isinstance(wr.pointer_target, DataTargetDesignator):
                        program.entity(wr.pointer_target.base_entity)

    for entity in program.entities:
        for decl in entity.declarations:
            for sc in decl.storage.cases:
                if isinstance(sc.value, _ValStorageID):
                    program.storage_plan(sc.value)

    from src.hir.semantic_plans import NameKind as _NameKind
    seen_alloc_names: dict[tuple[object, str], list[tuple[EntityID, GuardID]]] = {}
    for np in program.names:
        if np.name_kind is not _NameKind.ALLOCATED:
            continue
        if np.entity.kind in (_ValEntityKind.DERIVED_TYPE, _ValEntityKind.SYNTHETIC):
            continue
        ent_n = program.entity(np.entity)
        if any(rc.value.component for d in ent_n.declarations for rc in d.role.cases):
            continue
        ns_key = (np.namespace_scope, np.emitted_name)
        for prev_eid, prev_g in seen_alloc_names.get(ns_key, ()):
            if prev_eid != np.entity and arena.satisfiable(arena.and_(prev_g, np.guard)) is not Proof.NO:
                raise BoundValidationError(
                    f"duplicate NamePlan emitted_name '{np.emitted_name}' in scope {np.namespace_scope}"
                )
        seen_alloc_names.setdefault(ns_key, []).append((np.entity, np.guard))


def iter_post_seal_consumer_paths(src_root: Path) -> list[Path]:
    """Return every post-seal consumer Python module that must obey legacy isolation."""
    paths = [src_root / "passes" / "bound_lowering.py"]
    lowering_dir = src_root / "lowering"
    if lowering_dir.is_dir():
        paths.extend(sorted(lowering_dir.glob("bound_*.py")))
    return paths


_VERIFIED_POST_SEAL_FILES: set[tuple[str, int, int]] = set()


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
            repo_src = Path(__file__).resolve().parents[1]
            for rel in iter_post_seal_consumer_paths(repo_src):
                if rel.is_file():
                    st = rel.stat()
                    cache_key = (str(rel), st.st_mtime_ns, st.st_size)
                    if cache_key not in _VERIFIED_POST_SEAL_FILES:
                        assert_no_legacy_post_seal_access(rel.read_text(encoding="utf-8"))
                        _VERIFIED_POST_SEAL_FILES.add(cache_key)
        except (MissingBoundRecord, BoundValidationError) as exc:
            ctx.bound_validated = False
            dc.error("E_BOUND", str(exc))
            return PassResult.failure(dc, partial_output=input_data)

        ctx.bound_validated = True
        return PassResult.success(input_data, diagnostics=dc)
