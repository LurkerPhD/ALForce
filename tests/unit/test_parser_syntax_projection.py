"""One-way projection of immutable production values to ordinary ASTs."""

import pytest

from src.ast_nodes import BinaryOp, Declaration, Identifier, Literal
from src.hir.semantic_values import ExpansionID, FileID, GuardID, OriginID, SourceSpan
from src.hir.source_model import ArmID, SourceSyntaxClass
from src.lexer.lexer import TokenKind
from src.parser.production_values import (
    ActualArgumentProductionResult,
    ExpressionProductionResult,
    NamedKindSuffix,
    NumericCharacterKindPrefix,
    SyntaxArm,
    SyntaxChoice,
    SyntaxField,
    SyntaxNameSyntax,
    SyntaxNode,
    SyntaxScalar,
    SyntaxTokenValue,
    SelectorProductionResult,
    SelectorResultKind,
    SyntaxAbsent,
)
from src.parser.syntax_projection import (
    SyntaxProjectionError,
    project_production_result,
    project_syntax,
)


def _token(kind: TokenKind, value: str) -> SyntaxTokenValue:
    return SyntaxTokenValue(kind, value, value, 1, 1, "projection.f90", None, ())


def test_projector_builds_expression_ast_and_preserves_named_kind_syntax() -> None:
    kind_name = SyntaxNameSyntax(_token(TokenKind.IDENTIFIER, "WP"))
    literal = SyntaxNode(SourceSyntaxClass.LITERAL, (
        SyntaxField("value", SyntaxScalar("2.0")),
        SyntaxField("lit_type", SyntaxScalar("REAL")),
        SyntaxField("kind_syntax", NamedKindSuffix(kind_name)),
    ))
    identifier = SyntaxNode(SourceSyntaxClass.IDENTIFIER, (
        SyntaxField("name", SyntaxNameSyntax(_token(TokenKind.IDENTIFIER, "x"))),
    ))
    expression = SyntaxNode(SourceSyntaxClass.BINARYOP, (
        SyntaxField("op", _token(TokenKind.OPERATOR, "+")),
        SyntaxField("left", literal),
        SyntaxField("right", identifier),
    ))

    projected = project_syntax(expression)

    assert isinstance(projected, BinaryOp)
    assert projected.op == "+"
    assert isinstance(projected.left, Literal)
    assert projected.left.kind == 0
    assert projected.left.kind_name == "wp"
    assert isinstance(projected.right, Identifier)
    assert projected.right.name == "x"


def test_projector_maps_numeric_character_kind_prefix() -> None:
    literal = SyntaxNode(SourceSyntaxClass.LITERAL, (
        SyntaxField("value", SyntaxScalar("text")),
        SyntaxField("lit_type", SyntaxScalar("CHARACTER")),
        SyntaxField(
            "character_kind_prefix",
            NumericCharacterKindPrefix(_token(TokenKind.INTEGER_LIT, "8"))),
    ))

    projected = project_syntax(literal)

    assert isinstance(projected, Literal)
    assert projected.value == "text"
    assert projected.lit_type == "CHARACTER"
    assert projected.kind == 8
    assert projected.kind_name == ""


def test_projector_builds_array_constructor_type_spec_declaration() -> None:
    type_spec = SyntaxNode(SourceSyntaxClass.DECLARATION, (
        SyntaxField("var_type", SyntaxScalar("CHARACTER")),
        SyntaxField("kind_name", SyntaxScalar("ck")),
        SyntaxField("length", SyntaxScalar(12)),
        SyntaxField("length_specified", SyntaxScalar(True)),
        SyntaxField("source_file", SyntaxScalar("projection.f90")),
    ))

    projected = project_syntax(type_spec)

    assert isinstance(projected, Declaration)
    assert projected.var_type == "CHARACTER"
    assert projected.kind_name == "ck"
    assert projected.length == 12
    assert projected.length_specified
    assert projected.source_file == "projection.f90"


def test_projector_requires_guarded_syntax_to_be_split() -> None:
    origin = OriginID(
        FileID(("file", "projection.f90")),
        SourceSpan(1, 1, 1, 2),
        ExpansionID(None, ("root",), 0),
    )
    guard = GuardID(("true",))
    guarded = SyntaxChoice(("expression",), guard, (
        SyntaxArm(ArmID(origin, 0), guard, SyntaxScalar(1)),
    ))

    with pytest.raises(SyntaxProjectionError, match="must be split"):
        project_syntax(guarded)


def test_projector_rejects_conflicting_literal_kind_sites() -> None:
    literal = SyntaxNode(SourceSyntaxClass.LITERAL, (
        SyntaxField("value", SyntaxScalar("1")),
        SyntaxField("lit_type", SyntaxScalar("INTEGER")),
        SyntaxField("kind_syntax", NamedKindSuffix(
            SyntaxNameSyntax(_token(TokenKind.IDENTIFIER, "wp")))),
        SyntaxField("character_kind_prefix", NumericCharacterKindPrefix(
            _token(TokenKind.INTEGER_LIT, "4"))),
    ))

    with pytest.raises(SyntaxProjectionError, match="both a kind suffix and prefix"):
        project_syntax(literal)


def test_projector_handles_typed_production_return_records() -> None:
    keyword = SyntaxNameSyntax(_token(TokenKind.IDENTIFIER, "Count"))

    assert project_production_result(
        ExpressionProductionResult(SyntaxScalar(3))) == 3
    assert project_production_result(ActualArgumentProductionResult(
        SyntaxScalar(4), keyword, True)) == (4, "Count", True)
    assert project_production_result(SelectorProductionResult(
        SelectorResultKind.TYPE_KIND,
        SyntaxScalar("INTEGER"),
        SyntaxAbsent(),
    )) == ("INTEGER", None)
