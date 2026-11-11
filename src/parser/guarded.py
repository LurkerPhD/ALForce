"""Consume normalized source-token DAGs with the existing Fortran grammar."""

from __future__ import annotations

from copy import deepcopy
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import TypeAlias

from src.ast_nodes import (
    ASTNode, BlockData, DoLoop, Function, IfBlock, Module, Program,
    Submodule, Subroutine,
)
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_values import GuardID, OriginID, SourceID
from src.hir.source_model import (
    GuardDomainSnapshot, NoSourceDiagnostic, SourceChoice,
    SourceSyntaxDiagnostic, SourceToken, SourceTokenDAG,
    SourceUnitBodyPhase,
)
from src.diagnostics import DiagnosticSeverity
from src.lexer.lexer import FortranLexer, Token, TokenKind
from src.parser.parser import FortranParser, ParserContinuation, ParseError


@dataclass(frozen=True, slots=True)
class GuardedSyntaxAlternative:
    guard: GuardID
    items: tuple["GuardedSyntaxItem", ...]
    diagnostic: NoSourceDiagnostic | SourceSyntaxDiagnostic = NoSourceDiagnostic()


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


ParserUnitNode: TypeAlias = Program | Subroutine | Function | BlockData | Module | Submodule


@dataclass(frozen=True, slots=True)
class _UnitParserWorkItem:
    guard: GuardID
    continuation: ParserContinuation
    active_unit: ParserUnitNode
    body_phase: SourceUnitBodyPhase
    open_construct_stack: tuple[str, ...]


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

    # Unit-body choices use the existing unit and statement productions. The
    # outer parser first consumes the common prefix, then the guarded driver
    # resumes `_parse_remaining_into_body` from its exact parser checkpoint.
    # This is deliberately separate from complete-unit choices below: an
    # active unit is part of the continuation and is copied per guard.
    first_choice = next((index for index, item in enumerate(dag.items)
                         if isinstance(item, SourceChoice)), None)
    if first_choice is not None:
        prefix = dag.items[:first_choice]
        prefix_tokens = _lex_source_tokens(
            _require_tokens(prefix), source_path, free_format)
        prefix_parser = FortranParser(prefix_tokens, source_path)
        try:
            prefix_units = prefix_parser.parse()
        except ParseError as error:
            choice = dag.items[first_choice]
            assert isinstance(choice, SourceChoice)
            origin = _first_origin(choice)
            guard = choice.alternatives[0].guard
            raise GuardedParseError(
                "unsupported guarded choice inside an open grammar production "
                f"at {origin.file_id.key[0]}:{origin.source_span.start_line}:"
                f"{origin.source_span.start_column} under guard "
                f"{guard.expression_key!r}: {error}") from error
        checkpoint = prefix_parser.continuation_checkpoint()
        prefix_errors = list(prefix_parser.errors)
        prefix_errors.extend(
            diagnostic.message for diagnostic in
            prefix_parser.diagnostics.diagnostics
            if diagnostic.severity is DiagnosticSeverity.ERROR)
        if prefix_errors:
            choice = dag.items[first_choice]
            assert isinstance(choice, SourceChoice)
            origin = _first_origin(choice)
            guard = choice.alternatives[0].guard
            raise GuardedParseError(
                "parser prefix before guarded choice has diagnostics at "
                f"{origin.file_id.key[0]}:{origin.source_span.start_line}:"
                f"{origin.source_span.start_column} under guard "
                f"{guard.expression_key!r}: {'; '.join(prefix_errors)}")
        active_unit = next((item for item in reversed(prefix_units)
                            if isinstance(item, (Program, Subroutine, Function,
                                                 BlockData, Module, Submodule))
                            and not checkpoint.production_closed), None)
        if (active_unit is not None
                and checkpoint.open_construct_stack == ("DO",)
                and not isinstance(active_unit, (Module, Submodule))
                and _last_unit_do_loop(active_unit) is not None):
            parsed_unit, _do_checkpoint, trailing_units = _parse_open_do_choice(
                dag.items[first_choice:], active_unit, checkpoint,
                arena, source_path, free_format, arena.true())
            prefix_units = [item for item in prefix_units if item is not active_unit]
            prefix_units.extend((parsed_unit, *trailing_units))
            return GuardedSyntaxProgram(
                dag.source_id, tuple(prefix_units), dag.guard_domain)
        if (active_unit is not None
                and checkpoint.open_construct_stack == ("IF",)
                and checkpoint.if_branch_stack == ("THEN",)
                and not isinstance(active_unit, (Module, Submodule))
                and _last_unit_then_if(active_unit) is not None):
            parsed_unit, _if_checkpoint, trailing_units = _parse_open_if_choice(
                dag.items[first_choice:], active_unit, checkpoint,
                arena, source_path, free_format, arena.true())
            prefix_units = [item for item in prefix_units if item is not active_unit]
            prefix_units.extend((parsed_unit, *trailing_units))
            return GuardedSyntaxProgram(
                dag.source_id, tuple(prefix_units), dag.guard_domain)
        if (active_unit is not None
                and checkpoint.open_construct_stack == ("IF",)
                and checkpoint.if_branch_stack == ("ELSE",)
                and not isinstance(active_unit, (Module, Submodule))
                and _last_unit_else_if(active_unit) is not None):
            parsed_unit, _if_checkpoint, trailing_units = _parse_open_if_else_choice(
                dag.items[first_choice:], active_unit, checkpoint,
                arena, source_path, free_format, arena.true())
            prefix_units = [item for item in prefix_units if item is not active_unit]
            prefix_units.extend((parsed_unit, *trailing_units))
            return GuardedSyntaxProgram(
                dag.source_id, tuple(prefix_units), dag.guard_domain)
        if (active_unit is not None
                and checkpoint.open_construct_stack == ("IF",)
                and checkpoint.if_branch_stack == ("ELSEIF",)
                and not isinstance(active_unit, (Module, Submodule))
                and _last_unit_elseif_branch(active_unit) is not None):
            parsed_unit, _if_checkpoint, trailing_units = _parse_open_if_elseif_choice(
                dag.items[first_choice:], active_unit, checkpoint,
                arena, source_path, free_format, arena.true())
            prefix_units = [item for item in prefix_units if item is not active_unit]
            prefix_units.extend((parsed_unit, *trailing_units))
            return GuardedSyntaxProgram(
                dag.source_id, tuple(prefix_units), dag.guard_domain)
        if checkpoint.open_construct_stack:
            choice = dag.items[first_choice]
            assert isinstance(choice, SourceChoice)
            origin = _first_origin(choice)
            guard = choice.alternatives[0].guard
            raise GuardedParseError(
                "unsupported guarded choice inside open construct "
                f"{checkpoint.open_construct_stack!r} at "
                f"{origin.file_id.key[0]}:{origin.source_span.start_line}:"
                f"{origin.source_span.start_column} under guard "
                f"{guard.expression_key!r}")
        if active_unit is not None:
            parsed_unit, _checkpoint, trailing_units = _parse_unit_body_dag(
                dag.items[first_choice:],
                _make_unit_work_item(arena.true(), active_unit, checkpoint),
                arena, source_path, free_format)
            # The unit-body parser consumes through its END statement. Any
            # remaining units must have been included in the same token
            # segment, where the normal parser remains authoritative.
            prefix_units = [item for item in prefix_units if item is not active_unit]
            prefix_units.extend((parsed_unit, *trailing_units))
            return GuardedSyntaxProgram(
                dag.source_id, tuple(prefix_units), dag.guard_domain)

    parsed_items, _final_checkpoint = parse_items(
        dag.items, initial_checkpoint, arena.true())
    return GuardedSyntaxProgram(dag.source_id, parsed_items, dag.guard_domain)


def _parse_unit_body_dag(
    items: tuple[object, ...], work_item: _UnitParserWorkItem,
    arena: GuardArena, source_path: str, free_format: bool,
) -> tuple[ParserUnitNode, ParserContinuation, tuple[ASTNode, ...]]:
    """Resume a unit body at statement boundaries and preserve guarded arms.

    The parser continuation owns all grammar registries; `unit` owns the
    mutable syntax accumulated so far. A choice forks both. Equal parser
    contexts share the following source suffix, while different contexts
    retain their guarded cursors and are compared for common syntax nodes.
    """
    unit = work_item.active_unit
    checkpoint = work_item.continuation
    inherited_guard = work_item.guard
    if work_item.open_construct_stack != checkpoint.open_construct_stack:
        raise GuardedParseError("parser work item construct stack is inconsistent")
    choice_index = next((index for index, item in enumerate(items)
                         if isinstance(item, SourceChoice)), None)
    prefix = items if choice_index is None else items[:choice_index]
    active = deepcopy(unit)
    parser = FortranParser([], source_path)
    parser.restore_continuation(replace(checkpoint, token_position=0))
    if prefix:
        parser.tokens = _lex_source_tokens(
            _require_tokens(prefix), source_path, free_format)
        parser.pos = 0
        try:
            if isinstance(active, (Module, Submodule)):
                parser._parse_module_scope_body(active)
            else:
                parser._parse_remaining_into_body(_unit_body(active))
        except ParseError as error:
            raise GuardedParseError(str(error)) from error
        if parser.errors:
            raise GuardedParseError("; ".join(parser.errors))
        trailing_units: tuple[ASTNode, ...] = ()
        if parser._production_closed and parser.peek().kind is not TokenKind.EOF:
            trailing_units = tuple(parser.parse())
    else:
        trailing_units = ()
    current_checkpoint = parser.continuation_checkpoint()
    if choice_index is None:
        return active, current_checkpoint, trailing_units
    if current_checkpoint.open_construct_stack:
        choice = items[choice_index]
        assert isinstance(choice, SourceChoice)
        origin = _first_origin(choice)
        raise GuardedParseError(
            "unsupported guarded choice inside open construct "
            f"{current_checkpoint.open_construct_stack!r} at "
            f"{origin.file_id.key[0]}:{origin.source_span.start_line}:"
            f"{origin.source_span.start_column} under guard "
            f"{choice.alternatives[0].guard.expression_key!r}")

    choice = items[choice_index]
    assert isinstance(choice, SourceChoice)
    suffix = items[choice_index + 1:]
    base_body = list(_unit_body(active))
    base_count = len(base_body)
    branch_units: list[ParserUnitNode] = []
    branch_checkpoints: list[ParserContinuation] = []
    branch_guards: list[GuardID] = []
    branch_diagnostics: list[NoSourceDiagnostic | SourceSyntaxDiagnostic] = []

    for alternative in choice.alternatives:
        branch_guard = arena.and_(inherited_guard, alternative.guard)
        if arena.satisfiable(branch_guard) is Proof.NO:
            continue
        diagnostic: NoSourceDiagnostic | SourceSyntaxDiagnostic = NoSourceDiagnostic()
        try:
            branch_unit, branch_checkpoint, branch_trailing = _parse_unit_body_dag(
                alternative.items,
                _make_unit_work_item(branch_guard, active, current_checkpoint),
                arena, source_path, free_format)
            if branch_trailing:
                raise GuardedParseError(
                    "guarded unit-body arm closes its unit before the choice "
                    "continuation; top-level alternatives must start at the "
                    "unit boundary")
        except GuardedParseError as error:
            branch_unit = deepcopy(active)
            branch_checkpoint = current_checkpoint
            diagnostic = _arm_diagnostic(
                error, alternative.items, choice, branch_guard)
        branch_units.append(branch_unit)
        branch_checkpoints.append(branch_checkpoint)
        branch_guards.append(branch_guard)
        branch_diagnostics.append(diagnostic)
    if not branch_units:
        raise GuardedParseError("source choice has no satisfiable alternative")

    suffix_items: list[tuple[ASTNode, ...]] = []
    divergent_trailing: list[tuple[ASTNode, ...]] = []
    if suffix:
        contexts_equal = all(
            _checkpoint_context(item) == _checkpoint_context(branch_checkpoints[0])
            for item in branch_checkpoints[1:])
        if contexts_equal:
            suffix_base = deepcopy(active)
            suffix_base.body = list(base_body)
            common_unit, common_checkpoint, common_trailing = _parse_unit_body_dag(
                suffix, _make_unit_work_item(
                    inherited_guard, suffix_base, branch_checkpoints[0]),
                arena, source_path, free_format)
            added = tuple(_unit_body(common_unit)[base_count:])
            syntax_choice = GuardedSyntaxChoice(
                choice.continuation_key,
                tuple(GuardedSyntaxAlternative(
                    guard,
                    tuple(_unit_body(branch)[base_count:]), diagnostic)
                    for guard, branch, diagnostic in zip(
                        branch_guards, branch_units, branch_diagnostics)))
            final_unit = deepcopy(active)
            final_unit.body = [*base_body, syntax_choice, *added]
            return final_unit, common_checkpoint, common_trailing
        for branch, branch_checkpoint, branch_guard in zip(
                branch_units, branch_checkpoints, branch_guards):
            completed, _completed_checkpoint, completed_trailing = _parse_unit_body_dag(
                suffix, _make_unit_work_item(
                    branch_guard, branch, branch_checkpoint),
                arena, source_path, free_format)
            suffix_items.append(tuple(_unit_body(completed)[base_count:]))
            divergent_trailing.append(completed_trailing)
    else:
        suffix_items = [() for _ in branch_units]

    branch_deltas = [tuple(_unit_body(branch)[base_count:])
                     for branch in branch_units]
    if suffix:
        branch_deltas = [(*delta, *tail)
                         for delta, tail in zip(branch_deltas, suffix_items)]
    common_suffix = _common_ast_suffix(branch_deltas)
    alternatives = tuple(
        GuardedSyntaxAlternative(guard, delta[:len(delta) - len(common_suffix)]
                                 if common_suffix else delta, diagnostic)
        for guard, delta, diagnostic in zip(
            branch_guards, branch_deltas, branch_diagnostics))
    syntax_choice = GuardedSyntaxChoice(choice.continuation_key, alternatives)
    final_unit = deepcopy(active)
    final_unit.body = [*base_body, syntax_choice, *common_suffix]
    # The syntax retains all divergent guard contexts. After the containing
    # unit closes, the next unit parser resets unit-local registries; retain a
    # branch checkpoint only as the local continuation token.
    if divergent_trailing:
        canonical_trailing = divergent_trailing[0]
        if any(not _ast_sequences_equal(canonical_trailing, other)
               for other in divergent_trailing[1:]):
            raise GuardedParseError(
                "context-divergent unit arms leave different top-level syntax "
                "after the shared unit boundary")
    else:
        canonical_trailing = trailing_units
    return final_unit, branch_checkpoints[0], canonical_trailing


def _common_ast_suffix(branches: Sequence[Sequence[object]]) -> tuple[object, ...]:
    if not branches:
        return ()
    from src.ast_nodes import ast_node_to_dict

    count = 0
    shortest = min(len(branch) for branch in branches)
    while count < shortest:
        candidate = ast_node_to_dict(branches[0][-count - 1])
        if any(ast_node_to_dict(branch[-count - 1]) != candidate
               for branch in branches[1:]):
            break
        count += 1
    return tuple(branches[0][len(branches[0]) - count:]) if count else ()


def _ast_sequences_equal(left: tuple[object, ...], right: tuple[object, ...]) -> bool:
    from src.ast_nodes import ast_node_to_dict
    return tuple(ast_node_to_dict(item) for item in left) == tuple(
        ast_node_to_dict(item) for item in right)


def _make_unit_work_item(guard: GuardID, unit: ParserUnitNode,
                         continuation: ParserContinuation) -> _UnitParserWorkItem:
    body = getattr(unit, "body", ())
    last = body[-1] if isinstance(body, list) and body else None
    if isinstance(last, GuardedSyntaxChoice):
        phase = SourceUnitBodyPhase.GUARDED
    elif type(last).__name__ in {
            "Declaration", "UseStmt", "DataStmt", "TypeDeclaration",
            "StructureDeclaration", "InterfaceBlock"}:
        phase = SourceUnitBodyPhase.SPECIFICATION
    elif type(last).__name__ in {"CppDirective", "OmpDirective"}:
        phase = SourceUnitBodyPhase.SOURCE_DIRECTIVE
    elif last is None:
        phase = SourceUnitBodyPhase.SPECIFICATION
    else:
        phase = SourceUnitBodyPhase.EXECUTION
    return _UnitParserWorkItem(guard, continuation, unit, phase,
                               continuation.open_construct_stack)


def _arm_diagnostic(error: GuardedParseError, items: tuple[object, ...],
                    choice: SourceChoice, guard: GuardID) -> SourceSyntaxDiagnostic:
    origin = _first_item_origin(items) or _first_origin(choice)
    del guard  # Guard identity is the enclosing alternative's typed field.
    return SourceSyntaxDiagnostic(origin, str(error))


def _unit_body(unit: ParserUnitNode) -> list[ASTNode]:
    if isinstance(unit, (Program, Subroutine, Function, BlockData, Module, Submodule)):
        return unit.body
    raise GuardedParseError(f"{type(unit).__name__} has no resumable unit body")


def _last_unit_do_loop(unit: ParserUnitNode) -> DoLoop | None:
    body = _unit_body(unit)
    return body[-1] if body and isinstance(body[-1], DoLoop) else None


def _last_unit_then_if(unit: ParserUnitNode) -> IfBlock | None:
    body = _unit_body(unit)
    if not body or not isinstance(body[-1], IfBlock):
        return None
    active = body[-1]
    if active.else_if_blocks or active.else_body:
        return None
    return active


def _last_unit_else_if(unit: ParserUnitNode) -> IfBlock | None:
    body = _unit_body(unit)
    if not body or not isinstance(body[-1], IfBlock):
        return None
    return body[-1]


def _last_unit_elseif_branch(
    unit: ParserUnitNode,
) -> tuple[IfBlock, IfBlock] | None:
    body = _unit_body(unit)
    if not body or not isinstance(body[-1], IfBlock):
        return None
    root = body[-1]
    if not root.else_if_blocks or root.else_body:
        return None
    return root, root.else_if_blocks[-1]


def _parse_open_if_elseif_choice(
    items: tuple[object, ...], unit: ParserUnitNode,
    checkpoint: ParserContinuation, arena: GuardArena,
    source_path: str, free_format: bool, inherited_guard: GuardID,
    *, allow_open_end: bool = False,
) -> tuple[ParserUnitNode, ParserContinuation, tuple[ASTNode, ...]]:
    """Fork a direct unit-body ELSEIF and resume its shared IF tail."""
    choice_index = next((index for index, item in enumerate(items)
                         if isinstance(item, SourceChoice)), None)
    common_unit = deepcopy(unit)
    active = _last_unit_elseif_branch(common_unit)
    if active is None:
        raise GuardedParseError("open IF choice has no owning ELSEIF block")
    if_block, elseif_block = active
    prefix = items if choice_index is None else items[:choice_index]
    parser = FortranParser([], source_path)
    parser.restore_continuation(replace(checkpoint, token_position=0))
    if choice_index is None and not allow_open_end:
        tokens = _lex_source_tokens(_require_tokens(prefix), source_path, free_format)
        parser.tokens = tokens
        parser.pos = 0
        try:
            parser._continue_if_elseif(if_block, elseif_block)
        except ParseError as error:
            raise GuardedParseError(str(error)) from error
        _raise_parser_diagnostics(parser, "shared ELSEIF continuation")
        current = parser.continuation_checkpoint()
        if "IF" in current.open_construct_stack:
            raise GuardedParseError("source ended before the ELSEIF IF-construct closed")
        parser._parse_remaining_into_body(_unit_body(common_unit))
        _raise_parser_diagnostics(parser, "statements following IF")
        trailing = tuple(parser.parse()) if parser.peek().kind is not TokenKind.EOF else ()
        return common_unit, parser.continuation_checkpoint(), trailing

    if prefix:
        parser.tokens = _lex_source_tokens(
            _require_tokens(prefix), source_path, free_format)
        parser.pos = 0
        try:
            parser._parse_if_elseif_fragment(elseif_block)
        except ParseError as error:
            if choice_index is None:
                raise GuardedParseError(str(error)) from error
            choice = items[choice_index]
            assert isinstance(choice, SourceChoice)
            origin = _first_origin(choice)
            guards = tuple(
                arena.and_(inherited_guard, alternative.guard).expression_key
                for alternative in choice.alternatives)
            raise GuardedParseError(
                "unsupported choice outside the active ELSEIF body at "
                f"{origin.file_id.key[0]}:{origin.source_span.start_line}:"
                f"{origin.source_span.start_column} under guards {guards!r}: "
                f"{error}") from error
        _raise_parser_diagnostics(parser, "common ELSEIF prefix")
    current = parser.continuation_checkpoint()
    if choice_index is None:
        if (current.open_construct_stack != ("IF",)
                or current.if_branch_stack != ("ELSEIF",)):
            raise GuardedParseError("ELSEIF arm did not preserve its IF continuation")
        return common_unit, current, ()
    if (current.open_construct_stack != ("IF",)
            or current.if_branch_stack != ("ELSEIF",)):
        choice = items[choice_index]
        assert isinstance(choice, SourceChoice)
        origin = _first_origin(choice)
        guards = tuple(
            arena.and_(inherited_guard, alternative.guard).expression_key
            for alternative in choice.alternatives)
        raise GuardedParseError(
            "unsupported choice after the active ELSEIF body at "
            f"{origin.file_id.key[0]}:{origin.source_span.start_line}:"
            f"{origin.source_span.start_column} under guards {guards!r}")

    choice = items[choice_index]
    assert isinstance(choice, SourceChoice)
    suffix = items[choice_index + 1:]
    alternatives: list[GuardedSyntaxAlternative] = []
    branch_checkpoints: list[ParserContinuation] = []
    for alternative in choice.alternatives:
        branch_guard = arena.and_(inherited_guard, alternative.guard)
        if arena.satisfiable(branch_guard) is Proof.NO:
            continue
        branch_unit = deepcopy(common_unit)
        branch_active = _last_unit_elseif_branch(branch_unit)
        if branch_active is None:
            raise GuardedParseError("forked IF arm lost its owning ELSEIF block")
        _branch_if, branch_elseif = branch_active
        branch_before = len(branch_elseif.then_body)
        diagnostic: NoSourceDiagnostic | SourceSyntaxDiagnostic = NoSourceDiagnostic()
        try:
            branch_unit, branch_checkpoint, branch_trailing = _parse_open_if_elseif_choice(
                alternative.items, branch_unit, current, arena,
                source_path, free_format, branch_guard, allow_open_end=True)
            branch_active = _last_unit_elseif_branch(branch_unit)
            if branch_active is None:
                raise GuardedParseError("forked IF arm lost its owning ELSEIF block")
            _branch_if, branch_elseif = branch_active
            if branch_trailing:
                raise GuardedParseError(
                    "ELSEIF arm closed its unit before the shared continuation")
        except GuardedParseError as error:
            diagnostic = _arm_diagnostic(
                error, alternative.items, choice, branch_guard)
            branch_unit = deepcopy(common_unit)
            branch_active = _last_unit_elseif_branch(branch_unit)
            assert branch_active is not None
            _branch_if, branch_elseif = branch_active
            branch_checkpoint = current
        if (branch_checkpoint.open_construct_stack != ("IF",)
                or branch_checkpoint.if_branch_stack != ("ELSEIF",)):
            diagnostic = _arm_diagnostic(
                GuardedParseError(
                    "this IF arm leaves the ELSEIF body before its shared continuation"),
                alternative.items, choice, branch_guard)
            branch_unit = deepcopy(common_unit)
            branch_active = _last_unit_elseif_branch(branch_unit)
            assert branch_active is not None
            _branch_if, branch_elseif = branch_active
            branch_checkpoint = current
        alternatives.append(GuardedSyntaxAlternative(
            branch_guard,
            tuple(branch_elseif.then_body[branch_before:]), diagnostic))
        branch_checkpoints.append(branch_checkpoint)
    if not branch_checkpoints:
        raise GuardedParseError("ELSEIF choice has no satisfiable alternative")
    if any(_checkpoint_context(branch) != _checkpoint_context(branch_checkpoints[0])
           for branch in branch_checkpoints[1:]):
        origin = _first_origin(choice)
        guards = tuple(alternative.guard.expression_key
                       for alternative in alternatives)
        raise GuardedParseError(
            "unsupported context-divergent IF ELSEIF arms at "
            f"{origin.file_id.key[0]}:{origin.source_span.start_line}:"
            f"{origin.source_span.start_column} under guards {guards!r}; "
            "this bounded ELSEIF-body fork supports context-preserving statements")
    branch_active = _last_unit_elseif_branch(common_unit)
    assert branch_active is not None
    _root_if, common_elseif = branch_active
    common_elseif.then_body.append(GuardedSyntaxChoice(
        choice.continuation_key, tuple(alternatives)))
    return _parse_open_if_elseif_choice(
        suffix, common_unit, branch_checkpoints[0], arena,
        source_path, free_format, inherited_guard, allow_open_end=allow_open_end)


def _parse_open_if_else_choice(
    items: tuple[object, ...], unit: ParserUnitNode,
    checkpoint: ParserContinuation, arena: GuardArena,
    source_path: str, free_format: bool, inherited_guard: GuardID,
    *, allow_open_end: bool = False,
) -> tuple[ParserUnitNode, ParserContinuation, tuple[ASTNode, ...]]:
    """Fork a direct unit-body IF's ELSE block and rejoin its END IF tail."""
    choice_index = next((index for index, item in enumerate(items)
                         if isinstance(item, SourceChoice)), None)
    common_unit = deepcopy(unit)
    if_block = _last_unit_else_if(common_unit)
    if if_block is None:
        raise GuardedParseError("open IF choice has no owning ELSE block")
    prefix = items if choice_index is None else items[:choice_index]
    parser = FortranParser([], source_path)
    parser.restore_continuation(replace(checkpoint, token_position=0))
    if prefix:
        parser.tokens = _lex_source_tokens(
            _require_tokens(prefix), source_path, free_format)
        parser.pos = 0
        try:
            parser._parse_if_else_fragment(
                if_block, close_if=not allow_open_end and choice_index is None)
        except ParseError as error:
            raise GuardedParseError(str(error)) from error
        _raise_parser_diagnostics(parser, "common IF ELSE prefix")
    current = parser.continuation_checkpoint()
    if choice_index is None:
        if "IF" in current.open_construct_stack:
            if not allow_open_end:
                raise GuardedParseError(
                    "source ended before the open ELSE/IF construct closed")
            return common_unit, current, ()
        parser._parse_remaining_into_body(_unit_body(common_unit))
        _raise_parser_diagnostics(parser, "statements following IF")
        trailing = tuple(parser.parse()) if parser.peek().kind is not TokenKind.EOF else ()
        return common_unit, parser.continuation_checkpoint(), trailing

    if (current.open_construct_stack != ("IF",)
            or current.if_branch_stack != ("ELSE",)):
        raise GuardedParseError(
            "IF continuation prefix leaves the direct ELSE body before its choice")
    choice = items[choice_index]
    assert isinstance(choice, SourceChoice)
    suffix = items[choice_index + 1:]
    alternatives: list[GuardedSyntaxAlternative] = []
    branch_checkpoints: list[ParserContinuation] = []
    for alternative in choice.alternatives:
        branch_guard = arena.and_(inherited_guard, alternative.guard)
        if arena.satisfiable(branch_guard) is Proof.NO:
            continue
        branch_unit = deepcopy(common_unit)
        branch_if = _last_unit_else_if(branch_unit)
        if branch_if is None:
            raise GuardedParseError("forked IF arm lost its owning ELSE block")
        branch_before = len(branch_if.else_body)
        diagnostic: NoSourceDiagnostic | SourceSyntaxDiagnostic = NoSourceDiagnostic()
        try:
            branch_unit, branch_checkpoint, branch_trailing = _parse_open_if_else_choice(
                alternative.items, branch_unit, current, arena,
                source_path, free_format, branch_guard, allow_open_end=True)
            branch_if = _last_unit_else_if(branch_unit)
            if branch_if is None:
                raise GuardedParseError("forked IF arm lost its owning ELSE block")
            if branch_trailing:
                raise GuardedParseError(
                    "IF ELSE arm closed its unit before the shared continuation")
        except GuardedParseError as error:
            diagnostic = _arm_diagnostic(
                error, alternative.items, choice, branch_guard)
            branch_unit = deepcopy(common_unit)
            branch_if = _last_unit_else_if(branch_unit)
            assert branch_if is not None
            branch_checkpoint = current
        if (branch_checkpoint.open_construct_stack != ("IF",)
                or branch_checkpoint.if_branch_stack != ("ELSE",)):
            diagnostic = _arm_diagnostic(
                GuardedParseError(
                    "this IF arm leaves the ELSE body before its shared continuation"),
                alternative.items, choice, branch_guard)
            branch_unit = deepcopy(common_unit)
            branch_if = _last_unit_else_if(branch_unit)
            assert branch_if is not None
            branch_checkpoint = current
        alternatives.append(GuardedSyntaxAlternative(
            branch_guard, tuple(branch_if.else_body[branch_before:]), diagnostic))
        branch_checkpoints.append(branch_checkpoint)
    if not branch_checkpoints:
        raise GuardedParseError("ELSE choice has no satisfiable alternative")
    if any(_checkpoint_context(branch) != _checkpoint_context(branch_checkpoints[0])
           for branch in branch_checkpoints[1:]):
        origin = _first_origin(choice)
        arm_guards = tuple(alternative.guard.expression_key
                           for alternative in alternatives)
        raise GuardedParseError(
            "unsupported context-divergent IF ELSE arms at "
            f"{origin.file_id.key[0]}:{origin.source_span.start_line}:"
            f"{origin.source_span.start_column} under guards {arm_guards!r}; "
            "this bounded ELSE-body fork supports context-preserving statements")
    if_block.else_body.append(GuardedSyntaxChoice(
        choice.continuation_key, tuple(alternatives)))
    return _parse_open_if_else_choice(
        suffix, common_unit, branch_checkpoints[0], arena,
        source_path, free_format, inherited_guard, allow_open_end=allow_open_end)


def _parse_open_if_choice(
    items: tuple[object, ...], unit: ParserUnitNode,
    checkpoint: ParserContinuation, arena: GuardArena,
    source_path: str, free_format: bool, inherited_guard: GuardID,
    *, allow_open_end: bool = False,
) -> tuple[ParserUnitNode, ParserContinuation, tuple[ASTNode, ...]]:
    """Fork a direct unit-body IF's THEN block and rejoin its END IF tail."""
    choice_index = next((index for index, item in enumerate(items)
                         if isinstance(item, SourceChoice)), None)
    common_unit = deepcopy(unit)
    if_block = _last_unit_then_if(common_unit)
    if if_block is None:
        raise GuardedParseError("open IF choice has no owning direct THEN block")
    then_body = if_block.then_body
    prefix = items if choice_index is None else items[:choice_index]
    parser = FortranParser([], source_path)
    parser.restore_continuation(replace(checkpoint, token_position=0))
    if prefix:
        parser.tokens = _lex_source_tokens(
            _require_tokens(prefix), source_path, free_format)
        parser.pos = 0
        try:
            if allow_open_end:
                parser._parse_if_then_fragment(then_body)
            else:
                parser._parse_block_if_body(if_block)
        except ParseError as error:
            raise GuardedParseError(str(error)) from error
        _raise_parser_diagnostics(parser, "common IF prefix")
    current = parser.continuation_checkpoint()
    if choice_index is None:
        if "IF" in current.open_construct_stack:
            if not allow_open_end:
                raise GuardedParseError(
                    "source ended before the open IF construct closed")
            return common_unit, current, ()
        parser._parse_remaining_into_body(_unit_body(common_unit))
        _raise_parser_diagnostics(parser, "statements following IF")
        trailing = tuple(parser.parse()) if parser.peek().kind is not TokenKind.EOF else ()
        return common_unit, parser.continuation_checkpoint(), trailing

    if (current.open_construct_stack != ("IF",)
            or current.if_branch_stack != ("THEN",)):
        raise GuardedParseError(
            "IF continuation prefix leaves the direct THEN body before its choice")
    choice = items[choice_index]
    assert isinstance(choice, SourceChoice)
    suffix = items[choice_index + 1:]
    alternatives: list[GuardedSyntaxAlternative] = []
    branch_checkpoints: list[ParserContinuation] = []
    for alternative in choice.alternatives:
        branch_guard = arena.and_(inherited_guard, alternative.guard)
        if arena.satisfiable(branch_guard) is Proof.NO:
            continue
        branch_unit = deepcopy(common_unit)
        branch_if = _last_unit_then_if(branch_unit)
        if branch_if is None:
            raise GuardedParseError("forked IF arm lost its owning THEN block")
        branch_before = len(branch_if.then_body)
        diagnostic: NoSourceDiagnostic | SourceSyntaxDiagnostic = NoSourceDiagnostic()
        try:
            branch_unit, branch_checkpoint, branch_trailing = _parse_open_if_choice(
                alternative.items, branch_unit, current, arena,
                source_path, free_format, branch_guard, allow_open_end=True)
            branch_if = _last_unit_then_if(branch_unit)
            if branch_if is None:
                raise GuardedParseError("forked IF arm lost its owning THEN block")
            if branch_trailing:
                raise GuardedParseError(
                    "IF arm closed its unit before the shared continuation")
        except GuardedParseError as error:
            diagnostic = _arm_diagnostic(
                error, alternative.items, choice, branch_guard)
            branch_unit = deepcopy(common_unit)
            branch_if = _last_unit_then_if(branch_unit)
            assert branch_if is not None
            branch_checkpoint = current
        if (branch_checkpoint.open_construct_stack != ("IF",)
                or branch_checkpoint.if_branch_stack != ("THEN",)):
            diagnostic = _arm_diagnostic(
                GuardedParseError(
                    "this IF arm leaves the THEN body before its shared continuation"),
                alternative.items, choice, branch_guard)
            branch_unit = deepcopy(common_unit)
            branch_if = _last_unit_then_if(branch_unit)
            assert branch_if is not None
            branch_checkpoint = current
        alternatives.append(GuardedSyntaxAlternative(
            branch_guard, tuple(branch_if.then_body[branch_before:]), diagnostic))
        branch_checkpoints.append(branch_checkpoint)
    if not branch_checkpoints:
        raise GuardedParseError("IF choice has no satisfiable alternative")
    if any(_checkpoint_context(branch) != _checkpoint_context(branch_checkpoints[0])
           for branch in branch_checkpoints[1:]):
        origin = _first_origin(choice)
        arm_guards = tuple(alternative.guard.expression_key
                           for alternative in alternatives)
        raise GuardedParseError(
            "unsupported context-divergent IF THEN arms at "
            f"{origin.file_id.key[0]}:{origin.source_span.start_line}:"
            f"{origin.source_span.start_column} under guards {arm_guards!r}; "
            "this bounded THEN-body fork supports context-preserving statements")
    if_block.then_body.append(GuardedSyntaxChoice(
        choice.continuation_key, tuple(alternatives)))
    return _parse_open_if_choice(
        suffix, common_unit, branch_checkpoints[0], arena,
        source_path, free_format, inherited_guard, allow_open_end=allow_open_end)


def _parse_open_do_choice(
    items: tuple[object, ...], unit: ParserUnitNode,
    checkpoint: ParserContinuation, arena: GuardArena,
    source_path: str, free_format: bool, inherited_guard: GuardID,
    *, allow_open_end: bool = False,
) -> tuple[ParserUnitNode, ParserContinuation, tuple[ASTNode, ...]]:
    """Fork a direct unit-body DO at statement boundaries and rejoin its tail.

    The bounded form requires the alternatives to leave the DO active; a
    shared END DO in the continuation closes it through the existing parser.
    Nested and adjacent choices recurse through this same helper.
    """
    choice_index = next((index for index, item in enumerate(items)
                         if isinstance(item, SourceChoice)), None)
    common_unit = deepcopy(unit)
    loop = _last_unit_do_loop(common_unit)
    if loop is None:
        raise GuardedParseError("open DO choice has no owning unit-body loop")
    loop_body = loop.body
    prefix = items if choice_index is None else items[:choice_index]
    parser = FortranParser([], source_path)
    parser.restore_continuation(replace(checkpoint, token_position=0))
    if prefix:
        parser.tokens = _lex_source_tokens(
            _require_tokens(prefix), source_path, free_format)
        parser.pos = 0
        try:
            parser._parse_do_body(loop_body, loop.label, already_open=True)
        except ParseError as error:
            raise GuardedParseError(str(error)) from error
        _raise_parser_diagnostics(parser, "common DO prefix")
    current = parser.continuation_checkpoint()
    if choice_index is None:
        if "DO" in current.open_construct_stack:
            if not allow_open_end:
                raise GuardedParseError(
                    "source ended before the open DO construct closed")
            return common_unit, current, ()
        parser._parse_remaining_into_body(_unit_body(common_unit))
        _raise_parser_diagnostics(parser, "statements following DO")
        trailing = tuple(parser.parse()) if parser.peek().kind is not TokenKind.EOF else ()
        return common_unit, parser.continuation_checkpoint(), trailing

    if current.open_construct_stack != ("DO",):
        raise GuardedParseError(
            "DO continuation prefix closes or changes the active construct "
            "before its guarded choice")
    choice = items[choice_index]
    assert isinstance(choice, SourceChoice)
    suffix = items[choice_index + 1:]
    alternative_nodes: list[GuardedSyntaxAlternative] = []
    branch_checkpoints: list[ParserContinuation] = []
    for alternative in choice.alternatives:
        branch_guard = arena.and_(inherited_guard, alternative.guard)
        if arena.satisfiable(branch_guard) is Proof.NO:
            continue
        branch_unit = deepcopy(common_unit)
        branch_loop = _last_unit_do_loop(branch_unit)
        if branch_loop is None:
            raise GuardedParseError("forked DO arm lost its owning loop")
        branch_before = len(branch_loop.body)
        diagnostic: NoSourceDiagnostic | SourceSyntaxDiagnostic = NoSourceDiagnostic()
        try:
            branch_unit, branch_checkpoint, branch_trailing = _parse_open_do_choice(
                alternative.items, branch_unit, current, arena,
                source_path, free_format, branch_guard, allow_open_end=True)
            branch_loop = _last_unit_do_loop(branch_unit)
            if branch_loop is None:
                raise GuardedParseError("forked DO arm lost its owning loop")
            if branch_trailing:
                raise GuardedParseError(
                    "DO arm closed its unit before the shared continuation")
        except GuardedParseError as error:
            diagnostic = _arm_diagnostic(
                error, alternative.items, choice, branch_guard)
            branch_unit = deepcopy(common_unit)
            branch_loop = _last_unit_do_loop(branch_unit)
            assert branch_loop is not None
            branch_checkpoint = current
        if branch_checkpoint.open_construct_stack != ("DO",):
            diagnostic = _arm_diagnostic(
                GuardedParseError(
                    "this DO arm closes the loop before its shared continuation"),
                alternative.items, choice, branch_guard)
            branch_unit = deepcopy(common_unit)
            branch_loop = _last_unit_do_loop(branch_unit)
            assert branch_loop is not None
            branch_checkpoint = current
        alternative_nodes.append(GuardedSyntaxAlternative(
            branch_guard, tuple(branch_loop.body[branch_before:]), diagnostic))
        branch_checkpoints.append(branch_checkpoint)
    if not branch_checkpoints:
        raise GuardedParseError("DO choice has no satisfiable alternative")
    if any(_checkpoint_context(branch) != _checkpoint_context(branch_checkpoints[0])
           for branch in branch_checkpoints[1:]):
        raise GuardedParseError(
            "DO statement arms leave different parser contexts; this bounded "
            "DO-body fork supports context-preserving statements")
    loop.body.append(GuardedSyntaxChoice(
        choice.continuation_key, tuple(alternative_nodes)))
    return _parse_open_do_choice(
        suffix, common_unit, branch_checkpoints[0], arena,
        source_path, free_format, inherited_guard, allow_open_end=allow_open_end)


def _raise_parser_diagnostics(parser: FortranParser, context: str) -> None:
    messages = list(parser.errors)
    messages.extend(
        diagnostic.message for diagnostic in parser.diagnostics.diagnostics
        if diagnostic.severity is DiagnosticSeverity.ERROR)
    if messages:
        raise GuardedParseError(f"{context}: {'; '.join(messages)}")


def _first_item_origin(items: tuple[object, ...]) -> OriginID | None:
    for item in items:
        if isinstance(item, SourceToken):
            return item.origin
        if isinstance(item, SourceChoice):
            for alternative in item.alternatives:
                origin = _first_item_origin(alternative.items)
                if origin is not None:
                    return origin
    return None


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
