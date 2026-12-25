"""Typed immutable semantic and output plans consumed by lowering."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from alforce.hir.source_model import FileID, MacroEpochID
from alforce.hir.semantic_values import (
    DeferredCharacterLength,
    EntityID,
    GuardID,
    GuardedValue,
    IntentMode,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    NoPlan,
    PlanID,
    ReferenceID,
    Role,
    ScopeID,
    SemanticConstValue,
    StorageID,
    TypeID,
    TypeExpr,
)


def is_deferred_alloc_char_type(type_expr: object) -> bool:
    """True when *type_expr* is a CHARACTER type with a deferred length (LEN=:)."""
    return (
        isinstance(type_expr, IntrinsicTypeExpr)
        and type_expr.category is IntrinsicCategory.CHARACTER
        and isinstance(type_expr.character_length, DeferredCharacterLength)
    )


def is_deferred_alloc_char_dummy(
    type_expr: object,
    *,
    allocatable: bool,
    pointer: bool,
    optional: bool,
    by_value: bool,
    bind_c: bool,
    rank: int = 0,
) -> bool:
    """The single authority for the deferred-length ALLOCATABLE/POINTER CHARACTER dummy ABI.

    A scalar, non-VALUE, non-BIND(C) deferred-length ALLOCATABLE or POINTER
    CHARACTER dummy (including OPTIONAL) travels as a ``void*`` data slot plus
    a trailing hidden ``f2c_len_t*`` length-pointer slot on gfortran (with
    ``pstr == nullptr`` and ``plen`` pointing to ``0`` when absent), and as a
    single rank-0 descriptor pointer (``nullptr`` when absent) on ifort.
    The caller's ``ArgumentPlan`` and the callee's parameter list must agree
    exactly on this predicate, and so must the hidden-character-length decision
    derived from it.
    """
    del optional
    return (
        not bind_c
        and not by_value
        and rank == 0
        and (allocatable or pointer)
        and is_deferred_alloc_char_type(type_expr)
    )

class AccessKind(Enum):
    SCALAR = "scalar"
    ARRAY = "array"
    SECTION = "section"
    SUBSTRING = "substring"
    MEMBER = "member"
    PROCEDURE = "procedure"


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
    THROUGH_POST_CALL_ACTIONS = "through_post_call_actions"
    PROCEDURE = "procedure"
    STORAGE = "storage"


class ResultKind(Enum):
    VALUE = "value"
    CHARACTER_BUFFER = "character_buffer"
    ARRAY_BUFFER = "array_buffer"
    DESCRIPTOR = "descriptor"
    ALLOC_ARRAY_DESCRIPTOR = "alloc_array_descriptor"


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


class SaveEvidenceKind(Enum):
    EXPLICIT_ATTR = "explicit_attr"
    EXPLICIT_STMT = "explicit_stmt"
    BARE_SAVE = "bare_save"
    DECL_INITIALIZER = "decl_initializer"
    DATA_INITIALIZER = "data_initializer"
    FNO_AUTOMATIC = "fno_automatic"


class DataWriteKind(Enum):
    VALUE = "value"
    POINTER_TARGET = "pointer_target"
    POINTER_NULL = "pointer_null"


class Visibility(Enum):
    PRIVATE = "private"
    PUBLIC = "public"
    EXPORTED = "exported"
    INTERNAL = "internal"


class NameKind(Enum):
    FIXED_ABI = "fixed_abi"
    ALLOCATED = "allocated"


class ProcedureActualKind(Enum):
    DUMMY_PROCEDURE = "dummy_procedure"
    EXTERNAL_PROCEDURE = "external_procedure"
    INTERNAL_PROCEDURE = "internal_procedure"
    INTRINSIC_PROCEDURE = "intrinsic_procedure"


@dataclass(frozen=True, slots=True)
class BoundDeclaration:
    entity: EntityID
    guard: GuardID
    type: GuardedValue[TypeExpr]
    shape: GuardedValue[ShapeState]
    role: GuardedValue[Role]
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


class ShapeForm(Enum):
    EXPLICIT_SHAPE = "explicit_shape"
    ASSUMED_SHAPE = "assumed_shape"
    ASSUMED_SIZE = "assumed_size"
    DEFERRED_SHAPE = "deferred_shape"
    ASSUMED_RANK = "assumed_rank"


@dataclass(frozen=True, slots=True)
class DimensionPlan:
    lower_expression: BoundExpression | NoBoundExpression
    upper_expression: BoundExpression | NoBoundExpression
    lower_value: GuardedValue[int]
    upper_value: GuardedValue[int]


@dataclass(frozen=True, slots=True)
class ShapeSpec:
    form: GuardedValue[ShapeForm]
    rank: GuardedValue[int]
    dimensions: tuple[DimensionPlan, ...]
    codimensions: tuple[DimensionPlan, ...]


@dataclass(frozen=True, slots=True)
class NoShape:
    """Explicitly records an entity with no array shape."""

    def __new__(cls) -> "NoShape":
        return _NO_SHAPE if cls is NoShape else object.__new__(cls)


_NO_SHAPE = object.__new__(NoShape)


ShapeState = ShapeSpec | NoShape


@dataclass(frozen=True, slots=True)
class BoundExpression:
    source: ReferenceID | NodeID


@dataclass(frozen=True, slots=True)
class NoBoundExpression:
    """Explicitly marks an absent/assumed bound expression."""


@dataclass(frozen=True, slots=True)
class AccessPlan:
    plan_id: PlanID
    entity: GuardedValue[EntityID]
    guard: GuardID
    kind: GuardedValue[AccessKind]
    component_path: GuardedValue[tuple[EntityID, ...]]
    rank: GuardedValue[int]
    dimensions: GuardedValue[tuple[DimensionPlan, ...]]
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
    type: GuardedValue[TypeExpr]
    entry_restore: tuple[PlanID, ...]


@dataclass(frozen=True, slots=True)
class ResultProtocol:
    kind: ResultKind
    entity: EntityID
    type: GuardedValue[TypeExpr]
    hidden_slots: tuple[HiddenSlot, ...]
    is_allocatable: bool = False
    is_pointer: bool = False


@dataclass(frozen=True, slots=True)
class NoResult:
    """Explicitly represents a procedure without a result value."""


ProcedureResult = ResultProtocol | NoResult


@dataclass(frozen=True, slots=True)
class ProcedurePlan:
    plan_id: PlanID
    procedure: EntityID
    owner: ScopeID
    guard: GuardID
    entry_entities: tuple[GuardedValue[EntityID], ...]
    formal_slots: tuple[GuardedValue[FormalSlot], ...]
    hidden_slots: tuple[GuardedValue[HiddenSlot], ...]
    dependencies: tuple[PlanID, ...]
    result: GuardedValue[ProcedureResult]
    linkage: LinkageKind
    fixed_abi_name: str
    alternate_return_count: int = 0
    module_name: str = ""
    is_recursive_internal: bool = False
    is_elemental: bool = False


@dataclass(frozen=True, slots=True)
class AbsentActual:
    """An omitted optional actual argument."""


@dataclass(frozen=True, slots=True)
class NoDummyEntity:
    """Explicitly marks an actual binding with no known dummy entity."""


@dataclass(frozen=True, slots=True)
class NoOptionalSource:
    """Explicitly marks an actual binding not forwarded from an optional dummy."""


@dataclass(frozen=True, slots=True)
class NoTypeExpr:
    """Explicitly marks an absent type expression on an argument slot."""


@dataclass(frozen=True, slots=True)
class ActualBinding:
    actual: ReferenceID | NodeID | AbsentActual
    dummy_entity: EntityID | NoDummyEntity
    dummy_position: int
    parenthesized: bool = False
    by_val: bool = False
    optional_source_entity: EntityID | NoOptionalSource = NoOptionalSource()
    optional_source_is_value: bool = False


@dataclass(frozen=True, slots=True)
class ProcedureActualInfo:
    kind: ProcedureActualKind
    entity: EntityID
    fixed_abi_name: str
    needs_forward_decl: bool


@dataclass(frozen=True, slots=True)
class NoProcedureActual:
    """Explicitly marks an argument that is not a procedure actual."""


@dataclass(frozen=True, slots=True)
class ArgumentPlan:
    actual_binding: ActualBinding
    representation: PassingKind
    conversion: ConversionKind
    adaptation_steps: tuple[AdaptationKind, ...]
    prefix_actions: tuple[PlanID, ...]
    expression_access: PlanID | NoPlan
    suffix_copyback: tuple[AdaptationKind, ...]
    temporary_lifetime: TemporaryLifetime
    presence: PresenceRule = PresenceRule.REQUIRED
    dummy_type: TypeExpr | NoTypeExpr = NoTypeExpr()
    actual_type: TypeExpr | NoTypeExpr = NoTypeExpr()
    dummy_rank: int = 0
    actual_rank: int = 0
    dummy_intent: IntentMode = IntentMode.UNSPECIFIED
    actual_is_definable: bool = False
    actual_is_noncontiguous: bool = False
    actual_is_descriptor: bool = False
    actual_is_char_array: bool = False
    actual_is_substring: bool = False
    hidden_presence_needed: bool = False
    hidden_char_len_needed: bool = False
    needs_char_pad_temp: bool = False
    actual_is_section: bool = False
    dummy_is_assumed_rank: bool = False
    actual_is_assumed_size: bool = False
    dummy_is_alloc_or_ptr: bool = False
    dummy_is_allocatable: bool = False
    dummy_is_deferred_alloc_char: bool = False
    dummy_requires_contiguous_descriptor: bool = False
    procedure_actual: ProcedureActualInfo | NoProcedureActual = NoProcedureActual()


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
    type: GuardedValue[TypeExpr]
    source: ReferenceID | NodeID | NoHiddenSource


@dataclass(frozen=True, slots=True)
class NoHiddenSource:
    """Explicitly indicates a hidden ABI slot without a source expression."""


@dataclass(frozen=True, slots=True)
class FallbackSlotBudget:
    max_visible_slots: int
    max_hidden_char_len_slots: int
    guard: GuardID


@dataclass(frozen=True, slots=True)
class NoFallbackBudget:
    """Explicitly marks an external contract without a fallback slot budget."""


@dataclass(frozen=True, slots=True)
class ExternalContract:
    linkage: LinkageKind
    fixed_abi_name: str
    known_procedure: PlanID | EntityID | NoKnownProcedure
    fallback_budget: GuardedValue[FallbackSlotBudget] | NoFallbackBudget = NoFallbackBudget()
    iface_param_names: tuple[str, ...] = ()
    iface_result_dims: tuple[str, ...] = ()
    iface_result_char_len: str = ""


@dataclass(frozen=True, slots=True)
class NoKnownProcedure:
    """Explicitly records that the external contract has no local plan."""


@dataclass(frozen=True, slots=True)
class NormalContinuation:
    """Continue at the statement following the call."""


@dataclass(frozen=True, slots=True)
class AlternateReturnContinuation:
    """Dispatch the alternate return index to the corresponding label."""

    labels: tuple[int, ...]


CallContinuation = NormalContinuation | AlternateReturnContinuation


@dataclass(frozen=True, slots=True)
class StatementFunctionPlan:
    plan_id: PlanID
    entity: EntityID
    owner: ScopeID
    guard: GuardID
    stmt_node_id: NodeID
    body_node_id: NodeID
    dummy_entities: tuple[EntityID, ...]
    dummy_types: tuple[GuardedValue[TypeExpr], ...]
    return_type: GuardedValue[TypeExpr]


@dataclass(frozen=True, slots=True)
class StatementFunctionTarget:
    entity: EntityID
    plan_id: PlanID


@dataclass(frozen=True, slots=True)
class CallVariant:
    target: BoundProcedureTarget | ExternalContract | StatementFunctionTarget
    arguments: tuple[ActualBinding, ...]
    hidden_slots: tuple[GuardedValue[HiddenSlot], ...]
    passed_object: PassedObjectState
    result: ProcedureResult
    dispatch: DispatchKind
    dependencies: tuple[PlanID, ...]
    continuation: CallContinuation = NormalContinuation()
    is_elemental_call: bool = False
    dynamic_binding_name: str = ""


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
class IntrinsicActual:
    keyword: str
    node_id: NodeID


@dataclass(frozen=True, slots=True)
class IntrinsicCallVariant:
    intrinsic_name: str
    runtime_target: str
    actuals: tuple[IntrinsicActual, ...]
    arg_types: tuple[TypeExpr | NoTypeExpr, ...]
    arg_shapes: tuple[ShapeState, ...]
    result_type: TypeExpr | NoTypeExpr
    result_shape: ShapeState
    const_value: SemanticConstValue | NoDataConstValue


@dataclass(frozen=True, slots=True)
class IntrinsicCallPlan:
    plan_id: PlanID
    guard: GuardID
    variant: GuardedValue[IntrinsicCallVariant]


@dataclass(frozen=True, slots=True)
class StaticByteExtent:
    """Compile-time constant storage footprint in bytes (byte_count >= 0)."""

    byte_count: int


@dataclass(frozen=True, slots=True)
class DynamicByteExtent:
    """Runtime-sized extent permitted only for automatic objects and assumed/explicit-expr dummies."""


@dataclass(frozen=True, slots=True)
class DescriptorByteExtent:
    """Fixed-ABI descriptor slot footprint in bytes for allocatable/pointer/polymorphic entities."""

    byte_count: int


ByteExtent = StaticByteExtent | DynamicByteExtent | DescriptorByteExtent


@dataclass(frozen=True, slots=True)
class TypeBindingSpec:
    """Sealed metadata for one type-bound procedure or generic binding on a derived type."""

    name: str
    target: str
    nopass: bool = False
    pass_arg: str = ""
    generics: tuple[str, ...] = ()
    iface: str = ""
    deferred: bool = False
    non_overridable: bool = False


@dataclass(frozen=True, slots=True)
class TypeLayout:
    type_id: TypeID
    guard: GuardID
    parent_types: tuple[GuardedValue[TypeID], ...]
    members: tuple[GuardedValue[TypeComponent], ...]
    bindings: tuple[GuardedValue[EntityID], ...]
    generics: tuple[GuardedValue[EntityID], ...]
    finals: tuple[GuardedValue[EntityID], ...]
    size: GuardedValue[ByteExtent]
    alignment: GuardedValue[int]
    binding_specs: tuple[GuardedValue[TypeBindingSpec], ...] = ()


@dataclass(frozen=True, slots=True)
class TypeComponent:
    entity: EntityID
    source_order: int
    type: GuardedValue[TypeExpr]
    shape: GuardedValue[ShapeState]


@dataclass(frozen=True, slots=True)
class StorageMember:
    entity: EntityID
    guard: GuardID
    type: GuardedValue[TypeExpr]
    shape: GuardedValue[ShapeState]
    byte_size: GuardedValue[ByteExtent]
    byte_offset: GuardedValue[int]
    alignment: GuardedValue[int]
    alias_anchor: EntityID | NoAliasAnchor


@dataclass(frozen=True, slots=True)
class NoAliasAnchor:
    """Explicitly states that this storage member has no alias anchor."""


@dataclass(frozen=True, slots=True)
class DataSubscriptStep:
    indices: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class DataComponentStep:
    component: EntityID


@dataclass(frozen=True, slots=True)
class DataSubstringStep:
    start: int
    end: int


DataDesignatorStep = DataSubscriptStep | DataComponentStep | DataSubstringStep


@dataclass(frozen=True, slots=True)
class DataTargetDesignator:
    base_entity: EntityID
    steps: tuple[DataDesignatorStep, ...] = ()


@dataclass(frozen=True, slots=True)
class NoDataConstValue:
    """Explicitly marks a pointer DATA write with no constant value."""


DataConstValueState = SemanticConstValue | NoDataConstValue


@dataclass(frozen=True, slots=True)
class NoDataTargetDesignator:
    """Explicitly marks a value/null DATA write with no pointer target."""


DataPointerTargetState = DataTargetDesignator | NoDataTargetDesignator


@dataclass(frozen=True, slots=True)
class NoGuardedLifetime:
    """Explicitly marks a StoragePlan with no guarded lifetime table."""


GuardedLifetimeState = GuardedValue[StorageLifetime] | NoGuardedLifetime


@dataclass(frozen=True, slots=True)
class DataWrite:
    ordinal: int
    target: DataTargetDesignator
    target_type: TypeExpr
    kind: DataWriteKind
    const_value: DataConstValueState = NoDataConstValue()
    pointer_target: DataPointerTargetState = NoDataTargetDesignator()
    byte_offset: int = 0


@dataclass(frozen=True, slots=True)
class StorageAction:
    kind: StorageActionKind
    guard: GuardID
    entity: EntityID
    source: NodeID | PlanID
    ordinal: int = 0
    writes: tuple[DataWrite, ...] = ()


@dataclass(frozen=True, slots=True)
class StoragePlan:
    storage_id: StorageID
    owner: ScopeID
    guard: GuardID
    members: tuple[StorageMember, ...]
    lifetime: StorageLifetime
    byte_size: GuardedValue[ByteExtent]
    alignment: GuardedValue[int]
    initialization: tuple[GuardedValue[StorageAction], ...]
    guarded_lifetime: GuardedLifetimeState = NoGuardedLifetime()
    save_evidence: tuple[GuardedValue[SaveEvidenceKind], ...] = ()
    common_block_name: str = ""
    common_abi_name: str = ""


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
    rank_loop: RankLoop | NoRankLoop
    operation: GuardedValue[LifecycleOperation]


@dataclass(frozen=True, slots=True)
class NoRankLoop:
    """Explicitly states that this lifecycle action is not array-looped."""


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


@dataclass(frozen=True, slots=True)
class IOStarControl:
    """List-directed or standard `*` unit/format specifier."""


@dataclass(frozen=True, slots=True)
class IODefaultControl:
    """Absent/unspecified unit or format control."""


@dataclass(frozen=True, slots=True)
class IOIntegerControl:
    value: int


@dataclass(frozen=True, slots=True)
class IOExpressionControl:
    expression: NodeID


@dataclass(frozen=True, slots=True)
class IOFormatStringControl:
    text: str


IOControlValue = (
    IOReferenceControl
    | IOLiteralControl
    | IOLabelControl
    | IOStarControl
    | IODefaultControl
    | IOIntegerControl
    | IOExpressionControl
    | IOFormatStringControl
)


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
class NoDtioProcedure:
    """Explicitly marks a deferred DTIO call dispatched without a fixed procedure entity."""


@dataclass(frozen=True, slots=True)
class NoIOEntity:
    """Explicitly marks an I/O specifier string without a bound entity reference."""


@dataclass(frozen=True, slots=True)
class DtioItemPlan:
    item_index: int
    proc_entity: EntityID | NoDtioProcedure
    proc_name: str
    module_name: str
    dispatch_binding: str
    dtv_is_polymorphic: bool
    item_is_polymorphic: bool
    item_is_pointer_or_alloc_scalar: bool
    item_rank: int
    declared_type_id: TypeID
    iotype: str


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
    io_type: str = ""
    resolved_format_text: str = ""
    hoisted_item_indices: tuple[int, ...] = ()
    resolved_nml_group: str = ""
    extra_char_specs: tuple[tuple[str, str, EntityID | NoIOEntity], ...] = ()
    dtio_items: tuple[DtioItemPlan, ...] = ()


@dataclass(frozen=True, slots=True)
class NamePlan:
    entity: EntityID
    guard: GuardID
    emitted_name: str
    namespace_scope: ScopeID
    visibility: GuardedValue[Visibility]
    name_kind: NameKind
    module_name: str = ""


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
