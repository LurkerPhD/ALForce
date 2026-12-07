"""The structural survey records free- and fixed-form source relationships."""

import json
import runpy
import sys
from textwrap import dedent

import pytest

from alforce.pipeline_utils import PipelineError
from alforce.steps import step_survey


def test_survey_cli_records_modules_parameters_and_common_across_files(tmp_path, monkeypatch):
    module = tmp_path / "units.f90"
    module.write_text(dedent('''\
        module units
        contains
          subroutine update(a, n)
            character(8) :: message = 'a!b' ! ignore this comment
            common /State/ n
            call worker()
          end subroutine
          real function estimate(a)
          end function
          function untyped()
          end function
        end module
        '''))
    consumer = tmp_path / "main.f"
    consumer.write_text(
        "C comment in column one\n"
        "* another comment\n"
        "     \n"
        "123\n"
        "      PROGRAM DRIVER\n"
        "      USE UNITS\n"
        "      USE UNITS\n"
        "      COMMON /STATE/ I\n"
        "      COMMON // J\n"
        "      CALL UPDATE(I, J) ! note\n"
        "      CALL UPDATE(I, J)\n"
        "      END\n"
        "      BLOCK DATA INITIAL\n"
        "      COMMON /STATE/ I\n"
        "      END\n"
    )
    work = tmp_path / "work"
    work.mkdir()
    (work / "manifest.json").write_text(json.dumps({
        "files": [{"abs_path": str(path)} for path in (module, consumer)],
    }))
    monkeypatch.setattr(sys, "argv", ["step_survey.py", "--work-dir", str(work), "--force"])

    runpy.run_path(step_survey.__file__, run_name="__main__")

    survey = json.loads((work / "survey.json").read_text())
    free, fixed = survey["files"]
    assert free["format"] == "free" and fixed["format"] == "fixed"
    assert [(unit["type"], unit["name"]) for unit in fixed["program_units"]] == [
        ("program", "driver"), ("block_data", "initial"),
    ]
    cross = survey["cross_file"]
    assert cross["all_subroutines"] == ["update"]
    assert cross["all_functions"] == ["estimate", "untyped"]
    assert cross["all_modules"] == ["units"]
    assert cross["all_programs"] == ["driver"]
    assert cross["module_relations"] == {"units": {"definer": "units.f90", "users": ["main.f"]}}
    assert cross["common_topology"] == {
        "state": {"files": ["main.f", "units.f90"], "count": 2},
        "": {"files": ["main.f"], "count": 1},
    }
    assert cross["call_graph"] == [
        {"caller_file": "units.f90", "callee": "worker"},
        {"caller_file": "main.f", "callee": "update"},
    ]
    assert cross["function_signatures"] == {
        "update": [{"file": "units.f90", "params": ["a", "n"], "return_type": ""}],
        "estimate": [{"file": "units.f90", "params": ["a"], "return_type": "real"}],
        "untyped": [{"file": "units.f90", "params": [], "return_type": ""}],
    }


@pytest.mark.parametrize(("manifest", "message"), [
    ({}, "No manifest.json found"), ({"files": []}, "No files in manifest"),
])
def test_survey_rejects_empty_discovery_input(tmp_path, manifest, message):
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(PipelineError, match=message) as failure:
        step_survey.run_survey(str(tmp_path))
    assert failure.value.step == "survey"
    assert not (tmp_path / "survey.json").exists()


@pytest.mark.parametrize(("line", "free", "expected"), [
    (" print *, 'a!b' ! note\n", True, "print *, 'a!b'"),
    ("12345 print *, 'a!b' ! note\n", False, "print *, 'a!b'"),
    ("c this entire line is a fixed-form comment\n", False, ""),
    ("123\n", False, ""),
])
def test_line_cleanup_preserves_exclamation_marks_in_character_literals(line, free, expected):
    assert step_survey._clean_line(line, free) == expected


def test_parameter_scanner_splits_only_at_top_level_and_drops_default_values():
    text = "  alpha=0, array(size(2, 3)), , extent:[1, 2], flag:{a,b}, "
    assert step_survey._parse_params(text) == ["alpha", "array(size(2, 3))", "extent:[1, 2]", "flag:{a,b}"]


@pytest.mark.parametrize("unit_type", ["subroutine", "function", "program", "unknown"])
def test_header_extraction_leaves_unrecognized_headers_unnamed(unit_type):
    line = "implicit none"
    assert step_survey._extract_func_info(line, unit_type) == {
        "type": unit_type, "line": line, "params": [], "return_type": "",
    }


def test_survey_recovers_from_bare_end_in_outer_and_nested_units(tmp_path):
    source = tmp_path / "bare_end.f90"
    source.write_text(dedent('''\
        implicit none
        end
        module first
        contains
        end
        module second
        contains
          subroutine inner
          end
          subroutine next
          end subroutine
        end module
        program following
        end
        '''))

    assert [(unit["type"], unit["name"])
            for unit in step_survey.scan_file(str(source))["program_units"]] == [
        ("module", "first"), ("module", "second"), ("subroutine", "inner"),
        ("subroutine", "next"), ("program", "following"),
    ]


def test_survey_ignores_blank_records_from_the_line_preprocessor(tmp_path, monkeypatch):
    source = tmp_path / "input.f90"
    source.write_text("subroutine ready\nend\n")
    preprocess = step_survey._preprocess_lines

    def preprocess_with_blank_record(lines, is_free):
        return ["  ", *preprocess(lines, is_free)]

    monkeypatch.setattr(step_survey, "_preprocess_lines", preprocess_with_blank_record)
    (unit,) = step_survey.scan_file(str(source))["program_units"]
    assert unit["name"] == "ready"


def test_bare_end_in_a_contained_procedure_keeps_the_module_context():
    assert step_survey._scan_end_line("end", True, True, "subroutine") == (True, True)
