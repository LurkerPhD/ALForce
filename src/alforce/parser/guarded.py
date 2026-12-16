"""Consume normalized source-token DAGs with the existing Fortran grammar."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, TypeAlias, cast

from alforce.ast_nodes import ASTNode
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_values import GuardID, NodeID, OriginID, SourceID
from alforce.hir.source_model import (
    ArmID, GuardDomainSnapshot, MacroExpansionArmID, NoSourceDiagnostic,
    NoSourceValue, SourceAlternativeID, SourceChoice, SourceDummyArgument,
    SourceFieldValueAlternative, SourceFieldValueChoice, SourceMappingEntry, SourceMappingValue, SourceScalarValue, SourceSequenceValue,
    SourceSyntaxDiagnostic, SourceSyntaxValue,
    SourceToken, SourceTokenDAG,
    source_dummy_argument_path, source_field_value_choice_path,
)
from alforce.lexer.lexer import FortranLexer, Token, TokenKind
from alforce.parser.parser import FortranParser, ParseError
from alforce.parser.production_cursor import (
    BranchCursor, CanonicalTokenChoice,
    ProductionCursor, SourceArmPathEntry,
)
from alforce.parser.production_machine import (
    ActivationAnchor, FrameTable, MachineScopeRef, MachineStackTable,
    ParserScopeKind, ParserScopeTable, ProductionMachine,
)
from alforce.parser.syntax_projection import (
    _FIELD_VALUES, SyntaxProjectionError, project_guarded_syntax)
from alforce.parser.unit_kernel import UnitKernel
from alforce.parser.source_cursor_adapter import _adapt_fragment
from alforce.parser._expr_mixin import (
    NativeExpressionListSlot, NativeExpressionSlot, NativeTypeSelectorSlot,
)
from alforce.parser.production_values import ExpressionProductionResult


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


class GuardedParseError(ValueError):
    """A source DAG cannot be consumed at the current grammar boundary."""


def _parse_with_unit_kernel(
    dag: SourceTokenDAG,
    source_path: str,
    arena: GuardArena,
) -> GuardedSyntaxProgram:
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
            raise GuardedParseError(f"{source_path}: UnitKernel did not complete")
        for comp in completed:
            end_obs = comp.cursor.peek()
            if end_obs is not None and (
                    isinstance(end_obs, CanonicalTokenChoice) or end_obs.kind is not TokenKind.EOF):
                raise GuardedParseError(f"{source_path}: unexpected trailing token {end_obs}")

        def _make_choice(
            key: tuple[str | int, ...],
            arms: tuple[tuple[GuardID, tuple[Any, ...], NoSourceDiagnostic | SourceSyntaxDiagnostic], ...],
        ) -> GuardedSyntaxChoice:
            return GuardedSyntaxChoice(
                key,
                tuple(GuardedSyntaxAlternative(g, items, diag) for g, items, diag in arms),
            )

        expr_slots: list[GuardedNativeExpressionSlot] = []
        type_selector_slots: list[GuardedNativeTypeSelectorSlot] = []
        expr_list_slots: list[GuardedNativeExpressionListSlot] = []
        root_activation = ActivationAnchor(dag.source_id, ("file", source_path))

        def _slot_sink(
            kind: str,
            projected: Any,
            native: Any,
            guard: Any,
            arm_path_tuples: tuple[Any, ...],
            owner: Any,
            field_key: str | None,
            field_path: tuple[str | int, ...] = (),
            site_anchor: Any = None,
            source_paths: tuple[tuple[SourceArmPathEntry, ...], ...] | None = None,
        ) -> None:
            g = arena.true() if guard is None else guard
            arm_path = tuple(SourceArmPathEntry(aid, ag) for aid, ag in arm_path_tuples)
            spaths = (arm_path,) if source_paths is None else source_paths
            if kind == "expr":
                expr_slots.append(GuardedNativeExpressionSlot(
                    NativeExpressionSlot(
                        root_activation, projected, ExpressionProductionResult(native),
                        cursor, cursor, g, spaths,
                        owner=owner, field_key=field_key, field_path=field_path,
                    ),
                    g,
                    arm_path,
                ))
            elif kind == "type_selector":
                type_selector_slots.append(GuardedNativeTypeSelectorSlot(
                    NativeTypeSelectorSlot(
                        root_activation, projected, native,
                        cursor, cursor, g, spaths,
                        owner=owner, field_key=field_key, site_anchor=site_anchor,
                    ),
                    g,
                    arm_path,
                ))
            elif kind == "expr_list":
                expr_list_slots.append(GuardedNativeExpressionListSlot(
                    NativeExpressionListSlot(
                        root_activation, projected, native,
                        cursor, cursor, g, (arm_path,),
                        owner=owner, field_key=field_key,
                    ),
                    g,
                    arm_path,
                ))

        if len(completed) == 1:
            first_result = completed[0].result
            assert first_result is not None
            units = project_guarded_syntax(
                first_result,
                choice_factory=_make_choice,
                source_file=source_path,
                slot_sink=_slot_sink,
                guard_arena=arena,
            )
            if not isinstance(units, tuple):
                units = tuple(units) if isinstance(units, list) else (units,)
            return GuardedSyntaxProgram(
                dag.source_id, units, arena.snapshot(),
                native_expression_slots=tuple(expr_slots),
                native_type_selector_slots=tuple(type_selector_slots),
                native_expression_list_slots=tuple(expr_list_slots),
            )
        def _collect_dag_choices(items: tuple[Any, ...]) -> list[SourceChoice]:
            found: list[SourceChoice] = []
            for item in items:
                if not isinstance(item, SourceChoice):
                    continue
                found.append(item)
                for alt in item.alternatives:
                    found.extend(_collect_dag_choices(alt.items))
            return found

        def _choice_arms(
            choice: SourceChoice,
        ) -> tuple[tuple[SourceAlternativeID, GuardID], ...]:
            arms: list[tuple[SourceAlternativeID, GuardID]] = [
                (arm.arm_id, arm.guard) for arm in choice.alternatives
            ]
            if (choice.alternatives
                    and isinstance(choice.alternatives[0].arm_id, ArmID)):
                imp_guard = arena.not_(choice.source_guard)
                if arena.satisfiable(imp_guard) is not Proof.NO:
                    arms.append((
                        ArmID.implicit_else(choice.alternatives[0].arm_id.conditional_origin),
                        imp_guard,
                    ))
            return tuple(arms)

        all_dag_choices = _collect_dag_choices(dag.items)

        def _find_splitting_choice(
            branches: list[tuple[Any, tuple[tuple[SourceArmPathEntry, ...], ...]]],
        ) -> tuple[SourceChoice, dict[SourceAlternativeID, list[tuple[Any, tuple[tuple[SourceArmPathEntry, ...], ...]]]], set[SourceAlternativeID]] | None:
            def _partition_with_choice(
                choice: SourceChoice,
                *,
                require_leading: bool,
            ) -> tuple[dict[SourceAlternativeID, list[tuple[Any, tuple[tuple[SourceArmPathEntry, ...], ...]]]], set[SourceAlternativeID], int] | None:
                arms = _choice_arms(choice)
                arm_guard_by_id = dict(arms)
                arm_id_set = set(arm_guard_by_id)
                buckets: dict[SourceAlternativeID, list[tuple[Any, tuple[tuple[SourceArmPathEntry, ...], ...]]]] = {}
                earliest_index = 1 << 30
                for comp, rem_paths in branches:
                    if not rem_paths:
                        return None
                    matched_indices = [
                        i
                        for path in rem_paths
                        for i, entry in enumerate(path)
                        if entry.arm_id in arm_id_set
                    ]
                    if require_leading:
                        matching_ids = {
                            path[0].arm_id
                            for path in rem_paths
                            if path and path[0].arm_id in arm_id_set
                        }
                        if not matching_ids or len(matching_ids) != 1:
                            return None
                        earliest_index = 0
                    else:
                        matching_ids = {
                            entry.arm_id
                            for path in rem_paths
                            for entry in path
                            if entry.arm_id in arm_id_set
                        }
                        if len(matching_ids) != 1:
                            return None
                        if matched_indices:
                            earliest_index = min(earliest_index, min(matched_indices))
                    arm_id = next(iter(matching_ids))
                    if arena.satisfiable(arena.and_(comp.active_guard, arm_guard_by_id[arm_id])) is Proof.NO:
                        return None
                    stripped_paths = tuple(dict.fromkeys(
                        tuple(entry for entry in path if entry.arm_id not in arm_id_set)
                        for path in rem_paths
                    ))
                    buckets.setdefault(arm_id, []).append((comp, stripped_paths))
                if len(buckets) < 2:
                    return None
                return buckets, arm_id_set, earliest_index

            for choice in all_dag_choices:
                res = _partition_with_choice(choice, require_leading=True)
                if res is not None:
                    buckets, arm_id_set, _ = res
                    return choice, buckets, arm_id_set

            best: tuple[int, SourceChoice, dict[SourceAlternativeID, list[tuple[Any, tuple[tuple[SourceArmPathEntry, ...], ...]]]], set[SourceAlternativeID]] | None = None
            for choice in all_dag_choices:
                res = _partition_with_choice(choice, require_leading=False)
                if res is not None:
                    buckets, arm_id_set, idx = res
                    if best is None or idx < best[0]:
                        best = (idx, choice, buckets, arm_id_set)
            if best is not None:
                _, choice, buckets, arm_id_set = best
                return choice, buckets, arm_id_set
            return None

        def _normalize_units(proj: Any) -> tuple[GuardedSyntaxItem, ...]:
            if isinstance(proj, tuple):
                return proj
            if isinstance(proj, list):
                return tuple(proj)
            return (proj,)

        def _build_choice_tree(
            branches: list[tuple[Any, tuple[tuple[SourceArmPathEntry, ...], ...]]],
            inherited_guard: GuardID,
            outer_arm_path: tuple[tuple[SourceAlternativeID, GuardID], ...],
        ) -> tuple[GuardedSyntaxItem, ...]:
            if len(branches) == 1:
                comp, _ = branches[0]
                comp_result = comp.result
                assert comp_result is not None
                return _normalize_units(project_guarded_syntax(
                    comp_result, choice_factory=_make_choice, source_file=source_path,
                    slot_sink=_slot_sink, active_guard=comp.active_guard,
                    active_arm_path=outer_arm_path, guard_arena=arena,
                ))

            split = _find_splitting_choice(branches)
            if split is not None:
                split_choice, buckets, _arm_id_set = split
                alts: list[GuardedSyntaxAlternative] = []
                for arm_id, arm_guard in _choice_arms(split_choice):
                    arm_branches = buckets.get(arm_id)
                    if not arm_branches:
                        continue
                    child_guard = arena.and_(inherited_guard, arm_guard)
                    child_arm_path = (*outer_arm_path, (arm_id, arm_guard))
                    child_items = _build_choice_tree(arm_branches, child_guard, child_arm_path)
                    alts.append(GuardedSyntaxAlternative(arm_guard, child_items))
                return (GuardedSyntaxChoice(split_choice.continuation_key, tuple(alts)),)

            top_choice = next(
                (it for it in dag.items if isinstance(it, SourceChoice)), None)
            top_key = top_choice.continuation_key if top_choice is not None else ("program-file", source_path)
            top_arm_ids: set[SourceAlternativeID] = (
                {arm.arm_id for arm in top_choice.alternatives}
                if top_choice is not None else set()
            )
            if (top_choice is not None and top_choice.alternatives
                    and isinstance(top_choice.alternatives[0].arm_id, ArmID)
                    and arena.satisfiable(arena.not_(top_choice.source_guard)) is not Proof.NO):
                top_arm_ids.add(ArmID.implicit_else(top_choice.alternatives[0].arm_id.conditional_origin))
            fallback_alts: list[GuardedSyntaxAlternative] = []
            for comp, _rem_paths in branches:
                comp_result = comp.result
                assert comp_result is not None
                comp_arm_path = (
                    tuple(
                        (e.arm_id, e.guard)
                        for e in comp.source_paths[0]
                        if not top_arm_ids or e.arm_id in top_arm_ids
                    )
                    if comp.source_paths else ()
                )
                comp_units = _normalize_units(project_guarded_syntax(
                    comp_result, choice_factory=_make_choice, source_file=source_path,
                    slot_sink=_slot_sink, active_guard=comp.active_guard,
                    active_arm_path=(*outer_arm_path, *comp_arm_path), guard_arena=arena,
                ))
                fallback_alts.append(GuardedSyntaxAlternative(comp.active_guard, comp_units))
            return (GuardedSyntaxChoice(top_key, tuple(fallback_alts)),)

        root_items = _build_choice_tree(
            [(comp, comp.source_paths) for comp in completed],
            arena.true(),
            (),
        )
        return GuardedSyntaxProgram(
            dag.source_id, root_items, arena.snapshot(),
            native_expression_slots=tuple(expr_slots),
            native_type_selector_slots=tuple(type_selector_slots),
            native_expression_list_slots=tuple(expr_list_slots),
        )
    except GuardedParseError:
        raise
    except (ValueError, NotImplementedError, TypeError, SyntaxProjectionError) as exc:
        raise GuardedParseError(
            f"{source_path}: {exc} (under guard {arena.true().expression_key!r})"
        ) from exc


def parse_token_dag(
    dag: SourceTokenDAG, *, source_path: str, free_format: bool,
) -> GuardedSyntaxProgram:
    """Parse SourceTokenDAG alternatives through the unified ProductionMachine(UnitKernel)."""
    arena = GuardArena.from_snapshot(dag.guard_domain)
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
            source_path=source_path, free_format=True)
    _field_values = {item.marker: item.choice for item in cast(tuple[Any, ...], dag.items)
                     if isinstance(item, _GuardedFieldValueToken)}
    _field_alts = {marker: _max_alt_return_count(choice)
                   for marker, choice in _field_values.items()}
    _fv_token = _FIELD_VALUES.set((cast(dict, _field_values), _field_alts))
    try:
        return _parse_with_unit_kernel(dag, source_path, arena)
    finally:
        _FIELD_VALUES.reset(_fv_token)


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
            sfile = str(origin.file_id.key[0])
            sl, sc = origin.source_span.start_line, origin.source_span.start_column
            el, ec = origin.source_span.end_line, origin.source_span.end_column
            wrapped = [
                Token(TokenKind.KEYWORD, dummy_kind, sl, sc, sfile),
                Token(TokenKind.IDENTIFIER, "__guarded", sl, sc, sfile),
                Token(TokenKind.DELIMITER, "(", sl, sc, sfile),
                *tokens,
                Token(TokenKind.DELIMITER, ")", el, ec, sfile),
                Token(TokenKind.EOL, "\n", el, ec, sfile),
                Token(TokenKind.KEYWORD, "END", el, ec, sfile),
                Token(TokenKind.EOL, "\n", el, ec, sfile),
                Token(TokenKind.EOF, "", el, ec, sfile),
            ]
            parser = FortranParser(wrapped, source_path)
            fv_tok = _FIELD_VALUES.set((cast(dict, nested_values), nested_counts))
            try:
                units = parser.parse()
            finally:
                _FIELD_VALUES.reset(fv_tok)
            if not units:
                raise ParseError("unexpected empty dummy argument list")
            parsed = list(getattr(units[0], "params", ()))
            if alt_return_offset:
                parsed = [
                    ({**item, "index": item["index"] + alt_return_offset}
                     if isinstance(item, dict) and item.get("type") == "alt_return" else item)
                    for item in parsed
                ]
            if dummy_kind == "FUNCTION" and any(
                    isinstance(item, dict) and item.get("type") == "alt_return" for item in parsed):
                raise ParseError("unexpected token in dummy argument list: alternate return '*' is not permitted in a FUNCTION")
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
