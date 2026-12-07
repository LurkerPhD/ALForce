"""One-way projection of immutable production values to ordinary ASTs."""

import pytest

from alforce.ast_nodes import Assignment, BinaryOp, Deallocate, Declaration, Identifier, Literal, PointerAssignment
from alforce.hir.semantic_values import ExpansionID, FileID, GuardID, OriginID, SourceSpan
from alforce.hir.guards import GuardArena
from alforce.hir.source_event_builder import build_source_event_file, token_dag_from_source_file
from alforce.hir.source_model import ArmID, SourceSyntaxClass, SourceToken
from alforce.lexer.lexer import TokenKind
from alforce.parser.production_values import (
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
    SyntaxSequence,
    SyntaxActualArgumentSequence,
    SyntaxTokenValue,
    SelectorProductionResult,
    SelectorResultKind,
    StatementProductionResult,
    StatementResultKind,
    SyntaxAbsent,
)
from alforce.parser.syntax_projection import (
    SyntaxProjectionError,
    project_guarded_syntax,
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


def _source_tokens(text, path):
    dag = token_dag_from_source_file(build_source_event_file(text, path))
    return {token.spelling: token for token in dag.items if type(token) is SourceToken}


def _node(syntax_class, token, **fields):
    return SyntaxNode(
        syntax_class,
        tuple(SyntaxField(name, value) for name, value in fields.items()),
        (token,),
    )


def _indexed_name(token, index):
    argument = ActualArgumentProductionResult(SyntaxScalar(index), SyntaxAbsent(), False)
    return _node(SourceSyntaxClass.ARRAYREF, token,
                 name=SyntaxScalar(token.spelling), indices=SyntaxActualArgumentSequence((argument,)))


def _unexpected_choice(*args):
    pytest.fail(f"concrete syntax produced a guarded choice: {args}")


@pytest.mark.parametrize("record_expr_slots", [False, True])
def test_assignment_projection_preserves_spans_and_records_only_rhs_indices(record_expr_slots):
    path = "projection.f90"
    tokens = _source_tokens("! header\n  lhs(1)=rhs(2)\n", path)
    lhs = _indexed_name(tokens["lhs"], 1)
    rhs = _indexed_name(tokens["rhs"], 2)
    assignment = _node(SourceSyntaxClass.ASSIGNMENT, tokens["lhs"],
                       target=lhs, value=rhs, is_assign_stmt=SyntaxScalar(False), label=SyntaxScalar(40))
    guard = GuardArena().true()
    slots = []

    projected = project_guarded_syntax(
        assignment, choice_factory=_unexpected_choice, source_file=path,
        slot_sink=lambda *args: slots.append(args), active_guard=guard,
        record_expr_slots=record_expr_slots,
    )

    assert isinstance(projected, Assignment)
    assert (projected.source_file, projected.line, projected.col, projected.label) == (path, 2, 3, 40)
    assert (projected.target.name, projected.target.indices, projected.target.col) == ("lhs", [1], 3)
    assert (projected.value.name, projected.value.indices, projected.value.col) == ("rhs", [2], 10)
    if record_expr_slots:
        slot, = slots
        assert slot == ("expr_list", [2], rhs.fields[1].value, guard, (), projected.value, "indices")
        assert slot[1] is projected.value.indices
    else:
        assert slots == []


@pytest.mark.parametrize("record_expr_slots", [False, True])
def test_pointer_and_deallocate_projection_preserve_designators(record_expr_slots):
    path = "storage-projection.f90"
    tokens = _source_tokens("  p => q\n  deallocate(buffer, stat=code)\n", path)
    pointer = _node(SourceSyntaxClass.IDENTIFIER, tokens["p"], name=SyntaxScalar("p"))
    pointee = _node(SourceSyntaxClass.IDENTIFIER, tokens["q"], name=SyntaxScalar("q"))
    association = _node(SourceSyntaxClass.POINTERASSIGNMENT, tokens["p"],
                        target=pointer, value=pointee)
    buffer = _node(SourceSyntaxClass.IDENTIFIER, tokens["buffer"], name=SyntaxScalar("buffer"))
    deallocation = _node(SourceSyntaxClass.DEALLOCATE, tokens["deallocate"],
                         allocations=SyntaxSequence((SyntaxSequence((
                             SyntaxScalar("buffer"), SyntaxSequence(()), buffer,
                         )),)), stat_var=SyntaxScalar("code"))

    projected_association, projected_deallocation = project_guarded_syntax(
        SyntaxSequence((association, deallocation)),
        choice_factory=_unexpected_choice, source_file=path, record_expr_slots=record_expr_slots,
    )

    assert isinstance(projected_association, PointerAssignment)
    assert (projected_association.target.name, projected_association.value.name) == ("p", "q")
    assert isinstance(projected_deallocation, Deallocate)
    assert projected_deallocation.stat_var == "code"
    allocation, = projected_deallocation.allocations
    assert set(allocation) == {"name", "shape", "target"}
    assert allocation["name"] == allocation["target"].name == "buffer"
    assert allocation["shape"] == []
    assert (projected_deallocation.source_file, projected_deallocation.line, projected_deallocation.col) == (
        path, 2, 3,
    )


@pytest.mark.parametrize(
    "fields,message",
    [
        (("member", "target", "indices", "keyword_args"), "fields differ from its closed schema"),
        (("target", "member", "indices", "keyword_args", "parenthesized"),
         "parenthesized marker must be true"),
    ],
)
def test_member_array_projection_rejects_malformed_syntax(fields, message):
    values = {
        "target": SyntaxNode(SourceSyntaxClass.IDENTIFIER, (SyntaxField("name", SyntaxScalar("obj")),)),
        "member": SyntaxScalar("items"),
        "indices": SyntaxSequence((SyntaxScalar(1),)),
        "keyword_args": SyntaxSequence(()),
        "parenthesized": SyntaxScalar(False),
    }
    node = SyntaxNode(SourceSyntaxClass.MEMBERARRAYREF, tuple(SyntaxField(name, values[name]) for name in fields))

    with pytest.raises(SyntaxProjectionError, match=message):
        project_syntax(node)


def test_statement_projection_distinguishes_a_segment_and_an_empty_return():
    segment = StatementProductionResult(StatementResultKind.STATEMENT_SEGMENT, SyntaxSequence((
        SyntaxNode(SourceSyntaxClass.ASTNODE, (SyntaxField("node_type", SyntaxScalar("CONTINUE")),)),
        SyntaxNode(SourceSyntaxClass.ASTNODE, (SyntaxField("node_type", SyntaxScalar("RETURN")),)),
    )))
    empty = StatementProductionResult(StatementResultKind.NO_STATEMENT, SyntaxAbsent())

    projected = project_guarded_syntax(segment, choice_factory=_unexpected_choice)

    assert isinstance(projected, tuple)
    assert tuple(stmt.node_type.name for stmt in projected) == ("CONTINUE", "RETURN")
    assert project_guarded_syntax(empty, choice_factory=_unexpected_choice) == ()
