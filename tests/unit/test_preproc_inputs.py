"""Step 2 handling of include candidates, macro provenance and manifest inputs."""

import builtins
from hashlib import sha256
from pathlib import Path
import runpy
import sys

import pytest

from alforce.hir.source_event_builder import source_token_dag_from_data
from alforce.hir.source_model import MacroCandidateSourceKind, SourceForm
from alforce.pipeline_utils import pop_live_preproc, read_json, write_json
from alforce.steps import step2_preproc


@pytest.mark.parametrize(
    "line,expected",
    [
        ("", None),
        ("x = 4", None),
        ("#define FEATURE 1", None),
        ("#include", None),
        ("#include <", None),
        ("#include < >", None),
        ("#include 'unfinished", None),
        ("include unquoted.inc", None),
        (" INCLUDE 'header.inc' ! comment", ("header.inc", True)),
        ('# include "header.inc"', ("header.inc", True)),
        ("#include < header.inc >", ("header.inc", False)),
    ],
)
def test_include_parser_classifies_directives(line, expected):
    from alforce.parser import source_parse

    assert source_parse._parse_include_line(line) == expected


def test_include_resolution_honors_form_and_directory_order(tmp_path):
    local = tmp_path / "local"
    search = tmp_path / "search"
    local.mkdir()
    search.mkdir()
    for directory in (local, search):
        (directory / "header.inc").write_text("integer :: n\n", encoding="utf-8")
    include_dirs = [str(search)]

    from alforce.parser.source_parse import resolve_include_line

    assert resolve_include_line("include 'header.inc'", str(local), include_dirs) == str(
        local / "header.inc"
    )
    assert resolve_include_line("#include <header.inc>", str(local), include_dirs) == str(
        search / "header.inc"
    )
    assert resolve_include_line("call p()", str(local), include_dirs) is None


@pytest.mark.parametrize(
    "records,message",
    [
        ([None], "malformed external macro candidate record"),
        ([{"operations": "-DWIDTH=8"}], "malformed external macro operation set"),
        ([{"operations": ["-DWIDTH=8", 1]}], "malformed external macro operation set"),
    ],
)
def test_preprocessor_rejects_malformed_macro_manifest(tmp_path, records, message):
    source = tmp_path / "worker.f90"
    source.write_text("program p\nend program p\n", encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        step2_preproc._build_source_models(
            str(source), [], fc="gfortran", fixed_format=None, candidate_records=records,
        )


@pytest.mark.parametrize(
    "candidate_kind",
    [MacroCandidateSourceKind.EXPLICIT_INPUT, MacroCandidateSourceKind.UNKNOWN],
)
def test_preprocess_token_checkpoint_keeps_macro_candidate_provenance(tmp_path, candidate_kind):
    source = tmp_path / "worker.f90"
    source.write_text("program p\nprint *, WIDTH\nend program p\n", encoding="utf-8")
    digest = sha256(b"-DWIDTH=8").hexdigest()
    path = str(tmp_path / "compiler-flags.txt")
    records = [{
        "operations": ["-DWIDTH=8"],
        "candidate_source_kind": candidate_kind.value,
        "candidate_source_path": path,
        "candidate_source_digest": digest,
        "candidate_universe_complete": True,
    }]

    data = step2_preproc._build_source_token_dag_data(
        str(source), [], fc="gfortran", fixed_format=False, candidate_records=records,
    )
    dag = source_token_dag_from_data(data)

    candidate, = dag.source_bundle.files[0].events[0].payload.candidates
    assert candidate.name == "WIDTH"
    assert candidate.replacement_tokens == ("8",)
    assert candidate.source_kind is candidate_kind
    assert candidate.source_path == path and candidate.source_digest == digest
    assert candidate.candidate_universe_complete
    assert dag.normalization.form is SourceForm.FREE


def test_preprocessor_reports_unreadable_include_after_resolving_its_path(tmp_path, monkeypatch):
    source = tmp_path / "worker.F90"
    source.write_text('program p\n#include "private.inc"\nend program p\n', encoding="utf-8")
    include = tmp_path / "private.inc"
    include.write_text("integer :: unreadable\n", encoding="utf-8")
    open_file = builtins.open

    def open_if_allowed(path, *args, **kwargs):
        if Path(path) == include:
            raise PermissionError("fixture denied include read")
        return open_file(path, *args, **kwargs)

    with monkeypatch.context() as context:
        context.setattr(step2_preproc, "open", open_if_allowed, raising=False)
        bundle, _, _ = step2_preproc._build_source_models(
            str(source), [], fc="gfortran", fixed_format=None, candidate_records=[],
        )

    diagnostic, = bundle.diagnostics
    assert diagnostic.code == "SOURCE_INCLUDE_UNREADABLE"
    assert diagnostic.message.endswith(str(include))
    assert diagnostic.origin.source_span.start_line == 2


def test_preprocess_cli_warns_for_missing_source_and_preserves_live_dag(tmp_path, monkeypatch, capsys):
    source = tmp_path / "keep.f"
    source.write_text(
        "C NEEDS_NO_PREPROCESS\n      INCLUDE 'item.inc'\n      END\n", encoding="utf-8",
    )
    missing = tmp_path / "vanished.f"
    shared = tmp_path / "include"
    shared.mkdir()
    per_file = tmp_path / "file_include"
    per_file.mkdir()
    include = per_file / "item.inc"
    include.write_text("      INTEGER ITEM\n", encoding="utf-8")
    work_dir = str(tmp_path / "work")
    manifest = {
        "files": [
            {"id": "missing", "path": str(missing)},
            {"id": "keep", "path": str(source), "flags": {"include_dirs": [str(shared), str(per_file)]}},
        ],
    }
    write_json(work_dir, "manifest.json", manifest)
    monkeypatch.setattr(sys, "argv", [
        "step2_preproc", "--work-dir", work_dir, "--include-dir", str(shared),
    ])

    runpy.run_path(step2_preproc.__file__, run_name="__main__")

    checkpoint, live_models = pop_live_preproc(work_dir)
    assert checkpoint == read_json(work_dir, "preproc.json")
    kept, = checkpoint["files"]
    assert kept["id"] == "keep" and kept["format"] == "fixed"
    assert "source_token_dag" not in kept
    assert set(live_models) == {"keep"}
    bundle, dag = live_models["keep"]
    assert include in {Path(file.file_id.key[0]) for file in bundle.files}
    assert bundle.diagnostics == ()
    assert dag.normalization.form is SourceForm.FIXED
    assert dag.normalization.fpp is False
    captured = capsys.readouterr()
    assert f"WARNING: File not found: {missing}" in captured.err
    assert "Preprocessed 1 file(s)" in captured.out
