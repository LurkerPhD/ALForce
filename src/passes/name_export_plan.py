"""WP2.6 Pass 4: allocate emitted C++ names, ExportPlans, and finalize BoundNodes."""

from __future__ import annotations

from src.abi.target import AbiTarget, DEFAULT_TARGET
from src.hir.guards import GuardArena
from src.hir.semantic_builder import SemanticBuilder, StageToken, make_guarded_value
from src.hir.semantic_plans import (BoundProcedureTarget, CallPlan, ExportPlan, NameKind,
                                    NamePlan, ProcedurePlan, Visibility)
from src.hir.semantic_values import (
    CoverageEvidenceKind,
    EntityKind,
    GuardedCase,
    OperationID,
    OperationKind,
    PlanFamily,
    PlanID,
)
from src.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)


class NameExportPlanPass(Pass):
    """Allocate ABI-safe identifiers, publish NamePlans/ExportPlans, and finalize BoundNodes."""

    name = "name-export-plan"
    description = "Publish NamePlan, ExportPlan, and finalized BoundNode graph"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "abi_target", "storage_lifecycle_ready"}
    produces = {"export_ready"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "name-export-plan missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        abi: AbiTarget = ctx.abi_target or DEFAULT_TARGET
        arena: GuardArena = builder.guard_arena()
        unit_decls: dict[object, list] = {}
        procedures = {plan.procedure: plan for _, plan in builder.operations()
                      if isinstance(plan, ProcedurePlan)}

        for entity in builder.entities():
            eid = entity.entity_id
            decls = entity.declarations
            proc = procedures.get(eid)
            domain = proc.guard if proc is not None else decls[0].guard if decls else arena.true()
            raw_name = builder.entity_name(eid)
            emitted_name = proc.fixed_abi_name if proc is not None else abi.safe_ident(raw_name.lower())
            vis_gv = make_guarded_value(
                arena,
                domain,
                (GuardedCase(domain, Visibility.EXPORTED if proc is not None else Visibility.INTERNAL, ()),),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(eid,),
            )
            builder.add_name_plan(
                NamePlan(
                    entity=eid,
                    guard=domain,
                    emitted_name=emitted_name,
                    namespace_scope=eid.scope,
                    visibility=vis_gv,
                    name_kind=NameKind.FIXED_ABI if proc is not None else NameKind.ALLOCATED,
                )
            )
            is_stmt_func = any(role.value.statement_function
                               for decl in decls for role in decl.role.cases)
            is_external = any(role.value.external for decl in decls for role in decl.role.cases)
            is_stmt_dummy = any(eid in sf.dummy_entities for sf in builder.stmt_funcs())
            if eid.kind is not EntityKind.PROCEDURE and not (is_stmt_func or is_external or is_stmt_dummy):
                unit_decls.setdefault(eid.scope, []).append(eid)

        for unit in builder.units():
            unit_guard = builder.node_guard(unit.unit_node_id)
            proc = procedures.get(unit.proc_entity_id)
            exp_plan_id = PlanID(
                OperationID(unit.unit_node_id, OperationKind.LIFECYCLE, 0),
                PlanFamily.EXPORT,
            )
            call_nodes = {call.node_id for call in builder.calls() if call.scope_id == unit.unit_scope}
            header_deps = {
                target.entity.scope.file_id
                for _, call_plan in builder.operations() if isinstance(call_plan, CallPlan)
                and isinstance(call_plan.plan_id.owner, OperationID)
                and call_plan.plan_id.owner.node_id in call_nodes
                for case in call_plan.variant.cases
                for target in (case.value.target,)
                if isinstance(target, BoundProcedureTarget) and target.entity.scope.file_id != unit.file_id
            }
            builder.add_export_plan(
                exp_plan_id,
                ExportPlan(
                    plan_id=exp_plan_id,
                    owner=unit.unit_scope,
                    guard=unit_guard,
                    declarations=tuple(unit_decls.get(unit.unit_scope, ())),
                    prototypes=(proc.plan_id,) if proc is not None else (),
                    definitions=(proc.plan_id,) if proc is not None else (exp_plan_id,),
                    header_dependencies=tuple(sorted(header_deps, key=lambda file_id: repr(file_id.key))),
                    source_event_slice=(),
                ),
            )
            builder.associate_node_record(unit.unit_node_id, exp_plan_id)

        builder.finalize_bound_nodes()
        builder.freeze_domain("exports", stage_name="name-export-plan", completed_pass=self.name)
        ctx.export_ready = StageToken("name-export-plan", self.name, ("exports",))
        return PassResult.success(input_data, diagnostics=dc)
