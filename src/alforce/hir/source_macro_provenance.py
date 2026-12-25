"""Validate macro invocations against source events and canonical epoch bindings."""

from __future__ import annotations

import weakref
from collections.abc import Iterator, Mapping

from alforce.hir.guards import GuardArena, Proof
from alforce.hir.source_epochs import SourceMacroEnvironmentIndex, validate_file_epoch_order
from alforce.hir.semantic_values import ExpansionID, FileID, GuardID, OriginID
from alforce.hir.source_event_builder import (
    initial_macro_slots, macro_binding_replacement, updated_macro_slot,
)
from alforce.hir.source_model import (
    MacroEpochID, MacroEpochSnapshot, MacroExpansionArmID, SourceFile,
    SourceMacroInvocation, SourceMacroInvocationRoot, SourceTextEvent,
    SourceToken, UndefinedMacroValue, ExternalMacroUndefinedValue, UnknownMacroValue,
    SourceEvent, SourceIncludeEvent, SourceMacroEnvironmentEvent,
    SourceMacroDefineEvent, SourceMacroUndefEvent, SourceMacroDefinitionValue,
    GuardedMacroBinding, GuardedMacroSlot,
    SourceEventBundle, SourceNormalizationConfig, SourceTokenProducerKind,
    SourceForm, SourceTokenDAG,
)


_InvocationKey = tuple[OriginID, MacroEpochID, str]


def canonical_normalized_dag(
    bundle: SourceEventBundle, normalization: SourceNormalizationConfig,
) -> SourceTokenDAG:
    """Replay the sole source producer, not a second normalizer or parser.

    Effective options and producer policy are explicit checkpoint inputs.
    No codec is called here; replay therefore cannot attest itself recursively.
    """
    from alforce.hir.source_event_builder import (
        token_dag_from_source_bundle, token_dag_from_source_file,
    )

    if (type(normalization) is not SourceNormalizationConfig
            or type(normalization.producer) is not SourceTokenProducerKind
            or type(normalization.form) is not SourceForm
            or type(normalization.fc) is not str or type(normalization.fpp) is not bool
            or type(normalization.cpp) is not bool):
        raise ValueError("source normalization has an invalid effective configuration")
    fixed = normalization.form is SourceForm.FIXED
    if normalization.producer is SourceTokenProducerKind.DIRECT_FILE:
        if len(bundle.files) != 1:
            raise ValueError("direct-file source normalization requires exactly one file")
        expected = token_dag_from_source_file(
            bundle.files[0], fixed_form=fixed, fc=normalization.fc,
            fpp=normalization.fpp, cpp=normalization.cpp)
    else:
        expected = token_dag_from_source_bundle(
            bundle, fixed_form=fixed, fc=normalization.fc,
            fpp=normalization.fpp, cpp=normalization.cpp)
    if (expected.source_id != bundle.source_id
            or expected.guard_domain != bundle.guard_domain
            or expected.source_bundle != bundle):
        raise ValueError("source normalization replay differs from its independent owner")
    return expected


_ATTESTED_DAGS: weakref.WeakValueDictionary[int, SourceTokenDAG] = weakref.WeakValueDictionary()


def _register_attested_dag(dag: SourceTokenDAG) -> None:
    _ATTESTED_DAGS[id(dag)] = dag


def validate_token_dag_sequence(dag: SourceTokenDAG) -> None:
    """Attest normalized spellings, order, guards and complete source lineage."""
    if type(dag) is SourceTokenDAG and _ATTESTED_DAGS.get(id(dag)) is dag:
        return
    expected = canonical_normalized_dag(dag.source_bundle, dag.normalization)
    if (dag.items != expected.items or dag.diagnostics != expected.diagnostics
            or dag.macro_invocations != expected.macro_invocations
            or dag.epoch_ids != expected.epoch_ids
            or dag.guard_domain != expected.guard_domain):
        raise ValueError("source DAG sequence differs from its independent normalized source")
    _register_attested_dag(dag)


def macro_invocation_key(arm: MacroExpansionArmID) -> _InvocationKey:
    return arm.invocation_origin, arm.macro_epoch, arm.macro_name


def origin_matches_epoch(
    origin: OriginID,
    macro_epoch: MacroEpochID,
    token_epochs: Mapping[OriginID, MacroEpochID],
    coalesced_spans: Mapping[tuple[FileID, ExpansionID, int], list[tuple[int, int, MacroEpochID]]] | None = None,
) -> bool:
    """Verify *origin* belongs to *macro_epoch*, including sub-spans of coalesced comments."""
    exact = token_epochs.get(origin)
    if exact is not None:
        return exact == macro_epoch
    if coalesced_spans is not None:
        span = origin.source_span
        if span.start_line == span.end_line:
            for start_col, end_col, ep in coalesced_spans.get(
                (origin.file_id, origin.expansion_id, span.start_line), ()
            ):
                if start_col <= span.start_column < span.end_column <= end_col:
                    return ep == macro_epoch
    return False


def validate_macro_invocations(
    files: tuple[SourceFile, ...], epochs: tuple[MacroEpochSnapshot, ...],
    invocations: tuple[SourceMacroInvocation, ...], arena: GuardArena,
    token_epochs: dict[OriginID, MacroEpochID] | None = None,
    coalesced_spans: dict[tuple[FileID, ExpansionID, int], list[tuple[int, int, MacroEpochID]]] | None = None,
) -> dict[_InvocationKey, dict[MacroExpansionArmID, GuardID]]:
    """Derive arm guards without reading any projected syntax-choice guards.

    A context references the original event tokens or a single parent's raw
    replacement. Offset references keep sequential invocations linear in size.
    This shares the producer's single-binding substitution, never its rescan or
    its projected alternatives. Parent links are checked recursively, including
    expansions whose one arm was elided from the normalized token DAG.
    """
    snapshots = _validate_macro_epochs(files, epochs, arena)
    events = (
        {event.origin: event for event in _ordered_events(files)
         if isinstance(event.payload, SourceTextEvent)
         and not next((token.spelling.strip() for token in event.payload.tokens
                       if token.spelling.strip()), "").startswith("#")}
        if invocations else {}
    )
    if token_epochs is not None:
        for file in files:
            for event in file.events:
                payload = event.payload
                is_text = type(payload) is SourceTextEvent
                tokens = payload.tokens if isinstance(payload, SourceTextEvent) else (
                    (*payload.parameters, *payload.replacement)
                    if isinstance(payload, SourceMacroDefineEvent) else ())
                for token in tokens:
                    token_epochs[token.origin] = token.macro_epoch
                    if (
                        coalesced_spans is not None
                        and is_text
                        and len(token.spelling) > 1
                    ):
                        span = token.origin.source_span
                        if span.start_line == span.end_line:
                            coalesced_spans.setdefault(
                                (token.origin.file_id, token.origin.expansion_id, span.start_line),
                                [],
                            ).append((span.start_column, span.end_column, token.macro_epoch))
    records: dict[tuple[OriginID, str], SourceMacroInvocation] = {}
    for invocation in invocations:
        key = (invocation.invocation_origin, invocation.macro_name)
        if key in records:
            raise ValueError("macro provenance repeats an invocation identity")
        records[key] = invocation
    proven: dict[tuple[OriginID, str], dict[MacroExpansionArmID, GuardID]] = {}
    replacements: dict[MacroExpansionArmID, tuple[SourceToken, ...]] = {}
    stacks: dict[tuple[OriginID, str], tuple[str, ...]] = {}
    visiting: set[tuple[OriginID, str]] = set()

    for key in records:
        _resolve_macro_invocation(
            key, records, events, snapshots, arena, token_epochs,
            proven, replacements, stacks, visiting)
    return {macro_invocation_key(next(iter(arms))): arms
            for arms in proven.values()}


def _resolve_macro_invocation(
    key: tuple[OriginID, str],
    records: dict[tuple[OriginID, str], SourceMacroInvocation],
    events: dict[OriginID, SourceEvent],
    snapshots: SourceMacroEnvironmentIndex,
    arena: GuardArena,
    token_epochs: dict[OriginID, MacroEpochID] | None,
    proven: dict[tuple[OriginID, str], dict[MacroExpansionArmID, GuardID]],
    replacements: dict[MacroExpansionArmID, tuple[SourceToken, ...]],
    stacks: dict[tuple[OriginID, str], tuple[str, ...]],
    visiting: set[tuple[OriginID, str]],
) -> None:
    if key in proven:
        return
    if key in visiting:
        raise ValueError("macro invocation provenance contains a parent cycle")
    invocation = records.get(key)
    if invocation is None:
        raise ValueError("macro invocation has no independent source evidence")
    visiting.add(key)
    context = invocation.context
    stack: tuple[str, ...]
    if isinstance(context, SourceMacroInvocationRoot):
        event = events.get(context.event_origin)
        if event is None or not isinstance(event.payload, SourceTextEvent):
            raise ValueError("macro invocation has no source text event")
        tokens, active_guard, stack = event.payload.tokens, event.guard, ()
    elif isinstance(context, MacroExpansionArmID):
        parent_key = (context.invocation_origin, context.macro_name)
        _resolve_macro_invocation(
            parent_key, records, events, snapshots, arena, token_epochs,
            proven, replacements, stacks, visiting)
        parent_arms = proven[parent_key]
        if context not in parent_arms or context not in replacements:
            raise ValueError("macro invocation has no rescan-capable parent binding")
        tokens = replacements[context]
        active_guard = parent_arms[context]
        stack = stacks[parent_key]
    else:
        raise ValueError("macro invocation has an invalid source context")
    offset = invocation.token_offset
    if (type(offset) is not int or offset < 0 or offset >= len(tokens)
            or tokens[offset].origin != invocation.invocation_origin
            or tokens[offset].spelling != invocation.macro_name):
        raise ValueError("macro invocation token differs from its source context")
    token = tokens[offset]
    if token.spelling in stack:
        raise ValueError("macro invocation violates recursive rescan exclusion")
    if not snapshots.contains(token.macro_epoch):
        raise ValueError("macro invocation has no canonical epoch snapshot")
    bindings = snapshots.lookup(token.macro_epoch, token.spelling)
    if bindings is None:
        raise ValueError("macro invocation name has no canonical epoch binding")
    expected: dict[MacroExpansionArmID, GuardID] = {}
    for ordinal, binding in enumerate(bindings):
        guard = arena.and_(active_guard, binding.guard)
        if arena.satisfiable(guard) is Proof.NO:
            continue
        projected = macro_binding_replacement(tokens, offset, binding.value, ordinal)
        if projected is None:
            continue
        arm_id = MacroExpansionArmID(token.origin, token.macro_epoch,
                                     token.spelling, ordinal)
        expected[arm_id] = guard
        if token_epochs is not None:
            for replacement_token in projected.tokens:
                token_epochs[replacement_token.origin] = replacement_token.macro_epoch
        if not isinstance(binding.value, (
                UndefinedMacroValue, ExternalMacroUndefinedValue, UnknownMacroValue)):
            replacements[arm_id] = projected.tokens
    if not expected:
        raise ValueError("macro invocation has no applicable canonical binding")
    proven[key] = expected
    stacks[key] = (*stack, token.spelling)
    visiting.remove(key)


def _visit_ordered_events(
    file: SourceFile,
    expansion: object,
    file_map: dict[FileID, SourceFile],
    active: set[tuple],
) -> Iterator[SourceEvent]:
    identity = (file.file_id, expansion)
    if identity in active:
        raise ValueError("macro source evidence contains an include cycle")
    active.add(identity)
    skipped: set[OriginID] = set()
    for event in file.events:
        if expansion is not None and event.origin.expansion_id != expansion:
            continue
        if event.origin in skipped and isinstance(event.payload, SourceTextEvent):
            skipped.remove(event.origin)
            continue
        yield event
        if isinstance(event.payload, (SourceMacroDefineEvent, SourceMacroUndefEvent)):
            skipped.add(event.origin)
        elif isinstance(event.payload, SourceIncludeEvent):
            skipped.add(event.origin)
            child = file_map.get(event.payload.included_file)
            if child is not None:
                yield from _visit_ordered_events(child, event.payload.expansion_id, file_map, active)
    active.remove(identity)


def _ordered_events(files: tuple[SourceFile, ...]) -> Iterator[SourceEvent]:
    file_map = {file.file_id: file for file in files}
    if len(file_map) != len(files):
        raise ValueError("macro source evidence repeats a source file")
    active: set[tuple] = set()
    if files:
        yield from _visit_ordered_events(files[0], None, file_map, active)


def _validate_macro_epochs(
    files: tuple[SourceFile, ...], epochs: tuple[MacroEpochSnapshot, ...],
    arena: GuardArena,
) -> SourceMacroEnvironmentIndex:
    """Check snapshots and event epochs against ordered typed macro updates."""
    for file in files:
        validate_file_epoch_order(file)
    entries = {entry.expansion_id: entry.entry_epoch for file in files
               for entry in file.expansion_entries}
    entered: set = set()
    index = SourceMacroEnvironmentIndex(epochs)
    snapshots = {snapshot.epoch_id: snapshot for snapshot in epochs}
    slots: dict[str, tuple[GuardedMacroBinding, ...]] = {}
    current: MacroEpochID | None = None
    environment_origin: OriginID | None = None
    expected_epochs: list[MacroEpochID] = []

    def check_snapshot(epoch: MacroEpochID, changed_name: str | None = None) -> None:
        names = sorted(slots) if changed_name is None else (changed_name,)
        expected = MacroEpochSnapshot(epoch, tuple(
            GuardedMacroSlot(name, slots[name]) for name in names))
        if snapshots.get(epoch) != expected:
            raise ValueError("macro epoch snapshot differs from ordered source bindings")
        expected_epochs.append(epoch)

    for event in _ordered_events(files):
        payload = event.payload
        if isinstance(payload, SourceMacroEnvironmentEvent):
            if current is not None:
                raise ValueError("macro source evidence repeats its environment")
            environment_origin = event.origin
            current = MacroEpochID(environment_origin, None)
            slots = initial_macro_slots(payload.candidates, environment_origin, arena)
            check_snapshot(current)
        if event.origin.expansion_id not in entered:
            if entries.get(event.origin.expansion_id) != current:
                raise ValueError("source expansion entry differs from ordered include context")
            entered.add(event.origin.expansion_id)
        if current is None or event.macro_epoch != current:
            raise ValueError("macro source event has an incorrect ordered epoch")
        if isinstance(payload, SourceTextEvent) and any(
                token.macro_epoch != current for token in payload.tokens):
            raise ValueError("source text token has an incorrect ordered macro epoch")
        if isinstance(payload, (SourceMacroDefineEvent, SourceMacroUndefEvent)):
            if environment_origin is None:
                raise ValueError("macro update has no environment")
            definition = (SourceMacroDefinitionValue(
                event.origin, payload.form, payload.parameters, payload.replacement)
                if isinstance(payload, SourceMacroDefineEvent) else UndefinedMacroValue(event.origin))
            slots[payload.name] = updated_macro_slot(
                slots.get(payload.name), environment_origin, payload.name,
                event.guard, definition, arena)
            current = MacroEpochID(event.origin, current.anchor)
            check_snapshot(current, payload.name)
    if tuple(expected_epochs) != tuple(snapshot.epoch_id for snapshot in epochs):
        raise ValueError("macro epoch inventory differs from ordered source events")
    return index
