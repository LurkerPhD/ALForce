"""Canonical source checkpoint graphs preserve source/epoch authority."""

from copy import deepcopy
from dataclasses import is_dataclass, replace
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
from src.hir.semantic_values import GuardID
from src.hir.source_model import (
    MacroEpochID,
    MacroEpochAnchor,
    NoSourceValue,
    SourceFile,
    SourceField,
    SourceLiteralKindForm,
    SourceLiteralKindSite,
    SourceLiteralKindSyntax,
    SourceTypeSelectorKind,
    SourceTypeSelectorSyntax,
    SourceNameSyntax,
    SourceNode,
    SourceChoice,
    SourceSyntaxClass,
    SourceTextEvent,
    SourceToken,
    SourceTokenSlice,
    SourceScalarValue,
)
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


def _tokens_in_dag(items):
    pending = list(reversed(items))
    while pending:
        item = pending.pop()
        if isinstance(item, SourceToken):
            yield item
        elif isinstance(item, SourceChoice):
            for alternative in reversed(item.alternatives):
                pending.extend(reversed(alternative.items))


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


def test_source_program_checkpoint_roundtrips_exact_named_literal_kind_syntax():
    _bundle, dag, program = _build(
        "program p\ninteger, parameter :: wp=8, x=2_wp\nend\n", "/src/kind-source.F90")
    token = next(item for item in _tokens_in_dag(dag.items)
                 if item.spelling == "_wp")
    name = SourceNameSyntax("wp", (SourceTokenSlice(token, 1, 3),))
    kind_syntax = SourceLiteralKindSyntax(
        SourceLiteralKindSite.SUFFIX,
        SourceLiteralKindForm.NAMED,
        "_wp",
        (SourceTokenSlice(token, 0, 3),),
        name,
        next(node.source_guard for node in program.nodes
             if node.syntax_class is SourceSyntaxClass.LITERAL),
    )
    literal_index = next(index for index, node in enumerate(program.nodes)
                         if node.syntax_class is SourceSyntaxClass.LITERAL)
    literal = program.nodes[literal_index]
    literal_fields = tuple(
        replace(field, items=(kind_syntax,))
        if field.field_key == ("kind_syntax",) else field
        for field in literal.fields
    )
    nodes = list(program.nodes)
    nodes[literal_index] = replace(literal, fields=literal_fields)
    source_program = replace(program, nodes=tuple(nodes))

    data = source_program_to_data(source_program)
    restored = source_program_from_data(json.loads(json.dumps(data)))

    assert restored == source_program
    row = next(row for row in data["checkpoint"]["records"]
               if row["record"] == "SourceToken" and row["spelling"] == "_wp")
    assert row["spelling"] == token.spelling
    encoded_kind = next(item for item in _walk(data)
                        if item.get("record") == "SourceLiteralKindSyntax")
    encoded_slice = encoded_kind["source_slices"][0]
    assert encoded_slice["record"] == "SourceTokenSlice"
    assert encoded_slice["token"]["record"] == "SourceRef"

    malformed = deepcopy(data)
    malformed_kind = next(item for item in _walk(malformed)
                          if item.get("record") == "SourceLiteralKindSyntax")
    malformed_kind["source_slices"][0]["end"] = len(token.spelling) + 1
    with pytest.raises(ValueError, match="outside its original token"):
        source_program_from_data(malformed)


def test_source_literal_kind_record_rejects_wrong_name_subspan():
    _bundle, dag, program = _build(
        "program p\ninteger, parameter :: wp=8, x=2_wp\nend\n", "/src/kind-slice.F90")
    tokens = tuple(_tokens_in_dag(dag.items))
    token = next(item for item in tokens if item.spelling == "_wp")
    other_name_token = next(item for item in tokens
                            if item.spelling == "wp" and item is not token)
    guard = next(node.source_guard for node in program.nodes
                 if node.syntax_class is SourceSyntaxClass.LITERAL)
    name = SourceNameSyntax("wp", (SourceTokenSlice(other_name_token, 0, 2),))

    with pytest.raises(ValueError, match="exact source subspan"):
        SourceLiteralKindSyntax(
            SourceLiteralKindSite.SUFFIX,
            SourceLiteralKindForm.NAMED,
            "_wp",
            (SourceTokenSlice(token, 0, 3),),
            name,
            guard,
        )


def test_source_literal_kind_codec_rejects_placement_underscore_digits_and_name():
    _bundle, _dag, program = _build(
        "program p\ninteger :: numeric=2_8, named=3_wp, other=4_x\nend\n",
        "/src/kind-codec-reject.F90")
    encoded = source_program_to_data(program)

    def literal_node(data, spelling):
        return next(node for node in data["nodes"]
                    if node.get("record") == "SourceNode"
                    and node["syntax_class"]["value"] == "Literal"
                    and any(field["field_key"] == ["kind_syntax"]
                            and any(item.get("record") == "SourceLiteralKindSyntax"
                                    and item["spelling"] == spelling
                                    for item in field["items"])
                            for field in node["fields"]))

    malformed = deepcopy(encoded)
    numeric = literal_node(malformed, "_8")
    next(field for field in numeric["fields"]
         if field["field_key"] == ["kind_syntax"])["field_key"] = [
             "character_kind_prefix"]
    with pytest.raises(ValueError, match="source node schema mismatch for Literal"):
        source_program_from_data(malformed)

    malformed = deepcopy(encoded)
    numeric_kind = next(item for item in _walk(malformed)
                        if item.get("record") == "SourceLiteralKindSyntax"
                        and item["spelling"] == "_8")
    numeric_kind["spelling"] = "8"
    with pytest.raises(ValueError, match="leading underscore"):
        source_program_from_data(malformed)

    malformed = deepcopy(encoded)
    kind = next(item for item in _walk(malformed)
                if item.get("record") == "SourceLiteralKindSyntax"
                and item["spelling"] == "_wp")
    token_index = next(index for index, row in enumerate(
        malformed["checkpoint"]["records"])
        if row.get("record") == "SourceToken" and row["spelling"] == "_x")
    kind["form"] = {"record": "SourceLiteralKindForm", "value": "numeric"}
    kind["spelling"] = "_x"
    kind["source_slices"] = [{
        "record": "SourceTokenSlice",
        "token": {"record": "SourceRef", "source": malformed["checkpoint"]["source"],
                  "kind": "SourceToken", "index": token_index},
        "start": 0, "end": 2,
    }]
    kind["name"] = {"record": "NoSourceValue"}
    with pytest.raises(ValueError, match="numeric literal kind must contain only digits"):
        source_program_from_data(malformed)

    malformed = deepcopy(encoded)
    named = next(item for item in _walk(malformed)
                 if item.get("record") == "SourceLiteralKindSyntax"
                 and item["spelling"] == "_wp")
    name_token = named["name"]["source_slices"][0]["token"]
    named["name"] = {
        "record": "SourceNameSyntax", "spelling": "p",
        "source_slices": [{
            "record": "SourceTokenSlice", "token": name_token,
            "start": 2, "end": 3,
        }],
    }
    with pytest.raises(ValueError, match="exact source subspan"):
        source_program_from_data(malformed)


def test_source_literal_kind_record_covers_all_suffix_and_character_prefix_forms():
    bundle = build_source_event_bundle(
        "program p\ninteger :: a=2_8, b=3_wp\n"
        "character :: c=1_'x', d=wp_'x'\nend\n",
        "/src/kind-forms.F90", lambda _name, _path: None, lambda _path: "",
    )
    dag = token_dag_from_source_bundle(bundle)
    tokens = {token.spelling: token for token in _tokens_in_dag(dag.items)}
    guard = GuardID(("true",))

    no_kind = SourceLiteralKindSyntax(
        SourceLiteralKindSite.NONE, SourceLiteralKindForm.NONE,
        "", (), NoSourceValue(), guard)
    numeric_suffix = SourceLiteralKindSyntax(
        SourceLiteralKindSite.SUFFIX, SourceLiteralKindForm.NUMERIC,
        "_8", (SourceTokenSlice(tokens["_8"], 0, 2),), NoSourceValue(), guard)
    named_suffix = SourceLiteralKindSyntax(
        SourceLiteralKindSite.SUFFIX, SourceLiteralKindForm.NAMED,
        "_wp", (SourceTokenSlice(tokens["_wp"], 0, 3),),
        SourceNameSyntax("wp", (SourceTokenSlice(tokens["_wp"], 1, 3),)), guard)
    numeric_prefix = SourceLiteralKindSyntax(
        SourceLiteralKindSite.CHARACTER_PREFIX, SourceLiteralKindForm.NUMERIC,
        "1_", (SourceTokenSlice(tokens["1"], 0, 1),
               SourceTokenSlice(tokens["_"], 0, 1)), NoSourceValue(), guard)
    named_prefix = SourceLiteralKindSyntax(
        SourceLiteralKindSite.CHARACTER_PREFIX, SourceLiteralKindForm.NAMED,
        "wp_", (SourceTokenSlice(tokens["wp_"], 0, 3),),
        SourceNameSyntax("wp", (SourceTokenSlice(tokens["wp_"], 0, 2),)), guard)

    assert tuple(record.form for record in (
        no_kind, numeric_suffix, named_suffix, numeric_prefix, named_prefix,
    )) == (
        SourceLiteralKindForm.NONE,
        SourceLiteralKindForm.NUMERIC,
        SourceLiteralKindForm.NAMED,
        SourceLiteralKindForm.NUMERIC,
        SourceLiteralKindForm.NAMED,
    )


def test_source_program_roundtrips_native_literal_kind_forms_and_logical_literal():
    source = (
        "program p\ninteger, parameter :: wp=4\ninteger :: i\n"
        "logical :: l\ncharacter :: c\ni=1_8\nl=.true._wp\n"
        "c=2_'a'\nc=wp_'b'\nc='c'\nend program p\n")
    _bundle, dag, program = _build(source, "/src/all-kind-forms.F90")
    literals = [node for node in program.nodes
                if node.syntax_class is SourceSyntaxClass.LITERAL]
    kind_records = [field.items[0] for node in literals for field in node.fields
                    if field.field_key in (("kind_syntax",),
                                           ("character_kind_prefix",))
                    and field.items and isinstance(
                        field.items[0], SourceLiteralKindSyntax)]
    assert len(kind_records) == 6
    assert {(kind.site, kind.form) for kind in kind_records} == {
        (SourceLiteralKindSite.NONE, SourceLiteralKindForm.NONE),
        (SourceLiteralKindSite.SUFFIX, SourceLiteralKindForm.NUMERIC),
        (SourceLiteralKindSite.SUFFIX, SourceLiteralKindForm.NAMED),
        (SourceLiteralKindSite.CHARACTER_PREFIX, SourceLiteralKindForm.NUMERIC),
        (SourceLiteralKindSite.CHARACTER_PREFIX, SourceLiteralKindForm.NAMED),
    }
    numeric_prefix = next(kind for kind in kind_records
                          if kind.site is SourceLiteralKindSite.CHARACTER_PREFIX
                          and kind.form is SourceLiteralKindForm.NUMERIC)
    assert tuple((part.token.spelling, part.start, part.end)
                 for part in numeric_prefix.source_slices) == (("2", 0, 1), ("_", 0, 1))
    logical_suffix = next(kind for kind in kind_records
                          if kind.site is SourceLiteralKindSite.SUFFIX
                          and kind.form is SourceLiteralKindForm.NAMED)
    assert logical_suffix.spelling == "_wp"
    assert tuple((part.token.spelling, part.start, part.end)
                 for part in logical_suffix.source_slices) == (
                     ("_wp", 0, 1), ("_wp", 1, 3))
    named_prefix = next(kind for kind in kind_records
                        if kind.site is SourceLiteralKindSite.CHARACTER_PREFIX
                        and kind.form is SourceLiteralKindForm.NAMED)
    assert named_prefix.spelling == "wp_"
    assert tuple((part.token.spelling, part.start, part.end)
                 for part in named_prefix.source_slices) == (
                     ("wp_", 0, 2), ("wp_", 2, 3))
    numeric_suffix = next(kind for kind in kind_records
                          if kind.site is SourceLiteralKindSite.SUFFIX
                          and kind.form is SourceLiteralKindForm.NUMERIC)
    assert tuple((part.token.spelling, part.start, part.end)
                 for part in numeric_suffix.source_slices) == (
                     ("_8", 0, 1), ("_8", 1, 2))
    assert all(any(token is part.token for token in _tokens_in_dag(dag.items))
               for kind in kind_records for part in kind.source_slices)
    assert sum(kind.site is SourceLiteralKindSite.NONE for kind in kind_records) == 2

    encoded = source_program_to_data(program)
    restored = source_program_from_data(json.loads(json.dumps(encoded)))
    assert restored == program
    encoded_kinds = [item for item in _walk(encoded)
                     if item.get("record") == "SourceLiteralKindSyntax"]
    assert len(encoded_kinds) >= 6
    assert all(all(part["token"]["record"] == "SourceRef"
                   for part in item["source_slices"])
               for item in encoded_kinds)
def test_source_type_selector_checkpoint_roundtrip_and_closed_owner_schema():
    from src.hir.source_model import validate_source_node_schema

    _bundle, dag, program = _build(
        "program p\ninteger(kind=8) :: x\nend\n", "/src/type-selector.F90")
    declaration_index = next(
        index for index, node in enumerate(program.nodes)
        if node.syntax_class is SourceSyntaxClass.DECLARATION)
    declaration = program.nodes[declaration_index]
    selector_field = next(field for field in declaration.fields
                          if field.field_key == ("kind_selector",))
    assert len(selector_field.items) == 1
    selector = selector_field.items[0]
    assert isinstance(selector, SourceTypeSelectorSyntax)
    assert selector.selector is SourceTypeSelectorKind.TYPE_KIND
    assert selector.source_slices
    assert selector.source_guard == declaration.source_guard

    validate_source_node_schema(declaration)
    data = source_program_to_data(program)
    restored = source_program_from_data(json.loads(json.dumps(data)))
    assert restored == program
    record = next(item for item in _walk(data)
                  if item.get("record") == "SourceTypeSelectorSyntax")
    assert record["selector"]["value"] == "type_kind"
    assert len(record["source_slices"]) == len(selector.source_slices)
    assert all(item["token"]["record"] == "SourceRef"
               for item in record["source_slices"])

    wrong_node = declaration
    wrong_selector = replace(selector, source_guard=GuardID(("wrong",)))
    wrong_node = replace(
        wrong_node, fields=(*wrong_node.fields[:-1],
                            replace(selector_field, items=(wrong_selector,))))
    with pytest.raises(ValueError, match="guard differs from its owner"):
        validate_source_node_schema(wrong_node)

    malformed = deepcopy(data)
    encoded = next(item for item in _walk(malformed)
                   if item.get("record") == "SourceTypeSelectorSyntax")
    encoded["source_slices"][0]["end"] = len(
        selector.source_slices[0].token.spelling) + 1
    with pytest.raises(ValueError, match="outside its original token"):
        source_program_from_data(malformed)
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


@pytest.fixture
def source_token_for_syntax_records():
    file = build_source_event_file("name\n", "/src/record.F90")
    return next(
        token for event in file.events if isinstance(event.payload, SourceTextEvent)
        for token in event.payload.tokens if token.spelling == "name"
    )


@pytest.mark.parametrize(("token_override", "start", "end", "message"), [
    ("name", 0, 4, "requires an original SourceToken"),
    (None, False, 4, "offsets must be integers"),
    (None, 0, 4.0, "offsets must be integers"),
])
def test_source_token_slice_rejects_untyped_tokens_and_offsets(
    source_token_for_syntax_records, token_override, start, end, message,
):
    token = source_token_for_syntax_records if token_override is None else token_override
    with pytest.raises(TypeError, match=message):
        SourceTokenSlice(token, start, end)


def test_source_name_requires_its_exact_spelling_and_immutable_slices(source_token_for_syntax_records):
    first = SourceTokenSlice(source_token_for_syntax_records, 0, 2)
    last = SourceTokenSlice(source_token_for_syntax_records, 2, 4)
    name = SourceNameSyntax("name", (first, last))
    assert [part.spelling for part in name.source_slices] == ["na", "me"]
    with pytest.raises(ValueError, match="non-empty string"):
        SourceNameSyntax("", (first, last))
    with pytest.raises(TypeError, match="immutable exact token slices"):
        SourceNameSyntax("name", [first, last])
    with pytest.raises(TypeError, match="immutable exact token slices"):
        SourceNameSyntax("name", ())
    with pytest.raises(TypeError, match="immutable exact token slices"):
        SourceNameSyntax("name", (source_token_for_syntax_records,))
    with pytest.raises(ValueError, match="do not spell the retained name"):
        SourceNameSyntax("name", (last, first))


@pytest.mark.parametrize(("fields", "exc", "message"), [
    ({"site": "none"}, TypeError, "site must be registered"),
    ({"form": "none"}, TypeError, "form must be registered"),
    ({"spelling": 8}, TypeError, "spelling must be a string"),
    ({"source_slices": []}, TypeError, "immutable exact token slices"),
    ({"source_guard": "guard"}, TypeError, "inherited source guard"),
    ({"spelling": "_8"}, ValueError, "absent literal kind cannot retain"),
    ({"site": SourceLiteralKindSite.CHARACTER_PREFIX, "spelling": "name"},
     ValueError, "prefix must include its trailing underscore"),
    ({"site": SourceLiteralKindSite.SUFFIX, "spelling": "_8"},
     ValueError, "slices do not spell the written component"),
])
def test_literal_kind_rejects_bad_record_fields(fields, exc, message):
    from src.hir.guards import GuardArena

    absent = SourceLiteralKindSyntax(
        SourceLiteralKindSite.NONE, SourceLiteralKindForm.NONE, "", (),
        NoSourceValue(), GuardArena().true(),
    )
    with pytest.raises(exc, match=message):
        replace(absent, **fields)


def test_literal_kind_requires_a_written_form_and_a_typed_name():
    from src.hir.guards import GuardArena

    file = build_source_event_file("x = 2_wp\n", "/src/record.F90")
    token = next(
        token for event in file.events if isinstance(event.payload, SourceTextEvent)
        for token in event.payload.tokens if token.spelling.endswith("_wp")
    )
    start = len(token.spelling) - 3
    slices = (SourceTokenSlice(token, start, start + 3),)
    guard = GuardArena().true()
    with pytest.raises(ValueError, match="written literal kind must be numeric or named"):
        SourceLiteralKindSyntax(
            SourceLiteralKindSite.SUFFIX, SourceLiteralKindForm.NONE, "_wp",
            slices, NoSourceValue(), guard,
        )
    with pytest.raises(TypeError, match="named literal kind requires source name syntax"):
        SourceLiteralKindSyntax(
            SourceLiteralKindSite.SUFFIX, SourceLiteralKindForm.NAMED, "_wp",
            slices, NoSourceValue(), guard,
        )


@pytest.mark.parametrize(("fields", "message"), [
    ({"selector": "type_kind"}, "kind must be registered"),
    ({"source_slices": ()}, "exact immutable source token slices"),
    ({"source_guard": False}, "inherited source guard"),
    ({"syntax": {"value": "name"}}, "syntax is not a registered source value"),
    ({"expression": {"value": "name"}}, "expression is not a registered source value"),
])
def test_type_selector_requires_typed_and_source_anchored_values(
    source_token_for_syntax_records, fields, message,
):
    from src.hir.guards import GuardArena

    slices = (SourceTokenSlice(source_token_for_syntax_records, 0, 4),)
    name = SourceNameSyntax("name", slices)
    selector = SourceTypeSelectorSyntax(
        SourceTypeSelectorKind.TYPE_KIND, slices, name, name, GuardArena().true(),
    )
    with pytest.raises(TypeError, match=message):
        replace(selector, **fields)


def test_interface_type_selector_requires_the_procedure_name_token(source_token_for_syntax_records):
    from src.hir.guards import GuardArena
    from src.hir.source_model import SourceTypeSelectorSiteSyntax

    slices = (SourceTokenSlice(source_token_for_syntax_records, 0, 4),)
    name = SourceNameSyntax("name", slices)
    selector = SourceTypeSelectorSyntax(
        SourceTypeSelectorKind.TYPE_KIND, slices, name, name, GuardArena().true(),
    )
    assert SourceTypeSelectorSiteSyntax(name, selector).site_anchor is name
    with pytest.raises(TypeError, match="exact source name syntax"):
        SourceTypeSelectorSiteSyntax("name", selector)
    with pytest.raises(TypeError, match="typed selector syntax"):
        SourceTypeSelectorSiteSyntax(name, name)


def test_type_parameter_keeps_exact_keyword_marker_and_diagnostic_source():
    from src.hir.guards import GuardArena
    from src.hir.semantic_values import NodeID
    from src.hir.source_model import (
        NoSourceDiagnostic,
        SourceSyntaxDiagnostic,
        SourceTypeParameterKeywordSyntax,
        SourceTypeParameterMarkerSyntax,
        SourceTypeParameterSyntax,
    )

    file = build_source_event_file("character(len=*)\n", "/src/record.F90")
    tokens = {
        token.spelling: SourceTokenSlice(token, 0, len(token.spelling))
        for event in file.events if isinstance(event.payload, SourceTextEvent)
        for token in event.payload.tokens if token.spelling in {"len", "=", "*"}
    }
    name = SourceNameSyntax("len", (tokens["len"],))
    equals = tokens["="]
    star = tokens["*"]
    diagnostic = SourceSyntaxDiagnostic(star.token.origin, "asterisk is invalid here")
    marker = SourceTypeParameterMarkerSyntax(star, diagnostic)
    keyword = SourceTypeParameterKeywordSyntax(name, equals)
    node = NodeID(star.token.origin, ("type-parameter", 0))
    guard = GuardArena().true()
    parameter = SourceTypeParameterSyntax(node, keyword, marker, guard)
    assert parameter.keyword_clause.name.spelling == "len"
    assert parameter.value.diagnostic.origin == star.token.origin

    with pytest.raises(TypeError, match="keyword requires source name syntax"):
        replace(keyword, name="len")
    with pytest.raises(ValueError, match="requires its source equals token"):
        replace(keyword, equals=star)
    with pytest.raises(ValueError, match="retain an asterisk or colon token"):
        replace(marker, token=equals)
    with pytest.raises(ValueError, match="diagnostic must identify its source token"):
        replace(marker, diagnostic=NoSourceDiagnostic())
    with pytest.raises(ValueError, match="diagnostic must identify its source token"):
        replace(marker, diagnostic=replace(diagnostic, origin=equals.token.origin))
    with pytest.raises(TypeError, match="requires source-scoped identity and guard"):
        replace(parameter, node_id=("type-parameter", 0))
    with pytest.raises(TypeError, match="keyword clause must retain source syntax"):
        replace(parameter, keyword_clause="len")
    with pytest.raises(TypeError, match="value must retain its source syntax"):
        replace(parameter, value="*")
