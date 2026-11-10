"""Typed immutable plan records consumed by branch-aware lowering."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from src.hir.semantic_values import EntityID, GuardID, GuardedValue, PlanID, StorageID, TypeID


class AccessKind(Enum):
    SCALAR = "scalar"
    ARRAY = "array"
    SECTION = "section"
    SUBSTRING = "substring"
    MEMBER = "member"
    PROCEDURE = "procedure"


@dataclass(frozen=True, slots=True)
class AccessPlan:
    plan_id: PlanID
    entity: GuardedValue[EntityID]
    guard: GuardID
    kind: AccessKind
    component_path: tuple[EntityID, ...]
    rank: GuardedValue[int]
    bounds: tuple[GuardedValue[int], ...]
    descriptor: bool
    writable: bool
    aliases: tuple[StorageID, ...]


@dataclass(frozen=True, slots=True)
class FormalSlot:
    entity: EntityID
    position: int
    passing: str
    optional: bool
    value: bool
    type_id: GuardedValue[TypeID]


@dataclass(frozen=True, slots=True)
class ProcedurePlan:
    plan_id: PlanID
    procedure: EntityID
    guard: GuardID
    formal_slots: tuple[GuardedValue[FormalSlot], ...]
    result_type: GuardedValue[TypeID]
    fixed_abi_name: str


@dataclass(frozen=True, slots=True)
class ArgumentPlan:
    actual_reference: str
    dummy_entity: EntityID
    position: int
    passing: str
    conversion: str


@dataclass(frozen=True, slots=True)
class CallPlan:
    plan_id: PlanID
    guard: GuardID
    target: GuardedValue[EntityID]
    procedure_plan: GuardedValue[PlanID]
    argument_slots: tuple[GuardedValue[ArgumentPlan], ...]
    passed_object_position: int | None
    hidden_slots: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TypeLayout:
    type_id: TypeID
    guard: GuardID
    parent_types: tuple[GuardedValue[TypeID], ...]
    members: tuple[EntityID, ...]
    bindings: tuple[EntityID, ...]
    generics: tuple[EntityID, ...]
    finals: tuple[EntityID, ...]
    size: GuardedValue[int]
    alignment: GuardedValue[int]


@dataclass(frozen=True, slots=True)
class StoragePlan:
    storage_id: StorageID
    guard: GuardID
    members: tuple[EntityID, ...]
    lifetime: str
    byte_size: GuardedValue[int]
    alignment: GuardedValue[int]


@dataclass(frozen=True, slots=True)
class LifecyclePlan:
    plan_id: PlanID
    guard: GuardID
    actions: tuple[GuardedValue[str], ...]
    storage: GuardedValue[StorageID]


@dataclass(frozen=True, slots=True)
class IOPlan:
    plan_id: PlanID
    guard: GuardID
    direction: str
    control_references: tuple[str, ...]
    item_references: tuple[str, ...]
    format_reference: str | None


@dataclass(frozen=True, slots=True)
class NamePlan:
    entity: EntityID
    guard: GuardID
    emitted_name: str
    namespace_key: tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class ExportPlan:
    plan_id: PlanID
    guard: GuardID
    declarations: tuple[EntityID, ...]
    dependencies: tuple[EntityID, ...]
    source_epochs: tuple[tuple[str | int, ...], ...]
