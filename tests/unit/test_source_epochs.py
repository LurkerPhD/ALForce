"""Validate macro history and per-file event order at the source checkpoint boundary."""

from dataclasses import replace

import pytest

from alforce.hir.semantic_values import FileID
from alforce.hir.source_epochs import (
    SourceMacroEnvironmentIndex,
    source_identity_from_files,
    validate_file_epoch_order,
)
from alforce.hir.source_event_builder import build_source_event_bundle, build_source_event_file
from alforce.hir.source_model import MacroEpochID, SourceMacroDefineEvent, UndefinedMacroValue


def test_macro_lookup_is_scoped_to_the_requested_point_in_source_history():
    bundle = build_source_event_bundle(
        "#define LIMIT 4\n#define LIMIT 8\n#undef LIMIT\nprogram p\nend\n",
        "/src/epochs.F90",
        include_resolver=lambda _name, _path: None,
        source_loader=lambda _path: None,
    )
    root, first, second, removed = (snapshot.epoch_id for snapshot in bundle.macro_epochs)
    index = SourceMacroEnvironmentIndex(bundle.macro_epochs)

    assert index.lookup(root, "LIMIT") is None
    assert index.lookup(first, "LIMIT")[0].value.replacement[0].spelling == "4"
    assert index.lookup(second, "LIMIT")[0].value.replacement[0].spelling == "8"
    (removed_binding,) = index.lookup(removed, "LIMIT")
    assert removed_binding.value == UndefinedMacroValue(removed.event_origin)
    assert index.lookup(removed, "UNKNOWN_NAME") is None

    forged = MacroEpochID(removed.event_origin, first.predecessor)
    assert forged.anchor == first.anchor
    with pytest.raises(ValueError, match="foreign or incorrect epoch"):
        index.lookup(forged, "LIMIT")


def test_macro_epoch_index_rejects_repeated_slots_and_disconnected_history():
    bundle = build_source_event_bundle(
        "#define LIMIT 4\n#define LIMIT 8\nprogram p\nend\n",
        "/src/epochs.F90",
        include_resolver=lambda _name, _path: None,
        source_loader=lambda _path: None,
    )
    root, first, second = bundle.macro_epochs

    with pytest.raises(ValueError, match="repeats an epoch identity"):
        SourceMacroEnvironmentIndex((root, first, first))
    with pytest.raises(ValueError, match="has no initial root"):
        SourceMacroEnvironmentIndex((first, second))
    with pytest.raises(ValueError, match="predecessor differs from ordered source history"):
        SourceMacroEnvironmentIndex((root, second))
    with pytest.raises(ValueError, match="repeats a slot name"):
        SourceMacroEnvironmentIndex((root, replace(first, updates=first.updates * 2)))


def test_file_epoch_order_requires_one_owned_entry_for_each_expansion():
    file = build_source_event_file("#define LIMIT 4\n", "/src/epochs.F90")
    (entry,) = file.expansion_entries
    root_event, *rest = file.events
    foreign_origin = replace(root_event.origin, file_id=FileID(("/src/other.F90",)))
    same_anchor = MacroEpochID(root_event.origin, file.epoch_ids[1].predecessor)
    assert same_anchor.anchor == file.epoch_ids[1].anchor
    validate_file_epoch_order(file)

    with pytest.raises(ValueError, match="repeats an expansion entry"):
        validate_file_epoch_order(replace(file, expansion_entries=(entry, entry)))
    with pytest.raises(ValueError, match="foreign physical owner"):
        validate_file_epoch_order(
            replace(file, events=(replace(root_event, origin=foreign_origin), *rest))
        )
    with pytest.raises(ValueError, match="expansion entries differ from its events"):
        validate_file_epoch_order(replace(file, expansion_entries=()))
    with pytest.raises(ValueError, match="expansion entry has an incorrect epoch"):
        validate_file_epoch_order(
            replace(file, expansion_entries=(replace(entry, entry_epoch=same_anchor),))
        )


def test_macro_environment_event_must_attest_the_initial_epoch_origin():
    file = build_source_event_file("#define LIMIT 4\n", "/src/epochs.F90")
    root, define, *rest = file.events
    with pytest.raises(ValueError, match="environment has an incorrect root epoch"):
        validate_file_epoch_order(replace(file, events=(replace(root, origin=define.origin), define, *rest)))


def test_macro_directive_requires_paired_text_and_a_canonical_successor():
    file = build_source_event_file("#define LIMIT 4\n", "/src/epochs.F90")
    root, define, raw_text = file.events
    assert isinstance(define.payload, SourceMacroDefineEvent)
    assert raw_text.origin == define.origin

    with pytest.raises(ValueError, match="has no paired raw text"):
        validate_file_epoch_order(replace(file, events=(root, define)))
    with pytest.raises(ValueError, match="directive raw text has an incorrect ordered epoch"):
        validate_file_epoch_order(
            replace(file, events=(root, define, replace(raw_text, origin=root.origin)))
        )
    with pytest.raises(ValueError, match="has no canonical successor epoch"):
        validate_file_epoch_order(replace(file, epoch_ids=file.epoch_ids[:1]))


def test_macro_definition_tokens_keep_the_epoch_before_the_update():
    file = build_source_event_file("#define LIMIT 4\n", "/src/epochs.F90")
    root, define, raw_text = file.events
    (replacement,) = define.payload.replacement
    invalid = replace(replacement, macro_epoch=file.epoch_ids[1])
    payload = replace(define.payload, replacement=(invalid,))

    with pytest.raises(ValueError, match="definition token has an incorrect ordered epoch"):
        validate_file_epoch_order(replace(file, events=(root, replace(define, payload=payload), raw_text)))


def test_source_identity_requires_a_physical_root():
    with pytest.raises(ValueError, match="has no physical source root"):
        source_identity_from_files(())
