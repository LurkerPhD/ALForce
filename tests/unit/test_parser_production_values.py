"""Contracts for immutable parser production values."""

import pytest

from alforce.hir.semantic_values import GuardID
from alforce.hir.source_model import SourceSyntaxClass
from alforce.lexer.lexer import FortranLexer
from alforce.parser.production_cursor import AstOnlyTokenInput, ProductionCursor
from alforce.parser.production_values import (
    ActualArgumentProductionResult,
    ExpressionProductionResult,
    NamedKindSuffix,
    NoKindSuffix,
    SelectorProductionResult,
    SelectorResultKind,
    SyntaxAbsent,
    SyntaxChoice,
    SyntaxField,
    SyntaxNameSyntax,
    SyntaxNode,
    SyntaxScalar,
    SyntaxSequence,
    SyntaxTokenValue,
)


def test_syntax_values_reject_implicit_truthiness() -> None:
    with pytest.raises(TypeError, match="explicit control demand"):
        bool(SyntaxScalar(False))


def test_syntax_sequence_requires_registered_immutable_children() -> None:
    with pytest.raises(TypeError, match="immutable tuple"):
        SyntaxSequence([])  # type: ignore[arg-type]


def test_syntax_node_rejects_duplicate_fields() -> None:
    field = SyntaxField("value", SyntaxScalar("x"))
    with pytest.raises(ValueError, match="repeats a field"):
        SyntaxNode(SourceSyntaxClass.GENERIC, (field, field))


def test_syntax_choice_rejects_empty_source_domain() -> None:
    with pytest.raises(ValueError, match="at least one source arm"):
        SyntaxChoice(("expression",), GuardID(("true",)), ())


def test_named_kind_syntax_freezes_lexeme_without_parameter_folding() -> None:
    lexer_token = FortranLexer("wp", free_format=True).tokenize()[0]
    read_token = ProductionCursor(AstOnlyTokenInput((lexer_token,), "kind.f90")).peek()
    assert read_token is not None
    token_value = SyntaxTokenValue.from_read_token(read_token)
    name = SyntaxNameSyntax(token_value)
    kind = NamedKindSuffix(name)

    lexer_token.value = "changed"

    assert name.token.value.lower() == "wp"
    assert isinstance(kind, NamedKindSuffix)
    assert isinstance(NoKindSuffix(), NoKindSuffix)


def test_production_results_are_typed_immutable_ports() -> None:
    expression = ExpressionProductionResult(SyntaxAbsent())
    actual = ActualArgumentProductionResult(
        SyntaxScalar(3), SyntaxAbsent(), False)
    selector = SelectorProductionResult(
        SelectorResultKind.TYPE_KIND, NoKindSuffix(), SyntaxAbsent())

    for result in (expression, actual, selector):
        with pytest.raises(TypeError, match="explicit control demand"):
            bool(result)

    with pytest.raises((AttributeError, TypeError)):
        actual.parenthesized = True  # type: ignore[misc]


def test_actual_argument_port_rejects_non_name_keyword_and_coerced_bool() -> None:
    with pytest.raises(TypeError, match="source name syntax"):
        ActualArgumentProductionResult(SyntaxScalar(1), SyntaxScalar("x"), False)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="concrete boolean"):
        ActualArgumentProductionResult(SyntaxScalar(1), SyntaxAbsent(), 0)  # type: ignore[arg-type]
