"""Shared token cursor contracts used by the recursive parser surface."""

from dataclasses import replace

import pytest

from alforce.lexer.lexer import FortranLexer, TokenKind
from alforce.parser.parser import FortranParser
from alforce.parser.production_cursor import (
    BranchCursor,
    CanonicalTokenAlternative,
    CanonicalTokenChoice,
    AstOnlyTokenInput,
    CanonicalLexicalToken,
    CanonicalSourceInput,
    CursorReturn,
    ProductionCursor,
    ReadToken,
    SourceArmPathEntry,
    SourceTokenSlice,
)
from alforce.hir.source_event_builder import (
    build_source_event_file,
    token_dag_from_source_file,
)
from alforce.hir.semantic_values import SourceID
from alforce.hir.source_model import SourceToken
from alforce.parser.source_cursor_adapter import build_canonical_source_input


def test_ast_only_cursor_reads_without_canonical_provenance() -> None:
    tokens = tuple(FortranLexer("a + 1", free_format=True).tokenize())
    cursor = ProductionCursor(AstOnlyTokenInput(tokens, "expr.f90"))

    item = cursor.peek()

    assert isinstance(item, ReadToken)
    assert item.token.value.lower() == "a"
    assert item.source_id is None
    assert item.source_slices == ()


def test_cursor_advance_and_fork_keep_independent_positions() -> None:
    tokens = tuple(FortranLexer("a + b", free_format=True).tokenize())
    original = ProductionCursor(AstOnlyTokenInput(tokens, "expr.f90"))
    first, after_first = original.advance()
    second, after_second = after_first.advance()

    assert isinstance(first, ReadToken) and first.token.value.lower() == "a"
    assert isinstance(second, ReadToken) and second.token.value == "+"
    assert original.position == 0
    assert after_first.position == 1
    assert after_second.position == 2
    assert after_first.fork(0).position == 0


def test_ast_only_cursor_observes_parser_token_stream_rewrites() -> None:
    tokens = FortranLexer("a + b", free_format=True).tokenize()
    parser = FortranParser(tokens, "expr.f90")
    inserted = FortranLexer("x", free_format=True).tokenize()[0]

    parser.tokens.insert(0, inserted)

    assert parser.peek() is inserted


def test_fortran_parser_position_is_backed_by_the_shared_cursor() -> None:
    tokens = FortranLexer("a + b", free_format=True).tokenize()
    parser = FortranParser(tokens, "expr.f90")

    assert parser.peek().value.lower() == "a"
    parser.advance()

    assert parser.pos == 1
    assert parser.peek().value == "+"


def test_canonical_cursor_keeps_exact_original_source_token_slices() -> None:
    path = "/src/cursor.F90"
    dag = token_dag_from_source_file(build_source_event_file("x=1\n", path))
    source_tokens = [item for item in dag.items if type(item) is SourceToken]
    lexed = FortranLexer("x=1\n", path, free_format=True).tokenize()
    canonical_items = []
    source_index = 0
    for token in lexed:
        if token.kind.name == "EOF":
            lexical = CanonicalLexicalToken(
                token.kind, token.value, token.line, token.col, token.source_file)
            canonical_items.append(ReadToken(lexical, "", (), dag.source_id))
            continue
        source_token = source_tokens[source_index]
        source_index += 1
        lexeme = source_token.spelling
        lexical = CanonicalLexicalToken(
            token.kind, token.value, token.line, token.col, token.source_file)
        canonical_items.append(ReadToken(
            lexical, lexeme,
            (SourceTokenSlice(source_token, 0, len(source_token.spelling)),),
            dag.source_id))

    source_input = CanonicalSourceInput(
        dag, dag.items, tuple(canonical_items))
    first = ProductionCursor(source_input).peek()

    assert isinstance(first, ReadToken)
    assert first.is_canonical
    assert first.value.lower() == "x"
    assert first.source_slices[0].token is source_tokens[0]


def test_canonical_cursor_exposes_source_choice_without_selecting_an_arm() -> None:
    path = "/src/cursor-choice.F90"
    dag = token_dag_from_source_file(build_source_event_file(
        "#if A\nx=1\n#else\nx=2\n#endif\nafter=3\n", path))
    choice = next(item for item in dag.items if hasattr(item, "alternatives"))
    alternatives = []
    for source_arm in choice.alternatives:
        arm_items = []
        for source_token in source_arm.items:
            assert type(source_token) is SourceToken
            token = FortranLexer(
                source_token.spelling, path, free_format=True).tokenize()[0]
            lexical = CanonicalLexicalToken(
                token.kind, token.value, token.line, token.col, token.source_file)
            arm_items.append(ReadToken(
                lexical, source_token.spelling,
                (SourceTokenSlice(source_token, 0, len(source_token.spelling)),),
                dag.source_id))
        arm_input = CanonicalSourceInput(
            dag, source_arm.items, tuple(arm_items),
            (SourceArmPathEntry(source_arm.arm_id, source_arm.guard),))
        alternatives.append(CanonicalTokenAlternative(
            source_arm.arm_id, source_arm.guard, arm_input))
    source_choice = CanonicalTokenChoice(choice, tuple(alternatives))
    suffix_token = next(item for item in dag.items if type(item) is SourceToken)
    suffix_lexed = FortranLexer(
        suffix_token.spelling, path, free_format=True).tokenize()[0]
    suffix_read = ReadToken(
        CanonicalLexicalToken(
            suffix_lexed.kind, suffix_lexed.value, suffix_lexed.line,
            suffix_lexed.col, suffix_lexed.source_file),
        suffix_token.spelling,
        (SourceTokenSlice(suffix_token, 0, len(suffix_token.spelling)),),
        dag.source_id,
    )
    source_input = CanonicalSourceInput(
        dag, dag.items, (source_choice, suffix_read))

    item, next_cursor = ProductionCursor(source_input).advance()

    assert isinstance(item, CanonicalTokenChoice)
    assert tuple(arm.arm_id for arm in item.alternatives) == tuple(
        arm.arm_id for arm in choice.alternatives)
    assert next_cursor.peek() == suffix_read


def test_branch_cursor_returns_to_shared_suffix_after_each_source_arm() -> None:
    path = "/src/cursor-choice.F90"
    dag = token_dag_from_source_file(build_source_event_file(
        "#if A\nx=1\n#else\nx=2\n#endif\nafter=3\n", path))
    choice = next(item for item in dag.items if hasattr(item, "alternatives"))
    alternatives = []
    for source_arm in choice.alternatives:
        arm_items = []
        for source_token in source_arm.items:
            token = FortranLexer(
                source_token.spelling, path, free_format=True).tokenize()[0]
            lexical = CanonicalLexicalToken(
                token.kind, token.value, token.line, token.col, token.source_file)
            arm_items.append(ReadToken(
                lexical, source_token.spelling,
                (SourceTokenSlice(source_token, 0, len(source_token.spelling)),),
                dag.source_id))
        arm_input = CanonicalSourceInput(
            dag, source_arm.items, tuple(arm_items),
            (SourceArmPathEntry(source_arm.arm_id, source_arm.guard),))
        alternatives.append(CanonicalTokenAlternative(
            source_arm.arm_id, source_arm.guard, arm_input))
    source_choice = CanonicalTokenChoice(choice, tuple(alternatives))
    suffix_token = dag.items[1]
    suffix_lexed = FortranLexer(
        suffix_token.spelling, path, free_format=True).tokenize()[0]
    suffix = ReadToken(
        CanonicalLexicalToken(
            suffix_lexed.kind, suffix_lexed.value,
            suffix_lexed.line, suffix_lexed.col, suffix_lexed.source_file),
        suffix_token.spelling,
        (SourceTokenSlice(suffix_token, 0, len(suffix_token.spelling)),),
        dag.source_id)
    root = CanonicalSourceInput(dag, dag.items, (source_choice, suffix))
    branch = BranchCursor(ProductionCursor(root))

    selected = branch.select(source_choice.alternatives[0])
    branch_values = []
    for _ in source_choice.alternatives[0].input.items:
        item, selected = selected.advance()
        assert isinstance(item, ReadToken)
        branch_values.append(item.value)

    suffix_item, after_suffix = selected.advance()

    assert branch_values[:3] == ["x", "=", "1"]
    assert isinstance(suffix_item, ReadToken)
    assert suffix_item.value.lower() == "after"
    assert after_suffix.peek() is None


def test_branch_cursor_unwinds_deep_return_chain_iteratively() -> None:
    cursor = ProductionCursor(AstOnlyTokenInput((), "deep.f90"))
    returns = None
    for _ in range(1200):
        returns = CursorReturn(cursor, returns)
    branch = BranchCursor(cursor, returns)

    normalized = branch._normalized()

    assert normalized.returns is None
    assert normalized.current == cursor


def _canonical_input(text, path):
    dag = token_dag_from_source_file(build_source_event_file(text, path))
    return build_canonical_source_input(dag, path, dag.normalization)


@pytest.mark.parametrize(
    "field,bad_value,message",
    [
        ("kind", "IDENTIFIER", "requires a registered TokenKind"),
        ("value", 7, "text and path must be strings"),
        ("col", True, "location must use integer coordinates"),
    ],
)
def test_canonical_lexer_records_reject_incorrect_field_types(field, bad_value, message):
    token = CanonicalLexicalToken(TokenKind.IDENTIFIER, "x", 1, 2, "input.f90")
    with pytest.raises(TypeError, match=message):
        replace(token, **{field: bad_value})


def test_read_token_validates_source_text_for_one_slice_and_concatenated_slices():
    source = _canonical_input("variable = 7\n", "/src/input.f90")
    original = ProductionCursor(source).peek()
    assert original.lexeme == "variable"
    whole, = original.source_slices
    first = SourceTokenSlice(whole.token, 0, 3)
    second = SourceTokenSlice(whole.token, 3, len(whole.spelling))
    joined = replace(original, source_slices=(first, second))
    assert joined.value == original.value and joined.lexeme == original.lexeme

    with pytest.raises(ValueError, match="canonical token requires exact source slices"):
        replace(original, source_slices=())

    for slices in ((first,), (second, first)):
        with pytest.raises(ValueError, match="canonical source slices do not spell the lexer lexeme"):
            replace(original, source_slices=slices)

    with pytest.raises(TypeError, match="immutable slice tuple"):
        replace(original, source_slices=[whole])
    with pytest.raises(TypeError, match="lexeme must be a string"):
        replace(original, lexeme=7)
    with pytest.raises(TypeError, match="requires a SourceID"):
        replace(original, source_id="foreign")
    with pytest.raises(TypeError, match="requires the original lexer Token"):
        replace(original, source_id=None)

    mutable = FortranLexer("variable", free_format=True).tokenize()[0]
    with pytest.raises(TypeError, match="requires a frozen lexical token"):
        replace(original, token=mutable)
    with pytest.raises(ValueError, match="AST-only token cannot carry canonical source slices"):
        ReadToken(mutable, "variable", (whole,))


def test_canonical_cursor_checks_the_provenance_of_even_equal_token_spellings():
    source = _canonical_input("value = 7\n", "/src/left.f90")
    other = _canonical_input("value = 7\n", "/src/right.f90")
    left = ProductionCursor(source).peek()
    right = ProductionCursor(other).peek()
    assert left.lexeme == right.lexeme == "value"

    with pytest.raises(ValueError, match="different SourceID"):
        replace(source, items=(replace(left, source_id=SourceID(("foreign",))),))

    with pytest.raises(ValueError, match="slice is not owned by this source DAG"):
        replace(source, items=(replace(left, source_slices=right.source_slices),))

    with pytest.raises(ValueError, match="outside its inherited source path"):
        replace(source, source_items=other.source_items)


def test_branch_cursor_cannot_advance_an_unselected_choice_or_switch_return_scope():
    source = _canonical_input("#if A\nx=1\n#else\nx=2\n#endif\n", "/src/choice.F90")
    branch = BranchCursor(ProductionCursor(source))
    assert isinstance(branch.peek(), CanonicalTokenChoice)

    with pytest.raises(ValueError, match="must be selected before advancing"):
        branch.advance()

    finish = ProductionCursor(source, len(source.items))
    at_finish = BranchCursor(finish, CursorReturn(branch.current))
    with pytest.raises(ValueError, match="must be selected before advancing"):
        at_finish.advance()

    other = ProductionCursor(AstOnlyTokenInput((), "/src/other.f90"))
    with pytest.raises(ValueError, match="branch return points must remain source-local"):
        BranchCursor(other, CursorReturn(finish))
    with pytest.raises(ValueError, match="cursor return chain crosses source scopes"):
        CursorReturn(finish, CursorReturn(other))

    exhausted = BranchCursor(finish)
    assert exhausted.advance() == (None, exhausted)


def test_canonical_choice_keeps_source_arm_order_and_identity():
    source = _canonical_input("#if A\nx=1\n#else\nx=2\n#endif\n", "/src/choice.F90")
    choice = ProductionCursor(source).peek()
    first, second = choice.alternatives
    assert first.arm_id != second.arm_id
    assert first.guard != second.guard

    with pytest.raises(ValueError, match="choice differs from its source arms"):
        replace(choice, alternatives=(second, first))

    with pytest.raises(TypeError, match="alternative requires a registered arm identity"):
        replace(first, arm_id="arm")

    with pytest.raises(TypeError, match="alternative requires a GuardID"):
        replace(first, guard=True)

    with pytest.raises(TypeError, match="alternative requires a canonical input fragment"):
        replace(first, input=source.items)

    with pytest.raises(TypeError, match="choice alternatives must be immutable records"):
        replace(choice, alternatives=[first, second])


def test_canonical_choice_rejects_transplanted_arms_even_with_the_same_source_id():
    path = "/src/choice.F90"
    text = "#if A\nx=1\n#else\nx=2\n#endif\n"
    source = _canonical_input(text, path)
    original = ProductionCursor(source).peek()
    first, second = original.alternatives
    duplicate = _canonical_input(text, path)
    duplicate_first = ProductionCursor(duplicate).peek().alternatives[0]
    assert duplicate.owner is not source.owner
    assert duplicate.source_id == source.source_id
    assert duplicate_first.arm_id == first.arm_id

    wrong_owner = replace(original, alternatives=(duplicate_first, second))
    with pytest.raises(ValueError, match="choice arm changed its DAG owner"):
        replace(source, items=(wrong_owner,))

    wrong_fragment = replace(original, alternatives=(replace(first, input=second.input), second))
    with pytest.raises(ValueError, match="choice arm changed its source fragment"):
        replace(source, items=(wrong_fragment,))

    foreign = _canonical_input(text, "/src/foreign.F90")
    foreign_choice = ProductionCursor(foreign).peek()
    with pytest.raises(ValueError, match="choice is not present in this source fragment"):
        replace(source, items=(foreign_choice,))
