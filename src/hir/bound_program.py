"""Sealed, ID-addressed semantic program model."""

from __future__ import annotations

from dataclasses import dataclass

from src.hir.semantic_plans import (
    AccessPlan,
    CallPlan,
    ExportPlan,
    IOPlan,
    LifecyclePlan,
    NamePlan,
    ProcedurePlan,
    StoragePlan,
    TypeLayout,
)
from src.hir.semantic_values import (
    BoundReference,
    EntityID,
    PlanID,
    ReferenceID,
    TypeID,
)


class MissingBoundRecord(KeyError):
    """An ID requested by lowering was not published by semantic analysis."""


@dataclass(frozen=True, slots=True)
class BoundEntity:
    entity_id: EntityID
    facts: tuple[tuple[str, str], ...]


PlanRecord = (
    AccessPlan | CallPlan | ExportPlan | IOPlan | LifecyclePlan | NamePlan
    | ProcedurePlan | StoragePlan | TypeLayout
)


@dataclass(frozen=True, slots=True)
class BoundProgram:
    compilation_key: tuple[str | int, ...]
    entities: tuple[BoundEntity, ...]
    references: tuple[tuple[ReferenceID, BoundReference], ...]
    operations: tuple[tuple[PlanID, PlanRecord], ...]
    layouts: tuple[TypeLayout, ...]

    def entity(self, entity_id: EntityID) -> BoundEntity:
        for entity in self.entities:
            if entity.entity_id == entity_id:
                return entity
        raise MissingBoundRecord(entity_id)

    def reference(self, reference_id: ReferenceID) -> BoundReference:
        for key, value in self.references:
            if key == reference_id:
                return value
        raise MissingBoundRecord(reference_id)

    def operation(self, plan_id: PlanID) -> PlanRecord:
        for key, value in self.operations:
            if key == plan_id:
                return value
        raise MissingBoundRecord(plan_id)

    def type_layout(self, type_id: TypeID) -> TypeLayout:
        for layout in self.layouts:
            if layout.type_id == type_id:
                return layout
        raise MissingBoundRecord(type_id)
