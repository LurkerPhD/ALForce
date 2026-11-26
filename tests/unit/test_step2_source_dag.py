import gzip
import json
import sys
from pathlib import Path

import pytest

from src import pipeline
from src.hir.source_event_builder import source_token_dag_from_data
from src.pipeline_utils import PipelineError, read_json_gz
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

    assert output["checkpoints_saved"] is True
    record = output["files"][0]
    assert set(record) == {"id", "source_path", "flags", "format", "shard_path"}
    shard = read_json_gz(str(tmp_path), record["shard_path"])
    assert set(shard) == {"source_token_dag"}
    dag = source_token_dag_from_data(shard["source_token_dag"])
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


def test_continuous_pipeline_skips_heavy_checkpoints_and_rejects_unpersisted_resume(
        tmp_path, monkeypatch):
    source = _write_source(tmp_path)
    out = tmp_path / "out"
    _run_pipeline(monkeypatch, str(source), "--output-dir", str(out), "--force")

    work = out / ".f2c_work"
    assert list(out.glob("*.cpp"))
    assert json.loads((work / "preproc.json").read_text())["checkpoints_saved"] is False
    parse = json.loads((work / "parse.json").read_text())
    assert parse["checkpoints_saved"] is False
    assert not (work / "preproc_shards").exists()
    assert not (work / "parse_shards").exists()
    # The lightweight manifest still carries what scripts_v2 reads.
    assert parse["files"][0]["status"] == "ok"
    assert any(unit.get("__type__") == "Module" for unit in parse["files"][0]["units"])
    assert "source_program" not in parse["files"][0]

    with pytest.raises(PipelineError, match="--save-checkpoints"):
        _run_pipeline(monkeypatch, "--from-step", "transpile",
                      "--output-dir", str(out), "--force")


def test_save_checkpoints_writes_compressed_shards_and_supports_from_step_resume(
        tmp_path, monkeypatch):
    source = _write_source(tmp_path)
    out = tmp_path / "out"
    _run_pipeline(monkeypatch, str(source), "--output-dir", str(out), "--force",
                  "--save-checkpoints")

    work = out / ".f2c_work"
    pre_shards = sorted((work / "preproc_shards").glob("*.json.gz"))
    parse_shards = sorted((work / "parse_shards").glob("*.json.gz"))
    assert len(pre_shards) == 1 and len(parse_shards) == 1
    for shard in (*pre_shards, *parse_shards):
        assert shard.read_bytes()[:2] == b"\x1f\x8b"
        assert json.loads(gzip.decompress(shard.read_bytes()))
    assert json.loads((work / "parse.json").read_text())["checkpoints_saved"] is True

    cpp_before = {p.name: p.read_text() for p in out.glob("*.cpp")}
    for stale in out.glob("*.cpp"):
        stale.unlink()
    _run_pipeline(monkeypatch, "--from-step", "transpile",
                  "--output-dir", str(out), "--force")
    assert {p.name: p.read_text() for p in out.glob("*.cpp")} == cpp_before

    # Resuming from parse reads the persisted preproc shard and keeps it.
    _run_pipeline(monkeypatch, "--from-step", "parse",
                  "--output-dir", str(out), "--force")
    assert sorted((work / "preproc_shards").glob("*.json.gz")) == pre_shards
