"""Immutable semantic values shared by analysis and BoundHIR contracts.

These types contain identities and source-domain facts only.  They do not
reference legacy HirSymbol/HirParam or mutable CppType values.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Generic, TypeVar


@dataclass(frozen=True, slots=True)
class EntityID:
    kind: str
    scope_key: tuple[str, ...]
    declaration_key: tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class NodeID:
    origin_key: tuple[str | int, ...]
    structural_path: tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class ReferenceID:
    owner_key: tuple[str | int, ...]
    node_id: NodeID
    field_path: tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class GuardID:
    expression_key: tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class ScopeID:
    key: tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class TypeID:
    key: tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class StorageID:
    key: tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class PlanID:
    operation_key: tuple[str | int, ...]
    family: str


@dataclass(frozen=True, slots=True)
class OriginID:
    file_key: tuple[str | int, ...]
    source_span: tuple[int, int, int, int]
    expansion_key: tuple[str | int, ...]


class CoverageState(Enum):
    RESOLVED = "resolved"
    MISSING = "missing"
    CONFLICT = "conflict"
    UNKNOWN = "unknown"


T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class GuardedCase(Generic[T]):
    guard: GuardID
    value: T
    provenance: tuple[OriginID, ...]


@dataclass(frozen=True, slots=True)
class GuardedValue(Generic[T]):
    domain: GuardID
    cases: tuple[GuardedCase[T], ...]
    missing: GuardID
    conflict: GuardID
    unknown: GuardID
    evidence: tuple[OriginID, ...]


@dataclass(frozen=True, slots=True)
class BoundReference:
    reference_id: ReferenceID
    source_domain: GuardID
    targets: GuardedValue[EntityID]
    association_path: tuple[EntityID, ...]
    access_plan_id: PlanID | None
    value_type: GuardedValue[TypeID]
    object_type: GuardedValue[TypeID]
