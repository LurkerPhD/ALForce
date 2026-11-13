"""Canonical source checkpoint graphs preserve source/epoch authority."""

from copy import deepcopy
from dataclasses import fields, is_dataclass
import json

import pytest

from src.hir.source_checkpoint import source_checkpoint_from_data
from src.hir.source_event_builder import (
    build_source_event_bundle, build_source_event_file,
    source_event_bundle_from_data, source_event_bundle_to_data,
    source_event_file_to_data, source_token_dag_from_data, source_token_dag_to_data,
    token_dag_from_source_bundle, token_dag_from_source_file,
)
from src.hir.source_epochs import SourceMacroEnvironmentIndex
from src.hir.source_model import MacroEpochID, MacroEpochAnchor, SourceFile, SourceTextEvent
from src.hir.source_program_builder import build_source_program, source_program_from_data, source_program_to_data
from src.parser.guarded import parse_token_dag


def _build(source, path="/src/graph.F90", includes=None):
    includes = includes or {}
    bundle = build_source_event_bundle(
        source, path, lambda name, _path: f"/src/{name}" if name in includes else None,
        lambda path: includes.get(path.removeprefix("/src/")))
    dag = token_dag_from_source_bundle(bundle)
    program = build_source_program(parse_token_dag(dag, source_path=path, free_format=True), bundle, dag)
    return bundle, dag, program


def _row(data, ref):
    return data["checkpoint"]["records"][ref["index"]]


def _refs(value):
    if isinstance(value, dict):
        if value.get("record") in ("SourceRef", "SourceEpochRegistryRef"):
            yield value
        for child in value.values():
            yield from _refs(child)
    elif isinstance(value, list):
        for child in value:
            yield from _refs(child)


def _walk(value):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


_SOURCE = "#define D x\nsubroutine p(D)\nend\n"


@pytest.mark.parametrize("root", ["file", "bundle", "dag", "program"])
def test_checkpoint_boundaries_json_roundtrip_with_shared_canonical_epochs(root):
    bundle, dag, program = _build(_SOURCE)
    value, encode, decode = {
        "file": (bundle.files[0], source_event_file_to_data,
                 lambda data: source_checkpoint_from_data(data, SourceFile)),
        "bundle": (bundle, source_event_bundle_to_data, source_event_bundle_from_data),
        "dag": (dag, source_token_dag_to_data, source_token_dag_from_data),
        "program": (program, source_program_to_data, source_program_from_data),
    }[root]
    data = encode(value)
    restored = decode(json.loads(json.dumps(data)))
    assert restored == value
    epochs = restored.epoch_ids if root in ("file", "dag") else tuple(e.epoch_id for e in restored.macro_epochs)
    tokens = [row for row in data["checkpoint"]["records"] if row["record"] == "SourceToken"]
    assert len([row for row in data["checkpoint"]["records"] if row["record"] == "MacroEpochID"]) == len(epochs)
    assert all(row["macro_epoch"]["record"] == "SourceRef" for row in tokens)
    if root == "file":
        text = next(event for event in restored.events
                    if isinstance(event.payload, SourceTextEvent)
                    and any(token.spelling == "subroutine" for token in event.payload.tokens))
        assert text.macro_epoch is epochs[1]
        assert all(token.macro_epoch is epochs[1] for token in text.payload.tokens)


@pytest.mark.parametrize("kind", ["event", "token", "entry"])
def test_independent_source_file_rejects_wrong_registered_epoch(kind):
    file = build_source_event_file(_SOURCE, "/src/file-epoch.F90")
    data = source_event_file_to_data(file)
    if kind == "event":
        data["events"][-1]["macro_epoch"] = deepcopy(data["checkpoint"]["epochs"][0])
    elif kind == "token":
        token = next(row for row in data["checkpoint"]["records"]
                     if row["record"] == "SourceToken" and row["spelling"] == "subroutine")
        token["macro_epoch"] = deepcopy(data["checkpoint"]["epochs"][0])
    else:
        data["expansion_entries"][0]["entry_epoch"] = deepcopy(data["checkpoint"]["epochs"][-1])
    with pytest.raises(ValueError, match="epoch"):
        source_checkpoint_from_data(data, SourceFile)


@pytest.mark.parametrize("producer", ["file", "bundle"])
def test_independent_dag_rejects_token_epoch_from_another_registered_event(producer):
    if producer == "file":
        dag = token_dag_from_source_file(build_source_event_file(_SOURCE, "/src/dag-epoch.F90"))
    else:
        _bundle, dag, _program = _build(_SOURCE)
    data = source_token_dag_to_data(dag)
    token = next(row for row in data["checkpoint"]["records"]
                 if row["record"] == "SourceToken" and row["spelling"] == "subroutine")
    assert token["macro_epoch"] != data["checkpoint"]["epochs"][0]
    token["macro_epoch"] = deepcopy(data["checkpoint"]["epochs"][0])
    with pytest.raises(ValueError, match="epoch"):
        source_token_dag_from_data(data)


def test_dag_macro_expansion_token_epoch_is_attested_by_canonical_parent_binding():
    _bundle, dag, _program = _build(
        "#define D x\n#define OUT D\nsubroutine p(OUT)\nend\n")
    data = source_token_dag_to_data(dag)
    # Find the expanded x, rather than its definition's physical source token.
    token = next(row for row in data["checkpoint"]["records"]
                 if row["record"] == "SourceToken" and row["spelling"] == "x"
                 and _row(data, _row(data, row["origin"])["expansion_id"])["caller"] is not None)
    token["macro_epoch"] = deepcopy(data["checkpoint"]["epochs"][0])
    with pytest.raises(ValueError, match="epoch"):
        source_token_dag_from_data(data)


def test_dag_expansion_spelling_is_attested_after_the_actual_normalizer():
    _bundle, dag, _program = _build(_SOURCE)
    assert source_token_dag_from_data(source_token_dag_to_data(dag)) == dag
    data = source_token_dag_to_data(dag)
    token = next(row for row in data["checkpoint"]["records"]
                 if row["record"] == "SourceToken" and row["spelling"] == "x"
                 and _row(data, _row(data, row["origin"])["expansion_id"])["caller"] is not None)
    token["spelling"] = "forged"
    with pytest.raises(ValueError, match="independent normalized source"):
        source_token_dag_from_data(data)


@pytest.mark.parametrize("mutation", ["missing", "wrong_kind", "cross_source", "negative", "boolean", "cycle", "duplicate", "anchor", "delta", "epoch", "inline", "extra", "retag_scope"])
def test_checkpoint_rejects_invalid_references_and_epoch_graph(mutation):
    bundle, _dag, _program = _build(_SOURCE)
    data = source_event_bundle_to_data(bundle)
    records = data["checkpoint"]["records"]
    if mutation == "missing":
        records.pop()
    elif mutation in ("wrong_kind", "cross_source", "negative", "boolean"):
        ref = data["files"][0]["events"][-1]["macro_epoch"]
        if mutation == "wrong_kind":
            ref["kind"] = "SourceToken"
        elif mutation == "cross_source":
            ref["source"] = ["foreign-source"]
        else:
            ref["index"] = -1 if mutation == "negative" else True
    elif mutation == "cycle":
        ordinal = next(i for i, row in enumerate(records) if row["record"] == "MacroEpochID")
        records[ordinal]["event_origin"]["index"] = ordinal
    elif mutation == "duplicate":
        records.append(deepcopy(records[0]))
    elif mutation == "anchor":
        anchor = next(row for row in records if row["record"] == "MacroEpochAnchor")
        anchor["ordinal"] += 1
    elif mutation == "delta":
        data["macro_epochs"][-1]["updates"] = []
    elif mutation == "epoch":
        data["macro_epochs"][-1]["epoch_id"] = deepcopy(data["macro_epochs"][0]["epoch_id"])
    elif mutation == "inline":
        data["files"][0]["events"][-1]["macro_epoch"] = deepcopy(_row(data, data["checkpoint"]["epochs"][-1]))
    elif mutation == "extra":
        records[0]["unknown"] = "forbidden"
    else:
        old = data["checkpoint"]["source"]
        replacement = ["retagged-source"]
        for ref in _refs(data):
            ref["source"] = replacement
        data["checkpoint"]["source"] = replacement
        for value in _walk(data):
            if value.get("record") == "SourceID" and value.get("key") == old:
                value["key"] = replacement
    with pytest.raises(ValueError):
        source_event_bundle_from_data(data)


def test_standalone_included_file_keeps_its_entry_without_inventing_an_environment():
    bundle, dag, program = _build(
        '#define M old\n#include "defs.inc"\n#undef M\n#include "defs.inc"\n'
        'subroutine p(M)\nend\n', includes={"defs.inc": "#define M value\n"})
    file = bundle.files[1]
    assert len(file.expansion_entries) == 2
    assert source_checkpoint_from_data(json.loads(json.dumps(source_event_file_to_data(file))), SourceFile) == file
    assert source_token_dag_from_data(source_token_dag_to_data(dag)) == dag
    assert source_program_from_data(source_program_to_data(program)) == program


def test_long_update_chain_has_flat_identity_hashes_and_linear_record_graph():
    counts = []
    for count in (350, 700, 1400):
        source = "".join(f"#define D {i}\n" for i in range(count)) + "program p\nx=D\nend\n"
        bundle, dag, program = _build(source, "/src/long-chain.F90")
        assert len(bundle.macro_epochs) == count + 1
        assert sum(len(epoch.updates) for epoch in bundle.macro_epochs) == count
        assert len({hash(epoch.epoch_id) for epoch in bundle.macro_epochs}) == count + 1
        assert all(epoch.epoch_id.predecessor is None or isinstance(epoch.epoch_id.predecessor, MacroEpochAnchor)
                   for epoch in bundle.macro_epochs)
        environment = SourceMacroEnvironmentIndex(bundle.macro_epochs)
        value = environment.lookup(bundle.macro_epochs[-1].epoch_id, "D")[0].value
        assert value.replacement[0].spelling == str(count - 1)
        data = source_program_to_data(program)
        assert source_program_from_data(json.loads(json.dumps(data))) == program
        assert source_token_dag_from_data(json.loads(json.dumps(source_token_dag_to_data(dag)))) == dag
        assert source_event_bundle_from_data(json.loads(json.dumps(source_event_bundle_to_data(bundle)))) == bundle
        records = data["checkpoint"]["records"]
        assert sum(row["record"] == "MacroEpochID" for row in records) == count + 1
        counts.append(len(records))
    assert counts[1] < counts[0] * 2.1
    assert counts[2] < counts[1] * 2.1


def test_step3_serializes_only_source_references_in_compatibility_views(tmp_path):
    from src.steps.step2_preproc import _build_preproc_file_record
    from src.steps.step3_parse import _parse_file_worker
    path = tmp_path / "embedded.F90"
    path.write_text("#if A\n#define D x\n#else\n#define D y\n#endif\nsubroutine p(D)\nend\n")
    preproc = _build_preproc_file_record({"id": "embedded", "path": str(path), "flags": {}}, [], "gfortran")
    result = _parse_file_worker(preproc)
    restored = json.loads(json.dumps(result))
    assert restored["status"] == "ok"
    assert restored["guarded_syntax"]["record"] == "SourceProgramSyntaxView"
    assert restored["units"][0]["params"][0]["record"] == "SourceProgramFieldRef"
    assert not any(value.get("record") in ("SourceToken", "MacroEpochID", "SourceFieldValueChoice")
                   for value in _walk(restored["units"]))
    assert source_program_from_data(restored["source_program"]).source_id.key == tuple(
        restored["units"][0]["params"][0]["source"])


def test_owner_replay_rejects_locally_consistent_include_entry_retiming():
    bundle = build_source_event_bundle(
        '#define ROOT 1\n#include "plain.inc"\nprogram p\nend\n', "/src/include-owner.F90",
        lambda name, _path: "/src/plain.inc" if name == "plain.inc" else None,
        lambda _path: "subroutine child()\nend\n")
    child = bundle.files[1]

    def retime(data, file):
        epoch = data["checkpoint"]["epochs"][0]
        file["expansion_entries"][0]["entry_epoch"] = deepcopy(epoch)
        for event in file["events"]:
            event["macro_epoch"] = deepcopy(epoch)
            if event["payload"]["record"] == "SourceTextEvent":
                for reference in event["payload"]["tokens"]:
                    _row(data, reference)["macro_epoch"] = deepcopy(epoch)

    local = source_event_file_to_data(child)
    retime(local, local)
    # The child alone has no caller stream: this change is locally consistent.
    source_checkpoint_from_data(local, SourceFile)
    data = source_event_bundle_to_data(bundle)
    retime(data, data["files"][1])
    with pytest.raises(ValueError, match="entry differs from ordered include context"):
        source_event_bundle_from_data(data)


def test_real_guard_dependent_slot_binding_edges_are_quantified_not_hidden():
    for count in range(1, 7):
        text = "".join(f"#if F{i}\n#define M value{i}\n#endif\n" for i in range(count))
        bundle, dag, program = _build(text + "program p\nend\n")
        # Each update changes every surviving residual guard plus its new arm.
        binding_edges = sum(len(slot.bindings) for epoch in bundle.macro_epochs for slot in epoch.updates)
        assert binding_edges == count * (count + 3) // 2
        assert source_program_from_data(source_program_to_data(program)) == program
        assert source_token_dag_from_data(source_token_dag_to_data(dag)) == dag


def test_checkpoint_rejects_valid_unreachable_shared_record():
    bundle, _dag, _program = _build(_SOURCE)
    data = source_event_bundle_to_data(bundle)
    data["checkpoint"]["records"].append({
        "record": "SourceSpan", "start_line": 9999, "start_column": 1,
        "end_line": 9999, "end_column": 1,
    })
    with pytest.raises(ValueError, match="contains unreachable shared records"):
        source_event_bundle_from_data(data)


def test_checkpoint_rejects_distinct_epochs_with_the_same_complete_anchor():
    bundle, _dag, _program = _build("#define D x\n#define D y\nsubroutine p(D)\nend\n")
    data = source_event_bundle_to_data(bundle)
    epochs = data["checkpoint"]["epochs"]
    earlier, later = _row(data, epochs[1]), _row(data, epochs[2])
    assert earlier["event_origin"] != later["event_origin"]
    later["predecessor"] = deepcopy(earlier["predecessor"])
    with pytest.raises(ValueError, match="macro provenance repeats an epoch identity"):
        source_event_bundle_from_data(data)


@pytest.mark.parametrize("context", ["unit", "if", "do"])
def test_step3_nested_guarded_compatibility_shell_uses_canonical_choice_key(tmp_path, context):
    from src.steps.step2_preproc import _build_preproc_file_record
    from src.steps.step3_parse import _parse_file_worker
    choice = "#if A\ncall f()\n#else\ncall g()\n#endif\n"
    middle = {"unit": choice, "if": "if (.true.) then\n" + choice + "end if\n",
              "do": "do i=1,2\n" + choice + "end do\n"}[context]
    path = tmp_path / (context + ".F90")
    path.write_text("subroutine p()\n" + middle + "end\n")
    preproc = _build_preproc_file_record({"id": context, "path": str(path), "flags": {}}, [], "gfortran")
    result = json.loads(json.dumps(_parse_file_worker(preproc)))
    assert result["status"] == "ok"
    references = [value for value in _walk(result["units"])
                  if value.get("record") == "SourceProgramChoiceRef"]
    assert len(references) == 1
    reference = references[0]
    assert reference["source"] == result["source_program"]["source_id"]["key"]
    canonical = [value for value in _walk(result["source_program"]["nodes"])
                 if value.get("record") == "SourceChoice"]
    assert any(reference["choice_key"] == {
        "continuation_key": value["continuation_key"], "source_guard": value["source_guard"],
        "alternatives": [{"arm_id": arm["arm_id"], "guard": arm["guard"]}
                         for arm in value["alternatives"]],
    } for value in canonical)
    assert not any(value.get("record") in ("SourceToken", "MacroEpochID", "SourceChoice")
                   for value in _walk(result["units"]))
    source_program_from_data(result["source_program"])
