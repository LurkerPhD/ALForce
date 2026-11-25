"""Immutable source syntax values shared by ordinary and guarded productions.

These records are parser working values, not semantic facts or AST adapters.
Only the concrete output projector may construct mutable legacy AST objects.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import TypeAlias

from src.hir.source_model import (
    GuardDomainSnapshot,
    NoSourceDiagnostic,
    SourceAlternativeID,
    SourceDiagnostic,
    SourceSyntaxClass,
    SourceSyntaxDiagnostic,
    SourceToken,
)
from src.hir.semantic_values import GuardID, SourceID
from src.lexer.lexer import TokenKind
from src.parser.production_cursor import ReadToken, SourceTokenSlice


class SyntaxValue:
    """Prevent Python control operations from selecting a guarded value."""

    __slots__ = ()

    def __bool__(self) -> bool:
        raise TypeError("syntax values require an explicit control demand")


@dataclass(frozen=True, slots=True)
class SyntaxAbsent(SyntaxValue):
    pass


@dataclass(frozen=True, slots=True)
class SyntaxScalar(SyntaxValue):
    value: str | int | float | bool

    def __post_init__(self) -> None:
        if type(self.value) not in (str, int, float, bool):
            raise TypeError("syntax scalar must be a concrete immutable scalar")


@dataclass(frozen=True, slots=True)
class SyntaxSequence(SyntaxValue):
    items: tuple[SyntaxBuildValue, ...]
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.items) is not tuple:
            raise TypeError("syntax sequence requires an immutable tuple")
        for item in self.items:
            _require_syntax_value(item)
        object.__setattr__(self, "_hash", hash((SyntaxSequence, self.items)))

    def __hash__(self) -> int:
        return self._hash


@dataclass(frozen=True, slots=True)
class SyntaxMapping(SyntaxValue):
    """An ordered string-keyed record (a registered untyped AST dictionary)."""

    entries: tuple[tuple[str, SyntaxBuildValue], ...]

    def __post_init__(self) -> None:
        if type(self.entries) is not tuple:
            raise TypeError("syntax mapping requires an immutable tuple")
        for entry in self.entries:
            if type(entry) is not tuple or len(entry) != 2 or type(entry[0]) is not str:
                raise TypeError("syntax mapping entries are (str, value) pairs")
            _require_syntax_value(entry[1])


@dataclass(frozen=True, slots=True)
class SyntaxField:
    key: str
    value: SyntaxBuildValue | SelectorProductionResult
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.key) is not str or not self.key:
            raise ValueError("syntax field key must be a non-empty string")
        if isinstance(self.value, SelectorProductionResult):
            if type(self.value) is not SelectorProductionResult:
                raise TypeError("selector result must use the registered type")
            expected = {
                "kind_selector": SelectorResultKind.TYPE_KIND,
                "length_selector": SelectorResultKind.CHARACTER_LENGTH,
                "return_kind_selector": SelectorResultKind.TYPE_KIND,
                "return_length_selector": SelectorResultKind.CHARACTER_LENGTH,
            }.get(self.key)
            if self.value.selector is not expected:
                raise ValueError("selector result does not match its syntax field")
        else:
            _require_syntax_value(self.value)
        object.__setattr__(self, "_hash", hash((SyntaxField, self.key, self.value)))

    def __hash__(self) -> int:
        return self._hash


@dataclass(frozen=True, slots=True)
class SyntaxNode(SyntaxValue):
    syntax_class: SourceSyntaxClass
    fields: tuple[SyntaxField, ...]
    source_tokens: tuple[SourceToken, ...] = ()
    projection_source_file: str = ""
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.projection_source_file) is not str:
            raise TypeError("syntax projection source file must be text")
        if type(self.syntax_class) is not SourceSyntaxClass:
            raise TypeError("syntax node class must be a registered source syntax tag")
        if type(self.fields) is not tuple or type(self.source_tokens) is not tuple:
            raise TypeError("syntax node fields and tokens require immutable tuples")
        if any(type(field) is not SyntaxField for field in self.fields):
            raise TypeError("syntax node contains an unregistered field record")
        if len({field.key for field in self.fields}) != len(self.fields):
            raise ValueError("syntax node repeats a field")
        if any(type(token) is not SourceToken for token in self.source_tokens):
            raise TypeError("syntax node contains an unregistered source token")
        tokens = self.source_tokens
        object.__setattr__(
            self,
            "_hash",
            hash((
                SyntaxNode,
                self.syntax_class,
                self.fields,
                len(tokens),
                tokens[0] if tokens else None,
                tokens[-1] if tokens else None,
                self.projection_source_file,
            )),
        )

    def __hash__(self) -> int:
        return self._hash


@dataclass(frozen=True, slots=True)
class SyntaxArm:
    arm_id: SourceAlternativeID
    guard: GuardID
    value: SyntaxBuildValue
    diagnostic: SourceDiagnostic = NoSourceDiagnostic()
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.arm_id) not in (SourceAlternativeID.__args__):
            raise TypeError("syntax arm requires a registered source alternative ID")
        if type(self.guard) is not GuardID:
            raise TypeError("syntax arm requires a GuardID")
        _require_syntax_value(self.value)
        if type(self.diagnostic) not in (NoSourceDiagnostic, SourceSyntaxDiagnostic):
            raise TypeError("syntax arm diagnostic must be a registered SourceDiagnostic")
        object.__setattr__(
            self,
            "_hash",
            hash((SyntaxArm, self.arm_id, self.guard, self.value, self.diagnostic)),
        )

    def __hash__(self) -> int:
        return self._hash


@dataclass(frozen=True, slots=True)
class SyntaxChoice(SyntaxValue):
    continuation_key: tuple[str | int, ...]
    source_guard: GuardID
    alternatives: tuple[SyntaxArm, ...]
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.continuation_key) is not tuple or any(
                type(part) not in (str, int) for part in self.continuation_key):
            raise TypeError("syntax choice continuation key must be an immutable scalar tuple")
        if type(self.source_guard) is not GuardID:
            raise TypeError("syntax choice requires a source GuardID")
        if type(self.alternatives) is not tuple or any(
                type(arm) is not SyntaxArm for arm in self.alternatives):
            raise TypeError("syntax choice requires immutable registered arms")
        if not self.alternatives:
            raise ValueError("syntax choice must retain at least one source arm")
        object.__setattr__(
            self,
            "_hash",
            hash((SyntaxChoice, self.continuation_key, self.source_guard, self.alternatives)),
        )

    def __hash__(self) -> int:
        return self._hash


@dataclass(frozen=True, slots=True)
class SyntaxTokenValue(SyntaxValue):
    """Frozen lexical value with optional canonical source lineage."""

    kind: TokenKind
    value: str
    lexeme: str
    line: int
    col: int
    source_file: str
    source_id: SourceID | None
    source_slices: tuple[SourceTokenSlice, ...]
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.kind) is not TokenKind:
            raise TypeError("syntax token kind must be registered")
        if any(type(item) is not str for item in (self.value, self.lexeme, self.source_file)):
            raise TypeError("syntax token text and path must be strings")
        if type(self.line) is not int or type(self.col) is not int:
            raise TypeError("syntax token location must use integer coordinates")
        if type(self.source_slices) is not tuple or any(
                type(item) is not SourceTokenSlice for item in self.source_slices):
            raise TypeError("syntax token source slices must be an immutable tuple")
        if self.source_id is None:
            if self.source_slices:
                raise ValueError("AST-only syntax token cannot carry source slices")
        else:
            if type(self.source_id) is not SourceID:
                raise TypeError("canonical syntax token requires a SourceID")
            if (not self.source_slices
                    or "".join(part.spelling for part in self.source_slices) != self.lexeme):
                raise ValueError("canonical syntax token slices differ from its lexeme")
        object.__setattr__(
            self,
            "_hash",
            hash((
                SyntaxTokenValue,
                self.kind,
                self.value,
                self.lexeme,
                self.line,
                self.col,
                self.source_file,
                self.source_id,
                self.source_slices,
            )),
        )

    def __hash__(self) -> int:
        return self._hash

    @classmethod
    def from_read_token(cls, token: ReadToken) -> "SyntaxTokenValue":
        """Freeze the lexical result without retaining the mutable lexer Token."""
        return cls(
            token.kind, token.value, token.lexeme, token.line, token.col,
            token.source_file, token.source_id, token.source_slices)

    @classmethod
    def from_read_token_range(
        cls,
        token: ReadToken,
        start: int,
        end: int,
        value: str,
    ) -> "SyntaxTokenValue":
        """Freeze an exact lexical subspan, such as a literal kind suffix."""
        if type(start) is not int or type(end) is not int:
            raise TypeError("token subspan offsets must be integers")
        if start < 0 or end <= start or end > len(token.lexeme):
            raise ValueError("token subspan is outside the lexer-recognized lexeme")
        if type(value) is not str or not value:
            raise ValueError("token subspan value must be non-empty text")

        lexeme = token.lexeme[start:end]
        slices: list[SourceTokenSlice] = []
        offset = 0
        for source_slice in token.source_slices:
            source_end = offset + len(source_slice.spelling)
            overlap_start = max(start, offset)
            overlap_end = min(end, source_end)
            if overlap_start < overlap_end:
                slices.append(SourceTokenSlice(
                    source_slice.token,
                    source_slice.start + overlap_start - offset,
                    source_slice.start + overlap_end - offset,
                ))
            offset = source_end
        if token.source_id is not None and (
                "".join(source_slice.spelling for source_slice in slices) != lexeme):
            raise ValueError("token subspan does not map to exact canonical source slices")
        kind = TokenKind.INTEGER_LIT if value.isdecimal() else TokenKind.IDENTIFIER
        return cls(
            kind, value, lexeme, token.line, token.col, token.source_file,
            token.source_id, tuple(slices))


@dataclass(frozen=True, slots=True)
class SyntaxNameSyntax(SyntaxValue):
    token: SyntaxTokenValue
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.token) is not SyntaxTokenValue:
            raise TypeError("source name requires a frozen lexical token")
        if self.token.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            raise ValueError("source name token is not an identifier spelling")
        object.__setattr__(self, "_hash", hash((SyntaxNameSyntax, self.token)))

    def __hash__(self) -> int:
        return self._hash


@dataclass(frozen=True, slots=True)
class NoKindSuffix(SyntaxValue):
    pass


@dataclass(frozen=True, slots=True)
class NumericKindSuffix(SyntaxValue):
    token: SyntaxTokenValue
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.token) is not SyntaxTokenValue:
            raise TypeError("numeric kind suffix requires its source token")
        if self.token.kind not in (TokenKind.INTEGER_LIT, TokenKind.IDENTIFIER):
            raise ValueError("numeric kind suffix token has an invalid lexical category")
        object.__setattr__(self, "_hash", hash((NumericKindSuffix, self.token)))

    def __hash__(self) -> int:
        return self._hash


@dataclass(frozen=True, slots=True)
class NamedKindSuffix(SyntaxValue):
    name: SyntaxNameSyntax
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.name) is not SyntaxNameSyntax:
            raise TypeError("named kind suffix requires source name syntax")
        object.__setattr__(self, "_hash", hash((NamedKindSuffix, self.name)))

    def __hash__(self) -> int:
        return self._hash


@dataclass(frozen=True, slots=True)
class NumericCharacterKindPrefix(SyntaxValue):
    token: SyntaxTokenValue
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.token) is not SyntaxTokenValue:
            raise TypeError("numeric character kind prefix requires its source token")
        if self.token.kind is not TokenKind.INTEGER_LIT:
            raise ValueError("numeric character kind prefix must be an integer token")
        object.__setattr__(
            self, "_hash", hash((NumericCharacterKindPrefix, self.token)))

    def __hash__(self) -> int:
        return self._hash


@dataclass(frozen=True, slots=True)
class NamedCharacterKindPrefix(SyntaxValue):
    name: SyntaxNameSyntax
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.name) is not SyntaxNameSyntax:
            raise TypeError("named character kind prefix requires source name syntax")
        object.__setattr__(
            self, "_hash", hash((NamedCharacterKindPrefix, self.name)))

    def __hash__(self) -> int:
        return self._hash


@dataclass(frozen=True, slots=True)
class ExpressionProductionResult(SyntaxValue):
    """Typed return value for expression productions, including explicit absence."""

    expression: "SyntaxBuildValue"
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        _require_syntax_value(self.expression)
        object.__setattr__(
            self, "_hash", hash((ExpressionProductionResult, self.expression)))

    def __hash__(self) -> int:
        return self._hash


@dataclass(frozen=True, slots=True)
class ActualArgumentProductionResult(SyntaxValue):
    """An actual expression plus its source keyword and parenthesized syntax."""

    expression: "SyntaxBuildValue"
    keyword: SyntaxNameSyntax | SyntaxAbsent
    parenthesized: bool
    by_val: SyntaxTokenValue | SyntaxAbsent = SyntaxAbsent()
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        _require_syntax_value(self.expression)
        if type(self.keyword) not in (SyntaxNameSyntax, SyntaxAbsent):
            raise TypeError("actual keyword must be source name syntax or explicit absence")
        if type(self.parenthesized) is not bool:
            raise TypeError("actual parenthesized marker must be a concrete boolean")
        if type(self.by_val) not in (SyntaxTokenValue, SyntaxAbsent):
            raise TypeError("actual by_val marker must be source token or explicit absence")
        object.__setattr__(
            self,
            "_hash",
            hash((
                ActualArgumentProductionResult,
                self.expression,
                self.keyword,
                self.parenthesized,
                self.by_val,
            )),
        )

    def __hash__(self) -> int:
        return self._hash


@dataclass(frozen=True, slots=True)
class SyntaxActualArgumentSequence(SyntaxValue):
    """Ordered actual-argument ports nested under a call syntax node."""

    items: tuple[ActualArgumentProductionResult, ...]
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.items) is not tuple or any(
                type(item) is not ActualArgumentProductionResult for item in self.items):
            raise TypeError("call actuals require an immutable typed argument tuple")
        object.__setattr__(
            self, "_hash", hash((SyntaxActualArgumentSequence, self.items)))

    def __hash__(self) -> int:
        return self._hash


class SelectorResultKind(Enum):
    TYPE_KIND = "type_kind"
    CHARACTER_LENGTH = "character_length"
    LENGTH_VALUE = "length_value"
    PAREN_LENGTH = "paren_length"
    STAR_LENGTH = "star_length"


@dataclass(frozen=True, slots=True)
class SelectorProductionResult(SyntaxValue):
    """Source syntax returned by a kind or character-length selector."""

    selector: SelectorResultKind
    syntax: "SyntaxBuildValue"
    expression: "SyntaxBuildValue"
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.selector) is not SelectorResultKind:
            raise TypeError("selector result requires a registered selector kind")
        _require_syntax_value(self.syntax)
        _require_syntax_value(self.expression)
        object.__setattr__(
            self,
            "_hash",
            hash((SelectorProductionResult, self.selector, self.syntax, self.expression)),
        )

    def __hash__(self) -> int:
        return self._hash


@dataclass(frozen=True, slots=True)
class SyntaxMissingTypeParameterValue(SyntaxValue):
    """A missing value diagnosed at the following punctuation without consuming it."""

    following: SyntaxTokenValue
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.following) is not SyntaxTokenValue or self.following.value not in (")", ","):
            raise ValueError("missing type parameter must identify its following delimiter")
        object.__setattr__(
            self, "_hash", hash((SyntaxMissingTypeParameterValue, self.following)))

    def __hash__(self) -> int:
        return self._hash


@dataclass(frozen=True, slots=True)
class SyntaxTypeParameterKeyword(SyntaxValue):
    """A type parameter's written keyword and its equals token."""

    name: SyntaxNameSyntax
    equals: SyntaxTokenValue
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.name) is not SyntaxNameSyntax:
            raise TypeError("type parameter keyword requires source name syntax")
        if type(self.equals) is not SyntaxTokenValue or self.equals.value != "=":
            raise ValueError("type parameter keyword requires its equals token")
        object.__setattr__(
            self, "_hash", hash((SyntaxTypeParameterKeyword, self.name, self.equals)))

    def __hash__(self) -> int:
        return self._hash


@dataclass(frozen=True, slots=True)
class SyntaxTypeParameter(SyntaxValue):
    """An ordered type parameter with an optional guarded keyword clause."""

    keyword_clause: SyntaxTypeParameterKeyword | SyntaxAbsent | SyntaxChoice
    value: "SyntaxBuildValue"
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.keyword_clause) not in (
                SyntaxTypeParameterKeyword, SyntaxAbsent, SyntaxChoice):
            raise TypeError("type parameter keyword clause requires typed syntax")
        _require_syntax_value(self.value)
        object.__setattr__(
            self, "_hash", hash((SyntaxTypeParameter, self.keyword_clause, self.value)))

    def __hash__(self) -> int:
        return self._hash


class BoundaryKind(Enum):
    ELSE_IF = "ElseIf"
    ELSE = "Else"
    CASE = "Case"
    TYPE_IS = "TypeIs"
    CLASS_IS = "ClassIs"
    CLASS_DEFAULT = "ClassDefault"
    RANK = "Rank"
    ELSE_WHERE = "ElseWhere"
    CONTAINS = "Contains"
    CONSTRUCT_END = "ConstructEnd"
    UNIT_END = "UnitEnd"
    EOF = "EOF"


@dataclass(frozen=True, slots=True)
class SyntaxBoundary(SyntaxValue):
    """Typed boundary marker returned by iterative statement/construct productions."""

    kind: BoundaryKind
    keyword_tokens: tuple[SyntaxTokenValue, ...] = ()
    construct_name: SyntaxNameSyntax | SyntaxAbsent = field(default_factory=SyntaxAbsent)
    label: int | None = None
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.kind) is not BoundaryKind:
            raise TypeError("boundary marker requires a registered BoundaryKind")
        if type(self.keyword_tokens) is not tuple or any(
                type(tok) is not SyntaxTokenValue for tok in self.keyword_tokens):
            raise TypeError("boundary keyword_tokens must retain typed source tokens")
        if type(self.construct_name) not in (SyntaxNameSyntax, SyntaxAbsent):
            raise TypeError("boundary construct_name requires a typed name or absence")
        if self.label is not None and type(self.label) is not int:
            raise TypeError("boundary label must be an integer or None")
        object.__setattr__(
            self,
            "_hash",
            hash((SyntaxBoundary, self.kind, self.keyword_tokens,
                  self.construct_name, self.label)),
        )

    def __hash__(self) -> int:
        return self._hash


class StatementResultKind(Enum):
    NO_STATEMENT = "NoStatement"
    ONE_STATEMENT = "OneStatement"
    STATEMENT_SEGMENT = "StatementSegment"
    BOUNDARY = "Boundary"


@dataclass(frozen=True, slots=True)
class StatementProductionResult:
    """Typed return payload of statement and construct productions."""

    kind: StatementResultKind
    value: "SyntaxBuildValue"
    diagnostic: SourceDiagnostic = NoSourceDiagnostic()
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.kind) is not StatementResultKind:
            raise TypeError("statement result requires a registered StatementResultKind")
        _require_syntax_value(self.value)
        if type(self.diagnostic) not in (NoSourceDiagnostic, SourceSyntaxDiagnostic):
            raise TypeError("statement result diagnostic must be a registered SourceDiagnostic")
        if self.kind is StatementResultKind.NO_STATEMENT and type(self.value) is not SyntaxAbsent:
            raise TypeError("NO_STATEMENT result must carry SyntaxAbsent")
        if self.kind is StatementResultKind.BOUNDARY and type(self.value) is not SyntaxBoundary:
            raise TypeError("BOUNDARY result must carry SyntaxBoundary")
        object.__setattr__(
            self,
            "_hash",
            hash((StatementProductionResult, self.kind, self.value, self.diagnostic)),
        )

    def __hash__(self) -> int:
        return self._hash


SyntaxBuildValue: TypeAlias = (
    SyntaxAbsent | SyntaxScalar | SyntaxSequence | SyntaxMapping | SyntaxNode | SyntaxChoice
    | SyntaxTokenValue | SyntaxNameSyntax | NoKindSuffix | NumericKindSuffix
    | NamedKindSuffix | NumericCharacterKindPrefix | NamedCharacterKindPrefix
    | SyntaxActualArgumentSequence | SyntaxTypeParameterKeyword | SyntaxTypeParameter
    | SyntaxMissingTypeParameterValue | SyntaxBoundary
)

ProductionPortValue: TypeAlias = (
    SyntaxBuildValue | ExpressionProductionResult
    | ActualArgumentProductionResult | SelectorProductionResult
    | StatementProductionResult
)


@dataclass(frozen=True, slots=True)
class NativeSyntaxProgram:
    """Ordered parser-native roots with their canonical source guard scope.

    Guarded roots retain choices as ``SyntaxChoice`` values inside ``items``;
    ordinary roots retain their concrete syntax values. The builder receives
    the original bundle and token DAG separately and must validate every token
    slice against those owners.
    """

    source_id: SourceID
    source_path: str
    guard_domain: GuardDomainSnapshot
    items: tuple[SyntaxBuildValue, ...]

    def __post_init__(self) -> None:
        if type(self.source_id) is not SourceID:
            raise TypeError("native syntax program requires a canonical SourceID")
        if type(self.source_path) is not str or not self.source_path:
            raise ValueError("native syntax program requires its source path")
        if type(self.guard_domain) is not GuardDomainSnapshot:
            raise TypeError("native syntax program requires its source guard domain")
        if type(self.items) is not tuple:
            raise TypeError("native syntax program items must retain source order")
        for item in self.items:
            _require_syntax_value(item)


def _require_syntax_value(value: SyntaxBuildValue) -> None:
    if type(value) not in (
            SyntaxAbsent, SyntaxScalar, SyntaxSequence, SyntaxMapping, SyntaxNode, SyntaxChoice,
            SyntaxTokenValue, SyntaxNameSyntax, NoKindSuffix, NumericKindSuffix,
            NamedKindSuffix, NumericCharacterKindPrefix, NamedCharacterKindPrefix,
            SyntaxActualArgumentSequence, SyntaxTypeParameterKeyword, SyntaxTypeParameter,
            SyntaxMissingTypeParameterValue, SyntaxBoundary):
        raise TypeError("unregistered syntax build value")


class ControlDemandKind(Enum):
    TOKEN_KIND = "TokenKind"
    TOKEN_SPELLING = "TokenSpelling"
    LOOKAHEAD = "Lookahead"
    PRESENCE = "Presence"
    SYNTAX_TAG = "SyntaxTag"
    SEQUENCE_SHAPE = "SequenceShape"
    SCALAR_PREDICATE = "ScalarPredicate"


class ScalarPredicateKind(Enum):
    EQUALITY = "Equality"
    ORDER = "Order"
    MEMBERSHIP = "Membership"
    PREFIX = "Prefix"
    SUFFIX = "Suffix"
    CHARACTER_CLASS = "CharacterClass"


def syntax_field(node: SyntaxNode, key: str) -> SyntaxBuildValue | SelectorProductionResult:
    """Read a registered concrete node field without changing the node."""
    for item in node.fields:
        if item.key == key:
            return item.value
    raise ValueError(f"{node.syntax_class.value} has no syntax field {key!r}")


def replace_syntax_field(node: SyntaxNode, key: str, value: SyntaxBuildValue) -> SyntaxNode:
    """A source-specific functional write; callers retain immutable prefixes."""
    if not any(field.key == key for field in node.fields):
        raise ValueError(f"{node.syntax_class.value} has no syntax field {key!r}")
    return SyntaxNode(node.syntax_class, tuple(
        SyntaxField(field.key, value if field.key == key else field.value)
        for field in node.fields), node.source_tokens, node.projection_source_file)
