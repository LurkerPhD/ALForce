"""Sealed, ID-addressed semantic program model."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, TypeAlias

from src.hir.guards import GuardArena
from src.hir.semantic_plans import (
    AccessPlan,
    BoundDeclaration,
    CallPlan,
    ExportPlan,
    IntrinsicCallPlan,
    IOPlan,
    LifecyclePlan,
    NamePlan,
    ProcedurePlan,
    ShapeState,
    StatementFunctionPlan,
    StoragePlan,
    TypeLayout,
)
from src.hir.semantic_values import (
    BoundReference,
    CompilationID,
    ConfigDomainStatus,
    EntityID,
    FileID,
    GuardedValue,
    GuardID,
    InvalidSubdomainRecord,
    NodeID,
    OriginID,
    PlanFamily,
    PlanID,
    ReferenceID,
    ScopeID,
    SemanticConstValue,
    StorageID,
    TypeID,
    TypeExpr,
)
from src.hir.source_model import (
    ArmID,
    GuardDomainSnapshot,
    SourceNode,
    SourceNodeKind,
    validate_source_node_schema,
)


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


BoundRecordID: TypeAlias = EntityID | ReferenceID | PlanID | TypeID | StorageID


@dataclass(frozen=True, slots=True)
class NoBoundAssociations:
    """Explicitly classifies syntax that has no semantic record association."""


BoundAssociations: TypeAlias = tuple[BoundRecordID, ...] | NoBoundAssociations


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


_SYNTAX_WRAPPERS: Mapping[SourceNodeKind, type[BoundSyntax]] = MappingProxyType({
    kind: cls for cls, kind in BOUND_SYNTAX_KINDS.items()
})


def wrap_bound_syntax(source: SourceNode) -> BoundSyntax:
    """Wrap a validated SourceNode in its sealed BoundSyntax container."""
    cls = _SYNTAX_WRAPPERS.get(source.kind)
    if cls is None:
        raise ValueError(f"unsupported SourceNodeKind for bound syntax: {source.kind!r}")
    return cls(source)


PlanRecord: TypeAlias = (
    AccessPlan | CallPlan | ExportPlan | IntrinsicCallPlan | IOPlan
    | LifecyclePlan | ProcedurePlan | StatementFunctionPlan
)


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
    file_paths: tuple[tuple[FileID, str], ...] = ()
    arm_directives: tuple[tuple[ArmID, str], ...] = ()
    end_directives: tuple[tuple[OriginID, str], ...] = ()
    conditional_groups: tuple[tuple[OriginID, tuple[tuple[ArmID, GuardID], ...]], ...] = ()
    guard_domain: GuardDomainSnapshot = field(
        default_factory=lambda: GuardDomainSnapshot(14, (), (), (), ())
    )
    constant_values: tuple[tuple[EntityID, GuardedValue[SemanticConstValue]], ...] = ()
    expr_guarded_types: tuple[tuple[NodeID, GuardedValue[TypeExpr]], ...] = ()
    expr_guarded_shapes: tuple[tuple[NodeID, GuardedValue[ShapeState]], ...] = ()
    expr_guarded_constants: tuple[tuple[NodeID, GuardedValue[SemanticConstValue]], ...] = ()
    external_file_ids: tuple[FileID, ...] = ()
    invalid_subdomains: tuple[InvalidSubdomainRecord, ...] = ()
    _node_map: dict[NodeID, BoundNode] = field(init=False, repr=False, compare=False)
    _entity_map: dict[EntityID, BoundEntity] = field(init=False, repr=False, compare=False)
    _reference_map: dict[ReferenceID, BoundReference] = field(init=False, repr=False, compare=False)
    _operation_map: dict[PlanID, PlanRecord] = field(init=False, repr=False, compare=False)
    _layout_map: dict[TypeID, TypeLayout] = field(init=False, repr=False, compare=False)
    _storage_map: dict[StorageID, StoragePlan] = field(init=False, repr=False, compare=False)
    _names_by_entity: dict[EntityID, tuple[NamePlan, ...]] = field(init=False, repr=False, compare=False)
    _export_map: dict[PlanID, ExportPlan] = field(init=False, repr=False, compare=False)
    _file_path_map: dict[FileID, str] = field(init=False, repr=False, compare=False)
    _arm_directive_map: dict[ArmID, str] = field(init=False, repr=False, compare=False)
    _end_directive_map: dict[OriginID, str] = field(init=False, repr=False, compare=False)
    _constant_value_map: dict[EntityID, GuardedValue[SemanticConstValue]] = field(
        init=False, repr=False, compare=False
    )
    _expr_guarded_type_map: dict[NodeID, GuardedValue[TypeExpr]] = field(init=False, repr=False, compare=False)
    _expr_guarded_shape_map: dict[NodeID, GuardedValue[ShapeState]] = field(init=False, repr=False, compare=False)
    _expr_guarded_constant_map: dict[NodeID, GuardedValue[SemanticConstValue]] = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        node_map: dict[NodeID, BoundNode] = {}
        for node in self.nodes:
            if node.node_id in node_map:
                raise ValueError("bound program contains duplicate node IDs")
            node_map[node.node_id] = node
        entity_map = {entity.entity_id: entity for entity in self.entities}
        ref_map = dict(self.references)
        op_map = dict(self.operations)
        layout_map = {layout.type_id: layout for layout in self.layouts}
        storage_map = {plan.storage_id: plan for plan in self.storage}
        names_grouped: dict[EntityID, list[NamePlan]] = {}
        for np in self.names:
            names_grouped.setdefault(np.entity, []).append(np)
        names_map = {eid: tuple(plans) for eid, plans in names_grouped.items()}
        export_map = dict(self.exports)
        file_path_map = dict(self.file_paths)
        arm_dir_map = dict(self.arm_directives)
        end_dir_map = dict(self.end_directives)

        object.__setattr__(self, "_node_map", node_map)
        object.__setattr__(self, "_entity_map", entity_map)
        object.__setattr__(self, "_reference_map", ref_map)
        object.__setattr__(self, "_operation_map", op_map)
        object.__setattr__(self, "_layout_map", layout_map)
        object.__setattr__(self, "_storage_map", storage_map)
        object.__setattr__(self, "_names_by_entity", names_map)
        object.__setattr__(self, "_export_map", export_map)
        object.__setattr__(self, "_file_path_map", file_path_map)
        object.__setattr__(self, "_arm_directive_map", arm_dir_map)
        object.__setattr__(self, "_end_directive_map", end_dir_map)
        object.__setattr__(self, "_constant_value_map", dict(self.constant_values))
        object.__setattr__(self, "_expr_guarded_type_map", dict(self.expr_guarded_types))
        object.__setattr__(self, "_expr_guarded_shape_map", dict(self.expr_guarded_shapes))
        object.__setattr__(self, "_expr_guarded_constant_map", dict(self.expr_guarded_constants))

    def node(self, node_id: NodeID) -> BoundNode:
        found = self._node_map.get(node_id)
        if found is None:
            raise MissingBoundRecord(node_id)
        return found

    def root_nodes(self) -> tuple[BoundNode, ...]:
        return tuple(self.node(node_id) for node_id in self.root_node_ids)

    def entity(self, entity_id: EntityID) -> BoundEntity:
        found = self._entity_map.get(entity_id)
        if found is None:
            raise MissingBoundRecord(entity_id)
        return found

    def reference(self, reference_id: ReferenceID) -> BoundReference:
        found = self._reference_map.get(reference_id)
        if found is None:
            raise MissingBoundRecord(reference_id)
        return found

    def operation(self, plan_id: PlanID) -> PlanRecord:
        found = self._operation_map.get(plan_id)
        if found is None:
            raise MissingBoundRecord(plan_id)
        return found

    def type_layout(self, type_id: TypeID) -> TypeLayout:
        found = self._layout_map.get(type_id)
        if found is None:
            raise MissingBoundRecord(type_id)
        return found

    def storage_plan(self, storage_id: StorageID) -> StoragePlan:
        found = self._storage_map.get(storage_id)
        if found is None:
            raise MissingBoundRecord(storage_id)
        return found

    def names_for(self, entity_id: EntityID) -> tuple[NamePlan, ...]:
        found = self._names_by_entity.get(entity_id)
        if not found:
            raise MissingBoundRecord(entity_id)
        return found

    def single_name_for(self, entity_id: EntityID) -> NamePlan:
        plans = self.names_for(entity_id)
        if len(plans) != 1:
            raise ValueError(
                f"expected single NamePlan for {entity_id}, found {len(plans)}"
            )
        return plans[0]

    def name_for(
        self,
        entity_id: EntityID,
        active_guard: GuardID,
        arena: GuardArena,
    ) -> NamePlan:
        from src.hir.guards import Proof

        plans = self.names_for(entity_id)
        if len(plans) == 1:
            return plans[0]
        matched = [
            plan for plan in plans
            if arena.satisfiable(arena.and_(plan.guard, active_guard)) is not Proof.NO
        ]
        if len(matched) == 1:
            return matched[0]
        names = {plan.emitted_name for plan in matched}
        if len(names) == 1 and matched:
            return matched[0]
        raise ValueError(
            f"ambiguous or missing NamePlan for {entity_id} under {active_guard}: {len(matched)} matches"
        )

    def export_plan(self, plan_id: PlanID) -> ExportPlan:
        found = self._export_map.get(plan_id)
        if found is None:
            raise MissingBoundRecord(plan_id)
        return found

    def source_path(self, file_id: FileID) -> str:
        found = self._file_path_map.get(file_id)
        if found is None:
            raise MissingBoundRecord(file_id)
        return found

    def arm_directive(self, arm_id: ArmID) -> str:
        found = self._arm_directive_map.get(arm_id)
        if found is None:
            raise MissingBoundRecord(arm_id)
        return found

    def end_directive(self, conditional_origin: OriginID) -> str:
        found = self._end_directive_map.get(conditional_origin)
        if found is None:
            raise MissingBoundRecord(conditional_origin)
        return found

    def constant_value(
        self, entity_id: EntityID
    ) -> GuardedValue[SemanticConstValue] | None:
        return self._constant_value_map.get(entity_id)

    def expr_guarded_type(self, node_id: NodeID) -> GuardedValue[TypeExpr] | None:
        return self._expr_guarded_type_map.get(node_id)

    def expr_guarded_shape(self, node_id: NodeID) -> GuardedValue[ShapeState] | None:
        return self._expr_guarded_shape_map.get(node_id)

    def expr_guarded_constant(
        self, node_id: NodeID
    ) -> GuardedValue[SemanticConstValue] | None:
        return self._expr_guarded_constant_map.get(node_id)

    def procedure_plan_for_node(self, unit_node_id: NodeID) -> ProcedurePlan | None:
        bnode = self.node(unit_node_id)
        if not isinstance(bnode.records, tuple):
            return None
        for rec_id in bnode.records:
            if isinstance(rec_id, PlanID) and rec_id.family is PlanFamily.PROCEDURE:
                rec = self.operation(rec_id)
                if isinstance(rec, ProcedurePlan):
                    return rec
        return None

    def call_plan_for_node(self, node_id: NodeID) -> CallPlan | None:
        records = self.node(node_id).records
        if not isinstance(records, tuple):
            return None
        for rec_id in records:
            if isinstance(rec_id, PlanID) and rec_id.family is PlanFamily.CALL:
                rec = self.operation(rec_id)
                if isinstance(rec, CallPlan):
                    return rec
        return None

    def intrinsic_plan_for_node(self, node_id: NodeID) -> IntrinsicCallPlan | None:
        records = self.node(node_id).records
        if not isinstance(records, tuple):
            return None
        for rec_id in records:
            if isinstance(rec_id, PlanID) and rec_id.family is PlanFamily.INTRINSIC_CALL:
                rec = self.operation(rec_id)
                if isinstance(rec, IntrinsicCallPlan):
                    return rec
        return None

    def stmt_func_plan_for_node(self, node_id: NodeID) -> StatementFunctionPlan | None:
        records = self.node(node_id).records
        if not isinstance(records, tuple):
            return None
        for rec_id in records:
            if isinstance(rec_id, PlanID) and rec_id.family is PlanFamily.PROCEDURE:
                rec = self.operation(rec_id)
                if isinstance(rec, StatementFunctionPlan):
                    return rec
        return None

    def stmt_func_plans_for_scope(self, scope_id: ScopeID) -> tuple[StatementFunctionPlan, ...]:
        return tuple(plan for _, plan in self.operations
                     if isinstance(plan, StatementFunctionPlan) and plan.owner == scope_id)

    def invalid_subdomains_for_node(self, node_id: NodeID) -> tuple[InvalidSubdomainRecord, ...]:
        return tuple(rec for rec in self.invalid_subdomains if rec.node_id == node_id)

    def invalid_subdomains_for_scope(self, scope_id: ScopeID) -> tuple[InvalidSubdomainRecord, ...]:
        return tuple(rec for rec in self.invalid_subdomains if rec.scope_id == scope_id)

    def invalid_guard_for_node(self, node_id: NodeID, arena: GuardArena) -> GuardID:
        guards = [
            rec.guard
            for rec in self.invalid_subdomains
            if rec.node_id == node_id and rec.status is ConfigDomainStatus.SOURCE_INVALID
        ]
        if not guards:
            return arena.false()
        return arena.or_(*guards)


def validate_and_seal(builder: Any) -> BoundProgram:
    """Deep-copy immutable semantic artifacts from *builder*, seal it, and return BoundProgram."""
    compilation_id = copy.deepcopy(builder.compilation_id)
    nodes = copy.deepcopy(builder.bound_nodes())
    root_node_ids = copy.deepcopy(builder.root_node_ids())
    entities = copy.deepcopy(builder.entities())
    references = copy.deepcopy(builder.references())
    operations = copy.deepcopy(builder.operations())
    layouts = copy.deepcopy(builder.layouts())
    storage = copy.deepcopy(builder.storage_plans())
    names = copy.deepcopy(builder.name_plans())
    exports = copy.deepcopy(builder.export_plans())
    file_paths = copy.deepcopy(builder.file_paths()) if hasattr(builder, "file_paths") else ()
    arm_directives = (
        copy.deepcopy(builder.arm_directives()) if hasattr(builder, "arm_directives") else ()
    )
    end_directives = (
        copy.deepcopy(builder.end_directives()) if hasattr(builder, "end_directives") else ()
    )
    conditional_groups = (
        copy.deepcopy(builder.conditional_groups())
        if hasattr(builder, "conditional_groups")
        else ()
    )
    constant_values = (
        copy.deepcopy(builder.param_values()) if hasattr(builder, "param_values") else ()
    )
    expr_guarded_types = (
        copy.deepcopy(builder.expr_guarded_types()) if hasattr(builder, "expr_guarded_types") else ()
    )
    expr_guarded_shapes = (
        copy.deepcopy(builder.expr_guarded_shapes()) if hasattr(builder, "expr_guarded_shapes") else ()
    )
    expr_guarded_constants = (
        copy.deepcopy(builder.expr_guarded_constants()) if hasattr(builder, "expr_guarded_constants") else ()
    )
    guard_domain = copy.deepcopy(builder.guard_domain)
    invalid_subdomains = (
        copy.deepcopy(builder.invalid_subdomains())
        if hasattr(builder, "invalid_subdomains")
        else ()
    )
    builder.seal()
    return BoundProgram(
        compilation_id=compilation_id,
        nodes=nodes,
        root_node_ids=root_node_ids,
        entities=entities,
        references=references,
        operations=operations,
        layouts=layouts,
        storage=storage,
        names=names,
        exports=exports,
        file_paths=file_paths,
        arm_directives=arm_directives,
        end_directives=end_directives,
        conditional_groups=conditional_groups,
        guard_domain=guard_domain,
        constant_values=constant_values,
        expr_guarded_types=expr_guarded_types,
        expr_guarded_shapes=expr_guarded_shapes,
        expr_guarded_constants=expr_guarded_constants,
        external_file_ids=(
            copy.deepcopy(builder.external_file_ids())
            if hasattr(builder, "external_file_ids")
            else ()
        ),
        invalid_subdomains=invalid_subdomains,
    )
