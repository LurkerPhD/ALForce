"""Canonical source epoch deltas and indexed guarded macro lookup."""

from __future__ import annotations

from bisect import bisect_right
from typing import TYPE_CHECKING

from alforce.hir.source_model import (
    GuardedMacroBinding, MacroEpochAnchor, MacroEpochID, MacroEpochSnapshot,
)

if TYPE_CHECKING:
    from alforce.hir.semantic_values import SourceID


class SourceMacroEnvironmentIndex:
    """A derived lookup index over the one ordered source epoch authority.

    Each update is indexed by slot and epoch ordinal. Lookup never hashes,
    prints or traverses a predecessor history; full event/root identity is
    checked against the canonical epoch at that ordinal.
    """

    def __init__(self, epochs: tuple[MacroEpochSnapshot, ...]) -> None:
        self._epochs: dict[MacroEpochAnchor, MacroEpochID] = {}
        self._ordinals: dict[str, list[int]] = {}
        self._bindings: dict[str, list[tuple[GuardedMacroBinding, ...]]] = {}
        previous: MacroEpochID | None = None
        for snapshot in epochs:
            epoch = snapshot.epoch_id
            if epoch.anchor in self._epochs:
                raise ValueError("macro provenance repeats an epoch identity")
            if previous is None:
                if epoch.predecessor is not None:
                    raise ValueError("macro epoch has no initial root")
            elif epoch.predecessor != previous.anchor:
                raise ValueError("macro epoch predecessor differs from ordered source history")
            self._epochs[epoch.anchor] = epoch
            names = tuple(update.name for update in snapshot.updates)
            if len(names) != len(set(names)):
                raise ValueError("macro epoch repeats a slot name")
            for update in snapshot.updates:
                self._ordinals.setdefault(update.name, []).append(epoch.anchor.ordinal)
                self._bindings.setdefault(update.name, []).append(update.bindings)
            previous = epoch

    def contains(self, epoch: MacroEpochID) -> bool:
        return self._epochs.get(epoch.anchor) == epoch

    def lookup(self, epoch: MacroEpochID, name: str) -> tuple[GuardedMacroBinding, ...] | None:
        if not self.contains(epoch):
            raise ValueError("macro lookup references a foreign or incorrect epoch")
        ordinals = self._ordinals.get(name, ())
        position = bisect_right(ordinals, epoch.anchor.ordinal) - 1
        if position < 0:
            return None
        return self._bindings[name][position]


def validate_file_epoch_order(file: object) -> None:
    """Validate each expansion locally from its retained entry event context.

    Owner-level replay additionally attests these entries at actual include
    positions. A standalone included file must not invent an environment root.
    """
    from typing import cast
    from alforce.hir.source_model import (
        SourceFile, SourceTextEvent, SourceMacroDefineEvent, SourceMacroUndefEvent,
        SourceIncludeEvent, SourceMacroEnvironmentEvent,
    )
    file = cast(SourceFile, file)
    registry = file.epoch_ids
    index = SourceMacroEnvironmentIndex(tuple(MacroEpochSnapshot(epoch, ()) for epoch in registry))
    entries = {entry.expansion_id: entry.entry_epoch for entry in file.expansion_entries}
    if len(entries) != len(file.expansion_entries):
        raise ValueError("source file repeats an expansion entry")
    if any(event.origin.file_id != file.file_id for event in file.events):
        raise ValueError("source file event has a foreign physical owner")
    expansions = {event.origin.expansion_id for event in file.events}
    if set(entries) != expansions:
        raise ValueError("source file expansion entries differ from its events")

    def descendant(expansion: object, parent: object) -> bool:
        while expansion is not None:
            if expansion == parent:
                return True
            expansion = getattr(expansion, "caller", None)
        return False

    for expansion, current in entries.items():
        if not index.contains(current):
            raise ValueError("source expansion entry has an incorrect epoch")
        events = [event for event in file.events if event.origin.expansion_id == expansion]
        position = 0
        while position < len(events):
            event = events[position]
            if event.macro_epoch != current:
                raise ValueError("source file event has an incorrect ordered epoch")
            payload = event.payload
            if isinstance(payload, SourceMacroEnvironmentEvent):
                if current.predecessor is not None or current.event_origin != event.origin:
                    raise ValueError("source environment has an incorrect root epoch")
            if isinstance(payload, SourceTextEvent):
                if any(token.macro_epoch != current for token in payload.tokens):
                    raise ValueError("source file text token has an incorrect ordered epoch")
            if isinstance(payload, (SourceMacroDefineEvent, SourceMacroUndefEvent, SourceIncludeEvent)):
                if position + 1 >= len(events):
                    raise ValueError("source macro/include event has no paired raw text")
                text = events[position + 1]
                if (not isinstance(text.payload, SourceTextEvent) or text.origin != event.origin
                        or text.macro_epoch != current
                        or any(token.macro_epoch != current for token in text.payload.tokens)):
                    raise ValueError("source directive raw text has an incorrect ordered epoch")
                position += 1
                if isinstance(payload, SourceIncludeEvent):
                    next_ordinal = current.anchor.ordinal + 1
                    while next_ordinal < len(registry) and descendant(
                            registry[next_ordinal].event_origin.expansion_id, payload.expansion_id):
                        current = registry[next_ordinal]
                        next_ordinal += 1
                else:
                    if isinstance(payload, SourceMacroDefineEvent) and any(
                            token.macro_epoch != current for token in (*payload.parameters, *payload.replacement)):
                        raise ValueError("source macro definition token has an incorrect ordered epoch")
                    expected = MacroEpochID(event.origin, current.anchor)
                    if not index.contains(expected):
                        raise ValueError("source macro event has no canonical successor epoch")
                    current = expected
            position += 1


def source_identity_from_files(files: tuple, file_namespace: bool = False) -> SourceID:
    """Recompute the producer's source-content owner from retained physical text."""
    import hashlib
    from alforce.hir.semantic_values import SourceID
    from alforce.hir.source_model import SourceTextEvent
    if not files:
        raise ValueError("source checkpoint has no physical source root")
    contents = []
    for file in files:
        expansion = file.expansion_entries[-1].expansion_id
        text = "".join(token.spelling for event in file.events
                       if event.origin.expansion_id == expansion
                       and isinstance(event.payload, SourceTextEvent)
                       for token in event.payload.tokens)
        contents.append((file.file_id.key, hashlib.sha256(
            text.encode("utf-8", errors="surrogateescape")).hexdigest()))
    if file_namespace:
        return SourceID(("source-file", *files[0].file_id.key, contents[0][1]))
    identity = hashlib.sha256(repr((files[0].file_id.key, tuple(contents))).encode("utf-8")).hexdigest()
    return SourceID((identity,))
