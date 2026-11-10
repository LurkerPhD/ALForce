"""Typed immutable semantic and output plans consumed by lowering."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from src.hir.source_model import FileID, MacroEpochID
from src.hir.semantic_values import (
    EntityID,
    GuardID,
    GuardedValue,
    NodeID,
    OriginID,
    PlanID,
    ReferenceID,
    ScopeID,
    StorageID,
    TypeID,
)


class EntityRole(Enum):
    VARIABLE = "variable"
    PARAMETER = "parameter"
    PROCEDURE = "procedure"
    RESULT = "result"
    DUMMY = "dummy"
    COMPONENT = "component"
    TYPE = "type"
    LABEL = "label"
    SYNTHETIC = "synthetic"


class AccessKind(Enum):
    SCALAR = "scalar"
    ARRAY = "array"
    SECTION = "section"
    SUBSTRING = "substring"
    MEMBER = "member"
    PROCEDURE = "procedure"


class IntentMode(Enum):
    IN = "in"
    OUT = "out"
    INOUT = "inout"
    UNSPECIFIED = "unspecified"


class PassingKind(Enum):
    BY_REFERENCE = "by_reference"
    BY_VALUE = "by_value"
    DESCRIPTOR = "descriptor"
    ALTERNATE_RETURN = "alternate_return"
    RESULT_BUFFER = "result_buffer"


class PresenceRule(Enum):
    REQUIRED = "required"
    OPTIONAL_PRESENCE = "optional_presence"
    OPTIONAL_FORWARD = "optional_forward"
    ABSENT_ACTUAL = "absent_actual"


class ConversionKind(Enum):
    NONE = "none"
    NUMERIC = "numeric"
    CHARACTER = "character"
    DESCRIPTOR = "descriptor"
    POLYMORPHIC = "polymorphic"


class AdaptationKind(Enum):
    DEREFERENCE = "dereference"
    ADDRESS = "address"
    CONVERT = "convert"
    COPY_IN = "copy_in"
    COPY_OUT = "copy_out"
    CHARACTER_LENGTH = "character_length"
    DESCRIPTOR = "descriptor"
    OPTIONAL_FORWARD = "optional_forward"
    PASSED_OBJECT = "passed_object"


class TemporaryLifetime(Enum):
    FULL_EXPRESSION = "full_expression"
    CALL = "call"
    PROCEDURE = "procedure"
    STORAGE = "storage"


class ResultKind(Enum):
    NONE = "none"
    VALUE = "value"
    CHARACTER_BUFFER = "character_buffer"
    ARRAY_BUFFER = "array_buffer"
    DESCRIPTOR = "descriptor"


class LinkageKind(Enum):
    FORTRAN_ABI = "fortran_abi"
    BIND_C = "bind_c"
    NATIVE_FORTRAN = "native_fortran"
    INTERNAL = "internal"


class DispatchKind(Enum):
    DIRECT = "direct"
    GENERIC = "generic"
    TYPE_BOUND = "type_bound"
    DYNAMIC = "dynamic"
    PROCEDURE_POINTER = "procedure_pointer"
    INTRINSIC = "intrinsic"
    DEFINED_OPERATOR = "defined_operator"
    DEFINED_ASSIGNMENT = "defined_assignment"
    ENTRY = "entry"


class StorageLifetime(Enum):
    AUTOMATIC = "automatic"
    SAVED = "saved"
    MODULE = "module"
    COMMON = "common"
    ENTRY_SHARED = "entry_shared"
    HOST = "host"


class LifecycleActionKind(Enum):
    DEFAULT_INITIALIZE = "default_initialize"
    ASSIGN = "assign"
    FINALIZE = "finalize"
    DEALLOCATE = "deallocate"
    ALLOCATE = "allocate"
    RETURN = "return"


class IODirection(Enum):
    READ = "read"
    WRITE = "write"
    OPEN = "open"
    CLOSE = "close"
    INQUIRE = "inquire"
    POSITION = "position"
    OTHER = "other"


class IOControlKind(Enum):
    UNIT = "unit"
    FORMAT = "format"
    REC = "rec"
    IOSTAT = "iostat"
    IOMSG = "iomsg"
    ERR = "err"
    END = "end"
    EOR = "eor"
    FILE = "file"
    STATUS = "status"
    ACCESS = "access"
    FORM = "form"
    RECL = "recl"
    ACTION = "action"
    POSITION = "position"
    NAMELIST = "namelist"
    OTHER = "other"


class HiddenSlotKind(Enum):
    CHARACTER_LENGTH = "character_length"
    ARRAY_RESULT = "array_result"
    OPTIONAL_PRESENCE = "optional_presence"
    TYPE_DESCRIPTOR = "type_descriptor"


class StorageActionKind(Enum):
    INITIALIZE = "initialize"
    DATA_INITIALIZE = "data_initialize"
    BLOCK_DATA_INITIALIZE = "block_data_initialize"
    ALIAS = "alias"


class Visibility(Enum):
    PRIVATE = "private"
    PUBLIC = "public"
    EXPORTED = "exported"
    INTERNAL = "internal"


class NameKind(Enum):
    FIXED_ABI = "fixed_abi"
    ALLOCATED = "allocated"


@dataclass(frozen=True, slots=True)
class BoundDeclaration:
    entity: EntityID
    guard: GuardID
    type_id: GuardedValue[TypeID]
    role: GuardedValue[EntityRole]
    owner: ScopeID
    initializer: GuardedValue[InitializerState]
    storage: GuardedValue[StorageBinding]
    name_plan_id: PlanID


@dataclass(frozen=True, slots=True)
class Initializer:
    source_nodes: tuple[NodeID, ...]


@dataclass(frozen=True, slots=True)
class NoInitializer:
    """Explicitly states that this declaration has no initialization."""


InitializerState = Initializer | NoInitializer


@dataclass(frozen=True, slots=True)
class NoStorage:
    """Explicitly states that this entity has no storage association."""


StorageBinding = StorageID | NoStorage


@dataclass(frozen=True, slots=True)
class DimensionPlan:
    lower_expression: ReferenceID | NodeID | None
    upper_expression: ReferenceID | NodeID | None
    lower_value: GuardedValue[int]
    upper_value: GuardedValue[int]
    assumed_rank: GuardedValue[bool]


@dataclass(frozen=True, slots=True)
class AccessPlan:
    plan_id: PlanID
    entity: GuardedValue[EntityID]
    guard: GuardID
    kind: AccessKind
    component_path: tuple[EntityID, ...]
    rank: GuardedValue[int]
    dimensions: tuple[DimensionPlan, ...]
    descriptor: GuardedValue[bool]
    writable: GuardedValue[bool]
    aliases: tuple[GuardedValue[StorageID], ...]


@dataclass(frozen=True, slots=True)
class FormalSlot:
    dummy_entity: EntityID
    source_position: int
    representation: PassingKind
    intent: IntentMode
    optional: bool
    value_mode: bool
    presence_rule: PresenceRule
    type_id: GuardedValue[TypeID]
    entry_restore: tuple[PlanID, ...]


@dataclass(frozen=True, slots=True)
class ResultProtocol:
    kind: ResultKind
    entity: EntityID | None
    type_id: GuardedValue[TypeID]
    hidden_slots: tuple[HiddenSlot, ...]


@dataclass(frozen=True, slots=True)
class ProcedurePlan:
    plan_id: PlanID
    procedure: EntityID
    owner: ScopeID
    guard: GuardID
    entry_entities: tuple[GuardedValue[EntityID], ...]
    formal_slots: tuple[GuardedValue[FormalSlot], ...]
    result: GuardedValue[ResultProtocol]
    linkage: LinkageKind
    fixed_abi_name: str


@dataclass(frozen=True, slots=True)
class ActualBinding:
    actual: ReferenceID | NodeID
    dummy_entity: EntityID
    dummy_position: int


@dataclass(frozen=True, slots=True)
class ArgumentPlan:
    actual_binding: ActualBinding
    representation: PassingKind
    conversion: ConversionKind
    adaptation_steps: tuple[AdaptationKind, ...]
    prefix_actions: tuple[PlanID, ...]
    expression_access: PlanID | None
    suffix_copyback: tuple[AdaptationKind, ...]
    temporary_lifetime: TemporaryLifetime


@dataclass(frozen=True, slots=True)
class PassedObject:
    object_access: PlanID
    dummy_position: int
    argument: ArgumentPlan


@dataclass(frozen=True, slots=True)
class NoPassedObject:
    """Explicitly records that this call has no passed object."""


PassedObjectState = PassedObject | NoPassedObject


@dataclass(frozen=True, slots=True)
class HiddenSlot:
    kind: HiddenSlotKind
    position: int
    type_id: GuardedValue[TypeID]
    source: ReferenceID | NodeID | None


@dataclass(frozen=True, slots=True)
class ExternalContract:
    linkage: LinkageKind
    fixed_abi_name: str
    known_procedure: PlanID | None


@dataclass(frozen=True, slots=True)
class CallVariant:
    target: BoundProcedureTarget | ExternalContract
    arguments: tuple[ActualBinding, ...]
    passed_object: PassedObjectState
    result: ResultProtocol
    dispatch: DispatchKind
    dependencies: tuple[PlanID, ...]


@dataclass(frozen=True, slots=True)
class BoundProcedureTarget:
    entity: EntityID
    procedure_plan: PlanID


@dataclass(frozen=True, slots=True)
class CallPlan:
    plan_id: PlanID
    guard: GuardID
    variant: GuardedValue[CallVariant]
    argument_slots: tuple[GuardedValue[ArgumentPlan], ...]


@dataclass(frozen=True, slots=True)
class TypeLayout:
    type_id: TypeID
    guard: GuardID
    parent_types: tuple[GuardedValue[TypeID], ...]
    members: tuple[GuardedValue[EntityID], ...]
    bindings: tuple[GuardedValue[EntityID], ...]
    generics: tuple[GuardedValue[EntityID], ...]
    finals: tuple[GuardedValue[EntityID], ...]
    size: GuardedValue[int]
    alignment: GuardedValue[int]


@dataclass(frozen=True, slots=True)
class StorageMember:
    entity: EntityID
    guard: GuardID
    byte_offset: GuardedValue[int]
    alignment: GuardedValue[int]
    alias_anchor: EntityID | None


@dataclass(frozen=True, slots=True)
class StorageAction:
    kind: StorageActionKind
    guard: GuardID
    entity: EntityID
    source: NodeID | PlanID


@dataclass(frozen=True, slots=True)
class StoragePlan:
    storage_id: StorageID
    owner: ScopeID
    guard: GuardID
    members: tuple[StorageMember, ...]
    lifetime: StorageLifetime
    byte_size: GuardedValue[int]
    alignment: GuardedValue[int]
    initialization: tuple[GuardedValue[StorageAction], ...]


@dataclass(frozen=True, slots=True)
class RankLoop:
    rank: int
    lower_bounds: tuple[GuardedValue[int], ...]
    extents: tuple[GuardedValue[int], ...]


@dataclass(frozen=True, slots=True)
class LifecycleAction:
    site: PlanID
    kind: LifecycleActionKind
    guard: GuardID
    object_path: tuple[EntityID, ...]
    rank_loop: RankLoop | None
    operation: GuardedValue[LifecycleOperation]


@dataclass(frozen=True, slots=True)
class LifecycleCall:
    call_plan: PlanID


@dataclass(frozen=True, slots=True)
class DefaultInitAction:
    source_nodes: tuple[NodeID, ...]


@dataclass(frozen=True, slots=True)
class NoLifecycleAction:
    """Explicitly states that no lifecycle operation applies in this domain."""


LifecycleOperation = LifecycleCall | DefaultInitAction | NoLifecycleAction


@dataclass(frozen=True, slots=True)
class LifecyclePlan:
    plan_id: PlanID
    guard: GuardID
    actions: tuple[GuardedValue[LifecycleAction], ...]
    storage: GuardedValue[StorageID]


@dataclass(frozen=True, slots=True)
class IOControl:
    kind: IOControlKind
    value: IOControlValue


@dataclass(frozen=True, slots=True)
class IOReferenceControl:
    reference: ReferenceID


@dataclass(frozen=True, slots=True)
class IOLiteralControl:
    literal: NodeID


@dataclass(frozen=True, slots=True)
class IOLabelControl:
    label: EntityID


IOControlValue = IOReferenceControl | IOLiteralControl | IOLabelControl


@dataclass(frozen=True, slots=True)
class LabelFormat:
    label: EntityID


@dataclass(frozen=True, slots=True)
class ExpressionFormat:
    reference: ReferenceID


@dataclass(frozen=True, slots=True)
class LiteralFormat:
    source_node: NodeID


@dataclass(frozen=True, slots=True)
class ListDirectedFormat:
    """Explicit list-directed format form."""


FormatSource = LabelFormat | ExpressionFormat | LiteralFormat | ListDirectedFormat


@dataclass(frozen=True, slots=True)
class IOItem:
    reference: ReferenceID
    access_plan: PlanID
    is_input: bool


@dataclass(frozen=True, slots=True)
class IOPlan:
    plan_id: PlanID
    guard: GuardID
    direction: IODirection
    controls: tuple[GuardedValue[IOControl], ...]
    items: tuple[GuardedValue[IOItem], ...]
    format_source: GuardedValue[FormatSource]
    namelist_entities: tuple[GuardedValue[EntityID], ...]
    operation_plans: tuple[PlanID, ...]


@dataclass(frozen=True, slots=True)
class NamePlan:
    entity: EntityID
    guard: GuardID
    emitted_name: str
    namespace_scope: ScopeID
    visibility: GuardedValue[Visibility]
    name_kind: NameKind


@dataclass(frozen=True, slots=True)
class ExportPlan:
    plan_id: PlanID
    owner: ScopeID
    guard: GuardID
    declarations: tuple[EntityID, ...]
    prototypes: tuple[PlanID, ...]
    definitions: tuple[PlanID, ...]
    header_dependencies: tuple[FileID, ...]
    source_event_slice: tuple[MacroEpochID, ...]
