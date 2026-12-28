"""Frozen source syntax model and separately labeled legacy HIR inventory."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from enum import Enum
import hashlib
import sys
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from alforce.hir.semantic_values import (
    ExpansionID,
    FileID,
    GuardID,
    NodeID,
    OriginID,
    SourceID,
    _HASH_UNSET,
    _CachedHash,
)


@dataclass(frozen=True, slots=True)
class MacroEpochAnchor(_CachedHash):
    root_origin: OriginID
    ordinal: int
    __hash__ = _CachedHash.__hash__

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "_h", hash((self.root_origin, self.ordinal)))
        except TypeError:
            object.__setattr__(self, "_h", None)

    def __reduce__(self) -> tuple[type[MacroEpochAnchor], tuple[Any, ...]]:
        return (type(self), (self.root_origin, self.ordinal))


@dataclass(frozen=True, slots=True)
class MacroEpochID(_CachedHash):
    event_origin: OriginID
    predecessor: MacroEpochAnchor | None
    __hash__ = _CachedHash.__hash__

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "_h", hash((self.event_origin, self.predecessor)))
        except TypeError:
            object.__setattr__(self, "_h", None)

    def __reduce__(self) -> tuple[type[MacroEpochID], tuple[Any, ...]]:
        return (type(self), (self.event_origin, self.predecessor))

    @property
    def anchor(self) -> MacroEpochAnchor:
        if self.predecessor is None:
            return MacroEpochAnchor(self.event_origin, 0)
        return MacroEpochAnchor(self.predecessor.root_origin,
                                self.predecessor.ordinal + 1)


IMPLICIT_ELSE_ARM_INDEX: int = -1


@dataclass(frozen=True, slots=True)
class ArmID:
    conditional_origin: OriginID
    source_index: int

    @property
    def is_implicit_else(self) -> bool:
        """Whether this arm represents the implicit fall-through of a partial conditional."""
        return self.source_index == IMPLICIT_ELSE_ARM_INDEX

    @classmethod
    def implicit_else(cls, conditional_origin: OriginID) -> "ArmID":
        """Construct the canonical implicit-else ArmID for *conditional_origin*."""
        return cls(conditional_origin, IMPLICIT_ELSE_ARM_INDEX)


@dataclass(frozen=True, slots=True)
class MacroExpansionArmID:
    invocation_origin: OriginID
    macro_epoch: MacroEpochID
    macro_name: str
    alternative_ordinal: int


def macro_expansion_choice_key(
    origin: OriginID, macro_name: str,
) -> tuple[str | int, ...]:
    return ("macro-expansion", *origin.identity_key(), macro_name)


SourceAlternativeID = ArmID | MacroExpansionArmID


@dataclass(frozen=True, slots=True)
class SourceMacroInvocationRoot:
    event_origin: OriginID


@dataclass(frozen=True, slots=True)
class SourceMacroInvocation:
    """One rescan position, anchored to a source event or parent replacement."""

    invocation_origin: OriginID
    macro_name: str
    context: SourceMacroInvocationRoot | MacroExpansionArmID
    token_offset: int


class ConditionalArmKind(Enum):
    IF = "if"
    ELIF = "elif"
    ELSE = "else"


class MacroForm(Enum):
    OBJECT = "object"
    FUNCTION = "function"


class MacroCandidateSourceKind(Enum):
    COMPILE_COMMANDS = "compile_commands"
    EXPLICIT_INPUT = "explicit_input"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class MacroCandidateID:
    source_id: SourceID
    name: str
    candidate_ordinal: int


@dataclass(frozen=True, slots=True)
class MacroCandidateSetID:
    source_id: SourceID
    candidate_set_ordinal: int
    operations_digest: str


@dataclass(frozen=True, slots=True)
class ExternalMacroCandidateSet:
    """Reversible identity for one external configuration selector arm."""

    source_id: SourceID
    candidate_set_id: MacroCandidateSetID
    selector_guard: GuardID
    operations: tuple[str, ...]
    source_kind: MacroCandidateSourceKind
    source_path: str
    source_digest: str
    candidate_universe_complete: bool

    def __post_init__(self) -> None:
        expected = hashlib.sha256(repr(self.operations).encode("utf-8")).hexdigest()
        if self.candidate_set_id.source_id != self.source_id:
            raise ValueError("candidate-set identity has a different SourceID")
        if self.candidate_set_id.operations_digest != expected:
            raise ValueError("candidate-set identity does not match its operations")


@dataclass(frozen=True, slots=True)
class ExternalMacroCandidate:
    candidate_id: MacroCandidateID
    name: str
    form: MacroForm
    parameter_names: tuple[str, ...]
    replacement_tokens: tuple[str, ...]
    candidate_set_id: MacroCandidateSetID
    selector_guard: GuardID
    defined: bool = True
    source_kind: MacroCandidateSourceKind = MacroCandidateSourceKind.UNKNOWN
    source_path: str = ""
    source_digest: str = ""
    candidate_universe_complete: bool = False
    candidate_set_operations: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.candidate_id.source_id != self.candidate_set_id.source_id:
            raise ValueError("macro candidate and candidate set have different SourceID")
        expected = hashlib.sha256(
            repr(self.candidate_set_operations).encode("utf-8")
        ).hexdigest()
        if self.candidate_set_id.operations_digest != expected:
            raise ValueError("macro candidate operations differ from its set identity")


@dataclass(frozen=True, slots=True)
class SourceMacroDefinitionValue:
    origin: OriginID
    form: MacroForm
    parameters: tuple[SourceToken, ...]
    replacement: tuple[SourceToken, ...]


@dataclass(frozen=True, slots=True)
class ExternalMacroDefinitionValue:
    candidate_id: MacroCandidateID
    form: MacroForm
    parameter_names: tuple[str, ...]
    replacement_tokens: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ExternalMacroUndefinedValue:
    candidate_id: MacroCandidateID


@dataclass(frozen=True, slots=True)
class UndefinedMacroValue:
    origin: OriginID


@dataclass(frozen=True, slots=True)
class UnknownMacroValue:
    environment_origin: OriginID
    name: str


MacroBindingValue = (
    SourceMacroDefinitionValue | ExternalMacroDefinitionValue
    | ExternalMacroUndefinedValue
    | UndefinedMacroValue | UnknownMacroValue
)


@dataclass(frozen=True, slots=True)
class GuardedMacroBinding:
    guard: GuardID
    value: MacroBindingValue


@dataclass(frozen=True, slots=True)
class GuardedMacroSlot:
    name: str
    bindings: tuple[GuardedMacroBinding, ...]


@dataclass(frozen=True, slots=True)
class MacroEpochSnapshot:
    """Initial environment slots, or only slots changed by this source event."""
    epoch_id: MacroEpochID
    updates: tuple[GuardedMacroSlot, ...]


class SourceSyntaxClass(Enum):
    """Closed syntax node classes copied from the parser AST schema."""
    GENERIC = "generic"
    ASTNODE = "ASTNode"
    PROGRAM = "Program"
    SUBROUTINE = "Subroutine"
    FUNCTION = "Function"
    BLOCKDATA = "BlockData"
    MODULE = "Module"
    SUBMODULE = "Submodule"
    FORTRANTYPE = "FortranType"
    SCALARTYPE = "ScalarType"
    CHARACTERTYPE = "CharacterType"
    ARRAYTYPE = "ArrayType"
    DERIVEDTYPE = "DerivedType"
    DECLARATION = "Declaration"
    VARIABLEINFO = "VariableInfo"
    ASSIGNMENT = "Assignment"
    CPPDIRECTIVE = "CppDirective"
    OMPDIRECTIVE = "OmpDirective"
    POINTERASSIGNMENT = "PointerAssignment"
    CALL = "Call"
    IFBLOCK = "IfBlock"
    BLOCKCONSTRUCT = "BlockConstruct"
    ASSOCIATION = "Association"
    ASSOCIATECONSTRUCT = "AssociateConstruct"
    DOLOOP = "DoLoop"
    GOTO = "Goto"
    COMPUTEDGOTO = "ComputedGoto"
    ARITHMETICIF = "ArithmeticIf"
    RETURN = "Return"
    STOP = "Stop"
    IOSTATEMENT = "IoStatement"
    FORMAT = "Format"
    DATASTMT = "DataStmt"
    DATAREPEATCOUNT = "DataRepeatCount"
    EQUIVALENCE = "Equivalence"
    POINTERSTMT = "PointerStmt"
    SELECTCASE = "SelectCase"
    SELECTTYPE = "SelectType"
    WHERECONSTRUCT = "WhereConstruct"
    FORALLCONSTRUCT = "ForallConstruct"
    ALLOCATE = "Allocate"
    DEALLOCATE = "Deallocate"
    NULLIFYSTMT = "NullifyStmt"
    ARRAYCONSTRUCTOR = "ArrayConstructor"
    IMPLIEDDO = "ImpliedDo"
    USESTMT = "UseStmt"
    ACCESSIBILITYSTMT = "AccessibilityStmt"
    IMPORTSTMT = "ImportStmt"
    BINARYOP = "BinaryOp"
    UNARYOP = "UnaryOp"
    LITERAL = "Literal"
    IDENTIFIER = "Identifier"
    ARRAYREF = "ArrayRef"
    SUBSTRINGREF = "SubstringRef"
    MEMBERACCESS = "MemberAccess"
    MEMBERARRAYREF = "MemberArrayRef"
    FUNCTIONCALL = "FunctionCall"
    TYPEMEMBER = "TypeMember"
    TYPEBOUNDPROCEDURE = "TypeBoundProcedure"
    TYPEDECLARATION = "TypeDeclaration"
    STRUCTUREDECLARATION = "StructureDeclaration"
    INTERFACEBLOCK = "InterfaceBlock"

SOURCE_AST_FIELD_REGISTRY = MappingProxyType({
    SourceSyntaxClass.ASTNODE: ('node_type', 'line', 'col', 'source_file', 'label'),
    SourceSyntaxClass.PROGRAM: ('node_type', 'line', 'col', 'source_file', 'label', 'name', 'body', 'contains'),
    SourceSyntaxClass.SUBROUTINE: ('node_type', 'line', 'col', 'source_file', 'label', 'name', 'params', 'body', 'contains', 'entries', 'alternate_returns', 'is_entry', 'result_name', 'is_elemental', 'is_pure', 'is_bind_c', 'bind_c_name', 'bind_c_name_expr', 'module_scope', 'body_pos'),
    SourceSyntaxClass.FUNCTION: ('node_type', 'line', 'col', 'source_file', 'label', 'name', 'params', 'body', 'contains', 'entries', 'return_type', 'return_kind', 'is_elemental', 'is_pure', 'is_bind_c', 'bind_c_name', 'bind_c_name_expr', 'result_name', 'module_scope'),
    SourceSyntaxClass.BLOCKDATA: ('node_type', 'line', 'col', 'source_file', 'label', 'name', 'body'),
    SourceSyntaxClass.MODULE: ('node_type', 'line', 'col', 'source_file', 'label', 'name', 'body', 'contains', 'private_default', 'private_names', 'public_names'),
    SourceSyntaxClass.SUBMODULE: ('node_type', 'line', 'col', 'source_file', 'label', 'name', 'ancestor_module', 'parent_submodule', 'body', 'contains', 'private_default', 'private_names', 'public_names'),
    SourceSyntaxClass.FORTRANTYPE: ('base', 'kind', 'length', 'length_specified', 'deferred', 'is_array', 'dimensions'),
    SourceSyntaxClass.SCALARTYPE: ('base', 'kind', 'length', 'length_specified', 'deferred', 'is_array', 'dimensions'),
    SourceSyntaxClass.CHARACTERTYPE: ('base', 'kind', 'length', 'length_specified', 'deferred', 'is_array', 'dimensions'),
    SourceSyntaxClass.ARRAYTYPE: ('base', 'kind', 'length', 'length_specified', 'deferred', 'is_array', 'dimensions', 'element_type'),
    SourceSyntaxClass.DERIVEDTYPE: ('base', 'kind', 'length', 'length_specified', 'deferred', 'is_array', 'dimensions', 'members'),
    SourceSyntaxClass.DECLARATION: ('node_type', 'line', 'col', 'source_file', 'label', 'var_type', 'kind', 'kind_name', 'kind_inquiry', 'kind_expr', 'length', 'length_name', 'length_inquiry', 'length_expr', 'length_deferred', 'length_specified', 'is_polymorphic', 'variables', 'attributes', 'common_name', 'dimension', 'implicit_rules', 'fortran_type'),
    SourceSyntaxClass.VARIABLEINFO: ('name', 'dimension', 'initial_value', 'char_len', 'fortran_type'),
    SourceSyntaxClass.ASSIGNMENT: ('node_type', 'line', 'col', 'source_file', 'label', 'target', 'value', 'is_assign_stmt'),
    SourceSyntaxClass.CPPDIRECTIVE: ('node_type', 'line', 'col', 'source_file', 'label', 'text'),
    SourceSyntaxClass.OMPDIRECTIVE: ('node_type', 'line', 'col', 'source_file', 'label', 'payload'),
    SourceSyntaxClass.POINTERASSIGNMENT: ('node_type', 'line', 'col', 'source_file', 'label', 'target', 'value'),
    SourceSyntaxClass.CALL: ('node_type', 'line', 'col', 'source_file', 'label', 'name', 'args', 'alternate_return_labels', 'is_intrinsic', 'keyword_args', 'called_via', 'paren_args', 'by_val_args'),
    SourceSyntaxClass.IFBLOCK: ('node_type', 'line', 'col', 'source_file', 'label', 'condition', 'then_body', 'else_if_blocks', 'else_body', 'endif_label', 'construct_name'),
    SourceSyntaxClass.BLOCKCONSTRUCT: ('node_type', 'line', 'col', 'source_file', 'label', 'name', 'body'),
    SourceSyntaxClass.ASSOCIATION: ('name', 'target', 'selector_parenthesized'),
    SourceSyntaxClass.ASSOCIATECONSTRUCT: ('node_type', 'line', 'col', 'source_file', 'label', 'name', 'associations', 'body', 'end_label'),
    SourceSyntaxClass.DOLOOP: ('node_type', 'line', 'col', 'source_file', 'label', 'var_name', 'start', 'end', 'step', 'body', 'stmt_label', 'is_do_while', 'while_condition', 'construct_name', 'concurrent_controls', 'concurrent_mask'),
    SourceSyntaxClass.GOTO: ('node_type', 'line', 'col', 'source_file', 'label', 'target_label', 'is_assigned', 'label_variable', 'allowed_labels'),
    SourceSyntaxClass.COMPUTEDGOTO: ('node_type', 'line', 'col', 'source_file', 'label', 'labels', 'expression'),
    SourceSyntaxClass.ARITHMETICIF: ('node_type', 'line', 'col', 'source_file', 'label', 'expression', 'neg_label', 'zero_label', 'pos_label'),
    SourceSyntaxClass.RETURN: ('node_type', 'line', 'col', 'source_file', 'label', 'alternate_index', 'alternate_var'),
    SourceSyntaxClass.STOP: ('node_type', 'line', 'col', 'source_file', 'label', 'message', 'code_expr', 'is_error_stop'),
    SourceSyntaxClass.IOSTATEMENT: ('node_type', 'line', 'col', 'source_file', 'label', 'io_type', 'unit', 'fmt', 'fmt_label', 'fmt_expr', 'io_list', 'internal_file', 'end_label', 'err_label', 'iostat_var', 'iomsg_var', 'eor_label', 'size_out_var', 'rec', 'pos', 'file', 'status', 'access', 'form', 'recl', 'blank', 'position', 'action', 'delim', 'sign', 'decimal', 'pad', 'advance', 'nml_group', 'exist_var', 'opened_var', 'name_var', 'named_var', 'sequential_var', 'direct_var', 'number_var', 'access_var', 'blank_var', 'recl_var', 'nextrec_var', 'formatted_var', 'form_var', 'pos_var', 'size_var', 'action_var', 'position_var', 'delim_var', 'pad_var', 'unformatted_var', 'stream_var', 'iolength_expr', 'newunit_var'),
    SourceSyntaxClass.FORMAT: ('node_type', 'line', 'col', 'source_file', 'label', 'format_string', 'items', '_string_lits'),
    SourceSyntaxClass.DATASTMT: ('node_type', 'line', 'col', 'source_file', 'label', 'targets', 'values', 'groups', 'target_groups', 'value_groups'),
    SourceSyntaxClass.SELECTCASE: ('node_type', 'line', 'col', 'source_file', 'label', 'expression', 'cases', 'default_body', 'end_label'),
    SourceSyntaxClass.SELECTTYPE: ('node_type', 'line', 'col', 'source_file', 'label', 'selector', 'name', 'branches', 'default_body', 'is_rank'),
    SourceSyntaxClass.WHERECONSTRUCT: ('node_type', 'line', 'col', 'source_file', 'label', 'mask_expr', 'body', 'elsewhere_body'),
    SourceSyntaxClass.FORALLCONSTRUCT: ('node_type', 'line', 'col', 'source_file', 'label', 'indices', 'mask', 'body'),
    SourceSyntaxClass.ALLOCATE: ('node_type', 'line', 'col', 'source_file', 'label', 'allocations', 'stat_var', 'source', 'mold', 'errmsg'),
    SourceSyntaxClass.DEALLOCATE: ('node_type', 'line', 'col', 'source_file', 'label', 'allocations', 'stat_var', 'errmsg'),
    SourceSyntaxClass.NULLIFYSTMT: ('node_type', 'line', 'col', 'source_file', 'label', 'targets'),
    SourceSyntaxClass.ARRAYCONSTRUCTOR: ('node_type', 'line', 'col', 'source_file', 'label', 'values', 'type_spec'),
    SourceSyntaxClass.IMPLIEDDO: ('node_type', 'line', 'col', 'source_file', 'label', 'body', 'var', 'start', 'end', 'step'),
    SourceSyntaxClass.USESTMT: ('node_type', 'line', 'col', 'source_file', 'label', 'module_name', 'only_flag', 'rename_pairs', 'module_nature'),
    SourceSyntaxClass.ACCESSIBILITYSTMT: ('node_type', 'line', 'col', 'source_file', 'label', 'access', 'names'),
    SourceSyntaxClass.IMPORTSTMT: ('node_type', 'line', 'col', 'source_file', 'label', 'mode', 'names'),
    SourceSyntaxClass.BINARYOP: ('node_type', 'line', 'col', 'source_file', 'label', 'op', 'left', 'right'),
    SourceSyntaxClass.UNARYOP: ('node_type', 'line', 'col', 'source_file', 'label', 'op', 'operand'),
    SourceSyntaxClass.LITERAL: ('node_type', 'line', 'col', 'source_file', 'label', 'value', 'lit_type', 'raw', 'kind', 'kind_name'),
    SourceSyntaxClass.IDENTIFIER: ('node_type', 'line', 'col', 'source_file', 'label', 'name'),
    SourceSyntaxClass.ARRAYREF: ('node_type', 'line', 'col', 'source_file', 'label', 'name', 'indices'),
    SourceSyntaxClass.SUBSTRINGREF: ('node_type', 'line', 'col', 'source_file', 'label', 'target', 'start', 'end'),
    SourceSyntaxClass.MEMBERACCESS: ('node_type', 'line', 'col', 'source_file', 'label', 'target', 'member'),
    SourceSyntaxClass.FUNCTIONCALL: ('node_type', 'line', 'col', 'source_file', 'label', 'name', 'args', 'is_intrinsic', 'keyword_args', 'paren_args'),
    SourceSyntaxClass.TYPEMEMBER: ('name', 'var_type', 'kind', 'kind_name', 'char_len', 'length_name', 'length_inquiry', 'length_expr', 'dimension', 'initial_value', 'is_pointer', 'is_allocatable', 'is_polymorphic', 'nopass', 'pass_arg'),
    SourceSyntaxClass.TYPEBOUNDPROCEDURE: ('name', 'target', 'nopass', 'pass_arg', 'generics', 'deferred', 'non_overridable', 'iface', 'is_final'),
    SourceSyntaxClass.TYPEDECLARATION: ('node_type', 'line', 'col', 'source_file', 'label', 'name', 'members', 'is_sequence', 'bindings', 'finals', 'extends', 'access'),
    SourceSyntaxClass.STRUCTUREDECLARATION: ('node_type', 'line', 'col', 'source_file', 'label', 'name', 'members'),
    SourceSyntaxClass.INTERFACEBLOCK: ('node_type', 'line', 'col', 'source_file', 'label', 'name', 'is_abstract', 'procedures', 'module_procedures', 'bind_c_names', 'proc_return_types', 'proc_result_names', 'proc_param_types', 'proc_param_ranks', 'proc_param_lengths', 'proc_param_dims', 'bind_c_params', 'bind_c_result', 'uses', 'proc_params', 'bind_c_name_exprs', 'nested'),
})

# The parser currently publishes two syntax-bearing dynamic payloads: a
# construct name on EXIT/CYCLE base nodes, and unmodeled I/O specifiers kept
# as an ordered source-keyed map. Every other dynamic AST attribute is an
# unregistered schema error.
SOURCE_AST_DYNAMIC_FIELD_REGISTRY = MappingProxyType({
    SourceSyntaxClass.ASTNODE: ("loop_name",),
    SourceSyntaxClass.IOSTATEMENT: ("dynamic_specifiers",),
    SourceSyntaxClass.LITERAL: ("parenthesized",),
    SourceSyntaxClass.BINARYOP: ("parenthesized",),
    SourceSyntaxClass.MEMBERACCESS: ("parenthesized",),
})

# SourceProgram is a syntax projection of the parser AST, not a second copy of
# the parser's position-index sidecars.  The raw AST registry above remains the
# mechanical inventory; these schemas describe the closed source graph.
_NATIVE_SOURCE_NODE_FIELDS = {
    SourceSyntaxClass.DATAREPEATCOUNT: ("count_name", "value"),
    SourceSyntaxClass.EQUIVALENCE: ("groups",),
    SourceSyntaxClass.POINTERSTMT: ("pairs",),
    SourceSyntaxClass.LITERAL: ("value", "lit_type", "kind_syntax"),
    SourceSyntaxClass.IDENTIFIER: ("name",),
    SourceSyntaxClass.BINARYOP: ("op", "left", "right"),
    SourceSyntaxClass.UNARYOP: ("op", "operand"),
    SourceSyntaxClass.FUNCTIONCALL: ("name", "actuals"),
    SourceSyntaxClass.MEMBERACCESS: ("target", "member"),
    SourceSyntaxClass.ARRAYREF: ("name", "indices"),
    SourceSyntaxClass.SUBSTRINGREF: ("target", "start", "end"),
    SourceSyntaxClass.ARRAYCONSTRUCTOR: ("values", "type_spec"),
    SourceSyntaxClass.IMPLIEDDO: ("body", "var", "start", "end", "step"),
    SourceSyntaxClass.MEMBERARRAYREF: (
        "target", "member", "indices", "keyword_args"),
}

SOURCE_PROGRAM_NODE_FIELD_REGISTRY = MappingProxyType({
    **{syntax_class: tuple(
        "actuals" if syntax_class in (SourceSyntaxClass.CALL,
                                      SourceSyntaxClass.FUNCTIONCALL)
        and field_name == "args" else field_name
        for field_name in field_names
        if not (syntax_class in (SourceSyntaxClass.PROGRAM,
                                 SourceSyntaxClass.SUBROUTINE,
                                 SourceSyntaxClass.FUNCTION,
                                 SourceSyntaxClass.BLOCKDATA,
                                 SourceSyntaxClass.MODULE,
                                 SourceSyntaxClass.SUBMODULE)
                and field_name == "contains")
        # `alternate_returns` is a parser count derived from the source dummy
        # list. The list's typed slots (including guarded `*` slots) are the
        # unique source-syntax authority.
        and not (syntax_class is SourceSyntaxClass.SUBROUTINE
                 and field_name == "alternate_returns")
        and not (syntax_class in (SourceSyntaxClass.CALL,
                                  SourceSyntaxClass.FUNCTIONCALL)
                 and field_name in ("keyword_args", "paren_args", "by_val_args"))
    )
       for syntax_class, field_names in SOURCE_AST_FIELD_REGISTRY.items()},
    **_NATIVE_SOURCE_NODE_FIELDS,
})

class SourceNodeKind(Enum):
    PROGRAM_UNIT = "program_unit"
    DECLARATION = "declaration"
    STATEMENT = "statement"
    CONSTRUCT = "construct"
    EXPRESSION = "expression"
    DESIGNATOR = "designator"
    TYPE_SPECIFICATION = "type_specification"
    INTERFACE_BLOCK = "interface_block"
    USE_STATEMENT = "use_statement"
    IO_STATEMENT = "io_statement"
    DIRECTIVE = "directive"


class SourceFieldName(Enum):
    HEADER = "header"
    SPECIFICATION = "specification"
    EXECUTION = "execution"
    CONTAINED_UNITS = "contained_units"
    END_STATEMENT = "end_statement"
    TYPE_SPEC = "type_spec"
    ATTRIBUTES = "attributes"
    ENTITIES = "entities"
    DIMENSION = "dimension"
    INITIALIZER = "initializer"
    LABEL = "label"
    STATEMENT_KIND = "statement_kind"
    OPERANDS = "operands"
    CONTROL = "control"
    CONSTRUCT_KIND = "construct_kind"
    SELECTOR = "selector"
    BRANCHES = "branches"
    EXPRESSION_KIND = "expression_kind"
    OPERATOR = "operator"
    LITERAL = "literal"
    DESIGNATOR = "designator"
    BASE_NAME = "base_name"
    COMPONENTS = "components"
    SUBSCRIPTS = "subscripts"
    SUBSTRING = "substring"
    CATEGORY = "category"
    KIND_VALUE = "kind_value"
    KIND_NAME = "kind_name"
    KIND_SELECTOR = "kind_selector"
    RETURN_KIND_SELECTOR = "return_kind_selector"
    RETURN_LENGTH_SELECTOR = "return_length_selector"
    PROC_RETURN_KIND_SELECTORS = "proc_return_kind_selectors"
    LENGTH_SELECTOR = "length_selector"
    DERIVED_NAME = "derived_name"
    TYPE_PARAMETERS = "type_parameters"
    POLYMORPHIC = "polymorphic"
    PROCEDURES = "procedures"
    MODULE_NAME = "module_name"
    ONLY = "only"
    ITEMS = "items"
    IO_KIND = "io_kind"
    CONTROLS = "controls"
    TOKENS = "tokens"
    CONDITION = "condition"
    MACRO_EPOCH = "macro_epoch"
    ACTUALS = "actuals"
    UNIT_BODY = "unit_body"


@dataclass(frozen=True, slots=True)
class NoActualKeyword:
    """An actual argument written without a keyword."""

    def __new__(cls) -> "NoActualKeyword":
        return _NO_ACTUAL_KEYWORD if cls is NoActualKeyword else object.__new__(cls)


_NO_ACTUAL_KEYWORD = object.__new__(NoActualKeyword)


@dataclass(frozen=True, slots=True)
class ActualKeywordToken:
    spelling: str
    origin: OriginID


ActualKeyword = NoActualKeyword | ActualKeywordToken


@dataclass(frozen=True, slots=True)
class ExpressionActual:
    expression_node: NodeID


@dataclass(frozen=True, slots=True)
class PercentValueActual:
    """Legacy %VAL wrapper; its expression remains a separate child node."""
    expression_node: NodeID
    introducer_origin: OriginID


@dataclass(frozen=True, slots=True)
class GuardedExpressionActual:
    """A single argument whose expression differs across guarded source arms."""
    choice: SourceChoice


SourceActualValue = ExpressionActual | PercentValueActual | GuardedExpressionActual


@dataclass(frozen=True, slots=True)
class SourceActual:
    actual_id: NodeID
    source_ordinal: int
    keyword: ActualKeyword
    value: SourceActualValue
    parenthesized: bool

    def __reduce__(self) -> tuple[type[SourceActual], tuple[Any, ...]]:
        return (
            type(self),
            (self.actual_id, self.source_ordinal, self.keyword, self.value, self.parenthesized),
        )


class SourceUnitBodyPhase(Enum):
    SPECIFICATION = "specification"
    EXECUTION = "execution"
    CONTAINED_UNIT = "contained_unit"
    SOURCE_DIRECTIVE = "source_directive"
    GUARDED = "guarded"


@dataclass(frozen=True, slots=True)
class SourceUnitBodyAlternativePhase:
    guard: GuardID
    item_phases: tuple[SourceUnitBodyPhase, ...]


@dataclass(frozen=True, slots=True)
class SourceUnitBodyItem:
    phase: SourceUnitBodyPhase
    child: "SourceRootItem"
    alternative_phases: tuple[SourceUnitBodyAlternativePhase, ...] = ()

    def __reduce__(self) -> tuple[type[SourceUnitBodyItem], tuple[Any, ...]]:
        return (type(self), (self.phase, self.child, self.alternative_phases))


@dataclass(frozen=True, slots=True)
class SourceUnitBodySyntax:
    specification_items: tuple["SourceRootItem", ...]
    execution_items: tuple["SourceRootItem", ...]
    contained_units: tuple["SourceRootItem", ...]
    source_directives: tuple["SourceRootItem", ...]
    source_order: tuple[SourceUnitBodyItem, ...]

    def __reduce__(self) -> tuple[type[SourceUnitBodySyntax], tuple[Any, ...]]:
        return (
            type(self),
            (
                self.specification_items,
                self.execution_items,
                self.contained_units,
                self.source_directives,
                self.source_order,
            ),
        )


def _make_source_token(
    spelling: str,
    origin: OriginID,
    macro_epoch: MacroEpochID,
    contributing_origins: tuple[OriginID, ...] = (),
) -> "SourceToken":
    return SourceToken(
        sys.intern(spelling) if type(spelling) is str else spelling,
        origin,
        macro_epoch,
        contributing_origins,
    )


@dataclass(frozen=True, slots=True)
class SourceToken(_CachedHash):
    spelling: str
    origin: OriginID
    macro_epoch: MacroEpochID
    contributing_origins: tuple[OriginID, ...] = ()
    __hash__ = _CachedHash.__hash__

    def __post_init__(self) -> None:
        object.__setattr__(self, "_h", _HASH_UNSET)
        if type(self.spelling) is str:
            interned = sys.intern(self.spelling)
            if interned is not self.spelling:
                object.__setattr__(self, "spelling", interned)

    def _compute_hash(self) -> int:
        return hash((self.spelling, self.origin, self.macro_epoch, self.contributing_origins))

    def __reduce__(self) -> tuple[Any, tuple[Any, ...]]:
        return (
            _make_source_token,
            (self.spelling, self.origin, self.macro_epoch, self.contributing_origins),
        )


@dataclass(frozen=True, slots=True)
class SourceTokenSlice:
    """An exact half-open character span in an original normalized token."""

    token: SourceToken
    start: int
    end: int

    def __post_init__(self) -> None:
        if type(self.token) is not SourceToken:
            raise TypeError("source token slice requires an original SourceToken")
        if type(self.start) is not int or type(self.end) is not int:
            raise TypeError("source token slice offsets must be integers")
        if self.start < 0 or self.end <= self.start or self.end > len(self.token.spelling):
            raise ValueError("source token slice is outside its original token")

    @property
    def spelling(self) -> str:
        return self.token.spelling[self.start:self.end]

    def __reduce__(self) -> tuple[type[SourceTokenSlice], tuple[Any, ...]]:
        return (type(self), (self.token, self.start, self.end))


@dataclass(frozen=True, slots=True)
class SourceNameSyntax:
    """A name spelling tied to its exact original token character spans."""

    spelling: str
    source_slices: tuple[SourceTokenSlice, ...]

    def __post_init__(self) -> None:
        if type(self.spelling) is not str or not self.spelling:
            raise ValueError("source name spelling must be a non-empty string")
        if type(self.source_slices) is not tuple or not self.source_slices or any(
                type(part) is not SourceTokenSlice for part in self.source_slices):
            raise TypeError("source name requires immutable exact token slices")
        if _source_slice_spelling(self.source_slices) != self.spelling:
            raise ValueError("source name slices do not spell the retained name")

    def __reduce__(self) -> tuple[type[SourceNameSyntax], tuple[Any, ...]]:
        return (type(self), (self.spelling, self.source_slices))


class SourceLiteralKindSite(Enum):
    NONE = "none"
    SUFFIX = "suffix"
    CHARACTER_PREFIX = "character_prefix"


class SourceLiteralKindForm(Enum):
    NONE = "none"
    NUMERIC = "numeric"
    NAMED = "named"


@dataclass(frozen=True, slots=True)
class SourceLiteralKindSyntax:
    """Literal KIND source form, preserving exact spelling and source guard.

    `source_slices` cover the complete written kind component, including its
    separating underscore. `name` retains the exact name subspan for named
    forms. No resolved integer kind or literal value is copied here.
    """

    site: SourceLiteralKindSite
    form: SourceLiteralKindForm
    spelling: str
    source_slices: tuple[SourceTokenSlice, ...]
    name: SourceNameSyntax | NoSourceValue
    source_guard: GuardID

    def __post_init__(self) -> None:
        if type(self.site) is not SourceLiteralKindSite:
            raise TypeError("literal kind site must be registered")
        if type(self.form) is not SourceLiteralKindForm:
            raise TypeError("literal kind form must be registered")
        if type(self.spelling) is not str:
            raise TypeError("literal kind spelling must be a string")
        if type(self.source_slices) is not tuple or any(
                type(part) is not SourceTokenSlice for part in self.source_slices):
            raise TypeError("literal kind requires immutable exact token slices")
        if type(self.source_guard) is not GuardID:
            raise TypeError("literal kind syntax requires its inherited source guard")

        if self.site is SourceLiteralKindSite.NONE:
            if (self.form is not SourceLiteralKindForm.NONE or self.spelling
                    or self.source_slices or type(self.name) is not NoSourceValue):
                raise ValueError("absent literal kind cannot retain a written component")
            return

        if self.site is SourceLiteralKindSite.SUFFIX:
            if not self.spelling.startswith("_"):
                raise ValueError("literal KIND suffix must include its leading underscore")
        elif not self.spelling.endswith("_"):
            raise ValueError("character KIND prefix must include its trailing underscore")
        if (not self.source_slices
                or _source_slice_spelling(self.source_slices) != self.spelling):
            raise ValueError("literal kind slices do not spell the written component")

        if self.form is SourceLiteralKindForm.NUMERIC:
            digits = (self.spelling[1:] if self.site is SourceLiteralKindSite.SUFFIX
                      else self.spelling[:-1])
            if (not digits or any(digit not in "0123456789" for digit in digits)
                    or type(self.name) is not NoSourceValue):
                raise ValueError("numeric literal kind must contain only digits")
            return
        if self.form is not SourceLiteralKindForm.NAMED:
            raise ValueError("written literal kind must be numeric or named")
        if type(self.name) is not SourceNameSyntax:
            raise TypeError("named literal kind requires source name syntax")
        if self.site is SourceLiteralKindSite.SUFFIX:
            expected_slices = _source_slice_after(self.source_slices, 1)
            expected_name = self.spelling[1:]
        else:
            expected_slices = _source_slice_before(self.source_slices, 1)
            expected_name = self.spelling[:-1]
        if self.name.spelling != expected_name or self.name.source_slices != expected_slices:
            raise ValueError("named literal kind does not match its exact source subspan")


class SourceTypeSelectorKind(Enum):
    TYPE_KIND = "type_kind"
    CHARACTER_LENGTH = "character_length"
    LENGTH_VALUE = "length_value"
    PAREN_LENGTH = "paren_length"
    STAR_LENGTH = "star_length"


@dataclass(frozen=True, slots=True)
class SourceTypeSelectorSyntax:
    """Written declaration selector with exact token spans and native value."""

    selector: SourceTypeSelectorKind
    source_slices: tuple[SourceTokenSlice, ...]
    syntax: "SourceSyntaxValue"
    expression: "SourceSyntaxValue"
    source_guard: GuardID

    def __post_init__(self) -> None:
        if type(self.selector) is not SourceTypeSelectorKind:
            raise TypeError("type selector kind must be registered")
        if type(self.source_slices) is not tuple or not self.source_slices or any(
                type(part) is not SourceTokenSlice for part in self.source_slices):
            raise TypeError("type selector requires exact immutable source token slices")
        if type(self.source_guard) is not GuardID:
            raise TypeError("type selector syntax requires its inherited source guard")
        if not isinstance(self.syntax, (
                SourceChild, SourceScalarValue, SourceSequenceValue,
                SourceMappingValue, SourceChoice, SourceFieldValueChoice,
                SourceToken, SourceTokenSlice, SourceNameSyntax,
                SourceLiteralKindSyntax, SourceTypeSelectorSyntax,
                SourceTypeSelectorSiteSyntax, NoSourceValue, SourceActual,
                SourceDummyArgument, SourceGuardedOrdinal)):
            raise TypeError("type selector syntax is not a registered source value")
        if not isinstance(self.expression, (
                SourceChild, SourceScalarValue, SourceSequenceValue,
                SourceMappingValue, SourceChoice, SourceFieldValueChoice,
                SourceToken, SourceTokenSlice, SourceNameSyntax,
                SourceLiteralKindSyntax, SourceTypeSelectorSyntax,
                NoSourceValue, SourceActual, SourceDummyArgument,
                SourceGuardedOrdinal)):
            raise TypeError("type selector expression is not a registered source value")


@dataclass(frozen=True, slots=True)
class SourceTypeSelectorSiteSyntax:
    """Interface selector owned by the exact procedure-name token lineage."""

    site_anchor: SourceNameSyntax
    selector: SourceTypeSelectorSyntax

    def __post_init__(self) -> None:
        if type(self.site_anchor) is not SourceNameSyntax:
            raise TypeError("interface selector site requires exact source name syntax")
        if type(self.selector) is not SourceTypeSelectorSyntax:
            raise TypeError("interface selector site requires typed selector syntax")


@dataclass(frozen=True, slots=True)
class SourceChild:
    node_id: NodeID

    def __reduce__(self) -> tuple[type[SourceChild], tuple[Any, ...]]:
        return (type(self), (self.node_id,))


@dataclass(frozen=True, slots=True)
class NoSourceDiagnostic:
    """The source alternative parsed without a diagnostic."""

    def __new__(cls) -> "NoSourceDiagnostic":
        return _NO_SOURCE_DIAGNOSTIC if cls is NoSourceDiagnostic else object.__new__(cls)


_NO_SOURCE_DIAGNOSTIC = object.__new__(NoSourceDiagnostic)


@dataclass(frozen=True, slots=True)
class SourceSyntaxDiagnostic:
    """A parser diagnostic retained at its exact source origin."""
    origin: OriginID
    message: str


SourceDiagnostic = NoSourceDiagnostic | SourceSyntaxDiagnostic


@dataclass(frozen=True, slots=True)
class SourceAlternative:
    arm_id: SourceAlternativeID
    guard: GuardID
    items: tuple[SourceItem, ...]
    diagnostic: SourceDiagnostic = NoSourceDiagnostic()

    def __reduce__(self) -> tuple[type[SourceAlternative], tuple[Any, ...]]:
        return (type(self), (self.arm_id, self.guard, self.items, self.diagnostic))


@dataclass(frozen=True, slots=True)
class SourceChoice:
    alternatives: tuple[SourceAlternative, ...]
    continuation_key: tuple[str | int, ...]
    source_guard: GuardID

    def __reduce__(self) -> tuple[type[SourceChoice], tuple[Any, ...]]:
        return (type(self), (self.alternatives, self.continuation_key, self.source_guard))


SourceItem = SourceToken | SourceChild | SourceChoice


_SCALAR_VALUE_INTERN: dict[tuple[type, Any], "SourceScalarValue"] = {}
_SCALAR_VALUE_INTERN_LIMIT = 50_000


def _scalar_intern_key(value: str | int | float | bool) -> tuple[type, Any] | None:
    vt = type(value)
    if vt is bool:
        return (bool, value)
    if vt is int:
        if -16 <= value <= 256:  # type: ignore[operator]
            return (int, value)
        return None
    if vt is str:
        if len(value) <= 32:  # type: ignore[arg-type]
            return (str, value)
        return None
    return None


def intern_source_scalar_value(value: str | int | float | bool) -> "SourceScalarValue":
    key = _scalar_intern_key(value)
    if key is not None:
        cached = _SCALAR_VALUE_INTERN.get(key)
        if cached is not None:
            return cached
        if type(value) is str:
            value = sys.intern(value)
            key = (str, value)
        obj = SourceScalarValue(value)
        if len(_SCALAR_VALUE_INTERN) >= _SCALAR_VALUE_INTERN_LIMIT:
            _SCALAR_VALUE_INTERN.clear()
        _SCALAR_VALUE_INTERN[key] = obj
        return obj
    return SourceScalarValue(value)


@dataclass(frozen=True, slots=True)
class SourceScalarValue:
    value: str | int | float | bool

    def __post_init__(self) -> None:
        key = _scalar_intern_key(self.value)
        if key is not None:
            if type(self.value) is str:
                interned = sys.intern(self.value)
                if interned is not self.value:
                    object.__setattr__(self, "value", interned)
                key = (str, interned)
            if key not in _SCALAR_VALUE_INTERN:
                if len(_SCALAR_VALUE_INTERN) >= _SCALAR_VALUE_INTERN_LIMIT:
                    _SCALAR_VALUE_INTERN.clear()
                _SCALAR_VALUE_INTERN[key] = self

    def __reduce__(self) -> tuple[Any, tuple[Any, ...]]:
        return (intern_source_scalar_value, (self.value,))


_EMPTY_SOURCE_SEQUENCE_VALUE: "SourceSequenceValue | None" = None


def _make_source_sequence_value(
    items: tuple["SourceSyntaxValue", ...],
) -> "SourceSequenceValue":
    if not items and _EMPTY_SOURCE_SEQUENCE_VALUE is not None:
        return _EMPTY_SOURCE_SEQUENCE_VALUE
    return SourceSequenceValue(items)


@dataclass(frozen=True, slots=True)
class SourceSequenceValue:
    items: tuple["SourceSyntaxValue", ...]

    def __reduce__(self) -> tuple[Any, tuple[Any, ...]]:
        return (_make_source_sequence_value, (self.items,))


_EMPTY_SOURCE_SEQUENCE_VALUE = SourceSequenceValue(())


@dataclass(frozen=True, slots=True)
class SourceGuardedOrdinalTerm:
    source_choice_key: tuple[str | int, ...]
    guard: GuardID
    increment: int


@dataclass(frozen=True, slots=True)
class SourceGuardedOrdinal:
    """Additive piecewise ordinal without enumerating independent choices."""
    base: int
    increments: tuple[SourceGuardedOrdinalTerm, ...]


@dataclass(frozen=True, slots=True)
class SourceMappingEntry:
    key: str
    value: "SourceSyntaxValue"


@dataclass(frozen=True, slots=True)
class SourceMappingValue:
    entries: tuple[SourceMappingEntry, ...]


@dataclass(frozen=True, slots=True)
class SourceDummyArgument:
    """A parsed dummy slot with its exact source token identity."""
    node_id: NodeID
    value: SourceMappingValue
    source_tokens: tuple[SourceToken, ...]
    source_guard: GuardID


@dataclass(frozen=True, slots=True)
class SourceFieldValueAlternative:
    """One guarded value arm inside a SourceNode field.

    Unlike ``SourceAlternative``, this record owns scalar/mapping/sequence
    syntax values rather than child syntax nodes.  The source token run is
    retained so a field value choice does not lose source identity when the
    parser has already reduced a dummy argument to a mapping value.
    """
    arm_id: SourceAlternativeID
    guard: GuardID
    origin: OriginID
    source_tokens: tuple[SourceToken, ...]
    value: "SourceSyntaxValue"
    diagnostic: SourceDiagnostic = NoSourceDiagnostic()

    def __reduce__(self) -> tuple[type[SourceFieldValueAlternative], tuple[Any, ...]]:
        return (
            type(self),
            (self.arm_id, self.guard, self.origin, self.source_tokens, self.value, self.diagnostic),
        )


def source_field_value_choice_path(
    continuation_key: tuple[str | int, ...], source_guard: GuardID,
) -> tuple[str | int, ...]:
    """Return a stable identity path for one guard-local choice projection."""
    guard_digest = hashlib.sha256(
        source_guard.digest.encode("utf-8")
    ).hexdigest()
    return ("source-field-value-choice", *continuation_key,
            "source-guard", guard_digest)


def source_dummy_argument_path(
    ordinal: int, source_guard: GuardID,
) -> tuple[str | int, ...]:
    guard_digest = hashlib.sha256(
        source_guard.digest.encode("utf-8")
    ).hexdigest()
    return ("dummy-argument", ordinal, "source-guard", guard_digest)


@dataclass(frozen=True, slots=True)
class SourceFieldValueChoice:
    """Closed guarded alternative for a non-child SourceNode field value."""
    node_id: NodeID
    origin: OriginID
    continuation_key: tuple[str | int, ...]
    source_guard: GuardID
    alternatives: tuple[SourceFieldValueAlternative, ...]

    def __reduce__(self) -> tuple[type[SourceFieldValueChoice], tuple[Any, ...]]:
        return (
            type(self),
            (self.node_id, self.origin, self.continuation_key, self.source_guard, self.alternatives),
        )


@dataclass(frozen=True, slots=True)
class NoSourceValue:
    """Explicitly absent optional syntax payload."""

    def __new__(cls) -> "NoSourceValue":
        return _NO_SOURCE_VALUE if cls is NoSourceValue else object.__new__(cls)


_NO_SOURCE_VALUE = object.__new__(NoSourceValue)


@dataclass(frozen=True, slots=True)
class SourceTypeParameterKeywordSyntax:
    """The name and equals token written together on a type parameter."""

    name: SourceNameSyntax
    equals: SourceTokenSlice

    def __post_init__(self) -> None:
        if type(self.name) is not SourceNameSyntax:
            raise TypeError("type parameter keyword requires source name syntax")
        if type(self.equals) is not SourceTokenSlice or self.equals.spelling != "=":
            raise ValueError("type parameter keyword requires its source equals token")


@dataclass(frozen=True, slots=True)
class SourceTypeParameterMarkerSyntax:
    """An asterisk or colon retained with its array-constructor diagnostic."""

    token: SourceTokenSlice
    diagnostic: SourceSyntaxDiagnostic

    def __post_init__(self) -> None:
        if type(self.token) is not SourceTokenSlice or self.token.spelling not in ("*", ":"):
            raise ValueError("type parameter marker must retain an asterisk or colon token")
        if (type(self.diagnostic) is not SourceSyntaxDiagnostic
                or self.diagnostic.origin != self.token.token.origin):
            raise ValueError("type parameter marker diagnostic must identify its source token")


@dataclass(frozen=True, slots=True)
class SourceTypeParameterSyntax:
    """One source-scoped type parameter and its guarded written value."""

    node_id: NodeID
    keyword_clause: SourceTypeParameterKeywordSyntax | SourceFieldValueChoice | NoSourceValue
    value: SourceChild | SourceChoice | SourceFieldValueChoice | SourceTypeParameterMarkerSyntax
    source_guard: GuardID

    def __post_init__(self) -> None:
        if type(self.node_id) is not NodeID or type(self.source_guard) is not GuardID:
            raise TypeError("type parameter requires source-scoped identity and guard")
        if type(self.keyword_clause) not in (
                SourceTypeParameterKeywordSyntax, SourceFieldValueChoice, NoSourceValue):
            raise TypeError("type parameter keyword clause must retain source syntax")
        if type(self.value) not in (
                SourceChild, SourceChoice, SourceFieldValueChoice, SourceTypeParameterMarkerSyntax):
            raise TypeError("type parameter value must retain its source syntax")


def _source_slice_spelling(slices: tuple[SourceTokenSlice, ...]) -> str:
    return "".join(part.spelling for part in slices)


def _source_slice_after(
    slices: tuple[SourceTokenSlice, ...], count: int,
) -> tuple[SourceTokenSlice, ...]:
    result: list[SourceTokenSlice] = []
    remaining = count
    for part in slices:
        width = part.end - part.start
        if remaining >= width:
            remaining -= width
            continue
        start = part.start + remaining
        remaining = 0
        result.append(SourceTokenSlice(part.token, start, part.end))
    if remaining:
        raise ValueError("source slice component is shorter than its delimiter")
    return tuple(result)


def _source_slice_before(
    slices: tuple[SourceTokenSlice, ...], count: int,
) -> tuple[SourceTokenSlice, ...]:
    total = sum(part.end - part.start for part in slices)
    if count > total:
        raise ValueError("source slice component is shorter than its delimiter")
    return _source_slice_prefix(slices, total - count)


def _source_slice_prefix(
    slices: tuple[SourceTokenSlice, ...], count: int,
) -> tuple[SourceTokenSlice, ...]:
    result: list[SourceTokenSlice] = []
    remaining = count
    for part in slices:
        if remaining <= 0:
            break
        width = min(part.end - part.start, remaining)
        result.append(SourceTokenSlice(part.token, part.start, part.start + width))
        remaining -= width
    if remaining:
        raise ValueError("source slice component is shorter than its delimiter")
    return tuple(result)


SourceSyntaxValue = (
    SourceToken | SourceChild | SourceChoice | SourceScalarValue
    | SourceSequenceValue | SourceMappingValue | NoSourceValue
    | SourceActual | SourceUnitBodySyntax | SourceFieldValueChoice
    | SourceDummyArgument | SourceGuardedOrdinal | SourceNameSyntax
    | SourceLiteralKindSyntax | SourceTypeSelectorSyntax | SourceTokenSlice
    | SourceTypeSelectorSiteSyntax | SourceTypeParameterSyntax
    | SourceTypeParameterKeywordSyntax | SourceTypeParameterMarkerSyntax
)

SourceRootItem = SourceChild | SourceChoice


_FIELD_KEY_INTERN: dict[str, tuple[str]] = {}
_SOURCE_FIELD_INTERN: dict[tuple[Any, ...], "SourceField"] = {}
_SOURCE_FIELD_INTERN_LIMIT = 50_000


def _intern_field_key(field_key: tuple[str | int, ...]) -> tuple[str | int, ...]:
    if len(field_key) == 1 and type(field_key[0]) is str:
        k0 = field_key[0]
        cached = _FIELD_KEY_INTERN.get(k0)
        if cached is not None:
            return cached
        s = sys.intern(k0)
        tup = (s,)
        _FIELD_KEY_INTERN[s] = tup
        return tup
    return field_key


def _source_field_intern_key(
    field_key: tuple[str | int, ...],
    name: SourceFieldName,
    items: tuple[SourceSyntaxValue, ...],
) -> tuple[Any, ...] | None:
    if len(field_key) != 1 or type(field_key[0]) is not str:
        return None
    if not items:
        return (field_key[0], name, "empty")
    if len(items) == 1:
        it0 = items[0]
        if isinstance(it0, NoSourceValue):
            return (field_key[0], name, "none")
        if isinstance(it0, SourceSequenceValue) and not it0.items:
            return (field_key[0], name, "empty_seq")
        if isinstance(it0, SourceScalarValue):
            skey = _scalar_intern_key(it0.value)
            if skey is not None:
                return (field_key[0], name, "scalar", skey)
    return None


def intern_source_field(
    field_key: tuple[str | int, ...],
    name: SourceFieldName,
    items: tuple[SourceSyntaxValue, ...],
) -> "SourceField":
    fk = _intern_field_key(field_key)
    ikey = _source_field_intern_key(fk, name, items)
    if ikey is not None:
        cached = _SOURCE_FIELD_INTERN.get(ikey)
        if cached is not None:
            return cached
        obj = SourceField(fk, name, items)
        if len(_SOURCE_FIELD_INTERN) >= _SOURCE_FIELD_INTERN_LIMIT:
            _SOURCE_FIELD_INTERN.clear()
        _SOURCE_FIELD_INTERN[ikey] = obj
        return obj
    return SourceField(fk, name, items)


@dataclass(frozen=True, slots=True)
class SourceField:
    field_key: tuple[str | int, ...]
    name: SourceFieldName
    items: tuple[SourceSyntaxValue, ...]

    def __post_init__(self) -> None:
        fk = _intern_field_key(self.field_key)
        if fk is not self.field_key:
            object.__setattr__(self, "field_key", fk)
        ikey = _source_field_intern_key(fk, self.name, self.items)
        if ikey is not None and ikey not in _SOURCE_FIELD_INTERN:
            if len(_SOURCE_FIELD_INTERN) >= _SOURCE_FIELD_INTERN_LIMIT:
                _SOURCE_FIELD_INTERN.clear()
            _SOURCE_FIELD_INTERN[ikey] = self

    def __reduce__(self) -> tuple[Any, tuple[Any, ...]]:
        return (intern_source_field, (self.field_key, self.name, self.items))


@dataclass(frozen=True, slots=True)
class SourceNode:
    node_id: NodeID
    kind: SourceNodeKind
    origin: OriginID
    source_guard: GuardID
    fields: tuple[SourceField, ...]
    syntax_class: SourceSyntaxClass = SourceSyntaxClass.GENERIC

    def __reduce__(self) -> tuple[type[SourceNode], tuple[Any, ...]]:
        return (
            type(self),
            (self.node_id, self.kind, self.origin, self.source_guard, self.fields, self.syntax_class),
        )


@dataclass(frozen=True, slots=True)
class SourceTextEvent:
    tokens: tuple[SourceToken, ...]

    def __reduce__(self) -> tuple[type[SourceTextEvent], tuple[Any, ...]]:
        return (type(self), (self.tokens,))


@dataclass(frozen=True, slots=True)
class SourceConditionalArmEvent:
    arm_id: ArmID
    kind: ConditionalArmKind
    condition_tokens: tuple[SourceToken, ...]


@dataclass(frozen=True, slots=True)
class SourceConditionalEndEvent:
    conditional_origin: OriginID


@dataclass(frozen=True, slots=True)
class SourceMacroDefineEvent:
    name: str
    form: MacroForm
    parameters: tuple[SourceToken, ...]
    replacement: tuple[SourceToken, ...]


@dataclass(frozen=True, slots=True)
class SourceMacroUndefEvent:
    name: str


@dataclass(frozen=True, slots=True)
class SourceMacroEnvironmentEvent:
    candidates: tuple[ExternalMacroCandidate, ...]
    candidate_universe_complete: bool = False
    candidate_sets: tuple[ExternalMacroCandidateSet, ...] = ()

    def __post_init__(self) -> None:
        sets = {candidate_set.candidate_set_id: candidate_set
                for candidate_set in self.candidate_sets}
        if len(sets) != len(self.candidate_sets):
            raise ValueError("duplicate external macro candidate-set identity")
        if any(candidate_set.candidate_universe_complete
               != self.candidate_universe_complete
               for candidate_set in self.candidate_sets):
            raise ValueError("candidate-set completeness disagrees with its environment")
        for candidate in self.candidates:
            candidate_set = sets.get(candidate.candidate_set_id)
            if candidate_set is None:
                raise ValueError("macro candidate has no candidate-set record")
            if (candidate.selector_guard != candidate_set.selector_guard
                    or candidate.candidate_set_operations != candidate_set.operations
                    or candidate.source_kind is not candidate_set.source_kind
                    or candidate.source_path != candidate_set.source_path
                    or candidate.source_digest != candidate_set.source_digest
                    or candidate.candidate_universe_complete
                    != candidate_set.candidate_universe_complete):
                raise ValueError("macro candidate disagrees with its candidate-set record")


class SourceIncludeKind(Enum):
    FORTRAN = "fortran-include"
    CPP = "cpp-include"


@dataclass(frozen=True, slots=True)
class SourceIncludeEvent:
    included_file: FileID
    expansion_id: ExpansionID
    kind: SourceIncludeKind


SourceEventPayload = (
    SourceTextEvent | SourceConditionalArmEvent | SourceConditionalEndEvent
    | SourceMacroDefineEvent | SourceMacroUndefEvent
    | SourceMacroEnvironmentEvent | SourceIncludeEvent
)


@dataclass(frozen=True, slots=True)
class SourceEvent:
    origin: OriginID
    guard: GuardID
    macro_epoch: MacroEpochID
    payload: SourceEventPayload

    def __reduce__(self) -> tuple[type[SourceEvent], tuple[Any, ...]]:
        return (type(self), (self.origin, self.guard, self.macro_epoch, self.payload))


@dataclass(frozen=True, slots=True)
class SourceExpansionEntry:
    expansion_id: ExpansionID
    entry_epoch: MacroEpochID


@dataclass(frozen=True, slots=True)
class SourceFile:
    file_id: FileID
    origins: tuple[OriginID, ...]
    root_items: tuple[SourceRootItem, ...]
    events: tuple[SourceEvent, ...]
    guard_domain: GuardDomainSnapshot
    source_id: SourceID
    epoch_ids: tuple[MacroEpochID, ...]
    expansion_entries: tuple[SourceExpansionEntry, ...]

    def __reduce__(self) -> tuple[type[SourceFile], tuple[Any, ...]]:
        return (
            type(self),
            (
                self.file_id,
                self.origins,
                self.root_items,
                self.events,
                self.guard_domain,
                self.source_id,
                self.epoch_ids,
                self.expansion_entries,
            ),
        )


class _SourceProgramCacheSlots:
    """Non-dataclass cached DAG diagnostics slot kept out of dataclasses.fields(SourceProgram)."""

    __slots__ = ("_macro_candidate_diagnostics",)
    if TYPE_CHECKING:
        _macro_candidate_diagnostics: tuple["SourceMacroCandidateDiagnostic", ...] | None


def _restore_source_program(
    source_id: SourceID,
    files: tuple[SourceFile, ...],
    nodes: tuple[SourceNode, ...],
    macro_epochs: tuple[MacroEpochSnapshot, ...],
    diagnostics: tuple[SourceEventDiagnostic, ...],
    guard_domain: GuardDomainSnapshot,
    macro_invocations: tuple[SourceMacroInvocation, ...],
    normalization: SourceNormalizationConfig,
    macro_candidate_diagnostics: tuple["SourceMacroCandidateDiagnostic", ...] | None,
) -> "SourceProgram":
    program = SourceProgram(
        source_id, files, nodes, macro_epochs, diagnostics,
        guard_domain, macro_invocations, normalization,
    )
    if macro_candidate_diagnostics is not None:
        object.__setattr__(program, "_macro_candidate_diagnostics", macro_candidate_diagnostics)
    return program


@dataclass(frozen=True, slots=True)
class SourceProgram(_SourceProgramCacheSlots):
    source_id: SourceID
    files: tuple[SourceFile, ...]
    nodes: tuple[SourceNode, ...]
    macro_epochs: tuple[MacroEpochSnapshot, ...]
    diagnostics: tuple[SourceEventDiagnostic, ...]
    guard_domain: GuardDomainSnapshot
    macro_invocations: tuple[SourceMacroInvocation, ...]
    normalization: SourceNormalizationConfig

    def __post_init__(self) -> None:
        object.__setattr__(self, "_macro_candidate_diagnostics", None)

    def __reduce__(self) -> tuple[Any, tuple[Any, ...]]:
        return (
            _restore_source_program,
            (
                self.source_id,
                self.files,
                self.nodes,
                self.macro_epochs,
                self.diagnostics,
                self.guard_domain,
                self.macro_invocations,
                self.normalization,
                self._macro_candidate_diagnostics,
            ),
        )


@dataclass(frozen=True, slots=True)
class SourceEventDiagnostic:
    origin: OriginID
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class GuardAtomRecord:
    key: str
    source_key: tuple[str | int, ...]
    epoch_key: tuple[str | int, ...]
    tokens: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GuardGroupRecord:
    key: str
    arm_guards: tuple[GuardID, ...]
    complete: bool


@dataclass(frozen=True, slots=True)
class GuardDomainSnapshot:
    """Immutable proof context required to interpret serialized GuardIDs."""

    max_atoms: int
    atoms: tuple[GuardAtomRecord, ...]
    groups: tuple[GuardGroupRecord, ...]
    constraints: tuple[GuardID, ...]
    unknowns: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SourceEventBundle:
    source_id: SourceID
    files: tuple[SourceFile, ...]
    macro_epochs: tuple[MacroEpochSnapshot, ...]
    diagnostics: tuple[SourceEventDiagnostic, ...]
    guard_domain: GuardDomainSnapshot


@dataclass(frozen=True, slots=True)
class SourceMacroCandidateDiagnostic:
    origin: OriginID
    guard: GuardID
    macro_name: str
    code: str
    message: str


class SourceTokenProducerKind(Enum):
    DIRECT_FILE = "DirectFile"
    EXPANDED_BUNDLE = "ExpandedBundle"


class SourceForm(Enum):
    FIXED = "Fixed"
    FREE = "Free"


@dataclass(frozen=True, slots=True)
class SourceNormalizationConfig:
    producer: SourceTokenProducerKind
    form: SourceForm
    fc: str
    fpp: bool
    cpp: bool = True


@dataclass(frozen=True, slots=True, weakref_slot=True)
class SourceTokenDAG:
    source_id: SourceID
    items: tuple[SourceItem, ...]
    diagnostics: tuple[SourceMacroCandidateDiagnostic, ...]
    guard_domain: GuardDomainSnapshot
    source_bundle: SourceEventBundle
    normalization: SourceNormalizationConfig
    macro_invocations: tuple[SourceMacroInvocation, ...] = ()
    epoch_ids: tuple[MacroEpochID, ...] = ()


SOURCE_NODE_REGISTRY = MappingProxyType({
    SourceNodeKind.PROGRAM_UNIT: (
        SourceFieldName.HEADER, SourceFieldName.UNIT_BODY,
        SourceFieldName.SPECIFICATION,
        SourceFieldName.EXECUTION, SourceFieldName.CONTAINED_UNITS,
        SourceFieldName.END_STATEMENT,
        # Registered here for the closed node-field inventory; these are
        # optional Function SourceProgram extensions, not generic unit fields.
        SourceFieldName.RETURN_KIND_SELECTOR,
        SourceFieldName.RETURN_LENGTH_SELECTOR,
    ),
    SourceNodeKind.DECLARATION: (
        SourceFieldName.TYPE_SPEC, SourceFieldName.ATTRIBUTES,
        SourceFieldName.ENTITIES, SourceFieldName.INITIALIZER,
    ),
    SourceNodeKind.STATEMENT: (
        SourceFieldName.LABEL, SourceFieldName.STATEMENT_KIND,
        SourceFieldName.OPERANDS, SourceFieldName.CONTROL, SourceFieldName.LITERAL,
        SourceFieldName.ACTUALS, SourceFieldName.LENGTH_SELECTOR,
    ),
    SourceNodeKind.CONSTRUCT: (
        SourceFieldName.CONSTRUCT_KIND, SourceFieldName.SELECTOR,
        SourceFieldName.BRANCHES, SourceFieldName.END_STATEMENT,
    ),
    SourceNodeKind.EXPRESSION: (
        SourceFieldName.EXPRESSION_KIND, SourceFieldName.OPERATOR,
        SourceFieldName.OPERANDS, SourceFieldName.LITERAL,
        SourceFieldName.DESIGNATOR,
    ),
    SourceNodeKind.DESIGNATOR: (
        SourceFieldName.BASE_NAME, SourceFieldName.COMPONENTS,
        SourceFieldName.SUBSCRIPTS, SourceFieldName.SUBSTRING,
    ),
    SourceNodeKind.TYPE_SPECIFICATION: (
        SourceFieldName.CATEGORY, SourceFieldName.KIND_VALUE,
        SourceFieldName.KIND_NAME, SourceFieldName.KIND_SELECTOR,
        SourceFieldName.LENGTH_SELECTOR, SourceFieldName.DERIVED_NAME,
        SourceFieldName.TYPE_PARAMETERS,
        SourceFieldName.POLYMORPHIC, SourceFieldName.DIMENSION,
    ),
    SourceNodeKind.INTERFACE_BLOCK: (
        SourceFieldName.HEADER, SourceFieldName.PROCEDURES,
        SourceFieldName.END_STATEMENT,
        # Optional exact-site extension, validated below for InterfaceBlock.
        SourceFieldName.PROC_RETURN_KIND_SELECTORS,
    ),
    SourceNodeKind.USE_STATEMENT: (
        SourceFieldName.MODULE_NAME, SourceFieldName.ONLY,
        SourceFieldName.ITEMS,
    ),
    SourceNodeKind.IO_STATEMENT: (
        SourceFieldName.IO_KIND, SourceFieldName.CONTROLS,
        SourceFieldName.ITEMS,
    ),
    SourceNodeKind.DIRECTIVE: (
        SourceFieldName.TOKENS, SourceFieldName.CONDITION,
        SourceFieldName.MACRO_EPOCH,
    ),
})

_SOURCE_NODE_OPTIONAL_INVENTORY_FIELDS = frozenset({
    SourceFieldName.RETURN_KIND_SELECTOR,
    SourceFieldName.RETURN_LENGTH_SELECTOR,
    SourceFieldName.PROC_RETURN_KIND_SELECTORS,
    SourceFieldName.LENGTH_SELECTOR,
})

SOURCE_EVENT_PAYLOAD_REGISTRY = frozenset({
    SourceTextEvent,
    SourceConditionalArmEvent,
    SourceConditionalEndEvent,
    SourceMacroDefineEvent,
    SourceMacroUndefEvent,
    SourceMacroEnvironmentEvent,
    SourceIncludeEvent,
})


def _validate_type_parameter_sequence(sequence: SourceSequenceValue) -> None:
    """Check every guarded list fragment without enumerating configurations."""
    def advance(items: tuple[SourceSyntaxValue, ...], states: set[str]) -> set[str]:
        current = states
        for item in items:
            if isinstance(item, SourceFieldValueChoice):
                merged: set[str] = set()
                for arm in item.alternatives:
                    if not isinstance(arm.value, SourceSequenceValue):
                        raise ValueError("type parameter list choice must contain sequence fragments")
                    merged.update(advance(arm.value.items, current))
                current = merged
                continue
            next_states: set[str] = set()
            for state in current:
                if isinstance(item, SourceTokenSlice):
                    if state == "start" and item.spelling == "(":
                        next_states.add("item")
                    elif state == "separator" and item.spelling == ",":
                        next_states.add("item")
                    elif state == "separator" and item.spelling == ")":
                        next_states.add("done")
                    else:
                        raise ValueError("type parameter punctuation is missing or out of order")
                elif isinstance(item, SourceTypeParameterSyntax) and state == "item":
                    next_states.add("separator")
                else:
                    raise ValueError("type parameter item is missing or out of order")
            current = next_states
        return current

    if advance(sequence.items, {"start"}) != {"done"}:
        raise ValueError("type parameter list is incomplete")


_EXPECTED_SYNTAX_FIELDS: dict[SourceSyntaxClass, tuple[str, ...]] = {}
_EXPECTED_FIELD_KEYS: dict[SourceSyntaxClass, tuple[tuple[str], ...]] = {}
_EXPECTED_NATIVE_FIELD_KEYS: dict[SourceSyntaxClass, tuple[tuple[str], ...]] = {}


def validate_source_node_schema(node: SourceNode) -> None:
    """Reject missing, extra, or reordered syntax fields for a node class."""
    if node.syntax_class is SourceSyntaxClass.GENERIC:
        # Some inventory fields are optional for generic projections because
        # only typed SourceProgram nodes own their meaning. Generic nodes may
        # omit them, while the registry still fixes their position if present.
        registered_generic = SOURCE_NODE_REGISTRY[node.kind]
        expected_generic = tuple(
            field for field in registered_generic
            if field not in _SOURCE_NODE_OPTIONAL_INVENTORY_FIELDS)
        actual_generic = tuple(field.name for field in node.fields)
        if (len(expected_generic) != len(set(expected_generic))
                or len(actual_generic) != len(set(actual_generic))):
            raise ValueError(
                f"source node schema contains duplicate fields for {node.kind.value}: "
                f"expected={expected_generic}, actual={actual_generic}"
            )
        accepted_generic = tuple(
            field for field in registered_generic
            if field not in _SOURCE_NODE_OPTIONAL_INVENTORY_FIELDS
            or field in actual_generic)
        if actual_generic != accepted_generic:
            raise ValueError(
                f"source node schema mismatch for {node.kind.value}: "
                f"required={expected_generic}, accepted_order={accepted_generic}, "
                f"actual={actual_generic}"
            )
        return
    syntax_class = node.syntax_class
    expected_cached = _EXPECTED_SYNTAX_FIELDS.get(syntax_class)
    if expected_cached is None:
        expected_cached = (*SOURCE_PROGRAM_NODE_FIELD_REGISTRY[syntax_class],
                           *SOURCE_AST_DYNAMIC_FIELD_REGISTRY.get(syntax_class, ()))
        if len(expected_cached) != len(set(expected_cached)):
            raise ValueError(
                f"source node schema contains duplicate fields for {syntax_class.value}: "
                f"expected={expected_cached}, actual=()"
            )
        _EXPECTED_SYNTAX_FIELDS[syntax_class] = expected_cached
        _EXPECTED_FIELD_KEYS[syntax_class] = tuple((name,) for name in expected_cached)
    expected = expected_cached
    expected_keys = _EXPECTED_FIELD_KEYS[syntax_class]
    node_fields = node.fields
    n_fields = len(node_fields)
    if (syntax_class not in _NATIVE_SOURCE_NODE_FIELDS
            and not (node.kind is SourceNodeKind.TYPE_SPECIFICATION
                     and syntax_class is SourceSyntaxClass.DECLARATION)
            and n_fields == len(expected_keys)
            and all(f.field_key == k for f, k in zip(node_fields, expected_keys))):
        return
    if syntax_class in _NATIVE_SOURCE_NODE_FIELDS:
        if syntax_class is SourceSyntaxClass.LITERAL:
            if n_fields in (3, 4) and node_fields[0].field_key == ("value",) and node_fields[1].field_key == ("lit_type",):
                last_fk = node_fields[-1].field_key
                if (
                    (n_fields == 3 and last_fk in (("kind_syntax",), ("character_kind_prefix",)))
                    or (n_fields == 4 and node_fields[2].field_key == ("raw",) and last_fk == ("kind_syntax",))
                ):
                    lit_kind_name = last_fk[0]
                    kind_field = node_fields[-1].items
                    if (len(kind_field) != 1
                            or not isinstance(kind_field[0], SourceLiteralKindSyntax)):
                        raise ValueError("native literal is missing its typed source kind record")
                    expected_site = (SourceLiteralKindSite.CHARACTER_PREFIX
                                     if lit_kind_name == "character_kind_prefix"
                                     else SourceLiteralKindSite.NONE
                                     if kind_field[0].site is SourceLiteralKindSite.NONE
                                     else SourceLiteralKindSite.SUFFIX)
                    if kind_field[0].site is not expected_site:
                        raise ValueError("native literal kind record is attached to the wrong field")
                    return
        elif syntax_class not in (SourceSyntaxClass.MEMBERARRAYREF,
                                  SourceSyntaxClass.MEMBERACCESS,
                                  SourceSyntaxClass.IDENTIFIER,
                                  SourceSyntaxClass.BINARYOP,
                                  SourceSyntaxClass.UNARYOP):
            native_keys = _EXPECTED_NATIVE_FIELD_KEYS.get(syntax_class)
            if native_keys is None:
                native_keys = tuple((name,) for name in _NATIVE_SOURCE_NODE_FIELDS[syntax_class])
                _EXPECTED_NATIVE_FIELD_KEYS[syntax_class] = native_keys
            if n_fields == len(native_keys) and all(
                f.field_key == k for f, k in zip(node_fields, native_keys)
            ):
                return
    actual = tuple(
        field.field_key[0] if len(field.field_key) == 1 else None
        for field in node_fields
    )
    if n_fields > 1 and len(set(actual)) != n_fields:
        raise ValueError(
            f"source node schema contains duplicate fields for {syntax_class.value}: "
            f"expected={expected}, actual={actual}"
        )
    if (node.kind is SourceNodeKind.TYPE_SPECIFICATION
            and node.syntax_class is SourceSyntaxClass.DECLARATION
            and node.node_id.structural_path[-1:] == ("type_spec",)
            and actual[:3] == ("var_type", "kind", "kind_name")):
        if actual[3:] not in ((), ("kind_selector",), ("length_selector",),
                              ("derived_name",), ("derived_name", "type_parameters")):
            raise ValueError("native array-constructor type-spec has invalid selector fields")
        expected_values = (str, int, str)
        expected_names = (SourceFieldName.CATEGORY, SourceFieldName.KIND_VALUE,
                          SourceFieldName.KIND_NAME)
        for field, field_key, value_type, expected_name in zip(
                node.fields[:3], actual[:3], expected_values, expected_names, strict=True):
            if (field.field_key != (field_key,)
                    or field.name is not expected_name
                    or len(field.items) != 1
                    or type(field.items[0]) is not SourceScalarValue
                    or type(field.items[0].value) is not value_type):
                raise ValueError(
                    "native array-constructor type-spec requires exact scalar fields")
        if actual[3:] and actual[3] == "derived_name":
            name_field = node.fields[3]
            category = node.fields[0].items[0]
            assert isinstance(category, SourceScalarValue)
            if (not isinstance(category.value, str)
                    or not category.value.startswith("TYPE(")
                    or not category.value.endswith(")")
                    or name_field.name is not SourceFieldName.DERIVED_NAME
                    or len(name_field.items) != 1
                    or type(name_field.items[0]) is not SourceNameSyntax
                    or category.value[5:-1].casefold()
                    != name_field.items[0].spelling.casefold()):
                raise ValueError("array-constructor derived type name disagrees with its category")
            if len(node.fields) == 5:
                parameters = node.fields[4]
                if (parameters.name is not SourceFieldName.TYPE_PARAMETERS
                        or len(parameters.items) != 1
                        or type(parameters.items[0]) is not SourceSequenceValue):
                    raise ValueError("derived type parameters require an ordered source sequence")
                _validate_type_parameter_sequence(parameters.items[0])
        elif actual[3:]:
            field = node.fields[3]
            selector_field_name, selector_kind = (
                (SourceFieldName.KIND_SELECTOR, SourceTypeSelectorKind.TYPE_KIND)
                if actual[3] == "kind_selector" else
                (SourceFieldName.LENGTH_SELECTOR, SourceTypeSelectorKind.CHARACTER_LENGTH))
            category = node.fields[0].items[0]
            assert isinstance(category, SourceScalarValue)
            if ((selector_kind is SourceTypeSelectorKind.CHARACTER_LENGTH
                 and category.value != "CHARACTER")
                    or (selector_kind is SourceTypeSelectorKind.TYPE_KIND
                        and category.value not in ("INTEGER", "REAL", "COMPLEX", "LOGICAL"))):
                raise ValueError("array-constructor selector disagrees with its type category")
            if (field.name is not selector_field_name or len(field.items) != 1
                    or type(field.items[0]) is not SourceTypeSelectorSyntax
                    or field.items[0].selector is not selector_kind
                    or field.items[0].source_guard != node.source_guard):
                raise ValueError("native array-constructor selector has invalid type or guard")
        return
    if node.syntax_class in _NATIVE_SOURCE_NODE_FIELDS:
        # Native literals preserve written kind syntax. `raw` is present on
        # literal classes where the lexer supplied a BOZ representation, and
        # character prefixes occupy their own mutually exclusive field. The
        # parser also marks a literal used as a parenthesized primary; retain
        # that expression-vs-designator distinction in the source graph.
        if node.syntax_class is SourceSyntaxClass.LITERAL:
            literal_fields = actual
            if literal_fields[-1:] == ("parenthesized",):
                marker = node.fields[-1].items
                if (len(marker) != 1
                        or not isinstance(marker[0], SourceScalarValue)
                        or marker[0].value is not True):
                    raise ValueError(
                        "native parenthesized literal marker must be true")
                literal_fields = literal_fields[:-1]
            native_base = ("value", "lit_type")
            native_kind = literal_fields in (
                (*native_base, "kind_syntax"),
                (*native_base, "raw", "kind_syntax"),
                (*native_base, "character_kind_prefix"),
            )
            if native_kind:
                kind_name = literal_fields[-1]
                kind_field = node.fields[-1].items
                if actual[-1:] == ("parenthesized",):
                    kind_field = node.fields[-2].items
                if (len(kind_field) != 1
                        or not isinstance(kind_field[0], SourceLiteralKindSyntax)):
                    raise ValueError("native literal is missing its typed source kind record")
                expected_site = (SourceLiteralKindSite.CHARACTER_PREFIX
                                 if kind_name == "character_kind_prefix"
                                 else SourceLiteralKindSite.NONE
                                 if kind_field[0].site is SourceLiteralKindSite.NONE
                                 else SourceLiteralKindSite.SUFFIX)
                if kind_field[0].site is not expected_site:
                    raise ValueError("native literal kind record is attached to the wrong field")
                return
        else:
            # Parentheses are represented as an explicit native source marker
            # on a subset of expression nodes.
            base = _NATIVE_SOURCE_NODE_FIELDS[node.syntax_class]
            if actual == (*base, "parenthesized"):
                marker = node.fields[-1].items
                if len(marker) == 1 and isinstance(marker[0], SourceScalarValue) \
                        and marker[0].value is True:
                    return
                raise ValueError("native parenthesized expression marker must be true")
            if actual == base:
                return
        # Transitional one-way AST projection shape. NativeSyntaxProgram does
        # not use or manufacture this representation.
        if node.syntax_class is SourceSyntaxClass.LITERAL:
            legacy_literal = ("node_type", "line", "col", "source_file", "label",
                              "value", "lit_type", "raw", "kind", "kind_name")
            if actual == legacy_literal:
                return
        if node.syntax_class in (SourceSyntaxClass.ARRAYREF,
                                 SourceSyntaxClass.SUBSTRINGREF,
                                 SourceSyntaxClass.ARRAYCONSTRUCTOR,
                                 SourceSyntaxClass.IMPLIEDDO):
            if actual == tuple(SOURCE_AST_FIELD_REGISTRY[node.syntax_class]):
                return
        if node.syntax_class is SourceSyntaxClass.FUNCTIONCALL:
            if (len(node.fields) == 2
                    and node.fields[0].field_key == ("name",)
                    and len(node.fields[0].items) == 1
                    and isinstance(node.fields[0].items[0], SourceNameSyntax)
                    and node.fields[1].field_key == ("actuals",)
                    and len(node.fields[1].items) == 1
                    and isinstance(node.fields[1].items[0], SourceSequenceValue)
                    and all(isinstance(actual, SourceActual)
                            for actual in node.fields[1].items[0].items)):
                return
            legacy_function_call = tuple(
                "actuals" if field_name == "args" else field_name
                for field_name in SOURCE_AST_FIELD_REGISTRY[node.syntax_class]
                if field_name not in ("keyword_args", "paren_args", "by_val_args"))
            if actual == legacy_function_call:
                return
            raise ValueError("native FunctionCall requires exact name and typed actuals")
        if node.syntax_class is SourceSyntaxClass.MEMBERARRAYREF:
            if actual != _NATIVE_SOURCE_NODE_FIELDS[node.syntax_class]:
                raise ValueError("native MemberArrayRef fields differ from its source schema")
            target, member, indices, keyword_args = node.fields
            if (len(target.items) != 1
                    or not isinstance(target.items[0], (SourceChild, SourceSequenceValue))):
                raise ValueError("native MemberArrayRef target must retain its expression syntax")
            if (len(member.items) != 1
                    or not isinstance(member.items[0], (SourceNameSyntax, SourceScalarValue))
                    or isinstance(member.items[0], SourceScalarValue)
                    and type(member.items[0].value) is not str):
                raise ValueError(
                    "MemberArrayRef member requires exact SourceNameSyntax or a closed AST name")
            if (len(indices.items) != 1
                    or not isinstance(indices.items[0], SourceSequenceValue)):
                raise ValueError("native MemberArrayRef indices must retain their sequence")
            if len(keyword_args.items) != 1 or not isinstance(
                    keyword_args.items[0], (SourceSequenceValue, NoSourceValue)):
                raise ValueError("native MemberArrayRef keyword args must be typed or absent")
            if isinstance(keyword_args.items[0], SourceSequenceValue) and not all(
                    isinstance(actual_value, SourceActual)
                    for actual_value in keyword_args.items[0].items):
                raise ValueError("native MemberArrayRef keyword args require SourceActual records")
            return
        if node.syntax_class is SourceSyntaxClass.MEMBERACCESS:
            if actual == _NATIVE_SOURCE_NODE_FIELDS[node.syntax_class]:
                target, member = node.fields
                if (len(target.items) != 1
                        or not isinstance(target.items[0], (SourceChild, SourceSequenceValue))):
                    raise ValueError(
                        "native MemberAccess target must retain its expression syntax")
                if (len(member.items) != 1
                        or not isinstance(member.items[0],
                                           (SourceNameSyntax, SourceScalarValue))
                        or isinstance(member.items[0], SourceScalarValue)
                        and type(member.items[0].value) is not str):
                    raise ValueError(
                        "MemberAccess member requires exact SourceNameSyntax or a closed AST name")
                return
            legacy_member = tuple(SOURCE_AST_FIELD_REGISTRY[node.syntax_class])
            if actual == legacy_member:
                return
            if actual == (*legacy_member, "parenthesized"):
                marker = node.fields[-1].items
                if (len(marker) == 1
                        and isinstance(marker[0], SourceScalarValue)
                        and marker[0].value is True):
                    return
                raise ValueError("legacy parenthesized expression marker must be true")
            raise ValueError("native MemberAccess fields differ from its source schema")
        if node.syntax_class is SourceSyntaxClass.IDENTIFIER:
            if (len(node.fields) != 1 or len(node.fields[0].items) != 1
                    or not isinstance(node.fields[0].items[0], SourceNameSyntax)):
                legacy_identifier: tuple[str, ...] = tuple(
                    SOURCE_AST_FIELD_REGISTRY[node.syntax_class])
                if actual == legacy_identifier:
                    return
                raise ValueError("native name-bearing expression requires exact SourceNameSyntax")
            return
        if node.syntax_class in (SourceSyntaxClass.BINARYOP,
                                 SourceSyntaxClass.UNARYOP):
            op_field = node.fields[0].items if node.fields else ()
            legacy_expression = tuple(
                SOURCE_AST_FIELD_REGISTRY[node.syntax_class])
            if actual == (*legacy_expression, "parenthesized"):
                marker = node.fields[-1].items
                if (len(marker) == 1
                        and isinstance(marker[0], SourceScalarValue)
                        and marker[0].value is True):
                    return
                raise ValueError(
                    "legacy parenthesized expression marker must be true")
            if (not op_field or not isinstance(op_field[0], SourceScalarValue)
                    or not isinstance(op_field[0].value, str)):
                if actual == legacy_expression:
                    return
                raise ValueError("native expression operator must be a typed source scalar")
            return
    if node.syntax_class in (SourceSyntaxClass.DECLARATION,
                             SourceSyntaxClass.FUNCTION,
                             SourceSyntaxClass.VARIABLEINFO,
                             SourceSyntaxClass.ALLOCATE,
                             SourceSyntaxClass.TYPEMEMBER):
        selector_fields = (
            (("kind_selector", SourceFieldName.KIND_SELECTOR,
              SourceTypeSelectorKind.TYPE_KIND),
             ("length_selector", SourceFieldName.LENGTH_SELECTOR,
              SourceTypeSelectorKind.CHARACTER_LENGTH))
            if node.syntax_class is SourceSyntaxClass.DECLARATION else
            (("length_selector", SourceFieldName.LENGTH_SELECTOR,
              SourceTypeSelectorKind.CHARACTER_LENGTH),)
            if node.syntax_class is SourceSyntaxClass.VARIABLEINFO else
            (("length_selector", SourceFieldName.LENGTH_SELECTOR,
              SourceTypeSelectorKind.CHARACTER_LENGTH),)
            if node.syntax_class is SourceSyntaxClass.ALLOCATE else
            (("kind_selector", SourceFieldName.KIND_SELECTOR,
              SourceTypeSelectorKind.TYPE_KIND),
             ("length_selector", SourceFieldName.LENGTH_SELECTOR,
              SourceTypeSelectorKind.CHARACTER_LENGTH))
            if node.syntax_class is SourceSyntaxClass.TYPEMEMBER else
            (("return_kind_selector", SourceFieldName.RETURN_KIND_SELECTOR,
              SourceTypeSelectorKind.TYPE_KIND),
             ("return_length_selector", SourceFieldName.RETURN_LENGTH_SELECTOR,
              SourceTypeSelectorKind.CHARACTER_LENGTH))
        )
        selector_names = tuple(item[0] for item in selector_fields)
        allowed_tails = tuple(
            tail for mask in range(1, 1 << len(selector_names))
            for tail in (tuple(name for index, name in enumerate(selector_names)
                               if mask & (1 << index)),)
        )
        source_base = tuple(expected)
        if (len(actual) >= len(source_base)
                and actual[:len(source_base)] == source_base):
            tail = actual[len(source_base):]
            if tail in allowed_tails:
                expected_by_name = {name: (field_name, selector_kind)
                                    for name, field_name, selector_kind in selector_fields}
                for field, field_name in zip(
                        node.fields[len(source_base):], tail, strict=True):
                    if type(field_name) is not str:
                        raise ValueError("native selector field key must be registered text")
                    expected_name, selector_kind = expected_by_name[field_name]
                    if (field.field_key != (field_name,)
                            or field.name is not expected_name
                            or len(field.items) != 1
                            or type(field.items[0]) is not SourceTypeSelectorSyntax
                            or field.items[0].selector is not selector_kind):
                        raise ValueError(
                            f"native {node.syntax_class.value} {field_name} requires "
                            "its typed selector source record")
                    if field.items[0].source_guard != node.source_guard:
                        raise ValueError(
                            f"native {node.syntax_class.value} selector guard differs "
                            "from its owner")
                return
    if node.syntax_class is SourceSyntaxClass.INTERFACEBLOCK:
        iface_selector_fields = (*expected_cached, "proc_return_kind_selectors")
        if actual == iface_selector_fields:
            field = node.fields[-1]
            if (field.field_key != ("proc_return_kind_selectors",)
                    or field.name is not SourceFieldName.PROC_RETURN_KIND_SELECTORS
                    or len(field.items) != 1
                    or not isinstance(field.items[0], SourceSequenceValue)
                    or not all(type(item) is SourceTypeSelectorSiteSyntax
                               for item in field.items[0].items)):
                raise ValueError(
                    "InterfaceBlock selectors require exact typed procedure site anchors")
            site_values = tuple(
                item for item in field.items[0].items
                if isinstance(item, SourceTypeSelectorSiteSyntax))
            anchors = tuple(
                tuple((id(part.token), part.start, part.end)
                      for part in item.site_anchor.source_slices)
                for item in site_values)
            if len(anchors) != len(set(anchors)):
                raise ValueError("InterfaceBlock repeats an exact selector site anchor")
            return
    if actual != expected:
        raise ValueError(
            f"source node schema mismatch for {node.syntax_class.value}: "
            f"expected={expected}, actual={actual}"
        )


def validate_source_event_schema(event: SourceEvent) -> None:
    if type(event.payload) not in SOURCE_EVENT_PAYLOAD_REGISTRY:
        raise ValueError(
            f"unregistered source event payload: {type(event.payload).__name__}"
        )


def validate_source_event_registry(
    registry: frozenset[type], discovered_payloads: set[type],
) -> None:
    if registry != discovered_payloads:
        missing = sorted(t.__name__ for t in discovered_payloads - registry)
        stale = sorted(t.__name__ for t in registry - discovered_payloads)
        raise ValueError(
            f"source event registry mismatch: unregistered={missing}, stale={stale}"
        )
def validate_source_node_registry(
    registry: Mapping[SourceNodeKind, tuple[SourceFieldName, ...]],
    discovered_kinds: set[SourceNodeKind],
    declared_fields: set[SourceFieldName],
) -> None:
    """Reject unregistered grammar kinds and omitted or orphaned field names."""
    registered_kinds = set(registry)
    used_fields = {field for fields in registry.values() for field in fields}
    duplicate_fields = {
        kind: tuple(field for index, field in enumerate(fields) if field in fields[:index])
        for kind, fields in registry.items()
        if len(fields) != len(set(fields))
    }
    if registered_kinds != discovered_kinds or used_fields != declared_fields or duplicate_fields:
        def kind_name(kind: SourceNodeKind) -> str:
            return getattr(kind, "value", repr(kind))

        def field_name(field: SourceFieldName) -> str:
            return getattr(field, "value", repr(field))
        raise ValueError(
            "source syntax registry mismatch: "
            f"unregistered_kinds={sorted(kind_name(k) for k in discovered_kinds - registered_kinds)}, "
            f"stale_kinds={sorted(kind_name(k) for k in registered_kinds - discovered_kinds)}, "
            f"unregistered_fields={sorted(field_name(f) for f in declared_fields - used_fields)}, "
            f"stale_fields={sorted(field_name(f) for f in used_fields - declared_fields)}, "
            f"duplicate_fields={{{', '.join(f'{kind_name(kind)}: {[field_name(f) for f in fields]}' for kind, fields in duplicate_fields.items())}}}"
        )


# Separate legacy inventory. It is not a SourceProgram node schema.
LEGACY_HIR_FIELD_INVENTORY = MappingProxyType({
    'HirUnit': ('kind', 'name', 'source_file', 'file_id', 'params', 'return_type', 'result_name', 'is_elemental', 'is_pure', 'is_bind_c', 'bind_c_name', 'private_default', 'private_names', 'public_names', 'body', 'contains', 'entries', 'module_scope', 'ancestor_module', 'parent_submodule'),
    'HirSymbol': ('name', 'cpp_name', 'cpp_type', 'fortran_type', 'storage_class', 'is_parameter', 'is_save', 'is_common', 'common_name', 'common_offset', 'is_equivalence', 'equiv_base', 'equiv_offset', 'is_external', 'is_f90_pointer', 'is_f90_target', 'is_polymorphic', 'is_allocatable', 'intent', 'is_public', 'is_private', 'is_procedure', 'is_cray_pointee', 'cray_pointer_name', 'is_assumed_char', 'is_array', 'dimensions', 'is_dummy', 'is_optional', 'used_as_function', 'used_as_variable', 'is_stmt_func', 'stmt_func_params', 'proc_interface', 'proc_result_type', 'is_proc_pointer', 'is_intrinsic_name', 'is_bind_c', 'bind_c_name', 'is_elemental', 'init_value', 'init_value_str'),
    'HirParam': ('name', 'cpp_type', 'is_alternate_return', 'is_assumed_char', 'is_optional', 'is_value', 'is_polymorphic', 'is_proc_pointer', 'is_allocatable', 'is_f90_pointer'),
    'HirEntry': ('name', 'params', 'body_index', 'result_name'),
    'HirDim': ('lower', 'upper', 'dim_expr', 'lower_expr', 'upper_expr', 'assumed_rank'),
    'HirStmt': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp'),
    'HirAssignment': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'target', 'value', 'is_stmt_func', 'is_assign_stmt', 'via_associate_alias'),
    'HirCallArg': ('expr', 'arg_abi', 'char_len', 'poly_rank', 'poly_assumed_rank', 'parenthesized', 'by_val'),
    'HirCall': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'name', 'args', 'alt_return_labels', 'keyword_args', 'called_via', 'module_owner', 'binding_module', 'is_defined_assignment'),
    'HirIf': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'condition', 'then_body', 'else_if_blocks', 'else_body', 'endif_label'),
    'HirElseIf': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'condition', 'body'),
    'HirArithmeticIf': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'condition', 'neg_label', 'zero_label', 'pos_label'),
    'HirDoLoop': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'var_name', 'start', 'end', 'step', 'body', 'is_do_while', 'while_condition', 'terminal_label', 'construct_name'),
    'HirGoto': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'target_label', 'is_computed', 'computed_labels', 'computed_expr', 'is_assigned', 'label_variable'),
    'HirReturn': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'alternate_index', 'alternate_var'),
    'HirStop': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'message', 'code_expr'),
    'HirContinue': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp'),
    'HirCppDirective': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'text'),
    'HirOmpDirective': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'payload'),
    'HirDeclaration': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'var_type', 'kind', 'kind_name', 'kind_inquiry', 'kind_expr', 'length', 'length_name', 'length_inquiry', 'length_expr', 'length_deferred', 'is_meta', 'selector_parenthesized', 'value_temp', 'variables', 'common_name', 'implicit_rules', 'attributes'),
    'HirStructureMember': ('name', 'var_type', 'kind', 'kind_name', 'char_len', 'length_name', 'length_inquiry', 'length_expr', 'dimension', 'initial_value', 'is_pointer', 'is_allocatable', 'is_polymorphic', 'nopass', 'pass_arg'),
    'HirStructureBinding': ('name', 'target', 'nopass', 'pass_arg', 'generics', 'iface', 'deferred'),
    'HirStructureDef': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'name', 'members', 'bindings', 'finals', 'extends', 'access', 'module'),
    'HirInterfaceBlock': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'name', 'procedures', 'module_procedures', 'bind_c_names', 'bind_c_params', 'bind_c_result', 'proc_return_types', 'proc_result_dims', 'proc_param_types', 'proc_param_ranks', 'proc_param_lengths', 'proc_param_dims', 'proc_params'),
    'HirUseStmt': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'module_name', 'only_flag', 'rename_pairs'),
    'HirBlockEnd': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'variables'),
    'HirCycle': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'construct_name'),
    'HirExit': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'construct_name'),
    'HirSelectCase': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'expression', 'cases', 'default_body', 'end_label'),
    'HirCase': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'selectors', 'body'),
    'HirSelectType': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'selector', 'name', 'bind_name', 'is_rank', 'branches', 'default_body'),
    'HirTypeBranch': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'kind', 'spec', 'rank', 'body', 'decided', 'undecidable', 'dynamic', 'tag_expr', 'tag_kind', 'guard_cpp_type'),
    'HirCaseSelector': ('is_default', 'low', 'high'),
    'HirIoStmt': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'io_type', 'unit', 'fmt', 'fmt_label', 'fmt_expr', 'rec', 'pos', 'io_list', 'internal_file', 'file', 'file_expr', 'status', 'status_expr', 'access', 'access_expr', 'form', 'form_expr', 'recl', 'action', 'action_expr', 'position', 'position_expr', 'delim', 'delim_expr', 'sign', 'sign_expr', 'decimal', 'decimal_expr', 'pad', 'pad_expr', 'blank', 'blank_expr', 'err_label', 'end_label', 'iostat_var', 'iomsg_var', 'exist_var', 'opened_var', 'named_var', 'number_var', 'recl_var', 'nextrec_var', 'name_var', 'sequential_var', 'direct_var', 'access_var', 'blank_var', 'formatted_var', 'form_var', 'pos_var', 'size_var', 'action_var', 'position_var', 'delim_var', 'pad_var', 'unformatted_var', 'stream_var', 'iolength_var', 'newunit', 'advance', 'eor_label', 'size_out_var', 'nml_group', 'namelist_vars'),
    'HirFormat': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'format_string', 'runtime_fmt', 'string_lits'),
    'HirDataStmt': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'pairs'),
    'HirDataPair': ('target', 'target_offset', 'target_designator', 'target_substr_lo', 'target_substr_hi', 'target_substr_is_window', 'value', 'array_values'),
    'HirCrayPointerPair': ('pointer_name', 'pointee_name', 'pointee_dims'),
    'HirCrayPointerStmt': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'pairs'),
    'HirEquivMember': ('name', 'indices', 'offset', 'substr_start', 'substr_end'),
    'HirEquivStmt': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'groups'),
    'HirAllocate': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'allocations', 'stat_var', 'source', 'mold', 'errmsg'),
    'HirAllocation': ('name', 'shape', 'target', 'char_len', 'alloc_type'),
    'HirDeallocate': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'names', 'targets', 'stat_var', 'errmsg'),
    'HirWhere': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'mask', 'body', 'elsewhere'),
    'HirElsewhere': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'mask', 'body'),
    'HirForallIndex': ('var', 'start', 'end', 'step'),
    'HirForall': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'indices', 'mask', 'body'),
    'HirPointerAssignment': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'pointer_name', 'target', 'is_array', 'array_bounds', 'pointer_lower_bound', 'pointer_target'),
    'HirNullify': ('label', 'source_loc', 'compiled', 'expansion_of', 'expansion_temp', 'targets'),
    'HirExpr': ('cpp_type', 'source_loc', 'parenthesized'),
    'HirLiteral': ('cpp_type', 'source_loc', 'parenthesized', 'value', 'lit_type', 'kind', 'kind_name', 'boz'),
    'HirVariable': ('cpp_type', 'source_loc', 'parenthesized', 'name', 'via_assoc'),
    'HirArrayRef': ('cpp_type', 'source_loc', 'parenthesized', 'name', 'indices'),
    'HirSubstringRef': ('cpp_type', 'source_loc', 'parenthesized', 'name', 'start', 'end', 'step', 'indices', 'target', 'via_pointer', 'elem_substr_section'),
    'HirBinaryOp': ('cpp_type', 'source_loc', 'parenthesized', 'op', 'left', 'right'),
    'HirUnaryOp': ('cpp_type', 'source_loc', 'parenthesized', 'op', 'operand'),
    'HirFunctionCall': ('cpp_type', 'source_loc', 'parenthesized', 'name', 'args', 'is_intrinsic', 'cpp_intrinsic_name', 'keyword_args', 'generic_undetermined', 'module_owner'),
    'HirMemberAccess': ('cpp_type', 'source_loc', 'parenthesized', 'target', 'member', 'indices', 'via_pointer', 'part_ref_of_array', 'inherited_chain', 'part_ref_subscript_in_component', 'parent_view_tag', 'bound_target', 'bound_nopass', 'keyword_args', 'has_subscript', 'declared_cpp_type'),
    'HirImpliedDo': ('cpp_type', 'source_loc', 'parenthesized', 'body', 'var', 'start', 'end', 'step'),
    'HirArrayConstructor': ('cpp_type', 'source_loc', 'parenthesized', 'elements', 'type_spec', 'type_spec_len'),
})




def validate_legacy_hir_field_inventory(
    inventory: Mapping[str, tuple[str, ...]],
    discovered: Mapping[str, tuple[str, ...]],
) -> None:
    """Check legacy HIR inventory without admitting it into SourceProgram."""
    if dict(inventory) != dict(discovered):
        missing = sorted(set(discovered) - set(inventory))
        stale = sorted(set(inventory) - set(discovered))
        changed = sorted(
            name for name in set(inventory) & set(discovered)
            if inventory[name] != discovered[name]
        )
        raise ValueError(
            "legacy HIR inventory mismatch: "
            f"unregistered={missing}, stale={stale}, field_mismatch={changed}"
        )


SOURCE_CONSTRUCT_BODY_FIELDS: Mapping[str, tuple[str, ...]] = MappingProxyType({
    "IfBlock": ("then_body", "else_if_blocks", "else_body"),
    "DoLoop": ("body",),
    "SelectCase": ("cases", "default_body"),
    "SelectType": ("branches", "default_body"),
    "WhereConstruct": ("body", "elsewhere_body"),
    "ForallConstruct": ("body",),
    "BlockConstruct": ("unit_body", "body"),
    "AssociateConstruct": ("body",),
})


def _iter_branch_body_items(
    construct_tag: str,
    field_name: str,
    item: object,
) -> Iterator[object]:
    """Extract statement-body items from structured construct branch containers."""
    if isinstance(item, SourceChoice):
        for alt in item.alternatives:
            for sub in alt.items:
                yield from _iter_branch_body_items(construct_tag, field_name, sub)
        return
    if isinstance(item, SourceFieldValueChoice):
        for val_alt in item.alternatives:
            yield from _iter_branch_body_items(construct_tag, field_name, val_alt.value)
        return
    if construct_tag == "SelectType" and field_name == "branches":
        if isinstance(item, SourceMappingValue):
            for entry in item.entries:
                if entry.key == "body":
                    yield entry.value
        elif isinstance(item, SourceSequenceValue):
            for seq_sub in item.items:
                yield from _iter_branch_body_items(construct_tag, field_name, seq_sub)
        return
    if ((construct_tag == "SelectCase" and field_name == "cases")
            or (construct_tag == "WhereConstruct" and field_name == "elsewhere_body")):
        if isinstance(item, SourceChild):
            yield item
            return
        if isinstance(item, SourceSequenceValue) and len(item.items) >= 2:
            yield item.items[1]
        return
    yield item


def iter_source_nested_stmt_ids(
    item: object,
    get_node: Callable[[NodeID], SourceNode | None],
) -> Iterator[NodeID]:
    """Yield every nested statement/construct NodeID under *item* using SOURCE_CONSTRUCT_BODY_FIELDS."""
    if isinstance(item, SourceChild):
        nid = item.node_id
        node = get_node(nid)
        if node is None:
            return
        yield nid
        st = node.node_id.structural_path
        tag = str(st[1]) if len(st) > 1 else ""
        body_fields = SOURCE_CONSTRUCT_BODY_FIELDS.get(tag, ())
        if not body_fields:
            return
        field_map = {
            (fld.field_key[-1] if fld.field_key else fld.name.value): fld.items
            for fld in node.fields
        }
        for fname in body_fields:
            for sub in field_map.get(fname, ()):
                if ((tag == "SelectCase" and fname == "cases")
                        or (tag == "WhereConstruct" and fname == "elsewhere_body")
                        or (tag == "SelectType" and fname == "branches")):
                    for body_sub in _iter_branch_body_items(tag, fname, sub):
                        yield from iter_source_nested_stmt_ids(body_sub, get_node)
                else:
                    yield from iter_source_nested_stmt_ids(sub, get_node)
        return
    if isinstance(item, SourceChoice):
        for alt in item.alternatives:
            for sub in alt.items:
                yield from iter_source_nested_stmt_ids(sub, get_node)
    elif isinstance(item, SourceFieldValueChoice):
        for val_alt in item.alternatives:
            yield from iter_source_nested_stmt_ids(val_alt.value, get_node)
    elif isinstance(item, SourceSequenceValue):
        for seq_sub in item.items:
            yield from iter_source_nested_stmt_ids(seq_sub, get_node)
    elif isinstance(item, SourceUnitBodySyntax):
        for body_item in item.source_order:
            yield from iter_source_nested_stmt_ids(body_item.child, get_node)


def iter_source_value_child_node_ids(value: object) -> Iterator[NodeID]:
    """Yield every direct child ``NodeID`` reachable inside a ``SourceSyntaxValue``.

    Descends exhaustively through every structured ``SourceSyntaxValue`` container
    defined in this module (``SourceChild``, ``SourceActual`` and its payload
    variants, ``SourceSequenceValue``, ``SourceChoice``, ``SourceFieldValueChoice``,
    ``SourceUnitBodySyntax``, ``SourceMappingValue``, ``SourceDummyArgument``,
    ``SourceTypeSelectorSyntax``, ``SourceTypeSelectorSiteSyntax``, and
    ``SourceTypeParameterSyntax``), stopping at child ``NodeID`` references
    without dereferencing child ``SourceNode`` records.
    """
    stack: list[object] = [value]
    while stack:
        cur = stack.pop()
        if isinstance(cur, SourceChild):
            yield cur.node_id
        elif isinstance(cur, SourceActual):
            stack.append(cur.value)
        elif isinstance(cur, (ExpressionActual, PercentValueActual)):
            yield cur.expression_node
        elif isinstance(cur, GuardedExpressionActual):
            stack.append(cur.choice)
        elif isinstance(cur, SourceSequenceValue):
            stack.extend(reversed(cur.items))
        elif isinstance(cur, SourceChoice):
            for alt in reversed(cur.alternatives):
                stack.extend(reversed(alt.items))
        elif isinstance(cur, SourceFieldValueChoice):
            for val_alt in reversed(cur.alternatives):
                stack.append(val_alt.value)
        elif isinstance(cur, SourceUnitBodySyntax):
            for body_item in reversed(cur.source_order):
                stack.append(body_item.child)
        elif isinstance(cur, SourceMappingValue):
            for entry in reversed(cur.entries):
                stack.append(entry.value)
        elif isinstance(cur, SourceDummyArgument):
            stack.append(cur.value)
        elif isinstance(cur, SourceTypeSelectorSyntax):
            stack.append(cur.syntax)
            stack.append(cur.expression)
        elif isinstance(cur, SourceTypeSelectorSiteSyntax):
            stack.append(cur.selector)
        elif isinstance(cur, SourceTypeParameterSyntax):
            stack.append(cur.value)
