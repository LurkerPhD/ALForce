import json
import sys
from pathlib import Path

import pytest

from src import pipeline
from src.pipeline_utils import PipelineError, pop_live_preproc
from src.steps import step2_preproc


def test_default_step2_main_emits_only_raw_source_dag(monkeypatch, tmp_path):
    source_path = tmp_path / "source-only.F90"
    source_path.write_text(
        "program source_only\nend program source_only\n",
        encoding="utf-8",
    )
    output = {}
    manifest = {"files": [{
        "id": "f001",
        "path": str(source_path),
        "flags": {},
        "external_macro_candidate_sets": [],
    }]}

    monkeypatch.setattr(step2_preproc, "setup_logging", lambda *_args: None)
    monkeypatch.setattr(step2_preproc, "read_json", lambda *_args: manifest)
    monkeypatch.setattr(
        step2_preproc, "write_json",
        lambda _work_dir, _name, value: output.update(value))
    monkeypatch.setattr(
        step2_preproc, "preprocess_file",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("legacy selected-text preprocessor was called")))
    monkeypatch.setattr(
        step2_preproc.branch_scope, "compiled_lines",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("build-selected line analysis was called")))
    monkeypatch.setattr(
        step2_preproc, "_active_macros",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("active build macro selection was called")))
    monkeypatch.setattr(
        "sys.argv", ["step2_preproc", "--work-dir", str(tmp_path)])

    step2_preproc.main()

    record = output["files"][0]
    assert set(record) == {"id", "source_path", "flags", "format"}
    handoff = pop_live_preproc(str(tmp_path))
    assert handoff is not None
    _preproc_data, live_models = handoff
    _bundle, dag = live_models["f001"]
    assert dag.items
    assert dag.source_bundle is not None


_SMALL_SOURCE = (
    "module m_ckpt\n"
    "contains\n"
    "  subroutine twice(x)\n"
    "    integer, intent(inout) :: x\n"
    "    x = 2 * x\n"
    "  end subroutine twice\n"
    "end module m_ckpt\n"
)


def _run_pipeline(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["src.pipeline", "--fc", "gfortran", "--quiet", *argv])
    pipeline.main()


def _write_source(tmp_path: Path) -> Path:
    path = tmp_path / "m_ckpt.F90"
    path.write_text(_SMALL_SOURCE, encoding="utf-8")
    return path


def test_continuous_pipeline_emits_no_checkpoints_and_rejects_from_step_resume(
        tmp_path, monkeypatch):
    source = _write_source(tmp_path)
    out = tmp_path / "out"
    _run_pipeline(monkeypatch, str(source), "--output-dir", str(out), "--force")

    work = out / ".f2c_work"
    assert list(out.glob("*.cpp"))
    preproc = json.loads((work / "preproc.json").read_text())
    parse = json.loads((work / "parse.json").read_text())
    assert "source_token_dag" not in preproc["files"][0]
    assert not (work / "preproc_shards").exists()
    assert not (work / "parse_shards").exists()
    assert not list(work.rglob("*.gz"))
    # The lightweight manifest still carries what scripts_v2 reads.
    assert parse["files"][0]["status"] == "ok"
    assert any(unit.get("__type__") == "Module" for unit in parse["files"][0]["units"])
    assert "source_program" not in parse["files"][0]

    with pytest.raises(PipelineError, match="disabled"):
        _run_pipeline(monkeypatch, "--from-step", "transpile",
                      "--output-dir", str(out), "--force")
    with pytest.raises(PipelineError, match="disabled"):
        _run_pipeline(monkeypatch, "--from-step", "parse",
                      "--output-dir", str(out), "--force")


def test_multifile_continuous_pipeline_streams_in_memory_without_shards(
        tmp_path, monkeypatch):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    for i in range(10):
        (src_dir / f"m{i}.F90").write_text(
            f"module m_batch_{i}\ncontains\n  integer function f{i}(x)\n"
            f"    integer, intent(in) :: x\n    f{i} = x + {i}\n"
            f"  end function f{i}\nend module m_batch_{i}\n",
            encoding="utf-8",
        )
    out = tmp_path / "out"
    _run_pipeline(monkeypatch, str(src_dir), "--output-dir", str(out), "--force")

    work = out / ".f2c_work"
    assert len(list(out.glob("*.cpp"))) == 10
    assert not (work / "preproc_shards").exists()
    assert not (work / "parse_shards").exists()
    assert not list(work.rglob("*.gz"))
    parse = json.loads((work / "parse.json").read_text())
    assert len(parse["files"]) == 10
    assert all("source_program" not in entry for entry in parse["files"])
