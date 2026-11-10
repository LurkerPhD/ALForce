"""Immutable identity and guarded-value contracts for semantic analysis."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Generic, TypeVar


class EntityKind(Enum):
    DATA = "data"
    PROCEDURE = "procedure"
    DERIVED_TYPE = "derived_type"
    GENERIC = "generic"
    LABEL = "label"
    SYNTHETIC = "synthetic"


class ScopeKind(Enum):
    FILE = "file"
    MODULE = "module"
    SUBMODULE = "submodule"
    PROGRAM = "program"
    PROCEDURE = "procedure"
    INTERFACE = "interface"
    BLOCK = "block"
    ASSOCIATE = "associate"
    SELECT = "select"
    IMPLIED_DO = "implied_do"
    SYNTHETIC = "synthetic"


class OperationKind(Enum):
    CALL = "call"
    ASSIGNMENT = "assignment"
    EXPRESSION = "expression"
    IO = "io"
    ALLOCATION = "allocation"
    LIFECYCLE = "lifecycle"
    SYNTHETIC = "synthetic"


class StorageKind(Enum):
    LOCAL = "local"
    COMMON = "common"
    EQUIVALENCE = "equivalence"
    MODULE = "module"
    SAVED = "saved"
    ENTRY_SHARED = "entry_shared"
    HOST = "host"


class PlanFamily(Enum):
    ACCESS = "access"
    PROCEDURE = "procedure"
    CALL = "call"
    TYPE_LAYOUT = "type_layout"
    STORAGE = "storage"
    LIFECYCLE = "lifecycle"
    IO = "io"
    NAME = "name"
    EXPORT = "export"


@dataclass(frozen=True, slots=True)
class CompilationID:
    source_digest: str
    abi_axis_key: tuple[str | int, ...]
    external_domain_key: tuple[str | int, ...]
    semantic_digest: str


@dataclass(frozen=True, slots=True)
class SourceID:
    key: tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class FileID:
    key: tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class ExpansionID:
    caller: ExpansionID | None
    include_origin_key: tuple[str | int, ...]
    source_ordinal: int


@dataclass(frozen=True, slots=True)
class SourceSpan:
    start_line: int
    start_column: int
    end_line: int
    end_column: int


@dataclass(frozen=True, slots=True)
class OriginID:
    file_id: FileID
    source_span: SourceSpan
    expansion_id: ExpansionID


@dataclass(frozen=True, slots=True)
class NodeID:
    origin: OriginID
    structural_path: tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class ScopeID:
    file_id: FileID
    parent: ScopeID | None
    kind: ScopeKind
    owner_node: NodeID


@dataclass(frozen=True, slots=True)
class EntityID:
    kind: EntityKind
    scope: ScopeID
    declaration_node: NodeID
    item_position: int


@dataclass(frozen=True, slots=True)
class ReferenceID:
    owner: ScopeID
    node_id: NodeID
    field_path: tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class GuardID:
    expression_key: tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class TypeID:
    defining_entity: EntityID
    declaration_node: NodeID


@dataclass(frozen=True, slots=True)
class StorageID:
    owner: ScopeID
    kind: StorageKind
    declaration_node: NodeID


@dataclass(frozen=True, slots=True)
class OperationID:
    node_id: NodeID
    kind: OperationKind
    suboperation_position: int


@dataclass(frozen=True, slots=True)
class PlanID:
    owner: EntityID | OperationID
    family: PlanFamily


@dataclass(frozen=True, slots=True)
class NoPlan:
    """Explicitly states that this source reference needs no plan of a family."""
    family: PlanFamily


class CoverageState(Enum):
    RESOLVED = "resolved"
    MISSING = "missing"
    CONFLICT = "conflict"
    UNKNOWN = "unknown"


class CoverageEvidenceKind(Enum):
    SOURCE_ARM_GROUP = "source_arm_group"
    SCOPE_RESOLUTION = "scope_resolution"
    PLAN_CONSTRUCTION = "plan_construction"
    PROOF = "proof"


class CoverageClaim(Enum):
    DOMAIN_COVERED_BY_CASES = "domain_covered_by_cases"


CoverageInput = OriginID | NodeID | ScopeID | EntityID | ReferenceID | PlanID | CompilationID


@dataclass(frozen=True, slots=True)
class CoverageEvidence:
    kind: CoverageEvidenceKind
    claim: CoverageClaim
    domain: GuardID
    covered_domain: GuardID
    input_ids: tuple[CoverageInput, ...]
    result: CoverageState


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
    evidence: tuple[CoverageEvidence, ...]


@dataclass(frozen=True, slots=True)
class BoundReference:
    reference_id: ReferenceID
    source_domain: GuardID
    targets: GuardedValue[EntityID]
    association_path: tuple[EntityID, ...]
    access_plan_id: PlanID | NoPlan
    value_type: GuardedValue[TypeID]
    object_type: GuardedValue[TypeID]
