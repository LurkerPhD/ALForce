"""Sealed, ID-addressed semantic program model."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from src.hir.semantic_plans import (
    AccessPlan,
    BoundDeclaration,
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
    CompilationID,
    EntityID,
    GuardID,
    NodeID,
    PlanID,
    ReferenceID,
    StorageID,
    TypeID,
)
from src.hir.source_model import SourceNode, SourceNodeKind, validate_source_node_schema


class MissingBoundRecord(KeyError):
    """An ID requested by lowering was not published by semantic analysis."""


@dataclass(frozen=True, slots=True)
class BoundEntity:
    entity_id: EntityID
    declarations: tuple[BoundDeclaration, ...]


@dataclass(frozen=True, slots=True)
class BoundProgramUnitSyntax:
    source: SourceNode


@dataclass(frozen=True, slots=True)
class BoundDeclarationSyntax:
    source: SourceNode


@dataclass(frozen=True, slots=True)
class BoundStatementSyntax:
    source: SourceNode


@dataclass(frozen=True, slots=True)
class BoundConstructSyntax:
    source: SourceNode


@dataclass(frozen=True, slots=True)
class BoundExpressionSyntax:
    source: SourceNode


@dataclass(frozen=True, slots=True)
class BoundDesignatorSyntax:
    source: SourceNode


@dataclass(frozen=True, slots=True)
class BoundTypeSpecificationSyntax:
    source: SourceNode


@dataclass(frozen=True, slots=True)
class BoundInterfaceBlockSyntax:
    source: SourceNode


@dataclass(frozen=True, slots=True)
class BoundUseStatementSyntax:
    source: SourceNode


@dataclass(frozen=True, slots=True)
class BoundIOStatementSyntax:
    source: SourceNode


@dataclass(frozen=True, slots=True)
class BoundDirectiveSyntax:
    source: SourceNode


BoundSyntax = (
    BoundProgramUnitSyntax | BoundDeclarationSyntax | BoundStatementSyntax
    | BoundConstructSyntax | BoundExpressionSyntax | BoundDesignatorSyntax
    | BoundTypeSpecificationSyntax | BoundInterfaceBlockSyntax
    | BoundUseStatementSyntax | BoundIOStatementSyntax | BoundDirectiveSyntax
)
BOUND_SYNTAX_KINDS: Mapping[type[BoundSyntax], SourceNodeKind] = MappingProxyType({
    BoundProgramUnitSyntax: SourceNodeKind.PROGRAM_UNIT,
    BoundDeclarationSyntax: SourceNodeKind.DECLARATION,
    BoundStatementSyntax: SourceNodeKind.STATEMENT,
    BoundConstructSyntax: SourceNodeKind.CONSTRUCT,
    BoundExpressionSyntax: SourceNodeKind.EXPRESSION,
    BoundDesignatorSyntax: SourceNodeKind.DESIGNATOR,
    BoundTypeSpecificationSyntax: SourceNodeKind.TYPE_SPECIFICATION,
    BoundInterfaceBlockSyntax: SourceNodeKind.INTERFACE_BLOCK,
    BoundUseStatementSyntax: SourceNodeKind.USE_STATEMENT,
    BoundIOStatementSyntax: SourceNodeKind.IO_STATEMENT,
    BoundDirectiveSyntax: SourceNodeKind.DIRECTIVE,
})


BoundRecordID = EntityID | ReferenceID | PlanID | TypeID | StorageID


@dataclass(frozen=True, slots=True)
class NoBoundAssociations:
    """Explicitly classifies syntax that has no semantic record association."""


BoundAssociations = tuple[BoundRecordID, ...] | NoBoundAssociations


@dataclass(frozen=True, slots=True)
class BoundNode:
    node_id: NodeID
    syntax: BoundSyntax
    source_guard: GuardID
    records: BoundAssociations

    def __post_init__(self) -> None:
        source = self.syntax.source
        if source.kind is not BOUND_SYNTAX_KINDS[type(self.syntax)]:
            raise ValueError(f"bound syntax kind mismatch for {self.node_id}")
        validate_source_node_schema(source)
        if source.node_id != self.node_id or source.source_guard != self.source_guard:
            raise ValueError(f"bound syntax identity/guard mismatch for {self.node_id}")
        if isinstance(self.records, tuple) and not self.records:
            raise ValueError("use NoBoundAssociations for syntax without semantic associations")


PlanRecord = AccessPlan | CallPlan | ExportPlan | IOPlan | LifecyclePlan | ProcedurePlan


@dataclass(frozen=True, slots=True)
class BoundProgram:
    compilation_id: CompilationID
    nodes: tuple[BoundNode, ...]
    root_node_ids: tuple[NodeID, ...]
    entities: tuple[BoundEntity, ...]
    references: tuple[tuple[ReferenceID, BoundReference], ...]
    operations: tuple[tuple[PlanID, PlanRecord], ...]
    layouts: tuple[TypeLayout, ...]
    storage: tuple[StoragePlan, ...]
    names: tuple[NamePlan, ...]
    exports: tuple[tuple[PlanID, ExportPlan], ...]

    def __post_init__(self) -> None:
        node_ids = tuple(node.node_id for node in self.nodes)
        if len(node_ids) != len(set(node_ids)):
            raise ValueError("bound program contains duplicate node IDs")

    def node(self, node_id: NodeID) -> BoundNode:
        for node in self.nodes:
            if node.node_id == node_id:
                return node
        raise MissingBoundRecord(node_id)

    def root_nodes(self) -> tuple[BoundNode, ...]:
        return tuple(self.node(node_id) for node_id in self.root_node_ids)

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

    def storage_plan(self, storage_id: StorageID) -> StoragePlan:
        for plan in self.storage:
            if plan.storage_id == storage_id:
                return plan
        raise MissingBoundRecord(storage_id)

    def names_for(self, entity_id: EntityID) -> tuple[NamePlan, ...]:
        matches = tuple(name for name in self.names if name.entity == entity_id)
        if not matches:
            raise MissingBoundRecord(entity_id)
        return matches

    def export_plan(self, plan_id: PlanID) -> ExportPlan:
        for key, value in self.exports:
            if key == plan_id:
                return value
        raise MissingBoundRecord(plan_id)
