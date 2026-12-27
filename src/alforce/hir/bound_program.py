"""Sealed, ID-addressed semantic program model."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, fields, is_dataclass
from decimal import Decimal
from enum import Enum
import operator
from types import MappingProxyType
from typing import Any, TypeAlias, TypeVar

from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_plans import (
    AccessKind,
    AccessPlan,
    BoundDeclaration,
    CallPlan,
    DynamicByteExtent,
    ExportPlan,
    HiddenSlotKind,
    IntrinsicCallPlan,
    IOPlan,
    LifecyclePlan,
    LinkageKind,
    NameKind,
    NamePlan,
    NoAliasAnchor,
    NoDummyEntity,
    NoHiddenSource,
    NoOptionalSource,
    NoProcedureActual,
    NoResult,
    NoShape,
    NoTypeExpr,
    PassingKind,
    PresenceRule,
    ProcedureActualKind,
    ProcedurePlan,
    ResultKind,
    ShapeForm,
    ShapeState,
    StatementFunctionPlan,
    StaticByteExtent,
    StorageLifetime,
    StoragePlan,
    TypeLayout,
)
from alforce.hir.semantic_values import (
    AssumedCharacterLength,
    AssumedTypeExpr,
    DerivedTypeExpr,
    BoundReference,
    CompilationID,
    ConfigDomainStatus,
    CoverageClaim,
    CoverageEvidence,
    CoverageEvidenceKind,
    CoverageState,
    DefaultCharacterLength,
    DefaultKind,
    DeferredCharacterLength,
    EntityID,
    EntityKind,
    ExpansionID,
    ExplicitCharacterLength,
    ExplicitKind,
    FileID,
    GuardedCase,
    GuardedValue,
    GuardID,
    IntegerLiteral,
    IntentMode,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    InvalidSubdomainRecord,
    FileCompileOptions,
    NodeID,
    NoPlan,
    OperationID,
    OperationKind,
    OriginID,
    PlanFamily,
    PlanID,
    ReferenceID,
    Role,
    ScopeID,
    ParameterValue,
    SemanticConstValue,
    SourceSpan,
    StorageID,
    TypeID,
    TypeExpr,
    UnlimitedPolymorphicTypeExpr,
)
from alforce.hir.source_model import (
    ArmID,
    GuardDomainSnapshot,
    MacroEpochID,
    MacroExpansionArmID,
    NoActualKeyword,
    NoSourceDiagnostic,
    NoSourceValue,
    SourceChild,
    SourceField,
    SourceFieldName,
    SourceNameSyntax,
    SourceNode,
    SourceNodeKind,
    SourceScalarValue,
    SourceSyntaxClass,
    SourceToken,
    SourceTokenSlice,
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


BoundRecordID: TypeAlias = EntityID | ReferenceID | PlanID | TypeID | StorageID | ScopeID


@dataclass(frozen=True, slots=True)
class NoBoundAssociations:
    """Explicitly classifies syntax that has no semantic record association."""

    def __new__(cls) -> "NoBoundAssociations":
        return _NO_BOUND_ASSOCIATIONS if cls is NoBoundAssociations else object.__new__(cls)


_NO_BOUND_ASSOCIATIONS = object.__new__(NoBoundAssociations)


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


_MISSING_LAZY = object()
_T_LAZY = TypeVar("_T_LAZY")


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
    file_macro_directives: tuple[tuple[FileID, tuple[tuple[tuple[str, ...], str, str], ...]], ...] = ()
    macro_operand_origins: tuple[OriginID, ...] = ()
    macro_operand_names: tuple[str, ...] = ()
    guard_domain: GuardDomainSnapshot = field(
        default_factory=lambda: GuardDomainSnapshot(14, (), (), (), ())
    )
    constant_values: tuple[tuple[EntityID, GuardedValue[ParameterValue]], ...] = ()
    expr_guarded_types: tuple[tuple[NodeID, GuardedValue[TypeExpr]], ...] = ()
    expr_guarded_shapes: tuple[tuple[NodeID, GuardedValue[ShapeState]], ...] = ()
    expr_guarded_constants: tuple[tuple[NodeID, GuardedValue[SemanticConstValue]], ...] = ()
    external_file_ids: tuple[FileID, ...] = ()
    file_compile_options: tuple[tuple[FileID, FileCompileOptions], ...] = ()
    invalid_subdomains: tuple[InvalidSubdomainRecord, ...] = ()
    fortran_compiler: str = "gfortran"
    _node_map: dict[NodeID, BoundNode] = field(init=False, repr=False, compare=False)
    _entity_map: dict[EntityID, BoundEntity] = field(init=False, repr=False, compare=False)
    _reference_map: dict[ReferenceID, BoundReference] = field(init=False, repr=False, compare=False)
    _operation_map: dict[PlanID, PlanRecord] = field(init=False, repr=False, compare=False)
    _layout_map: dict[TypeID, TypeLayout] = field(init=False, repr=False, compare=False)
    _storage_map: dict[StorageID, StoragePlan] = field(init=False, repr=False, compare=False)
    _names_by_entity: dict[EntityID, tuple[NamePlan, ...]] = field(init=False, repr=False, compare=False)
    _export_map: dict[PlanID, ExportPlan] = field(init=False, repr=False, compare=False)
    _file_path_map: dict[FileID, str] = field(init=False, repr=False, compare=False)
    _file_compile_options_map: dict[FileID, FileCompileOptions] = field(init=False, repr=False, compare=False)
    _arm_directive_map: dict[ArmID, str] = field(init=False, repr=False, compare=False)
    _end_directive_map: dict[OriginID, str] = field(init=False, repr=False, compare=False)
    _file_macro_directive_map: dict[FileID, tuple[tuple[tuple[str, ...], str, str], ...]] = field(
        init=False, repr=False, compare=False
    )
    _macro_operand_origin_set: frozenset[OriginID] = field(init=False, repr=False, compare=False)
    _macro_operand_name_set: frozenset[str] = field(init=False, repr=False, compare=False)
    _constant_value_map: dict[EntityID, GuardedValue[ParameterValue]] = field(
        init=False, repr=False, compare=False
    )
    _expr_guarded_type_map: dict[NodeID, GuardedValue[TypeExpr]] = field(init=False, repr=False, compare=False)
    _expr_guarded_shape_map: dict[NodeID, GuardedValue[ShapeState]] = field(init=False, repr=False, compare=False)
    _expr_guarded_constant_map: dict[NodeID, GuardedValue[SemanticConstValue]] = field(
        init=False, repr=False, compare=False
    )
    _stmt_func_plans_by_scope: dict[ScopeID, tuple[StatementFunctionPlan, ...]] = field(
        init=False, repr=False, compare=False
    )
    _immutable_verified: bool = field(init=False, repr=False, compare=False)
    _lazy: dict[str, Any] = field(init=False, repr=False, compare=False)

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
        object.__setattr__(self, "_file_compile_options_map", dict(self.file_compile_options))
        object.__setattr__(self, "_arm_directive_map", arm_dir_map)
        object.__setattr__(self, "_end_directive_map", end_dir_map)
        object.__setattr__(self, "_file_macro_directive_map", dict(self.file_macro_directives))
        object.__setattr__(self, "_macro_operand_origin_set", frozenset(self.macro_operand_origins))
        object.__setattr__(self, "_macro_operand_name_set", frozenset(self.macro_operand_names))
        object.__setattr__(self, "_constant_value_map", dict(self.constant_values))
        object.__setattr__(self, "_expr_guarded_type_map", dict(self.expr_guarded_types))
        object.__setattr__(self, "_expr_guarded_shape_map", dict(self.expr_guarded_shapes))
        object.__setattr__(self, "_expr_guarded_constant_map", dict(self.expr_guarded_constants))
        stmt_func_grouped: dict[ScopeID, list[StatementFunctionPlan]] = {}
        for _, plan in self.operations:
            if isinstance(plan, StatementFunctionPlan):
                stmt_func_grouped.setdefault(plan.owner, []).append(plan)
        object.__setattr__(
            self,
            "_stmt_func_plans_by_scope",
            {sid: tuple(plans) for sid, plans in stmt_func_grouped.items()},
        )
        object.__setattr__(self, "_immutable_verified", False)
        object.__setattr__(self, "_lazy", {})

    def node(self, node_id: NodeID) -> BoundNode:
        found = self._node_map.get(node_id)
        if found is None:
            raise MissingBoundRecord(node_id)
        return found

    def root_nodes(self) -> tuple[BoundNode, ...]:
        return tuple(self.node(node_id) for node_id in self.root_node_ids)

    def has_entity(self, entity_id: EntityID) -> bool:
        return entity_id in self._entity_map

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

    def has_type_layout(self, type_id: TypeID) -> bool:
        return type_id in self._layout_map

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
        from alforce.hir.guards import Proof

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

    def compile_options(self, file_id: FileID) -> FileCompileOptions:
        return self._file_compile_options_map.get(file_id, FileCompileOptions())

    def compile_options_or_none(self, file_id: FileID) -> FileCompileOptions | None:
        return self._file_compile_options_map.get(file_id)

    def arm_directive(self, arm_id: ArmID) -> str:
        found = self._arm_directive_map.get(arm_id)
        if found is None:
            raise MissingBoundRecord(arm_id)
        return found

    def is_macro_operand(self, node_id: NodeID) -> bool:
        """Whether *node_id* spells a preprocessor macro the source layer left symbolic."""
        return node_id.origin in self._macro_operand_origin_set

    def macro_directives_for_file(self, file_id: FileID) -> tuple[tuple[tuple[str, ...], str, str], ...]:
        return self._file_macro_directive_map.get(file_id, ())

    def is_macro_operand_name(self, name: str) -> bool:
        """Whether *name* spells a preprocessor macro referenced by lowered code."""
        return name in self._macro_operand_name_set

    def end_directive(self, conditional_origin: OriginID) -> str:
        found = self._end_directive_map.get(conditional_origin)
        if found is None:
            raise MissingBoundRecord(conditional_origin)
        return found

    def constant_value(
        self, entity_id: EntityID
    ) -> GuardedValue[ParameterValue] | None:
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

    def procedure_plans(self) -> tuple[ProcedurePlan, ...]:
        """Return all ProcedurePlans in this BoundProgram (cached O(1) after first call)."""
        return self.cached_analysis(
            "_procedure_plans",
            lambda: tuple(
                op for _pid, op in self.operations if isinstance(op, ProcedurePlan)
            ),
        )

    def _procedure_plan_indexes(
        self,
    ) -> tuple[
        dict[EntityID, ProcedurePlan],
        dict[str, ProcedurePlan],
        dict[str, ProcedurePlan],
    ]:
        def _build() -> tuple[
            dict[EntityID, ProcedurePlan],
            dict[str, ProcedurePlan],
            dict[str, ProcedurePlan],
        ]:
            by_entity: dict[EntityID, ProcedurePlan] = {}
            bind_c_with_formals: dict[str, ProcedurePlan] = {}
            bind_c_by_abi_low: dict[str, ProcedurePlan] = {}
            for op in self.procedure_plans():
                by_entity.setdefault(op.procedure, op)
                for entry_gv in op.entry_entities:
                    for ec in entry_gv.cases:
                        by_entity.setdefault(ec.value, op)
                if op.linkage is LinkageKind.BIND_C:
                    if op.formal_slots:
                        bind_c_with_formals.setdefault(op.fixed_abi_name, op)
                    bind_c_by_abi_low.setdefault(op.fixed_abi_name.lower(), op)
            return (by_entity, bind_c_with_formals, bind_c_by_abi_low)

        return self.cached_analysis("_procedure_plan_indexes", _build)

    def procedure_plan_for_entity(self, entity_id: EntityID) -> ProcedurePlan | None:
        """Return the ProcedurePlan defining *entity_id* (or an ENTRY thereof) in O(1)."""
        return self._procedure_plan_indexes()[0].get(entity_id)

    def bind_c_procedure_plan_by_abi(
        self,
        abi_name: str,
        *,
        require_formal_slots: bool = False,
        case_insensitive: bool = False,
    ) -> ProcedurePlan | None:
        """Return a BIND(C) ProcedurePlan by fixed ABI name in O(1)."""
        _by_entity, with_formals, by_low = self._procedure_plan_indexes()
        if require_formal_slots:
            return with_formals.get(abi_name)
        if case_insensitive:
            return by_low.get(abi_name.lower())
        p = with_formals.get(abi_name)
        if p is not None:
            return p
        cand = by_low.get(abi_name.lower())
        return cand if (cand is not None and cand.fixed_abi_name == abi_name) else None

    def cached_analysis(self, key: str, factory: Callable[[], _T_LAZY]) -> _T_LAZY:
        """Return a derived analysis cached per sealed BoundProgram instance."""
        val = self._lazy.get(key, _MISSING_LAZY)
        if val is _MISSING_LAZY:
            val = factory()
            self._lazy[key] = val
        return val  # type: ignore[return-value]

    def guard_arena(self) -> GuardArena:
        """Shared GuardArena over this program's guard domain (built once)."""
        arena = self._lazy.get("arena")
        if arena is None:
            arena = GuardArena.from_snapshot(self.guard_domain)
            self._lazy["arena"] = arena
        return arena  # type: ignore[no-any-return]

    def derived_type_is_empty_layout(self, type_id: TypeID) -> bool:
        """True when *type_id*'s emitted C++ struct has no data member at all.

        A derived type whose component part is empty and whose EXTENDS parent
        is itself empty occupies ZERO bytes in a Fortran record (both gfortran
        and ifort give an empty abstract parent 0 bytes), so a struct that
        embeds it as a value subobject must keep it zero-width or every
        following component is shifted by the class's one pinning byte.

        This is the single traversal of the HIR layout graph that answers the
        question, over EVERY file of the conversion set: a type's parent may
        be declared in another source file with its own generated header, and
        the layout records are program-wide, so emptiness is recognized across
        that TU split (measured: gap_empty_abstract_parent_layout,
        gap_empty_abstract_parent_cross_file_layout).

        "Empty" is about the EMITTED struct being truly empty — no member in
        any satisfiable case and an absent or empty parent — not about a zero
        HIR byte count: a ``character(len=0)`` component has Fortran size 0
        but its C++ member is still 1 byte and stays unmarked.
        """
        if type_id.defining_entity.kind is not EntityKind.DERIVED_TYPE:
            # Synthetic intrinsic-module layouts (e.g. c_ptr) have no members
            # but are emitted as pointers, not as empty classes.
            return False
        cache: dict[TypeID, bool] = self._lazy.setdefault("empty_layout_types", {})
        in_progress: set[TypeID] = self._lazy.setdefault("empty_layout_in_progress", set())
        arena = self.guard_arena()

        def _member_is_zero_width(mc: GuardedCase[Any], active_guard: GuardID) -> bool:
            comp = mc.value
            m_decls = self.entity(comp.entity).declarations
            role = (
                _guarded_value_for(arena, m_decls[0].role, active_guard)
                if m_decls
                else None
            )
            if role is None or role.allocatable or role.pointer:
                return False
            shape = _guarded_value_for(arena, comp.shape, active_guard)
            if not isinstance(shape, NoShape):
                # An array of an empty type still occupies array extent in C++.
                return False
            for tc in comp.type.cases:
                if arena.satisfiable(arena.and_(tc.guard, active_guard)) is Proof.NO:
                    continue
                if not isinstance(tc.value, DerivedTypeExpr):
                    return False
                if not _is_empty(tc.value.type_id):
                    return False
            return True

        def _guarded_value_for(
            arena_: GuardArena, gv: GuardedValue[Any], active_guard: GuardID,
        ) -> Any:
            matched = [
                c.value for c in gv.cases
                if arena_.satisfiable(arena_.and_(c.guard, active_guard)) is not Proof.NO
            ]
            if not matched:
                return None
            first = matched[0]
            if all(v == first for v in matched):
                return first
            return None

        def _is_empty(tid: TypeID) -> bool:
            cached = cache.get(tid)
            if cached is not None:
                return cached
            if tid in in_progress or not self.has_type_layout(tid):
                # A cycle is not a valid Fortran derivation; refuse emptiness
                # rather than loop, so the attribute is never minted on guess.
                return False
            if tid.defining_entity.kind is not EntityKind.DERIVED_TYPE:
                return False
            in_progress.add(tid)
            try:
                ly = self.type_layout(tid)
                # Same effective domain lowering narrows the struct's members
                # by (`eff_ly_guard`), so a member that only lives in an
                # excluded arm is not counted as data.
                eff_guard = ly.size.domain
                empty = True
                for m_gv in ly.members:
                    for mc in m_gv.cases:
                        active_guard = arena.and_(mc.guard, eff_guard)
                        if arena.satisfiable(active_guard) is Proof.NO:
                            continue
                        if not _member_is_zero_width(mc, active_guard):
                            empty = False
                            break
                    if not empty:
                        break
                if empty and ly.parent_types:
                    parent_cases = [
                        pc for pc in ly.parent_types[0].cases
                        if arena.satisfiable(arena.and_(pc.guard, eff_guard)) is not Proof.NO
                    ]
                    # Every active parent arm must itself be empty; an absent
                    # arm leaves the struct's parent undecided, so refuse.
                    if not parent_cases or not all(
                        _is_empty(pc.value) for pc in parent_cases
                    ):
                        empty = False
                cache[tid] = empty
                return empty
            finally:
                in_progress.discard(tid)

        return _is_empty(type_id)

    def storage_plan_or_none(self, storage_id: StorageID) -> StoragePlan | None:
        return self._storage_map.get(storage_id)

    def storage_for_scope(self, scope_id: object) -> tuple[StoragePlan, ...]:
        idx = self._lazy.get("storage_by_scope")
        if idx is None:
            grouped: dict[object, list[StoragePlan]] = {}
            for sp in self.storage:
                grouped.setdefault(sp.owner, []).append(sp)
            idx = {k: tuple(v) for k, v in grouped.items()}
            self._lazy["storage_by_scope"] = idx
        return idx.get(scope_id, ())  # type: ignore[no-any-return]

    def storage_kind_entity_sets(
        self,
    ) -> tuple[frozenset[EntityID], frozenset[EntityID], frozenset[EntityID]]:
        """(CRAY_POINTEE, COMMON, EQUIVALENCE) member entities across all storage plans."""
        cached = self._lazy.get("storage_kind_eids")
        if cached is None:
            from alforce.hir.semantic_values import StorageKind

            cray: set[EntityID] = set()
            common: set[EntityID] = set()
            equiv: set[EntityID] = set()
            for sp in self.storage:
                kind = sp.storage_id.kind
                if kind is StorageKind.CRAY_POINTEE:
                    target = cray
                elif kind is StorageKind.COMMON:
                    target = common
                elif kind is StorageKind.EQUIVALENCE:
                    target = equiv
                else:
                    continue
                for m in sp.members:
                    target.add(m.entity)
            cached = (frozenset(cray), frozenset(common), frozenset(equiv))
            self._lazy["storage_kind_eids"] = cached
        return cached  # type: ignore[no-any-return]

    def exports_for_owner_node(self, owner_node: NodeID) -> tuple[ExportPlan, ...]:
        idx = self._lazy.get("exports_by_owner_node")
        if idx is None:
            grouped: dict[NodeID, list[ExportPlan]] = {}
            for _pid, exp in self.exports:
                grouped.setdefault(exp.owner.owner_node, []).append(exp)
            idx = {k: tuple(v) for k, v in grouped.items()}
            self._lazy["exports_by_owner_node"] = idx
        return idx.get(owner_node, ())  # type: ignore[no-any-return]

    def entities_in_scope(self, scope_id: object) -> tuple[BoundEntity, ...]:
        idx = self._lazy.get("entities_by_scope")
        if idx is None:
            grouped: dict[object, list[BoundEntity]] = {}
            for ent in self.entities:
                grouped.setdefault(ent.entity_id.scope, []).append(ent)
            idx = {k: tuple(v) for k, v in grouped.items()}
            self._lazy["entities_by_scope"] = idx
        return idx.get(scope_id, ())  # type: ignore[no-any-return]

    def internal_proc_actual_entities(self) -> frozenset[EntityID]:
        """Entities passed as INTERNAL_PROCEDURE actuals in any call plan."""
        cached = self._lazy.get("internal_proc_actuals")
        if cached is None:
            from alforce.hir.semantic_plans import ProcedureActualInfo

            found: set[EntityID] = set()
            for _pid, op in self.operations:
                if not isinstance(op, CallPlan):
                    continue
                for grp in op.argument_slots:
                    for acase in grp.cases:
                        pa = acase.value.procedure_actual
                        if isinstance(pa, ProcedureActualInfo) and pa.kind is ProcedureActualKind.INTERNAL_PROCEDURE:
                            found.add(pa.entity)
            cached = frozenset(found)
            self._lazy["internal_proc_actuals"] = cached
        return cached  # type: ignore[no-any-return]

    def call_plans_for_target(self, target: EntityID) -> tuple[CallPlan, ...]:
        """Call plans having a variant whose target is *target* (known external or bound procedure)."""
        idx = self._lazy.get("call_plans_by_target")
        if idx is None:
            from alforce.hir.semantic_plans import BoundProcedureTarget, ExternalContract

            grouped: dict[EntityID, list[CallPlan]] = {}
            for _pid, op in self.operations:
                if not isinstance(op, CallPlan):
                    continue
                seen: set[EntityID] = set()
                for vc in op.variant.cases:
                    tgt = vc.value.target
                    key: EntityID | None = None
                    if isinstance(tgt, ExternalContract) and isinstance(tgt.known_procedure, EntityID):
                        key = tgt.known_procedure
                    elif isinstance(tgt, BoundProcedureTarget):
                        key = tgt.entity
                    if key is not None and key not in seen:
                        seen.add(key)
                        grouped.setdefault(key, []).append(op)
            idx = {k: tuple(v) for k, v in grouped.items()}
            self._lazy["call_plans_by_target"] = idx
        return idx.get(target, ())  # type: ignore[no-any-return]

    def stmt_func_plans_for_scope(self, scope_id: ScopeID) -> tuple[StatementFunctionPlan, ...]:
        return self._stmt_func_plans_by_scope.get(scope_id, ())

    def invalid_subdomains_for_node(self, node_id: NodeID) -> tuple[InvalidSubdomainRecord, ...]:
        return tuple(rec for rec in self.invalid_subdomains if rec.node_id == node_id)

    def invalid_subdomains_for_scope(self, scope_id: ScopeID) -> tuple[InvalidSubdomainRecord, ...]:
        return tuple(rec for rec in self.invalid_subdomains if rec.scope_id == scope_id)

    def invalid_guard_for_node(self, node_id: NodeID, arena: GuardArena) -> GuardID:
        if not self.invalid_subdomains:
            return arena.false()

        def _build_node_index() -> dict[NodeID, tuple[GuardID, ...]]:
            by_node: dict[NodeID, list[GuardID]] = {}
            for rec in self.invalid_subdomains:
                if rec.node_id is not None and rec.status in (
                    ConfigDomainStatus.SOURCE_INVALID,
                    ConfigDomainStatus.INPUT_MISSING,
                ):
                    by_node.setdefault(rec.node_id, []).append(rec.guard)
            return {nid: tuple(gs) for nid, gs in by_node.items()}

        guards = self.cached_analysis("_invalid_guards_by_node", _build_node_index).get(node_id)
        if not guards:
            return arena.false()
        if len(guards) == 1:
            return guards[0]
        return arena.or_(*guards)


_BOUND_SYNTAX_TYPES: frozenset[type[BoundSyntax]] = frozenset(BOUND_SYNTAX_KINDS)
_IMMUTABLE_ATOMS: set[type] = {
    type(None), str, int, float, Decimal, bool, bytes, complex,
    NoBoundAssociations, NoShape, DefaultKind, NoActualKeyword,
    NoSourceDiagnostic, NoSourceValue,
    NoAliasAnchor, NoHiddenSource, NoResult,
    NoDummyEntity, NoOptionalSource, NoTypeExpr, NoProcedureActual, NoPlan,
    DefaultCharacterLength, AssumedCharacterLength, DeferredCharacterLength,
    AssumedTypeExpr, UnlimitedPolymorphicTypeExpr,
    StaticByteExtent, DynamicByteExtent, Role,
    SourceSpan, FileID, ExpansionID, MacroEpochID, OriginID, NodeID,
    EntityID, ScopeID, CompilationID, PlanID, OperationID, ReferenceID,
    GuardID, StorageID, TypeID,
    SourceToken, SourceTokenSlice, SourceNameSyntax, SourceChild,
    ConfigDomainStatus, PlanFamily, SourceFieldName, SourceNodeKind, SourceSyntaxClass,
    EntityKind, IntentMode, CoverageClaim, CoverageEvidenceKind, CoverageState,
    IntrinsicCategory, OperationKind, AccessKind, HiddenSlotKind, LinkageKind,
    NameKind, PassingKind, PresenceRule, ProcedureActualKind, ResultKind,
    ShapeForm, StorageLifetime,
}
_FROZEN_DC_GETTERS: dict[type, tuple[Any, ...] | None] = {}


def _verify_sealed_immutable(
    value: Any,
    verified_ids: set[int],
    *,
    trust_source_nodes: bool = False,
) -> Any:
    """Verify *value* is recursively immutable without aliasing mutable state."""
    atoms = _IMMUTABLE_ATOMS
    bound_syntax_types = _BOUND_SYNTAX_TYPES
    dc_getters = _FROZEN_DC_GETTERS
    verified_add = verified_ids.add
    stack: list[Any] = [value]
    stack_append = stack.append
    stack_pop = stack.pop
    while stack:
        cur = stack_pop()
        vtype = type(cur)
        if vtype in atoms:
            continue
        if vtype is tuple:
            if not cur:
                continue
            if len(cur) <= 16:
                for item in cur:
                    itype = type(item)
                    if itype in atoms or ((itype is tuple or itype is frozenset) and not item):
                        continue
                    stack_append(item)
                continue
            obj_id = id(cur)
            if obj_id in verified_ids:
                continue
            verified_add(obj_id)
            for item in cur:
                itype = type(item)
                if itype in atoms or ((itype is tuple or itype is frozenset) and not item):
                    continue
                stack_append(item)
            continue
        obj_id = id(cur)
        if obj_id in verified_ids:
            continue
        if vtype is GuardedValue:
            verified_add(obj_id)
            if type(cur.domain) not in atoms:
                stack_append(cur.domain)
            cases = cur.cases
            if type(cases) is tuple and len(cases) == 1:
                c0 = cases[0]
                if type(c0) is GuardedCase:
                    if type(c0.guard) not in atoms:
                        stack_append(c0.guard)
                    cval = c0.value
                    if type(cval) is IntrinsicTypeExpr:
                        if (
                            type(cval.category) not in atoms
                            or type(cval.kind) not in atoms
                            or type(cval.character_length) not in atoms
                        ):
                            stack_append(cval)
                    elif type(cval) not in atoms:
                        stack_append(cval)
                else:
                    stack_append(c0)
            elif cases:
                stack_append(cases)
            if type(cur.missing) not in atoms:
                stack_append(cur.missing)
            if type(cur.conflict) not in atoms:
                stack_append(cur.conflict)
            if type(cur.unknown) not in atoms:
                stack_append(cur.unknown)
            evs = cur.evidence
            if evs:
                evs_id = id(evs)
                if evs_id not in verified_ids:
                    if type(evs) is tuple and len(evs) == 1:
                        ev0 = evs[0]
                        if type(ev0) is CoverageEvidence:
                            if (type(ev0.domain) not in atoms or type(ev0.covered_domain) not in atoms
                                    or type(ev0.result) not in atoms or type(ev0.claim) not in atoms
                                    or type(ev0.kind) not in atoms):
                                stack_append(ev0)
                            else:
                                iids = ev0.input_ids
                                n_iids = len(iids)
                                if n_iids == 0:
                                    verified_add(evs_id)
                                elif n_iids == 1 and type(iids[0]) in atoms:
                                    verified_add(evs_id)
                                elif n_iids == 2 and type(iids[0]) in atoms and type(iids[1]) in atoms:
                                    verified_add(evs_id)
                                elif type(iids) is tuple and not any(type(x) not in atoms for x in iids):
                                    verified_add(evs_id)
                                else:
                                    stack_append(iids)
                        else:
                            stack_append(ev0)
                    else:
                        stack_append(evs)
            continue
        if vtype is GuardedCase:
            verified_add(obj_id)
            if type(cur.guard) not in atoms:
                stack_append(cur.guard)
            val = cur.value
            if type(val) not in atoms:
                stack_append(val)
            continue
        if vtype is CoverageEvidence:
            verified_add(obj_id)
            if type(cur.domain) not in atoms:
                stack_append(cur.domain)
            if type(cur.covered_domain) not in atoms:
                stack_append(cur.covered_domain)
            if type(cur.result) not in atoms:
                stack_append(cur.result)
            if type(cur.claim) not in atoms:
                stack_append(cur.claim)
            if type(cur.kind) not in atoms:
                stack_append(cur.kind)
            if cur.input_ids:
                stack_append(cur.input_ids)
            continue
        if vtype is SourceScalarValue:
            verified_add(obj_id)
            val = cur.value
            if type(val) not in atoms:
                stack_append(val)
            continue
        if vtype is SourceField:
            verified_add(obj_id)
            fk = cur.field_key
            if not (type(fk) is tuple and ((len(fk) == 1 and type(fk[0]) is str) or all(type(x) in atoms for x in fk))):
                stack_append(fk)
            if type(cur.name) not in atoms:
                stack_append(cur.name)
            if cur.items:
                stack_append(cur.items)
            continue
        if vtype is BoundNode:
            verified_add(obj_id)
            if type(cur.node_id) not in atoms:
                stack_append(cur.node_id)
            syn = cur.syntax
            if type(syn) in bound_syntax_types:
                syn_id = id(syn)
                if syn_id not in verified_ids:
                    verified_add(syn_id)
                    if not (trust_source_nodes and type(syn.source) is SourceNode):
                        stack_append(syn.source)
            else:
                stack_append(syn)
            if type(cur.source_guard) not in atoms:
                stack_append(cur.source_guard)
            if cur.records is not _NO_BOUND_ASSOCIATIONS:
                stack_append(cur.records)
            continue
        if vtype in bound_syntax_types:
            verified_add(obj_id)
            stack_append(cur.source)
            continue
        if vtype is SourceNode:
            verified_add(obj_id)
            if type(cur.node_id) not in atoms:
                stack_append(cur.node_id)
            if type(cur.origin) not in atoms:
                stack_append(cur.origin)
            if type(cur.source_guard) not in atoms:
                stack_append(cur.source_guard)
            if type(cur.kind) not in atoms:
                stack_append(cur.kind)
            if type(cur.syntax_class) not in atoms:
                stack_append(cur.syntax_class)
            flds = cur.fields
            if type(flds) is tuple:
                for fld in flds:
                    if type(fld) is SourceField:
                        fk = fld.field_key
                        if not (type(fk) is tuple and ((len(fk) == 1 and type(fk[0]) is str) or all(type(x) in atoms for x in fk))):
                            stack_append(fk)
                        if type(fld.name) not in atoms:
                            stack_append(fld.name)
                        fitems = fld.items
                        if type(fitems) is tuple:
                            for fit in fitems:
                                ft = type(fit)
                                if ft in atoms:
                                    continue
                                if isinstance(fit, SourceScalarValue):
                                    if type(fit.value) not in atoms:
                                        stack_append(fit.value)
                                    continue
                                stack_append(fit)
                        else:
                            stack_append(fitems)
                    else:
                        stack_append(fld)
            elif flds:
                stack_append(flds)
            continue
        if vtype is AccessPlan:
            verified_add(obj_id)
            if type(cur.plan_id) not in atoms:
                stack_append(cur.plan_id)
            if type(cur.entity) not in atoms:
                stack_append(cur.entity)
            if type(cur.guard) not in atoms:
                stack_append(cur.guard)
            if type(cur.kind) not in atoms:
                stack_append(cur.kind)
            if cur.component_path:
                stack_append(cur.component_path)
            if type(cur.rank) not in atoms:
                stack_append(cur.rank)
            if cur.dimensions:
                stack_append(cur.dimensions)
            if type(cur.descriptor) not in atoms:
                stack_append(cur.descriptor)
            if type(cur.writable) not in atoms:
                stack_append(cur.writable)
            if cur.aliases:
                stack_append(cur.aliases)
            continue
        if vtype is BoundReference:
            verified_add(obj_id)
            if type(cur.reference_id) not in atoms:
                stack_append(cur.reference_id)
            if type(cur.source_domain) not in atoms:
                stack_append(cur.source_domain)
            if cur.targets:
                stack_append(cur.targets)
            if cur.association_path:
                stack_append(cur.association_path)
            if type(cur.access_plan_id) not in atoms:
                stack_append(cur.access_plan_id)
            if type(cur.value_type) not in atoms:
                stack_append(cur.value_type)
            if type(cur.object_type) not in atoms:
                stack_append(cur.object_type)
            continue
        if vtype is BoundDesignatorSyntax:
            verified_add(obj_id)
            stack_append(cur.source)
            continue
        if vtype is IntrinsicTypeExpr:
            if (
                type(cur.category) in atoms
                and type(cur.kind) in atoms
                and type(cur.character_length) in atoms
            ):
                continue
            verified_add(obj_id)
            if type(cur.category) not in atoms:
                stack_append(cur.category)
            if type(cur.kind) not in atoms:
                stack_append(cur.kind)
            if type(cur.character_length) not in atoms:
                stack_append(cur.character_length)
            continue
        if vtype is IntegerLiteral:
            if type(cur.value) in atoms and type(cur.kind) in atoms:
                continue
            verified_add(obj_id)
            if type(cur.value) not in atoms:
                stack_append(cur.value)
            if type(cur.kind) not in atoms:
                stack_append(cur.kind)
            continue
        if vtype is ExplicitKind or vtype is ExplicitCharacterLength:
            if type(cur.expression) in atoms:
                continue
            verified_add(obj_id)
            stack_append(cur.expression)
            continue
        if vtype is frozenset:
            if not cur:
                continue
            verified_add(obj_id)
            for item in cur:
                itype = type(item)
                if itype in atoms or ((itype is tuple or itype is frozenset) and not item):
                    continue
                stack_append(item)
            continue
        getters = dc_getters.get(vtype)
        if getters is None and vtype not in dc_getters:
            if isinstance(cur, Enum):
                atoms.add(vtype)
                continue
            params = getattr(vtype, "__dataclass_params__", None)
            if is_dataclass(vtype) and params is not None and params.frozen:
                fnames = tuple(f.name for f in fields(vtype))
                if not fnames:
                    atoms.add(vtype)
                    continue
                if hasattr(vtype, "__slots__") and all(hasattr(vtype, n) for n in fnames):
                    getters = tuple(getattr(vtype, n).__get__ for n in fnames)
                else:
                    getters = tuple(operator.attrgetter(n) for n in fnames)
            dc_getters[vtype] = getters
        if getters is not None:
            verified_add(obj_id)
            for getter in getters:
                fval = getter(cur)
                ftype = type(fval)
                if ftype in atoms:
                    continue
                if ftype is tuple:
                    if not fval:
                        continue
                    if len(fval) <= 16:
                        for item in fval:
                            itype = type(item)
                            if itype in atoms or ((itype is tuple or itype is frozenset) and not item):
                                continue
                            stack_append(item)
                        continue
                elif ftype is frozenset and not fval:
                    continue
                stack_append(fval)
            continue
        raise TypeError(
            f"BoundProgram field contains mutable or non-frozen value: {vtype.__name__}"
        )
    return value


_FILE_BEARING_ID_TYPES = (
    FileID,
    OriginID,
    NodeID,
    ScopeID,
    EntityID,
    TypeID,
    ReferenceID,
    StorageID,
    OperationID,
    PlanID,
    ArmID,
    MacroEpochID,
)


def _bound_id_file(value: Any) -> FileID | None:
    """Return the source FileID that owns *value* when it is a file-scoped ID."""
    if isinstance(value, FileID):
        return value
    if isinstance(value, OriginID):
        return value.file_id
    if isinstance(value, NodeID):
        return value.origin.file_id
    if isinstance(value, ScopeID):
        return value.file_id
    if isinstance(value, EntityID):
        return value.scope.file_id
    if isinstance(value, TypeID):
        return value.defining_entity.scope.file_id
    if isinstance(value, ReferenceID):
        return value.owner.file_id
    if isinstance(value, StorageID):
        return value.owner.file_id
    if isinstance(value, OperationID):
        return value.node_id.origin.file_id
    if isinstance(value, PlanID):
        return _bound_id_file(value.owner)
    if isinstance(value, ArmID):
        return value.conditional_origin.file_id
    if isinstance(value, MacroExpansionArmID):
        return value.invocation_origin.file_id
    if isinstance(value, MacroEpochID):
        return value.event_origin.file_id
    return None


_FILE_REF_ATOM_TYPES: frozenset[type] = frozenset({
    type(None), str, int, float, bool, bytes, complex, Decimal, GuardID,
})
_FILE_REF_DC_GETTERS: dict[type, tuple[Any, ...] | None] = {}


def _collect_record_file_refs(value: Any, out: set[FileID]) -> None:
    """Collect every FileID owned by a file-scoped ID reachable from *value*."""
    seen: set[int] = set()
    seen_add = seen.add
    out_add = out.add
    atoms = _FILE_REF_ATOM_TYPES
    id_types = _FILE_BEARING_ID_TYPES
    dc_getters = _FILE_REF_DC_GETTERS
    stack: list[Any] = [value]
    stack_pop = stack.pop
    stack_append = stack.append
    while stack:
        cur = stack_pop()
        vtype = type(cur)
        if vtype in atoms:
            continue
        if isinstance(cur, id_types):
            fid = _bound_id_file(cur)
            if fid is not None:
                out_add(fid)
            continue
        if vtype is tuple or vtype is list:
            if not cur:
                continue
            oid = id(cur)
            if oid in seen:
                continue
            seen_add(oid)
            for item in cur:
                if type(item) not in atoms:
                    stack_append(item)
            continue
        if isinstance(cur, Enum):
            continue
        if vtype is set or vtype is frozenset:
            if not cur:
                continue
            oid = id(cur)
            if oid in seen:
                continue
            seen_add(oid)
            for item in cur:
                if type(item) not in atoms:
                    stack_append(item)
            continue
        if vtype is dict or isinstance(cur, Mapping):
            if not cur:
                continue
            oid = id(cur)
            if oid in seen:
                continue
            seen_add(oid)
            for k, v in cur.items():
                if type(k) not in atoms:
                    stack_append(k)
                if type(v) not in atoms:
                    stack_append(v)
            continue
        getters = dc_getters.get(vtype)
        if getters is None and vtype not in dc_getters:
            if is_dataclass(vtype):
                getters = tuple(operator.attrgetter(f.name) for f in fields(vtype))
            else:
                getters = ()
            dc_getters[vtype] = getters
        if getters:
            oid = id(cur)
            if oid in seen:
                continue
            seen_add(oid)
            for getter in getters:
                fv = getter(cur)
                if type(fv) not in atoms:
                    stack_append(fv)


def _excluded_file_closure(
    excluded: set[FileID],
    *,
    nodes: Any,
    entities: Any,
    references: Any,
    operations: Any,
    layouts: Any,
    storage: Any,
    names: Any,
    exports: Any,
    constant_values: Any,
    expr_guarded_types: Any,
    expr_guarded_shapes: Any,
    expr_guarded_constants: Any,
    invalid_subdomains: Any,
) -> set[FileID]:
    """Expand *excluded* over files whose records reference an excluded file.

    A refused file's records are not bound into the sealed program; any file
    that depends on one of those records (USE association, derived type, call
    target, shared header, ...) cannot be converted either and joins the
    excluded set.
    """
    if not excluded:
        return excluded
    deps: dict[FileID, set[FileID]] = {}

    def record_deps(owner: FileID, payload: Any) -> None:
        refs: set[FileID] = set()
        _collect_record_file_refs(payload, refs)
        refs.discard(owner)
        if refs:
            deps.setdefault(owner, set()).update(refs)

    for node in nodes:
        record_deps(node.node_id.origin.file_id, node.records)
    for ent in entities:
        record_deps(ent.entity_id.scope.file_id, ent.declarations)
    for rid, bref in references:
        record_deps(rid.owner.file_id, bref)
    for pid, plan in operations:
        owner_file = _bound_id_file(pid)
        if owner_file is not None:
            record_deps(owner_file, plan)
    for layout in layouts:
        record_deps(layout.type_id.defining_entity.scope.file_id, layout)
    for splan in storage:
        record_deps(splan.storage_id.owner.file_id, splan)
    for np in names:
        record_deps(np.entity.scope.file_id, np)
    for pid, exp in exports:
        record_deps(exp.owner.file_id, (pid, exp))
    for eid, gv in constant_values:
        record_deps(eid.scope.file_id, gv)
    for nid, gv in expr_guarded_types:
        record_deps(nid.origin.file_id, gv)
    for nid, gv in expr_guarded_shapes:
        record_deps(nid.origin.file_id, gv)
    for nid, gv in expr_guarded_constants:
        record_deps(nid.origin.file_id, gv)
    for rec in invalid_subdomains:
        record_deps(rec.scope_id.file_id, rec)

    blocked = set(excluded)
    changed = True
    while changed:
        changed = False
        for owner, refs in deps.items():
            if owner not in blocked and not refs.isdisjoint(blocked):
                blocked.add(owner)
                changed = True
    return blocked


def _filter_excluded_files(
    blocked: set[FileID],
    *,
    nodes: Any,
    root_node_ids: Any,
    entities: Any,
    references: Any,
    operations: Any,
    layouts: Any,
    storage: Any,
    names: Any,
    exports: Any,
    file_paths: Any,
    arm_directives: Any,
    end_directives: Any,
    conditional_groups: Any,
    file_macro_directives: Any,
    macro_operand_origins: Any,
    constant_values: Any,
    expr_guarded_types: Any,
    expr_guarded_shapes: Any,
    expr_guarded_constants: Any,
    invalid_subdomains: Any,
    external_file_ids: Any,
    file_compile_options: Any,
) -> tuple[Any, ...]:
    """Drop every record owned by a refused file from the sealed collections."""
    return (
        tuple(n for n in nodes if n.node_id.origin.file_id not in blocked),
        tuple(rid for rid in root_node_ids if rid.origin.file_id not in blocked),
        tuple(e for e in entities if e.entity_id.scope.file_id not in blocked),
        tuple(item for item in references if item[0].owner.file_id not in blocked),
        tuple(
            item for item in operations
            if _bound_id_file(item[0]) not in blocked
        ),
        tuple(layout for layout in layouts if layout.type_id.defining_entity.scope.file_id not in blocked),
        tuple(splan for splan in storage if splan.storage_id.owner.file_id not in blocked),
        tuple(np for np in names if np.entity.scope.file_id not in blocked),
        tuple(item for item in exports if item[1].owner.file_id not in blocked),
        tuple(item for item in file_paths if item[0] not in blocked),
        tuple(item for item in arm_directives if _bound_id_file(item[0]) not in blocked),
        tuple(item for item in end_directives if item[0].file_id not in blocked),
        tuple(item for item in conditional_groups if item[0].file_id not in blocked),
        tuple(item for item in file_macro_directives if item[0] not in blocked),
        tuple(origin for origin in macro_operand_origins if origin.file_id not in blocked),
        tuple(item for item in constant_values if item[0].scope.file_id not in blocked),
        tuple(item for item in expr_guarded_types if item[0].origin.file_id not in blocked),
        tuple(item for item in expr_guarded_shapes if item[0].origin.file_id not in blocked),
        tuple(item for item in expr_guarded_constants if item[0].origin.file_id not in blocked),
        tuple(rec for rec in invalid_subdomains if rec.scope_id.file_id not in blocked),
        tuple(fid for fid in external_file_ids if fid not in blocked),
        tuple(item for item in file_compile_options if item[0] not in blocked),
    )


def validate_and_seal(
    builder: Any,
    *,
    fortran_compiler: str = "gfortran",
    excluded_files: frozenset[FileID] | set[FileID] | None = None,
) -> BoundProgram:
    """Verify recursive immutability of semantic artifacts, seal *builder*, and return BoundProgram.

    ``excluded_files`` names refused source files whose records must not enter
    the sealed program; the exclusion is closed over cross-file record
    references so no surviving record points at a dropped record.
    """
    verified_ids: set[int] = set()
    compilation_id = _verify_sealed_immutable(builder.compilation_id, verified_ids)
    nodes = _verify_sealed_immutable(builder.bound_nodes(), verified_ids, trust_source_nodes=True)
    root_node_ids = _verify_sealed_immutable(builder.root_node_ids(), verified_ids)
    entities = _verify_sealed_immutable(builder.entities(), verified_ids)
    references = _verify_sealed_immutable(builder.references(), verified_ids)
    operations = _verify_sealed_immutable(builder.operations(), verified_ids)
    layouts = _verify_sealed_immutable(builder.layouts(), verified_ids)
    storage = _verify_sealed_immutable(builder.storage_plans(), verified_ids)
    names = _verify_sealed_immutable(builder.name_plans(), verified_ids)
    exports = _verify_sealed_immutable(builder.export_plans(), verified_ids)
    file_paths = (
        _verify_sealed_immutable(builder.file_paths(), verified_ids)
        if hasattr(builder, "file_paths")
        else ()
    )
    arm_directives = (
        _verify_sealed_immutable(builder.arm_directives(), verified_ids)
        if hasattr(builder, "arm_directives")
        else ()
    )
    end_directives = (
        _verify_sealed_immutable(builder.end_directives(), verified_ids)
        if hasattr(builder, "end_directives")
        else ()
    )
    conditional_groups = (
        _verify_sealed_immutable(builder.conditional_groups(), verified_ids)
        if hasattr(builder, "conditional_groups")
        else ()
    )
    file_macro_directives = (
        _verify_sealed_immutable(builder.file_macro_directives(), verified_ids)
        if hasattr(builder, "file_macro_directives")
        else ()
    )
    macro_operand_origins = (
        _verify_sealed_immutable(builder.macro_operand_origins(), verified_ids)
        if hasattr(builder, "macro_operand_origins")
        else ()
    )
    macro_operand_names = (
        _verify_sealed_immutable(builder.macro_operand_names(), verified_ids)
        if hasattr(builder, "macro_operand_names")
        else ()
    )
    constant_values = (
        _verify_sealed_immutable(builder.param_values(), verified_ids)
        if hasattr(builder, "param_values")
        else ()
    )
    expr_guarded_types = (
        _verify_sealed_immutable(builder.expr_guarded_types(), verified_ids)
        if hasattr(builder, "expr_guarded_types")
        else ()
    )
    expr_guarded_shapes = (
        _verify_sealed_immutable(builder.expr_guarded_shapes(), verified_ids)
        if hasattr(builder, "expr_guarded_shapes")
        else ()
    )
    expr_guarded_constants = (
        _verify_sealed_immutable(builder.expr_guarded_constants(), verified_ids)
        if hasattr(builder, "expr_guarded_constants")
        else ()
    )
    guard_domain = _verify_sealed_immutable(builder.guard_domain, verified_ids)
    invalid_subdomains = (
        _verify_sealed_immutable(builder.invalid_subdomains(), verified_ids)
        if hasattr(builder, "invalid_subdomains")
        else ()
    )
    external_file_ids = (
        _verify_sealed_immutable(builder.external_file_ids(), verified_ids)
        if hasattr(builder, "external_file_ids")
        else ()
    )
    file_compile_options = (
        _verify_sealed_immutable(builder.all_file_compile_options(), verified_ids)
        if hasattr(builder, "all_file_compile_options")
        else ()
    )
    if excluded_files:
        blocked = _excluded_file_closure(
            set(excluded_files),
            nodes=nodes,
            entities=entities,
            references=references,
            operations=operations,
            layouts=layouts,
            storage=storage,
            names=names,
            exports=exports,
            constant_values=constant_values,
            expr_guarded_types=expr_guarded_types,
            expr_guarded_shapes=expr_guarded_shapes,
            expr_guarded_constants=expr_guarded_constants,
            invalid_subdomains=invalid_subdomains,
        )
        (
            nodes,
            root_node_ids,
            entities,
            references,
            operations,
            layouts,
            storage,
            names,
            exports,
            file_paths,
            arm_directives,
            end_directives,
            conditional_groups,
            file_macro_directives,
            macro_operand_origins,
            constant_values,
            expr_guarded_types,
            expr_guarded_shapes,
            expr_guarded_constants,
            invalid_subdomains,
            external_file_ids,
            file_compile_options,
        ) = _filter_excluded_files(
            blocked,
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
            file_macro_directives=file_macro_directives,
            macro_operand_origins=macro_operand_origins,
            constant_values=constant_values,
            expr_guarded_types=expr_guarded_types,
            expr_guarded_shapes=expr_guarded_shapes,
            expr_guarded_constants=expr_guarded_constants,
            invalid_subdomains=invalid_subdomains,
            external_file_ids=external_file_ids,
            file_compile_options=file_compile_options,
        )
    builder.seal()
    sealed_program = BoundProgram(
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
        file_macro_directives=file_macro_directives,
        macro_operand_origins=macro_operand_origins,
        macro_operand_names=macro_operand_names,
        guard_domain=guard_domain,
        constant_values=constant_values,
        expr_guarded_types=expr_guarded_types,
        expr_guarded_shapes=expr_guarded_shapes,
        expr_guarded_constants=expr_guarded_constants,
        external_file_ids=external_file_ids,
        file_compile_options=file_compile_options,
        invalid_subdomains=invalid_subdomains,
        fortran_compiler=fortran_compiler,
    )
    object.__setattr__(sealed_program, "_immutable_verified", True)
    return sealed_program
