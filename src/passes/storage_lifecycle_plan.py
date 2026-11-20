"""WP2.6 Pass 3: publish scalar TypeLayout, StoragePlan, and LifecyclePlan records."""

from __future__ import annotations

from src.hir.guards import GuardArena
from src.hir.semantic_builder import SemanticBuilder, StageToken, make_guarded_value
from src.hir.semantic_plans import (
    NoAliasAnchor,
    StorageLifetime,
    StorageMember,
    StoragePlan,
    TypeLayout,
)
from src.hir.semantic_values import (
    CoverageEvidenceKind,
    ExplicitKind,
    GuardedCase,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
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


def _scalar_size_bytes(texpr: IntrinsicTypeExpr, int_w: int, real_w: int) -> int:
    if isinstance(texpr.kind, ExplicitKind) and isinstance(texpr.kind.expression, IntegerLiteral):
        return int(texpr.kind.expression.value)
    if texpr.category is IntrinsicCategory.REAL:
        return real_w
    return int_w


class StorageLifecyclePlanPass(Pass):
    """Emit scalar TypeLayout and local StoragePlan records for solved entities."""

    name = "storage-lifecycle-plan"
    description = "Compute scalar storage layouts and lifecycle plans"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "planned_program"}
    produces = {"storage_lifecycle_ready"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "storage-lifecycle-plan missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        arena: GuardArena = builder.guard_arena()
        int_w = int(ctx.int_width)
        real_w = int(ctx.real_width)

        for entity in builder.entities():
            eid = entity.entity_id
            decls = entity.declarations
            if not decls:
                continue
            bdecl = decls[0]
            if any(c.value.parameter for c in bdecl.role.cases):
                continue

            type_id = TypeID(defining_entity=eid, declaration_node=eid.declaration_node)
            size_cases = tuple(
                GuardedCase(
                    c.guard,
                    _scalar_size_bytes(c.value, int_w, real_w)
                    if isinstance(c.value, IntrinsicTypeExpr)
                    else int_w,
                    c.provenance,
                )
                for c in bdecl.type.cases
            )
            size_gv = make_guarded_value(
                arena,
                bdecl.guard,
                size_cases,
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(eid, type_id),
            )
            offset_gv = make_guarded_value(
                arena,
                bdecl.guard,
                (GuardedCase(bdecl.guard, 0, ()),),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(eid, type_id),
            )
            builder.add_layout(
                TypeLayout(
                    type_id=type_id,
                    guard=bdecl.guard,
                    parent_types=(),
                    members=(),
                    bindings=(),
                    generics=(),
                    finals=(),
                    size=size_gv,
                    alignment=size_gv,
                )
            )
            storage_id = StorageID(
                owner=bdecl.owner,
                kind=StorageKind.LOCAL,
                declaration_node=eid.declaration_node,
            )
            member = StorageMember(
                entity=eid,
                guard=bdecl.guard,
                type=bdecl.type,
                shape=bdecl.shape,
                byte_size=size_gv,
                byte_offset=offset_gv,
                alignment=size_gv,
                alias_anchor=NoAliasAnchor(),
            )
            builder.add_storage(
                StoragePlan(
                    storage_id=storage_id,
                    owner=bdecl.owner,
                    guard=bdecl.guard,
                    members=(member,),
                    lifetime=StorageLifetime.AUTOMATIC,
                    byte_size=size_gv,
                    alignment=size_gv,
                    initialization=(),
                )
            )

        builder.freeze_domain("layouts", stage_name="storage-lifecycle-plan", completed_pass=self.name)
        builder.freeze_domain("storage", stage_name="storage-lifecycle-plan", completed_pass=self.name)
        ctx.storage_lifecycle_ready = StageToken(
            "storage-lifecycle-plan", self.name, ("layouts", "storage")
        )
        return PassResult.success(input_data, diagnostics=dc)
