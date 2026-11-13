"""Immutable source syntax values shared by ordinary and guarded productions.

These records are parser working values, not semantic facts or AST adapters.
Only the concrete output projector may construct mutable legacy AST objects.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TypeAlias

from src.hir.source_model import SourceAlternativeID, SourceSyntaxClass, SourceToken
from src.hir.semantic_values import GuardID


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

    def __post_init__(self) -> None:
        if type(self.items) is not tuple:
            raise TypeError("syntax sequence requires an immutable tuple")
        for item in self.items:
            _require_syntax_value(item)


@dataclass(frozen=True, slots=True)
class SyntaxField:
    key: str
    value: SyntaxBuildValue

    def __post_init__(self) -> None:
        if type(self.key) is not str or not self.key:
            raise ValueError("syntax field key must be a non-empty string")
        _require_syntax_value(self.value)


@dataclass(frozen=True, slots=True)
class SyntaxNode(SyntaxValue):
    syntax_class: SourceSyntaxClass
    fields: tuple[SyntaxField, ...]
    source_tokens: tuple[SourceToken, ...] = ()

    def __post_init__(self) -> None:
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


@dataclass(frozen=True, slots=True)
class SyntaxArm:
    arm_id: SourceAlternativeID
    guard: GuardID
    value: SyntaxBuildValue

    def __post_init__(self) -> None:
        if type(self.arm_id) not in (SourceAlternativeID.__args__):
            raise TypeError("syntax arm requires a registered source alternative ID")
        if type(self.guard) is not GuardID:
            raise TypeError("syntax arm requires a GuardID")
        _require_syntax_value(self.value)


@dataclass(frozen=True, slots=True)
class SyntaxChoice(SyntaxValue):
    continuation_key: tuple[str | int, ...]
    source_guard: GuardID
    alternatives: tuple[SyntaxArm, ...]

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


SyntaxBuildValue: TypeAlias = (
    SyntaxAbsent | SyntaxScalar | SyntaxSequence | SyntaxNode | SyntaxChoice
)


def _require_syntax_value(value: SyntaxBuildValue) -> None:
    if type(value) not in (SyntaxAbsent, SyntaxScalar, SyntaxSequence, SyntaxNode, SyntaxChoice):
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


def syntax_field(node: SyntaxNode, key: str) -> SyntaxBuildValue:
    """Read a registered concrete node field without changing the node."""
    for field in node.fields:
        if field.key == key:
            return field.value
    raise ValueError(f"{node.syntax_class.value} has no syntax field {key!r}")


def replace_syntax_field(node: SyntaxNode, key: str, value: SyntaxBuildValue) -> SyntaxNode:
    """A source-specific functional write; callers retain immutable prefixes."""
    if not any(field.key == key for field in node.fields):
        raise ValueError(f"{node.syntax_class.value} has no syntax field {key!r}")
    return SyntaxNode(node.syntax_class, tuple(
        SyntaxField(field.key, value if field.key == key else field.value)
        for field in node.fields), node.source_tokens)
