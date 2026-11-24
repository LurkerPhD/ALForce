"""WP2.6 Pass 3: publish scalar TypeLayout, StoragePlan, and LifecyclePlan records."""

from __future__ import annotations

from src.hir.guards import GuardArena, Proof
from src.hir.semantic_builder import SemanticBuilder, StageToken, make_guarded_value
from src.hir.semantic_plans import (
    NoAliasAnchor,
    ShapeSpec,
    StorageLifetime,
    StorageMember,
    StoragePlan,
    TypeComponent,
    TypeLayout,
)
from src.hir.semantic_values import (
    CoverageEvidenceKind,
    EntityKind,
    ExplicitCharacterLength,
    ExplicitKind,
    GuardedCase,
    GuardedValue,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    ScopeKind,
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
    if texpr.category is IntrinsicCategory.CHARACTER:
        if (
            isinstance(texpr.character_length, ExplicitCharacterLength)
            and isinstance(texpr.character_length.expression, IntegerLiteral)
        ):
            return max(1, int(texpr.character_length.expression.value))
        return 1
    if isinstance(texpr.kind, ExplicitKind) and isinstance(texpr.kind.expression, IntegerLiteral):
        return int(texpr.kind.expression.value)
    if texpr.category is IntrinsicCategory.REAL:
        return real_w
    if texpr.category is IntrinsicCategory.COMPLEX:
        return real_w * 2
    return int_w


def _shape_element_count(shape: ShapeSpec) -> int:
    total = 1
    for dim in shape.dimensions:
        if not dim.lower_value.cases or not dim.upper_value.cases:
            return 0
        lb = dim.lower_value.cases[0].value
        ub = dim.upper_value.cases[0].value
        total *= max(0, ub - lb + 1)
    return total


class StorageLifecyclePlanPass(Pass):
    """Emit TypeLayout and local StoragePlan records for solved entities."""

    name = "storage-lifecycle-plan"
    description = "Compute scalar and array storage layouts and lifecycle plans"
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

        for dt in builder.derived_types():
            type_id = dt.type_id
            comp_gvs: list[GuardedValue[TypeComponent]] = []
            total_sz = 0
            max_align = 1
            for idx, mem in enumerate(dt.members):
                m_decls = builder.bound_declarations(mem.entity_id)
                if not m_decls:
                    continue
                m_decl = m_decls[0]
                comp = TypeComponent(
                    entity=mem.entity_id,
                    source_order=idx,
                    type=m_decl.type,
                    shape=m_decl.shape,
                )
                comp_gvs.append(
                    make_guarded_value(
                        arena,
                        mem.guard,
                        (GuardedCase(mem.guard, comp, (mem.origin or dt.origin,)),),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                        input_ids=(type_id, mem.entity_id),
                    )
                )
                elem_sz = (
                    _scalar_size_bytes(m_decl.type.cases[0].value, int_w, real_w)
                    if m_decl.type.cases and isinstance(m_decl.type.cases[0].value, IntrinsicTypeExpr)
                    else int_w
                )
                count = (
                    _shape_element_count(m_decl.shape.cases[0].value)
                    if m_decl.shape.cases and isinstance(m_decl.shape.cases[0].value, ShapeSpec)
                    else 1
                )
                total_sz += elem_sz * count
                max_align = max(max_align, elem_sz)
            dt_size_gv = make_guarded_value(
                arena,
                dt.guard,
                (GuardedCase(dt.guard, max(1, total_sz), (dt.origin,)),),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(dt.entity_id, type_id),
            )
            dt_align_gv = make_guarded_value(
                arena,
                dt.guard,
                (GuardedCase(dt.guard, max_align, (dt.origin,)),),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(dt.entity_id, type_id),
            )
            builder.add_layout(
                TypeLayout(
                    type_id=type_id,
                    guard=dt.guard,
                    parent_types=(),
                    members=tuple(comp_gvs),
                    bindings=(),
                    generics=(),
                    finals=(),
                    size=dt_size_gv,
                    alignment=dt_align_gv,
                )
            )

        for entity in builder.entities():
            eid = entity.entity_id
            if eid.kind in (EntityKind.PROCEDURE, EntityKind.SYNTHETIC, EntityKind.DERIVED_TYPE):
                continue
            decls = entity.declarations
            if not decls:
                continue
            bdecl = decls[0]
            if any(c.value.parameter or c.value.component for c in bdecl.role.cases):
                continue

            type_id = TypeID(defining_entity=eid, declaration_node=eid.declaration_node)
            size_cases: list[GuardedCase[int]] = []
            align_cases: list[GuardedCase[int]] = []
            for tc in bdecl.type.cases:
                elem_sz = (
                    _scalar_size_bytes(tc.value, int_w, real_w)
                    if isinstance(tc.value, IntrinsicTypeExpr)
                    else int_w
                )
                for sc in bdecl.shape.cases:
                    inter = arena.and_(tc.guard, sc.guard)
                    if arena.satisfiable(inter) is Proof.NO:
                        continue
                    count = _shape_element_count(sc.value) if isinstance(sc.value, ShapeSpec) else 1
                    size_cases.append(
                        GuardedCase(inter, elem_sz * count, (*tc.provenance, *sc.provenance))
                    )
                    align_cases.append(
                        GuardedCase(inter, elem_sz, (*tc.provenance, *sc.provenance))
                    )
            size_gv = make_guarded_value(
                arena,
                bdecl.guard,
                tuple(size_cases),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(eid, type_id),
            )
            align_gv = make_guarded_value(
                arena,
                bdecl.guard,
                tuple(align_cases),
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
                    alignment=align_gv,
                )
            )
            if any(c.value.dummy for c in bdecl.role.cases):
                continue
            is_mod_storage = eid.scope.kind in (ScopeKind.MODULE, ScopeKind.SUBMODULE)
            storage_id = StorageID(
                owner=bdecl.owner,
                kind=StorageKind.MODULE if is_mod_storage else StorageKind.LOCAL,
                declaration_node=eid.declaration_node,
            )
            member = StorageMember(
                entity=eid,
                guard=bdecl.guard,
                type=bdecl.type,
                shape=bdecl.shape,
                byte_size=size_gv,
                byte_offset=offset_gv,
                alignment=align_gv,
                alias_anchor=NoAliasAnchor(),
            )
            builder.add_storage(
                StoragePlan(
                    storage_id=storage_id,
                    owner=bdecl.owner,
                    guard=bdecl.guard,
                    members=(member,),
                    lifetime=StorageLifetime.MODULE if is_mod_storage else StorageLifetime.AUTOMATIC,
                    byte_size=size_gv,
                    alignment=align_gv,
                    initialization=(),
                )
            )

        builder.freeze_domain("layouts", stage_name="storage-lifecycle-plan", completed_pass=self.name)
        builder.freeze_domain("storage", stage_name="storage-lifecycle-plan", completed_pass=self.name)
        ctx.storage_lifecycle_ready = StageToken(
            "storage-lifecycle-plan", self.name, ("layouts", "storage")
        )
        return PassResult.success(input_data, diagnostics=dc)
