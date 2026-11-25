"""Consume normalized source-token DAGs with the existing Fortran grammar."""

from __future__ import annotations

from copy import copy as _shallow_copy
from collections.abc import Callable, Sequence
from dataclasses import dataclass, fields, is_dataclass, replace
from typing import Any, TypeAlias, cast

from src.ast_nodes import (
    ASTNode, BlockData, DoLoop, Function, IfBlock, Module, Program,
    Submodule, Subroutine,
)
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_values import GuardID, NodeID, OriginID, SourceID
from src.hir.source_model import (
    ArmID, GuardDomainSnapshot, MacroExpansionArmID, NoSourceDiagnostic,
    NoSourceValue, SourceAlternativeID, SourceChoice, SourceDummyArgument,
    SourceFieldValueAlternative, SourceFieldValueChoice,
    SourceMappingEntry, SourceMappingValue, SourceScalarValue, SourceSequenceValue,
    SourceConditionalArmEvent, SourceSyntaxDiagnostic, SourceSyntaxValue,
    SourceToken, SourceTokenDAG,
    SourceUnitBodyPhase, source_field_value_choice_path,
    source_dummy_argument_path,
)
from src.diagnostics import DiagnosticSeverity
from src.lexer.lexer import FortranLexer, Token, TokenKind
from src.parser.parser import FortranParser, ParserContinuation, ParseError
from src.parser.production_cursor import (
    BranchCursor, CanonicalLexicalToken, CanonicalTokenChoice,
    ProductionCursor, ReadToken, SourceArmPathEntry,
)
from src.parser.production_machine import (
    ActivationAnchor, FrameTable, MachineScopeRef, MachineStackTable,
    ParserScopeKind, ParserScopeTable, ProductionMachine,
)
from src.parser.syntax_projection import SyntaxProjectionError, project_guarded_syntax
from src.parser.unit_kernel import UnitKernel
from src.parser.source_cursor_adapter import _adapt_fragment
from src.parser._expr_mixin import (
    NativeExpressionListSlot, NativeExpressionSlot, NativeTypeSelectorSlot,
)
from src.parser.production_values import SyntaxChoice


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
class _GuardedFieldValueToken:
    choice: SourceFieldValueChoice
    marker: str


@dataclass(frozen=True, slots=True)
class GuardedSyntaxProgram:
    source_id: SourceID
    items: tuple[GuardedSyntaxItem, ...]
    guard_domain: GuardDomainSnapshot
    native_expression_slots: tuple["GuardedNativeExpressionSlot", ...] = ()
    native_type_selector_slots: tuple["GuardedNativeTypeSelectorSlot", ...] = ()
    native_expression_list_slots: tuple["GuardedNativeExpressionListSlot", ...] = ()


@dataclass(frozen=True, slots=True)
class GuardedNativeExpressionSlot:
    """Transient exact production projection attached to its outer guard path."""

    slot: NativeExpressionSlot
    outer_guard: GuardID
    outer_arm_path: tuple[SourceArmPathEntry, ...]

    def __post_init__(self) -> None:
        if type(self.slot) is not NativeExpressionSlot:
            raise TypeError("guarded native expression slot requires the parser boundary record")
        if type(self.outer_guard) is not GuardID:
            raise TypeError("guarded native expression slot requires its outer source guard")


@dataclass(frozen=True, slots=True)
class GuardedNativeTypeSelectorSlot:
    """Transient exact selector production attached to its outer guard path."""

    slot: NativeTypeSelectorSlot
    outer_guard: GuardID
    outer_arm_path: tuple[SourceArmPathEntry, ...]

    def __post_init__(self) -> None:
        if type(self.slot) is not NativeTypeSelectorSlot:
            raise TypeError("guarded type selector slot requires the parser boundary record")
        if type(self.outer_guard) is not GuardID:
            raise TypeError("guarded type selector slot requires its outer source guard")
        if type(self.outer_arm_path) is not tuple or any(
                type(entry) is not SourceArmPathEntry for entry in self.outer_arm_path):
            raise TypeError("guarded native expression slot requires a closed source arm path")


@dataclass(frozen=True, slots=True)
class GuardedNativeExpressionListSlot:
    """Transient exact list projection attached to its outer guard path."""

    slot: NativeExpressionListSlot
    outer_guard: GuardID
    outer_arm_path: tuple[SourceArmPathEntry, ...]

    def __post_init__(self) -> None:
        if type(self.slot) is not NativeExpressionListSlot:
            raise TypeError("guarded native list slot requires its parser boundary record")
        if type(self.outer_guard) is not GuardID:
            raise TypeError("guarded native list slot requires its outer source guard")
        if type(self.outer_arm_path) is not tuple or any(
                type(entry) is not SourceArmPathEntry for entry in self.outer_arm_path):
            raise TypeError("guarded native list slot requires a closed source arm path")


ParserUnitNode: TypeAlias = Program | Subroutine | Function | BlockData | Module | Submodule


def _has_parsed_contained_units(unit: ParserUnitNode) -> bool:
    """Whether the open prefix has crossed this unit's CONTAINS production."""
    return bool(getattr(unit, "contains", ()))


def _attach_canonical_cursor(
    parser: FortranParser, items: tuple[object, ...], dag: SourceTokenDAG,
    source_path: str, active_guard: GuardID,
    source_arm_path: tuple[SourceArmPathEntry, ...],
) -> None:
    _set_parser_active_context(parser, active_guard, source_arm_path)
    if items and all(isinstance(item, SourceToken) for item in items):
        parser._production_cursor = ProductionCursor(_adapt_fragment(
            dag, cast(tuple, items), source_arm_path, source_path,
            dag.normalization, include_eof=True))


def _set_parser_active_context(
    parser: FortranParser,
    active_guard: GuardID,
    source_arm_path: tuple[SourceArmPathEntry, ...],
) -> None:
    """Keep parser execution context separate from a cursor fragment's provenance."""
    parser._production_active_guard = active_guard
    parser._production_active_source_paths = (source_arm_path,)


def _choice_unsupported_message(
    choice: SourceChoice, arena: GuardArena, reason: str,
) -> str:
    origin = _first_origin(choice)
    guards = tuple(
        arena.and_(arena.true(), alternative.guard).expression_key
        for alternative in choice.alternatives)
    return (
        f"{reason} at {origin.file_id.key[0]}:"
        f"{origin.source_span.start_line}:{origin.source_span.start_column} "
        f"under guards {guards!r}")


@dataclass(frozen=True, slots=True)
class _UnitParserWorkItem:
    guard: GuardID
    continuation: ParserContinuation
    active_unit: ParserUnitNode
    body_phase: SourceUnitBodyPhase
    open_construct_stack: tuple[str, ...]
    source_arm_path: tuple[SourceArmPathEntry, ...] = ()
    unit_entry_guard: GuardID | None = None
    unit_entry_arm_path: tuple[SourceArmPathEntry, ...] = ()


@dataclass(slots=True)
class _NativeSlotCollector:
    expression_slots: list[GuardedNativeExpressionSlot]
    type_selector_slots: list[GuardedNativeTypeSelectorSlot]
    expression_list_slots: list[GuardedNativeExpressionListSlot]
    source_choice_arm_ids: dict[
        tuple[str | int, ...], tuple[SourceArmPathEntry, ...]
    ]

    def __call__(
        self, parser: FortranParser, guard: GuardID,
        arm_path: tuple[SourceArmPathEntry, ...],
    ) -> None:
        for slot in getattr(parser, "_native_expression_slots", ()):
            if type(slot) is not NativeExpressionSlot:
                raise TypeError("parser published an unregistered native expression slot")
            self.expression_slots.append(GuardedNativeExpressionSlot(
                slot, guard, arm_path))
        for slot in getattr(parser, "_native_type_selector_slots", ()):
            if type(slot) is not NativeTypeSelectorSlot:
                raise TypeError("parser published an unregistered native type selector slot")
            self.type_selector_slots.append(GuardedNativeTypeSelectorSlot(
                slot, guard, arm_path))
        for slot in getattr(parser, "_native_expression_list_slots", ()):
            if type(slot) is not NativeExpressionListSlot:
                raise TypeError("parser published an unregistered native expression-list slot")
            self.expression_list_slots.append(GuardedNativeExpressionListSlot(
                slot, guard, arm_path))


class GuardedParseError(ValueError):
    """A source DAG cannot be consumed at the current grammar boundary."""


def _try_parse_with_unit_kernel(
    dag: SourceTokenDAG,
    source_path: str,
    arena: GuardArena,
) -> GuardedSyntaxProgram | None:
    """Parse a guarded SourceTokenDAG through the unified UnitKernel."""
    try:
        canonical_input = _adapt_fragment(
            dag, dag.items, (), source_path, dag.normalization, include_eof=True)
        cursor = BranchCursor(ProductionCursor(canonical_input))
        scope = MachineScopeRef(dag.source_id, source_path, 0)
        scopes = ParserScopeTable(scope)
        lexical_scope = scopes.intern(
            None, ParserScopeKind.FILE, ActivationAnchor(dag.source_id, ("file", source_path)))
        frames = FrameTable(scope)
        stacks = MachineStackTable(scope, frames)
        machine = ProductionMachine(frames, stacks, arena)
        completed = UnitKernel().parse_program_file(
            machine, cursor, lexical_scope, arena.true())
        if not completed or any(not c.completed or c.result is None for c in completed):
            return None
        for comp in completed:
            end_obs = comp.cursor.peek()
            if end_obs is not None and (
                    isinstance(end_obs, CanonicalTokenChoice) or end_obs.kind is not TokenKind.EOF):
                return None

        def _make_choice(
            key: tuple[str | int, ...],
            arms: tuple[tuple[GuardID, tuple[Any, ...]], ...],
        ) -> GuardedSyntaxChoice:
            return GuardedSyntaxChoice(
                key,
                tuple(GuardedSyntaxAlternative(g, items) for g, items in arms),
            )

        if len(completed) == 1:
            first_result = completed[0].result
            assert first_result is not None
            units = project_guarded_syntax(
                first_result,
                choice_factory=_make_choice,
                source_file=source_path,
            )
            if not isinstance(units, tuple):
                units = tuple(units) if isinstance(units, list) else (units,)
            return GuardedSyntaxProgram(dag.source_id, units, arena.snapshot())
        top_choice = next((it for it in dag.items if isinstance(it, SourceChoice)), None)
        top_key = top_choice.continuation_key if top_choice is not None else ("program-file", source_path)
        alts = []
        for comp in completed:
            comp_result = comp.result
            assert comp_result is not None
            comp_units = project_guarded_syntax(
                comp_result, choice_factory=_make_choice, source_file=source_path)
            if not isinstance(comp_units, tuple):
                comp_units = tuple(comp_units) if isinstance(comp_units, list) else (comp_units,)
            alts.append(GuardedSyntaxAlternative(comp.active_guard, comp_units))
        return GuardedSyntaxProgram(
            dag.source_id, (GuardedSyntaxChoice(top_key, tuple(alts)),), arena.snapshot())
    except (ValueError, NotImplementedError, TypeError, SyntaxProjectionError):
        return None


def parse_token_dag(
    dag: SourceTokenDAG, *, source_path: str, free_format: bool,
) -> GuardedSyntaxProgram:
    """Parse SourceTokenDAG alternatives through FortranParser productions.

    Alternatives are forked only from a completed parser checkpoint. The
    guarded AST node retains the source guards, while a common suffix is parsed
    once after all alternative continuations prove equivalent.
    """
    arena = GuardArena.from_snapshot(dag.guard_domain)
    source_arm_guards: dict[SourceAlternativeID, GuardID] = {
        event.payload.arm_id: event.guard
        for source_file in dag.source_bundle.files
        for event in source_file.events
        if isinstance(event.payload, SourceConditionalArmEvent)
    }
    slot_collector = _NativeSlotCollector(
        [], [], [], _source_choice_arm_ids(dag.items, source_arm_guards))
    native_expression_slots = slot_collector.expression_slots
    native_type_selector_slots = slot_collector.type_selector_slots
    native_expression_list_slots = slot_collector.expression_list_slots
    retain_native_slots = slot_collector
    first_choice_index = next((index for index, item in enumerate(dag.items)
                               if isinstance(item, SourceChoice)), None)
    dummy_kind = (_choice_dummy_list_kind(
        dag.items, first_choice_index, source_path, free_format)
        if first_choice_index is not None else None)
    if first_choice_index is not None and dummy_kind is not None:
        end_index = _dummy_list_close_index(
            dag.items, first_choice_index, source_path, free_format)
        if end_index is None:
            choice = dag.items[first_choice_index]
            assert isinstance(choice, SourceChoice)
            raise GuardedParseError(_choice_unsupported_message(
                choice, arena, "unterminated dummy-argument-list choice"))
        marked: list[object] = list(dag.items)
        marker_index = 0
        alt_return_offset = _dummy_alt_return_offset(
            dag.items, first_choice_index, source_path, free_format)
        for index in range(first_choice_index, end_index + 1):
            item = dag.items[index]
            if isinstance(item, SourceChoice):
                field_value = _parse_dummy_field_choice(
                    item, dummy_kind, source_path, True, arena,
                    alt_return_offset=alt_return_offset)
                marked[index] = _GuardedFieldValueToken(
                    field_value, f"source-field-value-{marker_index}")
                alt_return_offset = max(
                    alt_return_offset, _max_alt_return_count(field_value))
                marker_index += 1
        return parse_token_dag(
            replace(dag, items=cast(tuple, tuple(marked))),
            # The source DAG already applied fixed-card columns and joined
            # continuations. Re-lex its factored token fragments as logical
            # text so a fragment after a guarded field is not mistaken for
            # columns 1-6 of a new physical card.
            source_path=source_path, free_format=True)
    initial = FortranParser(
        [Token(TokenKind.EOF, "", 1, 1, source_path)], source_path)
    initial_checkpoint = initial.continuation_checkpoint()

    def parse_items(
        items: tuple[object, ...], checkpoint: ParserContinuation,
        inherited_guard: GuardID,
        inherited_arm_path: tuple[SourceArmPathEntry, ...] = (),
        terminal_file_context: bool = False,
    ) -> tuple[tuple[GuardedSyntaxItem, ...], ParserContinuation]:
        choice_index = next((index for index, item in enumerate(items)
                             if isinstance(item, SourceChoice)), None)
        if choice_index is None:
            tokens, field_values, alt_return_counts = _lex_parser_items(
                items, source_path, free_format)
            parser = FortranParser(tokens, source_path)
            _set_parser_active_context(parser, inherited_guard, inherited_arm_path)
            parser._guarded_field_values.update(field_values)
            parser._guarded_alt_return_counts.update(alt_return_counts)
            if items and all(isinstance(item, SourceToken) for item in items):
                canonical_input = _adapt_fragment(
                    dag,
                    cast(tuple, items),
                    inherited_arm_path,
                    source_path,
                    dag.normalization,
                    include_eof=True,
                )
                parser._production_cursor = ProductionCursor(canonical_input)
            parser.restore_continuation(replace(checkpoint, token_position=0))
            try:
                ast_units = tuple(parser.parse())
            except ParseError as error:
                raise GuardedParseError(str(error)) from error
            if parser.errors:
                raise GuardedParseError("; ".join(parser.errors))
            retain_native_slots(parser, inherited_guard, inherited_arm_path)
            return ast_units, parser.continuation_checkpoint()

        index = choice_index
        prefix = items[:index]
        choice = items[index]
        assert isinstance(choice, SourceChoice)
        suffix = items[index + 1:]
        prefix_ast, prefix_checkpoint = parse_items(
            prefix, checkpoint, inherited_guard, inherited_arm_path)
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
                alternative.items, prefix_checkpoint, branch_guard,
                inherited_arm_path + (SourceArmPathEntry(
                    alternative.arm_id, alternative.guard),))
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
            if suffix or not terminal_file_context:
                raise GuardedParseError(
                    "guarded alternatives leave different parser contexts; "
                    "no shared grammar continuation is available")
        choice_node = GuardedSyntaxChoice(
            choice.continuation_key, tuple(alternatives))
        suffix_ast, final_checkpoint = parse_items(
            suffix, end_checkpoints[0], inherited_guard, inherited_arm_path,
            terminal_file_context)
        return (*prefix_ast, choice_node, *suffix_ast), final_checkpoint

    if first_choice_index is not None and dummy_kind is None:
        canonical_input = _adapt_fragment(
            dag, dag.items, (), source_path, dag.normalization, include_eof=True)
        compatibility_tokens: list[Token] = []
        for cursor_item in canonical_input.items:
            if isinstance(cursor_item, ReadToken):
                if not isinstance(cursor_item.token, CanonicalLexicalToken):
                    raise TypeError("canonical source input contains a noncanonical lexer token")
                token = cursor_item.token
                compatibility_tokens.append(Token(
                    token.kind, token.value, token.line, token.col,
                    token.source_file))
            elif isinstance(cursor_item, CanonicalTokenChoice):
                origin = _first_origin(cursor_item.source_choice)
                compatibility_tokens.append(Token(
                    TokenKind.EOF, "", origin.source_span.start_line,
                    origin.source_span.start_column, source_path))
            else:
                raise TypeError("canonical input contains an unregistered cursor item")
        native_parser = FortranParser(compatibility_tokens, source_path)
        native_parser._production_cursor = ProductionCursor(canonical_input)
        try:
            native_units = tuple(native_parser.parse())
        except ParseError:
            native_units = ()
        cursor_position = native_parser.pos
        cursor_at_end = (canonical_input.items[cursor_position]
                         if 0 <= cursor_position < len(canonical_input.items)
                         else None)
        complete_source = (
            cursor_position == len(canonical_input.items) - 1
            and isinstance(cursor_at_end, ReadToken)
            and isinstance(cursor_at_end.token, CanonicalLexicalToken)
            and cursor_at_end.token.kind is TokenKind.EOF)
        parser_slots = tuple(getattr(native_parser, "_native_expression_slots", ()))
        native_choice_result = any(
            isinstance(slot.native_result.expression, SyntaxChoice)
            for slot in parser_slots if type(slot) is NativeExpressionSlot)
        if complete_source and not native_parser.errors:
            retain_native_slots(native_parser, arena.true(), ())
            return GuardedSyntaxProgram(
                dag.source_id, native_units, dag.guard_domain,
                tuple(native_expression_slots), tuple(native_type_selector_slots),
                tuple(native_expression_list_slots))
        if native_choice_result:
            raise GuardedParseError(
                "native expression choice did not consume its canonical common suffix")

    # Unit-body choices use the existing unit and statement productions. The
    # outer parser first consumes the common prefix, then the guarded driver
    # resumes `_parse_remaining_into_body` from its exact parser checkpoint.
    # This is deliberately separate from complete-unit choices below: an
    # active unit is part of the continuation and is copied per guard.
    first_choice = next((index for index, item in enumerate(dag.items)
                         if isinstance(item, SourceChoice)), None)
    if first_choice is not None:
        prefix = dag.items[:first_choice]
        prefix_tokens, field_values, alt_return_counts = _lex_parser_items(
            prefix, source_path, free_format)
        prefix_parser = FortranParser(prefix_tokens, source_path)
        prefix_parser._guarded_field_values.update(field_values)
        prefix_parser._guarded_alt_return_counts.update(alt_return_counts)
        if prefix and all(isinstance(item, SourceToken) for item in prefix):
            prefix_parser._production_cursor = ProductionCursor(_adapt_fragment(
                dag, cast(tuple, prefix), (), source_path, dag.normalization,
                include_eof=True))
        try:
            prefix_units = prefix_parser.parse()
        except ParseError as error:
            unified = _try_parse_with_unit_kernel(dag, source_path, arena)
            if unified is not None:
                return unified
            choice = dag.items[first_choice]
            assert isinstance(choice, SourceChoice)
            origin = _first_origin(choice)
            guard = choice.alternatives[0].guard
            raise GuardedParseError(
                "unsupported guarded choice inside an open grammar production "
                f"at {origin.file_id.key[0]}:{origin.source_span.start_line}:"
                f"{origin.source_span.start_column} under guard "
                f"{guard.expression_key!r}: {error}") from error
        retain_native_slots(prefix_parser, arena.true(), ())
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
        if active_unit is not None and _has_parsed_contained_units(active_unit):
            choice = dag.items[first_choice]
            assert isinstance(choice, SourceChoice)
            if (checkpoint.open_construct_stack
                    or _has_unclosed_dummy_header(
                        prefix, source_path, free_format)):
                unified = _try_parse_with_unit_kernel(dag, source_path, arena)
                if unified is not None:
                    return unified
                raise GuardedParseError(_choice_unsupported_message(
                    choice, arena,
                    "guarded choice in a CONTAINS procedure is not supported"))
            assert isinstance(active_unit, (Program, Subroutine, Function,
                                            Module, Submodule))
            contained = active_unit.contains[-1]
            assert isinstance(contained, (Program, Subroutine, Function,
                                          BlockData, Module, Submodule))
            completed_contained, _tail_checkpoint, trailing_units = (
                _parse_unit_body_dag(
                    dag.items[first_choice:],
                    _make_unit_work_item(arena.true(), contained, checkpoint),
                    arena, source_path, free_format, retain_native_slots, dag))
            active_unit.contains[-1] = completed_contained
            before_host_end = True
            for trailing in trailing_units:
                if before_host_end and isinstance(trailing, (Subroutine, Function)):
                    active_unit.contains.append(trailing)
                else:
                    before_host_end = False
                    prefix_units.append(trailing)
            return GuardedSyntaxProgram(
                dag.source_id, tuple(prefix_units), dag.guard_domain,
                tuple(native_expression_slots),
                tuple(native_type_selector_slots),
                tuple(native_expression_list_slots))
        dispatched = _dispatch_open_construct_choice(
            dag.items[first_choice:],
            active_unit,
            checkpoint,
            arena,
            source_path,
            free_format,
            arena.true(),
            dag,
            retain_native_slots,
        )
        if dispatched is not None:
            parsed_unit, _construct_checkpoint, trailing_units = dispatched
            prefix_units = [item for item in prefix_units if item is not active_unit]
            prefix_units.extend((parsed_unit, *trailing_units))
            return GuardedSyntaxProgram(
                dag.source_id, tuple(prefix_units), dag.guard_domain,
                tuple(native_expression_slots), tuple(native_type_selector_slots),
                tuple(native_expression_list_slots))
        if checkpoint.open_construct_stack:
            choice = dag.items[first_choice]
            assert isinstance(choice, SourceChoice)
            if (checkpoint.open_construct_stack[-1] == "TYPE"
                    and len(choice.alternatives) == 1):
                new_items = (
                    *dag.items[:first_choice],
                    *choice.alternatives[0].items,
                    *dag.items[first_choice + 1:],
                )
                return parse_token_dag(
                    replace(dag, items=new_items),
                    source_path=source_path,
                    free_format=free_format,
                )
            unified = _try_parse_with_unit_kernel(dag, source_path, arena)
            if unified is not None:
                return unified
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
                arena, source_path, free_format, retain_native_slots, dag)
            # The unit-body parser consumes through its END statement. Any
            # remaining units must have been included in the same token
            # segment, where the normal parser remains authoritative.
            prefix_units = [item for item in prefix_units if item is not active_unit]
            prefix_units.extend((parsed_unit, *trailing_units))
            return GuardedSyntaxProgram(
                dag.source_id, tuple(prefix_units), dag.guard_domain,
                tuple(native_expression_slots), tuple(native_type_selector_slots),
                tuple(native_expression_list_slots))

    parsed_items, _final_checkpoint = parse_items(
        dag.items, initial_checkpoint, arena.true(), terminal_file_context=True)
    return GuardedSyntaxProgram(
        dag.source_id, parsed_items, dag.guard_domain,
        tuple(native_expression_slots), tuple(native_type_selector_slots),
                tuple(native_expression_list_slots))


def _parse_unit_body_dag(
    items: tuple[object, ...], work_item: _UnitParserWorkItem,
    arena: GuardArena, source_path: str, free_format: bool,
    retain_slots: _NativeSlotCollector,
    dag: SourceTokenDAG,
) -> tuple[ParserUnitNode, ParserContinuation, tuple[ASTNode, ...]]:
    """Resume a unit body at statement boundaries and preserve guarded arms.

    The parser continuation owns all grammar registries; `unit` owns the
    mutable syntax accumulated so far. A choice forks both. Equal parser
    contexts share the following source suffix, while different contexts
    retain their guarded cursors and are compared for common syntax nodes.
    """
    unit = work_item.active_unit
    native_expression_slots = retain_slots.expression_slots
    native_type_selector_slots = retain_slots.type_selector_slots
    native_expression_list_slots = retain_slots.expression_list_slots
    source_choice_arm_ids = retain_slots.source_choice_arm_ids
    checkpoint = work_item.continuation
    inherited_guard = work_item.guard
    entry_guard = (
        work_item.unit_entry_guard
        if work_item.unit_entry_guard is not None
        else work_item.guard
    )
    entry_arm_path = (
        work_item.unit_entry_arm_path
        if work_item.unit_entry_guard is not None
        else work_item.source_arm_path
    )
    if work_item.open_construct_stack != checkpoint.open_construct_stack:
        raise GuardedParseError("parser work item construct stack is inconsistent")
    choice_index = next((index for index, item in enumerate(items)
                         if isinstance(item, SourceChoice)), None)
    prefix = items if choice_index is None else items[:choice_index]
    # The incoming unit is the exact parser carrier for slots captured by the
    # prefix parser. Branch callers provide their own deep copy when isolation
    # is needed, so retain this object as the common-prefix owner.
    active = unit
    entry_active_snapshot = _clone_unit_shell(active) if choice_index is not None else None
    pre_prefix_slots = (
        len(native_expression_slots),
        len(native_type_selector_slots),
        len(native_expression_list_slots),
    )
    parser = FortranParser([], source_path)
    _set_parser_active_context(parser, work_item.guard, work_item.source_arm_path)
    parser.restore_continuation(replace(checkpoint, token_position=0))
    if prefix:
        parser.tokens = _lex_source_tokens(
            _require_tokens(prefix), source_path, free_format)
        if all(isinstance(item, SourceToken) for item in prefix):
            parser._production_cursor = ProductionCursor(_adapt_fragment(
                dag, cast(tuple, prefix), work_item.source_arm_path,
                source_path, dag.normalization, include_eof=True))
        parser.pos = 0
        try:
            if isinstance(active, (Module, Submodule)):
                parser._parse_module_scope_body(active)
            else:
                parser._parse_remaining_into_body(_unit_body(active))
                if (isinstance(active, (Program, Subroutine, Function))
                        and not parser._production_closed
                        and parser.match(TokenKind.KEYWORD, "CONTAINS")):
                    parser._parse_contains_section(active)
        except ParseError as error:
            raise GuardedParseError(str(error)) from error
        if parser.errors:
            raise GuardedParseError("; ".join(parser.errors))
        retain_slots(parser, inherited_guard, work_item.source_arm_path)
        parser._native_expression_slots = []
        parser._native_type_selector_slots = []
        parser._native_expression_list_slots = []
        active_closed = parser._production_closed
        trailing_units: tuple[ASTNode, ...] = ()
        if parser._production_closed and parser.peek().kind is not TokenKind.EOF:
            _set_parser_active_context(parser, entry_guard, entry_arm_path)
            try:
                trailing_units = tuple(parser.parse())
            except ParseError as error:
                raise GuardedParseError(str(error)) from error
            if parser.errors:
                raise GuardedParseError("; ".join(parser.errors))
            retain_slots(parser, entry_guard, entry_arm_path)
    else:
        active_closed = False
        trailing_units = ()
    current_checkpoint = parser.continuation_checkpoint()
    if choice_index is None:
        return active, current_checkpoint, trailing_units
    if (active_closed
            and trailing_units
            and not current_checkpoint.production_closed
            and isinstance(trailing_units[-1], (
                Program, Subroutine, Function, BlockData, Module, Submodule))):
        choice = items[choice_index]
        assert isinstance(choice, SourceChoice)
        if (current_checkpoint.open_construct_stack
                or _has_unclosed_dummy_header(
                    prefix, source_path, free_format)):
            raise GuardedParseError(_choice_unsupported_message(
                choice, arena,
                "guarded choice in a CONTAINS procedure is not supported"))
        last_unit = trailing_units[-1]
        completed_last, tail_checkpoint, outer_trailing = _parse_unit_body_dag(
            items[choice_index:],
            _make_unit_work_item(
                entry_guard, last_unit, current_checkpoint,
                entry_arm_path,
                unit_entry_guard=entry_guard,
                unit_entry_arm_path=entry_arm_path),
            arena, source_path, free_format, retain_slots, dag)
        return (
            active,
            tail_checkpoint,
            (*trailing_units[:-1], completed_last, *outer_trailing),
        )
    if not active_closed and _has_parsed_contained_units(active):
        choice = items[choice_index]
        assert isinstance(choice, SourceChoice)
        if (current_checkpoint.open_construct_stack
                or _has_unclosed_dummy_header(
                    prefix, source_path, free_format)):
            raise GuardedParseError(_choice_unsupported_message(
                choice, arena,
                "guarded choice in a CONTAINS procedure is not supported"))
        assert isinstance(active, (Program, Subroutine, Function,
                                   Module, Submodule))
        contained = active.contains[-1]
        assert isinstance(contained, (Program, Subroutine, Function,
                                      BlockData, Module, Submodule))
        completed_contained, tail_checkpoint, outer_trailing = _parse_unit_body_dag(
            items[choice_index:],
            _make_unit_work_item(
                inherited_guard, contained, current_checkpoint,
                work_item.source_arm_path,
                unit_entry_guard=entry_guard,
                unit_entry_arm_path=entry_arm_path),
            arena, source_path, free_format, retain_slots, dag)
        active.contains[-1] = completed_contained
        before_host_end = True
        unit_trailing: list[ASTNode] = []
        for trailing in outer_trailing:
            if before_host_end and isinstance(trailing, (Subroutine, Function)):
                active.contains.append(trailing)
            else:
                before_host_end = False
                unit_trailing.append(trailing)
        return active, tail_checkpoint, tuple(unit_trailing)
    if current_checkpoint.open_construct_stack:
        dispatched = _dispatch_open_construct_choice(
            items[choice_index:],
            active,
            current_checkpoint,
            arena,
            source_path,
            free_format,
            inherited_guard,
            dag,
            retain_slots,
            work_item.source_arm_path,
        )
        if dispatched is not None:
            return dispatched
        choice = items[choice_index]
        assert isinstance(choice, SourceChoice)
        if (current_checkpoint.open_construct_stack[-1] == "TYPE"
                and len(choice.alternatives) == 1
                and entry_active_snapshot is not None):
            del native_expression_slots[pre_prefix_slots[0]:]
            del native_type_selector_slots[pre_prefix_slots[1]:]
            del native_expression_list_slots[pre_prefix_slots[2]:]
            return _parse_unit_body_dag(
                (*prefix, *choice.alternatives[0].items, *items[choice_index + 1:]),
                _make_unit_work_item(
                    inherited_guard,
                    entry_active_snapshot,
                    checkpoint,
                    work_item.source_arm_path,
                    unit_entry_guard=entry_guard,
                    unit_entry_arm_path=entry_arm_path,
                ),
                arena,
                source_path,
                free_format,
                retain_slots,
                dag,
            )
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
    base_contains_count = len(getattr(active, "contains", []) or [])
    branch_units: list[ParserUnitNode] = []
    branch_checkpoints: list[ParserContinuation] = []
    branch_guards: list[GuardID] = []
    branch_paths: list[tuple[SourceArmPathEntry, ...]] = []
    branch_diagnostics: list[NoSourceDiagnostic | SourceSyntaxDiagnostic] = []
    branch_slot_starts: list[tuple[int, int, int] | None] = []

    for alternative in choice.alternatives:
        branch_guard = arena.and_(inherited_guard, alternative.guard)
        if arena.satisfiable(branch_guard) is Proof.NO:
            continue
        branch_slot_starts.append((
            len(native_expression_slots), len(native_type_selector_slots),
            len(native_expression_list_slots)))
        branch_path = work_item.source_arm_path + (SourceArmPathEntry(
            alternative.arm_id, alternative.guard),)
        diagnostic: NoSourceDiagnostic | SourceSyntaxDiagnostic = NoSourceDiagnostic()
        try:
            branch_unit, branch_checkpoint, branch_trailing = _parse_unit_body_dag(
                alternative.items,
                _make_unit_work_item(
                    branch_guard, _clone_unit_shell(active), current_checkpoint,
                    branch_path,
                    unit_entry_guard=entry_guard,
                    unit_entry_arm_path=entry_arm_path),
                arena, source_path, free_format, retain_slots, dag)
            if branch_trailing:
                raise GuardedParseError(
                    "guarded unit-body arm closes its unit before the choice "
                    "continuation; top-level alternatives must start at the "
                    "unit boundary")
            extra_contains = getattr(branch_unit, "contains", None)
            if isinstance(extra_contains, list) and len(extra_contains) > base_contains_count:
                moved = list(extra_contains[base_contains_count:])
                del extra_contains[base_contains_count:]
                _unit_body(branch_unit).extend(moved)
        except GuardedParseError as error:
            branch_unit = _clone_unit_shell(active)
            branch_checkpoint = current_checkpoint
            diagnostic = _arm_diagnostic(
                error, alternative.items, choice, branch_guard)
        branch_units.append(branch_unit)
        branch_checkpoints.append(branch_checkpoint)
        branch_guards.append(branch_guard)
        branch_paths.append(branch_path)
        branch_diagnostics.append(diagnostic)
    if not branch_units:
        raise GuardedParseError("source choice has no satisfiable alternative")

    suffix_items: list[tuple[ASTNode, ...]] = []
    divergent_trailing: list[tuple[ASTNode, ...]] = []
    divergent_units: list[ParserUnitNode] = []
    divergent_slot_ranges: list[tuple[tuple[int, int], tuple[int, int], tuple[int, int]]] = []
    covered = arena.or_(*branch_guards)
    uncovered = arena.and_(inherited_guard, arena.not_(covered))
    has_implicit_fallthrough = arena.satisfiable(uncovered) is not Proof.NO
    if suffix:
        all_checkpoints = (
            [*branch_checkpoints, current_checkpoint]
            if has_implicit_fallthrough
            else branch_checkpoints
        )
        contexts_equal = all(
            _checkpoint_context(item) == _checkpoint_context(all_checkpoints[0])
            for item in all_checkpoints[1:])
        if contexts_equal:
            suffix_base = _clone_unit_shell(active)
            suffix_base.body = list(base_body)
            common_unit, common_checkpoint, common_trailing = _parse_unit_body_dag(
                suffix, _make_unit_work_item(
                    inherited_guard, suffix_base, branch_checkpoints[0],
                    work_item.source_arm_path,
                    unit_entry_guard=entry_guard,
                    unit_entry_arm_path=entry_arm_path),
                arena, source_path, free_format, retain_slots, dag)
            added = tuple(_unit_body(common_unit)[base_count:])
            syntax_choice = GuardedSyntaxChoice(
                choice.continuation_key,
                tuple(GuardedSyntaxAlternative(
                    guard,
                    tuple(_unit_body(branch)[base_count:]), diagnostic)
                    for guard, branch, diagnostic in zip(
                        branch_guards, branch_units, branch_diagnostics)))
            final_unit = active
            final_unit.body = [*base_body, syntax_choice, *added]
            if isinstance(final_unit, (Program, Subroutine, Function, Module,
                                       Submodule)):
                assert isinstance(common_unit, (Program, Subroutine, Function,
                                                Module, Submodule))
                final_unit.contains = list(common_unit.contains)
            return final_unit, common_checkpoint, common_trailing
        if has_implicit_fallthrough:
            branch_units.append(_clone_unit_shell(active))
            branch_checkpoints.append(current_checkpoint)
            branch_guards.append(uncovered)
            branch_paths.append(work_item.source_arm_path)
            branch_diagnostics.append(NoSourceDiagnostic())
            branch_slot_starts.append(None)
        for branch, branch_checkpoint, branch_guard, branch_path in zip(
                branch_units, branch_checkpoints, branch_guards, branch_paths):
            branch_start_count = len(_unit_body(branch))
            slot_start = branch_slot_starts[len(suffix_items)]
            if slot_start is None:
                expression_start = len(native_expression_slots)
                selector_start = len(native_type_selector_slots)
                expression_list_start = len(native_expression_list_slots)
            else:
                expression_start, selector_start, expression_list_start = slot_start
            completed, _completed_checkpoint, completed_trailing = _parse_unit_body_dag(
                suffix, _make_unit_work_item(
                    branch_guard, _clone_unit_shell(branch), branch_checkpoint,
                    branch_path,
                    unit_entry_guard=entry_guard,
                    unit_entry_arm_path=entry_arm_path),
                arena, source_path, free_format, retain_slots, dag)
            expression_end = len(native_expression_slots)
            selector_end = len(native_type_selector_slots)
            expression_list_end = len(native_expression_list_slots)
            divergent_units.append(completed)
            divergent_slot_ranges.append((
                (expression_start, expression_end),
                (selector_start, selector_end),
                (expression_list_start, expression_list_end),
            ))
            suffix_items.append(tuple(_unit_body(completed)[branch_start_count:]))
            divergent_trailing.append(completed_trailing)
    else:
        suffix_items = [() for _ in branch_units]
        for slot_start in branch_slot_starts:
            if slot_start is None:
                expression_start = len(native_expression_slots)
                selector_start = len(native_type_selector_slots)
                expression_list_start = len(native_expression_list_slots)
            else:
                expression_start, selector_start, expression_list_start = slot_start
            divergent_slot_ranges.append((
                (expression_start, len(native_expression_slots)),
                (selector_start, len(native_type_selector_slots)),
                (expression_list_start, len(native_expression_list_slots)),
            ))

    branch_deltas = [tuple(_unit_body(branch)[base_count:])
                     for branch in branch_units]
    if suffix:
        branch_deltas = [(*delta, *tail)
                         for delta, tail in zip(branch_deltas, suffix_items)]
    common_suffix = _common_ast_suffix(branch_deltas, source_choice_arm_ids)
    alternatives = tuple(
        GuardedSyntaxAlternative(guard, delta[:len(delta) - len(common_suffix)]
                                 if common_suffix else delta, diagnostic)
        for guard, delta, diagnostic in zip(
            branch_guards, branch_deltas, branch_diagnostics))
    syntax_choice = GuardedSyntaxChoice(choice.continuation_key, alternatives)
    final_unit = active
    final_unit.body = [*base_body, syntax_choice, *common_suffix]
    canonical_trailing = divergent_trailing[0] if divergent_trailing else trailing_units
    # The syntax retains all divergent guard contexts. After the containing
    # unit closes, the next unit parser resets unit-local registries; retain a
    # branch checkpoint only as the local continuation token.
    if divergent_trailing or common_suffix:
        if divergent_trailing:
            canonical_trailing = divergent_trailing[0]
            if any(not _ast_sequences_equal(
                    canonical_trailing, other, source_choice_arm_ids)
                   for other in divergent_trailing[1:]):
                raise GuardedParseError(
                    "context-divergent unit arms leave different top-level syntax "
                    "after the shared unit boundary")
            canonical_contains = tuple(getattr(divergent_units[0], "contains", ()))
            if any(not _ast_sequences_equal(
                    canonical_contains, tuple(getattr(unit, "contains", ())),
                    source_choice_arm_ids)
                   for unit in divergent_units[1:]):
                raise GuardedParseError(
                    "context-divergent unit arms leave different contained-unit syntax")

        # Syntax and native slots from each arm must be rebound together when
        # a converged suffix is represented once outside the source choice.
        if divergent_trailing:
            canonical_trailing = divergent_trailing[0]
            canonical_contains = tuple(getattr(divergent_units[0], "contains", ()))

        # The parser has to resume a changed context separately for each arm.
        # Once those parses converge to the same AST, the common suffix,
        # contained procedures, and following top-level units are represented
        # only once in the returned tree. Keep only their canonical slots and
        # bind those slots to the parent's guard context; the other per-arm
        # copies are parser work products, not syntax in the final tree.
        branch_shared_contexts: list[
            dict[int, tuple[GuardID, tuple[SourceArmPathEntry, ...]]]
        ] = []
        for branch_index, _ranges in enumerate(divergent_slot_ranges):
            branch_contains = tuple(getattr(
                divergent_units[branch_index], "contains", ())) if divergent_units else ()
            branch_tail = (divergent_trailing[branch_index]
                           if divergent_trailing else ())
            branch_common_suffix = (
                branch_deltas[branch_index][-len(common_suffix):]
                if common_suffix else ())
            shared_ctx = _ast_projection_contexts(
                (*branch_common_suffix, *branch_contains),
                inherited_guard, work_item.source_arm_path, arena,
                source_choice_arm_ids)
            if branch_tail:
                shared_ctx.update(_ast_projection_contexts(
                    branch_tail, entry_guard, entry_arm_path, arena,
                    source_choice_arm_ids))
            branch_shared_contexts.append(shared_ctx)
        _normalize_converged_slots(
            native_expression_slots, [ranges[0] for ranges in divergent_slot_ranges],
            branch_shared_contexts, "projected")
        _normalize_converged_slots(
            native_type_selector_slots, [ranges[1] for ranges in divergent_slot_ranges],
            branch_shared_contexts, "owner")
        _normalize_converged_slots(
            native_expression_list_slots,
            [ranges[2] for ranges in divergent_slot_ranges],
            branch_shared_contexts, "projected")
        rebound_suffix = _rebind_converged_syntax(
            common_suffix, inherited_guard, arena, source_choice_arm_ids)
        final_unit.body = [*base_body, syntax_choice, *rebound_suffix]
        if divergent_trailing:
            canonical_contains = cast(tuple[ASTNode, ...], _rebind_converged_syntax(
                canonical_contains, inherited_guard, arena, source_choice_arm_ids))
            canonical_trailing = cast(tuple[ASTNode, ...], _rebind_converged_syntax(
                canonical_trailing, entry_guard, arena, source_choice_arm_ids))
            if hasattr(final_unit := active, "contains"):
                final_unit.contains = list(canonical_contains)
    return final_unit, branch_checkpoints[0], canonical_trailing


def _convergence_record_encoder(
    source_choice_arm_ids: dict[
        tuple[str | int, ...], tuple[SourceArmPathEntry, ...]
    ] | None,
) -> Callable[[Any], Any] | None:
    if source_choice_arm_ids is None:
        return None
    from src.ast_nodes import ast_node_to_dict

    def encode(node: Any) -> Any:
        if isinstance(node, GuardedSyntaxChoice):
            arm_entries = source_choice_arm_ids.get(node.continuation_key, ())
            if len(arm_entries) != len(node.alternatives):
                return node
            return {
                "__type__": "GuardedSyntaxChoice",
                "continuation_key": node.continuation_key,
                "alternatives": [
                    {
                        "arm_id": arm_entry.arm_id,
                        "guard": arm_entry.guard.expression_key,
                        "items": [
                            ast_node_to_dict(child, encode)
                            for child in alternative.items
                        ],
                        "diagnostic": ast_node_to_dict(alternative.diagnostic, encode),
                    }
                    for alternative, arm_entry in zip(node.alternatives, arm_entries)
                ],
            }
        return node

    return encode


def _common_ast_suffix(
    branches: Sequence[Sequence[object]],
    source_choice_arm_ids: dict[
        tuple[str | int, ...], tuple[SourceArmPathEntry, ...]
    ] | None = None,
) -> tuple[object, ...]:
    if not branches:
        return ()
    from src.ast_nodes import ast_node_to_dict

    encoder = _convergence_record_encoder(source_choice_arm_ids)
    count = 0
    shortest = min(len(branch) for branch in branches)
    while count < shortest:
        candidate = ast_node_to_dict(branches[0][-count - 1], encoder)
        if any(ast_node_to_dict(branch[-count - 1], encoder) != candidate
               for branch in branches[1:]):
            break
        count += 1
    return tuple(branches[0][len(branches[0]) - count:]) if count else ()


def _rebind_converged_syntax(
    values: Sequence[object],
    active_guard: GuardID,
    arena: GuardArena | None,
    source_choice_arm_ids: dict[
        tuple[str | int, ...], tuple[SourceArmPathEntry, ...]
    ],
) -> tuple[object, ...]:
    """Rebind nested choice guards inside converged syntax to parent context."""
    def rebind_value(value: Any, guard: GuardID) -> Any:
        if isinstance(value, GuardedSyntaxChoice):
            arm_entries = source_choice_arm_ids.get(value.continuation_key, ())
            if len(arm_entries) != len(value.alternatives):
                raise GuardedParseError(
                    "guarded syntax choice has no matching source arm identities")
            alternatives: list[GuardedSyntaxAlternative] = []
            for alternative, arm_entry in zip(value.alternatives, arm_entries):
                arm_guard = (
                    arena.and_(guard, arm_entry.guard)
                    if arena is not None else arm_entry.guard)
                rebound_items = cast(tuple[GuardedSyntaxItem, ...], _rebind_converged_syntax(
                    alternative.items, arm_guard, arena, source_choice_arm_ids))
                alternatives.append(GuardedSyntaxAlternative(
                    arm_guard, rebound_items, alternative.diagnostic))
            return GuardedSyntaxChoice(value.continuation_key, tuple(alternatives))
        if isinstance(value, ASTNode):
            for node_field in fields(value):
                field_value = getattr(value, node_field.name)
                if isinstance(field_value, list):
                    field_value[:] = [
                        rebind_value(child, guard) for child in field_value
                    ]
                elif isinstance(field_value, (tuple, GuardedSyntaxChoice, ASTNode)):
                    updated = rebind_value(field_value, guard)
                    if updated is not field_value:
                        setattr(value, node_field.name, updated)
            return value
        if isinstance(value, list):
            value[:] = [rebind_value(child, guard) for child in value]
            return value
        if isinstance(value, tuple):
            return tuple(rebind_value(child, guard) for child in value)
        return value

    return tuple(rebind_value(item, active_guard) for item in values)


def _ast_projection_contexts(
    values: Sequence[object], guard: GuardID,
    arm_path: tuple[SourceArmPathEntry, ...], arena: GuardArena | None,
    source_choice_arm_ids: dict[
        tuple[str | int, ...], tuple[SourceArmPathEntry, ...]
    ],
) -> dict[int, tuple[GuardID, tuple[SourceArmPathEntry, ...]]]:
    """Map converged AST identities to their actual nested guard contexts."""
    contexts: dict[int, tuple[GuardID, tuple[SourceArmPathEntry, ...]]] = {}

    def visit(value: object, active_guard: GuardID,
              active_arm_path: tuple[SourceArmPathEntry, ...]) -> None:
        if isinstance(value, GuardedSyntaxChoice):
            contexts[id(value)] = (active_guard, active_arm_path)
            arm_entries = source_choice_arm_ids.get(value.continuation_key, ())
            if len(arm_entries) != len(value.alternatives):
                raise GuardedParseError(
                    "guarded syntax choice has no matching source arm identities")
            for alternative, arm_entry in zip(value.alternatives, arm_entries):
                alternative_guard = (
                    arena.and_(active_guard, arm_entry.guard)
                    if arena is not None else arm_entry.guard)
                alternative_path = active_arm_path + (arm_entry,)
                for child in alternative.items:
                    visit(child, alternative_guard, alternative_path)
            return
        if isinstance(value, ASTNode):
            if id(value) in contexts:
                return
            contexts[id(value)] = (active_guard, active_arm_path)
            for field in fields(value):
                visit(getattr(value, field.name), active_guard, active_arm_path)
        elif isinstance(value, (list, tuple)):
            contexts[id(value)] = (active_guard, active_arm_path)
            for child in value:
                visit(child, active_guard, active_arm_path)
        elif isinstance(value, dict):
            contexts[id(value)] = (active_guard, active_arm_path)
            for child in value.values():
                visit(child, active_guard, active_arm_path)
        elif is_dataclass(value) and not isinstance(value, type):
            if id(value) in contexts:
                return
            contexts[id(value)] = (active_guard, active_arm_path)
            for field in fields(value):
                visit(getattr(value, field.name), active_guard, active_arm_path)

    for value in values:
        visit(value, guard, arm_path)
    return contexts


def _source_choice_arm_ids(
    items: Sequence[object],
    source_arm_guards: dict[SourceAlternativeID, GuardID],
) -> dict[
    tuple[str | int, ...], tuple[SourceArmPathEntry, ...]
]:
    """Index source arm identities by the continuation key retained by Parser."""
    choices: dict[
        tuple[str | int, ...], tuple[SourceArmPathEntry, ...]
    ] = {}

    def visit(sequence: Sequence[object]) -> None:
        for item in sequence:
            if not isinstance(item, SourceChoice):
                continue
            arm_entries = tuple(
                SourceArmPathEntry(
                    alternative.arm_id,
                    source_arm_guards.get(alternative.arm_id, alternative.guard))
                for alternative in item.alternatives
            )
            previous = choices.setdefault(item.continuation_key, arm_entries)
            if previous != arm_entries:
                raise GuardedParseError(
                    "source continuation key identifies different arm identities")
            for alternative in item.alternatives:
                visit(alternative.items)

    visit(items)
    return choices


def _normalize_converged_slots(
    collection: list[Any],
    ranges: Sequence[tuple[int, int]],
    shared_contexts: Sequence[dict[int, tuple[GuardID, tuple[SourceArmPathEntry, ...]]]],
    projection: str,
) -> None:
    replacements: dict[int, Any] = {}
    discarded: set[int] = set()
    for branch_index, ((start, end), branch_contexts) in enumerate(
            zip(ranges, shared_contexts)):
        for slot_index in range(start, end):
            guarded_slot = collection[slot_index]
            target = getattr(guarded_slot.slot, projection)
            context = branch_contexts.get(id(target))
            if context is None and hasattr(guarded_slot.slot, "owner"):
                context = branch_contexts.get(id(guarded_slot.slot.owner))
            if context is None:
                continue
            if branch_index:
                discarded.add(slot_index)
            else:
                guard, arm_path = context
                replacements[slot_index] = replace(
                    guarded_slot,
                    slot=replace(guarded_slot.slot, active_guard=guard),
                    outer_guard=guard,
                    outer_arm_path=arm_path,
                )
    collection[:] = [
        replacements.get(index, slot)
        for index, slot in enumerate(collection)
        if index not in discarded
    ]


def _ast_sequences_equal(
    left: tuple[object, ...],
    right: tuple[object, ...],
    source_choice_arm_ids: dict[
        tuple[str | int, ...], tuple[SourceArmPathEntry, ...]
    ] | None = None,
) -> bool:
    from src.ast_nodes import ast_node_to_dict
    encoder = _convergence_record_encoder(source_choice_arm_ids)
    return tuple(ast_node_to_dict(item, encoder) for item in left) == tuple(
        ast_node_to_dict(item, encoder) for item in right)


def _make_unit_work_item(guard: GuardID, unit: ParserUnitNode,
                         continuation: ParserContinuation,
                         source_arm_path: tuple[SourceArmPathEntry, ...] = (),
                         *,
                         unit_entry_guard: GuardID | None = None,
                         unit_entry_arm_path: tuple[SourceArmPathEntry, ...] = (),
                         ) -> _UnitParserWorkItem:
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
                               continuation.open_construct_stack, source_arm_path,
                               unit_entry_guard=unit_entry_guard,
                               unit_entry_arm_path=unit_entry_arm_path)


def _arm_diagnostic(error: GuardedParseError, items: tuple[object, ...],
                    choice: SourceChoice, guard: GuardID) -> SourceSyntaxDiagnostic:
    origin = _first_item_origin(items) or _first_origin(choice)
    del guard  # Guard identity is the enclosing alternative's typed field.
    return SourceSyntaxDiagnostic(origin, str(error))


def _unit_body(unit: ParserUnitNode) -> list[ASTNode]:
    if isinstance(unit, (Program, Subroutine, Function, BlockData, Module, Submodule)):
        return unit.body
    raise GuardedParseError(f"{type(unit).__name__} has no resumable unit body")


def _clone_unit_shell(unit: ParserUnitNode) -> ParserUnitNode:
    """Shallow-clone a parser unit carrier, isolating only its mutable container lists."""
    cloned = _shallow_copy(unit)
    if hasattr(unit, "body") and isinstance(unit.body, list):
        cloned.body = list(unit.body)
    if isinstance(unit, (Program, Subroutine, Function, Module, Submodule)):
        assert isinstance(cloned, (Program, Subroutine, Function, Module, Submodule))
        cloned.contains = list(unit.contains)
    return cloned


def _clone_open_construct_unit(unit: ParserUnitNode, kind: str) -> ParserUnitNode:
    """Shallow-clone a unit carrier and its tail open DO or IF construct containers."""
    cloned = _clone_unit_shell(unit)
    body = _unit_body(cloned)
    if not body:
        return cloned
    if kind == "DO":
        if isinstance(body[-1], DoLoop):
            loop = _shallow_copy(body[-1])
            loop.body = list(loop.body)
            body[-1] = loop
        return cloned
    if isinstance(body[-1], IfBlock):
        ifb = _shallow_copy(body[-1])
        ifb.then_body = list(ifb.then_body)
        ifb.else_body = list(ifb.else_body)
        ifb.else_if_blocks = [
            _clone_elseif_block(eif) for eif in ifb.else_if_blocks
        ]
        body[-1] = ifb
    return cloned


def _clone_elseif_block(eif: IfBlock) -> IfBlock:
    cloned = _shallow_copy(eif)
    cloned.then_body = list(eif.then_body)
    return cloned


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


@dataclass(frozen=True)
class _OpenConstructSpec:
    kind: str
    construct_name: str
    expected_stack: tuple[str, ...]
    expected_if_branch: tuple[str, ...]
    transition_branches: tuple[tuple[str, ...], ...]
    supports_closed_resume: bool
    continue_shared_on_close: bool
    missing_owner_msg: str
    lost_owner_msg: str
    unclosed_msg: str
    prefix_label: str
    prefix_leave_msg: str
    arm_close_msg: str
    arm_leave_msg: str
    divergent_msg: str


def _locate_open_owner(
    unit: ParserUnitNode,
    kind: str,
) -> tuple[ASTNode, ASTNode, list[ASTNode]] | None:
    if kind == "DO":
        loop = _last_unit_do_loop(unit)
        return (loop, loop, loop.body) if loop is not None else None
    if kind == "IF_THEN":
        ifb = _last_unit_then_if(unit)
        return (ifb, ifb, ifb.then_body) if ifb is not None else None
    if kind == "IF_ELSE":
        ifb = _last_unit_else_if(unit)
        return (ifb, ifb, ifb.else_body) if ifb is not None else None
    if kind == "IF_ELSEIF":
        pair = _last_unit_elseif_branch(unit)
        return (pair[0], pair[1], pair[1].then_body) if pair is not None else None
    return None


def _parse_open_prefix(
    parser: FortranParser,
    kind: str,
    root: ASTNode,
    branch_node: ASTNode,
    target_body: list[ASTNode],
    *,
    allow_open_end: bool,
    has_choice: bool,
) -> None:
    if kind == "DO":
        assert isinstance(root, DoLoop)
        parser._parse_do_body(target_body, root.label, already_open=True)
    elif kind == "IF_THEN":
        assert isinstance(root, IfBlock)
        if allow_open_end:
            parser._parse_if_then_fragment(target_body)
        else:
            parser._parse_block_if_body(root)
    elif kind == "IF_ELSE":
        assert isinstance(root, IfBlock)
        parser._parse_if_else_fragment(root, close_if=not allow_open_end and not has_choice)
    elif kind == "IF_ELSEIF":
        assert isinstance(root, IfBlock) and isinstance(branch_node, IfBlock)
        if not has_choice and not allow_open_end:
            parser._continue_if_elseif(root, branch_node)
        else:
            parser._parse_if_elseif_fragment(branch_node)


_OPEN_CONSTRUCT_SPECS: tuple[_OpenConstructSpec, ...] = (
    _OpenConstructSpec(
        kind="DO",
        construct_name="DO",
        expected_stack=("DO",),
        expected_if_branch=(),
        transition_branches=(),
        supports_closed_resume=True,
        continue_shared_on_close=False,
        missing_owner_msg="open DO choice has no owning unit-body loop",
        lost_owner_msg="forked DO arm lost its owning loop",
        unclosed_msg="source ended before the open DO construct closed",
        prefix_label="common DO prefix",
        prefix_leave_msg="DO continuation prefix closes or changes the active construct before its guarded choice",
        arm_close_msg="DO arm closed its unit before the shared continuation",
        arm_leave_msg="this DO arm closes the loop before its shared continuation",
        divergent_msg="DO statement arms leave different parser contexts; this bounded DO-body fork supports context-preserving statements",
    ),
    _OpenConstructSpec(
        kind="IF_THEN",
        construct_name="IF",
        expected_stack=("IF",),
        expected_if_branch=("THEN",),
        transition_branches=(("ELSEIF",), ("ELSE",)),
        supports_closed_resume=True,
        continue_shared_on_close=False,
        missing_owner_msg="open IF choice has no owning direct THEN block",
        lost_owner_msg="forked IF arm lost its owning THEN block",
        unclosed_msg="source ended before the open IF construct closed",
        prefix_label="common IF prefix",
        prefix_leave_msg="IF continuation prefix leaves the direct THEN body before its choice",
        arm_close_msg="IF arm closed its unit before the shared continuation",
        arm_leave_msg="this IF arm leaves the THEN body before its shared continuation",
        divergent_msg="this bounded THEN-body fork supports context-preserving statements",
    ),
    _OpenConstructSpec(
        kind="IF_ELSE",
        construct_name="IF",
        expected_stack=("IF",),
        expected_if_branch=("ELSE",),
        transition_branches=(),
        supports_closed_resume=True,
        continue_shared_on_close=False,
        missing_owner_msg="open IF choice has no owning ELSE block",
        lost_owner_msg="forked IF arm lost its owning ELSE block",
        unclosed_msg="source ended before the open ELSE/IF construct closed",
        prefix_label="common IF ELSE prefix",
        prefix_leave_msg="IF continuation prefix leaves the direct ELSE body before its choice",
        arm_close_msg="IF ELSE arm closed its unit before the shared continuation",
        arm_leave_msg="this IF arm leaves the ELSE body before its shared continuation",
        divergent_msg="this bounded ELSE-body fork supports context-preserving statements",
    ),
    _OpenConstructSpec(
        kind="IF_ELSEIF",
        construct_name="IF",
        expected_stack=("IF",),
        expected_if_branch=("ELSEIF",),
        transition_branches=(("ELSE",),),
        supports_closed_resume=False,
        continue_shared_on_close=True,
        missing_owner_msg="open IF choice has no owning ELSEIF block",
        lost_owner_msg="forked IF arm lost its owning ELSEIF block",
        unclosed_msg="source ended before the ELSEIF IF-construct closed",
        prefix_label="common ELSEIF prefix",
        prefix_leave_msg="unsupported choice after the active ELSEIF body",
        arm_close_msg="ELSEIF arm closed its unit before the shared continuation",
        arm_leave_msg="this IF arm leaves the ELSEIF body before its shared continuation",
        divergent_msg="this bounded ELSEIF-body fork supports context-preserving statements",
    ),
)


def _matches_open_spec(spec: _OpenConstructSpec, checkpoint: ParserContinuation) -> bool:
    if checkpoint.open_construct_stack != spec.expected_stack:
        return False
    if spec.expected_if_branch and checkpoint.if_branch_stack != spec.expected_if_branch:
        return False
    return True


def _parse_open_construct_choice(
    spec: _OpenConstructSpec,
    items: tuple[object, ...],
    unit: ParserUnitNode,
    checkpoint: ParserContinuation,
    arena: GuardArena,
    source_path: str,
    free_format: bool,
    inherited_guard: GuardID,
    dag: SourceTokenDAG,
    retain_slots: _NativeSlotCollector,
    inherited_arm_path: tuple[SourceArmPathEntry, ...] = (),
    *,
    allow_open_end: bool = False,
) -> tuple[ParserUnitNode, ParserContinuation, tuple[ASTNode, ...]]:
    """Fork an open DO or IF (THEN/ELSEIF/ELSE) construct at a SourceChoice and rejoin its tail."""
    choice_index = next((index for index, item in enumerate(items)
                         if isinstance(item, SourceChoice)), None)
    common_unit = unit
    owner = _locate_open_owner(common_unit, spec.kind)
    if owner is None:
        raise GuardedParseError(spec.missing_owner_msg)
    root, branch_node, target_body = owner
    prefix = items if choice_index is None else items[:choice_index]
    parser = FortranParser([], source_path)
    parser.restore_continuation(replace(checkpoint, token_position=0))
    if prefix:
        parser.tokens = _lex_source_tokens(
            _require_tokens(prefix), source_path, free_format)
        parser.pos = 0
        _attach_canonical_cursor(
            parser, prefix, dag, source_path, inherited_guard, inherited_arm_path)
        try:
            _parse_open_prefix(
                parser,
                spec.kind,
                root,
                branch_node,
                target_body,
                allow_open_end=allow_open_end,
                has_choice=choice_index is not None,
            )
        except ParseError as error:
            if choice_index is not None and spec.kind == "IF_ELSEIF":
                choice = items[choice_index]
                assert isinstance(choice, SourceChoice)
                origin = _first_origin(choice)
                guards = tuple(
                    arena.and_(inherited_guard, alternative.guard).expression_key
                    for alternative in choice.alternatives
                )
                raise GuardedParseError(
                    "unsupported choice outside the active ELSEIF body at "
                    f"{origin.file_id.key[0]}:{origin.source_span.start_line}:"
                    f"{origin.source_span.start_column} under guards {guards!r}: "
                    f"{error}"
                ) from error
            raise GuardedParseError(str(error)) from error
        _raise_parser_diagnostics(parser, spec.prefix_label)

    current = parser.continuation_checkpoint()
    if choice_index is None:
        if spec.construct_name in current.open_construct_stack:
            if not allow_open_end or not _matches_open_spec(spec, current):
                raise GuardedParseError(spec.unclosed_msg)
            retain_slots(parser, inherited_guard, inherited_arm_path)
            return common_unit, current, ()
        parser._parse_remaining_into_body(_unit_body(common_unit))
        _raise_parser_diagnostics(parser, f"statements following {spec.construct_name}")
        trailing = tuple(parser.parse()) if parser.peek().kind is not TokenKind.EOF else ()
        retain_slots(parser, inherited_guard, inherited_arm_path)
        return common_unit, parser.continuation_checkpoint(), trailing

    if not allow_open_end:
        if spec.supports_closed_resume and not current.open_construct_stack:
            return _resume_after_closed_open_construct(
                parser,
                common_unit,
                items[choice_index:],
                arena,
                source_path,
                free_format,
                inherited_guard,
                dag,
                retain_slots,
                inherited_arm_path,
            )
        if (spec.transition_branches
                and current.open_construct_stack == spec.expected_stack
                and current.if_branch_stack in spec.transition_branches):
            retain_slots(parser, inherited_guard, inherited_arm_path)
            dispatched = _dispatch_open_construct_choice(
                items[choice_index:],
                common_unit,
                current,
                arena,
                source_path,
                free_format,
                inherited_guard,
                dag,
                retain_slots,
                inherited_arm_path,
            )
            if dispatched is not None:
                return dispatched

    if not _matches_open_spec(spec, current):
        if spec.kind == "IF_ELSEIF":
            choice = items[choice_index]
            assert isinstance(choice, SourceChoice)
            origin = _first_origin(choice)
            guards = tuple(
                arena.and_(inherited_guard, alternative.guard).expression_key
                for alternative in choice.alternatives
            )
            raise GuardedParseError(
                "unsupported choice after the active ELSEIF body at "
                f"{origin.file_id.key[0]}:{origin.source_span.start_line}:"
                f"{origin.source_span.start_column} under guards {guards!r}"
            )
        raise GuardedParseError(spec.prefix_leave_msg)

    retain_slots(parser, inherited_guard, inherited_arm_path)
    choice = items[choice_index]
    assert isinstance(choice, SourceChoice)
    suffix = items[choice_index + 1:]
    alternatives: list[GuardedSyntaxAlternative] = []
    branch_checkpoints: list[ParserContinuation] = []
    for alternative in choice.alternatives:
        branch_guard = arena.and_(inherited_guard, alternative.guard)
        if arena.satisfiable(branch_guard) is Proof.NO:
            continue
        branch_unit = _clone_open_construct_unit(common_unit, spec.kind)
        branch_owner = _locate_open_owner(branch_unit, spec.kind)
        if branch_owner is None:
            raise GuardedParseError(spec.lost_owner_msg)
        _, _, branch_body = branch_owner
        branch_before = len(branch_body)
        diagnostic: NoSourceDiagnostic | SourceSyntaxDiagnostic = NoSourceDiagnostic()
        try:
            branch_unit, branch_checkpoint, branch_trailing = _parse_open_construct_choice(
                spec,
                alternative.items,
                branch_unit,
                current,
                arena,
                source_path,
                free_format,
                branch_guard,
                dag,
                retain_slots,
                inherited_arm_path + (SourceArmPathEntry(
                    alternative.arm_id, alternative.guard),),
                allow_open_end=True,
            )
            branch_owner = _locate_open_owner(branch_unit, spec.kind)
            if branch_owner is None:
                raise GuardedParseError(spec.lost_owner_msg)
            _, _, branch_body = branch_owner
            if branch_trailing:
                raise GuardedParseError(spec.arm_close_msg)
        except GuardedParseError as error:
            diagnostic = _arm_diagnostic(
                error, alternative.items, choice, branch_guard)
            branch_unit = _clone_open_construct_unit(common_unit, spec.kind)
            branch_owner = _locate_open_owner(branch_unit, spec.kind)
            assert branch_owner is not None
            _, _, branch_body = branch_owner
            branch_checkpoint = current
        if not _matches_open_spec(spec, branch_checkpoint):
            diagnostic = _arm_diagnostic(
                GuardedParseError(spec.arm_leave_msg),
                alternative.items,
                choice,
                branch_guard,
            )
            branch_unit = _clone_open_construct_unit(common_unit, spec.kind)
            branch_owner = _locate_open_owner(branch_unit, spec.kind)
            assert branch_owner is not None
            _, _, branch_body = branch_owner
            branch_checkpoint = current
        alternatives.append(GuardedSyntaxAlternative(
            branch_guard, tuple(branch_body[branch_before:]), diagnostic))
        branch_checkpoints.append(branch_checkpoint)

    if not branch_checkpoints:
        raise GuardedParseError(f"{spec.kind} choice has no satisfiable alternative")
    if any(_checkpoint_context(branch) != _checkpoint_context(branch_checkpoints[0])
           for branch in branch_checkpoints[1:]):
        origin = _first_origin(choice)
        arm_guards = tuple(alternative.guard.expression_key
                           for alternative in alternatives)
        raise GuardedParseError(
            f"unsupported context-divergent {spec.kind} arms at "
            f"{origin.file_id.key[0]}:{origin.source_span.start_line}:"
            f"{origin.source_span.start_column} under guards {arm_guards!r}; "
            f"{spec.divergent_msg}")
    target_body.append(GuardedSyntaxChoice(  # type: ignore[arg-type]
        choice.continuation_key, tuple(alternatives)))
    return _parse_open_construct_choice(
        spec,
        suffix,
        common_unit,
        branch_checkpoints[0],
        arena,
        source_path,
        free_format,
        inherited_guard,
        dag,
        retain_slots,
        inherited_arm_path,
        allow_open_end=allow_open_end,
    )


def _dispatch_open_construct_choice(
    items: tuple[object, ...],
    active_unit: ParserUnitNode | None,
    checkpoint: ParserContinuation,
    arena: GuardArena,
    source_path: str,
    free_format: bool,
    inherited_guard: GuardID,
    dag: SourceTokenDAG,
    retain_slots: _NativeSlotCollector,
    inherited_arm_path: tuple[SourceArmPathEntry, ...] = (),
) -> tuple[ParserUnitNode, ParserContinuation, tuple[ASTNode, ...]] | None:
    """Route a direct unit-body open construct continuation before a SourceChoice."""
    if active_unit is None or isinstance(active_unit, (Module, Submodule)):
        return None
    for spec in _OPEN_CONSTRUCT_SPECS:
        if _matches_open_spec(spec, checkpoint) and _locate_open_owner(active_unit, spec.kind) is not None:
            return _parse_open_construct_choice(
                spec,
                items,
                active_unit,
                checkpoint,
                arena,
                source_path,
                free_format,
                inherited_guard,
                dag,
                retain_slots,
                inherited_arm_path,
            )
    return None


def _resume_after_closed_open_construct(
    parser: FortranParser,
    common_unit: ParserUnitNode,
    remaining_items: tuple[object, ...],
    arena: GuardArena,
    source_path: str,
    free_format: bool,
    inherited_guard: GuardID,
    dag: SourceTokenDAG,
    retain_slots: _NativeSlotCollector,
    inherited_arm_path: tuple[SourceArmPathEntry, ...],
) -> tuple[ParserUnitNode, ParserContinuation, tuple[ASTNode, ...]]:
    """Advance from a closed open-construct prefix to the next unit-body choice."""
    if not parser._production_closed:
        parser._parse_remaining_into_body(_unit_body(common_unit))
    _raise_parser_diagnostics(parser, "statements following construct")
    retain_slots(parser, inherited_guard, inherited_arm_path)
    next_checkpoint = parser.continuation_checkpoint()
    return _parse_unit_body_dag(
        remaining_items,
        _make_unit_work_item(
            inherited_guard, common_unit, next_checkpoint, inherited_arm_path
        ),
        arena,
        source_path,
        free_format,
        retain_slots,
        dag,
    )


def _raise_parser_diagnostics(parser: FortranParser, context: str) -> None:
    messages = list(parser.errors)
    messages.extend(
        diagnostic.message for diagnostic in parser.diagnostics.diagnostics
        if diagnostic.severity is DiagnosticSeverity.ERROR)
    if messages:
        raise GuardedParseError(f"{context}: {'; '.join(messages)}")


def _has_unclosed_dummy_header(
    items: tuple[object, ...], source_path: str, free_format: bool,
) -> bool:
    """Return True when `items` ends inside an open procedure dummy list."""
    start = 0
    for index, item in enumerate(items):
        if not isinstance(item, SourceToken):
            start = index + 1
    tail = items[start:]
    if not tail:
        return False
    tokens = _lex_source_tokens(
        cast(tuple[SourceToken, ...], tail), source_path, free_format)
    current_kind: str | None = None
    depth = 0
    opened = False
    prev_non_eol: Token | None = None
    for token in tokens:
        if token.kind is TokenKind.EOF:
            break
        if (token.kind is TokenKind.KEYWORD
                and token.value.upper() in ("SUBROUTINE", "FUNCTION")
                and not (prev_non_eol is not None
                         and prev_non_eol.kind is TokenKind.KEYWORD
                         and prev_non_eol.value.upper() == "END")):
            current_kind = token.value.upper()
            depth = 0
            opened = False
            prev_non_eol = token
            continue
        if current_kind is not None:
            if token.kind is TokenKind.DELIMITER and token.value == "(":
                depth += 1
                opened = True
            elif token.kind is TokenKind.DELIMITER and token.value == ")" and opened:
                depth -= 1
                if depth <= 0:
                    current_kind = None
                    depth = 0
                    opened = False
            elif ((token.kind is TokenKind.EOL
                   or (token.kind is TokenKind.DELIMITER and token.value == ";"))
                  and (not opened or depth == 0)):
                current_kind = None
                opened = False
        if token.kind is not TokenKind.EOL:
            prev_non_eol = token
    return bool(current_kind is not None and opened and depth > 0)


def _choice_dummy_list_kind(
    items: tuple[object, ...], choice_index: int,
    source_path: str, free_format: bool,
) -> str | None:
    """Recognize a choice at the existing external dummy-list production.

    This check only selects the grammar entry point. The parser still consumes
    the internal field-value marker in `_parse_subroutine_params` or
    `_parse_function_name_params`.
    """
    prefix = items[:choice_index]
    if not all(isinstance(item, SourceToken) for item in prefix):
        return None
    tokens = _lex_source_tokens(cast(tuple[SourceToken, ...], prefix),
                                source_path, free_format)
    current_kind: str | None = None
    header_index = -1
    depth = 0
    opened = False
    for token_index, token in enumerate(tokens):
        if token.kind is TokenKind.EOF:
            break
        if token.kind is TokenKind.KEYWORD and token.value.upper() in (
                "SUBROUTINE", "FUNCTION"):
            current_kind = token.value.upper()
            header_index = token_index
            depth = 0
            opened = False
            continue
        if current_kind is None:
            continue
        if token.kind is TokenKind.DELIMITER and token.value == "(":
            depth += 1
            opened = True
        elif token.kind is TokenKind.DELIMITER and token.value == ")" and opened:
            depth -= 1
            if depth <= 0:
                current_kind = None
                depth = 0
                opened = False
        elif token.kind is TokenKind.EOL and opened and depth == 0:
            current_kind = None
            opened = False
    if current_kind is None or not opened or depth != 1:
        return None
    preceding = list(tokens[:header_index])
    if preceding:
        eof = preceding[-1]
        prior_parser = FortranParser(
            [*preceding, Token(TokenKind.EOF, "", eof.line, eof.col,
                               eof.source_file)], source_path)
        try:
            prior_parser.parse()
        except ParseError:
            return None
        if (not prior_parser.continuation_checkpoint().production_closed
                and prior_parser.pos > 0):
            # The current SUBROUTINE/FUNCTION is inside a host CONTAINS
            # region rather than an external program unit.
            return None
    return current_kind


def _dummy_list_close_index(
    items: tuple[object, ...], choice_index: int,
    source_path: str, free_format: bool,
) -> int | None:
    prefix = items[:choice_index]
    tokens = _lex_source_tokens(_require_tokens(prefix), source_path, free_format)
    depth = 0
    saw_header = False
    for token in tokens:
        if token.kind is TokenKind.KEYWORD and token.value.upper() in (
                "SUBROUTINE", "FUNCTION"):
            depth = 0
            saw_header = True
        elif saw_header and token.kind is TokenKind.DELIMITER:
            if token.value == "(":
                depth += 1
            elif token.value == ")" and depth:
                depth -= 1
    if not saw_header or depth != 1:
        return None
    for index in range(choice_index + 1, len(items)):
        item = items[index]
        if isinstance(item, SourceChoice):
            # Dummy arguments themselves cannot open or close the list.
            for alternative in item.alternatives:
                alt_tokens = _flatten_source_tokens(alternative.items)
                if any(token.spelling in ("(", ")") for token in alt_tokens):
                    return None
            continue
        if not isinstance(item, SourceToken):
            return None
        if item.spelling == "(":
            depth += 1
        elif item.spelling == ")":
            depth -= 1
            if depth == 0:
                return index
    return None


def _dummy_alt_return_offset(
    items: tuple[object, ...], choice_index: int,
    source_path: str, free_format: bool,
) -> int:
    tokens = _lex_source_tokens(_require_tokens(items[:choice_index]),
                                source_path, free_format)
    header_start = -1
    open_index = -1
    depth = 0
    for index, token in enumerate(tokens):
        if token.kind is TokenKind.KEYWORD and token.value.upper() in (
                "SUBROUTINE", "FUNCTION"):
            header_start = index
            open_index = -1
            depth = 0
        elif header_start >= 0 and token.kind is TokenKind.DELIMITER:
            if token.value == "(":
                if open_index < 0:
                    open_index = index
                depth += 1
            elif token.value == ")" and depth:
                depth -= 1
    if open_index < 0:
        return 0
    return sum(
        1 for token in tokens[open_index + 1:]
        if token.kind is TokenKind.OPERATOR and token.value == "*")


def _parse_dummy_field_choice(
    choice: SourceChoice, dummy_kind: str, source_path: str, free_format: bool,
    arena: GuardArena, *, alt_return_offset: int = 0,
) -> SourceFieldValueChoice:
    choice_origin = _choice_identity_origin(choice)
    value_id = NodeID(
        choice_origin, source_field_value_choice_path(
            choice.continuation_key, choice.source_guard))
    alternatives: list[SourceFieldValueAlternative] = []
    for alternative in choice.alternatives:
        origin = _first_item_origin(alternative.items) or _arm_identity_origin(
            alternative.arm_id)
        source_tokens = tuple(item for item in alternative.items
                              if isinstance(item, SourceToken))
        diagnostic: NoSourceDiagnostic | SourceSyntaxDiagnostic = NoSourceDiagnostic()
        payload: SourceSyntaxValue
        try:
            tokens, nested_values, nested_counts = _lex_parser_items(
                alternative.items, source_path, free_format,
                dummy_kind=dummy_kind, arena=arena,
                alt_return_offset=alt_return_offset)
            tokens = [token for token in tokens if token.kind is not TokenKind.EOF]
            if dummy_kind == "SUBROUTINE":
                wrapped = [Token(TokenKind.DELIMITER, "(",
                                 origin.source_span.start_line,
                                 origin.source_span.start_column,
                                 str(origin.file_id.key[0])),
                           *tokens,
                           Token(TokenKind.DELIMITER, ")",
                                 origin.source_span.end_line,
                                 origin.source_span.end_column,
                                 str(origin.file_id.key[0])),
                           Token(TokenKind.EOF, "", origin.source_span.end_line,
                                 origin.source_span.end_column,
                                 str(origin.file_id.key[0]))]
                parser = FortranParser(wrapped, source_path)
                parser._guarded_alt_return_offset = alt_return_offset
                parser._guarded_field_values.update(nested_values)
                parser._guarded_alt_return_counts.update(nested_counts)
                parsed, _alt_returns = parser._parse_subroutine_params()
            else:
                wrapped = [Token(TokenKind.IDENTIFIER, "__guarded",
                                 origin.source_span.start_line,
                                 origin.source_span.start_column,
                                 str(origin.file_id.key[0])),
                           Token(TokenKind.DELIMITER, "(",
                                 origin.source_span.start_line,
                                 origin.source_span.start_column,
                                 str(origin.file_id.key[0])),
                           *tokens,
                           Token(TokenKind.DELIMITER, ")",
                                 origin.source_span.end_line,
                                 origin.source_span.end_column,
                                 str(origin.file_id.key[0])),
                           Token(TokenKind.EOF, "", origin.source_span.end_line,
                                 origin.source_span.end_column,
                                 str(origin.file_id.key[0]))]
                parser = FortranParser(wrapped, source_path)
                parser._guarded_field_values.update(nested_values)
                parser._guarded_alt_return_counts.update(nested_counts)
                _name, parsed, _result = parser._parse_function_name_params()
            if parser.peek().kind is not TokenKind.EOF:
                raise ParseError("unexpected token in dummy argument list", parser.peek())
            payload = _source_value_from_parser(
                parsed, source_tokens, alternative.guard)
        except ParseError as error:
            diagnostic_origin = _origin_for_parse_error(error, source_tokens, origin)
            diagnostic = SourceSyntaxDiagnostic(diagnostic_origin, str(error))
            payload = NoSourceValue()
        alternatives.append(SourceFieldValueAlternative(
            alternative.arm_id, alternative.guard, origin,
            source_tokens, payload, diagnostic))
    return SourceFieldValueChoice(
        value_id, choice_origin, choice.continuation_key,
        choice.source_guard,
        tuple(alternatives))


def _source_value_from_parser(
    value: object, source_tokens: tuple[SourceToken, ...], source_guard: GuardID,
) -> SourceSequenceValue:
    from collections.abc import Mapping

    if not isinstance(value, (list, tuple)):
        raise TypeError("dummy-list production did not return an ordered value")
    items: list[SourceSyntaxValue] = []
    token_cursor = 0
    for ordinal, item in enumerate(value):
        if isinstance(item, SourceFieldValueChoice):
            items.append(item)
        elif isinstance(item, Mapping):
            entries: list[SourceMappingEntry] = []
            for key, child in item.items():
                if isinstance(child, (str, int, float, bool)):
                    entries.append(SourceMappingEntry(str(key), SourceScalarValue(child)))
                else:
                    raise TypeError("dummy mapping contains an unsupported value")
            mapping = SourceMappingValue(tuple(entries))
            slot_tokens, token_cursor = _dummy_slot_tokens(
                mapping, source_tokens, token_cursor)
            if not slot_tokens:
                raise ParseError("dummy argument has no source-token identity")
            items.append(SourceDummyArgument(
                NodeID(slot_tokens[0].origin,
                       source_dummy_argument_path(ordinal, source_guard)),
                mapping, slot_tokens, source_guard))
        else:
            raise TypeError("dummy-list production returned an unsupported slot")
    return SourceSequenceValue(tuple(items))


def _flatten_source_tokens(items: tuple[object, ...]) -> tuple[SourceToken, ...]:
    result: list[SourceToken] = []
    for item in items:
        if isinstance(item, SourceToken):
            result.append(item)
        elif isinstance(item, SourceChoice):
            for alternative in item.alternatives:
                result.extend(_flatten_source_tokens(alternative.items))
    return tuple(result)


def _arm_identity_origin(arm_id: SourceAlternativeID) -> OriginID:
    if isinstance(arm_id, ArmID):
        return arm_id.conditional_origin
    if isinstance(arm_id, MacroExpansionArmID):
        return arm_id.invocation_origin
    raise GuardedParseError("dummy-list alternative has no source identity")


def _choice_identity_origin(choice: SourceChoice) -> OriginID:
    if choice.alternatives:
        return _arm_identity_origin(choice.alternatives[0].arm_id)
    raise GuardedParseError("empty source choice has no alternative identity")


def _origin_for_parse_error(
    error: ParseError, tokens: tuple[SourceToken, ...], fallback: OriginID,
) -> OriginID:
    token = getattr(error, "token", None)
    if token is not None:
        for source_token in tokens:
            span = source_token.origin.source_span
            if span.start_line == token.line and span.start_column == token.col:
                return source_token.origin
    return fallback


def _lex_parser_items(
    items: tuple[object, ...], source_path: str, free_format: bool,
    *, dummy_kind: str | None = None, arena: GuardArena | None = None,
    alt_return_offset: int = 0,
) -> tuple[list[Token], dict[str, object], dict[str, int]]:
    tokens: list[Token] = []
    values: dict[str, object] = {}
    alt_counts: dict[str, int] = {}
    run: list[SourceToken] = []
    current_alt_offset = alt_return_offset

    def flush() -> None:
        nonlocal current_alt_offset
        if not run:
            return
        lexed = _lex_source_tokens(tuple(run), source_path, free_format)
        usable = [token for token in lexed if token.kind is not TokenKind.EOF]
        if dummy_kind == "SUBROUTINE":
            current_alt_offset += sum(
                1 for token in usable
                if token.kind is TokenKind.OPERATOR and token.value == "*")
        joined = "".join(token.spelling for token in run)
        # The lexer reports a synthetic EOL at the end of every isolated run.
        # A run split by a field-choice marker is not a Fortran line boundary.
        if not joined.endswith("\n") and usable \
                and usable[-1].kind is TokenKind.EOL:
            usable.pop()
        tokens.extend(usable)
        run.clear()

    for item in items:
        if isinstance(item, SourceToken):
            run.append(item)
            continue
        flush()
        if isinstance(item, SourceChoice):
            if dummy_kind is None or arena is None:
                raise GuardedParseError(
                    "a guarded syntax choice is not in a dummy-list production")
            value = _parse_dummy_field_choice(
                item, dummy_kind, source_path, free_format, arena,
                alt_return_offset=current_alt_offset)
            marker = f"source-field-value-{len(values)}"
            origin = value.origin
            tokens.append(Token(TokenKind.GUARDED_FIELD_VALUE, marker,
                                origin.source_span.start_line,
                                origin.source_span.start_column,
                                str(origin.file_id.key[0])))
            values[marker] = value
            alt_counts[marker] = _max_alt_return_count(value)
            current_alt_offset = max(
                current_alt_offset, _max_alt_return_count(value))
        elif isinstance(item, _GuardedFieldValueToken):
            tokens.append(Token(TokenKind.GUARDED_FIELD_VALUE, item.marker,
                                item.choice.origin.source_span.start_line,
                                item.choice.origin.source_span.start_column,
                                str(item.choice.origin.file_id.key[0])))
            values[item.marker] = item.choice
            alt_counts[item.marker] = _max_alt_return_count(item.choice)
            current_alt_offset = max(
                current_alt_offset, _max_alt_return_count(item.choice))
        else:
            raise GuardedParseError("non-token item reached parser token stream")
    flush()
    last_origin = next((token.origin for token in reversed(items)
                        if isinstance(token, SourceToken)), None)
    if last_origin is None:
        line, column, file = 1, 1, source_path
    else:
        line, column, file = (last_origin.source_span.end_line,
                              last_origin.source_span.end_column,
                              str(last_origin.file_id.key[0]))
    tokens.append(Token(TokenKind.EOF, "", line, column, file))
    return tokens, values, alt_counts


def _max_alt_return_count(choice: SourceFieldValueChoice) -> int:
    maximum = 0
    for alternative in choice.alternatives:
        payload = alternative.value
        if not isinstance(payload, SourceSequenceValue):
            continue
        for item in payload.items:
            if isinstance(item, SourceFieldValueChoice):
                maximum = max(maximum, _max_alt_return_count(item))
            elif isinstance(item, SourceDummyArgument):
                for entry in item.value.entries:
                    if entry.key == "type" and isinstance(entry.value, SourceScalarValue) \
                            and entry.value.value == "alt_return":
                        for index in item.value.entries:
                            if index.key == "index" and isinstance(index.value, SourceScalarValue) \
                                    and isinstance(index.value.value, int):
                                maximum = max(maximum, index.value.value)
    return maximum


def _dummy_slot_tokens(
    mapping: SourceMappingValue, source_tokens: tuple[SourceToken, ...],
    cursor: int,
) -> tuple[tuple[SourceToken, ...], int]:
    values = {entry.key: entry.value.value for entry in mapping.entries
              if isinstance(entry.value, SourceScalarValue)}
    target = ("*" if values.get("type") == "alt_return"
              else str(values.get("name", "")).replace(" ", "").upper())
    for start in range(cursor, len(source_tokens)):
        spelling = source_tokens[start].spelling
        if not spelling.strip() or spelling.strip() == ",":
            continue
        accumulated = ""
        selected: list[SourceToken] = []
        for index in range(start, len(source_tokens)):
            part = source_tokens[index].spelling
            stripped = part.strip()
            if not stripped:
                if selected:
                    selected.append(source_tokens[index])
                continue
            if stripped == ",":
                break
            if target != "*" and stripped == "*":
                break
            accumulated += stripped.upper()
            selected.append(source_tokens[index])
            if accumulated == target:
                return tuple(selected), index + 1
            if not target.startswith(accumulated):
                break
    return (), cursor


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
    return replace(
        checkpoint,
        token_position=0,
        errors=(),
        diagnostics=(),
        native_expression_result_count=0,
        native_expression_slot_count=0,
        native_type_selector_slot_count=0,
    )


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
