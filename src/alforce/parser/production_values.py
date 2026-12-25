"""Immutable source syntax values shared by ordinary and guarded productions.

These records are parser working values, not semantic facts or AST adapters.
Only the concrete output projector may construct mutable legacy AST objects.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import TypeAlias, cast

from alforce.hir.source_model import (
    GuardDomainSnapshot,
    NoSourceDiagnostic,
    SourceAlternativeID,
    SourceDiagnostic,
    SourceSyntaxClass,
    SourceSyntaxDiagnostic,
    SourceToken,
)
from alforce.hir.semantic_values import GuardID, SourceID
from alforce.lexer.lexer import TokenKind
from alforce.parser.production_cursor import ReadToken, SourceTokenSlice


class SyntaxValue:
    """Prevent Python control operations from selecting a guarded value."""

    __slots__ = ()

    def __bool__(self) -> bool:
        raise TypeError("syntax values require an explicit control demand")


class _CachedSyntaxHash:
    """Slot-backed process-local structural hash outside dataclass fields."""

    __slots__ = ("_structural_hash",)
    _structural_hash: int

    def __hash__(self) -> int:
        try:
            return self._structural_hash
        except AttributeError:
            return _iterative_syntax_hash(self)


class _CachedSyntaxValue(SyntaxValue):
    """Slot-backed process-local structural hash for SyntaxValue containers."""

    __slots__ = ("_structural_hash",)
    _structural_hash: int

    def __hash__(self) -> int:
        try:
            return self._structural_hash
        except AttributeError:
            return _iterative_syntax_hash(self)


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
class SyntaxSequence(_CachedSyntaxValue):
    items: tuple[SyntaxBuildValue, ...]

    def __post_init__(self) -> None:
        if type(self.items) is not tuple:
            raise TypeError("syntax sequence requires an immutable tuple")
        for item in self.items:
            _require_syntax_value(item)

    __hash__ = _CachedSyntaxValue.__hash__


@dataclass(frozen=True, slots=True)
class SyntaxMapping(_CachedSyntaxValue):
    """An ordered string-keyed record (a registered untyped AST dictionary)."""

    entries: tuple[tuple[str, SyntaxBuildValue], ...]

    def __post_init__(self) -> None:
        if type(self.entries) is not tuple:
            raise TypeError("syntax mapping requires an immutable tuple")
        for entry in self.entries:
            if type(entry) is not tuple or len(entry) != 2 or type(entry[0]) is not str:
                raise TypeError("syntax mapping entries are (str, value) pairs")
            _require_syntax_value(entry[1])

    __hash__ = _CachedSyntaxValue.__hash__


@dataclass(frozen=True, slots=True)
class SyntaxField(_CachedSyntaxHash):
    key: str
    value: SyntaxBuildValue | SelectorProductionResult

    def __post_init__(self) -> None:
        if type(self.key) is not str or not self.key:
            raise ValueError("syntax field key must be a non-empty string")
        vt = type(self.value)
        if vt in _SYNTAX_BUILD_VALUE_TYPES:
            return
        if isinstance(self.value, SelectorProductionResult):
            if vt is not SelectorProductionResult:
                raise TypeError("selector result must use the registered type")
            expected = _SELECTOR_FIELD_KINDS.get(self.key)
            if self.value.selector is not expected:
                raise ValueError("selector result does not match its syntax field")
            return
        _require_syntax_value(self.value)

    __hash__ = _CachedSyntaxHash.__hash__

    @staticmethod
    def _fast(key: str, value: "SyntaxBuildValue | SelectorProductionResult") -> "SyntaxField":
        obj = object.__new__(SyntaxField)
        _SF_SET_KEY(obj, key)
        _SF_SET_VAL(obj, value)
        return obj


_SF_SET_KEY = getattr(SyntaxField, "key").__set__
_SF_SET_VAL = getattr(SyntaxField, "value").__set__


@dataclass(frozen=True, slots=True)
class SyntaxNode(_CachedSyntaxValue):
    syntax_class: SourceSyntaxClass
    fields: tuple[SyntaxField, ...]
    source_tokens: tuple[SourceToken, ...] = ()
    projection_source_file: str = ""

    def __post_init__(self) -> None:
        if type(self.projection_source_file) is not str:
            raise TypeError("syntax projection source file must be text")
        if type(self.syntax_class) is not SourceSyntaxClass:
            raise TypeError("syntax node class must be a registered source syntax tag")
        flds = self.fields
        tokens = self.source_tokens
        if type(flds) is not tuple or type(tokens) is not tuple:
            raise TypeError("syntax node fields and tokens require immutable tuples")
        n_flds = len(flds)
        for field_item in flds:
            if type(field_item) is not SyntaxField:
                raise TypeError("syntax node contains an unregistered field record")
        if n_flds == 2:
            if flds[0].key == flds[1].key:
                raise ValueError("syntax node repeats a field")
        elif n_flds > 2:
            if len({field_item.key for field_item in flds}) != n_flds:
                raise ValueError("syntax node repeats a field")
        if tokens:
            for token in tokens:
                if type(token) is not SourceToken:
                    raise TypeError("syntax node contains an unregistered source token")

    __hash__ = _CachedSyntaxValue.__hash__

    @staticmethod
    def _fast(
        syntax_class: SourceSyntaxClass,
        fields: tuple[SyntaxField, ...],
        source_tokens: tuple[SourceToken, ...] = (),
        projection_source_file: str = "",
    ) -> "SyntaxNode":
        obj = object.__new__(SyntaxNode)
        _SN_SET_CLASS(obj, syntax_class)
        _SN_SET_FIELDS(obj, fields)
        _SN_SET_TOKENS(obj, source_tokens)
        _SN_SET_FILE(obj, projection_source_file)
        return obj


_SN_SET_CLASS = getattr(SyntaxNode, "syntax_class").__set__
_SN_SET_FIELDS = getattr(SyntaxNode, "fields").__set__
_SN_SET_TOKENS = getattr(SyntaxNode, "source_tokens").__set__
_SN_SET_FILE = getattr(SyntaxNode, "projection_source_file").__set__


@dataclass(frozen=True, slots=True)
class SyntaxArm(_CachedSyntaxHash):
    arm_id: SourceAlternativeID
    guard: GuardID
    value: SyntaxBuildValue
    diagnostic: SourceDiagnostic = NoSourceDiagnostic()

    def __post_init__(self) -> None:
        if type(self.arm_id) not in (SourceAlternativeID.__args__):
            raise TypeError("syntax arm requires a registered source alternative ID")
        if type(self.guard) is not GuardID:
            raise TypeError("syntax arm requires a GuardID")
        _require_syntax_value(self.value)
        if type(self.diagnostic) not in (NoSourceDiagnostic, SourceSyntaxDiagnostic):
            raise TypeError("syntax arm diagnostic must be a registered SourceDiagnostic")

    __hash__ = _CachedSyntaxHash.__hash__


@dataclass(frozen=True, slots=True)
class SyntaxChoice(_CachedSyntaxValue):
    continuation_key: tuple[str | int, ...]
    source_guard: GuardID
    alternatives: tuple[SyntaxArm, ...]

    def __post_init__(self) -> None:
        if type(self.continuation_key) is not tuple:
            raise TypeError("syntax choice continuation key must be an immutable scalar tuple")
        for part in self.continuation_key:
            if type(part) not in (str, int):
                raise TypeError("syntax choice continuation key must be an immutable scalar tuple")
        if type(self.source_guard) is not GuardID:
            raise TypeError("syntax choice requires a source GuardID")
        if type(self.alternatives) is not tuple:
            raise TypeError("syntax choice requires immutable registered arms")
        for arm in self.alternatives:
            if type(arm) is not SyntaxArm:
                raise TypeError("syntax choice requires immutable registered arms")
        if not self.alternatives:
            raise ValueError("syntax choice must retain at least one source arm")

    __hash__ = _CachedSyntaxValue.__hash__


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

    def __post_init__(self) -> None:
        if type(self.kind) is not TokenKind:
            raise TypeError("syntax token kind must be registered")
        if type(self.value) is not str or type(self.lexeme) is not str or type(self.source_file) is not str:
            raise TypeError("syntax token text and path must be strings")
        if type(self.line) is not int or type(self.col) is not int:
            raise TypeError("syntax token location must use integer coordinates")
        if type(self.source_slices) is not tuple:
            raise TypeError("syntax token source slices must be an immutable tuple")
        for item in self.source_slices:
            if type(item) is not SourceTokenSlice:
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

    def __hash__(self) -> int:
        return hash((
            SyntaxTokenValue,
            self.kind,
            self.value,
            self.lexeme,
            self.line,
            self.col,
            self.source_file,
            self.source_id,
            self.source_slices,
        ))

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

    def __post_init__(self) -> None:
        if type(self.token) is not SyntaxTokenValue:
            raise TypeError("source name requires a frozen lexical token")
        if self.token.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            raise ValueError("source name token is not an identifier spelling")

    def __hash__(self) -> int:
        return hash((SyntaxNameSyntax, self.token))


@dataclass(frozen=True, slots=True)
class NoKindSuffix(SyntaxValue):
    pass


@dataclass(frozen=True, slots=True)
class NumericKindSuffix(SyntaxValue):
    token: SyntaxTokenValue

    def __post_init__(self) -> None:
        if type(self.token) is not SyntaxTokenValue:
            raise TypeError("numeric kind suffix requires its source token")
        if self.token.kind not in (TokenKind.INTEGER_LIT, TokenKind.IDENTIFIER):
            raise ValueError("numeric kind suffix token has an invalid lexical category")

    def __hash__(self) -> int:
        return hash((NumericKindSuffix, self.token))


@dataclass(frozen=True, slots=True)
class NamedKindSuffix(SyntaxValue):
    name: SyntaxNameSyntax

    def __post_init__(self) -> None:
        if type(self.name) is not SyntaxNameSyntax:
            raise TypeError("named kind suffix requires source name syntax")

    def __hash__(self) -> int:
        return hash((NamedKindSuffix, self.name))


@dataclass(frozen=True, slots=True)
class NumericCharacterKindPrefix(SyntaxValue):
    token: SyntaxTokenValue

    def __post_init__(self) -> None:
        if type(self.token) is not SyntaxTokenValue:
            raise TypeError("numeric character kind prefix requires its source token")
        if self.token.kind is not TokenKind.INTEGER_LIT:
            raise ValueError("numeric character kind prefix must be an integer token")

    def __hash__(self) -> int:
        return hash((NumericCharacterKindPrefix, self.token))


@dataclass(frozen=True, slots=True)
class NamedCharacterKindPrefix(SyntaxValue):
    name: SyntaxNameSyntax

    def __post_init__(self) -> None:
        if type(self.name) is not SyntaxNameSyntax:
            raise TypeError("named character kind prefix requires source name syntax")

    def __hash__(self) -> int:
        return hash((NamedCharacterKindPrefix, self.name))


@dataclass(frozen=True, slots=True)
class ExpressionProductionResult(_CachedSyntaxValue):
    """Typed return value for expression productions, including explicit absence."""

    expression: "SyntaxBuildValue"

    def __post_init__(self) -> None:
        _require_syntax_value(self.expression)

    __hash__ = _CachedSyntaxValue.__hash__


@dataclass(frozen=True, slots=True)
class ActualArgumentProductionResult(_CachedSyntaxValue):
    """An actual expression plus its source keyword and parenthesized syntax."""

    expression: "SyntaxBuildValue"
    keyword: SyntaxNameSyntax | SyntaxAbsent
    parenthesized: bool
    by_val: SyntaxTokenValue | SyntaxAbsent = SyntaxAbsent()

    def __post_init__(self) -> None:
        _require_syntax_value(self.expression)
        if type(self.keyword) not in (SyntaxNameSyntax, SyntaxAbsent):
            raise TypeError("actual keyword must be source name syntax or explicit absence")
        if type(self.parenthesized) is not bool:
            raise TypeError("actual parenthesized marker must be a concrete boolean")
        if type(self.by_val) not in (SyntaxTokenValue, SyntaxAbsent):
            raise TypeError("actual by_val marker must be source token or explicit absence")

    __hash__ = _CachedSyntaxValue.__hash__


@dataclass(frozen=True, slots=True)
class SyntaxActualArgumentSequence(_CachedSyntaxValue):
    """Ordered actual-argument ports nested under a call syntax node."""

    items: tuple[ActualArgumentProductionResult, ...]

    def __post_init__(self) -> None:
        if type(self.items) is not tuple:
            raise TypeError("call actuals require an immutable typed argument tuple")
        for item in self.items:
            if type(item) is not ActualArgumentProductionResult:
                raise TypeError("call actuals require an immutable typed argument tuple")

    __hash__ = _CachedSyntaxValue.__hash__


class SelectorResultKind(Enum):
    TYPE_KIND = "type_kind"
    CHARACTER_LENGTH = "character_length"
    LENGTH_VALUE = "length_value"
    PAREN_LENGTH = "paren_length"
    STAR_LENGTH = "star_length"


_SELECTOR_FIELD_KINDS: dict[str, SelectorResultKind] = {
    "kind_selector": SelectorResultKind.TYPE_KIND,
    "length_selector": SelectorResultKind.CHARACTER_LENGTH,
    "return_kind_selector": SelectorResultKind.TYPE_KIND,
    "return_length_selector": SelectorResultKind.CHARACTER_LENGTH,
}


@dataclass(frozen=True, slots=True)
class SelectorProductionResult(_CachedSyntaxValue):
    """Source syntax returned by a kind or character-length selector."""

    selector: SelectorResultKind
    syntax: "SyntaxBuildValue"
    expression: "SyntaxBuildValue"

    def __post_init__(self) -> None:
        if type(self.selector) is not SelectorResultKind:
            raise TypeError("selector result requires a registered selector kind")
        _require_syntax_value(self.syntax)
        _require_syntax_value(self.expression)

    __hash__ = _CachedSyntaxValue.__hash__


@dataclass(frozen=True, slots=True)
class SyntaxMissingTypeParameterValue(SyntaxValue):
    """A missing value diagnosed at the following punctuation without consuming it."""

    following: SyntaxTokenValue

    def __post_init__(self) -> None:
        if type(self.following) is not SyntaxTokenValue or self.following.value not in (")", ","):
            raise ValueError("missing type parameter must identify its following delimiter")

    def __hash__(self) -> int:
        return hash((SyntaxMissingTypeParameterValue, self.following))


@dataclass(frozen=True, slots=True)
class SyntaxTypeParameterKeyword(SyntaxValue):
    """A type parameter's written keyword and its equals token."""

    name: SyntaxNameSyntax
    equals: SyntaxTokenValue

    def __post_init__(self) -> None:
        if type(self.name) is not SyntaxNameSyntax:
            raise TypeError("type parameter keyword requires source name syntax")
        if type(self.equals) is not SyntaxTokenValue or self.equals.value != "=":
            raise ValueError("type parameter keyword requires its equals token")

    def __hash__(self) -> int:
        return hash((SyntaxTypeParameterKeyword, self.name, self.equals))


@dataclass(frozen=True, slots=True)
class SyntaxTypeParameter(_CachedSyntaxValue):
    """An ordered type parameter with an optional guarded keyword clause."""

    keyword_clause: SyntaxTypeParameterKeyword | SyntaxAbsent | SyntaxChoice
    value: "SyntaxBuildValue"

    def __post_init__(self) -> None:
        if type(self.keyword_clause) not in (
                SyntaxTypeParameterKeyword, SyntaxAbsent, SyntaxChoice):
            raise TypeError("type parameter keyword clause requires typed syntax")
        _require_syntax_value(self.value)

    __hash__ = _CachedSyntaxValue.__hash__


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

    def __post_init__(self) -> None:
        if type(self.kind) is not BoundaryKind:
            raise TypeError("boundary marker requires a registered BoundaryKind")
        if type(self.keyword_tokens) is not tuple:
            raise TypeError("boundary keyword_tokens must retain typed source tokens")
        for tok in self.keyword_tokens:
            if type(tok) is not SyntaxTokenValue:
                raise TypeError("boundary keyword_tokens must retain typed source tokens")
        if type(self.construct_name) not in (SyntaxNameSyntax, SyntaxAbsent):
            raise TypeError("boundary construct_name requires a typed name or absence")
        if self.label is not None and type(self.label) is not int:
            raise TypeError("boundary label must be an integer or None")

    def __hash__(self) -> int:
        return hash((SyntaxBoundary, self.kind, self.keyword_tokens,
                     self.construct_name, self.label))


class StatementResultKind(Enum):
    NO_STATEMENT = "NoStatement"
    ONE_STATEMENT = "OneStatement"
    STATEMENT_SEGMENT = "StatementSegment"
    BOUNDARY = "Boundary"


@dataclass(frozen=True, slots=True)
class StatementProductionResult(_CachedSyntaxHash):
    """Typed return payload of statement and construct productions."""

    kind: StatementResultKind
    value: "SyntaxBuildValue"
    diagnostic: SourceDiagnostic = NoSourceDiagnostic()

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

    __hash__ = _CachedSyntaxHash.__hash__


def _iterative_syntax_hash(root: object) -> int:
    """Compute a non-recursive structural hash over nested syntax values."""
    work: list[tuple[object, bool]] = [(root, False)]
    hashes: list[int] = []
    while work:
        cur, expanded = work.pop()
        ctype = type(cur)
        if not expanded:
            if ctype is tuple:
                items = cast(tuple[object, ...], cur)
                if not items:
                    hashes.append(hash(()))
                    continue
                work.append((len(items), True))
                for item in reversed(items):
                    work.append((item, False))
                continue
            cached = getattr(cur, "_structural_hash", None)
            if cached is not None:
                hashes.append(cached)
                continue
            if ctype is SyntaxNode:
                work.append((cur, True))
                work.append((cur.fields, False))  # type: ignore[attr-defined]
                continue
            if ctype is SyntaxField:
                work.append((cur, True))
                work.append((cur.value, False))  # type: ignore[attr-defined]
                continue
            if ctype is SyntaxSequence:
                work.append((cur, True))
                work.append((cur.items, False))  # type: ignore[attr-defined]
                continue
            if ctype is SyntaxMapping:
                work.append((cur, True))
                work.append((cur.entries, False))  # type: ignore[attr-defined]
                continue
            if ctype is SyntaxArm:
                work.append((cur, True))
                work.append((cur.value, False))  # type: ignore[attr-defined]
                continue
            if ctype is SyntaxChoice:
                work.append((cur, True))
                work.append((cur.alternatives, False))  # type: ignore[attr-defined]
                continue
            if ctype is ExpressionProductionResult:
                work.append((cur, True))
                work.append((cur.expression, False))  # type: ignore[attr-defined]
                continue
            if ctype is ActualArgumentProductionResult:
                work.append((cur, True))
                work.append((cur.expression, False))  # type: ignore[attr-defined]
                continue
            if ctype is SyntaxActualArgumentSequence:
                work.append((cur, True))
                work.append((cur.items, False))  # type: ignore[attr-defined]
                continue
            if ctype is SelectorProductionResult:
                work.append((cur, True))
                work.append((cur.expression, False))  # type: ignore[attr-defined]
                work.append((cur.syntax, False))  # type: ignore[attr-defined]
                continue
            if ctype is SyntaxTypeParameter:
                work.append((cur, True))
                work.append((cur.value, False))  # type: ignore[attr-defined]
                work.append((cur.keyword_clause, False))  # type: ignore[attr-defined]
                continue
            if ctype is StatementProductionResult:
                work.append((cur, True))
                work.append((cur.value, False))  # type: ignore[attr-defined]
                continue
            hashes.append(hash(cur))
            continue
        if ctype is int:
            n = cur  # type: ignore[assignment]
            h_tuple = hash(tuple(hashes[-n:]))  # type: ignore[operator]
            del hashes[-n:]  # type: ignore[operator]
            hashes.append(h_tuple)
            continue
        if ctype is SyntaxNode:
            h_fields = hashes.pop()
            tokens = cur.source_tokens  # type: ignore[attr-defined]
            h_val = hash((
                SyntaxNode,
                cur.syntax_class,  # type: ignore[attr-defined]
                h_fields,
                len(tokens),
                tokens[0] if tokens else None,
                tokens[-1] if tokens else None,
                cur.projection_source_file,  # type: ignore[attr-defined]
            ))
        elif ctype is SyntaxField:
            h_val = hash((SyntaxField, cur.key, hashes.pop()))  # type: ignore[attr-defined]
        elif ctype is SyntaxSequence:
            h_val = hash((SyntaxSequence, hashes.pop()))
        elif ctype is SyntaxMapping:
            h_val = hash((SyntaxMapping, hashes.pop()))
        elif ctype is SyntaxArm:
            h_inner = hashes.pop()
            h_val = hash((SyntaxArm, cur.arm_id, cur.guard, h_inner, cur.diagnostic))  # type: ignore[attr-defined]
        elif ctype is SyntaxChoice:
            h_alts = hashes.pop()
            h_val = hash((SyntaxChoice, cur.continuation_key, cur.source_guard, h_alts))  # type: ignore[attr-defined]
        elif ctype is ExpressionProductionResult:
            h_val = hash((ExpressionProductionResult, hashes.pop()))
        elif ctype is ActualArgumentProductionResult:
            h_expr = hashes.pop()
            h_val = hash((
                ActualArgumentProductionResult,
                h_expr,
                cur.keyword,  # type: ignore[attr-defined]
                cur.parenthesized,  # type: ignore[attr-defined]
                cur.by_val,  # type: ignore[attr-defined]
            ))
        elif ctype is SyntaxActualArgumentSequence:
            h_val = hash((SyntaxActualArgumentSequence, hashes.pop()))
        elif ctype is SelectorProductionResult:
            h_expr = hashes.pop()
            h_syntax = hashes.pop()
            h_val = hash((SelectorProductionResult, cur.selector, h_syntax, h_expr))  # type: ignore[attr-defined]
        elif ctype is SyntaxTypeParameter:
            h_tp_val = hashes.pop()
            h_kw = hashes.pop()
            h_val = hash((SyntaxTypeParameter, h_kw, h_tp_val))
        elif ctype is StatementProductionResult:
            h_stmt_val = hashes.pop()
            h_val = hash((StatementProductionResult, cur.kind, h_stmt_val, cur.diagnostic))  # type: ignore[attr-defined]
        else:
            raise AssertionError(f"unexpected syntax hash node type: {ctype!r}")
        object.__setattr__(cur, "_structural_hash", h_val)
        hashes.append(h_val)
    return hashes[0]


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


_SYNTAX_BUILD_VALUE_TYPES = frozenset((
    SyntaxAbsent, SyntaxScalar, SyntaxSequence, SyntaxMapping, SyntaxNode, SyntaxChoice,
    SyntaxTokenValue, SyntaxNameSyntax, NoKindSuffix, NumericKindSuffix,
    NamedKindSuffix, NumericCharacterKindPrefix, NamedCharacterKindPrefix,
    SyntaxActualArgumentSequence, SyntaxTypeParameterKeyword, SyntaxTypeParameter,
    SyntaxMissingTypeParameterValue, SyntaxBoundary,
))


def _require_syntax_value(value: SyntaxBuildValue) -> None:
    if type(value) not in _SYNTAX_BUILD_VALUE_TYPES:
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
