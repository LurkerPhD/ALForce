"""Contracts for reading compile databases and private replay protocols."""

import hashlib
import json

import pytest

from alforce.compile_commands import (
    FileCompileFlags, compile_command_map, compile_command_maps, parse_compile_commands,
)


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "compile_commands.json"

    def write(data):
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    return write


@pytest.mark.parametrize(("data", "error"), [
    ({"compile_commands": "not an array"}, "no 'compile_commands' array"),
    (42, "got int"),
])
def test_reader_rejects_invalid_top_level_database(database, data, error):
    with pytest.raises(ValueError, match=error):
        parse_compile_commands(database(data))


@pytest.mark.parametrize(("anchor", "root_argument"), [
    ("${TREE}", "tree_root"), ("${CORPUS}", "corpus_root"),
])
def test_reader_demands_a_root_for_each_replay_anchor(database, anchor, root_argument):
    path = database([{"file": f"{anchor}/source.f90", "arguments": ["gfortran"]}])
    with pytest.raises(ValueError, match=rf"compile_commands\.json.*{root_argument}="):
        parse_compile_commands(path)


def test_replay_protocol_prefers_current_entries_and_expands_both_roots(database, tmp_path):
    build = tmp_path / "capture"
    corpus = tmp_path / "source"
    path = database({
        "compile_commands": [{
            "directory": "${TREE}/build", "file": "${CORPUS}/library/code.f90",
            "arguments": ["/opt/intel/bin/ifx", "-r8", "-ffixed-form", "-DCOMPILE_ONLY",
                          "-I${CORPUS}/headers", "-I", "generated"],
            "preprocess": "ifx -D MODE=4 -UMODE -D RESULT=7",
        }],
        "compilation": [{"file": "obsolete.f90", "arguments": ["gfortran"]}],
    })

    source = str(corpus / "library/code.f90")
    flags = compile_command_map(path, tree_root=build, corpus_root=corpus)
    assert flags == {source: FileCompileFlags(
        compiler="ifort", real_width=8, fixed_format=True,
        include_dirs=[str(corpus / "headers"), str(build / "build/generated")],
        defines=["-DMODE=4", "-UMODE", "-DRESULT=7"],
    )}


def test_reader_resolves_relative_paths_applies_last_flags_and_skips_incomplete_entries(
    database, tmp_path,
):
    path = database({"compilation": [
        {"directory": "obj"},
        {"file": "skip.cpp", "arguments": ["g++"]},
        {"file": "missing-command.f90"},
        {"directory": "obj", "file": "default.f90", "arguments": []},
        {"directory": "obj", "file": "flags.F90", "arguments": [
            "custom-fortran-driver", "-i8", "-i4", "-r8", "-r4", "-fixed", "-free",
            "-save", "-fautomatic", "-finit-local-zero", "-DFLAG", "-I",
            str(tmp_path / "absolute-inc"), "-Irelative-inc", "-D",
        ]},
    ]})

    assert compile_command_map(path) == {
        str(tmp_path / "obj/default.f90"): FileCompileFlags(),
        str(tmp_path / "obj/flags.F90"): FileCompileFlags(
            fixed_format=False, fno_automatic=False, finit_local_zero=True,
            include_dirs=[str(tmp_path / "absolute-inc"), str(tmp_path / "obj/relative-inc")],
            defines=["-DFLAG"],
        ),
    }


def test_malformed_preprocess_edge_does_not_discard_other_compile_flags(database):
    path = database([{
        "file": "source.f90", "command": "gfortran -fdefault-real-8 -I",
        "preprocess": "gfortran -D 'unterminated",
    }])
    (command,) = parse_compile_commands(path)
    assert command.flags.real_width == 8
    assert command.flags.defines == []
    assert command.flags.include_dirs == []


def test_macro_candidates_keep_distinct_operation_sequences_for_the_same_source(database):
    first = {"file": "source.f90", "arguments": ["gfortran", "-DDEBUG", "-UDEBUG"]}
    second = {"file": "source.f90", "arguments": ["gfortran", "-UDEBUG", "-DDEBUG"]}
    path = database([first, first, second])
    source = str(path.parent / "source.f90")

    flags, candidates = compile_command_maps(path)
    assert flags[source].defines == ["-UDEBUG", "-DDEBUG"]
    assert set(candidates) == {source}
    records = candidates[source]
    assert {record["operations"] for record in records} == {
        ("-DDEBUG", "-UDEBUG"), ("-UDEBUG", "-DDEBUG"),
    }
    assert len({record["candidate_set_id"] for record in records}) == len(records) == 2
    for record in records:
        assert record["compiler"] == "gfortran"
        assert record["candidate_source_path"] == str(path)
        assert record["candidate_source_digest"] == hashlib.sha256(path.read_bytes()).hexdigest()


def test_compile_flags_round_trip_explicit_false_and_an_unset_flag():
    flags = FileCompileFlags(fno_automatic=False, fixed_format=True, defines=["-DMODE=4"])
    restored = FileCompileFlags.from_dict(flags.as_dict())
    assert restored == flags
    assert restored.finit_local_zero is None
    assert FileCompileFlags.from_dict({"compiler": "ifort"}) == FileCompileFlags(compiler="ifort")
