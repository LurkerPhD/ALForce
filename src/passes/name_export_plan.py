"""WP2.6 Pass 4: allocate emitted C++ names, ExportPlans, and finalize BoundNodes."""

from __future__ import annotations

from src.abi.target import AbiTarget, DEFAULT_TARGET
from src.hir.guards import GuardArena
from src.hir.semantic_builder import SemanticBuilder, StageToken, make_guarded_value
from src.hir.semantic_plans import ExportPlan, NameKind, NamePlan, Visibility
from src.hir.semantic_values import (
    CoverageEvidenceKind,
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

        for entity in builder.entities():
            eid = entity.entity_id
            decls = entity.declarations
            domain = decls[0].guard if decls else arena.true()
            raw_name = builder.entity_name(eid)
            emitted_name = abi.safe_ident(raw_name.lower())
            vis_gv = make_guarded_value(
                arena,
                domain,
                (GuardedCase(domain, Visibility.INTERNAL, ()),),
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
                    name_kind=NameKind.ALLOCATED,
                )
            )
            unit_decls.setdefault(eid.scope, []).append(eid)

        for unit in builder.units():
            unit_guard = builder.node_guard(unit.unit_node_id)
            exp_plan_id = PlanID(
                OperationID(unit.unit_node_id, OperationKind.LIFECYCLE, 0),
                PlanFamily.EXPORT,
            )
            builder.add_export_plan(
                exp_plan_id,
                ExportPlan(
                    plan_id=exp_plan_id,
                    owner=unit.unit_scope,
                    guard=unit_guard,
                    declarations=tuple(unit_decls.get(unit.unit_scope, ())),
                    prototypes=(),
                    definitions=(exp_plan_id,),
                    header_dependencies=(),
                    source_event_slice=(),
                ),
            )
            builder.associate_node_record(unit.unit_node_id, exp_plan_id)

        builder.finalize_bound_nodes()
        builder.freeze_domain("exports", stage_name="name-export-plan", completed_pass=self.name)
        ctx.export_ready = StageToken("name-export-plan", self.name, ("exports",))
        return PassResult.success(input_data, diagnostics=dc)
