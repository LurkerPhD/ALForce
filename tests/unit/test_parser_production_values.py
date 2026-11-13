"""Contracts for immutable parser production values."""

import pytest

from src.hir.semantic_values import GuardID
from src.hir.source_model import SourceSyntaxClass
from src.parser.production_values import (
    SyntaxChoice,
    SyntaxField,
    SyntaxNode,
    SyntaxScalar,
    SyntaxSequence,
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
