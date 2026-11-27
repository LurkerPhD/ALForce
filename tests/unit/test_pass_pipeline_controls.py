"""
Tests for pass-level pipeline execution controls (audit B1/C2):
``stop_after``, ``pass_filter``, ``bisect_limit``, and per-pass debug dumps.
"""

import json
import pathlib

from src.passes.infrastructure import (
    Pass, PassContext, PassPipeline, PassResult,
)


def _make_pass(name: str) -> Pass:
    class _P(Pass):
        def run(self, ctx, input_data):
            return PassResult.success(input_data)

    _P.name = name
    _P.requires = {"parse_result"}
    _P.produces = set()
    return _P()


def _run(pipeline, fail_fast=True):
    return pipeline.run(PassContext(), {"parse_result": {}}, fail_fast=fail_fast)


class TestStopAfter:
    def test_stops_after_named_pass(self):
        a, b, c = _make_pass("alpha"), _make_pass("beta"), _make_pass("gamma")
        pipeline = PassPipeline([a, b, c])
        pipeline.stop_after = "beta"
        _run(pipeline)
        assert "alpha" in pipeline._completed
        assert "beta" in pipeline._completed
        assert "gamma" not in pipeline._completed

    def test_unknown_stop_after_runs_all(self):
        a, b = _make_pass("alpha"), _make_pass("beta")
        pipeline = PassPipeline([a, b])
        pipeline.stop_after = "nope"
        _run(pipeline)
        assert "alpha" in pipeline._completed
        assert "beta" in pipeline._completed


class TestPassFilter:
    def test_runs_only_matching(self):
        a, b, c = _make_pass("alpha"), _make_pass("beta"), _make_pass("gamma")
        pipeline = PassPipeline([a, b, c])
        pipeline.pass_filter = "eta"  # matches "beta" only
        _run(pipeline)
        assert "beta" in pipeline._completed
        assert "alpha" not in pipeline._completed
        assert "gamma" not in pipeline._completed


class TestBisectLimit:
    def test_stops_after_n_executed(self):
        a, b, c = _make_pass("alpha"), _make_pass("beta"), _make_pass("gamma")
        pipeline = PassPipeline([a, b, c])
        pipeline.bisect_limit = 2
        _run(pipeline)
        assert "alpha" in pipeline._completed
        assert "beta" in pipeline._completed
        assert "gamma" not in pipeline._completed


class TestDebugDump:
    def test_writes_per_pass_json_with_ir_keys(self, tmp_path):
        a, b = _make_pass("alpha"), _make_pass("beta")
        pipeline = PassPipeline([a, b])
        pipeline.debug = True
        pipeline.debug_dir = str(tmp_path)
        _run(pipeline)
        snapshots = sorted(pathlib.Path(tmp_path).glob("pass_*.json"))
        assert len(snapshots) == 2
        data = json.loads(snapshots[0].read_text())
        assert data["pass"] == "alpha"
        assert "ctx" in data
        assert "bound_program" in data
        assert "cpp_ir" in data

    def test_dump_ir_writes_bound_program_summary_and_full_cppir_json(self, tmp_path):
        from src.passes.pipeline_def import create_full_pipeline
        from src.steps.step2_preproc import _build_preproc_file_record
        from src.steps.step3_parse import _parse_file_worker

        src = tmp_path / "p.f90"
        src.write_text("program p\n  integer :: x\n  x = 1\nend program p\n", encoding="utf-8")
        preproc = _build_preproc_file_record(
            {"id": "p", "path": str(src), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(preproc)
        assert parsed["status"] == "ok", parsed.get("errors")

        dump_dir = tmp_path / "dumps"
        pipeline = create_full_pipeline()
        pipeline.debug = True
        pipeline.debug_dir = str(dump_dir)
        pipeline.dump_ir = True
        ctx = PassContext.from_config({
            "int_width": 4, "real_width": 4, "name_suffix": "_",
            "fortran_compiler": "gfortran", "saveall": False,
        })
        res = pipeline.run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
        assert res.ok, [d.message for d in res.diagnostics.errors()]

        snapshots = sorted(dump_dir.glob("pass_*.json"))
        assert len(snapshots) == len(pipeline.passes)
        last_data = json.loads(snapshots[-1].read_text())
        assert last_data["bound_program"]["entities"] >= 1
        assert last_data["bound_program"]["nodes"] >= 1
        assert last_data["cpp_ir"][0]["__type__"] == "CppTranslationUnit"
