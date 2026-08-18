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
        assert "hir" in data
        assert "cpp_ir" in data

    def test_dump_ir_writes_full_hir_json(self, tmp_path):
        # --dump-ir: the per-pass snapshot embeds the full HIR/CppIR tree
        # JSON (not just len-count summaries / reprs) so snapshots can be
        # diffed across builds (audit 3.11).
        from src.hir.nodes import HirUnit, HirUnitKind, HirAssignment, HirLiteral
        from src.cpp_ir.nodes import CppTranslationUnit
        from src.cpp_ir.cpp_types import CppFundamentalType
        from src.cpp_ir.expressions import CppVariableRef, CppBinaryOp
        from src.cpp_ir.nodes import CppExprStmt

        class _P(Pass):
            def run(self, ctx, input_data):
                return PassResult.success(input_data)
        _P.name = "producer"
        _P.requires = {"parse_result"}
        _P.produces = set()

        class _H(Pass):
            def run(self, ctx, input_data):
                ctx.hir_units = [HirUnit(
                    kind=HirUnitKind.PROGRAM, name="p", body=[
                        HirAssignment(target=None,
                                      value=HirLiteral(value=1))])]
                ctx._cpp_units = [CppTranslationUnit(
                    source_path="t.f", header_name="t.h",
                    extern_c_blocks=[])]
                return PassResult.success(input_data)
        _H.name = "hir-producer"
        _H.requires = {"parse_result"}
        _H.produces = {"hir_units", "_cpp_units"}

        class _E(Pass):
            def run(self, ctx, input_data):
                return PassResult.success(input_data)
        _E.name = "consumer"
        _E.requires = {"parse_result"}
        _E.produces = set()

        pipeline = PassPipeline([_P(), _H(), _E()])
        pipeline.debug = True
        pipeline.debug_dir = str(tmp_path)
        pipeline.dump_ir = True
        _run(pipeline)
        snapshots = sorted(pathlib.Path(tmp_path).glob("pass_*.json"))
        data = json.loads(snapshots[2].read_text())
        assert data["hir"][0]["__type__"] == "HirUnit"
        assert data["cpp_ir"][0]["__type__"] == "CppTranslationUnit"
