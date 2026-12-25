"""Source-scoped identity tables for the iterative production machine.

Grammar steps live in the production kernel.  This module owns only their
source-local frame and control-stack identities, so parent chains stay flat in
hash keys and can be walked without Python recursion.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, fields as dataclass_fields
from enum import Enum
from typing import Any, Callable, TypeAlias, cast

from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_values import ExpansionID, GuardID, SourceID
from alforce.hir.source_model import (
    ArmID,
    MacroEpochID,
    MacroExpansionArmID,
    NoSourceDiagnostic,
    OriginID,
    SourceAlternativeID,
    SourceChoice,
    SourceDiagnostic,
    SourceSyntaxClass,
    SourceSyntaxDiagnostic,
    SourceToken,
    SourceTokenDAG,
    SOURCE_AST_FIELD_REGISTRY,
)
from alforce.lexer.lexer import TokenKind
from alforce.parser.production_cursor import (
    AstOnlyTokenInput,
    BranchCursor,
    CanonicalLexicalToken,
    CanonicalSourceInput,
    CanonicalTokenAlternative,
    CanonicalTokenChoice,
    ProductionCursor,
    ReadToken,
    SourceArmPathEntry,
    _same_cursor_source,
)
from alforce.parser.production_values import (
    ActualArgumentProductionResult,
    ExpressionProductionResult,
    NamedCharacterKindPrefix,
    NamedKindSuffix,
    NoKindSuffix,
    NumericCharacterKindPrefix,
    NumericKindSuffix,
    SyntaxAbsent,
    SyntaxActualArgumentSequence,
    SyntaxArm,
    SyntaxBoundary,
    SyntaxBuildValue,
    SyntaxChoice,
    SyntaxField,
    SyntaxMapping,
    SyntaxNameSyntax,
    SyntaxNode,
    SyntaxScalar,
    SyntaxSequence,
    SyntaxTokenValue,
    SyntaxTypeParameter,
    SyntaxTypeParameterKeyword,
    SyntaxMissingTypeParameterValue,
    ProductionPortValue,
    SelectorProductionResult,
    SelectorResultKind,
    StatementProductionResult,
    StatementResultKind,
    replace_syntax_field,
)
from alforce.parser.syntax_projection import project_production_result


class ProductionID(Enum):
    FOLD_KIND_INQUIRY = "fold_kind_inquiry"
    PARSE_CHARACTER_LENGTH = "parse_character_length"
    PARSE_IMPLIED_DO_BODY_ITEM = "parse_implied_do_body_item"
    PARSE_IMPLIED_DO_CONTROL = "parse_implied_do_control"
    PARSE_KIND_SELECTOR = "parse_kind_selector"
    PARSE_LEN_CALL_ARG = "parse_len_call_arg"
    PARSE_LEN_VALUE = "parse_len_value"
    PARSE_TYPE_PARAMETER_KEYWORD = "parse_type_parameter_keyword"
    PARSE_PAREN_LENGTH = "parse_paren_length"
    PARSE_STAR_LENGTH = "parse_star_length"
    PARSE_TYPE_KIND = "parse_type_kind"
    PEEK_NEXT_KIND = "peek_next_kind"
    REPARSER_SELECTOR = "reparse_selector"
    SPEC_HAS_PAREN = "spec_has_paren"
    TRY_PARSE_IMPLIED_DO = "try_parse_implied_do"
    ARRAY_CONSTRUCTOR_TYPE_SPEC_END = "array_constructor_type_spec_end"
    LOGICAL_LITERAL = "logical_literal"
    MAYBE_SUBSTRING_SUFFIX = "maybe_substring_suffix"
    PARSE_ACTUAL_ARG = "parse_actual_arg"
    PARSE_EXPRESSION_LIST = "parse_expression_list"
    PARSE_EXPRESSION_PRIMARY = "parse_expression_primary"
    PARSE_MEMBER_SUFFIX = "parse_member_suffix"
    PARSE_MULTI_DIM_RANGE = "parse_multi_dim_range"
    PARSE_PAREN_CALL_OR_REF = "parse_paren_call_or_ref"
    PARSE_PRIMARY_NAME = "parse_primary_name"
    PARSE_SLASH_ARRAY_CONSTRUCTOR = "parse_slash_array_constructor"
    PARSE_TYPE_SPEC_TOKENS = "parse_type_spec_tokens"
    TRY_ARRAY_CONSTRUCTOR_TYPE_SPEC = "try_array_constructor_type_spec"
    TRY_CONSUME_KEYWORD_ARG = "try_consume_keyword_arg"
    TRY_KIND_PREFIXED_CHAR_LITERAL = "try_kind_prefixed_char_literal"
    PARSE_EXPRESSION = "parse_expression"
    PARSE_LITERAL = "parse_literal"
    PARSE_PRIMARY = "parse_primary"
    PARSE_SIMPLE_STATEMENT = "parse_simple_statement"
    PARSE_IF_CONSTRUCT = "parse_if_construct"
    PARSE_DO_CONSTRUCT = "parse_do_construct"
    PARSE_STATEMENT_BODY = "parse_statement_body"
    PARSE_SELECT_CASE = "parse_select_case"
    PARSE_WHERE_CONSTRUCT = "parse_where_construct"
    PARSE_BLOCK_CONSTRUCT = "parse_block_construct"
    PARSE_ASSOCIATE_CONSTRUCT = "parse_associate_construct"
    PARSE_CALL_STMT = "parse_call_stmt"
    PARSE_DECLARATION = "parse_declaration"
    PARSE_UNIT = "parse_unit"
    PARSE_PROGRAM_FILE = "parse_program_file"
    PARSE_IO_STMT = "parse_io_stmt"
    PARSE_ALLOCATE_STMT = "parse_allocate_stmt"
    PARSE_TYPE_DECL = "parse_type_decl"
    PARSE_INTERFACE = "parse_interface"
    PARSE_FORALL_CONSTRUCT = "parse_forall_construct"
    PARSE_SELECT_TYPE = "parse_select_type"


class CallSiteID(Enum):
    ROOT = "root"
    EXPRESSION_PRIMARY = "expression_primary"
    EXPRESSION_RHS = "expression_rhs"
    EXPRESSION_MEMBER = "expression_member"
    EXPRESSION_SUBSTRING = "expression_substring"
    PRIMARY_PAREN_CONTENT = "primary_paren_content"
    PRIMARY_COMPLEX_IMAGINARY = "primary_complex_imaginary"
    PRIMARY_UNARY_OPERAND = "primary_unary_operand"
    PRIMARY_LITERAL = "primary_literal"
    PRIMARY_NAME_SUFFIX = "primary_name_suffix"
    ARGUMENT_EXPRESSION = "argument_expression"
    EXPRESSION_LIST_ITEM = "expression_list_item"
    ARRAY_CONSTRUCTOR_ITEM = "array_constructor_item"
    ARRAY_CONSTRUCTOR_TYPE = "array_constructor_type"
    TYPE_KIND_SELECTOR = "type_kind_selector"
    TYPE_CHARACTER_LENGTH = "type_character_length"
    CHARACTER_LENGTH_VALUE = "character_length_value"
    DERIVED_TYPE_PARAMETER_VALUE = "derived_type_parameter_value"
    DERIVED_TYPE_PARAMETER_KEYWORD = "derived_type_parameter_keyword"
    IMPLIED_DO_BODY_ITEM = "implied_do_body_item"
    IMPLIED_DO_CONTROL = "implied_do_control"
    SELECTOR_EXPRESSION = "selector_expression"
    LOOKAHEAD = "lookahead"
    IF_CONDITION = "if_condition"
    IF_ELSEIF_CONDITION = "if_elseif_condition"
    IF_BODY_STMT = "if_body_stmt"
    IF_ELSE_BODY_STMT = "if_else_body_stmt"
    DO_CONTROL_EXPR = "do_control_expr"
    DO_BODY_STMT = "do_body_stmt"
    ASSIGN_LHS = "assign_lhs"
    ASSIGN_RHS = "assign_rhs"
    STOP_CODE_EXPR = "stop_code_expr"
    STMT_BODY_CHILD = "stmt_body_child"
    SELECT_EXPR = "select_expr"
    SELECT_CASE_VALUE = "select_case_value"
    SELECT_BODY_STMT = "select_body_stmt"
    WHERE_MASK = "where_mask"
    WHERE_BODY_STMT = "where_body_stmt"
    BLOCK_BODY_STMT = "block_body_stmt"
    ASSOCIATE_SELECTOR = "associate_selector"
    ASSOCIATE_BODY_STMT = "associate_body_stmt"
    CALL_ARGS = "call_args"
    CALL_VIA_SUBSCRIPT = "call_via_subscript"
    GOTO_EXPR = "goto_expr"
    NULLIFY_TARGET = "nullify_target"
    DEALLOCATE_ITEM = "deallocate_item"
    DECL_KIND_SELECTOR = "decl_kind_selector"
    DECL_LEN_SELECTOR = "decl_len_selector"
    DECL_INIT_EXPR = "decl_init_expr"
    DECL_DIM_EXPR = "decl_dim_expr"
    UNIT_BODY_STMT = "unit_body_stmt"
    UNIT_CONTAINED = "unit_contained"
    PROGRAM_UNIT = "program_unit"
    IO_SPEC_EXPR = "io_spec_expr"
    IO_LIST_ITEM = "io_list_item"
    ALLOCATE_ITEM = "allocate_item"
    TYPE_MEMBER_DIM = "type_member_dim"
    TYPE_MEMBER_INIT = "type_member_init"
    TYPE_MEMBER_KIND = "type_member_kind"
    TYPE_MEMBER_LEN = "type_member_len"
    INTERFACE_UNIT = "interface_unit"
    FORALL_EXPR = "forall_expr"
    FORALL_BODY_STMT = "forall_body_stmt"
    SELECT_TYPE_SELECTOR = "select_type_selector"
    SELECT_TYPE_BODY_STMT = "select_type_body_stmt"
    CALL_ARG_EXPR = "call_arg_expr"
    TYPE_BODY_SEGMENT = "type_body_segment"
    TYPE_CONTAINS_SEGMENT = "type_contains_segment"
    TYPE_BINDING_STMT = "type_binding_stmt"
    PROGRAM_FILE_SEGMENT = "program_file_segment"
    INTERFACE_BODY_SEGMENT = "interface_body_segment"


class ControlKind(Enum):
    IF = "if"
    DO = "do"
    SELECT = "select"
    WHERE = "where"
    FORALL = "forall"
    ASSOCIATE = "associate"
    BLOCK = "block"
    INTERFACE = "interface"
    DERIVED_TYPE = "derived_type"
    IMPLIED_DO = "implied_do"


class ExpressionPhase(Enum):
    ENTER = "enter"
    WAIT_PRIMARY = "wait_primary"
    OPERATOR = "operator"
    WAIT_RHS = "wait_rhs"
    WAIT_MEMBER = "wait_member"
    WAIT_MEMBER_ARGUMENT = "wait_member_argument"
    WAIT_MEMBER_KEYWORD_EQUALS = "wait_member_keyword_equals"
    WAIT_MEMBER_EXPRESSION = "wait_member_expression"
    WAIT_MEMBER_SEPARATOR = "wait_member_separator"
    WAIT_MEMBER_RANGE_UPPER = "wait_member_range_upper"
    WAIT_MEMBER_RANGE_STEP = "wait_member_range_step"
    WAIT_MEMBER_CLOSE = "wait_member_close"
    WAIT_SUBSTRING = "wait_substring"
    RETURN = "return"


class SubstringPhase(Enum):
    OPEN = "open"
    START = "start"
    COLON = "colon"
    END = "end"
    CLOSE = "close"


class PrimaryPhase(Enum):
    ENTER = "enter"
    WAIT_PAREN_EXPRESSION = "wait_paren_expression"
    WAIT_IMPLIED_DO_CONTROL = "wait_implied_do_control"
    WAIT_IMPLIED_DO_BODY_ITEM = "wait_implied_do_body_item"
    WAIT_IMPLIED_DO_BODY_SEPARATOR = "wait_implied_do_body_separator"
    WAIT_IMPLIED_DO_COMPLEX_CLOSE = "wait_implied_do_complex_close"
    WAIT_IMPLIED_DO_EQUALS = "wait_implied_do_equals"
    WAIT_IMPLIED_DO_START = "wait_implied_do_start"
    WAIT_IMPLIED_DO_START_SEPARATOR = "wait_implied_do_start_separator"
    WAIT_IMPLIED_DO_END = "wait_implied_do_end"
    WAIT_IMPLIED_DO_STEP = "wait_implied_do_step"
    WAIT_IMPLIED_DO_CLOSE = "wait_implied_do_close"
    WAIT_COMPLEX_IMAGINARY = "wait_complex_imaginary"
    WAIT_UNARY_OPERAND = "wait_unary_operand"
    WAIT_LITERAL = "wait_literal"
    WAIT_PRIMARY_NAME = "wait_primary_name"
    WAIT_CALL_OPEN = "wait_call_open"
    WAIT_CALL_ARGUMENT = "wait_call_argument"
    WAIT_CALL_KEYWORD_NAME = "wait_call_keyword_name"
    WAIT_CALL_KEYWORD_EQUALS = "wait_call_keyword_equals"
    WAIT_CALL_EXPRESSION = "wait_call_expression"
    WAIT_CALL_SEPARATOR = "wait_call_separator"
    WAIT_CALL_RANGE_COLON = "wait_call_range_colon"
    WAIT_CALL_RANGE_END = "wait_call_range_end"
    WAIT_CALL_RANGE_DELIMITER = "wait_call_range_delimiter"
    WAIT_CALL_RANGE_STEP = "wait_call_range_step"
    WAIT_CALL_RANGE_STEP_EXPRESSION = "wait_call_range_step_expression"
    WAIT_CALL_RANGE_COMMA = "wait_call_range_comma"
    WAIT_CALL_CLOSE = "wait_call_close"
    WAIT_ARRAY_VALUE = "wait_array_value"
    WAIT_ARRAY_TYPE_SPEC = "wait_array_type_spec"
    WAIT_ARRAY_SEPARATOR = "wait_array_separator"
    WAIT_ARRAY_CLOSE = "wait_array_close"
    RETURN = "return"


class LiteralPhase(Enum):
    ENTER = "enter"
    WAIT_PREFIX = "wait_prefix"
    WAIT_CHARACTER = "wait_character"


class TypeKindPhase(Enum):
    ENTER = "enter"
    WAIT_OPEN = "wait_open"
    SELECTOR = "selector"
    WAIT_KEYWORD = "wait_keyword"
    WAIT_EQUALS = "wait_equals"
    WAIT_SELECTOR = "wait_selector"
    WAIT_SELECTOR_VALUE = "wait_selector_value"
    WAIT_CLOSE = "wait_close"
    WAIT_STAR_VALUE = "wait_star_value"
    RETURN = "return"


class LengthValuePhase(Enum):
    ENTER = "enter"
    WAIT_EXPRESSION = "wait_expression"


class ExpressionListPhase(Enum):
    ENTER = "enter"
    KEYWORD = "keyword"
    WAIT_KEYWORD = "wait_keyword"
    WAIT_KEYWORD_EQUALS = "wait_keyword_equals"
    WAIT_KEYWORD_VALUE = "wait_keyword_value"
    WAIT_ITEM = "wait_item"
    WAIT_RANGE_UPPER = "wait_range_upper"
    WAIT_RANGE_STEP = "wait_range_step"
    SEPARATOR = "separator"
    WAIT_CHOICE_SEGMENT = "wait_choice_segment"


class TypeSpecPhase(Enum):
    ENTER = "enter"
    BASE = "base"
    DOUBLE_SECOND = "double_second"
    DERIVED_OPEN = "derived_open"
    DERIVED_NAME = "derived_name"
    DERIVED_CLOSE = "derived_close"
    SELECTOR = "selector"
    WAIT_SELECTOR = "wait_selector"
    PARAM_OPEN = "param_open"
    PARAM_ITEM = "param_item"
    PARAM_WAIT_KEYWORD = "param_wait_keyword"
    PARAM_KEYWORD = "param_keyword"
    PARAM_EQUALS = "param_equals"
    PARAM_VALUE = "param_value"
    PARAM_VALUE_READY = "param_value_ready"
    PARAM_WAIT_EXPRESSION = "param_wait_expression"
    PARAM_SEPARATOR = "param_separator"
    PARAM_WAIT_COMMA = "param_wait_comma"
    PARAM_WAIT_CLOSE = "param_wait_close"
    SEPARATOR = "separator"
    RETURN = "return"


class CharacterLengthPhase(Enum):
    ENTER = "enter"
    STAR_SUFFIX = "star_suffix"
    PAREN_ITEM = "paren_item"
    WAIT_KEYWORD = "wait_keyword"
    WAIT_EQUALS = "wait_equals"
    WAIT_VALUE = "wait_value"
    PAREN_AFTER_VALUE = "paren_after_value"
    WAIT_COMMA = "wait_comma"
    WAIT_CLOSE = "wait_close"


class ReturnPortID(Enum):
    ROOT_RESULT = "root_result"
    EXPRESSION_PRIMARY = "expression_primary"
    EXPRESSION_RHS = "expression_rhs"
    PAREN_EXPRESSION = "paren_expression"
    COMPLEX_IMAGINARY = "complex_imaginary"
    UNARY_OPERAND = "unary_operand"
    NAME_SUFFIX = "name_suffix"
    MEMBER_SUFFIX = "member_suffix"
    SUBSTRING_SUFFIX = "substring_suffix"
    LIST_ITEM = "list_item"
    SELECTOR_VALUE = "selector_value"
    STATEMENT_RESULT = "statement_result"


_CALL_SITE_RETURN_PORT = {
    CallSiteID.ROOT: ReturnPortID.ROOT_RESULT,
    CallSiteID.EXPRESSION_PRIMARY: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.EXPRESSION_RHS: ReturnPortID.EXPRESSION_RHS,
    CallSiteID.EXPRESSION_MEMBER: ReturnPortID.MEMBER_SUFFIX,
    CallSiteID.EXPRESSION_SUBSTRING: ReturnPortID.SUBSTRING_SUFFIX,
    CallSiteID.PRIMARY_PAREN_CONTENT: ReturnPortID.PAREN_EXPRESSION,
    CallSiteID.PRIMARY_COMPLEX_IMAGINARY: ReturnPortID.COMPLEX_IMAGINARY,
    CallSiteID.PRIMARY_UNARY_OPERAND: ReturnPortID.UNARY_OPERAND,
    CallSiteID.PRIMARY_LITERAL: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.PRIMARY_NAME_SUFFIX: ReturnPortID.NAME_SUFFIX,
    CallSiteID.ARGUMENT_EXPRESSION: ReturnPortID.LIST_ITEM,
    CallSiteID.EXPRESSION_LIST_ITEM: ReturnPortID.LIST_ITEM,
    CallSiteID.ARRAY_CONSTRUCTOR_ITEM: ReturnPortID.LIST_ITEM,
    CallSiteID.ARRAY_CONSTRUCTOR_TYPE: ReturnPortID.SELECTOR_VALUE,
    CallSiteID.TYPE_KIND_SELECTOR: ReturnPortID.SELECTOR_VALUE,
    CallSiteID.TYPE_CHARACTER_LENGTH: ReturnPortID.SELECTOR_VALUE,
    CallSiteID.CHARACTER_LENGTH_VALUE: ReturnPortID.SELECTOR_VALUE,
    CallSiteID.DERIVED_TYPE_PARAMETER_VALUE: ReturnPortID.SELECTOR_VALUE,
    CallSiteID.DERIVED_TYPE_PARAMETER_KEYWORD: ReturnPortID.SELECTOR_VALUE,
    CallSiteID.IMPLIED_DO_BODY_ITEM: ReturnPortID.LIST_ITEM,
    CallSiteID.IMPLIED_DO_CONTROL: ReturnPortID.SELECTOR_VALUE,
    CallSiteID.SELECTOR_EXPRESSION: ReturnPortID.SELECTOR_VALUE,
    CallSiteID.LOOKAHEAD: ReturnPortID.SELECTOR_VALUE,
    CallSiteID.IF_CONDITION: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.IF_ELSEIF_CONDITION: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.IF_BODY_STMT: ReturnPortID.STATEMENT_RESULT,
    CallSiteID.IF_ELSE_BODY_STMT: ReturnPortID.STATEMENT_RESULT,
    CallSiteID.DO_CONTROL_EXPR: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.DO_BODY_STMT: ReturnPortID.STATEMENT_RESULT,
    CallSiteID.ASSIGN_LHS: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.ASSIGN_RHS: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.STOP_CODE_EXPR: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.STMT_BODY_CHILD: ReturnPortID.STATEMENT_RESULT,
    CallSiteID.SELECT_EXPR: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.SELECT_CASE_VALUE: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.SELECT_BODY_STMT: ReturnPortID.STATEMENT_RESULT,
    CallSiteID.WHERE_MASK: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.WHERE_BODY_STMT: ReturnPortID.STATEMENT_RESULT,
    CallSiteID.BLOCK_BODY_STMT: ReturnPortID.STATEMENT_RESULT,
    CallSiteID.ASSOCIATE_SELECTOR: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.ASSOCIATE_BODY_STMT: ReturnPortID.STATEMENT_RESULT,
    CallSiteID.CALL_ARGS: ReturnPortID.LIST_ITEM,
    CallSiteID.CALL_VIA_SUBSCRIPT: ReturnPortID.LIST_ITEM,
    CallSiteID.GOTO_EXPR: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.NULLIFY_TARGET: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.DEALLOCATE_ITEM: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.DECL_KIND_SELECTOR: ReturnPortID.SELECTOR_VALUE,
    CallSiteID.DECL_LEN_SELECTOR: ReturnPortID.SELECTOR_VALUE,
    CallSiteID.DECL_INIT_EXPR: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.DECL_DIM_EXPR: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.UNIT_BODY_STMT: ReturnPortID.STATEMENT_RESULT,
    CallSiteID.UNIT_CONTAINED: ReturnPortID.STATEMENT_RESULT,
    CallSiteID.PROGRAM_UNIT: ReturnPortID.STATEMENT_RESULT,
    CallSiteID.IO_SPEC_EXPR: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.IO_LIST_ITEM: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.ALLOCATE_ITEM: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.TYPE_MEMBER_DIM: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.TYPE_MEMBER_INIT: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.TYPE_MEMBER_KIND: ReturnPortID.SELECTOR_VALUE,
    CallSiteID.TYPE_MEMBER_LEN: ReturnPortID.SELECTOR_VALUE,
    CallSiteID.INTERFACE_UNIT: ReturnPortID.STATEMENT_RESULT,
    CallSiteID.FORALL_EXPR: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.FORALL_BODY_STMT: ReturnPortID.STATEMENT_RESULT,
    CallSiteID.SELECT_TYPE_SELECTOR: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.SELECT_TYPE_BODY_STMT: ReturnPortID.STATEMENT_RESULT,
    CallSiteID.CALL_ARG_EXPR: ReturnPortID.EXPRESSION_PRIMARY,
    CallSiteID.TYPE_BODY_SEGMENT: ReturnPortID.STATEMENT_RESULT,
    CallSiteID.TYPE_CONTAINS_SEGMENT: ReturnPortID.STATEMENT_RESULT,
    CallSiteID.TYPE_BINDING_STMT: ReturnPortID.STATEMENT_RESULT,
    CallSiteID.PROGRAM_FILE_SEGMENT: ReturnPortID.STATEMENT_RESULT,
    CallSiteID.INTERFACE_BODY_SEGMENT: ReturnPortID.STATEMENT_RESULT,
}


class LookaheadID(Enum):
    NEXT_TOKEN_KIND = "next_token_kind"
    NAME_FOLLOWED_BY_EQUALS = "name_followed_by_equals"
    TYPE_SPEC_PAREN = "type_spec_paren"
    ARRAY_CONSTRUCTOR_TYPE_SPEC = "array_constructor_type_spec"
    IMPLIED_DO_CONTROL = "implied_do_control"


@dataclass(frozen=True, slots=True)
class LookaheadObservation:
    lookahead: LookaheadID
    value: bool | TokenKind | None

    def __post_init__(self) -> None:
        if type(self.lookahead) is not LookaheadID:
            raise TypeError("lookahead observation requires a registered scanner")
        if self.lookahead is LookaheadID.NEXT_TOKEN_KIND:
            if self.value is not None and type(self.value) is not TokenKind:
                raise TypeError("next-token scanner returns TokenKind or absence")
        elif type(self.value) is not bool:
            raise TypeError("registered grammar lookaheads return concrete booleans")


_MISSING = object()


class _EvolvableFrame:
    """Zero-reflection slotted clone helper for immutable ProductionFrame subclasses."""

    __slots__ = ()

    def evolve(self, **changes: Any) -> Any:
        return _evolve_slotted_frame(self, changes)


@dataclass(frozen=True, slots=True)
class ExpressionFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: ExpressionPhase
    stop_at_logical: bool
    min_precedence: int
    allow_implied_do: bool = False
    left: SyntaxBuildValue | None = None
    operator: SyntaxTokenValue | None = None
    right_min_precedence: int = 0
    right_stops_at_comparison: bool = False
    suffix: SyntaxTokenValue | None = None
    member_name: SyntaxTokenValue | None = None
    member_open: SyntaxTokenValue | None = None
    member_close: SyntaxTokenValue | None = None
    member_punctuation: tuple[SyntaxTokenValue, ...] = ()
    member_pending_keyword: SyntaxNameSyntax | SyntaxAbsent | None = None
    member_arguments: tuple[ActualArgumentProductionResult, ...] = ()
    member_parenthesized: bool = False
    member_equal_pending: bool = False
    member_indices: tuple[SyntaxBuildValue, ...] = ()
    member_range_lower: SyntaxBuildValue | None = None
    member_range_upper: SyntaxBuildValue | None = None
    member_range_colon: SyntaxTokenValue | None = None
    member_range_step_colon: SyntaxTokenValue | None = None
    substring_phase: SubstringPhase | None = None
    substring_open: SyntaxTokenValue | None = None
    substring_colon: SyntaxTokenValue | None = None
    substring_close: SyntaxTokenValue | None = None
    substring_start: SyntaxBuildValue | None = None
    substring_end: SyntaxBuildValue | None = None

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_EXPRESSION:
            raise ValueError("ExpressionFrame has a non-expression identity")
        if type(self.phase) is not ExpressionPhase:
            raise TypeError("expression phase must be registered")
        if type(self.stop_at_logical) is not bool:
            raise TypeError("stop_at_logical must be a concrete grammar control")
        if type(self.min_precedence) is not int or self.min_precedence < 0:
            raise ValueError("minimum precedence must be non-negative")
        if type(self.allow_implied_do) is not bool:
            raise TypeError("implied-do capability must be concrete")
        if self.left is not None and type(self.left) not in _SYNTAX_VALUE_TYPES:
            raise TypeError("expression frame left value is not typed syntax")
        if self.operator is not None and type(self.operator) is not SyntaxTokenValue:
            raise TypeError("expression operator must retain its typed token")
        for token in (self.suffix, self.member_name, self.member_open, self.member_close):
            if token is not None and type(token) is not SyntaxTokenValue:
                raise TypeError("expression suffix locals must retain typed tokens")
        if type(self.member_punctuation) is not tuple or any(
                type(token) is not SyntaxTokenValue for token in self.member_punctuation):
            raise TypeError("member punctuation must retain typed source tokens")
        if self.member_pending_keyword is not None and type(self.member_pending_keyword) not in (
                SyntaxNameSyntax, SyntaxAbsent):
            raise TypeError("member argument keyword must retain a typed name or absence")
        if type(self.member_arguments) is not tuple or any(
                type(actual) is not ActualArgumentProductionResult
                for actual in self.member_arguments):
            raise TypeError("member actuals must be an immutable typed result tuple")
        if type(self.member_parenthesized) is not bool or type(self.member_equal_pending) is not bool:
            raise TypeError("member actual control state must be concrete")
        if type(self.member_indices) is not tuple or any(
                type(value) not in _SYNTAX_VALUE_TYPES for value in self.member_indices):
            raise TypeError("member indices must retain typed syntax")
        for value in (self.member_range_lower, self.member_range_upper):
            if value is not None and type(value) not in _SYNTAX_VALUE_TYPES:
                raise TypeError("member range bounds must retain typed syntax")
        for token in (self.member_range_colon, self.member_range_step_colon):
            if token is not None and type(token) is not SyntaxTokenValue:
                raise TypeError("member range separators must retain typed source tokens")
        if self.substring_phase is not None and type(self.substring_phase) is not SubstringPhase:
            raise TypeError("substring phase must be registered")
        for token in (self.substring_open, self.substring_colon, self.substring_close):
            if token is not None and type(token) is not SyntaxTokenValue:
                raise TypeError("substring punctuation must retain typed tokens")
        for value in (self.substring_start, self.substring_end):
            if value is not None and type(value) not in _SYNTAX_VALUE_TYPES:
                raise TypeError("substring bounds must retain typed syntax")
        if type(self.right_min_precedence) is not int or self.right_min_precedence < 0:
            raise ValueError("right precedence must be non-negative")
        if type(self.right_stops_at_comparison) is not bool:
            raise TypeError("comparison stop flag must be concrete")

    def evolve(  # type: ignore[override]
        self,
        *,
        identity: Any = _MISSING,
        phase: Any = _MISSING,
        stop_at_logical: Any = _MISSING,
        min_precedence: Any = _MISSING,
        allow_implied_do: Any = _MISSING,
        left: Any = _MISSING,
        operator: Any = _MISSING,
        right_min_precedence: Any = _MISSING,
        right_stops_at_comparison: Any = _MISSING,
        suffix: Any = _MISSING,
        member_name: Any = _MISSING,
        member_open: Any = _MISSING,
        member_close: Any = _MISSING,
        member_punctuation: Any = _MISSING,
        member_pending_keyword: Any = _MISSING,
        member_arguments: Any = _MISSING,
        member_parenthesized: Any = _MISSING,
        member_equal_pending: Any = _MISSING,
        member_indices: Any = _MISSING,
        member_range_lower: Any = _MISSING,
        member_range_upper: Any = _MISSING,
        member_range_colon: Any = _MISSING,
        member_range_step_colon: Any = _MISSING,
        substring_phase: Any = _MISSING,
        substring_open: Any = _MISSING,
        substring_colon: Any = _MISSING,
        substring_close: Any = _MISSING,
        substring_start: Any = _MISSING,
        substring_end: Any = _MISSING,
    ) -> "ExpressionFrame":
        nf = object.__new__(ExpressionFrame)
        _EF_identity(nf, self.identity if identity is _MISSING else identity)
        _EF_phase(nf, self.phase if phase is _MISSING else phase)
        _EF_stop_at_logical(nf, self.stop_at_logical if stop_at_logical is _MISSING else stop_at_logical)
        _EF_min_precedence(nf, self.min_precedence if min_precedence is _MISSING else min_precedence)
        _EF_allow_implied_do(nf, self.allow_implied_do if allow_implied_do is _MISSING else allow_implied_do)
        _EF_left(nf, self.left if left is _MISSING else left)
        _EF_operator(nf, self.operator if operator is _MISSING else operator)
        _EF_right_min_precedence(nf, self.right_min_precedence if right_min_precedence is _MISSING else right_min_precedence)
        _EF_right_stops_at_comparison(nf, self.right_stops_at_comparison if right_stops_at_comparison is _MISSING else right_stops_at_comparison)
        _EF_suffix(nf, self.suffix if suffix is _MISSING else suffix)
        _EF_member_name(nf, self.member_name if member_name is _MISSING else member_name)
        _EF_member_open(nf, self.member_open if member_open is _MISSING else member_open)
        _EF_member_close(nf, self.member_close if member_close is _MISSING else member_close)
        _EF_member_punctuation(nf, self.member_punctuation if member_punctuation is _MISSING else member_punctuation)
        _EF_member_pending_keyword(nf, self.member_pending_keyword if member_pending_keyword is _MISSING else member_pending_keyword)
        _EF_member_arguments(nf, self.member_arguments if member_arguments is _MISSING else member_arguments)
        _EF_member_parenthesized(nf, self.member_parenthesized if member_parenthesized is _MISSING else member_parenthesized)
        _EF_member_equal_pending(nf, self.member_equal_pending if member_equal_pending is _MISSING else member_equal_pending)
        _EF_member_indices(nf, self.member_indices if member_indices is _MISSING else member_indices)
        _EF_member_range_lower(nf, self.member_range_lower if member_range_lower is _MISSING else member_range_lower)
        _EF_member_range_upper(nf, self.member_range_upper if member_range_upper is _MISSING else member_range_upper)
        _EF_member_range_colon(nf, self.member_range_colon if member_range_colon is _MISSING else member_range_colon)
        _EF_member_range_step_colon(nf, self.member_range_step_colon if member_range_step_colon is _MISSING else member_range_step_colon)
        _EF_substring_phase(nf, self.substring_phase if substring_phase is _MISSING else substring_phase)
        _EF_substring_open(nf, self.substring_open if substring_open is _MISSING else substring_open)
        _EF_substring_colon(nf, self.substring_colon if substring_colon is _MISSING else substring_colon)
        _EF_substring_close(nf, self.substring_close if substring_close is _MISSING else substring_close)
        _EF_substring_start(nf, self.substring_start if substring_start is _MISSING else substring_start)
        _EF_substring_end(nf, self.substring_end if substring_end is _MISSING else substring_end)
        return nf


_EF_identity = getattr(ExpressionFrame, "identity").__set__
_EF_phase = getattr(ExpressionFrame, "phase").__set__
_EF_stop_at_logical = getattr(ExpressionFrame, "stop_at_logical").__set__
_EF_min_precedence = getattr(ExpressionFrame, "min_precedence").__set__
_EF_allow_implied_do = getattr(ExpressionFrame, "allow_implied_do").__set__
_EF_left = getattr(ExpressionFrame, "left").__set__
_EF_operator = getattr(ExpressionFrame, "operator").__set__
_EF_right_min_precedence = getattr(ExpressionFrame, "right_min_precedence").__set__
_EF_right_stops_at_comparison = getattr(ExpressionFrame, "right_stops_at_comparison").__set__
_EF_suffix = getattr(ExpressionFrame, "suffix").__set__
_EF_member_name = getattr(ExpressionFrame, "member_name").__set__
_EF_member_open = getattr(ExpressionFrame, "member_open").__set__
_EF_member_close = getattr(ExpressionFrame, "member_close").__set__
_EF_member_punctuation = getattr(ExpressionFrame, "member_punctuation").__set__
_EF_member_pending_keyword = getattr(ExpressionFrame, "member_pending_keyword").__set__
_EF_member_arguments = getattr(ExpressionFrame, "member_arguments").__set__
_EF_member_parenthesized = getattr(ExpressionFrame, "member_parenthesized").__set__
_EF_member_equal_pending = getattr(ExpressionFrame, "member_equal_pending").__set__
_EF_member_indices = getattr(ExpressionFrame, "member_indices").__set__
_EF_member_range_lower = getattr(ExpressionFrame, "member_range_lower").__set__
_EF_member_range_upper = getattr(ExpressionFrame, "member_range_upper").__set__
_EF_member_range_colon = getattr(ExpressionFrame, "member_range_colon").__set__
_EF_member_range_step_colon = getattr(ExpressionFrame, "member_range_step_colon").__set__
_EF_substring_phase = getattr(ExpressionFrame, "substring_phase").__set__
_EF_substring_open = getattr(ExpressionFrame, "substring_open").__set__
_EF_substring_colon = getattr(ExpressionFrame, "substring_colon").__set__
_EF_substring_close = getattr(ExpressionFrame, "substring_close").__set__
_EF_substring_start = getattr(ExpressionFrame, "substring_start").__set__
_EF_substring_end = getattr(ExpressionFrame, "substring_end").__set__


@dataclass(frozen=True, slots=True)
class PrimaryFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: PrimaryPhase
    stop_at_logical: bool
    min_precedence: int
    introducer: SyntaxTokenValue | None = None
    expression: SyntaxBuildValue | None = None
    implied_do_var: SyntaxNameSyntax | None = None
    implied_do_body: tuple[SyntaxBuildValue, ...] = ()
    implied_do_start: SyntaxBuildValue | None = None
    implied_do_end: SyntaxBuildValue | None = None
    implied_do_step: SyntaxBuildValue | None = None
    implied_do_step_started: bool = False
    implied_do_equals_pending: bool = False
    implied_do_separator_consumed: bool = False
    implied_do_tokens: tuple[SyntaxTokenValue, ...] = ()
    imaginary: SyntaxBuildValue | None = None
    separator: SyntaxTokenValue | None = None
    closing: SyntaxTokenValue | None = None
    call_name: SyntaxNameSyntax | None = None
    call_open: SyntaxTokenValue | None = None
    call_keyword: SyntaxNameSyntax | SyntaxAbsent | None = None
    actuals: tuple[ActualArgumentProductionResult, ...] = ()
    call_parenthesized: bool = False
    call_parenthesized_checked: bool = False
    array_ref: bool = False
    array_dimensions: tuple[SyntaxBuildValue, ...] = ()
    array_punctuation: tuple[SyntaxTokenValue, ...] = ()
    range_start: SyntaxBuildValue | None = None
    range_end: SyntaxBuildValue | None = None
    range_step: SyntaxBuildValue | None = None
    range_colon: SyntaxTokenValue | None = None
    range_step_colon: SyntaxTokenValue | None = None
    array_constructor: bool = False
    array_close_spelling: str | None = None
    array_open: SyntaxTokenValue | None = None
    array_close: SyntaxTokenValue | None = None
    array_values: tuple[SyntaxBuildValue, ...] = ()
    array_type_checked: bool = False
    array_type_tokens: tuple[SyntaxTokenValue, ...] = ()
    array_type_spec: SyntaxBuildValue | None = None
    name_parts: tuple[SyntaxTokenValue, ...] = ()
    name_consumed: int = 0
    literal_prefix_checked: bool = False
    allow_implied_do: bool = False

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_PRIMARY:
            raise ValueError("PrimaryFrame has a non-primary identity")
        if type(self.phase) is not PrimaryPhase:
            raise TypeError("primary phase must be registered")
        if type(self.stop_at_logical) is not bool:
            raise TypeError("stop_at_logical must be a concrete grammar control")
        if type(self.min_precedence) is not int or self.min_precedence < 0:
            raise ValueError("minimum precedence must be non-negative")
        if type(self.allow_implied_do) is not bool:
            raise TypeError("implied-do capability must be concrete")
        if self.introducer is not None and type(self.introducer) is not SyntaxTokenValue:
            raise TypeError("primary introducer must retain its typed token")
        for token in (self.separator, self.closing):
            if token is not None and type(token) is not SyntaxTokenValue:
                raise TypeError("primary delimiter locals must retain typed tokens")
        if self.call_name is not None and type(self.call_name) is not SyntaxNameSyntax:
            raise TypeError("call name must retain its exact source token")
        if self.call_open is not None and type(self.call_open) is not SyntaxTokenValue:
            raise TypeError("call opening delimiter must retain its source token")
        if self.call_keyword is not None and type(self.call_keyword) not in (
                SyntaxNameSyntax, SyntaxAbsent):
            raise TypeError("call keyword must retain a typed name or absence")
        if type(self.actuals) is not tuple or any(
                type(actual) is not ActualArgumentProductionResult for actual in self.actuals):
            raise TypeError("call actuals must be an immutable typed result tuple")
        if (type(self.call_parenthesized) is not bool
                or type(self.call_parenthesized_checked) is not bool):
            raise TypeError("call actual parenthesized state must be concrete")
        if type(self.array_ref) is not bool:
            raise TypeError("array-reference classification must be concrete")
        if type(self.array_dimensions) is not tuple or any(
                type(value) not in _SYNTAX_VALUE_TYPES for value in self.array_dimensions):
            raise TypeError("array dimensions must be immutable typed syntax")
        if type(self.array_punctuation) is not tuple or any(
                type(token) is not SyntaxTokenValue for token in self.array_punctuation):
            raise TypeError("array punctuation must retain typed source tokens")
        for value in (self.range_start, self.range_end, self.range_step):
            if value is not None and type(value) not in _SYNTAX_VALUE_TYPES:
                raise TypeError("array range bounds must retain typed syntax")
        for token in (self.range_colon, self.range_step_colon):
            if token is not None and type(token) is not SyntaxTokenValue:
                raise TypeError("array range separators must retain typed tokens")
        if type(self.array_constructor) is not bool:
            raise TypeError("array constructor flag must be concrete")
        if self.array_close_spelling not in (None, "]", "/)"):
            raise ValueError("array constructor close spelling is not registered")
        for token in (self.array_open, self.array_close):
            if token is not None and type(token) is not SyntaxTokenValue:
                raise TypeError("array constructor delimiters must retain typed tokens")
        if type(self.array_values) is not tuple or any(
                type(value) not in _SYNTAX_VALUE_TYPES for value in self.array_values):
            raise TypeError("array constructor values must retain typed syntax")
        if type(self.array_type_checked) is not bool:
            raise TypeError("array constructor type-spec state must be concrete")
        if type(self.array_type_tokens) is not tuple or any(
                type(token) is not SyntaxTokenValue for token in self.array_type_tokens):
            raise TypeError("array constructor type-spec tokens must retain typed syntax")
        if self.array_type_spec is not None and type(self.array_type_spec) not in _SYNTAX_VALUE_TYPES:
            raise TypeError("array constructor type-spec must retain typed syntax")
        if type(self.name_parts) is not tuple or any(
                type(token) is not SyntaxTokenValue for token in self.name_parts):
            raise TypeError("primary name parts must retain their typed source tokens")
        if type(self.name_consumed) is not int or not 0 <= self.name_consumed <= len(self.name_parts):
            raise ValueError("primary name cursor is outside its frozen token parts")
        if type(self.literal_prefix_checked) is not bool:
            raise TypeError("literal prefix lookahead state must be concrete")
        for value in (self.expression, self.imaginary):
            if value is not None and type(value) not in _SYNTAX_VALUE_TYPES:
                raise TypeError("primary frame child must be typed syntax")
        if self.implied_do_var is not None and type(self.implied_do_var) is not SyntaxNameSyntax:
            raise TypeError("implied-do control variable must retain typed name syntax")
        if type(self.implied_do_body) is not tuple or any(
                type(value) not in _SYNTAX_VALUE_TYPES for value in self.implied_do_body):
            raise TypeError("implied-do body must retain an immutable typed item sequence")
        for value in (self.implied_do_start, self.implied_do_end, self.implied_do_step):
            if value is not None and type(value) not in _SYNTAX_VALUE_TYPES:
                raise TypeError("implied-do control values must retain typed syntax")
        if (type(self.implied_do_step_started) is not bool
                or type(self.implied_do_equals_pending) is not bool
                or type(self.implied_do_separator_consumed) is not bool):
            raise TypeError("implied-do step parser state must be concrete")
        if type(self.implied_do_tokens) is not tuple or any(
                type(token) is not SyntaxTokenValue for token in self.implied_do_tokens):
            raise TypeError("implied-do delimiters must retain typed source tokens")

    def evolve(  # type: ignore[override]
        self,
        *,
        identity: Any = _MISSING,
        phase: Any = _MISSING,
        stop_at_logical: Any = _MISSING,
        min_precedence: Any = _MISSING,
        introducer: Any = _MISSING,
        expression: Any = _MISSING,
        implied_do_var: Any = _MISSING,
        implied_do_body: Any = _MISSING,
        implied_do_start: Any = _MISSING,
        implied_do_end: Any = _MISSING,
        implied_do_step: Any = _MISSING,
        implied_do_step_started: Any = _MISSING,
        implied_do_equals_pending: Any = _MISSING,
        implied_do_separator_consumed: Any = _MISSING,
        implied_do_tokens: Any = _MISSING,
        imaginary: Any = _MISSING,
        separator: Any = _MISSING,
        closing: Any = _MISSING,
        call_name: Any = _MISSING,
        call_open: Any = _MISSING,
        call_keyword: Any = _MISSING,
        actuals: Any = _MISSING,
        call_parenthesized: Any = _MISSING,
        call_parenthesized_checked: Any = _MISSING,
        array_ref: Any = _MISSING,
        array_dimensions: Any = _MISSING,
        array_punctuation: Any = _MISSING,
        range_start: Any = _MISSING,
        range_end: Any = _MISSING,
        range_step: Any = _MISSING,
        range_colon: Any = _MISSING,
        range_step_colon: Any = _MISSING,
        array_constructor: Any = _MISSING,
        array_close_spelling: Any = _MISSING,
        array_open: Any = _MISSING,
        array_close: Any = _MISSING,
        array_values: Any = _MISSING,
        array_type_checked: Any = _MISSING,
        array_type_tokens: Any = _MISSING,
        array_type_spec: Any = _MISSING,
        name_parts: Any = _MISSING,
        name_consumed: Any = _MISSING,
        literal_prefix_checked: Any = _MISSING,
        allow_implied_do: Any = _MISSING,
    ) -> "PrimaryFrame":
        nf = object.__new__(PrimaryFrame)
        _PF_identity(nf, self.identity if identity is _MISSING else identity)
        _PF_phase(nf, self.phase if phase is _MISSING else phase)
        _PF_stop_at_logical(nf, self.stop_at_logical if stop_at_logical is _MISSING else stop_at_logical)
        _PF_min_precedence(nf, self.min_precedence if min_precedence is _MISSING else min_precedence)
        _PF_introducer(nf, self.introducer if introducer is _MISSING else introducer)
        _PF_expression(nf, self.expression if expression is _MISSING else expression)
        _PF_implied_do_var(nf, self.implied_do_var if implied_do_var is _MISSING else implied_do_var)
        _PF_implied_do_body(nf, self.implied_do_body if implied_do_body is _MISSING else implied_do_body)
        _PF_implied_do_start(nf, self.implied_do_start if implied_do_start is _MISSING else implied_do_start)
        _PF_implied_do_end(nf, self.implied_do_end if implied_do_end is _MISSING else implied_do_end)
        _PF_implied_do_step(nf, self.implied_do_step if implied_do_step is _MISSING else implied_do_step)
        _PF_implied_do_step_started(nf, self.implied_do_step_started if implied_do_step_started is _MISSING else implied_do_step_started)
        _PF_implied_do_equals_pending(nf, self.implied_do_equals_pending if implied_do_equals_pending is _MISSING else implied_do_equals_pending)
        _PF_implied_do_separator_consumed(nf, self.implied_do_separator_consumed if implied_do_separator_consumed is _MISSING else implied_do_separator_consumed)
        _PF_implied_do_tokens(nf, self.implied_do_tokens if implied_do_tokens is _MISSING else implied_do_tokens)
        _PF_imaginary(nf, self.imaginary if imaginary is _MISSING else imaginary)
        _PF_separator(nf, self.separator if separator is _MISSING else separator)
        _PF_closing(nf, self.closing if closing is _MISSING else closing)
        _PF_call_name(nf, self.call_name if call_name is _MISSING else call_name)
        _PF_call_open(nf, self.call_open if call_open is _MISSING else call_open)
        _PF_call_keyword(nf, self.call_keyword if call_keyword is _MISSING else call_keyword)
        _PF_actuals(nf, self.actuals if actuals is _MISSING else actuals)
        _PF_call_parenthesized(nf, self.call_parenthesized if call_parenthesized is _MISSING else call_parenthesized)
        _PF_call_parenthesized_checked(nf, self.call_parenthesized_checked if call_parenthesized_checked is _MISSING else call_parenthesized_checked)
        _PF_array_ref(nf, self.array_ref if array_ref is _MISSING else array_ref)
        _PF_array_dimensions(nf, self.array_dimensions if array_dimensions is _MISSING else array_dimensions)
        _PF_array_punctuation(nf, self.array_punctuation if array_punctuation is _MISSING else array_punctuation)
        _PF_range_start(nf, self.range_start if range_start is _MISSING else range_start)
        _PF_range_end(nf, self.range_end if range_end is _MISSING else range_end)
        _PF_range_step(nf, self.range_step if range_step is _MISSING else range_step)
        _PF_range_colon(nf, self.range_colon if range_colon is _MISSING else range_colon)
        _PF_range_step_colon(nf, self.range_step_colon if range_step_colon is _MISSING else range_step_colon)
        _PF_array_constructor(nf, self.array_constructor if array_constructor is _MISSING else array_constructor)
        _PF_array_close_spelling(nf, self.array_close_spelling if array_close_spelling is _MISSING else array_close_spelling)
        _PF_array_open(nf, self.array_open if array_open is _MISSING else array_open)
        _PF_array_close(nf, self.array_close if array_close is _MISSING else array_close)
        _PF_array_values(nf, self.array_values if array_values is _MISSING else array_values)
        _PF_array_type_checked(nf, self.array_type_checked if array_type_checked is _MISSING else array_type_checked)
        _PF_array_type_tokens(nf, self.array_type_tokens if array_type_tokens is _MISSING else array_type_tokens)
        _PF_array_type_spec(nf, self.array_type_spec if array_type_spec is _MISSING else array_type_spec)
        _PF_name_parts(nf, self.name_parts if name_parts is _MISSING else name_parts)
        _PF_name_consumed(nf, self.name_consumed if name_consumed is _MISSING else name_consumed)
        _PF_literal_prefix_checked(nf, self.literal_prefix_checked if literal_prefix_checked is _MISSING else literal_prefix_checked)
        _PF_allow_implied_do(nf, self.allow_implied_do if allow_implied_do is _MISSING else allow_implied_do)
        return nf


_PF_identity = getattr(PrimaryFrame, "identity").__set__
_PF_phase = getattr(PrimaryFrame, "phase").__set__
_PF_stop_at_logical = getattr(PrimaryFrame, "stop_at_logical").__set__
_PF_min_precedence = getattr(PrimaryFrame, "min_precedence").__set__
_PF_introducer = getattr(PrimaryFrame, "introducer").__set__
_PF_expression = getattr(PrimaryFrame, "expression").__set__
_PF_implied_do_var = getattr(PrimaryFrame, "implied_do_var").__set__
_PF_implied_do_body = getattr(PrimaryFrame, "implied_do_body").__set__
_PF_implied_do_start = getattr(PrimaryFrame, "implied_do_start").__set__
_PF_implied_do_end = getattr(PrimaryFrame, "implied_do_end").__set__
_PF_implied_do_step = getattr(PrimaryFrame, "implied_do_step").__set__
_PF_implied_do_step_started = getattr(PrimaryFrame, "implied_do_step_started").__set__
_PF_implied_do_equals_pending = getattr(PrimaryFrame, "implied_do_equals_pending").__set__
_PF_implied_do_separator_consumed = getattr(PrimaryFrame, "implied_do_separator_consumed").__set__
_PF_implied_do_tokens = getattr(PrimaryFrame, "implied_do_tokens").__set__
_PF_imaginary = getattr(PrimaryFrame, "imaginary").__set__
_PF_separator = getattr(PrimaryFrame, "separator").__set__
_PF_closing = getattr(PrimaryFrame, "closing").__set__
_PF_call_name = getattr(PrimaryFrame, "call_name").__set__
_PF_call_open = getattr(PrimaryFrame, "call_open").__set__
_PF_call_keyword = getattr(PrimaryFrame, "call_keyword").__set__
_PF_actuals = getattr(PrimaryFrame, "actuals").__set__
_PF_call_parenthesized = getattr(PrimaryFrame, "call_parenthesized").__set__
_PF_call_parenthesized_checked = getattr(PrimaryFrame, "call_parenthesized_checked").__set__
_PF_array_ref = getattr(PrimaryFrame, "array_ref").__set__
_PF_array_dimensions = getattr(PrimaryFrame, "array_dimensions").__set__
_PF_array_punctuation = getattr(PrimaryFrame, "array_punctuation").__set__
_PF_range_start = getattr(PrimaryFrame, "range_start").__set__
_PF_range_end = getattr(PrimaryFrame, "range_end").__set__
_PF_range_step = getattr(PrimaryFrame, "range_step").__set__
_PF_range_colon = getattr(PrimaryFrame, "range_colon").__set__
_PF_range_step_colon = getattr(PrimaryFrame, "range_step_colon").__set__
_PF_array_constructor = getattr(PrimaryFrame, "array_constructor").__set__
_PF_array_close_spelling = getattr(PrimaryFrame, "array_close_spelling").__set__
_PF_array_open = getattr(PrimaryFrame, "array_open").__set__
_PF_array_close = getattr(PrimaryFrame, "array_close").__set__
_PF_array_values = getattr(PrimaryFrame, "array_values").__set__
_PF_array_type_checked = getattr(PrimaryFrame, "array_type_checked").__set__
_PF_array_type_tokens = getattr(PrimaryFrame, "array_type_tokens").__set__
_PF_array_type_spec = getattr(PrimaryFrame, "array_type_spec").__set__
_PF_name_parts = getattr(PrimaryFrame, "name_parts").__set__
_PF_name_consumed = getattr(PrimaryFrame, "name_consumed").__set__
_PF_literal_prefix_checked = getattr(PrimaryFrame, "literal_prefix_checked").__set__
_PF_allow_implied_do = getattr(PrimaryFrame, "allow_implied_do").__set__


@dataclass(frozen=True, slots=True)
class LiteralFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: LiteralPhase
    prefix: SyntaxTokenValue | None = None

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_LITERAL:
            raise ValueError("LiteralFrame has a non-literal identity")
        if type(self.phase) is not LiteralPhase:
            raise TypeError("literal phase must be registered")
        if self.prefix is not None and type(self.prefix) is not SyntaxTokenValue:
            raise TypeError("literal prefix must retain its typed source token")


@dataclass(frozen=True, slots=True)
class TypeKindFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: TypeKindPhase
    base_type: str
    opening: SyntaxTokenValue | None = None
    star: SyntaxTokenValue | None = None
    keyword: SyntaxNameSyntax | None = None
    equals: SyntaxTokenValue | None = None
    comma: SyntaxTokenValue | None = None
    marker: SyntaxTokenValue | None = None
    expression: SyntaxBuildValue | None = None
    closing: SyntaxTokenValue | None = None
    syntax_items: tuple[SyntaxBuildValue, ...] = ()

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_TYPE_KIND:
            raise ValueError("TypeKindFrame has a non-type-kind identity")
        if type(self.phase) is not TypeKindPhase:
            raise TypeError("type-kind phase must be registered")
        if type(self.base_type) is not str or not self.base_type:
            raise TypeError("type-kind frame requires concrete base spelling")
        for token in (self.opening, self.star, self.equals, self.closing):
            if token is not None and type(token) is not SyntaxTokenValue:
                raise TypeError("type-kind delimiters must retain typed tokens")
        if self.keyword is not None and type(self.keyword) is not SyntaxNameSyntax:
            raise TypeError("type-kind keyword must retain source name syntax")
        if self.expression is not None and type(self.expression) not in _SYNTAX_VALUE_TYPES:
            raise TypeError("type selector expression must retain typed syntax")
        if type(self.syntax_items) is not tuple or any(
                type(value) not in _SYNTAX_VALUE_TYPES for value in self.syntax_items):
            raise TypeError("type selector punctuation must be an immutable typed tuple")


@dataclass(frozen=True, slots=True)
class LengthValueFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: LengthValuePhase
    marker: SyntaxTokenValue | None = None
    expression: SyntaxBuildValue | None = None

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_LEN_VALUE:
            raise ValueError("LengthValueFrame has a non-length-value identity")
        if type(self.phase) is not LengthValuePhase:
            raise TypeError("length-value phase must be registered")
        if self.marker is not None and type(self.marker) is not SyntaxTokenValue:
            raise TypeError("length marker must retain its typed source token")
        if self.expression is not None and type(self.expression) not in _SYNTAX_VALUE_TYPES:
            raise TypeError("length expression must retain typed syntax")


@dataclass(frozen=True, slots=True)
class CharacterLengthFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: CharacterLengthPhase
    star: SyntaxTokenValue | None = None
    opening: SyntaxTokenValue | None = None
    closing: SyntaxTokenValue | None = None
    keyword: SyntaxNameSyntax | None = None
    equals: SyntaxTokenValue | None = None
    comma: SyntaxTokenValue | None = None
    marker: SyntaxTokenValue | None = None
    category: str | None = None
    star_parens: bool = False
    length_value: SyntaxBuildValue | None = None
    kind_value: SyntaxBuildValue | None = None
    syntax_items: tuple[SyntaxBuildValue, ...] = ()

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_CHARACTER_LENGTH:
            raise ValueError("CharacterLengthFrame has a non-character-length identity")
        if type(self.phase) is not CharacterLengthPhase:
            raise TypeError("character-length phase must be registered")
        for token in (self.star, self.opening, self.closing, self.equals,
                      self.comma, self.marker):
            if token is not None and type(token) is not SyntaxTokenValue:
                raise TypeError("character-length punctuation must retain source tokens")
        if self.keyword is not None and type(self.keyword) is not SyntaxNameSyntax:
            raise TypeError("character-length keyword must retain source name syntax")
        if self.category is not None and self.category not in ("LEN", "KIND", "POSITIONAL"):
            raise ValueError("character-length selector category is not registered")
        if type(self.star_parens) is not bool:
            raise TypeError("character star-parenthesis state must be concrete")
        for value in (self.length_value, self.kind_value):
            if value is not None and type(value) not in _SYNTAX_VALUE_TYPES:
                raise TypeError("character selector values must retain typed syntax")
        if type(self.syntax_items) is not tuple or any(
                type(value) not in _SYNTAX_VALUE_TYPES for value in self.syntax_items):
            raise TypeError("character-length syntax must be an immutable typed tuple")


@dataclass(frozen=True, slots=True)
class ExpressionListFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: ExpressionListPhase
    allow_implied_do: bool
    allow_keywords: bool
    keyword_offset: int
    items: tuple[ActualArgumentProductionResult, ...] = ()
    pending_keyword: SyntaxNameSyntax | SyntaxAbsent | None = None
    expression: SyntaxBuildValue | None = None
    parenthesized: bool = False
    lower: SyntaxBuildValue | None = None
    range_upper: SyntaxBuildValue | None = None
    range_step: SyntaxBuildValue | None = None
    range_colon: SyntaxTokenValue | None = None
    range_step_colon: SyntaxTokenValue | None = None
    just_comma: bool = False
    pending_by_val: SyntaxTokenValue | None = None
    by_val_depth: int = 0
    stop_at_return_depth: int = -1
    choice_path_depth: int = -1

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_EXPRESSION_LIST:
            raise ValueError("ExpressionListFrame has a non-list identity")
        if (type(self.stop_at_return_depth) is not int
                or type(self.choice_path_depth) is not int):
            raise TypeError("expression-list choice bounds must be integers")
        if type(self.phase) is not ExpressionListPhase:
            raise TypeError("expression-list phase must be registered")
        if type(self.allow_implied_do) is not bool or type(self.allow_keywords) is not bool:
            raise TypeError("expression-list grammar capabilities must be concrete")
        if type(self.keyword_offset) is not int or self.keyword_offset < 0:
            raise ValueError("expression-list keyword offset must be non-negative")
        if type(self.items) is not tuple or any(
                type(item) is not ActualArgumentProductionResult for item in self.items):
            raise TypeError("expression-list items must retain typed actual results")
        if self.pending_keyword is not None and type(self.pending_keyword) not in (
                SyntaxNameSyntax, SyntaxAbsent):
            raise TypeError("expression-list keyword must retain typed name or absence")
        for value in (self.expression, self.lower, self.range_upper, self.range_step):
            if value is not None and type(value) not in _SYNTAX_VALUE_TYPES:
                raise TypeError("expression-list values must retain typed syntax")
        if type(self.parenthesized) is not bool or type(self.just_comma) is not bool:
            raise TypeError("expression-list local controls must be concrete")
        for token in (self.range_colon, self.range_step_colon):
            if token is not None and type(token) is not SyntaxTokenValue:
                raise TypeError("expression-list range separators must retain source tokens")


class TypeParameterKeywordPhase(Enum):
    ENTER = "enter"
    NAME = "name"
    EQUALS = "equals"
    FINISH = "finish"


@dataclass(frozen=True, slots=True)
class TypeParameterKeywordFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: TypeParameterKeywordPhase
    name: SyntaxNameSyntax | None = None
    equals: SyntaxTokenValue | None = None

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_TYPE_PARAMETER_KEYWORD:
            raise ValueError("type parameter keyword frame has wrong identity")
        if type(self.phase) is not TypeParameterKeywordPhase:
            raise TypeError("type parameter keyword phase must be registered")
        if self.name is not None and type(self.name) is not SyntaxNameSyntax:
            raise TypeError("type parameter keyword must retain source name")
        if self.equals is not None and type(self.equals) is not SyntaxTokenValue:
            raise TypeError("type parameter equals must retain source token")


@dataclass(frozen=True, slots=True)
class TypeSpecFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: TypeSpecPhase
    base_tokens: tuple[SyntaxTokenValue, ...] = ()
    base_type: str = ""
    derived_open: SyntaxTokenValue | None = None
    derived_name: SyntaxTokenValue | None = None
    derived_close: SyntaxTokenValue | None = None
    selector: SelectorProductionResult | SyntaxChoice | None = None
    separator_tokens: tuple[SyntaxTokenValue, ...] = ()
    is_polymorphic: bool = False
    parameter_items: tuple[SyntaxBuildValue, ...] = ()
    parameter_clause: SyntaxBuildValue | None = None
    parameter_keyword: SyntaxNameSyntax | None = None
    parameter_equals: SyntaxTokenValue | None = None

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_TYPE_SPEC_TOKENS:
            raise ValueError("TypeSpecFrame has a non-type-spec identity")
        if type(self.phase) is not TypeSpecPhase:
            raise TypeError("type-spec phase must be registered")
        if type(self.base_tokens) is not tuple or any(
                type(token) is not SyntaxTokenValue for token in self.base_tokens):
            raise TypeError("type-spec base must retain typed source tokens")
        if type(self.base_type) is not str:
            raise TypeError("type-spec normalized base must be a string")
        for token in (self.derived_open, self.derived_name, self.derived_close):
            if token is not None and type(token) is not SyntaxTokenValue:
                raise TypeError("derived type delimiters/name must retain source tokens")
        if self.derived_name is not None and type(self.derived_name) is not SyntaxTokenValue:
            raise TypeError("derived type name must retain its source token")
        if self.selector is not None and type(self.selector) not in (
                SelectorProductionResult, SyntaxChoice):
            raise TypeError("type-spec selector must retain a typed selector result")
        if type(self.separator_tokens) is not tuple or any(
                type(token) is not SyntaxTokenValue for token in self.separator_tokens):
            raise TypeError("type-spec separator must retain typed source tokens")
        if type(self.is_polymorphic) is not bool:
            raise TypeError("type-spec polymorphism marker must be concrete")
        if type(self.parameter_items) is not tuple or any(
                type(value) not in _SYNTAX_VALUE_TYPES for value in self.parameter_items):
            raise TypeError("type parameters must retain immutable source syntax")
        if self.parameter_clause is not None and type(self.parameter_clause) not in _SYNTAX_VALUE_TYPES:
            raise TypeError("type parameter clause must retain typed syntax")
        if self.parameter_keyword is not None and type(self.parameter_keyword) is not SyntaxNameSyntax:
            raise TypeError("type parameter keyword must retain source name syntax")
        if self.parameter_equals is not None and type(self.parameter_equals) is not SyntaxTokenValue:
            raise TypeError("type parameter equals must retain source token syntax")


class SimpleStatementPhase(Enum):
    ENTER = "enter"
    WAIT_LEAF_END = "wait_leaf_end"
    WAIT_STOP_EXPR = "wait_stop_expr"
    WAIT_ASSIGN_LHS = "wait_assign_lhs"
    AFTER_ASSIGN_LHS = "after_assign_lhs"
    WAIT_ASSIGN_RHS = "wait_assign_rhs"
    WAIT_LIST_ITEM = "wait_list_item"
    WAIT_GOTO_EXPR = "wait_goto_expr"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class SimpleStatementFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: SimpleStatementPhase
    stmt_label: int = 0
    is_error_stop: bool = False
    is_pointer_assign: bool = False
    lhs: SyntaxBuildValue | None = None
    leaf_kind: str = ""
    leaf_name: str = ""
    leaf_int: int = 0
    consume_eol: bool = False
    allow_case_boundary: bool = False
    allow_type_guard_boundary: bool = False
    pending_result: SyntaxNode | None = None
    list_items: tuple[SyntaxBuildValue, ...] = ()
    extra_labels: tuple[int, ...] = ()
    stat_var: str = ""
    errmsg_expr: SyntaxBuildValue | None = None
    start_line: int = 0
    start_col: int = 0

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_SIMPLE_STATEMENT:
            raise ValueError("SimpleStatementFrame has a non-statement identity")
        if type(self.phase) is not SimpleStatementPhase:
            raise TypeError("simple-statement phase must be registered")
        if type(self.stmt_label) is not int or self.stmt_label < 0:
            raise ValueError("statement label must be a non-negative integer")
        if (type(self.is_error_stop) is not bool or type(self.is_pointer_assign) is not bool
                or type(self.consume_eol) is not bool or type(self.allow_case_boundary) is not bool
                or type(self.allow_type_guard_boundary) is not bool):
            raise TypeError("simple-statement flags must be concrete booleans")
        if self.lhs is not None and type(self.lhs) not in _SYNTAX_VALUE_TYPES:
            raise TypeError("simple-statement lhs must retain typed syntax")
        if self.pending_result is not None and type(self.pending_result) is not SyntaxNode:
            raise TypeError("simple-statement pending_result must be a SyntaxNode")
        if (type(self.leaf_kind) is not str or type(self.leaf_name) is not str
                or type(self.leaf_int) is not int or type(self.stat_var) is not str):
            raise TypeError("simple-statement leaf locals must be concrete scalars")
        if type(self.list_items) is not tuple or any(
                type(v) not in _SYNTAX_VALUE_TYPES for v in self.list_items):
            raise TypeError("simple-statement list_items must retain typed syntax")
        if type(self.extra_labels) is not tuple or any(type(v) is not int for v in self.extra_labels):
            raise TypeError("simple-statement extra_labels must be integer tuple")
        if self.errmsg_expr is not None and type(self.errmsg_expr) not in _SYNTAX_VALUE_TYPES:
            raise TypeError("simple-statement errmsg_expr must retain typed syntax")

    def evolve(  # type: ignore[override]
        self,
        *,
        identity: Any = _MISSING,
        phase: Any = _MISSING,
        stmt_label: Any = _MISSING,
        is_error_stop: Any = _MISSING,
        is_pointer_assign: Any = _MISSING,
        lhs: Any = _MISSING,
        leaf_kind: Any = _MISSING,
        leaf_name: Any = _MISSING,
        leaf_int: Any = _MISSING,
        consume_eol: Any = _MISSING,
        allow_case_boundary: Any = _MISSING,
        allow_type_guard_boundary: Any = _MISSING,
        pending_result: Any = _MISSING,
        list_items: Any = _MISSING,
        extra_labels: Any = _MISSING,
        stat_var: Any = _MISSING,
        errmsg_expr: Any = _MISSING,
        start_line: Any = _MISSING,
        start_col: Any = _MISSING,
    ) -> "SimpleStatementFrame":
        nf = object.__new__(SimpleStatementFrame)
        _SSF_identity(nf, self.identity if identity is _MISSING else identity)
        _SSF_phase(nf, self.phase if phase is _MISSING else phase)
        _SSF_stmt_label(nf, self.stmt_label if stmt_label is _MISSING else stmt_label)
        _SSF_is_error_stop(nf, self.is_error_stop if is_error_stop is _MISSING else is_error_stop)
        _SSF_is_pointer_assign(nf, self.is_pointer_assign if is_pointer_assign is _MISSING else is_pointer_assign)
        _SSF_lhs(nf, self.lhs if lhs is _MISSING else lhs)
        _SSF_leaf_kind(nf, self.leaf_kind if leaf_kind is _MISSING else leaf_kind)
        _SSF_leaf_name(nf, self.leaf_name if leaf_name is _MISSING else leaf_name)
        _SSF_leaf_int(nf, self.leaf_int if leaf_int is _MISSING else leaf_int)
        _SSF_consume_eol(nf, self.consume_eol if consume_eol is _MISSING else consume_eol)
        _SSF_allow_case_boundary(nf, self.allow_case_boundary if allow_case_boundary is _MISSING else allow_case_boundary)
        _SSF_allow_type_guard_boundary(nf, self.allow_type_guard_boundary if allow_type_guard_boundary is _MISSING else allow_type_guard_boundary)
        _SSF_pending_result(nf, self.pending_result if pending_result is _MISSING else pending_result)
        _SSF_list_items(nf, self.list_items if list_items is _MISSING else list_items)
        _SSF_extra_labels(nf, self.extra_labels if extra_labels is _MISSING else extra_labels)
        _SSF_stat_var(nf, self.stat_var if stat_var is _MISSING else stat_var)
        _SSF_errmsg_expr(nf, self.errmsg_expr if errmsg_expr is _MISSING else errmsg_expr)
        _SSF_start_line(nf, self.start_line if start_line is _MISSING else start_line)
        _SSF_start_col(nf, self.start_col if start_col is _MISSING else start_col)
        return nf


_SSF_identity = getattr(SimpleStatementFrame, "identity").__set__
_SSF_phase = getattr(SimpleStatementFrame, "phase").__set__
_SSF_stmt_label = getattr(SimpleStatementFrame, "stmt_label").__set__
_SSF_is_error_stop = getattr(SimpleStatementFrame, "is_error_stop").__set__
_SSF_is_pointer_assign = getattr(SimpleStatementFrame, "is_pointer_assign").__set__
_SSF_lhs = getattr(SimpleStatementFrame, "lhs").__set__
_SSF_leaf_kind = getattr(SimpleStatementFrame, "leaf_kind").__set__
_SSF_leaf_name = getattr(SimpleStatementFrame, "leaf_name").__set__
_SSF_leaf_int = getattr(SimpleStatementFrame, "leaf_int").__set__
_SSF_consume_eol = getattr(SimpleStatementFrame, "consume_eol").__set__
_SSF_allow_case_boundary = getattr(SimpleStatementFrame, "allow_case_boundary").__set__
_SSF_allow_type_guard_boundary = getattr(SimpleStatementFrame, "allow_type_guard_boundary").__set__
_SSF_pending_result = getattr(SimpleStatementFrame, "pending_result").__set__
_SSF_list_items = getattr(SimpleStatementFrame, "list_items").__set__
_SSF_extra_labels = getattr(SimpleStatementFrame, "extra_labels").__set__
_SSF_stat_var = getattr(SimpleStatementFrame, "stat_var").__set__
_SSF_errmsg_expr = getattr(SimpleStatementFrame, "errmsg_expr").__set__
_SSF_start_line = getattr(SimpleStatementFrame, "start_line").__set__
_SSF_start_col = getattr(SimpleStatementFrame, "start_col").__set__


class IfConstructPhase(Enum):
    ENTER = "enter"
    WAIT_COND = "wait_cond"
    AFTER_COND = "after_cond"
    WAIT_ARITH_IF = "wait_arith_if"
    WAIT_SINGLE_STMT = "wait_single_stmt"
    BODY_LOOP = "body_loop"
    AFTER_BODY_CHILD = "after_body_child"
    WAIT_ELSEIF_COND = "wait_elseif_cond"
    AFTER_ELSEIF_COND = "after_elseif_cond"
    ELSE_BODY_LOOP = "else_body_loop"
    AFTER_ELSE_CHILD = "after_else_child"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class IfConstructFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: IfConstructPhase
    stmt_label: int = 0
    construct_name: str = ""
    condition: SyntaxBuildValue | None = None
    then_body: tuple[SyntaxBuildValue, ...] = ()
    elseif_branches: tuple[tuple[SyntaxBuildValue, tuple[SyntaxBuildValue, ...]], ...] = ()
    current_elseif_cond: SyntaxBuildValue | None = None
    current_elseif_body: tuple[SyntaxBuildValue, ...] = ()
    else_body: tuple[SyntaxBuildValue, ...] = ()
    in_else: bool = False
    in_elseif: bool = False
    endif_label: int = 0
    arith_labels: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_IF_CONSTRUCT:
            raise ValueError("IfConstructFrame has a non-IF identity")
        if type(self.phase) is not IfConstructPhase:
            raise TypeError("if-construct phase must be registered")
        if type(self.stmt_label) is not int or self.stmt_label < 0:
            raise ValueError("if-construct stmt_label must be non-negative")
        if type(self.endif_label) is not int or self.endif_label < 0:
            raise ValueError("if-construct endif_label must be non-negative")
        if type(self.arith_labels) is not tuple or any(type(v) is not int for v in self.arith_labels):
            raise TypeError("if-construct arith_labels must be integer tuple")
        if type(self.construct_name) is not str:
            raise TypeError("if-construct name must be a string")
        if type(self.in_else) is not bool or type(self.in_elseif) is not bool:
            raise TypeError("if-construct branch state must be concrete")
        for val in (self.condition, self.current_elseif_cond):
            if val is not None and type(val) not in _SYNTAX_VALUE_TYPES:
                raise TypeError("if-construct condition must retain typed syntax")
        for seq in (self.then_body, self.current_elseif_body, self.else_body):
            if type(seq) is not tuple or any(type(v) not in _SYNTAX_VALUE_TYPES for v in seq):
                raise TypeError("if-construct body must retain typed syntax")
        if type(self.elseif_branches) is not tuple:
            raise TypeError("if-construct elseif_branches must be an immutable tuple")
        for cond, body in self.elseif_branches:
            if type(cond) not in _SYNTAX_VALUE_TYPES or type(body) is not tuple or any(
                    type(v) not in _SYNTAX_VALUE_TYPES for v in body):
                raise TypeError("if-construct elseif branch must retain typed syntax")


class DoConstructPhase(Enum):
    ENTER = "enter"
    CONTROL = "control"
    CONCURRENT_HEADER = "concurrent_header"
    CONCURRENT_START = "concurrent_start"
    CONCURRENT_END = "concurrent_end"
    CONCURRENT_STEP = "concurrent_step"
    CONCURRENT_MASK = "concurrent_mask"
    CONCURRENT_TAIL = "concurrent_tail"
    WAIT_START = "wait_start"
    WAIT_END = "wait_end"
    WAIT_STEP = "wait_step"
    WAIT_WHILE_COND = "wait_while_cond"
    BODY_LOOP = "body_loop"
    AFTER_BODY_CHILD = "after_body_child"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class DoConstructFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: DoConstructPhase
    stmt_label: int = 0
    end_label: int = 0
    construct_name: str = ""
    var_name: str = ""
    start_expr: SyntaxBuildValue | None = None
    end_expr: SyntaxBuildValue | None = None
    step_expr: SyntaxBuildValue | None = None
    is_do_while: bool = False
    while_cond: SyntaxBuildValue | None = None
    body: tuple[SyntaxBuildValue, ...] = ()
    paren_depth: int = 0
    concurrent_controls: tuple[tuple[str, SyntaxBuildValue, SyntaxBuildValue, SyntaxBuildValue | None], ...] = ()
    concurrent_mask: SyntaxBuildValue | None = None
    cur_conc_var: str = ""
    cur_conc_start: SyntaxBuildValue | None = None
    cur_conc_end: SyntaxBuildValue | None = None

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_DO_CONSTRUCT:
            raise ValueError("DoConstructFrame has a non-DO identity")
        if type(self.phase) is not DoConstructPhase:
            raise TypeError("do-construct phase must be registered")
        if type(self.stmt_label) is not int or self.stmt_label < 0:
            raise ValueError("do-construct stmt_label must be non-negative")
        if type(self.end_label) is not int or self.end_label < 0:
            raise ValueError("do-construct end_label must be non-negative")
        if type(self.construct_name) is not str or type(self.var_name) is not str or type(self.cur_conc_var) is not str:
            raise TypeError("do-construct names must be concrete strings")
        if type(self.is_do_while) is not bool:
            raise TypeError("do-construct while flag must be concrete")
        for val in (self.start_expr, self.end_expr, self.step_expr, self.while_cond,
                    self.concurrent_mask, self.cur_conc_start, self.cur_conc_end):
            if val is not None and type(val) not in _SYNTAX_VALUE_TYPES:
                raise TypeError("do-construct expression must retain typed syntax")
        if type(self.concurrent_controls) is not tuple or any(
                type(cv) is not str or type(cs) not in _SYNTAX_VALUE_TYPES
                or type(ce) not in _SYNTAX_VALUE_TYPES
                or (cst is not None and type(cst) not in _SYNTAX_VALUE_TYPES)
                for cv, cs, ce, cst in self.concurrent_controls):
            raise TypeError("do-construct concurrent_controls must retain typed syntax")
        if type(self.body) is not tuple or any(
                type(v) not in _SYNTAX_VALUE_TYPES for v in self.body):
            raise TypeError("do-construct body must retain typed syntax")


class StatementBodyPhase(Enum):
    NEXT_STMT = "next_stmt"
    AFTER_STMT = "after_stmt"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class StatementBodyFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: StatementBodyPhase
    items: tuple[SyntaxBuildValue, ...] = ()
    allow_type_guard_boundary: bool = False
    stop_at_return_depth: int = -1
    choice_path_depth: int = -1
    is_contains_body: bool = False
    is_program_file_body: bool = False

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_STATEMENT_BODY:
            raise ValueError("StatementBodyFrame has a non-body identity")
        if type(self.phase) is not StatementBodyPhase:
            raise TypeError("statement-body phase must be registered")
        if type(self.allow_type_guard_boundary) is not bool:
            raise TypeError("statement-body allow_type_guard_boundary must be concrete")
        if type(self.stop_at_return_depth) is not int:
            raise TypeError("statement-body stop_at_return_depth must be an integer")
        if type(self.choice_path_depth) is not int:
            raise TypeError("statement-body choice_path_depth must be an integer")
        if type(self.is_contains_body) is not bool:
            raise TypeError("statement-body is_contains_body must be concrete")
        if type(self.is_program_file_body) is not bool:
            raise TypeError("statement-body is_program_file_body must be concrete")
        if type(self.items) is not tuple or any(
                type(v) not in _SYNTAX_VALUE_TYPES for v in self.items):
            raise TypeError("statement-body items must retain typed syntax")


class SelectCasePhase(Enum):
    ENTER = "enter"
    WAIT_EXPR = "wait_expr"
    AFTER_EXPR = "after_expr"
    BODY_LOOP = "body_loop"
    AFTER_CHILD = "after_child"
    CASE_HEADER = "case_header"
    WAIT_CASE_VAL = "wait_case_val"
    WAIT_CASE_HI = "wait_case_hi"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class SelectCaseFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: SelectCasePhase
    stmt_label: int = 0
    construct_name: str = ""
    expr: SyntaxBuildValue | None = None
    cases: tuple[tuple[tuple[tuple[SyntaxBuildValue, SyntaxBuildValue], ...], tuple[SyntaxBuildValue, ...]], ...] = ()
    default_body: tuple[SyntaxBuildValue, ...] = ()
    has_current_case: bool = False
    in_default: bool = False
    current_selectors: tuple[tuple[SyntaxBuildValue, SyntaxBuildValue], ...] = ()
    current_low: SyntaxBuildValue | None = None
    current_body: tuple[SyntaxBuildValue, ...] = ()
    end_label: int = 0

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_SELECT_CASE:
            raise ValueError("SelectCaseFrame has a non-SELECT identity")
        if type(self.phase) is not SelectCasePhase:
            raise TypeError("select-case phase must be registered")
        if type(self.stmt_label) is not int or type(self.end_label) is not int:
            raise TypeError("select-case labels must be integers")
        if type(self.construct_name) is not str:
            raise TypeError("select-case construct_name must be a string")
        if type(self.has_current_case) is not bool or type(self.in_default) is not bool:
            raise TypeError("select-case branch flags must be concrete")
        for val in (self.expr, self.current_low):
            if val is not None and type(val) not in _SYNTAX_VALUE_TYPES:
                raise TypeError("select-case expression must retain typed syntax")
        for seq in (self.default_body, self.current_body):
            if type(seq) is not tuple or any(type(v) not in _SYNTAX_VALUE_TYPES for v in seq):
                raise TypeError("select-case body must retain typed syntax")


class WhereConstructPhase(Enum):
    ENTER = "enter"
    WAIT_MASK = "wait_mask"
    AFTER_MASK = "after_mask"
    WAIT_SINGLE_STMT = "wait_single_stmt"
    BODY_LOOP = "body_loop"
    AFTER_CHILD = "after_child"
    ELSEWHERE_HEADER = "elsewhere_header"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class WhereConstructFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: WhereConstructPhase
    stmt_label: int = 0
    construct_name: str = ""
    mask_expr: SyntaxBuildValue | None = None
    body: tuple[SyntaxBuildValue, ...] = ()
    elsewhere_body: tuple[SyntaxBuildValue, ...] = ()
    in_elsewhere: bool = False
    elsewhere_mask: SyntaxBuildValue | None = None
    cur_elsewhere_body: tuple[SyntaxBuildValue, ...] = ()
    has_masked_elsewhere: bool = False

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_WHERE_CONSTRUCT:
            raise ValueError("WhereConstructFrame has a non-WHERE identity")
        if type(self.phase) is not WhereConstructPhase:
            raise TypeError("where-construct phase must be registered")
        if type(self.stmt_label) is not int or type(self.construct_name) is not str:
            raise TypeError("where-construct metadata must be scalar")
        if type(self.in_elsewhere) is not bool or type(self.has_masked_elsewhere) is not bool:
            raise TypeError("where-construct branch flag must be concrete")
        for expr_v in (self.mask_expr, self.elsewhere_mask):
            if expr_v is not None and type(expr_v) not in _SYNTAX_VALUE_TYPES:
                raise TypeError("where-construct mask must retain typed syntax")
        for seq in (self.body, self.elsewhere_body, self.cur_elsewhere_body):
            if type(seq) is not tuple or any(type(v) not in _SYNTAX_VALUE_TYPES for v in seq):
                raise TypeError("where-construct body must retain typed syntax")


class BlockConstructPhase(Enum):
    ENTER = "enter"
    BODY_LOOP = "body_loop"
    AFTER_CHILD = "after_child"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class BlockConstructFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: BlockConstructPhase
    stmt_label: int = 0
    name: str = ""
    body: tuple[SyntaxBuildValue, ...] = ()

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_BLOCK_CONSTRUCT:
            raise ValueError("BlockConstructFrame has a non-BLOCK identity")
        if type(self.phase) is not BlockConstructPhase:
            raise TypeError("block-construct phase must be registered")
        if type(self.stmt_label) is not int or type(self.name) is not str:
            raise TypeError("block-construct metadata must be scalar")
        if type(self.body) is not tuple or any(type(v) not in _SYNTAX_VALUE_TYPES for v in self.body):
            raise TypeError("block-construct body must retain typed syntax")


class AssociateConstructPhase(Enum):
    ENTER = "enter"
    ASSOC_HEADER = "assoc_header"
    WAIT_TARGET = "wait_target"
    AFTER_TARGET = "after_target"
    BODY_LOOP = "body_loop"
    AFTER_CHILD = "after_child"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class AssociateConstructFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: AssociateConstructPhase
    stmt_label: int = 0
    name: str = ""
    current_assoc_name: str = ""
    current_paren: bool = False
    associations: tuple[tuple[str, SyntaxBuildValue, bool], ...] = ()
    body: tuple[SyntaxBuildValue, ...] = ()
    end_label: int = 0

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_ASSOCIATE_CONSTRUCT:
            raise ValueError("AssociateConstructFrame has a non-ASSOCIATE identity")
        if type(self.phase) is not AssociateConstructPhase:
            raise TypeError("associate-construct phase must be registered")
        if (type(self.stmt_label) is not int or type(self.name) is not str
                or type(self.end_label) is not int
                or type(self.current_assoc_name) is not str or type(self.current_paren) is not bool):
            raise TypeError("associate-construct metadata must be scalar")
        if type(self.body) is not tuple or any(type(v) not in _SYNTAX_VALUE_TYPES for v in self.body):
            raise TypeError("associate-construct body must retain typed syntax")


class CallStmtPhase(Enum):
    ENTER = "enter"
    WAIT_NAME = "wait_name"
    WAIT_SUBSCRIPT = "wait_subscript"
    WAIT_ARGS = "wait_args"
    WAIT_ALT_LABEL = "wait_alt_label"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class CallStmtFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: CallStmtPhase
    stmt_label: int = 0
    name: str = ""
    args: SyntaxBuildValue | None = None
    call_args_items: tuple[SyntaxBuildValue, ...] = ()
    alt_labels: tuple[int, ...] = ()
    pending_kw: str = ""
    called_via: SyntaxBuildValue | None = None
    name_token: SyntaxTokenValue | None = None
    via_subscript_open: SyntaxTokenValue | None = None
    via_member_token: SyntaxTokenValue | None = None

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_CALL_STMT:
            raise ValueError("CallStmtFrame has a non-CALL identity")
        if type(self.phase) is not CallStmtPhase:
            raise TypeError("call-stmt phase must be registered")
        if type(self.stmt_label) is not int or type(self.name) is not str:
            raise TypeError("call-stmt metadata must be scalar")
        if self.args is not None and type(self.args) not in _SYNTAX_VALUE_TYPES:
            raise TypeError("call-stmt args must retain typed syntax")
        for tok in (self.via_subscript_open, self.via_member_token):
            if tok is not None and type(tok) is not SyntaxTokenValue:
                raise TypeError("call-stmt designator delimiters must retain typed source tokens")


class DeclarationPhase(Enum):
    ENTER = "enter"
    WAIT_KIND = "wait_kind"
    WAIT_STAR_SPEC = "wait_star_spec"
    WAIT_LEN = "wait_len"
    WAIT_DERIVED_NAME = "wait_derived_name"
    ATTRS = "attrs"
    VAR_LIST = "var_list"
    WAIT_DIM = "wait_dim"
    WAIT_DIM_HI = "wait_dim_hi"
    WAIT_INIT = "wait_init"
    USE_STMT = "use_stmt"
    ACCESS_STMT = "access_stmt"
    IMPORT_STMT = "import_stmt"
    IMPLICIT_STMT = "implicit_stmt"
    SPEC_STMT = "spec_stmt"
    IMPLICIT_RANGES = "implicit_ranges"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class DeclarationFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: DeclarationPhase
    stmt_label: int = 0
    decl_kind: str = ""
    var_type: str = ""
    kind_selector: SelectorProductionResult | None = None
    length_selector: SelectorProductionResult | None = None
    attributes: tuple[str, ...] = ()
    variables: tuple[SyntaxNode, ...] = ()
    current_var_name: str = ""
    current_dims: tuple[SyntaxBuildValue, ...] = ()
    current_init: SyntaxBuildValue | None = None
    has_double_colon: bool = False
    is_polymorphic: bool = False
    kind_val: int = 0
    length_val: int = 0
    length_specified: bool = False
    length_deferred: bool = False
    common_name: str = ""
    dim_low: SyntaxBuildValue | None = None
    in_dim_range: bool = False
    decl_dims: tuple[SyntaxBuildValue, ...] = ()
    data_values: tuple[SyntaxBuildValue, ...] = ()
    in_data_vals: bool = False
    dim_for_attr: bool = False
    in_var_star_len: bool = False
    # USE / ACCESS / IMPORT / IMPLICIT fields
    module_name: str = ""
    module_nature: str = ""
    only_flag: bool = False
    rename_pairs: tuple[tuple[str, str], ...] = ()
    pending_local_name: str = ""
    access_names: tuple[str, ...] = ()
    import_mode: str = "ALL"
    attr_stage: str = ""
    spec_kw_consumed: bool = False
    current_length_selector: SelectorProductionResult | None = None
    data_target_groups: tuple[int, ...] = ()
    data_value_groups: tuple[int, ...] = ()
    data_repeat_count: SyntaxBuildValue | None = None
    extra_decls: tuple[SyntaxNode, ...] = ()
    equiv_indices: tuple[SyntaxBuildValue, ...] = ()
    equiv_substr_start: SyntaxBuildValue | None = None
    equiv_substr_end: SyntaxBuildValue | None = None
    # IMPLICIT <type-spec> (letter-spec-list) state
    impl_stage: str = ""
    impl_value: SyntaxBuildValue | None = None
    impl_rules: tuple[tuple[str, SyntaxBuildValue], ...] = ()
    impl_pending: str = ""
    impl_end: str = ""
    impl_dash: bool = False
    impl_closed: bool = False

    def commit_implicit_range(self) -> "DeclarationFrame":
        """Bind the pending letter range to the current IMPLICIT rule value."""
        if self.impl_value is None:
            raise ValueError("IMPLICIT letter range has no type rule")
        first = self.impl_pending
        last = self.impl_end if self.impl_dash and self.impl_end else first
        rules = list(self.impl_rules)
        for code in range(ord(first), ord(last) + 1):
            rules.append((chr(code), self.impl_value))
        return self.evolve(
            impl_rules=tuple(rules), impl_pending="", impl_end="", impl_dash=False)

    def evolve(  # type: ignore[override]
        self,
        *,
        identity: Any = _MISSING,
        phase: Any = _MISSING,
        stmt_label: Any = _MISSING,
        decl_kind: Any = _MISSING,
        var_type: Any = _MISSING,
        kind_selector: Any = _MISSING,
        length_selector: Any = _MISSING,
        attributes: Any = _MISSING,
        variables: Any = _MISSING,
        current_var_name: Any = _MISSING,
        current_dims: Any = _MISSING,
        current_init: Any = _MISSING,
        has_double_colon: Any = _MISSING,
        is_polymorphic: Any = _MISSING,
        kind_val: Any = _MISSING,
        length_val: Any = _MISSING,
        length_specified: Any = _MISSING,
        length_deferred: Any = _MISSING,
        common_name: Any = _MISSING,
        dim_low: Any = _MISSING,
        in_dim_range: Any = _MISSING,
        decl_dims: Any = _MISSING,
        data_values: Any = _MISSING,
        in_data_vals: Any = _MISSING,
        dim_for_attr: Any = _MISSING,
        in_var_star_len: Any = _MISSING,
        module_name: Any = _MISSING,
        module_nature: Any = _MISSING,
        only_flag: Any = _MISSING,
        rename_pairs: Any = _MISSING,
        pending_local_name: Any = _MISSING,
        access_names: Any = _MISSING,
        import_mode: Any = _MISSING,
        attr_stage: Any = _MISSING,
        spec_kw_consumed: Any = _MISSING,
        current_length_selector: Any = _MISSING,
        data_target_groups: Any = _MISSING,
        data_value_groups: Any = _MISSING,
        data_repeat_count: Any = _MISSING,
        extra_decls: Any = _MISSING,
        equiv_indices: Any = _MISSING,
        equiv_substr_start: Any = _MISSING,
        equiv_substr_end: Any = _MISSING,
        impl_stage: Any = _MISSING,
        impl_value: Any = _MISSING,
        impl_rules: Any = _MISSING,
        impl_pending: Any = _MISSING,
        impl_end: Any = _MISSING,
        impl_dash: Any = _MISSING,
        impl_closed: Any = _MISSING,
    ) -> "DeclarationFrame":
        nf = object.__new__(DeclarationFrame)
        _DF_identity(nf, self.identity if identity is _MISSING else identity)
        _DF_phase(nf, self.phase if phase is _MISSING else phase)
        _DF_stmt_label(nf, self.stmt_label if stmt_label is _MISSING else stmt_label)
        _DF_decl_kind(nf, self.decl_kind if decl_kind is _MISSING else decl_kind)
        _DF_var_type(nf, self.var_type if var_type is _MISSING else var_type)
        _DF_kind_selector(nf, self.kind_selector if kind_selector is _MISSING else kind_selector)
        _DF_length_selector(nf, self.length_selector if length_selector is _MISSING else length_selector)
        _DF_attributes(nf, self.attributes if attributes is _MISSING else attributes)
        _DF_variables(nf, self.variables if variables is _MISSING else variables)
        _DF_current_var_name(nf, self.current_var_name if current_var_name is _MISSING else current_var_name)
        _DF_current_dims(nf, self.current_dims if current_dims is _MISSING else current_dims)
        _DF_current_init(nf, self.current_init if current_init is _MISSING else current_init)
        _DF_has_double_colon(nf, self.has_double_colon if has_double_colon is _MISSING else has_double_colon)
        _DF_is_polymorphic(nf, self.is_polymorphic if is_polymorphic is _MISSING else is_polymorphic)
        _DF_kind_val(nf, self.kind_val if kind_val is _MISSING else kind_val)
        _DF_length_val(nf, self.length_val if length_val is _MISSING else length_val)
        _DF_length_specified(nf, self.length_specified if length_specified is _MISSING else length_specified)
        _DF_length_deferred(nf, self.length_deferred if length_deferred is _MISSING else length_deferred)
        _DF_common_name(nf, self.common_name if common_name is _MISSING else common_name)
        _DF_dim_low(nf, self.dim_low if dim_low is _MISSING else dim_low)
        _DF_in_dim_range(nf, self.in_dim_range if in_dim_range is _MISSING else in_dim_range)
        _DF_decl_dims(nf, self.decl_dims if decl_dims is _MISSING else decl_dims)
        _DF_data_values(nf, self.data_values if data_values is _MISSING else data_values)
        _DF_in_data_vals(nf, self.in_data_vals if in_data_vals is _MISSING else in_data_vals)
        _DF_dim_for_attr(nf, self.dim_for_attr if dim_for_attr is _MISSING else dim_for_attr)
        _DF_in_var_star_len(nf, self.in_var_star_len if in_var_star_len is _MISSING else in_var_star_len)
        _DF_module_name(nf, self.module_name if module_name is _MISSING else module_name)
        _DF_module_nature(nf, self.module_nature if module_nature is _MISSING else module_nature)
        _DF_only_flag(nf, self.only_flag if only_flag is _MISSING else only_flag)
        _DF_rename_pairs(nf, self.rename_pairs if rename_pairs is _MISSING else rename_pairs)
        _DF_pending_local_name(nf, self.pending_local_name if pending_local_name is _MISSING else pending_local_name)
        _DF_access_names(nf, self.access_names if access_names is _MISSING else access_names)
        _DF_import_mode(nf, self.import_mode if import_mode is _MISSING else import_mode)
        _DF_attr_stage(nf, self.attr_stage if attr_stage is _MISSING else attr_stage)
        _DF_spec_kw_consumed(nf, self.spec_kw_consumed if spec_kw_consumed is _MISSING else spec_kw_consumed)
        _DF_current_length_selector(nf, self.current_length_selector if current_length_selector is _MISSING else current_length_selector)
        _DF_data_target_groups(nf, self.data_target_groups if data_target_groups is _MISSING else data_target_groups)
        _DF_data_value_groups(nf, self.data_value_groups if data_value_groups is _MISSING else data_value_groups)
        _DF_data_repeat_count(nf, self.data_repeat_count if data_repeat_count is _MISSING else data_repeat_count)
        _DF_extra_decls(nf, self.extra_decls if extra_decls is _MISSING else extra_decls)
        _DF_equiv_indices(nf, self.equiv_indices if equiv_indices is _MISSING else equiv_indices)
        _DF_equiv_substr_start(nf, self.equiv_substr_start if equiv_substr_start is _MISSING else equiv_substr_start)
        _DF_equiv_substr_end(nf, self.equiv_substr_end if equiv_substr_end is _MISSING else equiv_substr_end)
        _DF_impl_stage(nf, self.impl_stage if impl_stage is _MISSING else impl_stage)
        _DF_impl_value(nf, self.impl_value if impl_value is _MISSING else impl_value)
        _DF_impl_rules(nf, self.impl_rules if impl_rules is _MISSING else impl_rules)
        _DF_impl_pending(nf, self.impl_pending if impl_pending is _MISSING else impl_pending)
        _DF_impl_end(nf, self.impl_end if impl_end is _MISSING else impl_end)
        _DF_impl_dash(nf, self.impl_dash if impl_dash is _MISSING else impl_dash)
        _DF_impl_closed(nf, self.impl_closed if impl_closed is _MISSING else impl_closed)
        return nf


    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_DECLARATION:
            raise ValueError("DeclarationFrame has a non-declaration identity")
        if type(self.phase) is not DeclarationPhase:
            raise TypeError("declaration phase must be registered")
        if type(self.stmt_label) is not int or self.stmt_label < 0:
            raise ValueError("declaration label must be non-negative")
        for s in (self.decl_kind, self.var_type, self.current_var_name, self.common_name,
                  self.module_name, self.module_nature, self.pending_local_name, self.import_mode):
            if type(s) is not str:
                raise TypeError("declaration string metadata must be concrete")
        for b in (self.has_double_colon, self.is_polymorphic, self.only_flag,
                  self.length_specified, self.length_deferred, self.in_dim_range,
                  self.in_data_vals, self.dim_for_attr):
            if type(b) is not bool:
                raise TypeError("declaration flags must be concrete booleans")
        if type(self.kind_val) is not int or type(self.length_val) is not int:
            raise TypeError("declaration kind/length ints must be concrete")


_DF_identity = getattr(DeclarationFrame, "identity").__set__
_DF_phase = getattr(DeclarationFrame, "phase").__set__
_DF_stmt_label = getattr(DeclarationFrame, "stmt_label").__set__
_DF_decl_kind = getattr(DeclarationFrame, "decl_kind").__set__
_DF_var_type = getattr(DeclarationFrame, "var_type").__set__
_DF_kind_selector = getattr(DeclarationFrame, "kind_selector").__set__
_DF_length_selector = getattr(DeclarationFrame, "length_selector").__set__
_DF_attributes = getattr(DeclarationFrame, "attributes").__set__
_DF_variables = getattr(DeclarationFrame, "variables").__set__
_DF_current_var_name = getattr(DeclarationFrame, "current_var_name").__set__
_DF_current_dims = getattr(DeclarationFrame, "current_dims").__set__
_DF_current_init = getattr(DeclarationFrame, "current_init").__set__
_DF_has_double_colon = getattr(DeclarationFrame, "has_double_colon").__set__
_DF_is_polymorphic = getattr(DeclarationFrame, "is_polymorphic").__set__
_DF_kind_val = getattr(DeclarationFrame, "kind_val").__set__
_DF_length_val = getattr(DeclarationFrame, "length_val").__set__
_DF_length_specified = getattr(DeclarationFrame, "length_specified").__set__
_DF_length_deferred = getattr(DeclarationFrame, "length_deferred").__set__
_DF_common_name = getattr(DeclarationFrame, "common_name").__set__
_DF_dim_low = getattr(DeclarationFrame, "dim_low").__set__
_DF_in_dim_range = getattr(DeclarationFrame, "in_dim_range").__set__
_DF_decl_dims = getattr(DeclarationFrame, "decl_dims").__set__
_DF_data_values = getattr(DeclarationFrame, "data_values").__set__
_DF_in_data_vals = getattr(DeclarationFrame, "in_data_vals").__set__
_DF_dim_for_attr = getattr(DeclarationFrame, "dim_for_attr").__set__
_DF_in_var_star_len = getattr(DeclarationFrame, "in_var_star_len").__set__
_DF_module_name = getattr(DeclarationFrame, "module_name").__set__
_DF_module_nature = getattr(DeclarationFrame, "module_nature").__set__
_DF_only_flag = getattr(DeclarationFrame, "only_flag").__set__
_DF_rename_pairs = getattr(DeclarationFrame, "rename_pairs").__set__
_DF_pending_local_name = getattr(DeclarationFrame, "pending_local_name").__set__
_DF_access_names = getattr(DeclarationFrame, "access_names").__set__
_DF_import_mode = getattr(DeclarationFrame, "import_mode").__set__
_DF_attr_stage = getattr(DeclarationFrame, "attr_stage").__set__
_DF_spec_kw_consumed = getattr(DeclarationFrame, "spec_kw_consumed").__set__
_DF_current_length_selector = getattr(DeclarationFrame, "current_length_selector").__set__
_DF_data_target_groups = getattr(DeclarationFrame, "data_target_groups").__set__
_DF_data_value_groups = getattr(DeclarationFrame, "data_value_groups").__set__
_DF_data_repeat_count = getattr(DeclarationFrame, "data_repeat_count").__set__
_DF_extra_decls = getattr(DeclarationFrame, "extra_decls").__set__
_DF_equiv_indices = getattr(DeclarationFrame, "equiv_indices").__set__
_DF_equiv_substr_start = getattr(DeclarationFrame, "equiv_substr_start").__set__
_DF_equiv_substr_end = getattr(DeclarationFrame, "equiv_substr_end").__set__
_DF_impl_stage = getattr(DeclarationFrame, "impl_stage").__set__
_DF_impl_value = getattr(DeclarationFrame, "impl_value").__set__
_DF_impl_rules = getattr(DeclarationFrame, "impl_rules").__set__
_DF_impl_pending = getattr(DeclarationFrame, "impl_pending").__set__
_DF_impl_end = getattr(DeclarationFrame, "impl_end").__set__
_DF_impl_dash = getattr(DeclarationFrame, "impl_dash").__set__
_DF_impl_closed = getattr(DeclarationFrame, "impl_closed").__set__


class UnitPhase(Enum):
    PREFIX = "prefix"
    SUBMODULE_PARENT = "submodule_parent"
    NAME = "name"
    PARAMS = "params"
    PARAMS_ALT = "params_alt"
    SUFFIX = "suffix"
    BODY_LOOP = "body_loop"
    AFTER_BODY_CHILD = "after_body_child"
    CONTAINS_LOOP = "contains_loop"
    AFTER_CONTAINED = "after_contained"
    CLOSE = "close"


@dataclass(frozen=True, slots=True)
class UnitFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: UnitPhase
    unit_kind: str = ""
    name: str = ""
    ancestor_module: str = ""
    parent_submodule: str = ""
    is_entry: bool = False
    params: tuple[str, ...] = ()
    alternate_returns: int = 0
    return_type: str = ""
    return_kind: int = 0
    result_name: str = ""
    is_elemental: bool = False
    is_pure: bool = False
    is_bind_c: bool = False
    bind_c_name: str = ""
    bind_c_name_expr: Any = None
    body: tuple[SyntaxBuildValue, ...] = ()
    contains: tuple[SyntaxBuildValue, ...] = ()
    in_contains: bool = False
    stmt_label: int = 0
    header_line: int = 0
    header_col: int = 0
    return_kind_selector: SelectorProductionResult | None = None
    return_length_selector: SelectorProductionResult | None = None
    name_token: SyntaxNameSyntax | None = None
    prefix_stage: str = ""
    is_module_proc: bool = False
    is_recursive: bool = False
    param_sep: bool = True

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_UNIT:
            raise ValueError("UnitFrame has a non-unit identity")
        if type(self.phase) is not UnitPhase:
            raise TypeError("unit phase must be registered")
        for s in (self.unit_kind, self.name, self.ancestor_module, self.parent_submodule,
                  self.return_type, self.result_name, self.bind_c_name):
            if type(s) is not str:
                raise TypeError("unit string metadata must be concrete")
        for b in (self.is_elemental, self.is_pure, self.is_bind_c, self.in_contains, self.is_entry):
            if type(b) is not bool:
                raise TypeError("unit flags must be concrete booleans")
        if (type(self.alternate_returns) is not int or type(self.return_kind) is not int
                or type(self.stmt_label) is not int or type(self.header_line) is not int):
            raise TypeError("unit integer metadata must be concrete")

    def evolve(  # type: ignore[override]
        self,
        *,
        identity: Any = _MISSING,
        phase: Any = _MISSING,
        unit_kind: Any = _MISSING,
        name: Any = _MISSING,
        ancestor_module: Any = _MISSING,
        parent_submodule: Any = _MISSING,
        is_entry: Any = _MISSING,
        params: Any = _MISSING,
        alternate_returns: Any = _MISSING,
        return_type: Any = _MISSING,
        return_kind: Any = _MISSING,
        result_name: Any = _MISSING,
        is_elemental: Any = _MISSING,
        is_pure: Any = _MISSING,
        is_bind_c: Any = _MISSING,
        bind_c_name: Any = _MISSING,
        bind_c_name_expr: Any = _MISSING,
        body: Any = _MISSING,
        contains: Any = _MISSING,
        in_contains: Any = _MISSING,
        stmt_label: Any = _MISSING,
        header_line: Any = _MISSING,
        header_col: Any = _MISSING,
        return_kind_selector: Any = _MISSING,
        return_length_selector: Any = _MISSING,
        name_token: Any = _MISSING,
        prefix_stage: Any = _MISSING,
        is_module_proc: Any = _MISSING,
        is_recursive: Any = _MISSING,
        param_sep: Any = _MISSING,
    ) -> "UnitFrame":
        nf = object.__new__(UnitFrame)
        _UF_identity(nf, self.identity if identity is _MISSING else identity)
        _UF_phase(nf, self.phase if phase is _MISSING else phase)
        _UF_unit_kind(nf, self.unit_kind if unit_kind is _MISSING else unit_kind)
        _UF_name(nf, self.name if name is _MISSING else name)
        _UF_ancestor_module(nf, self.ancestor_module if ancestor_module is _MISSING else ancestor_module)
        _UF_parent_submodule(nf, self.parent_submodule if parent_submodule is _MISSING else parent_submodule)
        _UF_is_entry(nf, self.is_entry if is_entry is _MISSING else is_entry)
        _UF_params(nf, self.params if params is _MISSING else params)
        _UF_alternate_returns(nf, self.alternate_returns if alternate_returns is _MISSING else alternate_returns)
        _UF_return_type(nf, self.return_type if return_type is _MISSING else return_type)
        _UF_return_kind(nf, self.return_kind if return_kind is _MISSING else return_kind)
        _UF_result_name(nf, self.result_name if result_name is _MISSING else result_name)
        _UF_is_elemental(nf, self.is_elemental if is_elemental is _MISSING else is_elemental)
        _UF_is_pure(nf, self.is_pure if is_pure is _MISSING else is_pure)
        _UF_is_bind_c(nf, self.is_bind_c if is_bind_c is _MISSING else is_bind_c)
        _UF_bind_c_name(nf, self.bind_c_name if bind_c_name is _MISSING else bind_c_name)
        _UF_bind_c_name_expr(nf, self.bind_c_name_expr if bind_c_name_expr is _MISSING else bind_c_name_expr)
        _UF_body(nf, self.body if body is _MISSING else body)
        _UF_contains(nf, self.contains if contains is _MISSING else contains)
        _UF_in_contains(nf, self.in_contains if in_contains is _MISSING else in_contains)
        _UF_stmt_label(nf, self.stmt_label if stmt_label is _MISSING else stmt_label)
        _UF_header_line(nf, self.header_line if header_line is _MISSING else header_line)
        _UF_header_col(nf, self.header_col if header_col is _MISSING else header_col)
        _UF_return_kind_selector(nf, self.return_kind_selector if return_kind_selector is _MISSING else return_kind_selector)
        _UF_return_length_selector(nf, self.return_length_selector if return_length_selector is _MISSING else return_length_selector)
        _UF_name_token(nf, self.name_token if name_token is _MISSING else name_token)
        _UF_prefix_stage(nf, self.prefix_stage if prefix_stage is _MISSING else prefix_stage)
        _UF_is_module_proc(nf, self.is_module_proc if is_module_proc is _MISSING else is_module_proc)
        _UF_is_recursive(nf, self.is_recursive if is_recursive is _MISSING else is_recursive)
        _UF_param_sep(nf, self.param_sep if param_sep is _MISSING else param_sep)
        return nf


_UF_identity = getattr(UnitFrame, "identity").__set__
_UF_phase = getattr(UnitFrame, "phase").__set__
_UF_unit_kind = getattr(UnitFrame, "unit_kind").__set__
_UF_name = getattr(UnitFrame, "name").__set__
_UF_ancestor_module = getattr(UnitFrame, "ancestor_module").__set__
_UF_parent_submodule = getattr(UnitFrame, "parent_submodule").__set__
_UF_is_entry = getattr(UnitFrame, "is_entry").__set__
_UF_params = getattr(UnitFrame, "params").__set__
_UF_alternate_returns = getattr(UnitFrame, "alternate_returns").__set__
_UF_return_type = getattr(UnitFrame, "return_type").__set__
_UF_return_kind = getattr(UnitFrame, "return_kind").__set__
_UF_result_name = getattr(UnitFrame, "result_name").__set__
_UF_is_elemental = getattr(UnitFrame, "is_elemental").__set__
_UF_is_pure = getattr(UnitFrame, "is_pure").__set__
_UF_is_bind_c = getattr(UnitFrame, "is_bind_c").__set__
_UF_bind_c_name = getattr(UnitFrame, "bind_c_name").__set__
_UF_bind_c_name_expr = getattr(UnitFrame, "bind_c_name_expr").__set__
_UF_body = getattr(UnitFrame, "body").__set__
_UF_contains = getattr(UnitFrame, "contains").__set__
_UF_in_contains = getattr(UnitFrame, "in_contains").__set__
_UF_stmt_label = getattr(UnitFrame, "stmt_label").__set__
_UF_header_line = getattr(UnitFrame, "header_line").__set__
_UF_header_col = getattr(UnitFrame, "header_col").__set__
_UF_return_kind_selector = getattr(UnitFrame, "return_kind_selector").__set__
_UF_return_length_selector = getattr(UnitFrame, "return_length_selector").__set__
_UF_name_token = getattr(UnitFrame, "name_token").__set__
_UF_prefix_stage = getattr(UnitFrame, "prefix_stage").__set__
_UF_is_module_proc = getattr(UnitFrame, "is_module_proc").__set__
_UF_is_recursive = getattr(UnitFrame, "is_recursive").__set__
_UF_param_sep = getattr(UnitFrame, "param_sep").__set__


class ProgramFilePhase(Enum):
    NEXT_UNIT = "next_unit"
    CONSUME_DIRECTIVE = "consume_directive"
    AFTER_UNIT = "after_unit"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class ProgramFileFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: ProgramFilePhase
    units: tuple[SyntaxBuildValue, ...] = ()
    pending_directives: tuple[SyntaxBuildValue, ...] = ()

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_PROGRAM_FILE:
            raise ValueError("ProgramFileFrame has a non-program-file identity")
        if type(self.phase) is not ProgramFilePhase:
            raise TypeError("program-file phase must be registered")
        if type(self.units) is not tuple or any(type(v) not in _SYNTAX_VALUE_TYPES for v in self.units):
            raise TypeError("program-file units must retain typed syntax")


class IoStmtPhase(Enum):
    ENTER = "enter"
    PRINT_FMT = "print_fmt"
    SPEC_LIST = "spec_list"
    SPEC_VALUE = "spec_value"
    IO_LIST = "io_list"
    FORMAT_BODY = "format_body"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class IoStmtFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: IoStmtPhase
    stmt_label: int = 0
    io_type: str = ""
    unit: SyntaxBuildValue | None = None
    internal_file: SyntaxBuildValue | None = None
    fmt: str = ""
    fmt_label: int = 0
    fmt_expr: SyntaxBuildValue | None = None
    io_list: tuple[SyntaxBuildValue, ...] = ()
    iostat_var: str = ""
    end_label: int = 0
    err_label: int = 0
    nml_group: str = ""
    file_expr: SyntaxBuildValue | None = None
    status_expr: SyntaxBuildValue | None = None
    form_expr: SyntaxBuildValue | None = None
    access_expr: SyntaxBuildValue | None = None
    blank_expr: SyntaxBuildValue | None = None
    position_expr: SyntaxBuildValue | None = None
    action_expr: SyntaxBuildValue | None = None
    delim_expr: SyntaxBuildValue | None = None
    sign_expr: SyntaxBuildValue | None = None
    decimal_expr: SyntaxBuildValue | None = None
    pad_expr: SyntaxBuildValue | None = None
    recl_expr: SyntaxBuildValue | None = None
    advance_expr: SyntaxBuildValue | None = None
    pending_spec_key: str = ""
    format_text: str = ""
    extra_specs: tuple[tuple[str, SyntaxBuildValue], ...] = ()
    owned_spec_exprs: tuple[tuple[str, SyntaxBuildValue], ...] = ()
    paren_depth: int = 0
    pos_ordinal: int = 0

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_IO_STMT:
            raise ValueError("IoStmtFrame has a non-IO identity")
        if type(self.phase) is not IoStmtPhase:
            raise TypeError("io-stmt phase must be registered")
        if type(self.stmt_label) is not int or self.stmt_label < 0:
            raise ValueError("io-stmt label must be non-negative")

    def evolve(  # type: ignore[override]
        self,
        *,
        identity: Any = _MISSING,
        phase: Any = _MISSING,
        stmt_label: Any = _MISSING,
        io_type: Any = _MISSING,
        unit: Any = _MISSING,
        internal_file: Any = _MISSING,
        fmt: Any = _MISSING,
        fmt_label: Any = _MISSING,
        fmt_expr: Any = _MISSING,
        io_list: Any = _MISSING,
        iostat_var: Any = _MISSING,
        end_label: Any = _MISSING,
        err_label: Any = _MISSING,
        nml_group: Any = _MISSING,
        file_expr: Any = _MISSING,
        status_expr: Any = _MISSING,
        form_expr: Any = _MISSING,
        access_expr: Any = _MISSING,
        blank_expr: Any = _MISSING,
        position_expr: Any = _MISSING,
        action_expr: Any = _MISSING,
        delim_expr: Any = _MISSING,
        sign_expr: Any = _MISSING,
        decimal_expr: Any = _MISSING,
        pad_expr: Any = _MISSING,
        recl_expr: Any = _MISSING,
        advance_expr: Any = _MISSING,
        pending_spec_key: Any = _MISSING,
        format_text: Any = _MISSING,
        extra_specs: Any = _MISSING,
        owned_spec_exprs: Any = _MISSING,
        paren_depth: Any = _MISSING,
        pos_ordinal: Any = _MISSING,
    ) -> "IoStmtFrame":
        nf = object.__new__(IoStmtFrame)
        _IF_identity(nf, self.identity if identity is _MISSING else identity)
        _IF_phase(nf, self.phase if phase is _MISSING else phase)
        _IF_stmt_label(nf, self.stmt_label if stmt_label is _MISSING else stmt_label)
        _IF_io_type(nf, self.io_type if io_type is _MISSING else io_type)
        _IF_unit(nf, self.unit if unit is _MISSING else unit)
        _IF_internal_file(nf, self.internal_file if internal_file is _MISSING else internal_file)
        _IF_fmt(nf, self.fmt if fmt is _MISSING else fmt)
        _IF_fmt_label(nf, self.fmt_label if fmt_label is _MISSING else fmt_label)
        _IF_fmt_expr(nf, self.fmt_expr if fmt_expr is _MISSING else fmt_expr)
        _IF_io_list(nf, self.io_list if io_list is _MISSING else io_list)
        _IF_iostat_var(nf, self.iostat_var if iostat_var is _MISSING else iostat_var)
        _IF_end_label(nf, self.end_label if end_label is _MISSING else end_label)
        _IF_err_label(nf, self.err_label if err_label is _MISSING else err_label)
        _IF_nml_group(nf, self.nml_group if nml_group is _MISSING else nml_group)
        _IF_file_expr(nf, self.file_expr if file_expr is _MISSING else file_expr)
        _IF_status_expr(nf, self.status_expr if status_expr is _MISSING else status_expr)
        _IF_form_expr(nf, self.form_expr if form_expr is _MISSING else form_expr)
        _IF_access_expr(nf, self.access_expr if access_expr is _MISSING else access_expr)
        _IF_blank_expr(nf, self.blank_expr if blank_expr is _MISSING else blank_expr)
        _IF_position_expr(nf, self.position_expr if position_expr is _MISSING else position_expr)
        _IF_action_expr(nf, self.action_expr if action_expr is _MISSING else action_expr)
        _IF_delim_expr(nf, self.delim_expr if delim_expr is _MISSING else delim_expr)
        _IF_sign_expr(nf, self.sign_expr if sign_expr is _MISSING else sign_expr)
        _IF_decimal_expr(nf, self.decimal_expr if decimal_expr is _MISSING else decimal_expr)
        _IF_pad_expr(nf, self.pad_expr if pad_expr is _MISSING else pad_expr)
        _IF_recl_expr(nf, self.recl_expr if recl_expr is _MISSING else recl_expr)
        _IF_advance_expr(nf, self.advance_expr if advance_expr is _MISSING else advance_expr)
        _IF_pending_spec_key(nf, self.pending_spec_key if pending_spec_key is _MISSING else pending_spec_key)
        _IF_format_text(nf, self.format_text if format_text is _MISSING else format_text)
        _IF_extra_specs(nf, self.extra_specs if extra_specs is _MISSING else extra_specs)
        _IF_owned_spec_exprs(nf, self.owned_spec_exprs if owned_spec_exprs is _MISSING else owned_spec_exprs)
        _IF_paren_depth(nf, self.paren_depth if paren_depth is _MISSING else paren_depth)
        _IF_pos_ordinal(nf, self.pos_ordinal if pos_ordinal is _MISSING else pos_ordinal)
        return nf


_IF_identity = getattr(IoStmtFrame, "identity").__set__
_IF_phase = getattr(IoStmtFrame, "phase").__set__
_IF_stmt_label = getattr(IoStmtFrame, "stmt_label").__set__
_IF_io_type = getattr(IoStmtFrame, "io_type").__set__
_IF_unit = getattr(IoStmtFrame, "unit").__set__
_IF_internal_file = getattr(IoStmtFrame, "internal_file").__set__
_IF_fmt = getattr(IoStmtFrame, "fmt").__set__
_IF_fmt_label = getattr(IoStmtFrame, "fmt_label").__set__
_IF_fmt_expr = getattr(IoStmtFrame, "fmt_expr").__set__
_IF_io_list = getattr(IoStmtFrame, "io_list").__set__
_IF_iostat_var = getattr(IoStmtFrame, "iostat_var").__set__
_IF_end_label = getattr(IoStmtFrame, "end_label").__set__
_IF_err_label = getattr(IoStmtFrame, "err_label").__set__
_IF_nml_group = getattr(IoStmtFrame, "nml_group").__set__
_IF_file_expr = getattr(IoStmtFrame, "file_expr").__set__
_IF_status_expr = getattr(IoStmtFrame, "status_expr").__set__
_IF_form_expr = getattr(IoStmtFrame, "form_expr").__set__
_IF_access_expr = getattr(IoStmtFrame, "access_expr").__set__
_IF_blank_expr = getattr(IoStmtFrame, "blank_expr").__set__
_IF_position_expr = getattr(IoStmtFrame, "position_expr").__set__
_IF_action_expr = getattr(IoStmtFrame, "action_expr").__set__
_IF_delim_expr = getattr(IoStmtFrame, "delim_expr").__set__
_IF_sign_expr = getattr(IoStmtFrame, "sign_expr").__set__
_IF_decimal_expr = getattr(IoStmtFrame, "decimal_expr").__set__
_IF_pad_expr = getattr(IoStmtFrame, "pad_expr").__set__
_IF_recl_expr = getattr(IoStmtFrame, "recl_expr").__set__
_IF_advance_expr = getattr(IoStmtFrame, "advance_expr").__set__
_IF_pending_spec_key = getattr(IoStmtFrame, "pending_spec_key").__set__
_IF_format_text = getattr(IoStmtFrame, "format_text").__set__
_IF_extra_specs = getattr(IoStmtFrame, "extra_specs").__set__
_IF_owned_spec_exprs = getattr(IoStmtFrame, "owned_spec_exprs").__set__
_IF_paren_depth = getattr(IoStmtFrame, "paren_depth").__set__
_IF_pos_ordinal = getattr(IoStmtFrame, "pos_ordinal").__set__


class AllocateStmtPhase(Enum):
    ENTER = "enter"
    ITEM_LIST = "item_list"
    ITEM_DIM = "item_dim"
    SPEC_VALUE = "spec_value"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class AllocateStmtFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: AllocateStmtPhase
    stmt_label: int = 0
    allocations: tuple[SyntaxBuildValue, ...] = ()
    current_name: str = ""
    current_dims: tuple[SyntaxBuildValue, ...] = ()
    current_target: SyntaxBuildValue | None = None
    stat_var: str = ""
    source_expr: SyntaxBuildValue | None = None
    mold_expr: SyntaxBuildValue | None = None
    errmsg_expr: SyntaxBuildValue | None = None
    pending_spec_key: str = ""
    length_selector: SelectorProductionResult | None = None
    alloc_type: str = ""
    type_spec_checked: bool = False

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_ALLOCATE_STMT:
            raise ValueError("AllocateStmtFrame has a non-ALLOCATE identity")
        if type(self.phase) is not AllocateStmtPhase:
            raise TypeError("allocate-stmt phase must be registered")
        if type(self.stmt_label) is not int or self.stmt_label < 0:
            raise ValueError("allocate-stmt label must be non-negative")


class TypeDeclPhase(Enum):
    ENTER = "enter"
    ATTRS = "attrs"
    ATTR_PAREN = "attr_paren"
    NAME = "name"
    BODY_LOOP = "body_loop"
    MEMBER_TYPE = "member_type"
    MEMBER_KIND = "member_kind"
    MEMBER_WAIT_DERIVED = "member_wait_derived"
    MEMBER_ATTRS = "member_attrs"
    MEMBER_VAR_LIST = "member_var_list"
    MEMBER_STAR_LEN = "member_star_len"
    MEMBER_DIM = "member_dim"
    MEMBER_INIT = "member_init"
    CONTAINS_LOOP = "contains_loop"
    BINDING_SPEC = "binding_spec"
    BINDING_TARGET = "binding_target"
    FINAL_LIST = "final_list"
    AFTER_BODY_SEGMENT = "after_body_segment"
    AFTER_CONTAINS_SEGMENT = "after_contains_segment"
    SKIP_LINE = "skip_line"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class TypeDeclFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: TypeDeclPhase
    stmt_label: int = 0
    name: str = ""
    extends: str = ""
    access: str = ""
    is_sequence: bool = False
    is_structure: bool = False
    members: tuple[SyntaxBuildValue, ...] = ()
    bindings: tuple[SyntaxBuildValue, ...] = ()
    finals: tuple[str, ...] = ()
    final_entries: tuple[tuple[str, SyntaxTokenValue], ...] = ()
    in_contains: bool = False
    single_binding: bool = False
    stop_at_return_depth: int = -1
    choice_path_depth: int = -1
    cur_var_type: str = ""
    cur_kind: int = 0
    cur_kind_name: str = ""
    cur_char_len: int = 0
    cur_length_name: str = ""
    cur_length_expr: SyntaxBuildValue | None = None
    cur_attrs: tuple[str, ...] = ()
    cur_var_name: str = ""
    cur_dims: tuple[SyntaxBuildValue, ...] = ()
    cur_init: SyntaxBuildValue | None = None
    cur_nopass: bool = False
    cur_pass_arg: str = ""
    cur_deferred: bool = False
    cur_non_overridable: bool = False
    cur_iface: str = ""
    cur_bind_name: str = ""
    cur_bind_target: str = ""
    cur_generics: tuple[str, ...] = ()
    cur_is_generic: bool = False
    paren_depth: int = 0
    dim_low: SyntaxBuildValue | None = None
    in_dim_range: bool = False
    has_double_colon: bool = False
    cur_kind_selector: SelectorProductionResult | None = None
    cur_length_selector: SelectorProductionResult | None = None
    cur_attr_dims: tuple[SyntaxBuildValue, ...] = ()
    dim_for_attr: bool = False

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_TYPE_DECL:
            raise ValueError("TypeDeclFrame has a non-type-decl identity")
        if type(self.phase) is not TypeDeclPhase:
            raise TypeError("type-decl phase must be registered")
        if type(self.stmt_label) is not int or self.stmt_label < 0:
            raise ValueError("type-decl label must be non-negative")
        if type(self.stop_at_return_depth) is not int:
            raise TypeError("type-decl stop_at_return_depth must be an integer")
        if type(self.choice_path_depth) is not int:
            raise TypeError("type-decl choice_path_depth must be an integer")


class InterfacePhase(Enum):
    ENTER = "enter"
    HEADER = "header"
    BODY_LOOP = "body_loop"
    AFTER_UNIT = "after_unit"
    AFTER_BODY_SEGMENT = "after_body_segment"
    MOD_PROC_LIST = "mod_proc_list"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class InterfaceFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: InterfacePhase
    stmt_label: int = 0
    name: str = ""
    is_abstract: bool = False
    procedures: tuple[str, ...] = ()
    module_procedures: tuple[str, ...] = ()
    uses: tuple[str, ...] = ()
    proc_bodies: tuple[SyntaxBuildValue, ...] = ()
    nested: tuple[SyntaxBuildValue, ...] = ()
    paren_depth: int = 0
    header_kind: str = ""
    first_token: SyntaxTokenValue | None = None
    stop_at_return_depth: int = -1
    choice_path_depth: int = -1

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_INTERFACE:
            raise ValueError("InterfaceFrame has a non-interface identity")
        if type(self.phase) is not InterfacePhase:
            raise TypeError("interface phase must be registered")
        if type(self.stmt_label) is not int or self.stmt_label < 0:
            raise ValueError("interface label must be non-negative")
        if self.first_token is not None and type(self.first_token) is not SyntaxTokenValue:
            raise TypeError("interface first_token must retain its typed source token")
        if type(self.stop_at_return_depth) is not int:
            raise TypeError("interface stop_at_return_depth must be an integer")
        if type(self.choice_path_depth) is not int:
            raise TypeError("interface choice_path_depth must be an integer")


class ForallConstructPhase(Enum):
    ENTER = "enter"
    HEADER_VAR = "header_var"
    HEADER_START = "header_start"
    HEADER_END = "header_end"
    HEADER_STEP = "header_step"
    HEADER_MASK = "header_mask"
    BODY_LOOP = "body_loop"
    AFTER_CHILD = "after_child"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class ForallConstructFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: ForallConstructPhase
    stmt_label: int = 0
    construct_name: str = ""
    cur_var: str = ""
    cur_start: SyntaxBuildValue | None = None
    cur_end: SyntaxBuildValue | None = None
    cur_step: SyntaxBuildValue | None = None
    indices: tuple[tuple[str, SyntaxBuildValue, SyntaxBuildValue, SyntaxBuildValue | None], ...] = ()
    mask: SyntaxBuildValue | None = None
    body: tuple[SyntaxBuildValue, ...] = ()
    single_stmt: bool = False

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_FORALL_CONSTRUCT:
            raise ValueError("ForallConstructFrame has a non-FORALL identity")
        if type(self.phase) is not ForallConstructPhase:
            raise TypeError("forall phase must be registered")
        if type(self.stmt_label) is not int or self.stmt_label < 0:
            raise ValueError("forall label must be non-negative")


class SelectTypePhase(Enum):
    ENTER = "enter"
    ASSOC_OR_SELECTOR = "assoc_or_selector"
    SELECTOR = "selector"
    BODY_LOOP = "body_loop"
    GUARD_HEAD = "guard_head"
    GUARD_SPEC = "guard_spec"
    AFTER_CHILD = "after_child"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class SelectTypeFrame(_EvolvableFrame):
    identity: FrameIdentity
    phase: SelectTypePhase
    stmt_label: int = 0
    construct_name: str = ""
    is_rank: bool = False
    assoc_name: str = ""
    selector: SyntaxBuildValue | None = None
    branches: tuple[tuple[str, str, int, bool, tuple[SyntaxBuildValue, ...]], ...] = ()
    default_body: tuple[SyntaxBuildValue, ...] = ()
    cur_guard_kind: str = ""
    cur_guard_spec: str = ""
    cur_guard_rank: int = -1
    cur_guard_is_default: bool = False
    has_current_branch: bool = False
    in_default: bool = False
    cur_body: tuple[SyntaxBuildValue, ...] = ()
    paren_depth: int = 0

    def __post_init__(self) -> None:
        if self.identity.production is not ProductionID.PARSE_SELECT_TYPE:
            raise ValueError("SelectTypeFrame has a non-SELECT-TYPE identity")
        if type(self.phase) is not SelectTypePhase:
            raise TypeError("select-type phase must be registered")
        if type(self.stmt_label) is not int or self.stmt_label < 0:
            raise ValueError("select-type label must be non-negative")


ProductionFrame: TypeAlias = (
    ExpressionFrame | PrimaryFrame | LiteralFrame | TypeKindFrame | LengthValueFrame
    | CharacterLengthFrame | ExpressionListFrame | TypeSpecFrame | TypeParameterKeywordFrame
    | SimpleStatementFrame | IfConstructFrame | DoConstructFrame | StatementBodyFrame
    | SelectCaseFrame | WhereConstructFrame | BlockConstructFrame | AssociateConstructFrame
    | CallStmtFrame | DeclarationFrame | UnitFrame | ProgramFileFrame
    | IoStmtFrame | AllocateStmtFrame
    | TypeDeclFrame | InterfaceFrame | ForallConstructFrame | SelectTypeFrame)

_RECURSIVE_STATE_TYPES = (
    ExpressionFrame,
    PrimaryFrame,
    LiteralFrame,
    TypeKindFrame,
    LengthValueFrame,
    CharacterLengthFrame,
    ExpressionListFrame,
    TypeSpecFrame,
    TypeParameterKeywordFrame,
    SimpleStatementFrame,
    IfConstructFrame,
    DoConstructFrame,
    StatementBodyFrame,
    SelectCaseFrame,
    WhereConstructFrame,
    BlockConstructFrame,
    AssociateConstructFrame,
    CallStmtFrame,
    DeclarationFrame,
    UnitFrame,
    ProgramFileFrame,
    IoStmtFrame,
    AllocateStmtFrame,
    TypeDeclFrame,
    InterfaceFrame,
    ForallConstructFrame,
    SelectTypeFrame,
    SyntaxNode,
    SyntaxField,
    SyntaxSequence,
    SyntaxMapping,
    SyntaxActualArgumentSequence,
    SyntaxChoice,
    SyntaxArm,
    SyntaxBoundary,
    SyntaxTypeParameter,
    SyntaxTypeParameterKeyword,
    SyntaxMissingTypeParameterValue,
    SelectorProductionResult,
    ExpressionProductionResult,
    ActualArgumentProductionResult,
    StatementProductionResult,
)
_RECURSIVE_STATE_FIELDS: dict[type, tuple[str, ...]] = {
    record_type: tuple(
        field.name for field in dataclass_fields(record_type) if field.compare)
    for record_type in _RECURSIVE_STATE_TYPES
}


@dataclass(frozen=True, slots=True)
class NeedTokenKind:
    kinds: tuple[TokenKind, ...]

    def __post_init__(self) -> None:
        if type(self.kinds) is not tuple or not self.kinds or any(
                type(kind) is not TokenKind for kind in self.kinds):
            raise TypeError("token-kind demand requires a non-empty registered kind tuple")


@dataclass(frozen=True, slots=True)
class NeedTokenSpelling:
    spellings: tuple[str, ...]

    def __post_init__(self) -> None:
        if type(self.spellings) is not tuple or not self.spellings or any(
                type(spelling) is not str for spelling in self.spellings):
            raise TypeError("token-spelling demand requires a non-empty spelling tuple")


@dataclass(frozen=True, slots=True)
class NeedLookaheadResult:
    lookahead: LookaheadID
    expected: bool | TokenKind | None

    def __post_init__(self) -> None:
        if type(self.lookahead) is not LookaheadID:
            raise TypeError("lookahead demand requires a registered scanner")
        if self.lookahead is LookaheadID.NEXT_TOKEN_KIND:
            if self.expected is not None and type(self.expected) is not TokenKind:
                raise TypeError("next-token demand expects a TokenKind or absence")
        elif type(self.expected) is not bool:
            raise TypeError("boolean lookahead demands require a concrete expected answer")


@dataclass(frozen=True, slots=True)
class NeedPresence:
    value: SyntaxBuildValue

    def __post_init__(self) -> None:
        if type(self.value) not in _SYNTAX_VALUE_TYPES:
            raise TypeError("presence demand requires a typed syntax value")


@dataclass(frozen=True, slots=True)
class NeedSyntaxTag:
    value: SyntaxBuildValue
    allowed_tags: tuple[SourceSyntaxClass, ...]

    def __post_init__(self) -> None:
        if type(self.value) not in _SYNTAX_VALUE_TYPES:
            raise TypeError("syntax-tag demand requires a typed syntax value")
        if type(self.allowed_tags) is not tuple or not self.allowed_tags or any(
                type(tag) is not SourceSyntaxClass for tag in self.allowed_tags):
            raise TypeError("syntax-tag demand requires registered source syntax classes")


@dataclass(frozen=True, slots=True)
class NeedSequenceShape:
    value: SyntaxBuildValue
    minimum: int
    maximum: int | None = None

    def __post_init__(self) -> None:
        if type(self.value) not in _SYNTAX_VALUE_TYPES:
            raise TypeError("sequence-shape demand requires a typed syntax value")
        if type(self.minimum) is not int or self.minimum < 0:
            raise ValueError("minimum sequence size must be non-negative")
        if self.maximum is not None and (
                type(self.maximum) is not int or self.maximum < self.minimum):
            raise ValueError("maximum sequence size must be at least its minimum")


class ScalarPredicateID(Enum):
    EQUAL = "equal"
    LESS_THAN = "less_than"
    MEMBER_OF = "member_of"
    HAS_PREFIX = "has_prefix"
    HAS_SUFFIX = "has_suffix"
    CHARACTER_CLASS = "character_class"


class CharacterClassID(Enum):
    ASCII_ALPHA = "ascii_alpha"
    ASCII_ALNUM_UNDERSCORE = "ascii_alnum_underscore"
    ASCII_DIGITS = "ascii_digits"
    HEX_DIGITS = "hex_digits"
    OCTAL_DIGITS = "octal_digits"
    BINARY_DIGITS = "binary_digits"


@dataclass(frozen=True, slots=True)
class NeedScalarPredicate:
    value: SyntaxBuildValue
    predicate: ScalarPredicateID
    operands: tuple[str | int | bool | CharacterClassID, ...]

    def __post_init__(self) -> None:
        if type(self.value) not in _SYNTAX_VALUE_TYPES:
            raise TypeError("scalar predicate requires a typed syntax value")
        if type(self.predicate) is not ScalarPredicateID:
            raise TypeError("scalar predicate must be registered")
        if type(self.operands) is not tuple or any(
                type(item) not in (str, int, bool, CharacterClassID)
                for item in self.operands):
            raise TypeError("scalar predicate operands must be registered immutable values")
        if self.predicate is ScalarPredicateID.CHARACTER_CLASS and (
                len(self.operands) != 1 or type(self.operands[0]) is not CharacterClassID):
            raise ValueError("character-class predicate requires one registered class")


ControlDemand: TypeAlias = (
    NeedTokenKind | NeedTokenSpelling | NeedLookaheadResult | NeedPresence
    | NeedSyntaxTag | NeedSequenceShape | NeedScalarPredicate
)


@dataclass(frozen=True, slots=True)
class ReadTokenEffect:
    consume: bool = True

    def __post_init__(self) -> None:
        if type(self.consume) is not bool:
            raise TypeError("token read consumption mode must be concrete")


@dataclass(frozen=True, slots=True)
class ScanLookaheadEffect:
    lookahead: LookaheadID

    def __post_init__(self) -> None:
        if type(self.lookahead) is not LookaheadID:
            raise TypeError("lookahead effect requires a registered scanner")


@dataclass(frozen=True, slots=True)
class CallProductionEffect:
    child: ProductionFrame
    return_port: ReturnPortID
    caller_continuation: ProductionFrame
    cursor: BranchCursor | None = None

    def __post_init__(self) -> None:
        if type(self.child) not in _PRODUCTION_FRAME_TYPES:
            raise TypeError("production call requires a registered typed frame")
        if type(self.return_port) is not ReturnPortID:
            raise TypeError("production call requires a registered return port")
        if type(self.caller_continuation) not in _PRODUCTION_FRAME_TYPES:
            raise TypeError("production call requires a typed caller continuation")
        if self.child.identity.return_port is not self.return_port:
            raise ValueError("production call return port disagrees with child frame identity")
        if self.cursor is not None and type(self.cursor) is not BranchCursor:
            raise TypeError("effect cursor must be a BranchCursor")


@dataclass(frozen=True, slots=True)
class ContinueProductionEffect:
    continuation: ProductionFrame
    cursor: BranchCursor | None = None

    def __post_init__(self) -> None:
        if type(self.continuation) not in _PRODUCTION_FRAME_TYPES:
            raise TypeError("production continuation requires a registered typed frame")
        if self.cursor is not None and type(self.cursor) is not BranchCursor:
            raise TypeError("effect cursor must be a BranchCursor")


@dataclass(frozen=True, slots=True)
class ReturnValueEffect:
    value: ProductionPortValue
    cursor: BranchCursor | None = None

    def __post_init__(self) -> None:
        if type(self.value) not in _PRODUCTION_PORT_VALUE_TYPES:
            raise TypeError("production return requires a registered typed port value")
        if self.cursor is not None and type(self.cursor) is not BranchCursor:
            raise TypeError("effect cursor must be a BranchCursor")


@dataclass(frozen=True, slots=True)
class SyntaxFieldPort:
    """A concrete registered field on one source syntax class."""

    syntax_class: SourceSyntaxClass
    field_key: str

    def __post_init__(self) -> None:
        if type(self.syntax_class) is not SourceSyntaxClass:
            raise TypeError("syntax field port requires a registered syntax class")
        if type(self.field_key) is not str or self.field_key not in SOURCE_AST_FIELD_REGISTRY[
                self.syntax_class]:
            raise ValueError("syntax field port is not registered for its syntax class")


@dataclass(frozen=True, slots=True)
class NeedControlEffect:
    demand: ControlDemand

    def __post_init__(self) -> None:
        if type(self.demand) not in _CONTROL_DEMAND_TYPES:
            raise TypeError("control effect requires a registered typed demand")


@dataclass(frozen=True, slots=True)
class WriteSyntaxEffect:
    owner: SyntaxNode
    port: SyntaxFieldPort
    value: SyntaxBuildValue

    def __post_init__(self) -> None:
        if type(self.owner) is not SyntaxNode:
            raise TypeError("syntax write requires an immutable syntax node")
        if type(self.port) is not SyntaxFieldPort:
            raise TypeError("syntax write requires a registered field port")
        if self.port.syntax_class is not self.owner.syntax_class:
            raise ValueError("syntax field port belongs to a different owner class")
        if type(self.value) not in _SYNTAX_VALUE_TYPES:
            raise TypeError("syntax write requires a typed syntax value")


@dataclass(frozen=True, slots=True)
class EmitDiagnosticEffect:
    anchor: ActivationAnchor
    message: str

    def __post_init__(self) -> None:
        if type(self.anchor) is not ActivationAnchor:
            raise TypeError("diagnostic effect requires a source activation anchor")
        if type(self.message) is not str:
            raise TypeError("diagnostic message must be text")


@dataclass(frozen=True, slots=True)
class RecoverEffect:
    synchronization_kinds: tuple[TokenKind, ...]

    def __post_init__(self) -> None:
        if type(self.synchronization_kinds) is not tuple or not self.synchronization_kinds or any(
                type(kind) is not TokenKind for kind in self.synchronization_kinds):
            raise TypeError("recovery effect requires registered synchronization tokens")


@dataclass(frozen=True, slots=True)
class CompleteEffect:
    pass


ProductionEffect: TypeAlias = (
    ReadTokenEffect | ScanLookaheadEffect | CallProductionEffect
    | ContinueProductionEffect
    | ReturnValueEffect | NeedControlEffect | WriteSyntaxEffect
    | EmitDiagnosticEffect | RecoverEffect | CompleteEffect
)

_CONTROL_DEMAND_TYPES = (
    NeedTokenKind, NeedTokenSpelling, NeedLookaheadResult, NeedPresence,
    NeedSyntaxTag, NeedSequenceShape, NeedScalarPredicate,
)


_SYNTAX_VALUE_TYPES: frozenset[type[Any]] = frozenset({
    SyntaxAbsent, SyntaxScalar, SyntaxSequence, SyntaxMapping, SyntaxNode, SyntaxChoice,
    SyntaxTokenValue, SyntaxNameSyntax, NoKindSuffix, NumericKindSuffix,
    NamedKindSuffix, NumericCharacterKindPrefix, NamedCharacterKindPrefix,
    SyntaxActualArgumentSequence, SyntaxTypeParameterKeyword, SyntaxTypeParameter,
    SyntaxMissingTypeParameterValue, SyntaxBoundary,
})

_SELECTOR_PORT_VALUE_TYPES: frozenset[type[Any]] = _SYNTAX_VALUE_TYPES | frozenset({
    SelectorProductionResult,
})

_LIST_ITEM_PORT_VALUE_TYPES: frozenset[type[Any]] = _SYNTAX_VALUE_TYPES | frozenset({
    ActualArgumentProductionResult,
})

_STATEMENT_PORT_VALUE_TYPES: frozenset[type[Any]] = _SYNTAX_VALUE_TYPES | frozenset({
    StatementProductionResult,
})

_PRODUCTION_PORT_VALUE_TYPES: frozenset[type[Any]] = _SYNTAX_VALUE_TYPES | frozenset({
    ExpressionProductionResult,
    ActualArgumentProductionResult,
    SelectorProductionResult,
    StatementProductionResult,
})

_PRODUCTION_FRAME_TYPES: frozenset[type[Any]] = frozenset({
    ExpressionFrame, PrimaryFrame, LiteralFrame, TypeKindFrame,
    LengthValueFrame, CharacterLengthFrame, ExpressionListFrame,
    TypeSpecFrame, TypeParameterKeywordFrame,
    SimpleStatementFrame, IfConstructFrame, DoConstructFrame, StatementBodyFrame,
    SelectCaseFrame, WhereConstructFrame, BlockConstructFrame, AssociateConstructFrame,
    CallStmtFrame, DeclarationFrame, UnitFrame, ProgramFileFrame,
    IoStmtFrame, AllocateStmtFrame,
    TypeDeclFrame, InterfaceFrame, ForallConstructFrame, SelectTypeFrame,
})


_FRAME_SLOT_ACCESSORS: dict[
    type[Any], tuple[tuple[tuple[Any, Any], ...], dict[str, Any]]
] = {}


def _frame_slot_accessors(
    cls: type[Any],
) -> tuple[tuple[tuple[Any, Any], ...], dict[str, Any]]:
    acc = _FRAME_SLOT_ACCESSORS.get(cls)
    if acc is None:
        pairs = tuple(
            (getattr(cls, name).__get__, getattr(cls, name).__set__)
            for name in cls.__slots__
        )
        setters = {name: getattr(cls, name).__set__ for name in cls.__slots__}
        acc = (pairs, setters)
        _FRAME_SLOT_ACCESSORS[cls] = acc
    return acc


def _evolve_slotted_frame(frame: Any, changes: dict[str, Any]) -> Any:
    """Clone a frozen slotted frame with *changes* without dataclasses.replace."""
    cls = type(frame)
    new_frame = object.__new__(cls)
    pairs, setters = _frame_slot_accessors(cls)
    for getter, setter in pairs:
        setter(new_frame, getter(frame))
    for k, v in changes.items():
        setter = setters.get(k)
        if setter is not None:
            setter(new_frame, v)
    return new_frame


@dataclass(frozen=True, slots=True)
class ControlPathStep:
    continuation_key: tuple[str | int, ...]
    arm_id: SourceAlternativeID
    guard: GuardID

    def __post_init__(self) -> None:
        if type(self.continuation_key) is not tuple or any(
                type(part) not in (str, int) for part in self.continuation_key):
            raise TypeError("control path continuation key must be flat and immutable")
        if type(self.arm_id) not in SourceAlternativeID.__args__:
            raise TypeError("control path requires a registered source alternative")
        if type(self.guard) is not GuardID:
            raise TypeError("control path requires the original arm guard")


@dataclass(frozen=True, slots=True)
class ControlProvenancePath:
    steps: tuple[ControlPathStep, ...]

    def __post_init__(self) -> None:
        if type(self.steps) is not tuple or any(
                type(step) is not ControlPathStep for step in self.steps):
            raise TypeError("control provenance requires immutable source path steps")


@dataclass(frozen=True, slots=True)
class ControlAnswerGroup:
    answer: bool
    guard: GuardID
    provenance: tuple[ControlProvenancePath, ...]

    def __post_init__(self) -> None:
        if type(self.answer) is not bool or type(self.guard) is not GuardID:
            raise TypeError("control answer group requires a concrete result and guard")
        if type(self.provenance) is not tuple or any(
                type(path) is not ControlProvenancePath for path in self.provenance):
            raise TypeError("control answer provenance must be immutable source paths")


@dataclass(frozen=True, slots=True)
class ControlDemandResult:
    groups: tuple[ControlAnswerGroup, ...]

    def __post_init__(self) -> None:
        if type(self.groups) is not tuple or any(
                type(group) is not ControlAnswerGroup for group in self.groups):
            raise TypeError("control result requires immutable answer groups")


@dataclass(frozen=True, slots=True, eq=False)
class _ControlPathLink:
    step: ControlPathStep
    parent: "_ControlPathLink | None"


class ControlDemandResolver:
    """Evaluate explicit grammar controls while retaining source choice paths."""

    def __init__(self, guards: GuardArena) -> None:
        if type(guards) is not GuardArena:
            raise TypeError("control resolver requires the source guard arena")
        self.guards = guards

    def resolve(
        self,
        demand: ControlDemand,
        active_guard: GuardID,
        *,
        current_token: ReadToken | None = None,
        lookahead_results: tuple[LookaheadObservation, ...] = (),
    ) -> ControlDemandResult:
        if type(demand) not in _CONTROL_DEMAND_TYPES:
            raise TypeError("control resolver requires a registered demand")
        if type(active_guard) is not GuardID:
            raise TypeError("control resolver requires the active source guard")
        if type(lookahead_results) is not tuple or any(
                type(observation) is not LookaheadObservation
                for observation in lookahead_results):
            raise TypeError("lookahead results must be registered scanner observations")
        if len({observation.lookahead for observation in lookahead_results}) != len(
                lookahead_results):
            raise ValueError("lookahead results repeat a scanner identity")
        if self.guards.satisfiable(active_guard) is Proof.NO:
            return ControlDemandResult(())
        if isinstance(demand, NeedTokenKind):
            if current_token is None:
                raise ValueError("token-kind demand requires the current token")
            return self._single(
                current_token.kind in demand.kinds, active_guard)
        if isinstance(demand, NeedTokenSpelling):
            if current_token is None:
                raise ValueError("token-spelling demand requires the current token")
            spellings = tuple(item.upper() for item in demand.spellings)
            return self._single(current_token.value.upper() in spellings, active_guard)
        if isinstance(demand, NeedLookaheadResult):
            answers = {observation.lookahead: observation.value
                       for observation in lookahead_results}
            if demand.lookahead not in answers:
                raise ValueError("lookahead demand has no scanner result")
            actual = answers[demand.lookahead]
            answer = type(actual) is type(demand.expected) and actual == demand.expected
            return self._single(answer, active_guard)

        pending: list[tuple[SyntaxBuildValue, GuardID, _ControlPathLink | None]] = [
            (demand.value, active_guard, None)]
        grouped: dict[bool, tuple[list[GuardID], list[ControlProvenancePath]]] = {}
        while pending:
            value, domain, path_link = pending.pop()
            if isinstance(value, SyntaxChoice):
                choice_domain = self.guards.and_(domain, value.source_guard)
                for arm in reversed(value.alternatives):
                    arm_domain = self.guards.and_(choice_domain, arm.guard)
                    if self.guards.satisfiable(arm_domain) is Proof.NO:
                        continue
                    step = ControlPathStep(value.continuation_key, arm.arm_id, arm.guard)
                    pending.append((arm.value, arm_domain,
                                    _ControlPathLink(step, path_link)))
                continue
            answer = _evaluate_concrete_demand(demand, value)
            paths: list[ControlPathStep] = []
            current = path_link
            while current is not None:
                paths.append(current.step)
                current = current.parent
            provenance = ControlProvenancePath(tuple(reversed(paths)))
            guards_for_answer, paths_for_answer = grouped.setdefault(
                answer, ([], []))
            guards_for_answer.append(domain)
            paths_for_answer.append(provenance)
        return ControlDemandResult(tuple(
            ControlAnswerGroup(answer, self.guards.or_(*domains), tuple(paths))
            for answer, (domains, paths) in sorted(grouped.items())
        ))

    def _single(self, answer: bool, guard: GuardID) -> ControlDemandResult:
        return ControlDemandResult((ControlAnswerGroup(answer, guard, ()),))


def _evaluate_concrete_demand(
    demand: ControlDemand,
    value: SyntaxBuildValue,
) -> bool:
    if isinstance(demand, NeedPresence):
        return type(value) is not SyntaxAbsent
    if isinstance(demand, NeedSyntaxTag):
        return type(value) is SyntaxNode and value.syntax_class in demand.allowed_tags
    if isinstance(demand, NeedSequenceShape):
        if type(value) is not SyntaxSequence:
            return False
        count = len(value.items)
        return count >= demand.minimum and (
            demand.maximum is None or count <= demand.maximum)
    if isinstance(demand, NeedScalarPredicate):
        scalar = _control_scalar(value)
        if scalar is None:
            return False
        if demand.predicate is ScalarPredicateID.EQUAL:
            return (len(demand.operands) == 1
                    and type(scalar) is type(demand.operands[0])
                    and scalar == demand.operands[0])
        if demand.predicate is ScalarPredicateID.LESS_THAN:
            if len(demand.operands) != 1:
                return False
            operand = demand.operands[0]
            if type(scalar) is int and type(operand) is int:
                return scalar < operand
            if type(scalar) is float and type(operand) is float:
                return scalar < operand
            if type(scalar) is str and type(operand) is str:
                return scalar < operand
            return False
        if demand.predicate is ScalarPredicateID.MEMBER_OF:
            return any(type(scalar) is type(item) and scalar == item
                       for item in demand.operands)
        if demand.predicate in (ScalarPredicateID.HAS_PREFIX, ScalarPredicateID.HAS_SUFFIX):
            if type(scalar) is not str or len(demand.operands) != 1 \
                    or type(demand.operands[0]) is not str:
                return False
            if demand.predicate is ScalarPredicateID.HAS_PREFIX:
                return scalar.startswith(demand.operands[0])
            return scalar.endswith(demand.operands[0])
        if demand.predicate is ScalarPredicateID.CHARACTER_CLASS:
            return _matches_character_class(scalar, demand.operands[0])
    raise TypeError("token and lookahead demands require cursor observations")


def _control_scalar(value: SyntaxBuildValue) -> str | int | float | bool | None:
    if type(value) is SyntaxScalar:
        return value.value
    if type(value) is SyntaxTokenValue:
        return value.value
    if type(value) is SyntaxNameSyntax:
        return value.token.value
    return None


def _name_followed_by_equals(tokens: tuple[ReadToken | None, ...]) -> bool:
    first = tokens[0] if tokens else None
    second = tokens[1] if len(tokens) > 1 else None
    return (
        first is not None
        and first.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
        and second is not None
        and second.kind is TokenKind.OPERATOR
        and second.value == "="
    )


def _token_activation_key(token: ReadToken) -> tuple[str | int, ...]:
    if token.source_id is None:
        return (
            "ast-token", token.source_file, token.line, token.col,
            token.kind.name, token.value, token.lexeme,
        )
    parts: list[str | int] = ["canonical-token", *token.source_id.key]
    for source_slice in token.source_slices:
        source_token = source_slice.token
        parts.extend((
            "slice", *_origin_activation_key(source_token.origin),
            "macro-event", *_origin_activation_key(source_token.macro_epoch.event_origin),
            "slice-offset", source_slice.start, source_slice.end,
        ))
        predecessor = source_token.macro_epoch.predecessor
        if predecessor is not None:
            parts.extend((
                "macro-predecessor",
                *_origin_activation_key(predecessor.root_origin),
                "macro-ordinal", predecessor.ordinal,
            ))
    if not token.source_slices:
        raise ValueError("canonical child activation requires source token slices")
    return tuple(parts)


def _origin_activation_key(origin: OriginID) -> tuple[str | int, ...]:
    parts: list[str | int] = [
        "file", *origin.file_id.key,
        "span", origin.source_span.start_line, origin.source_span.start_column,
        origin.source_span.end_line, origin.source_span.end_column,
    ]
    expansions: list[ExpansionID] = []
    expansion: ExpansionID | None = origin.expansion_id
    while expansion is not None:
        expansions.append(expansion)
        expansion = expansion.caller
    for expansion in reversed(expansions):
        parts.extend((
            "include", *expansion.include_origin_key,
            "ordinal", expansion.source_ordinal,
        ))
    return tuple(parts)


def _next_token_is_paren(tokens: tuple[ReadToken | None, ...]) -> bool:
    second = tokens[1] if len(tokens) > 1 else None
    return (second is not None and second.kind is TokenKind.DELIMITER
            and second.value == "(")


def _matches_character_class(value: str | int | float | bool, kind: object) -> bool:
    if type(value) is not str or not value:
        return False
    classes = {
        CharacterClassID.ASCII_ALPHA: frozenset(
            "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"),
        CharacterClassID.ASCII_ALNUM_UNDERSCORE: frozenset(
            "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_"),
        CharacterClassID.ASCII_DIGITS: frozenset("0123456789"),
        CharacterClassID.HEX_DIGITS: frozenset("0123456789abcdefABCDEF"),
        CharacterClassID.OCTAL_DIGITS: frozenset("01234567"),
        CharacterClassID.BINARY_DIGITS: frozenset("01"),
    }
    allowed = classes.get(kind) if type(kind) is CharacterClassID else None
    return allowed is not None and all(character in allowed for character in value)


@dataclass(frozen=True, slots=True)
class ActivationAnchor:
    """Flat, complete source occurrence key for a production activation."""

    source_id: SourceID | None
    structural_key: tuple[str | int, ...]

    def __post_init__(self) -> None:
        if self.source_id is not None and type(self.source_id) is not SourceID:
            raise TypeError("activation source identity must be a SourceID")
        if type(self.structural_key) is not tuple or any(
                type(item) not in (str, int) for item in self.structural_key):
            raise TypeError("activation key must be a flat immutable scalar tuple")

    def __hash__(self) -> int:
        return hash((ActivationAnchor, self.source_id, self.structural_key))

    @staticmethod
    def _fast(
        source_id: SourceID | None, structural_key: tuple[str | int, ...],
    ) -> "ActivationAnchor":
        obj = object.__new__(ActivationAnchor)
        object.__setattr__(obj, "source_id", source_id)
        object.__setattr__(obj, "structural_key", structural_key)
        return obj


@dataclass(frozen=True, slots=True)
class MachineScopeRef:
    """A table reference scoped to one canonical source or AST-only input."""

    source_id: SourceID | None
    ast_source_path: str
    slot: int

    def __post_init__(self) -> None:
        if self.source_id is not None and type(self.source_id) is not SourceID:
            raise TypeError("machine source scope requires a SourceID")
        if type(self.ast_source_path) is not str:
            raise TypeError("AST-only scope path must be a string")
        if self.source_id is None and not self.ast_source_path:
            raise ValueError("machine scope needs canonical or AST-only input identity")
        if type(self.slot) is not int or self.slot < 0:
            raise ValueError("machine scope slot must be non-negative")


class ParserScopeKind(Enum):
    FILE = "file"
    PROGRAM_UNIT = "program_unit"
    INTERFACE_BODY = "interface_body"
    DERIVED_TYPE = "derived_type"
    CONSTRUCT = "construct"
    BLOCK = "block"
    ASSOCIATE = "associate"
    SELECT_BRANCH = "select_branch"
    IMPLIED_DO = "implied_do"


@dataclass(frozen=True, slots=True)
class ParserScopeRef:
    source_scope: MachineScopeRef
    slot: int

    def __post_init__(self) -> None:
        if type(self.source_scope) is not MachineScopeRef:
            raise TypeError("parser scope reference requires a source scope")
        if type(self.slot) is not int or self.slot < 0:
            raise ValueError("parser scope slot must be non-negative")


@dataclass(frozen=True, slots=True)
class ParserScopeRecord:
    reference: ParserScopeRef
    kind: ParserScopeKind
    owner_anchor: ActivationAnchor
    parent: ParserScopeRef | None


class ParserScopeTable:
    """Intern grammar scopes by owner anchor and a flat parent reference."""

    def __init__(self, source_scope: MachineScopeRef) -> None:
        self.source_scope = source_scope
        self._records: list[ParserScopeRecord] = []
        self._by_identity: dict[
            tuple[ParserScopeKind, ActivationAnchor, ParserScopeRef | None],
            ParserScopeRef,
        ] = {}

    def intern(
        self,
        parent: ParserScopeRef | None,
        kind: ParserScopeKind,
        owner_anchor: ActivationAnchor,
    ) -> ParserScopeRef:
        if type(kind) is not ParserScopeKind:
            raise TypeError("parser scope kind must be registered")
        if type(owner_anchor) is not ActivationAnchor:
            raise TypeError("parser scope requires its source owner anchor")
        if owner_anchor.source_id != self.source_scope.source_id:
            raise ValueError("parser scope owner belongs to a different source")
        if parent is not None:
            self.record(parent)
        elif kind is not ParserScopeKind.FILE:
            raise ValueError("root parser scope must be the file scope")
        key = (kind, owner_anchor, parent)
        existing = self._by_identity.get(key)
        if existing is not None:
            if self.record(existing) != ParserScopeRecord(
                    existing, kind, owner_anchor, parent):
                raise ValueError("parser scope identity key collision")
            return existing
        reference = ParserScopeRef(self.source_scope, len(self._records))
        record = ParserScopeRecord(reference, kind, owner_anchor, parent)
        self._records.append(record)
        self._by_identity[key] = reference
        return reference

    def record(self, reference: ParserScopeRef) -> ParserScopeRecord:
        if reference.source_scope != self.source_scope:
            raise ValueError("parser scope belongs to a different source scope")
        try:
            record = self._records[reference.slot]
        except IndexError as error:
            raise ValueError("parser scope reference is not registered") from error
        if record.reference != reference:
            raise ValueError("parser scope reference does not match its record")
        return record

    def parent_chain(self, reference: ParserScopeRef) -> tuple[ParserScopeRef, ...]:
        result: list[ParserScopeRef] = []
        current: ParserScopeRef | None = reference
        while current is not None:
            result.append(current)
            current = self.record(current).parent
        return tuple(result)

    def __len__(self) -> int:
        return len(self._records)


@dataclass(frozen=True, slots=True)
class FrameRef:
    scope: MachineScopeRef
    slot: int

    def __post_init__(self) -> None:
        if type(self.scope) is not MachineScopeRef:
            raise TypeError("frame reference requires a machine scope")
        if type(self.slot) is not int or self.slot < 0:
            raise ValueError("frame slot must be non-negative")

    @staticmethod
    def _fast(scope: MachineScopeRef, slot: int) -> "FrameRef":
        obj = object.__new__(FrameRef)
        _FR_SET_SCOPE(obj, scope)
        _FR_SET_SLOT(obj, slot)
        return obj


_FR_SET_SCOPE = getattr(FrameRef, "scope").__set__
_FR_SET_SLOT = getattr(FrameRef, "slot").__set__


@dataclass(frozen=True, slots=True)
class FrameIdentity:
    production: ProductionID
    activation: ActivationAnchor
    lexical_scope: ParserScopeRef
    parent: FrameRef | None
    call_site: CallSiteID
    source_occurrence: tuple[str | int, ...]
    return_port: ReturnPortID = ReturnPortID.ROOT_RESULT

    def __post_init__(self) -> None:
        if type(self.production) is not ProductionID:
            raise TypeError("frame production must be a registered ProductionID")
        if type(self.activation) is not ActivationAnchor:
            raise TypeError("frame activation must be source anchored")
        if type(self.lexical_scope) is not ParserScopeRef:
            raise TypeError("frame identity requires a parser lexical scope")
        if type(self.call_site) is not CallSiteID:
            raise TypeError("frame call site must be statically registered")
        if type(self.return_port) is not ReturnPortID:
            raise TypeError("frame return port must be statically registered")
        if self.return_port is not _CALL_SITE_RETURN_PORT[self.call_site]:
            raise ValueError("frame return port disagrees with its static call site")
        if (self.call_site is CallSiteID.ROOT) != (self.parent is None):
            raise ValueError("only root frames may omit a parent frame")
        if type(self.source_occurrence) is not tuple or any(
                type(item) not in (str, int) for item in self.source_occurrence):
            raise TypeError("source occurrence identity must be a flat scalar tuple")
        if self.parent is not None and type(self.parent) is not FrameRef:
            raise TypeError("frame parent must be a FrameRef")

    def __hash__(self) -> int:
        return hash((
            FrameIdentity,
            self.production,
            self.activation,
            self.lexical_scope,
            self.parent,
            self.call_site,
            self.source_occurrence,
            self.return_port,
        ))

    @staticmethod
    def _fast(
        production: ProductionID,
        activation: ActivationAnchor,
        lexical_scope: ParserScopeRef,
        parent: FrameRef | None,
        call_site: CallSiteID,
        source_occurrence: tuple[str | int, ...],
        return_port: ReturnPortID = ReturnPortID.ROOT_RESULT,
    ) -> "FrameIdentity":
        obj = object.__new__(FrameIdentity)
        _FI_SET_PROD(obj, production)
        _FI_SET_ACT(obj, activation)
        _FI_SET_LEX(obj, lexical_scope)
        _FI_SET_PARENT(obj, parent)
        _FI_SET_SITE(obj, call_site)
        _FI_SET_OCC(obj, source_occurrence)
        _FI_SET_PORT(obj, return_port)
        return obj


_FI_SET_PROD = getattr(FrameIdentity, "production").__set__
_FI_SET_ACT = getattr(FrameIdentity, "activation").__set__
_FI_SET_LEX = getattr(FrameIdentity, "lexical_scope").__set__
_FI_SET_PARENT = getattr(FrameIdentity, "parent").__set__
_FI_SET_SITE = getattr(FrameIdentity, "call_site").__set__
_FI_SET_OCC = getattr(FrameIdentity, "source_occurrence").__set__
_FI_SET_PORT = getattr(FrameIdentity, "return_port").__set__


@dataclass(frozen=True, slots=True)
class FrameRecord:
    reference: FrameRef
    identity: FrameIdentity

    @staticmethod
    def _fast(reference: FrameRef, identity: FrameIdentity) -> "FrameRecord":
        obj = object.__new__(FrameRecord)
        _FREC_SET_REF(obj, reference)
        _FREC_SET_ID(obj, identity)
        return obj


_FREC_SET_REF = getattr(FrameRecord, "reference").__set__
_FREC_SET_ID = getattr(FrameRecord, "identity").__set__


class FrameTable:
    """Intern canonical frame identities without hashing parent chains."""

    def __init__(self, scope: MachineScopeRef) -> None:
        self.scope = scope
        self._records: list[FrameRecord] = []
        self._by_identity: dict[FrameIdentity, FrameRef] = {}

    def intern(self, identity: FrameIdentity, *, intern: bool = True) -> FrameRef:
        if (identity.activation.source_id is not self.scope.source_id
                and identity.activation.source_id != self.scope.source_id):
            raise ValueError("frame activation belongs to a different source scope")
        if (identity.lexical_scope.source_scope is not self.scope
                and identity.lexical_scope.source_scope != self.scope):
            raise ValueError("frame lexical scope belongs to a different source")
        if (identity.parent is not None
                and identity.parent.scope is not self.scope
                and identity.parent.scope != self.scope):
            raise ValueError("frame parent belongs to a different source scope")
        if intern:
            existing = self._by_identity.get(identity)
            if existing is not None:
                record = self.record(existing)
                if record.identity != identity:
                    raise ValueError("frame identity key collision")
                return existing
        reference = FrameRef._fast(self.scope, len(self._records))
        record = FrameRecord._fast(reference, identity)
        self._records.append(record)
        if intern:
            self._by_identity[identity] = reference
        return reference

    def record(self, reference: FrameRef) -> FrameRecord:
        if reference.scope != self.scope:
            raise ValueError("frame reference belongs to a different source scope")
        try:
            record = self._records[reference.slot]
        except IndexError as error:
            raise ValueError("frame reference is not present in its source table") from error
        if record.reference != reference:
            raise ValueError("frame table reference does not match its record")
        return record

    def parent_chain(self, reference: FrameRef) -> tuple[FrameRef, ...]:
        chain: list[FrameRef] = []
        current: FrameRef | None = reference
        while current is not None:
            chain.append(current)
            current = self.record(current).identity.parent
        return tuple(chain)

    def __len__(self) -> int:
        return len(self._records)


@dataclass(frozen=True, slots=True)
class MachineStackRef:
    scope: MachineScopeRef
    slot: int

    def __post_init__(self) -> None:
        if type(self.scope) is not MachineScopeRef:
            raise TypeError("runtime stack reference requires a machine scope")
        if type(self.slot) is not int or self.slot < 0:
            raise ValueError("runtime stack slot must be non-negative")

    @staticmethod
    def _fast(scope: MachineScopeRef, slot: int) -> "MachineStackRef":
        obj = object.__new__(MachineStackRef)
        _MSR_SET_SCOPE(obj, scope)
        _MSR_SET_SLOT(obj, slot)
        return obj


_MSR_SET_SCOPE = getattr(MachineStackRef, "scope").__set__
_MSR_SET_SLOT = getattr(MachineStackRef, "slot").__set__


@dataclass(frozen=True, slots=True)
class MachineStackRecord:
    reference: MachineStackRef
    frame: ProductionFrame
    parent: MachineStackRef | None
    return_port: ReturnPortID
    identity_ref: FrameRef

    @staticmethod
    def _fast(
        reference: MachineStackRef,
        frame: ProductionFrame,
        parent: MachineStackRef | None,
        return_port: ReturnPortID,
        identity_ref: FrameRef,
    ) -> "MachineStackRecord":
        obj = object.__new__(MachineStackRecord)
        _MSREC_SET_REF(obj, reference)
        _MSREC_SET_FRAME(obj, frame)
        _MSREC_SET_PARENT(obj, parent)
        _MSREC_SET_PORT(obj, return_port)
        _MSREC_SET_IDREF(obj, identity_ref)
        return obj


_MSREC_SET_REF = getattr(MachineStackRecord, "reference").__set__
_MSREC_SET_FRAME = getattr(MachineStackRecord, "frame").__set__
_MSREC_SET_PARENT = getattr(MachineStackRecord, "parent").__set__
_MSREC_SET_PORT = getattr(MachineStackRecord, "return_port").__set__
_MSREC_SET_IDREF = getattr(MachineStackRecord, "identity_ref").__set__


_RETURN_PORT_ALLOWED_TYPES: dict[ReturnPortID, frozenset[type[Any]]] = {
    port: (
        _PRODUCTION_PORT_VALUE_TYPES if port is ReturnPortID.ROOT_RESULT
        else _SELECTOR_PORT_VALUE_TYPES if port is ReturnPortID.SELECTOR_VALUE
        else _LIST_ITEM_PORT_VALUE_TYPES if port is ReturnPortID.LIST_ITEM
        else _STATEMENT_PORT_VALUE_TYPES if port is ReturnPortID.STATEMENT_RESULT
        else _SYNTAX_VALUE_TYPES
    )
    for port in ReturnPortID
}


@dataclass(frozen=True, slots=True)
class ProductionResume:
    caller: MachineStackRef | None
    return_port: ReturnPortID
    value: ProductionPortValue

    def __post_init__(self) -> None:
        if self.caller is not None and type(self.caller) is not MachineStackRef:
            raise TypeError("production resume caller must be a runtime stack reference")
        if type(self.return_port) is not ReturnPortID:
            raise TypeError("production resume requires a registered return port")
        if (self.caller is None) != (self.return_port is ReturnPortID.ROOT_RESULT):
            raise ValueError("root completion and root return port must agree")
        val_t = type(self.value)
        if val_t not in _RETURN_PORT_ALLOWED_TYPES[self.return_port]:
            if val_t not in _PRODUCTION_PORT_VALUE_TYPES:
                raise TypeError("production resume requires a registered typed port value")
            raise TypeError(
                f"{self.return_port.value} return port rejects "
                f"{val_t.__name__}")

    @staticmethod
    def _fast(
        caller: MachineStackRef | None,
        return_port: ReturnPortID,
        value: ProductionPortValue,
    ) -> "ProductionResume":
        obj = object.__new__(ProductionResume)
        _PR_SET_CALLER(obj, caller)
        _PR_SET_PORT(obj, return_port)
        _PR_SET_VALUE(obj, value)
        return obj


_PR_SET_CALLER = getattr(ProductionResume, "caller").__set__
_PR_SET_PORT = getattr(ProductionResume, "return_port").__set__
_PR_SET_VALUE = getattr(ProductionResume, "value").__set__


def _iterative_state_hash(value: object) -> int:
    """Hash immutable frame state using cached bottom-up syntax node hashes."""
    return hash(value)


def _iterative_state_equal(left: object, right: object) -> bool:
    """Compare immutable frame state without invoking recursive dataclass eq."""
    pending = [(left, right)]
    while pending:
        current_left, current_right = pending.pop()
        if current_left is current_right:
            continue
        left_type = type(current_left)
        if left_type is not type(current_right):
            return False
        field_names = _RECURSIVE_STATE_FIELDS.get(left_type)
        if field_names is not None:
            if (hasattr(current_left, "_hash")
                    and hash(current_left) != hash(current_right)):
                return False
            for name in field_names:
                pending.append((getattr(current_left, name),
                                getattr(current_right, name)))
        elif left_type in (tuple, list):
            left_items = cast(Any, current_left)
            right_items = cast(Any, current_right)
            if len(left_items) != len(right_items):
                return False
            pending.extend(zip(left_items, right_items))
        elif current_left != current_right:
            return False
    return True


class MachineStackTable:
    """Intern immutable runtime frame states with O(1) parent references."""

    def __init__(self, scope: MachineScopeRef, frame_table: FrameTable) -> None:
        if type(scope) is not MachineScopeRef or type(frame_table) is not FrameTable:
            raise TypeError("runtime stack requires its source scope and frame table")
        if frame_table.scope != scope:
            raise ValueError("runtime stack and frame table scopes differ")
        self.scope = scope
        self.frame_table = frame_table
        self._records: list[MachineStackRecord] = []
        self._depths: list[int] = []
        self._jumps: list[tuple[MachineStackRef, ...]] = []
        self._by_state: dict[
            tuple[int, MachineStackRef | None, ReturnPortID],
            list[tuple[ProductionFrame, MachineStackRef]],
        ] = {}

    def push(
        self,
        parent: MachineStackRef | None,
        frame: ProductionFrame,
        *,
        intern: bool = True,
    ) -> MachineStackRef:
        if type(frame) not in _PRODUCTION_FRAME_TYPES:
            raise TypeError("runtime stack accepts registered production frames only")
        identity_ref = self.frame_table.intern(frame.identity, intern=intern)
        if identity_ref.scope != self.scope:
            raise ValueError("runtime frame belongs to a different source scope")
        if parent is None:
            if frame.identity.parent is not None:
                raise ValueError("root runtime frame identity has a parent")
            if frame.identity.return_port is not ReturnPortID.ROOT_RESULT:
                raise ValueError("root runtime frame must use the root result port")
        else:
            parent_record = self.record(parent)
            if frame.identity.parent != parent_record.identity_ref:
                raise ValueError("child runtime frame identity omits its active parent")
        key: tuple[int, MachineStackRef | None, ReturnPortID] | None = None
        if intern:
            key = (_iterative_state_hash(frame), parent, frame.identity.return_port)
            for existing_frame, existing in self._by_state.get(key, ()):
                if _iterative_state_equal(frame, existing_frame):
                    return existing
        reference = MachineStackRef._fast(self.scope, len(self._records))
        record = MachineStackRecord._fast(
            reference, frame, parent, frame.identity.return_port, identity_ref)
        self._records.append(record)
        self._jumps.append(())
        self._depths.append(0 if parent is None else self._depths[parent.slot] + 1)
        if key is not None:
            self._by_state.setdefault(key, []).append((frame, reference))
        return reference

    def update(
        self,
        reference: MachineStackRef,
        frame: ProductionFrame,
        *,
        intern: bool = True,
    ) -> MachineStackRef:
        if not intern:
            if reference.scope is not self.scope and reference.scope != self.scope:
                raise ValueError("runtime stack reference belongs to another source")
            records = self._records
            slot = reference.slot
            try:
                record = records[slot]
            except IndexError as error:
                raise ValueError("runtime stack reference is not registered") from error
            if record.reference is not reference and record.reference != reference:
                raise ValueError("runtime stack reference does not match its record")
            if (type(frame) is not type(record.frame)
                    or (frame.identity is not record.frame.identity
                        and frame.identity != record.frame.identity)):
                raise ValueError("runtime frame update must retain its production activation")
            new_ref = MachineStackRef._fast(self.scope, len(records))
            new_record = MachineStackRecord._fast(
                new_ref, frame, record.parent, record.return_port, record.identity_ref)
            records.append(new_record)
            self._jumps.append(self._jumps[slot])
            self._depths.append(self._depths[slot])
            return new_ref
        record = self.record(reference)
        if (type(frame) is not type(record.frame)
                or (frame.identity is not record.frame.identity
                    and frame.identity != record.frame.identity)):
            raise ValueError("runtime frame update must retain its production activation")
        parent = record.parent
        return_port = record.return_port
        key: tuple[int, MachineStackRef | None, ReturnPortID] | None = None
        if intern:
            key = (_iterative_state_hash(frame), parent, return_port)
            for existing_frame, existing in self._by_state.get(key, ()):
                if _iterative_state_equal(frame, existing_frame):
                    return existing
        new_ref = MachineStackRef._fast(self.scope, len(self._records))
        new_record = MachineStackRecord._fast(
            new_ref, frame, parent, return_port, record.identity_ref)
        self._records.append(new_record)
        self._jumps.append(self._jumps[reference.slot])
        self._depths.append(self._depths[reference.slot])
        if key is not None:
            self._by_state.setdefault(key, []).append((frame, new_ref))
        return new_ref

    def record(self, reference: MachineStackRef) -> MachineStackRecord:
        if reference.scope is not self.scope and reference.scope != self.scope:
            raise ValueError("runtime stack reference belongs to another source")
        try:
            record = self._records[reference.slot]
        except IndexError as error:
            raise ValueError("runtime stack reference is not registered") from error
        if record.reference is not reference and record.reference != reference:
            raise ValueError("runtime stack reference does not match its record")
        return record

    def return_value(
        self,
        reference: MachineStackRef,
        value: ProductionPortValue,
    ) -> ProductionResume:
        record = self.record(reference)
        return_port = record.return_port
        val_t = type(value)
        if val_t not in _RETURN_PORT_ALLOWED_TYPES[return_port]:
            if val_t not in _PRODUCTION_PORT_VALUE_TYPES:
                raise TypeError("production resume requires a registered typed port value")
            raise TypeError(
                f"{return_port.value} return port rejects "
                f"{val_t.__name__}")
        return ProductionResume._fast(record.parent, return_port, value)

    def parent_chain(self, reference: MachineStackRef) -> tuple[MachineStackRef, ...]:
        result: list[MachineStackRef] = []
        current: MachineStackRef | None = reference
        while current is not None:
            result.append(current)
            current = self.record(current).parent
        return tuple(result)

    def _ensure_jumps(self, slot: int) -> tuple[MachineStackRef, ...]:
        cached = self._jumps[slot]
        if cached:
            return cached
        rec = self._records[slot]
        parent = rec.parent
        if parent is None:
            return ()
        jumps: list[MachineStackRef] = [parent]
        while True:
            previous = jumps[-1]
            level = len(jumps) - 1
            ancestors = self._ensure_jumps(previous.slot)
            if level >= len(ancestors):
                break
            jumps.append(ancestors[level])
        res = tuple(jumps)
        self._jumps[slot] = res
        return res

    def is_strict_ancestor(self, ancestor: MachineStackRef,
                           descendant: MachineStackRef) -> bool:
        """Compare canonical stack ancestry using bounded indexed jumps."""
        self.record(ancestor)
        self.record(descendant)
        distance = self._depths[descendant.slot] - self._depths[ancestor.slot]
        if distance <= 0:
            return False
        current = descendant
        bit = 0
        while distance:
            if distance & 1:
                current = self._ensure_jumps(current.slot)[bit]
            distance >>= 1
            bit += 1
        return current == ancestor

    def __len__(self) -> int:
        return len(self._records)


@dataclass(frozen=True, slots=True)
class SyntaxWriteResult:
    original: SyntaxNode
    port: SyntaxFieldPort
    updated: SyntaxNode


@dataclass(frozen=True, slots=True)
class MachineWorkItem:
    cursor: BranchCursor
    stack: MachineStackRef | None
    active_guard: GuardID
    source_paths: tuple[tuple[SourceArmPathEntry, ...], ...] = ((),)
    last_token: ReadToken | None = None
    last_return: ProductionResume | None = None
    control_answer: ControlAnswerGroup | None = None
    lookahead_results: tuple[LookaheadObservation, ...] = ()
    syntax_writes: tuple[SyntaxWriteResult, ...] = ()
    diagnostics: tuple[EmitDiagnosticEffect, ...] = ()
    completed: bool = False
    result: ProductionPortValue | None = None

    def __post_init__(self) -> None:
        if type(self.cursor) is not BranchCursor:
            raise TypeError("machine work item requires a branch cursor")
        if self.stack is not None and type(self.stack) is not MachineStackRef:
            raise TypeError("machine work item stack must be a runtime stack reference")
        if type(self.active_guard) is not GuardID:
            raise TypeError("machine work item requires an active source guard")
        if type(self.source_paths) is not tuple or not self.source_paths or any(
                type(path) is not tuple or any(
                    type(entry) is not SourceArmPathEntry for entry in path)
                for path in self.source_paths):
            raise TypeError("machine work item paths must retain registered source arms")
        if self.last_token is not None and type(self.last_token) is not ReadToken:
            raise TypeError("machine token result must retain its cursor observation")
        if self.last_return is not None and type(self.last_return) is not ProductionResume:
            raise TypeError("machine return result must use a registered return port")
        if self.control_answer is not None and type(self.control_answer) is not ControlAnswerGroup:
            raise TypeError("machine control result must be a guarded answer group")
        if type(self.lookahead_results) is not tuple or any(
                type(observation) is not LookaheadObservation
                for observation in self.lookahead_results):
            raise TypeError("machine lookahead results must be registered observations")
        if len({observation.lookahead for observation in self.lookahead_results}) != len(
                self.lookahead_results):
            raise ValueError("machine work item repeats a lookahead result")
        if type(self.syntax_writes) is not tuple or any(
                type(write) is not SyntaxWriteResult for write in self.syntax_writes):
            raise TypeError("machine syntax writes must be immutable port results")
        if type(self.diagnostics) is not tuple or any(
                type(diagnostic) is not EmitDiagnosticEffect
                for diagnostic in self.diagnostics):
            raise TypeError("machine diagnostics must remain a local immutable transaction")
        if type(self.completed) is not bool:
            raise TypeError("machine completion flag must be concrete")
        if self.result is not None and type(self.result) not in _PRODUCTION_PORT_VALUE_TYPES:
            raise TypeError("machine result must be a registered typed port value")
        if self.completed and self.stack is not None:
            raise ValueError("completed work item cannot retain an active frame stack")

    def _clone(
        self,
        *,
        cursor: BranchCursor | None = None,
        stack: MachineStackRef | None = ...,  # type: ignore[assignment]
        active_guard: GuardID | None = None,
        source_paths: tuple[tuple[SourceArmPathEntry, ...], ...] | None = None,
        last_token: ReadToken | None = ...,  # type: ignore[assignment]
        last_return: ProductionResume | None = ...,  # type: ignore[assignment]
        control_answer: ControlAnswerGroup | None = ...,  # type: ignore[assignment]
        lookahead_results: tuple[LookaheadObservation, ...] | None = None,
        syntax_writes: tuple[SyntaxWriteResult, ...] | None = None,
        diagnostics: tuple[EmitDiagnosticEffect, ...] | None = None,
        completed: bool | None = None,
        result: ProductionPortValue | None = ...,  # type: ignore[assignment]
    ) -> MachineWorkItem:
        obj = object.__new__(MachineWorkItem)
        object.__setattr__(obj, "cursor", self.cursor if cursor is None else cursor)
        object.__setattr__(obj, "stack", self.stack if stack is ... else stack)
        object.__setattr__(obj, "active_guard", self.active_guard if active_guard is None else active_guard)
        object.__setattr__(obj, "source_paths", self.source_paths if source_paths is None else source_paths)
        object.__setattr__(obj, "last_token", self.last_token if last_token is ... else last_token)
        object.__setattr__(obj, "last_return", self.last_return if last_return is ... else last_return)
        object.__setattr__(obj, "control_answer", self.control_answer if control_answer is ... else control_answer)
        object.__setattr__(obj, "lookahead_results", self.lookahead_results if lookahead_results is None else lookahead_results)
        object.__setattr__(obj, "syntax_writes", self.syntax_writes if syntax_writes is None else syntax_writes)
        object.__setattr__(obj, "diagnostics", self.diagnostics if diagnostics is None else diagnostics)
        object.__setattr__(obj, "completed", self.completed if completed is None else completed)
        object.__setattr__(obj, "result", self.result if result is ... else result)
        return obj

    def _with_stack(
        self, stack: MachineStackRef, cursor: BranchCursor | None = None,
    ) -> MachineWorkItem:
        obj = object.__new__(MachineWorkItem)
        _MWI_SET_CURSOR(obj, self.cursor if cursor is None else cursor)
        _MWI_SET_STACK(obj, stack)
        _MWI_SET_GUARD(obj, self.active_guard)
        _MWI_SET_PATHS(obj, self.source_paths)
        _MWI_SET_LAST_TOKEN(obj, None)
        _MWI_SET_LAST_RETURN(obj, None)
        _MWI_SET_CONTROL_ANSWER(obj, None)
        _MWI_SET_LOOKAHEAD(obj, () if cursor is not None else self.lookahead_results)
        _MWI_SET_WRITES(obj, self.syntax_writes)
        _MWI_SET_DIAGS(obj, self.diagnostics)
        _MWI_SET_COMPLETED(obj, self.completed)
        _MWI_SET_RESULT(obj, self.result)
        return obj

    def _with_token(
        self,
        cursor: BranchCursor,
        token: ReadToken | None,
        lookahead_results: tuple[LookaheadObservation, ...],
    ) -> MachineWorkItem:
        obj = object.__new__(MachineWorkItem)
        _MWI_SET_CURSOR(obj, cursor)
        _MWI_SET_STACK(obj, self.stack)
        _MWI_SET_GUARD(obj, self.active_guard)
        _MWI_SET_PATHS(obj, self.source_paths)
        _MWI_SET_LAST_TOKEN(obj, token)
        _MWI_SET_LAST_RETURN(obj, None)
        _MWI_SET_CONTROL_ANSWER(obj, None)
        _MWI_SET_LOOKAHEAD(obj, lookahead_results)
        _MWI_SET_WRITES(obj, self.syntax_writes)
        _MWI_SET_DIAGS(obj, self.diagnostics)
        _MWI_SET_COMPLETED(obj, self.completed)
        _MWI_SET_RESULT(obj, self.result)
        return obj

    def _with_return(
        self, resume: ProductionResume, cursor: BranchCursor | None = None,
    ) -> MachineWorkItem:
        obj = object.__new__(MachineWorkItem)
        _MWI_SET_CURSOR(obj, self.cursor if cursor is None else cursor)
        _MWI_SET_GUARD(obj, self.active_guard)
        _MWI_SET_PATHS(obj, self.source_paths)
        _MWI_SET_LAST_TOKEN(obj, None)
        _MWI_SET_LAST_RETURN(obj, resume)
        _MWI_SET_CONTROL_ANSWER(obj, None)
        _MWI_SET_LOOKAHEAD(obj, () if cursor is not None else self.lookahead_results)
        _MWI_SET_WRITES(obj, self.syntax_writes)
        _MWI_SET_DIAGS(obj, self.diagnostics)
        if resume.caller is None:
            _MWI_SET_STACK(obj, None)
            _MWI_SET_COMPLETED(obj, True)
            _MWI_SET_RESULT(obj, resume.value)
        else:
            _MWI_SET_STACK(obj, resume.caller)
            _MWI_SET_COMPLETED(obj, self.completed)
            _MWI_SET_RESULT(obj, self.result)
        return obj


_MWI_SET_CURSOR = getattr(MachineWorkItem, "cursor").__set__
_MWI_SET_STACK = getattr(MachineWorkItem, "stack").__set__
_MWI_SET_GUARD = getattr(MachineWorkItem, "active_guard").__set__
_MWI_SET_PATHS = getattr(MachineWorkItem, "source_paths").__set__
_MWI_SET_LAST_TOKEN = getattr(MachineWorkItem, "last_token").__set__
_MWI_SET_LAST_RETURN = getattr(MachineWorkItem, "last_return").__set__
_MWI_SET_CONTROL_ANSWER = getattr(MachineWorkItem, "control_answer").__set__
_MWI_SET_LOOKAHEAD = getattr(MachineWorkItem, "lookahead_results").__set__
_MWI_SET_WRITES = getattr(MachineWorkItem, "syntax_writes").__set__
_MWI_SET_DIAGS = getattr(MachineWorkItem, "diagnostics").__set__
_MWI_SET_COMPLETED = getattr(MachineWorkItem, "completed").__set__
_MWI_SET_RESULT = getattr(MachineWorkItem, "result").__set__


@dataclass(frozen=True, slots=True)
class MachineEffectBatch:
    work_items: tuple[MachineWorkItem, ...]

    def __post_init__(self) -> None:
        if type(self.work_items) is not tuple or any(
                type(item) is not MachineWorkItem for item in self.work_items):
            raise TypeError("machine effect batch requires immutable work items")


def _fast_batch_one(item: MachineWorkItem) -> MachineEffectBatch:
    batch = object.__new__(MachineEffectBatch)
    object.__setattr__(batch, "work_items", (item,))
    return batch


@dataclass(frozen=True, slots=True)
class _ArrayScanOutcome:
    cursor: BranchCursor
    guard: GuardID
    paths: tuple[tuple[SourceArmPathEntry, ...], ...]
    depth: int
    answer: bool | None


@dataclass(frozen=True, slots=True)
class _ArrayScanStep:
    cursor: BranchCursor
    guard: GuardID
    paths: tuple[tuple[SourceArmPathEntry, ...], ...]
    depth: int
    stop_key: tuple[object, ...] | None
    sink: int


@dataclass(frozen=True, slots=True)
class _ArrayScanJoin:
    suffix: BranchCursor
    guard: GuardID
    paths: tuple[tuple[SourceArmPathEntry, ...], ...]
    stop_key: tuple[object, ...] | None
    child_sink: int
    parent_sink: int


class ProductionMachine:
    """Apply production effects to isolated source-local work-item snapshots."""

    def __init__(
        self,
        frame_table: FrameTable,
        stack_table: MachineStackTable,
        guards: GuardArena,
        initial_source_paths: tuple[tuple[SourceArmPathEntry, ...], ...] = ((),),
    ) -> None:
        if type(frame_table) is not FrameTable or type(stack_table) is not MachineStackTable:
            raise TypeError("production machine requires registered frame tables")
        if stack_table.frame_table is not frame_table:
            raise ValueError("production machine frame and stack tables do not match")
        if type(guards) is not GuardArena:
            raise TypeError("production machine requires its source guard arena")
        if type(initial_source_paths) is not tuple or not initial_source_paths or any(
                type(path) is not tuple or any(
                    type(entry) is not SourceArmPathEntry for entry in path)
                for path in initial_source_paths):
            raise TypeError("production machine requires immutable active source paths")
        self.frame_table = frame_table
        self.stack_table = stack_table
        self.guards = guards
        self.initial_source_paths = initial_source_paths
        self.control_resolver = ControlDemandResolver(guards)
        self._has_branched = False
        self._indexed_dag: SourceTokenDAG | None = None
        self._dag_arm_choices: dict[SourceAlternativeID, tuple[SourceChoice, ...]] = {}

    @staticmethod
    def project_completed_result(item: MachineWorkItem) -> Any:
        """Return the ordinary AST/scalar value after a root result completes."""
        if type(item) is not MachineWorkItem or not item.completed:
            raise ValueError("only a completed production result can be projected")
        if item.result is None:
            return None
        return project_production_result(item.result)

    def start_expression(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stop_at_logical: bool = False,
        min_precedence: int = 0,
    ) -> MachineWorkItem:
        """Create a source-local expression root without an AST parser adapter."""
        if type(cursor) is not BranchCursor:
            raise TypeError("expression root requires a branch cursor")
        if type(lexical_scope) is not ParserScopeRef:
            raise TypeError("expression root requires a registered lexical scope")
        if lexical_scope.source_scope != self.stack_table.scope:
            raise ValueError("expression lexical scope belongs to another machine")
        if type(active_guard) is not GuardID:
            raise TypeError("expression root requires an active source guard")
        if type(stop_at_logical) is not bool:
            raise TypeError("stop_at_logical must be a concrete grammar control")
        if type(min_precedence) is not int or min_precedence < 0:
            raise ValueError("minimum precedence must be non-negative")

        cursor_input = cursor.current.input
        if isinstance(cursor_input, AstOnlyTokenInput):
            if self.stack_table.scope.source_id is not None:
                raise ValueError("AST-only input cannot enter a canonical machine scope")
            if self.stack_table.scope.ast_source_path != cursor_input.source_path:
                raise ValueError("AST-only input path differs from its machine scope")
        elif isinstance(cursor_input, CanonicalSourceInput):
            if self.stack_table.scope.source_id != cursor_input.source_id:
                raise ValueError("canonical input belongs to another machine source")

        activation = activation_for_cursor(cursor.current)
        identity = FrameIdentity(
            ProductionID.PARSE_EXPRESSION,
            activation,
            lexical_scope,
            None,
            CallSiteID.ROOT,
            ("root-expression", *activation.structural_key),
        )
        root = ExpressionFrame(
            identity, ExpressionPhase.ENTER,
            stop_at_logical, min_precedence)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_primary(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stop_at_logical: bool = False,
        min_precedence: int = 0,
        allow_implied_do: bool = False,
    ) -> MachineWorkItem:
        """Create a native primary root for ordinary production wrappers."""
        if type(cursor) is not BranchCursor:
            raise TypeError("primary root requires a branch cursor")
        if type(lexical_scope) is not ParserScopeRef:
            raise TypeError("primary root requires a registered lexical scope")
        if lexical_scope.source_scope != self.stack_table.scope:
            raise ValueError("primary lexical scope belongs to another machine")
        if type(active_guard) is not GuardID:
            raise TypeError("primary root requires an active source guard")
        if type(stop_at_logical) is not bool:
            raise TypeError("stop_at_logical must be a concrete grammar control")
        if type(min_precedence) is not int or min_precedence < 0:
            raise ValueError("minimum precedence must be non-negative")
        if type(allow_implied_do) is not bool:
            raise TypeError("implied-do capability must be concrete")

        cursor_input = cursor.current.input
        if isinstance(cursor_input, AstOnlyTokenInput):
            if self.stack_table.scope.source_id is not None:
                raise ValueError("AST-only input cannot enter a canonical machine scope")
            if self.stack_table.scope.ast_source_path != cursor_input.source_path:
                raise ValueError("AST-only input path differs from its machine scope")
        elif isinstance(cursor_input, CanonicalSourceInput):
            if self.stack_table.scope.source_id != cursor_input.source_id:
                raise ValueError("canonical input belongs to another machine source")

        activation = activation_for_cursor(cursor.current)
        identity = FrameIdentity(
            ProductionID.PARSE_PRIMARY,
            activation,
            lexical_scope,
            None,
            CallSiteID.ROOT,
            ("root-primary", *activation.structural_key),
        )
        root = PrimaryFrame(
            identity, PrimaryPhase.ENTER, stop_at_logical, min_precedence,
            allow_implied_do=allow_implied_do)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_literal(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
    ) -> MachineWorkItem:
        """Create a distinct registered literal production activation."""
        if type(cursor) is not BranchCursor:
            raise TypeError("literal root requires a branch cursor")
        if type(lexical_scope) is not ParserScopeRef:
            raise TypeError("literal root requires a registered lexical scope")
        if lexical_scope.source_scope != self.stack_table.scope:
            raise ValueError("literal lexical scope belongs to another machine")
        if type(active_guard) is not GuardID:
            raise TypeError("literal root requires an active source guard")

        cursor_input = cursor.current.input
        if isinstance(cursor_input, AstOnlyTokenInput):
            if self.stack_table.scope.source_id is not None:
                raise ValueError("AST-only input cannot enter a canonical machine scope")
            if self.stack_table.scope.ast_source_path != cursor_input.source_path:
                raise ValueError("AST-only input path differs from its machine scope")
        elif isinstance(cursor_input, CanonicalSourceInput):
            if self.stack_table.scope.source_id != cursor_input.source_id:
                raise ValueError("canonical input belongs to another machine source")

        observation = cursor.peek()
        allowed = (
            TokenKind.INTEGER_LIT, TokenKind.REAL_LIT, TokenKind.DOUBLE_LIT,
            TokenKind.STRING_LIT, TokenKind.HEX_LIT, TokenKind.OCTAL_LIT,
            TokenKind.BINARY_LIT, TokenKind.HOLLERITH, TokenKind.OPERATOR,
            TokenKind.IDENTIFIER,
        )
        if observation is None or isinstance(observation, CanonicalTokenChoice):
            raise ValueError("literal root requires a concrete literal token")
        if observation.kind not in allowed:
            raise ValueError("literal root token is outside the literal lexical category")
        if (observation.kind is TokenKind.OPERATOR
                and not observation.value.upper().startswith((".TRUE.", ".FALSE."))):
            raise ValueError("literal root operator is not a logical literal")
        if (observation.kind is TokenKind.IDENTIFIER
                and not observation.value.endswith("_")):
            raise ValueError("literal root identifier is not a character-kind prefix")

        activation = activation_for_cursor(cursor.current)
        identity = FrameIdentity(
            ProductionID.PARSE_LITERAL,
            activation,
            lexical_scope,
            None,
            CallSiteID.ROOT,
            ("root-literal", *activation.structural_key),
        )
        root = LiteralFrame(identity, LiteralPhase.ENTER)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_type_kind(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        base_type: str,
    ) -> MachineWorkItem:
        """Create a source-anchored type-kind selector production root."""
        if type(cursor) is not BranchCursor:
            raise TypeError("type-kind root requires a branch cursor")
        if type(lexical_scope) is not ParserScopeRef:
            raise TypeError("type-kind root requires a registered lexical scope")
        if lexical_scope.source_scope != self.stack_table.scope:
            raise ValueError("type-kind lexical scope belongs to another machine")
        if type(active_guard) is not GuardID:
            raise TypeError("type-kind root requires an active source guard")
        if type(base_type) is not str or not base_type:
            raise ValueError("type-kind root requires concrete base spelling")
        cursor_input = cursor.current.input
        if isinstance(cursor_input, AstOnlyTokenInput):
            if self.stack_table.scope.source_id is not None:
                raise ValueError("AST-only input cannot enter a canonical machine scope")
            if self.stack_table.scope.ast_source_path != cursor_input.source_path:
                raise ValueError("AST-only input path differs from its machine scope")
        elif isinstance(cursor_input, CanonicalSourceInput):
            if self.stack_table.scope.source_id != cursor_input.source_id:
                raise ValueError("canonical input belongs to another machine")
        activation = activation_for_cursor(cursor.current)
        identity = FrameIdentity(
            ProductionID.PARSE_TYPE_KIND,
            activation,
            lexical_scope,
            None,
            CallSiteID.ROOT,
            ("root-type-kind", *activation.structural_key),
        )
        root = TypeKindFrame(identity, TypeKindPhase.ENTER, base_type)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_len_value(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
    ) -> MachineWorkItem:
        """Create a registered CHARACTER length-value production root."""
        if type(cursor) is not BranchCursor:
            raise TypeError("length-value root requires a branch cursor")
        if type(lexical_scope) is not ParserScopeRef:
            raise TypeError("length-value root requires a registered lexical scope")
        if lexical_scope.source_scope != self.stack_table.scope:
            raise ValueError("length-value lexical scope belongs to another machine")
        if type(active_guard) is not GuardID:
            raise TypeError("length-value root requires an active source guard")
        cursor_input = cursor.current.input
        if isinstance(cursor_input, AstOnlyTokenInput):
            if self.stack_table.scope.source_id is not None:
                raise ValueError("AST-only input cannot enter a canonical machine scope")
            if self.stack_table.scope.ast_source_path != cursor_input.source_path:
                raise ValueError("AST-only input path differs from its machine scope")
        elif isinstance(cursor_input, CanonicalSourceInput):
            if self.stack_table.scope.source_id != cursor_input.source_id:
                raise ValueError("canonical input belongs to another machine source")
        activation = activation_for_cursor(cursor.current)
        identity = FrameIdentity(
            ProductionID.PARSE_LEN_VALUE,
            activation,
            lexical_scope,
            None,
            CallSiteID.ROOT,
            ("root-len-value", *activation.structural_key),
        )
        root = LengthValueFrame(identity, LengthValuePhase.ENTER)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_character_length(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
    ) -> MachineWorkItem:
        """Create a registered CHARACTER type-parameter suffix root."""
        if type(cursor) is not BranchCursor:
            raise TypeError("character-length root requires a branch cursor")
        if type(lexical_scope) is not ParserScopeRef:
            raise TypeError("character-length root requires a registered lexical scope")
        if lexical_scope.source_scope != self.stack_table.scope:
            raise ValueError("character-length lexical scope belongs to another machine")
        if type(active_guard) is not GuardID:
            raise TypeError("character-length root requires an active source guard")
        cursor_input = cursor.current.input
        if isinstance(cursor_input, AstOnlyTokenInput):
            if self.stack_table.scope.source_id is not None:
                raise ValueError("AST-only input cannot enter a canonical machine scope")
            if self.stack_table.scope.ast_source_path != cursor_input.source_path:
                raise ValueError("AST-only input path differs from its machine scope")
        elif isinstance(cursor_input, CanonicalSourceInput):
            if self.stack_table.scope.source_id != cursor_input.source_id:
                raise ValueError("canonical input belongs to another machine source")
        activation = activation_for_cursor(cursor.current)
        identity = FrameIdentity(
            ProductionID.PARSE_CHARACTER_LENGTH,
            activation,
            lexical_scope,
            None,
            CallSiteID.ROOT,
            ("root-character-length", *activation.structural_key),
        )
        root = CharacterLengthFrame(identity, CharacterLengthPhase.ENTER)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def _validate_start_inputs(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        label: str,
    ) -> ActivationAnchor:
        if type(cursor) is not BranchCursor:
            raise TypeError(f"{label} root requires a branch cursor")
        if type(lexical_scope) is not ParserScopeRef:
            raise TypeError(f"{label} root requires a registered lexical scope")
        if lexical_scope.source_scope != self.stack_table.scope:
            raise ValueError(f"{label} lexical scope belongs to another machine")
        if type(active_guard) is not GuardID:
            raise TypeError(f"{label} root requires an active source guard")
        cursor_input = cursor.current.input
        if isinstance(cursor_input, AstOnlyTokenInput):
            if self.stack_table.scope.source_id is not None:
                raise ValueError("AST-only input cannot enter a canonical machine scope")
            if self.stack_table.scope.ast_source_path != cursor_input.source_path:
                raise ValueError("AST-only input path differs from its machine scope")
        elif isinstance(cursor_input, CanonicalSourceInput):
            if self.stack_table.scope.source_id != cursor_input.source_id:
                raise ValueError("canonical input belongs to another machine source")
        return activation_for_cursor(cursor.current)

    def start_simple_statement(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
    ) -> MachineWorkItem:
        """Create a typed simple-statement production root."""
        activation = self._validate_start_inputs(
            cursor, lexical_scope, active_guard, "statement")
        identity = FrameIdentity(
            ProductionID.PARSE_SIMPLE_STATEMENT, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-simple-stmt", *activation.structural_key),
        )
        root = SimpleStatementFrame(
            identity, SimpleStatementPhase.ENTER, stmt_label=stmt_label)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_if_construct(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
        construct_name: str = "",
    ) -> MachineWorkItem:
        """Create a typed IF-construct production root."""
        activation = self._validate_start_inputs(
            cursor, lexical_scope, active_guard, "if-construct")
        identity = FrameIdentity(
            ProductionID.PARSE_IF_CONSTRUCT, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-if-construct", *activation.structural_key),
        )
        root = IfConstructFrame(
            identity, IfConstructPhase.ENTER,
            stmt_label=stmt_label, construct_name=construct_name)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_do_construct(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
        construct_name: str = "",
    ) -> MachineWorkItem:
        """Create a typed DO-construct production root."""
        activation = self._validate_start_inputs(
            cursor, lexical_scope, active_guard, "do-construct")
        identity = FrameIdentity(
            ProductionID.PARSE_DO_CONSTRUCT, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-do-construct", *activation.structural_key),
        )
        root = DoConstructFrame(
            identity, DoConstructPhase.ENTER,
            stmt_label=stmt_label, construct_name=construct_name)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_statement_body(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
    ) -> MachineWorkItem:
        """Create a typed iterative statement-body production root."""
        activation = self._validate_start_inputs(
            cursor, lexical_scope, active_guard, "statement-body")
        identity = FrameIdentity(
            ProductionID.PARSE_STATEMENT_BODY, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-stmt-body", *activation.structural_key),
        )
        root = StatementBodyFrame(identity, StatementBodyPhase.NEXT_STMT)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_select_case(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
        construct_name: str = "",
    ) -> MachineWorkItem:
        activation = self._validate_start_inputs(
            cursor, lexical_scope, active_guard, "select-case")
        identity = FrameIdentity(
            ProductionID.PARSE_SELECT_CASE, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-select-case", *activation.structural_key),
        )
        root = SelectCaseFrame(
            identity, SelectCasePhase.ENTER,
            stmt_label=stmt_label, construct_name=construct_name)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_where_construct(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
        construct_name: str = "",
    ) -> MachineWorkItem:
        activation = self._validate_start_inputs(
            cursor, lexical_scope, active_guard, "where-construct")
        identity = FrameIdentity(
            ProductionID.PARSE_WHERE_CONSTRUCT, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-where-construct", *activation.structural_key),
        )
        root = WhereConstructFrame(
            identity, WhereConstructPhase.ENTER,
            stmt_label=stmt_label, construct_name=construct_name)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_block_construct(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
        name: str = "",
    ) -> MachineWorkItem:
        activation = self._validate_start_inputs(
            cursor, lexical_scope, active_guard, "block-construct")
        identity = FrameIdentity(
            ProductionID.PARSE_BLOCK_CONSTRUCT, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-block-construct", *activation.structural_key),
        )
        root = BlockConstructFrame(
            identity, BlockConstructPhase.ENTER,
            stmt_label=stmt_label, name=name)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_associate_construct(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
        name: str = "",
    ) -> MachineWorkItem:
        activation = self._validate_start_inputs(
            cursor, lexical_scope, active_guard, "associate-construct")
        identity = FrameIdentity(
            ProductionID.PARSE_ASSOCIATE_CONSTRUCT, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-associate-construct", *activation.structural_key),
        )
        root = AssociateConstructFrame(
            identity, AssociateConstructPhase.ENTER,
            stmt_label=stmt_label, name=name)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_call_stmt(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
    ) -> MachineWorkItem:
        activation = self._validate_start_inputs(
            cursor, lexical_scope, active_guard, "call-stmt")
        identity = FrameIdentity(
            ProductionID.PARSE_CALL_STMT, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-call-stmt", *activation.structural_key),
        )
        root = CallStmtFrame(identity, CallStmtPhase.ENTER, stmt_label=stmt_label)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_declaration(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
    ) -> MachineWorkItem:
        activation = self._validate_start_inputs(
            cursor, lexical_scope, active_guard, "declaration")
        identity = FrameIdentity(
            ProductionID.PARSE_DECLARATION, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-declaration", *activation.structural_key),
        )
        root = DeclarationFrame(identity, DeclarationPhase.ENTER, stmt_label=stmt_label)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_unit(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
    ) -> MachineWorkItem:
        activation = self._validate_start_inputs(
            cursor, lexical_scope, active_guard, "unit")
        identity = FrameIdentity(
            ProductionID.PARSE_UNIT, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-unit", *activation.structural_key),
        )
        root = UnitFrame(identity, UnitPhase.PREFIX, stmt_label=stmt_label)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_program_file(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
    ) -> MachineWorkItem:
        activation = self._validate_start_inputs(
            cursor, lexical_scope, active_guard, "program-file")
        identity = FrameIdentity(
            ProductionID.PARSE_PROGRAM_FILE, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-program-file", *activation.structural_key),
        )
        root = ProgramFileFrame(identity, ProgramFilePhase.NEXT_UNIT)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_io_stmt(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
    ) -> MachineWorkItem:
        activation = self._validate_start_inputs(
            cursor, lexical_scope, active_guard, "io-stmt")
        identity = FrameIdentity(
            ProductionID.PARSE_IO_STMT, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-io-stmt", *activation.structural_key),
        )
        root = IoStmtFrame(identity, IoStmtPhase.ENTER, stmt_label=stmt_label)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_allocate_stmt(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
    ) -> MachineWorkItem:
        activation = self._validate_start_inputs(
            cursor, lexical_scope, active_guard, "allocate-stmt")
        identity = FrameIdentity(
            ProductionID.PARSE_ALLOCATE_STMT, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-allocate-stmt", *activation.structural_key),
        )
        root = AllocateStmtFrame(identity, AllocateStmtPhase.ENTER, stmt_label=stmt_label)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_type_decl(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
    ) -> MachineWorkItem:
        activation = self._validate_start_inputs(
            cursor, lexical_scope, active_guard, "type-decl")
        identity = FrameIdentity(
            ProductionID.PARSE_TYPE_DECL, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-type-decl", *activation.structural_key),
        )
        root = TypeDeclFrame(identity, TypeDeclPhase.ENTER, stmt_label=stmt_label)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_interface(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
    ) -> MachineWorkItem:
        activation = self._validate_start_inputs(
            cursor, lexical_scope, active_guard, "interface")
        identity = FrameIdentity(
            ProductionID.PARSE_INTERFACE, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-interface", *activation.structural_key),
        )
        root = InterfaceFrame(identity, InterfacePhase.ENTER, stmt_label=stmt_label)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_forall_construct(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
    ) -> MachineWorkItem:
        activation = self._validate_start_inputs(
            cursor, lexical_scope, active_guard, "forall")
        identity = FrameIdentity(
            ProductionID.PARSE_FORALL_CONSTRUCT, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-forall", *activation.structural_key),
        )
        root = ForallConstructFrame(identity, ForallConstructPhase.ENTER, stmt_label=stmt_label)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_select_type(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
    ) -> MachineWorkItem:
        activation = self._validate_start_inputs(
            cursor, lexical_scope, active_guard, "select-type")
        identity = FrameIdentity(
            ProductionID.PARSE_SELECT_TYPE, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-select-type", *activation.structural_key),
        )
        root = SelectTypeFrame(identity, SelectTypePhase.ENTER, stmt_label=stmt_label)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def start_expression_list(
        self,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        allow_implied_do: bool = False,
        allow_keywords: bool = False,
        keyword_offset: int = 0,
    ) -> MachineWorkItem:
        """Create a typed expression-list production root."""
        if type(cursor) is not BranchCursor:
            raise TypeError("expression-list root requires a branch cursor")
        if type(lexical_scope) is not ParserScopeRef:
            raise TypeError("expression-list root requires a registered lexical scope")
        if lexical_scope.source_scope != self.stack_table.scope:
            raise ValueError("expression-list lexical scope belongs to another machine")
        if type(active_guard) is not GuardID:
            raise TypeError("expression-list root requires an active source guard")
        if type(allow_implied_do) is not bool or type(allow_keywords) is not bool:
            raise TypeError("expression-list grammar capabilities must be concrete")
        if type(keyword_offset) is not int or keyword_offset < 0:
            raise ValueError("expression-list keyword offset must be non-negative")
        cursor_input = cursor.current.input
        if isinstance(cursor_input, AstOnlyTokenInput):
            if self.stack_table.scope.source_id is not None:
                raise ValueError("AST-only input cannot enter a canonical machine scope")
            if self.stack_table.scope.ast_source_path != cursor_input.source_path:
                raise ValueError("AST-only input path differs from its machine scope")
        elif isinstance(cursor_input, CanonicalSourceInput):
            if self.stack_table.scope.source_id != cursor_input.source_id:
                raise ValueError("canonical input belongs to another machine source")
        activation = activation_for_cursor(cursor.current)
        identity = FrameIdentity(
            ProductionID.PARSE_EXPRESSION_LIST, activation, lexical_scope, None,
            CallSiteID.ROOT, ("root-expression-list", *activation.structural_key),
        )
        root = ExpressionListFrame(
            identity, ExpressionListPhase.ENTER, allow_implied_do,
            allow_keywords, keyword_offset)
        stack = self.stack_table.push(None, root)
        return MachineWorkItem(
            cursor, stack, active_guard, source_paths=self.initial_source_paths)

    def child_identity(
        self,
        item: MachineWorkItem,
        production: ProductionID,
        call_site: CallSiteID,
        token: ReadToken,
        occurrence: tuple[str | int, ...] = (),
        *,
        cursor: BranchCursor | None = None,
    ) -> FrameIdentity:
        """Build a flat source identity for one child at its starting token."""
        if item.stack is None:
            raise ValueError("a root-complete work item cannot create a child identity")
        if type(production) is not ProductionID:
            raise TypeError("child identity requires a registered production")
        if type(call_site) is not CallSiteID or call_site is CallSiteID.ROOT:
            raise TypeError("child identity requires a registered non-root call site")
        if type(token) is not ReadToken:
            raise TypeError("child identity requires the token anchoring its activation")
        target_cursor = item.cursor
        if cursor is not None:
            if (cursor.current.input is not item.cursor.current.input
                    and not _same_cursor_source(cursor.current.input, item.cursor.current.input)):
                raise ValueError("child cursor belongs to a different source scope")
            target_cursor = cursor
        cursor_token = target_cursor.peek()
        if cursor_token is not token and (type(cursor_token) is not ReadToken or cursor_token != token):
            raise ValueError("child token is not the current token on its branch cursor")
        if type(occurrence) is not tuple or (occurrence and any(
                type(part) not in (str, int) for part in occurrence)):
            raise TypeError("child occurrence must be a flat immutable scalar tuple")
        if (token.source_id is not self.stack_table.scope.source_id
                and token.source_id != self.stack_table.scope.source_id):
            raise ValueError("child token belongs to a different machine source")
        if token.source_id is None:
            cursor_input = target_cursor.current.input
            if type(cursor_input) is not AstOnlyTokenInput:
                raise ValueError("AST-only child token is outside its input capability")
            if token.source_file != cursor_input.source_path:
                raise ValueError("AST-only child token changed its diagnostic source path")
        elif type(token.token) is not CanonicalLexicalToken:
            raise TypeError("canonical child token requires frozen lexical data")

        caller_rec = self.stack_table.record(item.stack)
        caller = caller_rec.frame
        caller_ref = caller_rec.identity_ref
        token_key = _token_activation_key(token)
        activation = ActivationAnchor._fast(
            token.source_id,
            ("production-token", production.value, *token_key),
        )
        source_occurrence = (
            "child-call", call_site.value, production.value, *token_key, *occurrence)
        return FrameIdentity._fast(
            production,
            activation,
            caller.identity.lexical_scope,
            caller_ref,
            call_site,
            source_occurrence,
            _CALL_SITE_RETURN_PORT[call_site],
        )

    def child_identity_at_cursor(
        self,
        item: MachineWorkItem,
        production: ProductionID,
        call_site: CallSiteID,
        *,
        cursor: BranchCursor | None = None,
    ) -> FrameIdentity:
        """Anchor a child before its first token, including a source choice."""
        if item.stack is None or call_site is CallSiteID.ROOT:
            raise ValueError("child activation requires an active parent and call site")
        target_cursor = item.cursor
        if cursor is not None:
            if (cursor.current.input is not item.cursor.current.input
                    and not _same_cursor_source(cursor.current.input, item.cursor.current.input)):
                raise ValueError("child cursor belongs to a different source scope")
            target_cursor = cursor
        caller_rec = self.stack_table.record(item.stack)
        caller = caller_rec.frame
        anchor = activation_for_cursor(target_cursor.current)
        return FrameIdentity._fast(
            production, anchor, caller.identity.lexical_scope,
            caller_rec.identity_ref, call_site,
            ("child-cursor", call_site.value, production.value, *anchor.structural_key),
            _CALL_SITE_RETURN_PORT[call_site],
        )

    def call_expression(
        self,
        item: MachineWorkItem,
        call_site: CallSiteID,
        token: ReadToken,
        stop_at_logical: bool,
        min_precedence: int,
        continuation: ProductionFrame,
    ) -> MachineEffectBatch:
        """Push an expression child through its static return port."""
        identity = self.child_identity(
            item, ProductionID.PARSE_EXPRESSION, call_site, token)
        child = ExpressionFrame(
            identity, ExpressionPhase.ENTER, stop_at_logical, min_precedence)
        return self.apply(item, CallProductionEffect(
            child, identity.return_port, continuation))

    def call_primary(
        self,
        item: MachineWorkItem,
        token: ReadToken,
        stop_at_logical: bool,
        min_precedence: int,
        continuation: ExpressionFrame,
    ) -> MachineEffectBatch:
        """Push the primary child of an expression through its registered port."""
        identity = self.child_identity(
            item, ProductionID.PARSE_PRIMARY, CallSiteID.EXPRESSION_PRIMARY, token)
        child = PrimaryFrame(
            identity, PrimaryPhase.ENTER, stop_at_logical, min_precedence)
        return self.apply(item, CallProductionEffect(
            child, ReturnPortID.EXPRESSION_PRIMARY, continuation))

    def apply_batch(
        self,
        items: tuple[MachineWorkItem, ...],
        effect: ProductionEffect,
    ) -> MachineEffectBatch:
        if type(items) is not tuple or any(type(item) is not MachineWorkItem for item in items):
            raise TypeError("machine batch requires immutable registered work items")
        produced: list[MachineWorkItem] = []
        for item in items:
            produced.extend(self.apply(item, effect).work_items)
        return self._batch(tuple(produced))

    def _drive(
        self,
        work_items: tuple[MachineWorkItem, ...],
        step: Callable[[MachineWorkItem], ProductionEffect],
    ) -> tuple[MachineWorkItem, ...]:
        """Run the registered kernel stepper to completion with a work queue.

        Each production transition is represented by one registered effect;
        recursive parser calls are therefore returned to the queue as frame
        pushes instead of Python calls.  Completed branches stay separate so
        only a production kernel with the right return schema can join syntax.
        """
        if type(work_items) is not tuple or any(
                type(item) is not MachineWorkItem for item in work_items):
            raise TypeError("machine driver requires immutable registered work items")
        if not callable(step):
            raise TypeError("machine requires a production-kernel stepper")
        pending = deque(work_items)
        if len(pending) > 1:
            self._has_branched = True
        completed: list[MachineWorkItem] = []
        if len(pending) == 1 and not pending[0].completed:
            item = pending.popleft()
            stack_table = self.stack_table
            while True:
                effect = step(item)
                eff_t = type(effect)
                if eff_t is ContinueProductionEffect:
                    c_eff = cast(ContinueProductionEffect, effect)
                    if item.stack is not None:
                        eff_cur = c_eff.cursor
                        if (eff_cur is not None
                                and eff_cur.current.input is not item.cursor.current.input
                                and not _same_cursor_source(eff_cur.current.input, item.cursor.current.input)):
                            raise ValueError("effect cursor belongs to a different source scope")
                        updated_stack = stack_table.update(
                            item.stack, c_eff.continuation, intern=self._has_branched)
                        item = item._with_stack(updated_stack, eff_cur)
                        continue
                elif eff_t is ReadTokenEffect:
                    rt_eff = cast(ReadTokenEffect, effect)
                    if item.cursor.returns is None:
                        cur = item.cursor.current
                        inp = cur.input
                        pos = cur.position
                        if type(inp) is CanonicalSourceInput:
                            items = inp.items
                            obs = items[pos] if pos < len(items) else None
                        else:
                            ast_inp = cast(AstOnlyTokenInput, inp)
                            tokens = ast_inp.tokens
                            if pos >= len(tokens):
                                obs = None
                            else:
                                rt = ast_inp._read_tokens
                                cached = rt[pos] if pos < len(rt) else None
                                if cached is not None and cached.token is tokens[pos]:
                                    obs = cached
                                else:
                                    obs = ast_inp.read_token_at(pos)
                        if type(obs) is ReadToken:
                            if rt_eff.consume:
                                next_cur = BranchCursor._fast(
                                    ProductionCursor._fast(inp, pos + 1), None)
                                item = item._with_token(next_cur, obs, ())
                            else:
                                item = item._with_token(item.cursor, obs, item.lookahead_results)
                            continue
                elif eff_t is ReturnValueEffect:
                    rv_eff = cast(ReturnValueEffect, effect)
                    if item.stack is not None:
                        eff_cur = rv_eff.cursor
                        if (eff_cur is not None
                                and eff_cur.current.input is not item.cursor.current.input
                                and not _same_cursor_source(eff_cur.current.input, item.cursor.current.input)):
                            raise ValueError("effect cursor belongs to a different source scope")
                        ret_value = rv_eff.value
                        if (self._has_branched and item.source_paths
                                and item.source_paths[0]
                                and item.source_paths[0][-1].sole_live_choice
                                is not None):
                            item, ret_value = self._close_sole_live_choice(
                                item, ret_value)
                        assert item.stack is not None
                        ret_resume = stack_table.return_value(item.stack, ret_value)
                        item = item._with_return(ret_resume, eff_cur)
                        if (item.source_paths != ((),)
                                and item.last_return is not None
                                and item.last_return.caller is not None
                                and isinstance(item.last_return.value, StatementProductionResult)
                                and item.last_return.value.kind is StatementResultKind.STATEMENT_SEGMENT):
                            item = self._join_return_port_choices((item,))[0]
                        if item.completed:
                            completed.append(item)
                            break
                        continue
                elif eff_t is CallProductionEffect:
                    cp_eff = cast(CallProductionEffect, effect)
                    if item.stack is not None:
                        eff_cur = cp_eff.cursor
                        if (eff_cur is not None
                                and eff_cur.current.input is not item.cursor.current.input
                                and not _same_cursor_source(eff_cur.current.input, item.cursor.current.input)):
                            raise ValueError("effect cursor belongs to a different source scope")
                        updated_caller = stack_table.update(
                            item.stack, cp_eff.caller_continuation, intern=self._has_branched)
                        child = stack_table.push(
                            updated_caller, cp_eff.child, intern=self._has_branched)
                        item = item._with_stack(child, eff_cur)
                        continue
                elif eff_t not in _PRODUCTION_EFFECT_TYPES:
                    raise TypeError("production kernel returned an unregistered effect")
                work_items = self.apply(item, effect).work_items
                if len(work_items) == 1:
                    updated = work_items[0]
                    if updated.completed:
                        completed.append(updated)
                        break
                    if (updated.last_return is not None and updated.last_return.caller is not None
                            and updated.source_paths != ((),)):
                        updated = self._join_return_port_choices((updated,))[0]
                    item = updated
                    continue
                for updated in work_items:
                    if updated.completed:
                        completed.append(updated)
                    else:
                        pending.append(updated)
                if len(pending) > 1:
                    pending = deque(self._join_return_port_choices(tuple(pending)))
                break
        while pending:
            if len(pending) == 1:
                item = pending.popleft()
            else:
                self._has_branched = True
                selected: int | None = None
                for index, candidate in enumerate(pending):
                    resume = candidate.last_return
                    if resume is None or resume.caller is None:
                        selected = index
                        break
                if selected is None:
                    # O(P * depth) exact equivalent of the pairwise
                    # is_strict_ancestor wait check: map every strict ancestor
                    # stack slot of any non-completed peer to either that
                    # peer's caller slot (if all blocking peers share one
                    # caller) or -1 (blocked for every candidate).
                    stack_table = self.stack_table
                    blocked: dict[int, int] = {}
                    for peer in pending:
                        if peer.completed or peer.stack is None:
                            continue
                        peer_caller_slot = (
                            peer.last_return.caller.slot
                            if peer.last_return is not None
                            and peer.last_return.caller is not None
                            else -1
                        )
                        anc = stack_table.record(peer.stack).parent
                        while anc is not None:
                            prev = blocked.get(anc.slot)
                            if prev is None:
                                blocked[anc.slot] = peer_caller_slot
                            elif prev != peer_caller_slot:
                                blocked[anc.slot] = -1
                            anc = stack_table.record(anc).parent
                    for index, candidate in enumerate(pending):
                        resume = candidate.last_return
                        assert resume is not None and resume.caller is not None
                        blocker = blocked.get(resume.caller.slot)
                        if blocker is None or blocker == resume.caller.slot:
                            selected = index
                            break
                if selected is None:
                    raise ValueError("production return frontier has no runnable item")
                item = pending[selected]
                del pending[selected]
            if item.completed:
                completed.append(item)
                continue
            try:
                effect = step(item)
                if type(effect) not in _PRODUCTION_EFFECT_TYPES:
                    raise TypeError("production kernel returned an unregistered effect")
                batch = self.apply(item, effect)
            except ValueError as exc:
                recovered = self._recover_choice_body_arm_error(item, exc)
                if recovered is None:
                    raise
                batch = _fast_batch_one(recovered)
            dirty_callers: set[MachineStackRef] | None = None
            for updated in batch.work_items:
                if updated.completed:
                    completed.append(updated)
                else:
                    pending.append(updated)
                    if (updated.last_return is not None
                            and updated.last_return.caller is not None):
                        if dirty_callers is None:
                            dirty_callers = {updated.last_return.caller}
                        else:
                            dirty_callers.add(updated.last_return.caller)
            if dirty_callers is not None and (
                    len(pending) > 1 or (
                        len(pending) == 1
                        and pending[0].source_paths != ((),)
                        and isinstance(pending[0].last_return, ProductionResume)
                        and isinstance(pending[0].last_return.value, StatementProductionResult)
                        and pending[0].last_return.value.kind is StatementResultKind.STATEMENT_SEGMENT
                    )):
                pending = deque(self._join_return_port_choices(
                    tuple(pending), dirty_callers=dirty_callers))
        return tuple(completed)

    def _recover_choice_body_arm_error(
        self,
        item: MachineWorkItem,
        exc: ValueError,
    ) -> MachineWorkItem | None:
        """Recover a malformed choice arm inside a bounded StatementBodyFrame."""
        stack_id = item.stack
        body_stack_id: MachineStackRef | None = None
        body_frame: StatementBodyFrame | None = None
        while stack_id is not None:
            rec = self.stack_table.record(stack_id)
            if isinstance(rec.frame, StatementBodyFrame) and rec.frame.stop_at_return_depth >= 0:
                body_stack_id = stack_id
                body_frame = rec.frame
                break
            stack_id = rec.parent
        if body_stack_id is None or body_frame is None:
            return None
        origin = _error_origin(item)
        if origin is None:
            return None
        cursor = item.cursor._normalized()
        while cursor.returns is not None and _cursor_return_depth(cursor) > body_frame.stop_at_return_depth:
            cursor = BranchCursor(cursor.returns.cursor, cursor.returns.parent)._normalized()
        resume = self.stack_table.return_value(
            body_stack_id,
            StatementProductionResult(
                StatementResultKind.STATEMENT_SEGMENT,
                SyntaxSequence(()),
                diagnostic=SourceSyntaxDiagnostic(origin, str(exc)),
            ),
        )
        return item._clone(
            cursor=cursor,
            stack=resume.caller,
            last_token=None,
            last_return=resume,
            control_answer=None,
        )

    def apply(
        self,
        item: MachineWorkItem,
        effect: ProductionEffect,
    ) -> MachineEffectBatch:
        if type(item) is not MachineWorkItem:
            raise TypeError("production machine accepts registered work items only")
        if item.completed:
            raise ValueError("cannot apply an effect to a completed work item")
        if type(effect) not in _PRODUCTION_EFFECT_TYPES:
            raise TypeError("production machine requires a registered effect")
        if isinstance(effect, ReadTokenEffect):
            return self._read_token(item, effect.consume)
        if isinstance(effect, ScanLookaheadEffect):
            return self._scan_lookahead(item, effect)
        if isinstance(effect, CallProductionEffect):
            if item.stack is None:
                raise ValueError("a root-complete work item cannot call a production")
            eff_cur = effect.cursor
            if (eff_cur is not None
                    and eff_cur.current.input is not item.cursor.current.input
                    and not _same_cursor_source(eff_cur.current.input, item.cursor.current.input)):
                raise ValueError("effect cursor belongs to a different source scope")
            caller = self.stack_table.record(item.stack)
            if (caller.frame.identity is not effect.caller_continuation.identity
                    and caller.frame.identity != effect.caller_continuation.identity):
                raise ValueError("call effect continuation belongs to a different caller")
            updated_caller = self.stack_table.update(
                item.stack, effect.caller_continuation, intern=self._has_branched)
            child = self.stack_table.push(
                updated_caller, effect.child, intern=self._has_branched)
            return _fast_batch_one(item._with_stack(child, eff_cur))
        if isinstance(effect, ContinueProductionEffect):
            if item.stack is None:
                raise ValueError("a root-complete work item cannot continue a production")
            eff_cur = effect.cursor
            if (eff_cur is not None
                    and eff_cur.current.input is not item.cursor.current.input
                    and not _same_cursor_source(eff_cur.current.input, item.cursor.current.input)):
                raise ValueError("effect cursor belongs to a different source scope")
            current = self.stack_table.record(item.stack).frame
            if ((current.identity is not effect.continuation.identity
                 and current.identity != effect.continuation.identity)
                    or type(current) is not type(effect.continuation)):
                raise ValueError("production continuation belongs to a different activation")
            updated_stack = self.stack_table.update(
                item.stack, effect.continuation, intern=self._has_branched)
            return _fast_batch_one(item._with_stack(updated_stack, eff_cur))
        if isinstance(effect, ReturnValueEffect):
            if item.stack is None:
                raise ValueError("a root-complete work item cannot return again")
            eff_cur = effect.cursor
            if (eff_cur is not None
                    and eff_cur.current.input is not item.cursor.current.input
                    and not _same_cursor_source(eff_cur.current.input, item.cursor.current.input)):
                raise ValueError("effect cursor belongs to a different source scope")
            value = effect.value
            if (item.source_paths and item.source_paths[0]
                    and item.source_paths[0][-1].sole_live_choice is not None):
                item, value = self._close_sole_live_choice(item, value)
            assert item.stack is not None
            resume = self.stack_table.return_value(item.stack, value)
            return _fast_batch_one(item._with_return(resume, eff_cur))
        if isinstance(effect, NeedControlEffect):
            resolution = self.control_resolver.resolve(
                effect.demand, item.active_guard,
                current_token=item.last_token,
                lookahead_results=item.lookahead_results)
            if len(resolution.groups) > 1:
                self._has_branched = True
            return self._batch(tuple(item._clone(
                active_guard=group.guard, control_answer=group,
                source_paths=self._control_source_paths(item, group, resolution),
                last_token=None, last_return=None)
                for group in resolution.groups))
        if isinstance(effect, WriteSyntaxEffect):
            updated = replace_syntax_field(
                effect.owner, effect.port.field_key, effect.value)
            write = SyntaxWriteResult(effect.owner, effect.port, updated)
            return MachineEffectBatch((item._clone(
                syntax_writes=item.syntax_writes + (write,),
                last_token=None, last_return=None, control_answer=None),))
        if isinstance(effect, EmitDiagnosticEffect):
            return MachineEffectBatch((item._clone(
                diagnostics=item.diagnostics + (effect,),
                last_token=None, last_return=None, control_answer=None),))
        if isinstance(effect, RecoverEffect):
            return self._recover(item, effect)
        if isinstance(effect, CompleteEffect):
            if item.stack is None or self.stack_table.record(item.stack).parent is not None:
                raise ValueError("only the root production can complete the machine")
            return MachineEffectBatch((item._clone(
                stack=None, last_token=None, last_return=None,
                control_answer=None, completed=True),))
        raise AssertionError("registered production effect has no machine route")

    def _remaining_paths_guard(
        self,
        remaining_paths: tuple[tuple[SourceArmPathEntry, ...], ...],
    ) -> GuardID:
        non_empty = tuple(
            self.guards.and_(*(e.guard for e in path))
            for path in remaining_paths
            if path
        )
        if not non_empty:
            return self.guards.true()
        return self._factored_guard_union(non_empty)

    def _close_sole_live_choice(
        self, item: MachineWorkItem, value: ProductionPortValue,
    ) -> tuple[MachineWorkItem, ProductionPortValue]:
        """Close a choice whose only live arm just finished its body segment.

        Proven-impossible sibling arms are pruned while reading, so no second
        work item exists to join. The surviving arm must still be published as
        a one-arm syntax choice so the dead arms keep their source provenance.
        """
        assert item.stack is not None
        frame = self.stack_table.record(item.stack).frame
        entry = item.source_paths[0][-1]
        source_choice = entry.sole_live_choice
        if (type(frame) is ExpressionListFrame
                and frame.choice_path_depth >= 0
                and len(item.source_paths[0]) == frame.choice_path_depth + 1
                and type(value) is SyntaxActualArgumentSequence
                and len(value.items) == 1):
            source_choice = entry.sole_live_choice
            arm = (None if source_choice is None else next(
                (alt for alt in source_choice.alternatives
                 if alt.arm_id == entry.arm_id), None))
            if source_choice is None or arm is None:
                return item, value
            remaining = tuple(dict.fromkeys(
                tuple(e for e in path if e.arm_id != entry.arm_id)
                for path in item.source_paths))
            actual = value.items[0]
            closed_actual = SyntaxActualArgumentSequence((
                ActualArgumentProductionResult(
                    SyntaxChoice(
                        source_choice.continuation_key, source_choice.source_guard,
                        (SyntaxArm(arm.arm_id, arm.guard, actual.expression),)),
                    actual.keyword, actual.parenthesized),))
            return (item._clone(
                source_paths=remaining,
                active_guard=self._remaining_paths_guard(remaining)), closed_actual)
        if (((type(frame) is not StatementBodyFrame
                and not (type(frame) is TypeDeclFrame
                         and frame.phase in (TypeDeclPhase.BODY_LOOP, TypeDeclPhase.CONTAINS_LOOP))
                and not (type(frame) is InterfaceFrame
                         and frame.phase is InterfacePhase.BODY_LOOP)))
                or frame.choice_path_depth < 0
                or len(item.source_paths[0]) != frame.choice_path_depth + 1
                or source_choice is None
                or type(value) is not StatementProductionResult
                or value.kind not in (
                    StatementResultKind.ONE_STATEMENT,
                    StatementResultKind.NO_STATEMENT,
                    StatementResultKind.STATEMENT_SEGMENT)):
            return item, value
        arm = next((alt for alt in source_choice.alternatives
                    if alt.arm_id == entry.arm_id), None)
        if arm is None:
            return item, value
        remaining = tuple(dict.fromkeys(
            tuple(e for e in path if e.arm_id != entry.arm_id)
            for path in item.source_paths))
        guard = self._remaining_paths_guard(remaining)
        if value.kind is StatementResultKind.NO_STATEMENT:
            closed: ProductionPortValue = value
        else:
            closed = StatementProductionResult(
                value.kind,
                SyntaxChoice(
                    source_choice.continuation_key, source_choice.source_guard,
                    (SyntaxArm(arm.arm_id, arm.guard, value.value,
                               diagnostic=value.diagnostic),)))
        return item._clone(source_paths=remaining, active_guard=guard), closed

    def _control_source_paths(
        self, item: MachineWorkItem, group: ControlAnswerGroup,
        resolution: ControlDemandResult,
    ) -> tuple[tuple[SourceArmPathEntry, ...], ...]:
        """Recover only source choices that actually split a control demand."""
        if (len(resolution.groups) == 1
                and self.guards.equivalent(group.guard, item.active_guard) is Proof.YES):
            return item.source_paths
        if not group.provenance:
            return item.source_paths
        result: list[tuple[SourceArmPathEntry, ...]] = []
        for path in item.source_paths:
            for provenance in group.provenance:
                entries = list(path)
                present = {entry.arm_id for entry in entries}
                for step in provenance.steps:
                    if step.arm_id not in present:
                        entries.append(SourceArmPathEntry(step.arm_id, step.guard))
                        present.add(step.arm_id)
                domain = self.guards.and_(group.guard, *(entry.guard for entry in entries))
                if self.guards.satisfiable(domain) is not Proof.NO:
                    candidate = tuple(entries)
                    if candidate not in result:
                        result.append(candidate)
        if not result:
            raise ValueError("control answer has no compatible source provenance")
        return tuple(result)

    def _implicit_else_arm(
        self,
        source_choice: SourceChoice,
    ) -> tuple[ArmID, GuardID] | None:
        if not source_choice.alternatives:
            return None
        first_arm = source_choice.alternatives[0].arm_id
        if not isinstance(first_arm, ArmID):
            return None
        implicit_guard = self.guards.not_(source_choice.source_guard)
        if self.guards.satisfiable(implicit_guard) is Proof.NO:
            return None
        return ArmID.implicit_else(first_arm.conditional_origin), implicit_guard

    def _live_fallthrough(
        self,
        choice: CanonicalTokenChoice,
        guard: GuardID,
        paths: tuple[tuple[SourceArmPathEntry, ...], ...],
    ) -> tuple[ArmID, GuardID, GuardID, tuple[tuple[SourceArmPathEntry, ...], ...]] | None:
        implicit = self._implicit_else_arm(choice.source_choice)
        if implicit is None:
            return None
        implicit_arm_id, implicit_guard = implicit
        domain = self.guards.and_(guard, implicit_guard)
        if self.guards.satisfiable(domain) is Proof.NO:
            return None
        compatible = tuple(
            path for path in paths
            if not path or self.guards.satisfiable(self.guards.and_(
                domain, *(entry.guard for entry in path))) is not Proof.NO)
        if compatible:
            return implicit_arm_id, implicit_guard, domain, compatible
        return None

    def _live_alternatives(
        self,
        choice: CanonicalTokenChoice,
        guard: GuardID,
        paths: tuple[tuple[SourceArmPathEntry, ...], ...],
    ) -> Iterator[tuple[CanonicalTokenAlternative, GuardID,
                        tuple[tuple[SourceArmPathEntry, ...], ...]]]:
        """A joined guard is a union. Each arm must also admit its own incoming paths."""
        for alternative in choice.alternatives:
            domain = self.guards.and_(guard, choice.source_choice.source_guard, alternative.guard)
            if self.guards.satisfiable(domain) is Proof.NO:
                continue
            compatible = tuple(
                path for path in paths
                if not path or self.guards.satisfiable(self.guards.and_(
                    domain, *(entry.guard for entry in path))) is not Proof.NO)
            if compatible:
                yield alternative, domain, compatible

    def _scan_lookahead(
        self,
        item: MachineWorkItem,
        effect: ScanLookaheadEffect,
    ) -> MachineEffectBatch:
        if effect.lookahead is LookaheadID.NEXT_TOKEN_KIND:
            scanned = self._scan_fixed(item, 2)
            return self._record_lookahead(item, scanned, effect.lookahead)
        if effect.lookahead is LookaheadID.NAME_FOLLOWED_BY_EQUALS:
            scanned = self._scan_fixed(item, 2)
            return self._record_lookahead(item, scanned, effect.lookahead)
        if effect.lookahead is LookaheadID.TYPE_SPEC_PAREN:
            scanned = self._scan_fixed(item, 2)
            return self._record_lookahead(item, scanned, effect.lookahead)
        if effect.lookahead is LookaheadID.IMPLIED_DO_CONTROL:
            scanned = self._scan_fixed(item, 2)
            return self._record_lookahead(item, scanned, effect.lookahead)
        if effect.lookahead is LookaheadID.ARRAY_CONSTRUCTOR_TYPE_SPEC:
            return self._scan_array_type_spec(item)
        raise TypeError("unregistered lookahead scanner")

    def _scan_fixed(
        self,
        item: MachineWorkItem,
        count: int,
    ) -> tuple[tuple[GuardID, tuple[tuple[SourceArmPathEntry, ...], ...],
                     tuple[ReadToken | None, ...]], ...]:
        pending: list[tuple[
            BranchCursor, GuardID, tuple[tuple[SourceArmPathEntry, ...], ...],
            tuple[ReadToken | None, ...],
        ]] = [(item.cursor, item.active_guard, item.source_paths, ())]
        finished = []
        while pending:
            cursor, guard, paths, tokens = pending.pop()
            if len(tokens) >= count:
                finished.append((guard, paths, tokens))
                continue
            observation = cursor.peek()
            if observation is None:
                finished.append((guard, paths, tokens + (None,)))
                continue
            if isinstance(observation, CanonicalTokenChoice):
                live = tuple(self._live_alternatives(observation, guard, paths))
                fallthrough = self._live_fallthrough(observation, guard, paths)
                if not live and fallthrough is not None:
                    pending.append((cursor.skip_choice(), guard, paths, tokens))
                    continue
                if fallthrough is not None:
                    ft_arm_id, ft_guard, ft_domain, ft_compatible = fallthrough
                    ft_entry = SourceArmPathEntry(
                        ft_arm_id, ft_guard, source_choice=observation.source_choice)
                    pending.append((
                        cursor.skip_choice(), ft_domain,
                        tuple(path + (ft_entry,) for path in ft_compatible), tokens))
                for alternative, domain, compatible in reversed(live):
                    entry = SourceArmPathEntry(
                        alternative.arm_id, alternative.guard,
                        source_choice=observation.source_choice)
                    pending.append((
                        cursor.select(alternative), domain,
                        tuple(path + (entry,) for path in compatible), tokens))
                continue
            if type(observation) is not ReadToken:
                raise TypeError("lookahead cursor returned an unregistered token")
            token, advanced = cursor.advance()
            if type(token) is not ReadToken:
                raise TypeError("lookahead cursor failed to advance a token")
            pending.append((advanced, guard, paths, tokens + (token,)))
        return tuple(finished)

    def _scan_array_type_spec(self, item: MachineWorkItem) -> MachineEffectBatch:
        # Each source arm is scanned only to its actual DAG return edge.
        # Matching scanner depths reconverge there before scanning the suffix;
        # a completed answer or a different depth remains explicitly guarded.
        sinks: list[list[_ArrayScanOutcome]] = [[]]
        actions: list[_ArrayScanStep | _ArrayScanJoin] = [
            _ArrayScanStep(item.cursor, item.active_guard, item.source_paths,
                           0, None, 0)]
        while actions:
            action = actions.pop()
            if isinstance(action, _ArrayScanJoin):
                reached: dict[int, list[_ArrayScanOutcome]] = {}
                for outcome in sinks[action.child_sink]:
                    if outcome.answer is None:
                        reached.setdefault(outcome.depth, []).append(outcome)
                    else:
                        sinks[action.parent_sink].append(outcome)
                for depth, outcomes in reached.items():
                    guard = self.guards.or_(*(outcome.guard for outcome in outcomes))
                    if self.guards.equivalent(guard, action.guard) is Proof.YES:
                        guard, paths = action.guard, action.paths
                    else:
                        paths = tuple(dict.fromkeys(
                            path for outcome in outcomes for path in outcome.paths))
                    actions.append(_ArrayScanStep(
                        action.suffix, guard, paths, depth,
                        action.stop_key, action.parent_sink))
                continue

            cursor, guard, paths, depth = (
                action.cursor, action.guard, action.paths, action.depth)
            while True:
                normalized = _normalize_choice_return_cursor(cursor)
                if (action.stop_key is not None
                        and _branch_cursor_key(normalized) == action.stop_key):
                    sinks[action.sink].append(_ArrayScanOutcome(
                        normalized, guard, paths, depth, None))
                    break
                token = cursor.peek()
                if token is None:
                    sinks[action.sink].append(_ArrayScanOutcome(
                        cursor, guard, paths, depth, False))
                    break
                if isinstance(token, CanonicalTokenChoice):
                    live = tuple(self._live_alternatives(token, guard, paths))
                    fallthrough = self._live_fallthrough(token, guard, paths)
                    if not live and fallthrough is not None:
                        cursor = cursor.skip_choice()
                        continue
                    branches: list[_ArrayScanStep] = []
                    child_sink = len(sinks)
                    sinks.append([])
                    suffix: BranchCursor | None = None
                    for alternative, domain, compatible in live:
                        selected = cursor.select(alternative)
                        if selected.returns is None:
                            raise ValueError("array lookahead choice has no continuation edge")
                        branch_suffix = _normalize_choice_return_cursor(BranchCursor(
                            selected.returns.cursor, selected.returns.parent))
                        if suffix is None:
                            suffix = branch_suffix
                        elif _branch_cursor_key(suffix) != _branch_cursor_key(branch_suffix):
                            raise ValueError("array lookahead alternatives have different continuations")
                        entry = SourceArmPathEntry(
                            alternative.arm_id, alternative.guard,
                            source_choice=token.source_choice)
                        branches.append(_ArrayScanStep(
                            selected, domain, tuple(path + (entry,) for path in compatible),
                            depth, _branch_cursor_key(branch_suffix), child_sink))
                    if fallthrough is not None:
                        ft_arm_id, ft_guard, ft_domain, ft_compatible = fallthrough
                        skip_suffix = _normalize_choice_return_cursor(cursor.skip_choice())
                        if suffix is None:
                            suffix = skip_suffix
                        elif _branch_cursor_key(suffix) != _branch_cursor_key(skip_suffix):
                            raise ValueError("array lookahead alternatives have different continuations")
                        ft_entry = SourceArmPathEntry(
                            ft_arm_id, ft_guard, source_choice=token.source_choice)
                        ft_paths = tuple(path + (ft_entry,) for path in ft_compatible)
                        sinks[child_sink].append(_ArrayScanOutcome(
                            skip_suffix, ft_domain, ft_paths, depth, None))
                    if suffix is None:
                        raise ValueError("array lookahead choice has no reachable arm")
                    actions.append(_ArrayScanJoin(
                        suffix, guard, paths, action.stop_key, child_sink, action.sink))
                    actions.extend(reversed(branches))
                    break
                if type(token) is not ReadToken:
                    raise TypeError("array type-spec scanner saw an unregistered token")
                if token.kind in (TokenKind.EOF, TokenKind.EOL):
                    sinks[action.sink].append(_ArrayScanOutcome(
                        cursor, guard, paths, depth, False))
                    break
                if token.kind is TokenKind.DELIMITER:
                    if token.value in ("(", "["):
                        depth += 1
                    elif token.value in (")", "]"):
                        if depth == 0:
                            sinks[action.sink].append(_ArrayScanOutcome(
                                cursor, guard, paths, depth, False))
                            break
                        depth -= 1
                    elif depth == 0:
                        if token.value != ":":
                            sinks[action.sink].append(_ArrayScanOutcome(
                                cursor, guard, paths, depth, False))
                        else:
                            probe = item._clone(
                                cursor=cursor, active_guard=guard, source_paths=paths)
                            for pair_guard, pair_paths, pair_tokens in self._scan_fixed(probe, 2):
                                second = pair_tokens[1] if len(pair_tokens) > 1 else None
                                found = (second is not None
                                         and second.kind is TokenKind.DELIMITER
                                         and second.value == ":")
                                sinks[action.sink].append(_ArrayScanOutcome(
                                    cursor, pair_guard, pair_paths, depth, found))
                        break
                _read, cursor = cursor.advance()

        finished = tuple((outcome.guard, outcome.paths, outcome.answer)
                         for outcome in sinks[0] if outcome.answer is not None)
        return self._record_boolean_lookahead(
            item, LookaheadID.ARRAY_CONSTRUCTOR_TYPE_SPEC, finished)

    def _record_boolean_lookahead(
        self,
        item: MachineWorkItem,
        lookahead: LookaheadID,
        scanned: tuple[tuple[
            GuardID, tuple[tuple[SourceArmPathEntry, ...], ...], bool,
        ], ...],
    ) -> MachineEffectBatch:
        if scanned and all(value is scanned[0][2] for _guard, _paths, value in scanned):
            coverage = self.guards.or_(*(guard for guard, _paths, _value in scanned))
            if self.guards.equivalent(coverage, item.active_guard) is Proof.YES:
                previous = tuple(result for result in item.lookahead_results
                                 if result.lookahead is not lookahead)
                return MachineEffectBatch((item._clone(
                    last_token=None, last_return=None, control_answer=None,
                    lookahead_results=previous + (LookaheadObservation(
                        lookahead, scanned[0][2]),),
                ),))
        produced = []
        for guard, paths, value in scanned:
            observation = LookaheadObservation(lookahead, value)
            previous = tuple(result for result in item.lookahead_results
                             if result.lookahead is not lookahead)
            produced.append(item._clone(
                active_guard=guard, source_paths=paths,
                last_token=None, last_return=None, control_answer=None,
                lookahead_results=previous + (observation,),
            ))
        return self._batch(tuple(produced))

    def _record_lookahead(
        self,
        item: MachineWorkItem,
        scanned: tuple[tuple[GuardID, tuple[tuple[SourceArmPathEntry, ...], ...],
                             tuple[ReadToken | None, ...]], ...],
        lookahead: LookaheadID,
    ) -> MachineEffectBatch:
        produced = []
        for guard, paths, tokens in scanned:
            value: bool | TokenKind | None
            if lookahead is LookaheadID.NEXT_TOKEN_KIND:
                value = None if len(tokens) < 2 or tokens[1] is None else tokens[1].kind
            elif lookahead in (
                    LookaheadID.NAME_FOLLOWED_BY_EQUALS,
                    LookaheadID.IMPLIED_DO_CONTROL):
                value = _name_followed_by_equals(tokens)
            elif lookahead is LookaheadID.TYPE_SPEC_PAREN:
                value = _next_token_is_paren(tokens)
            else:
                raise ValueError("fixed lookahead recorder received an unsupported scanner")
            observation = LookaheadObservation(lookahead, value)
            previous = tuple(result for result in item.lookahead_results
                             if result.lookahead is not lookahead)
            produced.append(item._clone(
                active_guard=guard,
                source_paths=paths,
                last_token=None,
                last_return=None,
                control_answer=None,
                lookahead_results=previous + (observation,),
            ))
        return self._batch(tuple(produced))

    def _read_token(
        self,
        item: MachineWorkItem,
        consume: bool,
    ) -> MachineEffectBatch:
        pending = [item]
        finished: list[MachineWorkItem] = []
        # A bounded statement-body segment owns exactly one source choice. An
        # arm that ends at that choice's merge point must be returned to the
        # segment, never merged with an adjacent sibling choice that follows it.
        stop_depth = -1
        top_frame = None
        if not consume and item.stack is not None:
            top_frame = self.stack_table.record(item.stack).frame
            if (type(top_frame) is StatementBodyFrame
                    and top_frame.phase is StatementBodyPhase.NEXT_STMT
                    and top_frame.stop_at_return_depth >= 0):
                stop_depth = top_frame.stop_at_return_depth
            elif (type(top_frame) is TypeDeclFrame
                    and top_frame.phase in (TypeDeclPhase.BODY_LOOP, TypeDeclPhase.CONTAINS_LOOP)
                    and top_frame.stop_at_return_depth >= 0):
                stop_depth = top_frame.stop_at_return_depth
            elif (type(top_frame) is InterfaceFrame
                    and top_frame.phase is InterfacePhase.BODY_LOOP
                    and top_frame.stop_at_return_depth >= 0):
                stop_depth = top_frame.stop_at_return_depth
            elif (type(top_frame) is ExpressionListFrame
                    and top_frame.phase in (ExpressionListPhase.ENTER,
                                            ExpressionListPhase.SEPARATOR)
                    and top_frame.stop_at_return_depth >= 0):
                stop_depth = top_frame.stop_at_return_depth
        while pending:
            current = pending.pop()
            observation = current.cursor.peek()
            if observation is None:
                finished.append(current._with_token(
                    current.cursor, None, current.lookahead_results))
                continue
            if isinstance(observation, CanonicalTokenChoice):
                self._has_branched = True
                live = tuple(self._live_alternatives(
                    observation, current.active_guard, current.source_paths))
                fallthrough = self._live_fallthrough(
                    observation, current.active_guard, current.source_paths)
                is_choice_boundary_frame = (
                    type(top_frame) is StatementBodyFrame
                    or (type(top_frame) is TypeDeclFrame
                        and top_frame.phase in (TypeDeclPhase.BODY_LOOP, TypeDeclPhase.CONTAINS_LOOP))
                    or (type(top_frame) is InterfaceFrame
                        and top_frame.phase is InterfacePhase.BODY_LOOP)
                )

                def _enqueue_branch(selected: MachineWorkItem, branch: BranchCursor) -> None:
                    if ((stop_depth >= 0 and _cursor_return_depth(branch) <= stop_depth)
                            or (is_choice_boundary_frame
                                and isinstance(branch.peek(), CanonicalTokenChoice))):
                        finished.append(selected._with_token(
                            branch, None, current.lookahead_results))
                    else:
                        pending.append(selected)

                if not live and fallthrough is not None:
                    branch = current.cursor.skip_choice()
                    selected = current._clone(
                        cursor=branch,
                        last_token=None, last_return=None, control_answer=None)
                    _enqueue_branch(selected, branch)
                    continue
                total_live = len(live) + (1 if fallthrough is not None else 0)
                total_arms = (len(observation.alternatives)
                              + (1 if self._implicit_else_arm(observation.source_choice) is not None else 0))
                sole_live = (observation.source_choice
                             if total_live == 1 and total_arms > 1 else None)
                if fallthrough is not None:
                    ft_arm_id, ft_guard, ft_domain, ft_compatible = fallthrough
                    branch = current.cursor.skip_choice()
                    ft_entry = SourceArmPathEntry(
                        ft_arm_id, ft_guard, sole_live,
                        source_choice=observation.source_choice)
                    ft_matching = tuple(
                        path for path in ft_compatible
                        if any(existing.arm_id == ft_entry.arm_id for existing in path))
                    ft_paths = (
                        ft_matching if ft_matching else tuple(
                            path + (ft_entry,) for path in ft_compatible))
                    selected = current._clone(
                        cursor=branch, active_guard=ft_domain,
                        source_paths=ft_paths,
                        last_token=None, last_return=None, control_answer=None)
                    _enqueue_branch(selected, branch)
                for alternative, domain, compatible in reversed(live):
                    branch = current.cursor.select(alternative)
                    entry = SourceArmPathEntry(
                        alternative.arm_id, alternative.guard, sole_live,
                        source_choice=observation.source_choice)
                    matching_paths = tuple(
                        path for path in compatible
                        if any(existing.arm_id == entry.arm_id for existing in path))
                    selected_paths = (
                        matching_paths if matching_paths else tuple(
                            path + (entry,) for path in compatible))
                    selected = current._clone(
                        cursor=branch, active_guard=domain,
                        source_paths=selected_paths,
                        last_token=None, last_return=None, control_answer=None)
                    _enqueue_branch(selected, branch)
                continue
            if consume:
                token, cursor = current.cursor.advance()
            else:
                token, cursor = observation, current.cursor
            if type(token) is not ReadToken:
                raise TypeError("branch cursor returned an unregistered token result")
            finished.append(current._with_token(
                cursor, token, () if consume else current.lookahead_results))
        if len(finished) == 1:
            return _fast_batch_one(finished[0])
        return self._batch(tuple(finished))

    def _recover(
        self,
        item: MachineWorkItem,
        effect: RecoverEffect,
    ) -> MachineEffectBatch:
        pending = [item]
        finished: list[MachineWorkItem] = []
        while pending:
            current = pending.pop()
            observation = current.cursor.peek()
            if observation is None:
                finished.append(current._clone(last_token=None,
                                               last_return=None, control_answer=None))
                continue
            if isinstance(observation, CanonicalTokenChoice):
                self._has_branched = True
                live = tuple(self._live_alternatives(
                    observation, current.active_guard, current.source_paths))
                fallthrough = self._live_fallthrough(
                    observation, current.active_guard, current.source_paths)
                if not live and fallthrough is not None:
                    pending.append(current._clone(
                        cursor=current.cursor.skip_choice(),
                        last_token=None, last_return=None, control_answer=None))
                    continue
                if fallthrough is not None:
                    ft_arm_id, ft_guard, ft_domain, ft_compatible = fallthrough
                    ft_entry = SourceArmPathEntry(
                        ft_arm_id, ft_guard, source_choice=observation.source_choice)
                    pending.append(current._clone(
                        cursor=current.cursor.skip_choice(),
                        active_guard=ft_domain,
                        source_paths=tuple(path + (ft_entry,)
                                           for path in ft_compatible),
                        last_token=None, last_return=None, control_answer=None))
                for alternative, domain, compatible in reversed(live):
                    entry = SourceArmPathEntry(
                        alternative.arm_id, alternative.guard,
                        source_choice=observation.source_choice)
                    pending.append(current._clone(
                        cursor=current.cursor.select(alternative),
                        active_guard=domain,
                        source_paths=tuple(path + (entry,)
                                           for path in compatible),
                        last_token=None, last_return=None, control_answer=None))
                continue
            if not isinstance(observation, ReadToken):
                raise TypeError("branch cursor returned an unregistered recovery token")
            if observation.kind in effect.synchronization_kinds:
                finished.append(current._clone(last_token=observation,
                                               last_return=None, control_answer=None))
                continue
            _token, cursor = current.cursor.advance()
            pending.append(current._clone(cursor=cursor, last_token=None,
                                          last_return=None, control_answer=None))
        return self._batch(tuple(finished))

    def _batch(self, items: tuple[MachineWorkItem, ...]) -> MachineEffectBatch:
        if len(items) == 1:
            return MachineEffectBatch(items)
        self._has_branched = True
        items = self._join_return_port_choices(items)
        joined: dict[tuple[object, ...], MachineWorkItem] = {}
        order: list[tuple[object, ...]] = []
        for item in items:
            key = self._continuation_key(item)
            previous = joined.get(key)
            if previous is None:
                joined[key] = item
                order.append(key)
                continue
            control = previous.control_answer
            if control is not None:
                if item.control_answer is None or item.control_answer.answer != control.answer:
                    raise ValueError("machine join key omitted a different control answer")
                control = ControlAnswerGroup(
                    control.answer,
                    self.guards.or_(control.guard, item.control_answer.guard),
                    control.provenance + item.control_answer.provenance,
                )
            joined[key] = previous._clone(
                active_guard=self.guards.or_(previous.active_guard, item.active_guard),
                source_paths=previous.source_paths + item.source_paths,
                control_answer=control,
            )
        return MachineEffectBatch(tuple(joined[key] for key in order))

    def _factored_guard_union(self, guards: tuple[GuardID, ...]) -> GuardID:
        """Factor shared conjunctions without configuration enumeration."""
        relevant = tuple(guard for guard in guards if guard != self.guards.false())
        if not relevant:
            return self.guards.false()
        if self.guards.true() in relevant:
            return self.guards.true()
        terms: list[set[GuardID]] = []
        for guard in relevant:
            if guard.tag == "and":
                terms.append(set(guard.children))
            else:
                terms.append({guard})
        common = set.intersection(*terms)
        if not common:
            return self.guards.or_(*relevant)
        alternatives = tuple(self.guards.and_(*sorted(term - common, key=lambda g: g.digest))
                             for term in terms)
        return self.guards.and_(
            *sorted(common, key=lambda g: g.digest), self.guards.or_(*alternatives))

    def _dag_choices_for_arm(
        self,
        dag: SourceTokenDAG,
        arm_id: SourceAlternativeID,
    ) -> tuple[SourceChoice, ...]:
        """Lazily index every SourceChoice in *dag* by the arm IDs it introduces."""
        if self._indexed_dag is not dag:
            by_arm: dict[SourceAlternativeID, list[SourceChoice]] = {}
            for choice in _source_choices(dag.items):
                for alt in choice.alternatives:
                    by_arm.setdefault(alt.arm_id, []).append(choice)
                if choice.alternatives:
                    first_arm = choice.alternatives[0].arm_id
                    if isinstance(first_arm, ArmID):
                        by_arm.setdefault(
                            ArmID.implicit_else(first_arm.conditional_origin), []
                        ).append(choice)
            self._dag_arm_choices = {
                key: tuple(choices) for key, choices in by_arm.items()
            }
            self._indexed_dag = dag
        return self._dag_arm_choices.get(arm_id, ())

    def _join_candidate_choices(
        self,
        group: tuple[MachineWorkItem, ...],
        group_normalized: tuple[BranchCursor, ...],
        owner: CanonicalSourceInput,
    ) -> Iterator[SourceChoice]:
        """Yield only the SourceChoices referenced by this join group's closed edges or tail paths."""
        seen: set[int] = set()
        for item, norm_cursor in zip(group, group_normalized, strict=True):
            edge = item.cursor.returns
            while edge is not None and edge is not norm_cursor.returns:
                parent = edge.cursor
                if isinstance(parent.input, CanonicalSourceInput) and parent.position:
                    entry = parent.input.items[parent.position - 1]
                    if isinstance(entry, CanonicalTokenChoice):
                        if id(entry.source_choice) not in seen:
                            seen.add(id(entry.source_choice))
                            yield entry.source_choice
                edge = edge.parent

        unresolved_arm_ids: list[SourceAlternativeID] = []
        seen_unresolved: set[SourceAlternativeID] = set()
        for item in group:
            for path in item.source_paths:
                if not path:
                    continue
                tail = path[-1]
                if tail.source_choice is not None:
                    if id(tail.source_choice) not in seen:
                        seen.add(id(tail.source_choice))
                        yield tail.source_choice
                elif tail.arm_id not in seen_unresolved:
                    seen_unresolved.add(tail.arm_id)
                    unresolved_arm_ids.append(tail.arm_id)

        for arm_id in unresolved_arm_ids:
            for candidate in self._dag_choices_for_arm(owner.owner, arm_id):
                if id(candidate) not in seen:
                    seen.add(id(candidate))
                    yield candidate

    @staticmethod
    def _value_has_tokens_from_choice(
        value: ProductionPortValue,
        source_choice: SourceChoice,
    ) -> bool:
        """True if *value* retains any SourceToken belonging to *source_choice*."""
        choice_token_ids: set[int] = set()
        choice_stack: list[object] = [
            item
            for alt in source_choice.alternatives
            for item in alt.items
        ]
        while choice_stack:
            cur = choice_stack.pop()
            if type(cur) is SourceToken:
                choice_token_ids.add(id(cur))
            elif isinstance(cur, SourceChoice):
                for alt in cur.alternatives:
                    choice_stack.extend(alt.items)
        if not choice_token_ids:
            return False
        val_stack: list[object] = [value]
        while val_stack:
            cur = val_stack.pop()
            cur_t = type(cur)
            if cur_t is SourceToken:
                if id(cur) in choice_token_ids:
                    return True
            elif cur_t is StatementProductionResult:
                val_stack.append(cast(StatementProductionResult, cur).value)
            elif cur_t is SelectorProductionResult:
                sel = cast(SelectorProductionResult, cur)
                val_stack.append(sel.syntax)
                val_stack.append(sel.expression)
            elif cur_t is SyntaxNode:
                node = cast(SyntaxNode, cur)
                for tok in node.source_tokens:
                    if id(tok) in choice_token_ids:
                        return True
                for fld in node.fields:
                    val_stack.append(fld.value)
            elif cur_t is SyntaxSequence:
                val_stack.extend(cast(SyntaxSequence, cur).items)
            elif cur_t is SyntaxChoice:
                for syn_alt in cast(SyntaxChoice, cur).alternatives:
                    val_stack.append(syn_alt.value)
            elif cur_t is SyntaxTokenValue:
                for sl in cast(SyntaxTokenValue, cur).source_slices:
                    if id(sl.token) in choice_token_ids:
                        return True
            elif cur_t is SyntaxActualArgumentSequence:
                val_stack.extend(cast(SyntaxActualArgumentSequence, cur).items)
            elif cur_t is ActualArgumentProductionResult:
                val_stack.append(cast(ActualArgumentProductionResult, cur).expression)
        return False

    def _join_return_port_choices(
        self,
        items: tuple[MachineWorkItem, ...],
        *,
        dirty_callers: set[MachineStackRef] | None = None,
    ) -> tuple[MachineWorkItem, ...]:
        """Join complete source-choice values at a common typed return port."""
        current = list(items)
        while True:
            groups: dict[tuple[object, ...], list[int]] = {}
            cursors: dict[tuple[object, ...], BranchCursor] = {}
            norm_cursors: dict[int, BranchCursor] = {}
            for index, item in enumerate(current):
                resume = item.last_return
                if resume is None or resume.caller is None:
                    continue
                if dirty_callers is not None and resume.caller not in dirty_callers:
                    continue
                val_t = type(resume.value)
                if (val_t not in _SYNTAX_VALUE_TYPES
                        and val_t is not StatementProductionResult
                        and val_t is not SelectorProductionResult):
                    continue
                cursor = _normalize_choice_return_cursor(item.cursor)
                norm_cursors[index] = cursor
                key: tuple[object, ...] = (
                    resume.caller,
                    resume.return_port,
                    (resume.value.kind if isinstance(resume.value, StatementProductionResult) else None),
                    (resume.value.selector if isinstance(resume.value, SelectorProductionResult) else None),
                    item.stack,
                    _branch_cursor_key(cursor),
                    item.lookahead_results,
                    item.syntax_writes,
                    item.diagnostics,
                    item.completed,
                )
                groups.setdefault(key, []).append(index)
                cursors[key] = cursor

            replacement: dict[int, MachineWorkItem] = {}
            removed: set[int] = set()
            for key, indices in groups.items():
                if not indices:
                    continue
                group = tuple(current[index] for index in indices)
                owner = group[0].cursor.current.input
                if not isinstance(owner, CanonicalSourceInput):
                    continue
                has_sole_live_tail = (
                    len(indices) == 1
                    and any(
                        path and path[-1].sole_live_choice is not None
                        for path in group[0].source_paths
                    )
                )
                if len(indices) < 2 and not has_sole_live_tail:
                    lr = group[0].last_return
                    if lr is None or not (
                            isinstance(lr.value, StatementProductionResult)
                            and lr.value.kind is StatementResultKind.STATEMENT_SEGMENT):
                        continue
                cur_inp = cursors[key].current.input
                in_flight_arm_ids = (
                    {entry.arm_id for entry in cur_inp.inherited_arm_path}
                    if isinstance(cur_inp, CanonicalSourceInput)
                    else set()
                )
                group_normalized = tuple(norm_cursors[index] for index in indices)
                for source_choice in self._join_candidate_choices(
                        group, group_normalized, owner):
                    if len(indices) == 1 and len(source_choice.alternatives) != 1:
                        if not (
                            has_sole_live_tail
                            and any(
                                path and path[-1].sole_live_choice is source_choice
                                for path in group[0].source_paths
                            )
                        ):
                            continue
                    explicit_arms: tuple[tuple[SourceAlternativeID, GuardID, GuardID], ...] = tuple(
                        (arm.arm_id, arm.guard, self.guards.and_(source_choice.source_guard, arm.guard))
                        for arm in source_choice.alternatives)
                    implicit_else = self._implicit_else_arm(source_choice)
                    all_arms: tuple[tuple[SourceAlternativeID, GuardID, GuardID], ...] = (
                        (*explicit_arms, (implicit_else[0], implicit_else[1], implicit_else[1]))
                        if implicit_else is not None
                        else explicit_arms
                    )
                    arm_ids = {arm_id for arm_id, _, _ in all_arms}
                    if arm_ids & in_flight_arm_ids:
                        continue
                    sub_groups: dict[tuple[tuple[SourceArmPathEntry, ...], ...], list[int]] = {}
                    for index in indices:
                        cand_item = current[index]
                        matching = {
                            path[-1].arm_id
                            for path in cand_item.source_paths
                            if path and path[-1].arm_id in arm_ids
                        }
                        if len(matching) != 1:
                            continue
                        outer_paths = tuple(dict.fromkeys(
                            tuple(entry for entry in path if entry.arm_id not in arm_ids)
                            for path in cand_item.source_paths))
                        sub_groups.setdefault(outer_paths, []).append(index)
                    joined_any = False
                    for outer_paths, sub_indices in sub_groups.items():
                        is_sole_live_redundant = False
                        if len(sub_indices) == 1:
                            sole_item = current[sub_indices[0]]
                            is_sole_live_redundant = (
                                any(outer_paths)
                                and len(source_choice.alternatives) > 1
                                and any(
                                    path and path[-1].sole_live_choice is source_choice
                                    for path in sole_item.source_paths
                                )
                            )
                            if not is_sole_live_redundant:
                                if len(source_choice.alternatives) != 1:
                                    continue
                                lr = sole_item.last_return
                                if lr is None or not (
                                        isinstance(lr.value, StatementProductionResult)
                                        and lr.value.kind is StatementResultKind.STATEMENT_SEGMENT):
                                    continue
                        sub_group = tuple(current[index] for index in sub_indices)
                        by_arm: dict[SourceAlternativeID, MachineWorkItem] = {}
                        compatible = True
                        for item in sub_group:
                            matching = {
                                path[-1].arm_id
                                for path in item.source_paths
                                if path and path[-1].arm_id in arm_ids
                            }
                            if len(matching) != 1:
                                compatible = False
                                break
                            arm_id = next(iter(matching))
                            if arm_id in by_arm:
                                compatible = False
                                break
                            by_arm[arm_id] = item
                        if not compatible or not by_arm or not by_arm.keys() <= arm_ids:
                            continue
                        # The arm identity of a re-used continuation is not unique:
                        # reject a candidate whose guards contradict the context
                        # the arm items were actually parsed under.
                        if any(
                                not self.guards.may_be_satisfiable(self.guards.and_(
                                    by_arm[arm_id].active_guard, eff_guard))
                                for arm_id, _arm_guard, eff_guard in all_arms
                                if arm_id in by_arm):
                            continue
                        # Arms absent from the parse were pruned as unsatisfiable.
                        outer_guard = (self._remaining_paths_guard(outer_paths)
                                       if any(outer_paths) else self.guards.true())
                        if any(
                                self.guards.may_be_satisfiable(self.guards.and_(
                                    outer_guard, eff_guard))
                                for arm_id, _arm_guard, eff_guard in all_arms
                                if arm_id not in by_arm):
                            continue
                        if is_sole_live_redundant:
                            first = sub_group[0]
                            assert first.last_return is not None
                            if self._value_has_tokens_from_choice(first.last_return.value, source_choice):
                                continue
                            remaining_paths = tuple(dict.fromkeys(
                                tuple(entry for entry in path if entry.arm_id not in arm_ids)
                                for item in sub_group for path in item.source_paths))
                            joined_item = first._clone(
                                cursor=cursors[key],
                                active_guard=(
                                    self.guards.true()
                                    if not any(path for path in remaining_paths)
                                    else self._remaining_paths_guard(remaining_paths)
                                ),
                                source_paths=remaining_paths,
                                last_token=None,
                                last_return=ProductionResume(
                                    first.last_return.caller,
                                    first.last_return.return_port,
                                    first.last_return.value,
                                ),
                            )
                            replacement[sub_indices[0]] = joined_item
                            removed.update(sub_indices[1:])
                            joined_any = True
                            continue
                        present_arms = tuple(
                            (arm_id, arm_guard)
                            for arm_id, arm_guard, _eff_guard in all_arms
                            if arm_id in by_arm)
                        values: dict[SourceAlternativeID, SyntaxBuildValue] = {}
                        diagnostics: dict[SourceAlternativeID, SourceDiagnostic] = {}
                        stmt_kind: StatementResultKind | None = None
                        sel_kind: SelectorResultKind | None = None
                        sel_syntaxes: dict[SourceAlternativeID, SyntaxBuildValue] = {}
                        sel_exprs: dict[SourceAlternativeID, SyntaxBuildValue] = {}
                        for arm_id, _arm_guard in present_arms:
                            branch_return = by_arm[arm_id].last_return
                            if branch_return is None:
                                compatible = False
                                break
                            bval = branch_return.value
                            if type(bval) is StatementProductionResult and sel_kind is None:
                                if bval.kind not in (
                                        StatementResultKind.ONE_STATEMENT,
                                        StatementResultKind.NO_STATEMENT,
                                        StatementResultKind.STATEMENT_SEGMENT):
                                    compatible = False
                                    break
                                if stmt_kind is None:
                                    stmt_kind = bval.kind
                                elif stmt_kind is not bval.kind:
                                    compatible = False
                                    break
                                values[arm_id] = bval.value
                                diagnostics[arm_id] = bval.diagnostic
                            elif type(bval) is SelectorProductionResult and stmt_kind is None:
                                if sel_kind is None:
                                    sel_kind = bval.selector
                                elif sel_kind is not bval.selector:
                                    compatible = False
                                    break
                                sel_syntaxes[arm_id] = bval.syntax
                                sel_exprs[arm_id] = bval.expression
                                diagnostics[arm_id] = NoSourceDiagnostic()
                            elif type(bval) in _SYNTAX_VALUE_TYPES and stmt_kind is None and sel_kind is None:
                                values[arm_id] = cast(SyntaxBuildValue, bval)
                                diagnostics[arm_id] = NoSourceDiagnostic()
                            else:
                                compatible = False
                                break
                        if not compatible:
                            continue

                        def _choice_guard_for(arms: tuple[tuple[SourceAlternativeID, GuardID], ...]) -> GuardID:
                            if any(isinstance(aid, ArmID) and aid.is_implicit_else for aid, _ in arms):
                                return self._factored_guard_union(tuple(ag for _aid, ag in arms))
                            return source_choice.source_guard

                        joined_val: ProductionPortValue
                        if sel_kind is not None:
                            sel_choice_guard = _choice_guard_for(present_arms)

                            def _join_sel_field(field_values: dict[SourceAlternativeID, SyntaxBuildValue]) -> SyntaxBuildValue:
                                ordered = tuple(field_values[arm_id] for arm_id, _ in present_arms)
                                if all(v == ordered[0] for v in ordered[1:]):
                                    return ordered[0]
                                return SyntaxChoice(
                                    source_choice.continuation_key,
                                    sel_choice_guard,
                                    tuple(SyntaxArm(arm_id, arm_guard, field_values[arm_id])
                                          for arm_id, arm_guard in present_arms),
                                )

                            syntax_ordered = tuple(sel_syntaxes[arm_id] for arm_id, _ in present_arms)
                            if all(type(v) is SyntaxSequence for v in syntax_ordered):
                                seqs_sel = tuple(cast(SyntaxSequence, v).items for v in syntax_ordered)
                                if all(len(s) == len(seqs_sel[0]) for s in seqs_sel[1:]):
                                    syntax_items_sel: list[SyntaxBuildValue] = []
                                    for idx_s in range(len(seqs_sel[0])):
                                        vals_at = tuple(s[idx_s] for s in seqs_sel)
                                        if all(v == vals_at[0] for v in vals_at[1:]):
                                            syntax_items_sel.append(vals_at[0])
                                        else:
                                            syntax_items_sel.append(SyntaxChoice(
                                                source_choice.continuation_key,
                                                sel_choice_guard,
                                                tuple(SyntaxArm(arm_id, arm_guard, v)
                                                      for (arm_id, arm_guard), v in zip(present_arms, vals_at)),
                                            ))
                                    joined_syntax: SyntaxBuildValue = SyntaxSequence(tuple(syntax_items_sel))
                                else:
                                    joined_syntax = _join_sel_field(sel_syntaxes)
                            else:
                                joined_syntax = _join_sel_field(sel_syntaxes)
                            expr_ordered = tuple(sel_exprs[arm_id] for arm_id, _ in present_arms)
                            if (sel_kind is SelectorResultKind.CHARACTER_LENGTH
                                    and all(type(v) is SyntaxSequence
                                            and len(cast(SyntaxSequence, v).items) == 2
                                            for v in expr_ordered)):
                                expr_seqs = tuple(cast(SyntaxSequence, v).items for v in expr_ordered)
                                joined_expr: SyntaxBuildValue = SyntaxSequence(tuple(
                                    _join_sel_field({arm_id: seq[idx_e]
                                                     for (arm_id, _), seq in zip(present_arms, expr_seqs, strict=True)})
                                    for idx_e in range(2)))
                            else:
                                joined_expr = _join_sel_field(sel_exprs)
                            joined_val = SelectorProductionResult(sel_kind, joined_syntax, joined_expr)
                        else:
                            arm_values = [values[arm_id] for arm_id, _ in present_arms]
                            actual_arms = [type(value) is SyntaxActualArgumentSequence
                                           for value in arm_values]
                            if stmt_kind is None and any(actual_arms):
                                # Guarded single actual: every arm contributed exactly
                                # one actual with the same keyword/paren form.
                                if not all(actual_arms):
                                    continue
                                seqs = cast(list[SyntaxActualArgumentSequence], arm_values)
                                rep = seqs[0].items[0] if len(seqs[0].items) == 1 else None
                                if rep is None or any(
                                        len(seq.items) != 1
                                        or seq.items[0].keyword != rep.keyword
                                        or seq.items[0].parenthesized != rep.parenthesized
                                        for seq in seqs):
                                    continue
                                joined_val = SyntaxActualArgumentSequence((
                                    ActualArgumentProductionResult(
                                        SyntaxChoice(
                                            source_choice.continuation_key,
                                            _choice_guard_for(present_arms),
                                            tuple(SyntaxArm(
                                                arm_id, arm_guard, seq.items[0].expression,
                                                diagnostic=diagnostics[arm_id])
                                                for (arm_id, arm_guard), seq in zip(present_arms, seqs))),
                                        rep.keyword, rep.parenthesized),))
                            elif stmt_kind is StatementResultKind.NO_STATEMENT:
                                joined_val = StatementProductionResult(
                                    StatementResultKind.NO_STATEMENT, SyntaxAbsent())
                            else:
                                common_tail: tuple[SyntaxBuildValue, ...] = ()
                                if (stmt_kind is StatementResultKind.STATEMENT_SEGMENT
                                        and len(present_arms) >= 2
                                        and all(type(value) is SyntaxSequence
                                                for value in arm_values)
                                        and all(type(diagnostics[arm_id])
                                                is NoSourceDiagnostic
                                                for arm_id, _ in present_arms)):
                                    seq_items = [cast(SyntaxSequence, value).items
                                                 for value in arm_values]
                                    shortest = min(len(s_items) for s_items in seq_items)
                                    common = 0
                                    while common < shortest and all(
                                            _syntax_converges(
                                                seq_items[0][-common - 1], s_items[-common - 1])
                                            for s_items in seq_items[1:]):
                                        common += 1
                                    if common:
                                        common_tail = tuple(
                                            self._merge_converged_syntax([
                                                s_items[len(s_items) - common + offset]
                                                for s_items in seq_items])
                                            for offset in range(common))
                                        for (arm_id, _), s_items in zip(present_arms, seq_items):
                                            values[arm_id] = SyntaxSequence(
                                                s_items[:len(s_items) - common])
                                emitted_arms = present_arms
                                if stmt_kind is StatementResultKind.STATEMENT_SEGMENT:
                                    non_empty = tuple(
                                        (arm_id, arm_guard)
                                        for arm_id, arm_guard in present_arms
                                        if not (
                                            isinstance(arm_id, ArmID)
                                            and arm_id.is_implicit_else
                                            and values[arm_id] == SyntaxSequence(())
                                            and type(diagnostics[arm_id]) is NoSourceDiagnostic
                                        )
                                    )
                                    if non_empty:
                                        emitted_arms = non_empty
                                emitted_choice_guard = _choice_guard_for(emitted_arms)
                                syntax_choice = SyntaxChoice(
                                    source_choice.continuation_key,
                                    emitted_choice_guard,
                                    tuple(SyntaxArm(
                                        arm_id, arm_guard, values[arm_id],
                                        diagnostic=diagnostics[arm_id])
                                        for arm_id, arm_guard in emitted_arms),
                                )
                                if stmt_kind is StatementResultKind.ONE_STATEMENT:
                                    if (len(present_arms) >= 2
                                            and all(type(v) is SyntaxNode and v.syntax_class is SourceSyntaxClass.ASSIGNMENT
                                                    and type(diagnostics[arm_id]) is NoSourceDiagnostic
                                                    for (arm_id, _), v in zip(present_arms, arm_values))):
                                        fmaps = [{f.key: f.value for f in cast(SyntaxNode, v).fields}
                                                 for v in arm_values]
                                        f0 = fmaps[0]
                                        if all(fm.get("target") == f0.get("target")
                                               and fm.get("is_assign_stmt") == f0.get("is_assign_stmt")
                                               and fm.get("label") == f0.get("label")
                                               for fm in fmaps[1:]):
                                            rhs_choice = SyntaxChoice(
                                                source_choice.continuation_key,
                                                emitted_choice_guard,
                                                tuple(SyntaxArm(
                                                    arm_id, arm_guard,
                                                    cast(SyntaxBuildValue, fm["value"]))
                                                    for (arm_id, arm_guard), fm in zip(emitted_arms, fmaps)),
                                            )
                                            n0 = cast(SyntaxNode, arm_values[0])
                                            merged_fields = tuple(
                                                SyntaxField("value", rhs_choice) if f.key == "value" else f
                                                for f in n0.fields
                                            )
                                            joined_val = StatementProductionResult(
                                                StatementResultKind.ONE_STATEMENT,
                                                SyntaxNode(
                                                    SourceSyntaxClass.ASSIGNMENT,
                                                    merged_fields,
                                                    n0.source_tokens,
                                                    n0.projection_source_file,
                                                ),
                                            )
                                        else:
                                            joined_val = StatementProductionResult(
                                                StatementResultKind.ONE_STATEMENT, syntax_choice)
                                    else:
                                        joined_val = StatementProductionResult(
                                            StatementResultKind.ONE_STATEMENT, syntax_choice)
                                elif stmt_kind is StatementResultKind.STATEMENT_SEGMENT:
                                    joined_val = StatementProductionResult(
                                        StatementResultKind.STATEMENT_SEGMENT,
                                        SyntaxSequence((syntax_choice, *common_tail))
                                        if common_tail else syntax_choice)
                                else:
                                    joined_val = syntax_choice
                        first = sub_group[0]
                        assert first.last_return is not None
                        remaining_paths = tuple(dict.fromkeys(
                            tuple(entry for entry in path if entry.arm_id not in arm_ids)
                            for item in sub_group for path in item.source_paths))
                        joined_item = first._clone(
                            cursor=cursors[key],
                            active_guard=(
                                self.guards.true()
                                if not any(path for path in remaining_paths)
                                else (
                                    self._remaining_paths_guard(remaining_paths)
                                    if len(present_arms) == 1
                                    else self._factored_guard_union(tuple(
                                        item.active_guard for item in sub_group))
                                )
                            ),
                            source_paths=remaining_paths,
                            last_token=None,
                            last_return=ProductionResume(
                                first.last_return.caller,
                                first.last_return.return_port,
                                joined_val,
                            ),
                        )
                        replacement[sub_indices[0]] = joined_item
                        removed.update(sub_indices[1:])
                        joined_any = True
                    if joined_any:
                        break
            if not replacement:
                return tuple(current)
            current = [replacement.get(index, item)
                       for index, item in enumerate(current)
                       if index not in removed]

    def _merge_converged_syntax(self, values: list[SyntaxBuildValue]) -> SyntaxBuildValue:
        """Merge structurally converged per-arm syntax into one shared value.

        Corresponding source arms keep their identity; each arm guard becomes
        the union of that arm's guards across the converging contexts.
        """
        first = values[0]
        if type(first) is SyntaxChoice:
            choices = cast(list[SyntaxChoice], values)
            return SyntaxChoice(
                first.continuation_key,
                self._factored_guard_union(tuple(
                    choice.source_guard for choice in choices)),
                tuple(SyntaxArm(
                    arm.arm_id,
                    self._factored_guard_union(tuple(
                        choice.alternatives[index].guard for choice in choices)),
                    self._merge_converged_syntax(
                        [choice.alternatives[index].value for choice in choices]),
                    diagnostic=arm.diagnostic)
                    for index, arm in enumerate(first.alternatives)))
        if type(first) is SyntaxSequence:
            sequences = cast(list[SyntaxSequence], values)
            return SyntaxSequence(tuple(
                self._merge_converged_syntax([seq.items[index] for seq in sequences])
                for index in range(len(first.items))))
        return first

    @staticmethod
    def _continuation_key(item: MachineWorkItem) -> tuple[object, ...]:
        """Return a process-local work-queue bucket, never a source identity.

        Object IDs here only coalesce simultaneously live runtime objects in
        one machine batch. They are never stored in a frame, source value,
        activation anchor, checkpoint, or serialized record.
        """
        return (
            id(item.cursor.current.input), item.cursor.current.position,
            id(item.cursor.returns), item.stack,
            id(item.last_token),
            None if item.last_return is None else (
                item.last_return.caller, item.last_return.return_port,
                id(item.last_return.value)),
            None if item.control_answer is None else item.control_answer.answer,
            item.lookahead_results,
            tuple(id(write) for write in item.syntax_writes),
            tuple(id(diagnostic) for diagnostic in item.diagnostics),
            item.completed, id(item.result),
        )


_PRODUCTION_EFFECT_TYPES: frozenset[type[Any]] = frozenset({
    ReadTokenEffect, ScanLookaheadEffect, CallProductionEffect,
    ContinueProductionEffect, ReturnValueEffect, NeedControlEffect, WriteSyntaxEffect,
    EmitDiagnosticEffect, RecoverEffect, CompleteEffect,
})


@dataclass(frozen=True, slots=True)
class ControlSkeletonRef:
    scope: MachineScopeRef
    slot: int

    def __post_init__(self) -> None:
        if type(self.scope) is not MachineScopeRef:
            raise TypeError("control reference requires a machine scope")
        if type(self.slot) is not int or self.slot < 0:
            raise ValueError("control slot must be non-negative")


@dataclass(frozen=True, slots=True)
class ControlSkeletonRecord:
    reference: ControlSkeletonRef
    kind: ControlKind
    owner_anchor: ActivationAnchor
    parent: ControlSkeletonRef | None


class ControlSkeletonTable:
    """Intern persistent construct-stack nodes by parent reference."""

    def __init__(self, scope: MachineScopeRef) -> None:
        self.scope = scope
        self._records: list[ControlSkeletonRecord] = []
        self._by_key: dict[
            tuple[ControlKind, ActivationAnchor, ControlSkeletonRef | None],
            ControlSkeletonRef,
        ] = {}

    def push(
        self,
        parent: ControlSkeletonRef | None,
        kind: ControlKind,
        owner_anchor: ActivationAnchor,
    ) -> ControlSkeletonRef:
        if type(kind) is not ControlKind or type(owner_anchor) is not ActivationAnchor:
            raise TypeError("control node requires a registered kind and source anchor")
        if owner_anchor.source_id != self.scope.source_id:
            raise ValueError("control node belongs to a different source scope")
        if parent is not None:
            self.record(parent)
        key = (kind, owner_anchor, parent)
        reference = self._by_key.get(key)
        if reference is not None:
            if self.record(reference) != ControlSkeletonRecord(
                    reference, kind, owner_anchor, parent):
                raise ValueError("control skeleton key collision")
            return reference
        reference = ControlSkeletonRef(self.scope, len(self._records))
        record = ControlSkeletonRecord(reference, kind, owner_anchor, parent)
        self._records.append(record)
        self._by_key[key] = reference
        return reference

    def record(self, reference: ControlSkeletonRef) -> ControlSkeletonRecord:
        if reference.scope != self.scope:
            raise ValueError("control reference belongs to a different source scope")
        try:
            record = self._records[reference.slot]
        except IndexError as error:
            raise ValueError("control reference is not present in its source table") from error
        if record.reference != reference:
            raise ValueError("control table reference does not match its record")
        return record

    def pop(self, reference: ControlSkeletonRef | None) -> ControlSkeletonRef | None:
        return None if reference is None else self.record(reference).parent

    def chain(self, reference: ControlSkeletonRef | None) -> tuple[ControlSkeletonRef, ...]:
        result: list[ControlSkeletonRef] = []
        current = reference
        while current is not None:
            result.append(current)
            current = self.record(current).parent
        return tuple(result)

    def __len__(self) -> int:
        return len(self._records)


def activation_for_cursor(cursor: ProductionCursor) -> ActivationAnchor:
    """Build a deterministic activation anchor from the cursor's exact input."""
    item = cursor.peek()
    if isinstance(cursor.input, AstOnlyTokenInput):
        token = item.token if isinstance(item, ReadToken) else None
        token_key: tuple[str | int, ...] = (
            "ast-token", cursor.position,
            "" if token is None else token.kind.name,
            "" if token is None else token.value,
            0 if token is None else token.line,
            0 if token is None else token.col,
        )
        return ActivationAnchor(None, ("ast", cursor.input.source_path, *token_key))
    if isinstance(item, CanonicalTokenChoice):
        return ActivationAnchor(
            cursor.input.source_id,
            ("choice", *_choice_key(item.source_choice)))
    if isinstance(item, ReadToken):
        return ActivationAnchor(
            cursor.input.source_id,
            ("token", *tuple(
                part
                for source_slice in item.source_slices
                for part in _source_slice_key(source_slice.token,
                                              source_slice.start,
                                              source_slice.end)),
             "position", cursor.position))
    previous = cursor.input.items[cursor.position - 1] if cursor.position else None
    previous_key = (
        _source_slice_key(previous.source_slices[-1].token,
                          previous.source_slices[-1].start,
                          previous.source_slices[-1].end)
        if isinstance(previous, ReadToken) and previous.source_slices else ())
    return ActivationAnchor(
        cursor.input.source_id,
        ("eof", *previous_key, "position", cursor.position))


def _cursor_return_depth(cursor: BranchCursor) -> int:
    """Count persistent return edges on the normalized branch cursor."""
    depth = 0
    ret = cursor._normalized().returns
    while ret is not None:
        depth += 1
        ret = ret.parent
    return depth


def _error_origin(item: MachineWorkItem) -> OriginID | None:
    owner_input = item.cursor.current.input
    if isinstance(owner_input, CanonicalSourceInput) and item.source_paths and item.source_paths[0]:
        arm_id = item.source_paths[0][-1].arm_id
        for source_choice in _source_choices(owner_input.owner.items):
            for alt in source_choice.alternatives:
                if alt.arm_id != arm_id:
                    continue
                for entry in alt.items:
                    if isinstance(entry, SourceToken) and entry.spelling.strip():
                        return entry.origin
    if item.last_token is not None and item.last_token.source_slices:
        return item.last_token.source_slices[0].token.origin
    obs = item.cursor.peek()
    if isinstance(obs, ReadToken) and obs.source_slices:
        return obs.source_slices[0].token.origin
    owner = item.cursor.current.input
    if isinstance(owner, CanonicalSourceInput):
        pending = list(owner.owner.items)
        while pending:
            entry = pending.pop(0)
            if isinstance(entry, SourceToken):
                return entry.origin
            if isinstance(entry, SourceChoice):
                for alt in entry.alternatives:
                    pending.extend(alt.items)
    return None


def _normalize_choice_return_cursor(cursor: BranchCursor) -> BranchCursor:
    """Normalize explicit end-of-arm sentinels for a typed return join only."""
    normalized = cursor._normalized()
    while normalized.returns is not None:
        item = normalized.current.peek()
        if item is not None and not (
                isinstance(item, ReadToken) and item.kind is TokenKind.EOF):
            break
        normalized = BranchCursor(
            normalized.returns.cursor,
            normalized.returns.parent,
        )._normalized()
    return normalized


def _branch_cursor_key(cursor: BranchCursor) -> tuple[object, ...]:
    """Bucket live branch cursors during one join attempt.

    Python object IDs distinguish the exact in-memory input/return objects;
    this tuple is ephemeral queue state and is not part of any source or frame
    identity. Persistent choice identity is copied from the source DAG below.
    """
    returns: list[tuple[int, int]] = []
    current = cursor.returns
    while current is not None:
        returns.append((id(current.cursor.input), current.cursor.position))
        current = current.parent
    return (id(cursor.current.input), cursor.current.position, tuple(returns))


def _syntax_converges(left: SyntaxBuildValue, right: SyntaxBuildValue) -> bool:
    """Whether two arms parsed the same shared source suffix.

    Source choices converge by identity of their arms (guards differ by the
    enclosing context); other syntax must be equal and source-backed so two
    textually identical statements on different lines are never merged.
    """
    if type(left) is SyntaxChoice and type(right) is SyntaxChoice:
        return (left.continuation_key == right.continuation_key
                and len(left.alternatives) == len(right.alternatives)
                and all(a.arm_id == b.arm_id and a.diagnostic == b.diagnostic
                        and _syntax_converges(a.value, b.value)
                        for a, b in zip(left.alternatives, right.alternatives)))
    if type(left) is SyntaxSequence and type(right) is SyntaxSequence:
        return (len(left.items) == len(right.items)
                and all(_syntax_converges(a, b)
                        for a, b in zip(left.items, right.items)))
    if type(left) is SyntaxNode and type(right) is SyntaxNode:
        return bool(left.source_tokens) and left == right
    return type(left) is type(right) and left == right and type(left) is SyntaxScalar


def _source_choices(items: tuple[object, ...]) -> tuple[SourceChoice, ...]:
    found: list[SourceChoice] = []
    pending = list(reversed(items))
    while pending:
        item = pending.pop()
        if isinstance(item, SourceChoice):
            found.append(item)
            for alternative in reversed(item.alternatives):
                pending.extend(reversed(alternative.items))
    return tuple(found)


def _source_slice_key(
    token: SourceToken, start: int, end: int,
) -> tuple[str | int, ...]:
    origin_key = _origin_key(token.origin)
    epoch_key = _epoch_key(token.macro_epoch)
    contributors = tuple(
        part for origin in token.contributing_origins for part in _origin_key(origin))
    return ("slice", *origin_key, "epoch", *epoch_key,
            "spelling", token.spelling, "contributors", *contributors,
            "range", start, end)


def _origin_key(origin: OriginID) -> tuple[str | int, ...]:
    expansion_chain: list[tuple[tuple[str | int, ...], int]] = []
    expansion: ExpansionID | None = origin.expansion_id
    while expansion is not None:
        expansion_chain.append((expansion.include_origin_key, expansion.source_ordinal))
        expansion = expansion.caller
    flattened_expansion = tuple(
        part for include_key, ordinal in reversed(expansion_chain)
        for part in ("expansion", *include_key, ordinal))
    span = origin.source_span
    return (
        "file", *origin.file_id.key,
        "span", span.start_line, span.start_column, span.end_line, span.end_column,
        *flattened_expansion,
    )


def _epoch_key(epoch: MacroEpochID) -> tuple[str | int, ...]:
    event = _origin_key(epoch.event_origin)
    predecessor = epoch.predecessor
    if predecessor is None:
        return ("event", *event, "root")
    return (
        "event", *event,
        "predecessor", *_origin_key(predecessor.root_origin), predecessor.ordinal,
    )


def _choice_key(choice: SourceChoice) -> tuple[str | int, ...]:
    parts: list[str | int] = ["continuation"]
    parts.extend(choice.continuation_key)
    parts.extend(("guard", choice.source_guard.digest, "arms"))
    for alternative in choice.alternatives:
        parts.extend(_arm_key(alternative.arm_id))
        parts.extend(("guard", alternative.guard.digest))
    return tuple(parts)


def _arm_key(arm_id: SourceAlternativeID) -> tuple[str | int, ...]:
    if type(arm_id) is ArmID:
        origin = arm_id.conditional_origin
        return ("arm", *_origin_key(origin), arm_id.source_index)
    if type(arm_id) is MacroExpansionArmID:
        return (
            "macro-arm", *_origin_key(arm_id.invocation_origin),
            *_epoch_key(arm_id.macro_epoch), arm_id.macro_name,
            arm_id.alternative_ordinal,
        )
    raise TypeError("unregistered source alternative identity")
