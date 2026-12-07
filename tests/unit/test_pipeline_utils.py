"""Contracts for the pipeline's configuration, discovery, and step state."""

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from alforce import pipeline_utils as utils


def test_json_checkpoint_round_trips_surrogateescaped_source(tmp_path):
    data = {"source": b"text \xfe".decode("utf-8", errors="surrogateescape")}
    work_dir = str(tmp_path / "work")
    utils.write_json(work_dir, "checkpoint.json", data)

    assert (Path(work_dir) / "checkpoint.json").read_bytes().isascii()
    assert utils.read_json(work_dir, "checkpoint.json") == data


def test_reading_a_missing_checkpoint_identifies_the_step_and_path(tmp_path):
    with pytest.raises(utils.PipelineError, match="Missing intermediate file") as error:
        utils.read_json(str(tmp_path), "parse.json")

    assert error.value.step == "read_json"
    assert str(tmp_path / "parse.json") in str(error.value)


def test_live_handoffs_preserve_identity_and_are_consumed_once(tmp_path):
    work = tmp_path / "active"
    alias = tmp_path / "intermediate" / ".." / "active"
    preprocessed, sources = {"files": []}, {"unit": (object(), object())}
    parsed, programs = {"files": []}, {"unit": object()}

    utils.stash_live_preproc(str(alias), preprocessed, sources)
    utils.stash_live_parse(str(work), parsed, programs)
    preproc_handoff = utils.pop_live_preproc(str(work))
    parse_handoff = utils.pop_live_parse(str(alias))
    assert preproc_handoff[0] is preprocessed and preproc_handoff[1] is sources
    assert parse_handoff[0] is parsed and parse_handoff[1] is programs
    assert utils.pop_live_preproc(str(work)) is None
    assert utils.pop_live_parse(str(work)) is None

    utils.stash_live_preproc(str(work), preprocessed, sources)
    utils.stash_live_parse(str(work), parsed, programs)
    utils.clear_live_handoffs(str(alias))
    assert utils.pop_live_preproc(str(work)) is None
    assert utils.pop_live_parse(str(work)) is None


def test_sha256_includes_all_chunks(tmp_path):
    data = bytes(range(256)) * 100 + b"final partial block"
    path = tmp_path / "input"
    path.write_bytes(data)

    assert utils.file_sha256(str(path)) == hashlib.sha256(data).hexdigest()


def test_resume_selects_the_first_missing_step(tmp_path):
    work_dir = str(tmp_path)
    assert utils.get_next_step(work_dir) == "discover"
    assert not utils.check_step_done("unknown-step", work_dir)

    for step in ("discover", "survey", "preproc", "parse", "fallback", "transpile", "package"):
        assert utils.get_next_step(work_dir) == step
        (tmp_path / utils.STEP_OUTPUT_FILES[step]).touch()

    assert utils.get_completed_steps(work_dir) == utils.STEP_ORDER
    assert utils.get_next_step(work_dir) is None


@pytest.mark.parametrize(("data", "expected"), [
    ({"f": []}, True), ({"f90": []}, True), ({"f": [], "f90": []}, True),
    ({}, False), ({"f": [], "compiler": "gfortran"}, False),
])
def test_manifest_detection_checks_presence_and_rejects_config_keys(data, expected):
    assert utils.is_manifest(data) is expected


def test_load_config_distinguishes_default_missing_and_json(tmp_path, capsys):
    path = tmp_path / "config.json"
    assert utils.load_config() == {}
    assert capsys.readouterr().err == ""

    assert utils.load_config(str(path)) == {}
    assert f"Config file not found: {path}" in capsys.readouterr().err

    path.write_text('{"int_width": 8}')
    assert utils.load_config(str(path)) == {"int_width": 8}


def test_load_yaml_routes_to_the_optional_yaml_loader(tmp_path, monkeypatch):
    path = tmp_path / "config.yml"
    path.write_text("int_width: 8\n")

    def safe_load(stream):
        assert stream.read() == "int_width: 8\n"
        return {"int_width": 8}

    monkeypatch.setitem(sys.modules, "yaml", SimpleNamespace(safe_load=safe_load))
    assert utils.load_config(str(path)) == {"int_width": 8}


def test_load_yaml_can_read_json_when_pyyaml_is_missing(tmp_path, monkeypatch, capsys):
    path = tmp_path / "config.yaml"
    path.write_text('{"int_width": 4}')
    monkeypatch.setitem(sys.modules, "yaml", None)

    assert utils.load_config(str(path)) == {"int_width": 4}
    assert "PyYAML not installed, treating as JSON" in capsys.readouterr().err


def test_project_scan_separates_fixed_and_free_form_files(tmp_path):
    nested = tmp_path / "src"
    nested.mkdir()
    for name in ("legacy.F", "modern.F90", "old.for", "notes.txt"):
        (nested / name).touch()

    assert utils.scan_project(str(tmp_path)) == {
        "f": ["src/legacy.F", "src/old.for"], "f90": ["src/modern.F90"],
    }
    assert utils.is_free_format(str(nested / "modern.F90"))
    assert not utils.is_free_format(str(nested / "legacy.F"))
    assert not utils.is_free_format(str(nested / "notes.txt"))
    with pytest.raises(utils.ConfigError, match="Project root not found"):
        utils.scan_project(str(tmp_path / "absent"))


def test_load_manifest_resolves_sources_and_warns_about_missing_files(tmp_path, capsys):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"f": ["fixed.f"], "f90": ["free.f90", "absent.f90"]}))
    (tmp_path / "fixed.f").touch()
    assert utils.load_manifest(str(manifest)) == [str(tmp_path / "fixed.f")]

    separate_root = tmp_path / "sources"
    separate_root.mkdir()
    (separate_root / "fixed.f").touch()
    (separate_root / "free.f90").touch()
    assert utils.load_manifest(str(manifest), str(separate_root)) == [
        str(separate_root / "fixed.f"), str(separate_root / "free.f90"),
    ]
    assert f"file not found: {separate_root / 'absent.f90'}" in capsys.readouterr().err


def test_source_discovery_filters_and_deduplicates_files_dirs_and_globs(tmp_path):
    folder = tmp_path / "sources"
    folder.mkdir()
    fixed = folder / "fixed.f"
    free = folder / "free.F90"
    notes = folder / "notes.txt"
    for path in (fixed, free, notes):
        path.touch()
    (folder / "unused.f90").mkdir()

    assert utils.collect_fortran_files([
        str(folder), str(free), str(notes), str(folder / "*"),
        str(folder / "zip-*.f"), str(folder / "missing.f"),
    ]) == sorted([str(fixed), str(free)])


def test_source_discovery_accepts_a_file_that_appears_between_stat_calls(tmp_path, monkeypatch):
    source = tmp_path / "generated.f90"
    original_is_file = Path.is_file

    def is_file_before_generation(path):
        existed = original_is_file(path)
        if path == source and not existed:
            source.touch()
        return existed

    monkeypatch.setattr(Path, "is_file", is_file_before_generation)
    assert utils.collect_fortran_files([str(source)]) == [str(source)]


@pytest.mark.parametrize(("value", "expected"), [
    (True, None), (False, None), (-8, -8), (" +42 ", 42), ("-7", -7),
    ("1_8", None), ("extent", None), (4.0, None), (None, None),
])
def test_try_int_accepts_only_plain_integer_literals(value, expected):
    assert utils.try_int(value) == expected
