"""Fallback emits stubs only for failed translations and preserves their layout."""

import json
import runpy
import sys
from pathlib import Path

import pytest

from alforce.pipeline_utils import PipelineError
from alforce.steps import step_fallback


def test_fallback_cli_emits_nested_stubs_from_parse_and_survey(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    tree = tmp_path / "checkout"
    bad_source = tree / "numeric" / "kernels" / "failed-unit.f90"
    bad_source.parent.mkdir(parents=True)
    bad_source.write_text(
        "subroutine Update()\nsubroutine UPDATE()\n"
        "real recursive function Evaluate()\nreal recursive function EVALUATE()\n"
        "function Query()\nfunction QUERY()\nfunction update()\n"
    )
    good_source = tree / "checked.f90"
    (work / "parse.json").write_text(json.dumps({"files": [
        {"status": "ok", "source_path": str(good_source)},
        {"status": "error", "source_path": str(bad_source), "errors": ["injected parser failure"]},
    ]}))
    (work / "survey.json").write_text(json.dumps({"files": [
        {"filepath": str(good_source), "common_blocks": [{"block": "ignored"}]},
        {"filepath": str(bad_source), "common_blocks": [
            {"block": "state"}, {"block": "state"}, {"block": "DATA-bank"}, {},
        ]},
    ]}))
    out = tmp_path / "generated"
    monkeypatch.setattr(sys, "argv", [
        "step_fallback.py", "--work-dir", str(work), "--output-dir", str(out),
        "--tree-root", str(tree), "--force",
    ])

    runpy.run_path(step_fallback.__file__, run_name="__main__")

    base = out / "numeric" / "kernels" / "failed-unit"
    header, cpp = base.with_suffix(".h"), base.with_suffix(".cpp")
    assert set(out.rglob("*.cpp")) == {cpp}
    assert set(out.rglob("*.h")) == {header}
    assert json.loads((work / "fallback.json").read_text()) == {
        "step": "fallback", "total": 1, "files": [{
            "file": str(cpp), "header": str(header), "source_path": str(bad_source),
            "functions": ["update", "evaluate", "query"], "common_blocks": ["DATA-bank", "state"],
        }],
    }
    header_text, cpp_text = header.read_text(), cpp.read_text()
    assert "#ifndef F2C_FALLBACK_FAILED_UNIT_F90_H" in header_text
    assert header_text.count("extern char state_[];") == 1
    assert "extern char data_bank_[];" in header_text
    assert "ignored_" not in header_text
    assert '#include "numeric/kernels/failed-unit.h"' in cpp_text
    for symbol in ("update", "evaluate", "query"):
        assert header_text.count(f"void F2C_ABI_PROC({symbol})(void);") == 1
        assert cpp_text.count(f"void F2C_ABI_PROC({symbol})(void) {{}}") == 1


def test_fallback_can_write_an_empty_stub_when_the_source_is_unavailable(tmp_path):
    (tmp_path / "survey.json").write_text('{"files": []}')
    unavailable = tmp_path / "missing.f90"
    parsed = {"files": [{"status": "error", "source_path": str(unavailable)}]}
    out = tmp_path / "out"

    (record,) = step_fallback.run_fallback(str(tmp_path), str(out), parse_result=parsed)["files"]
    assert Path(record["header"]) == out / "missing.h"
    assert record["functions"] == record["common_blocks"] == []
    assert "F2C_ABI_PROC" not in (out / "missing.h").read_text()
    assert "F2C_ABI_PROC" not in (out / "missing.cpp").read_text()
    assert '#include "missing.h"' in (out / "missing.cpp").read_text()


def test_fallback_records_an_empty_result_for_successful_parses(tmp_path):
    (tmp_path / "survey.json").write_text('{"files": []}')
    out = tmp_path / "out"
    result = step_fallback.run_fallback(
        str(tmp_path), str(out), parse_result={"files": [{"status": "ok"}]},
    )
    assert result == {"step": "fallback", "files": []}
    assert json.loads((tmp_path / "fallback.json").read_text()) == result
    assert not out.exists()


@pytest.mark.parametrize(("survey", "parsed"), [({}, {"files": []}), ({"files": []}, {})])
def test_fallback_rejects_empty_inputs_without_writing_a_manifest(tmp_path, survey, parsed):
    (tmp_path / "survey.json").write_text(json.dumps(survey))
    with pytest.raises(PipelineError, match=r"survey\.json or parse\.json not found") as failure:
        step_fallback.run_fallback(str(tmp_path), parse_result=parsed)
    assert failure.value.step == "fallback"
    assert not (tmp_path / "fallback.json").exists()


def test_fallback_path_leaves_an_unknown_source_unnamed():
    assert step_fallback._rel_output_path(" ") == ""
