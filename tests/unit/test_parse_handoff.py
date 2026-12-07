"""Step 3 preserves parse diagnostics and canonical source references."""

from copy import deepcopy
import runpy
import sys

import pytest

from alforce.ast_nodes import ast_node_to_dict
from alforce.hir.source_event_builder import source_token_dag_from_data
from alforce.parser.guarded import parse_token_dag
from alforce.pipeline_utils import PipelineError, pop_live_parse, read_json, write_json
from alforce.steps import step2_preproc, step3_parse


def test_parse_worker_requires_the_preprocessor_source_model():
    entry = {"id": "unit", "source_path": "unit.f90"}

    with pytest.raises(PipelineError, match="In-memory preproc models are not available"):
        step3_parse._parse_file_worker_live(entry, include_checkpoint=False)

    assert step3_parse._parse_file_worker(entry) == {
        **entry,
        "status": "error",
        "errors": ["preprocess result is missing the authoritative SourceTokenDAG"],
    }


def test_parse_worker_keeps_macro_diagnostics_and_checkpoint(tmp_path):
    source = tmp_path / "undeclared_macro.F90"
    source.write_text("program p\nDECL :: value\nend program p\n", encoding="utf-8")
    entry = step2_preproc._build_preproc_file_record(
        {"id": "unit", "path": str(source)}, [], "gfortran",
    )

    result = step3_parse._parse_file_worker(entry)

    assert result["status"] == "error"
    assert result["id"] == "unit"
    error, = result["errors"]
    assert error.startswith("SOURCE_MACRO_CANDIDATE_INPUT_MISSING:")
    assert "external macro candidate universe is absent or incomplete" in error
    assert result["source_token_dag"] is entry["source_token_dag"]
    assert "units" not in result


def test_parse_pool_worker_rebuilds_the_source_model_when_given_only_file_metadata(tmp_path):
    source = tmp_path / "unit.f90"
    source.write_text("module m\nuse iso_c_binding, only: c_int\nend module m\n", encoding="utf-8")
    entry = {"id": "unit", "source_path": str(source), "format": "free"}

    result, program = step3_parse._parse_file_pool_worker(entry)

    assert result["status"] == "ok"
    assert result["units"] == [{
        "__type__": "Module", "name": "m",
        "body": [{"__type__": "UseStmt", "module_name": "ISO_C_BINDING"}],
    }]
    assert "source_program" not in result
    assert len(program.files) == 1
    assert program.files[0].file_id.key == (str(source),)


def test_parse_cli_consumes_the_preproc_handoff_and_publishes_source_program(tmp_path, monkeypatch):
    source = tmp_path / "unit.f90"
    source.write_text("program p\nimplicit none\nend program p\n", encoding="utf-8")
    work_dir = str(tmp_path / "work")
    write_json(work_dir, "manifest.json", {"files": [{"id": "unit", "path": str(source)}]})
    step2_preproc.run_preproc(work_dir)
    monkeypatch.setattr(sys, "argv", ["step3_parse", "--work-dir", work_dir])

    runpy.run_path(step3_parse.__file__, run_name="__main__")

    result, programs = pop_live_parse(work_dir)
    assert result == read_json(work_dir, "parse.json")
    assert set(programs) == {"unit"}
    assert result["files"][0]["status"] == "ok"
    assert result["files"][0]["units"] == [{"__type__": "Program", "name": "p", "body": []}]
    assert "source_program" not in result["files"][0]


def test_manifest_dependencies_preserve_nested_uses_and_visit_shared_objects_once():
    shared = {"__type__": "UseStmt", "module_name": "kinds"}
    item = {"body": [
        {"__type__": "UseStmt", "module_name": ""},
        {"__type__": "InterfaceBlock", "uses": ["types", "", "constants"], "body": (shared,)},
        {"__type__": "InterfaceBlock", "uses": []},
        shared,
        None,
    ]}
    dependencies = []

    step3_parse._collect_unit_manifest_deps(item, dependencies, set())

    assert dependencies == [
        {"__type__": "InterfaceBlock", "uses": ["constants", "types"]},
        {"__type__": "UseStmt", "module_name": "kinds"},
    ]


@pytest.fixture
def checkpoint_with_slots(tmp_path):
    include = tmp_path / "update.inc"
    include.write_text("x = 1 + 2\n", encoding="utf-8")
    source = tmp_path / "unit.f90"
    source.write_text("program p\ninteger :: x\ninclude 'update.inc'\nprint *, x\nend program p\n", encoding="utf-8")
    entry = step2_preproc._build_preproc_file_record(
        {"id": "unit", "path": str(source)}, [], "gfortran",
    )
    dag = source_token_dag_from_data(entry["source_token_dag"])
    syntax = parse_token_dag(dag, source_path=str(source), free_format=True)
    slots = []
    selectors = []
    lists = []
    program = step3_parse.build_source_program(
        syntax, dag.source_bundle, dag, native_slot_sources=slots,
        native_type_selector_sources=selectors, native_expression_list_sources=lists,
    )
    data = step3_parse.source_program_to_data(program)
    return syntax, program, data, slots, selectors, lists


def test_serialized_source_nodes_preserve_exact_compatibility_slots(checkpoint_with_slots):
    syntax, program, data, slots, selectors, lists = checkpoint_with_slots

    from_live = step3_parse._source_syntax_references(
        data, slots, syntax.items, selectors, lists, program.guard_domain, source_program=program,
    )
    from_checkpoint = step3_parse._source_syntax_references(
        data, slots, syntax.items, selectors, lists, program.guard_domain,
    )
    live_units = [ast_node_to_dict(item, from_live) for item in syntax.items]
    checkpoint_units = [ast_node_to_dict(item, from_checkpoint) for item in syntax.items]

    assert from_live.native_node_refs
    assert from_checkpoint.native_node_refs == from_live.native_node_refs
    assert checkpoint_units == live_units
    step3_parse.validate_source_syntax_references(
        checkpoint_units, data, from_checkpoint.native_node_refs,
        from_checkpoint.native_field_refs, from_checkpoint.native_interface_ref_paths,
    )


def test_serialized_source_nodes_reject_out_of_range_origin(checkpoint_with_slots):
    syntax, program, data, slots, selectors, lists = checkpoint_with_slots
    bad_data = deepcopy(data)
    bad_data["nodes"][0]["node_id"]["origin"]["index"] = len(data["checkpoint"]["records"])

    with pytest.raises(ValueError, match="invalid OriginID reference"):
        step3_parse._source_syntax_references(
            bad_data, slots, syntax.items, selectors, lists, program.guard_domain,
        )


@pytest.mark.parametrize(
    "record,fields,message",
    [
        ("SourceProgramNodeRef", {"extra": 1}, "unknown fields"),
        ("SourceProgramNodeRef", {}, "node reference has an invalid schema"),
        ("SourceProgramFieldRef", {"field_key": ["value"]}, "field reference has an invalid schema"),
        ("SourceProgramChoiceRef", {}, "choice reference has an invalid schema"),
        ("SourceProgramBogusRef", {}, "unknown source syntax reference record"),
    ],
)
def test_parse_rejects_malformed_compatibility_shell_records(checkpoint_with_slots, record, fields, message):
    _syntax, _program, data, _slots, _selectors, _lists = checkpoint_with_slots
    reference = {
        "record": record, "source_program": "source_program",
        "source": data["source_id"]["key"], **fields,
    }
    units = [{"body": [{"value": reference}]}]

    with pytest.raises(ValueError, match=message):
        step3_parse.validate_source_syntax_references(units, data, {})


def test_parse_rejects_native_choice_copied_into_compatibility_shell(checkpoint_with_slots):
    _syntax, _program, data, _slots, _selectors, _lists = checkpoint_with_slots
    units = [{"body": [{"value": {"__type__": "SyntaxChoice", "alternatives": []}}]}]

    with pytest.raises(ValueError, match="native SyntaxChoice leaked into the compatibility shell"):
        step3_parse.validate_source_syntax_references(units, data, {})


def test_parallel_dispatch_consumes_each_live_model_once_even_if_source_disappears(tmp_path, monkeypatch):
    from contextlib import nullcontext
    import multiprocessing
    from types import SimpleNamespace

    sources = [tmp_path / f"{name}.f90" for name in ("first", "second")]
    for source in sources:
        source.write_text(f"program {source.stem}\nend program {source.stem}\n", encoding="utf-8")
    work_dir = str(tmp_path / "work")
    write_json(work_dir, "manifest.json", {"files": [
        {"id": source.stem, "path": str(source)} for source in sources
    ]})
    pending = {}
    preproc = step2_preproc.run_preproc(work_dir, live_models_out=pending)
    sources[1].unlink()
    actual_getsize = step3_parse.os.path.getsize
    observed = []

    def getsize(path):
        if path == str(sources[0]):
            return 400_000
        return actual_getsize(path)

    def run_tasks(worker, tasks, *, chunksize):
        assert chunksize == 1
        for task in tasks:
            entry, models, includes, compiler = task
            observed.append((entry["id"], tuple(pending)))
            assert models is not None
            assert includes == [] and compiler == "gfortran"
            yield worker(task)

    def pool_context(kind):
        assert kind == "forkserver"

        def pool(*, processes, maxtasksperchild):
            assert processes == 2
            assert maxtasksperchild > 0
            return nullcontext(SimpleNamespace(imap=run_tasks))

        return SimpleNamespace(Pool=pool)

    with monkeypatch.context() as context:
        context.setattr(step3_parse.os.path, "getsize", getsize)
        context.setattr(multiprocessing, "get_context", pool_context)
        result = step3_parse.run_parse(
            work_dir, jobs=2, preproc_result=preproc, live_preproc_models=pending,
        )

    handoff, programs = pop_live_parse(work_dir)
    assert handoff is result
    assert [file["status"] for file in result["files"]] == ["ok", "ok"]
    assert observed == [("first", ("second",)), ("second", ())]
    assert list(programs) == ["first", "second"]
    assert pending == {}
