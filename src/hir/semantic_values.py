"""Immutable identity and guarded-value contracts for semantic analysis."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Generic, TypeAlias, TypeVar


GuardExpressionPart: TypeAlias = str | int | tuple["GuardExpressionPart", ...]


class EntityKind(Enum):
    DATA = "data"
    PROCEDURE = "procedure"
    DERIVED_TYPE = "derived_type"
    GENERIC = "generic"
    LABEL = "label"
    SYNTHETIC = "synthetic"


class IntentMode(Enum):
    IN = "in"
    OUT = "out"
    INOUT = "inout"
    UNSPECIFIED = "unspecified"


@dataclass(frozen=True, slots=True)
class Role:
    entity_kind: EntityKind
    parameter: bool
    statement_function: bool
    dummy: bool
    result: bool
    component: bool
    optional: bool
    value: bool
    intent: IntentMode
    allocatable: bool
    pointer: bool
    target: bool
    polymorphic: bool
    save: bool
    external: bool
    intrinsic: bool
    contiguous: bool
    volatile: bool
    asynchronous: bool


class ScopeKind(Enum):
    FILE = "file"
    MODULE = "module"
    SUBMODULE = "submodule"
    PROGRAM = "program"
    BLOCK_DATA = "block_data"
    PROCEDURE = "procedure"
    INTERFACE = "interface"
    BLOCK = "block"
    ASSOCIATE = "associate"
    SELECT = "select"
    IMPLIED_DO = "implied_do"
    SYNTHETIC = "synthetic"


class OperationKind(Enum):
    PROCEDURE = "procedure"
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
    CRAY_POINTEE = "cray_pointee"
    HOST = "host"


class PlanFamily(Enum):
    ACCESS = "access"
    PROCEDURE = "procedure"
    CALL = "call"
    INTRINSIC_CALL = "intrinsic_call"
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
    expression_key: tuple[GuardExpressionPart, ...]


@dataclass(frozen=True, slots=True)
class TypeID:
    defining_entity: EntityID
    declaration_node: NodeID


class IntrinsicCategory(Enum):
    INTEGER = "integer"
    REAL = "real"
    COMPLEX = "complex"
    CHARACTER = "character"
    LOGICAL = "logical"


class UnaryConstOperator(Enum):
    PLUS = "plus"
    MINUS = "minus"
    NOT = "not"


class BinaryConstOperator(Enum):
    ADD = "add"
    SUBTRACT = "subtract"
    MULTIPLY = "multiply"
    DIVIDE = "divide"
    POWER = "power"
    CONCATENATE = "concatenate"
    EQUAL = "equal"
    NOT_EQUAL = "not_equal"
    LESS = "less"
    LESS_EQUAL = "less_equal"
    GREATER = "greater"
    GREATER_EQUAL = "greater_equal"
    AND = "and"
    OR = "or"
    EQUIVALENT = "equivalent"
    NOT_EQUIVALENT = "not_equivalent"


class BozBase(Enum):
    BINARY = "binary"
    OCTAL = "octal"
    HEXADECIMAL = "hexadecimal"


@dataclass(frozen=True, slots=True)
class DefaultKind:
    """Selects the processor default kind for an intrinsic type or literal."""


@dataclass(frozen=True, slots=True)
class ExplicitKind:
    expression: ConstExpr


KindSelector = DefaultKind | ExplicitKind


@dataclass(frozen=True, slots=True)
class IntegerLiteral:
    value: int
    kind: KindSelector


@dataclass(frozen=True, slots=True)
class RealLiteral:
    spelling: str
    kind: KindSelector


@dataclass(frozen=True, slots=True)
class CharacterLiteral:
    value: str
    kind: KindSelector


@dataclass(frozen=True, slots=True)
class LogicalLiteral:
    value: bool
    kind: KindSelector


@dataclass(frozen=True, slots=True)
class ComplexLiteral:
    real_part: ConstExpr
    imaginary_part: ConstExpr
    kind: KindSelector


@dataclass(frozen=True, slots=True)
class BozLiteral:
    base: BozBase
    digits: str


@dataclass(frozen=True, slots=True)
class ParameterReference:
    entity: EntityID


@dataclass(frozen=True, slots=True)
class ConstantComponentReference:
    entity: EntityID
    component_path: tuple[EntityID, ...]


@dataclass(frozen=True, slots=True)
class UnaryConstExpr:
    operator: UnaryConstOperator
    operand: ConstExpr


@dataclass(frozen=True, slots=True)
class BinaryConstExpr:
    operator: BinaryConstOperator
    left: ConstExpr
    right: ConstExpr


@dataclass(frozen=True, slots=True)
class IntrinsicConstExpr:
    intrinsic: EntityID
    arguments: tuple[ConstExpr, ...]


@dataclass(frozen=True, slots=True)
class NoImpliedDoStep:
    """Explicitly denotes the default increment in a constant implied-do."""


@dataclass(frozen=True, slots=True)
class ArrayImpliedDo:
    index: EntityID
    objects: tuple[ConstExpr, ...]
    lower: ConstExpr
    upper: ConstExpr
    step: ConstExpr | NoImpliedDoStep


@dataclass(frozen=True, slots=True)
class ArrayConstructor:
    elements: tuple[ConstExpr | ArrayImpliedDo, ...]


@dataclass(frozen=True, slots=True)
class NullPointerConstant:
    """Represents the permitted NULL() initializer for a structure component."""


@dataclass(frozen=True, slots=True)
class StructureComponentValue:
    component: EntityID
    value: ConstExpr | NullPointerConstant


@dataclass(frozen=True, slots=True)
class StructureConstructor:
    type_id: TypeID
    components: tuple[StructureComponentValue, ...]


ConstExpr = (
    IntegerLiteral | RealLiteral | CharacterLiteral | LogicalLiteral | ComplexLiteral
    | BozLiteral | ParameterReference | ConstantComponentReference | UnaryConstExpr
    | BinaryConstExpr | IntrinsicConstExpr | ArrayConstructor | ArrayImpliedDo
    | StructureConstructor
)

ScalarConstValue: TypeAlias = int | float | bool | str | complex


@dataclass(frozen=True, slots=True)
class ConstArrayValue:
    """Folded constant array value with Fortran column-major elements."""

    shape: tuple[int, ...]
    elements: tuple[ScalarConstValue, ...]
    lower_bounds: tuple[int, ...] = ()


SemanticConstValue: TypeAlias = ScalarConstValue | ConstArrayValue


@dataclass(frozen=True, slots=True)
class DefaultCharacterLength:
    """Selects the default character length (one character)."""


@dataclass(frozen=True, slots=True)
class ExplicitCharacterLength:
    expression: ConstExpr


@dataclass(frozen=True, slots=True)
class AssumedCharacterLength:
    """Represents an assumed character length in a dummy declaration."""


@dataclass(frozen=True, slots=True)
class DeferredCharacterLength:
    """Represents deferred character length for an allocatable or pointer."""


@dataclass(frozen=True, slots=True)
class SpecificationCharacterLength:
    """Represents a non-constant specification-expression character length."""

    expression_node: NodeID


@dataclass(frozen=True, slots=True)
class NoCharacterLength:
    """Marks the non-character intrinsic type branch."""


CharacterLength = (
    DefaultCharacterLength | ExplicitCharacterLength
    | AssumedCharacterLength | DeferredCharacterLength
    | SpecificationCharacterLength | NoCharacterLength
)


@dataclass(frozen=True, slots=True)
class IntrinsicTypeExpr:
    category: IntrinsicCategory
    kind: KindSelector
    character_length: CharacterLength

    def __post_init__(self) -> None:
        is_character_length = not isinstance(self.character_length, NoCharacterLength)
        if (self.category is IntrinsicCategory.CHARACTER) != is_character_length:
            raise ValueError("character length selector must match intrinsic category")


class TypeParameterKind(Enum):
    KIND = "kind"
    LENGTH = "length"


@dataclass(frozen=True, slots=True)
class AssumedTypeParameter:
    """An assumed type-parameter actual in a permitted dummy context."""


@dataclass(frozen=True, slots=True)
class DeferredTypeParameter:
    """A deferred type-parameter actual in a permitted allocatable/pointer context."""


TypeParameterValue = ConstExpr | AssumedTypeParameter | DeferredTypeParameter


@dataclass(frozen=True, slots=True)
class TypeParameterActual:
    parameter: EntityID
    kind: TypeParameterKind
    value: TypeParameterValue


@dataclass(frozen=True, slots=True)
class DerivedTypeExpr:
    type_id: TypeID
    polymorphic: bool
    parameters: tuple[TypeParameterActual, ...]


@dataclass(frozen=True, slots=True)
class AssumedTypeExpr:
    """TYPE(*): assumed-type, with no declared type or type parameters."""


@dataclass(frozen=True, slots=True)
class UnlimitedPolymorphicTypeExpr:
    """CLASS(*): dynamic type is carried by the object, with no TypeID."""


TypeExpr = (
    IntrinsicTypeExpr | DerivedTypeExpr | AssumedTypeExpr
    | UnlimitedPolymorphicTypeExpr
)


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
    value_type: GuardedValue[TypeExpr]
    object_type: GuardedValue[TypeExpr]


class ConfigDomainStatus(Enum):
    """Per-configuration semantic domain status (Spec §10)."""

    RESOLVED = "resolved"
    SOURCE_INVALID = "source_invalid"
    ANALYSIS_INCOMPLETE = "analysis_incomplete"
    INPUT_MISSING = "input_missing"
    UNSUPPORTED = "unsupported"
    PROOF_UNKNOWN = "proof_unknown"


@dataclass(frozen=True, slots=True)
class InvalidSubdomainRecord:
    """Proven-invalid configuration subdomain paired with a valid sibling domain."""

    guard: GuardID
    node_id: NodeID
    scope_id: ScopeID
    status: ConfigDomainStatus
    reason: str
    candidate_entities: tuple[EntityID, ...] = ()
