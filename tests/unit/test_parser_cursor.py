"""Shared token cursor contracts used by the recursive parser surface."""

from src.lexer.lexer import FortranLexer
from src.parser.parser import FortranParser
from src.parser.production_cursor import (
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
from src.hir.source_event_builder import (
    build_source_event_file,
    token_dag_from_source_file,
)
from src.hir.source_model import SourceToken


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
