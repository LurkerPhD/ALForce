"""Validate macro invocations against source events and canonical epoch bindings."""

from __future__ import annotations

from collections.abc import Iterator

from src.hir.guards import GuardArena, Proof
from src.hir.semantic_values import GuardID, OriginID
from src.hir.source_event_builder import (
    initial_macro_slots, macro_binding_replacement, updated_macro_slot,
)
from src.hir.source_model import (
    MacroEpochID, MacroEpochSnapshot, MacroExpansionArmID, SourceFile,
    SourceMacroInvocation, SourceMacroInvocationRoot, SourceTextEvent,
    SourceToken, UndefinedMacroValue, ExternalMacroUndefinedValue, UnknownMacroValue,
    SourceEvent, SourceIncludeEvent, SourceMacroEnvironmentEvent,
    SourceMacroDefineEvent, SourceMacroUndefEvent, SourceMacroDefinitionValue,
    ExternalMacroDefinitionValue, GuardedMacroBinding, GuardedMacroSlot,
)


_InvocationKey = tuple[OriginID, MacroEpochID, str]


def macro_invocation_key(arm: MacroExpansionArmID) -> _InvocationKey:
    return arm.invocation_origin, arm.macro_epoch, arm.macro_name


def validate_macro_invocations(
    files: tuple[SourceFile, ...], epochs: tuple[MacroEpochSnapshot, ...],
    invocations: tuple[SourceMacroInvocation, ...], arena: GuardArena,
) -> dict[_InvocationKey, dict[MacroExpansionArmID, GuardID]]:
    """Derive arm guards without reading any projected syntax-choice guards.

    A context references the original event tokens or a single parent's raw
    replacement. Offset references keep sequential invocations linear in size.
    This shares the producer's single-binding substitution, never its rescan or
    its projected alternatives. Parent links are checked recursively, including
    expansions whose one arm was elided from the normalized token DAG.
    """
    snapshots = _validate_macro_epochs(files, epochs, arena)
    events = {event.origin: event for event in _ordered_events(files)
              if isinstance(event.payload, SourceTextEvent)
              and not next((token.spelling.strip() for token in event.payload.tokens
                            if token.spelling.strip()), "").startswith("#")}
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

    def resolve(key: tuple[OriginID, str]) -> None:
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
            resolve(parent_key)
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
        snapshot = snapshots.get(token.macro_epoch)
        if snapshot is None:
            raise ValueError("macro invocation has no canonical epoch snapshot")
        slots = {slot.name: slot for slot in snapshot.slots}
        if len(slots) != len(snapshot.slots):
            raise ValueError("macro epoch repeats a slot name")
        slot = slots.get(token.spelling)
        if slot is None:
            raise ValueError("macro invocation name has no canonical epoch binding")
        expected: dict[MacroExpansionArmID, GuardID] = {}
        for ordinal, binding in enumerate(slot.bindings):
            guard = arena.and_(active_guard, binding.guard)
            if arena.satisfiable(guard) is Proof.NO:
                continue
            projected = macro_binding_replacement(tokens, offset, binding.value, ordinal)
            if projected is None:
                continue
            arm_id = MacroExpansionArmID(token.origin, token.macro_epoch,
                                         token.spelling, ordinal)
            expected[arm_id] = guard
            if not isinstance(binding.value, (
                    UndefinedMacroValue, ExternalMacroUndefinedValue, UnknownMacroValue)):
                replacements[arm_id] = projected.tokens
        if not expected:
            raise ValueError("macro invocation has no applicable canonical binding")
        proven[key] = expected
        stacks[key] = (*stack, token.spelling)
        visiting.remove(key)

    for key in records:
        resolve(key)
    return {macro_invocation_key(next(iter(arms))): arms
            for arms in proven.values()}


def _ordered_events(files: tuple[SourceFile, ...]) -> Iterator[SourceEvent]:
    file_map = {file.file_id: file for file in files}
    if len(file_map) != len(files):
        raise ValueError("macro source evidence repeats a source file")
    active: set[tuple] = set()

    def visit(file: SourceFile, expansion: object = None) -> Iterator[SourceEvent]:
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
                    yield from visit(child, event.payload.expansion_id)
        active.remove(identity)

    if files:
        yield from visit(files[0])


def _validate_macro_epochs(
    files: tuple[SourceFile, ...], epochs: tuple[MacroEpochSnapshot, ...],
    arena: GuardArena,
) -> dict[MacroEpochID, MacroEpochSnapshot]:
    """Check snapshots and event epochs against ordered typed macro updates."""
    snapshots = {snapshot.epoch_id: snapshot for snapshot in epochs}
    if len(snapshots) != len(epochs):
        raise ValueError("macro provenance repeats an epoch identity")
    slots: dict[str, tuple[GuardedMacroBinding, ...]] = {}
    current: MacroEpochID | None = None
    environment_origin: OriginID | None = None
    expected_epochs: list[MacroEpochID] = []

    def check_snapshot(epoch: MacroEpochID) -> None:
        expected = MacroEpochSnapshot(epoch, tuple(
            GuardedMacroSlot(name, slots[name]) for name in sorted(slots)))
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
            current = MacroEpochID(event.origin, current)
            check_snapshot(current)
    if tuple(expected_epochs) != tuple(snapshot.epoch_id for snapshot in epochs):
        raise ValueError("macro epoch inventory differs from ordered source events")
    return snapshots
