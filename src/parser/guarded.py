"""Consume normalized source-token DAGs with the existing Fortran grammar.

The current resumable grammar boundary is a complete top-level production.
Choices at that boundary are parsed as guarded alternatives, then their parser
contexts must agree before the shared continuation is parsed once. Choices
inside an active recursive production are diagnosed instead of being reduced
to an active-build text selection.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TypeAlias

from src.ast_nodes import ASTNode
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_values import GuardID, OriginID, SourceID
from src.hir.source_model import (
    GuardDomainSnapshot, SourceChoice, SourceToken, SourceTokenDAG,
)
from src.lexer.lexer import FortranLexer, Token, TokenKind
from src.parser.parser import FortranParser, ParserContinuation, ParseError


@dataclass(frozen=True, slots=True)
class GuardedSyntaxAlternative:
    guard: GuardID
    items: tuple["GuardedSyntaxItem", ...]


@dataclass(frozen=True, slots=True)
class GuardedSyntaxChoice:
    continuation_key: tuple[str | int, ...]
    alternatives: tuple[GuardedSyntaxAlternative, ...]


GuardedSyntaxItem: TypeAlias = ASTNode | GuardedSyntaxChoice


@dataclass(frozen=True, slots=True)
class GuardedSyntaxProgram:
    source_id: SourceID
    items: tuple[GuardedSyntaxItem, ...]
    guard_domain: GuardDomainSnapshot


class GuardedParseError(ValueError):
    """A source DAG cannot be consumed at the current grammar boundary."""


def parse_token_dag(
    dag: SourceTokenDAG, *, source_path: str, free_format: bool,
) -> GuardedSyntaxProgram:
    """Parse SourceTokenDAG alternatives through FortranParser productions.

    Alternatives are forked only from a completed parser checkpoint. The
    guarded AST node retains the source guards, while a common suffix is parsed
    once after all alternative continuations prove equivalent.
    """
    arena = GuardArena.from_snapshot(dag.guard_domain)
    initial = FortranParser(
        [Token(TokenKind.EOF, "", 1, 1, source_path)], source_path)
    initial_checkpoint = initial.continuation_checkpoint()

    def parse_items(
        items: tuple[object, ...], checkpoint: ParserContinuation,
        inherited_guard: GuardID,
    ) -> tuple[tuple[GuardedSyntaxItem, ...], ParserContinuation]:
        choice_index = next((index for index, item in enumerate(items)
                             if isinstance(item, SourceChoice)), None)
        if choice_index is None:
            tokens = _lex_source_tokens(
                _require_tokens(items), source_path, free_format)
            parser = FortranParser(tokens, source_path)
            parser.restore_continuation(replace(checkpoint, token_position=0))
            try:
                ast_units = tuple(parser.parse())
            except ParseError as error:
                raise GuardedParseError(str(error)) from error
            if parser.errors:
                raise GuardedParseError("; ".join(parser.errors))
            return ast_units, parser.continuation_checkpoint()

        index = choice_index
        prefix = items[:index]
        choice = items[index]
        assert isinstance(choice, SourceChoice)
        suffix = items[index + 1:]
        prefix_ast, prefix_checkpoint = parse_items(
            prefix, checkpoint, inherited_guard)
        if prefix and not prefix_checkpoint.production_closed:
            origin = _first_origin(choice)
            raise GuardedParseError(
                "guarded choice at "
                f"{origin.file_id.key[0]}:{origin.source_span.start_line}:"
                f"{origin.source_span.start_column} under guard "
                f"{choice.alternatives[0].guard.expression_key!r} occurs before "
                "the current top-level grammar production is closed")

        alternatives: list[GuardedSyntaxAlternative] = []
        end_checkpoints: list[ParserContinuation] = []
        for alternative in choice.alternatives:
            branch_guard = arena.and_(inherited_guard, alternative.guard)
            if arena.satisfiable(branch_guard) is Proof.NO:
                continue
            branch_items, branch_checkpoint = parse_items(
                alternative.items, prefix_checkpoint, branch_guard)
            if alternative.items and not branch_checkpoint.production_closed:
                origin = _first_origin(choice)
                raise GuardedParseError(
                    "guarded choice at "
                    f"{origin.file_id.key[0]}:{origin.source_span.start_line}:"
                    f"{origin.source_span.start_column} under guard "
                    f"{branch_guard.expression_key!r} leaves an open "
                    "top-level grammar production")
            alternatives.append(GuardedSyntaxAlternative(
                branch_guard, branch_items))
            end_checkpoints.append(branch_checkpoint)
        if not end_checkpoints:
            raise GuardedParseError("source choice has no satisfiable alternative")

        canonical = _checkpoint_context(end_checkpoints[0])
        if any(_checkpoint_context(item) != canonical
               for item in end_checkpoints[1:]):
            raise GuardedParseError(
                "guarded alternatives leave different parser contexts; "
                "no shared grammar continuation is available")
        choice_node = GuardedSyntaxChoice(
            choice.continuation_key, tuple(alternatives))
        suffix_ast, final_checkpoint = parse_items(
            suffix, end_checkpoints[0], inherited_guard)
        return (*prefix_ast, choice_node, *suffix_ast), final_checkpoint

    parsed_items, _final_checkpoint = parse_items(
        dag.items, initial_checkpoint, arena.true())
    return GuardedSyntaxProgram(dag.source_id, parsed_items, dag.guard_domain)


def _checkpoint_context(checkpoint: ParserContinuation) -> ParserContinuation:
    return replace(checkpoint, token_position=0, errors=(), diagnostics=())


def _require_tokens(items: tuple[object, ...]) -> tuple[SourceToken, ...]:
    if any(not isinstance(item, SourceToken) for item in items):
        raise GuardedParseError(
            "SourceTokenDAG choice occurs inside an active grammar production; "
            "a resumable production checkpoint is required")
    return tuple(item for item in items if isinstance(item, SourceToken))


def _first_origin(choice: SourceChoice) -> OriginID:
    def visit(items: tuple[object, ...]) -> SourceToken | None:
        for item in items:
            if isinstance(item, SourceToken):
                return item
            if isinstance(item, SourceChoice):
                for alternative in item.alternatives:
                    found = visit(alternative.items)
                    if found is not None:
                        return found
        return None

    for alternative in choice.alternatives:
        token = visit(alternative.items)
        if token is not None:
            return token.origin
    # SourceChoice alternatives can be empty (e.g. an empty preprocessor arm).
    raise GuardedParseError(
        f"empty guarded choice {choice.continuation_key!r} has no source origin")


def _lex_source_tokens(
    source_tokens: tuple[SourceToken, ...], source_path: str, free_format: bool,
) -> list[Token]:
    text_parts: list[str] = []
    origins: list[SourceToken] = []
    for source_token in source_tokens:
        text_parts.append(source_token.spelling)
        origins.extend([source_token] * len(source_token.spelling))
    text = "".join(text_parts)
    lexer = FortranLexer(text, source_path, free_format)
    tokens = lexer.tokenize()
    line_offsets = [0]
    line_offsets.extend(index + 1 for index, char in enumerate(text) if char == "\n")
    for token in tokens:
        if token.kind is TokenKind.EOF:
            if source_tokens:
                origin = source_tokens[-1].origin
                token.line = origin.source_span.end_line
                token.col = origin.source_span.end_column
                token.source_file = str(origin.file_id.key[0])
            continue
        if token.line <= 0 or token.line > len(line_offsets):
            continue
        offset = line_offsets[token.line - 1] + max(0, token.col - 1)
        if offset >= len(origins):
            continue
        source_token = origins[offset]
        span = source_token.origin.source_span
        token.line = span.start_line
        token.col = span.start_column
        token.source_file = str(source_token.origin.file_id.key[0])
    return tokens
