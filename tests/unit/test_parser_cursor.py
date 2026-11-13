"""Shared token cursor contracts used by the recursive parser surface."""

from src.lexer.lexer import FortranLexer
from src.parser.parser import FortranParser
from src.parser.production_cursor import (
    AstOnlyTokenInput,
    CanonicalLexicalToken,
    CanonicalSourceInput,
    ProductionCursor,
    ReadToken,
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
