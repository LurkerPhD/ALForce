"""Test: PassResult diagnostics wiring and PassPipeline aggregation."""
from src.passes.infrastructure import PassContext, PassPipeline, Pass, PassResult
from src.diagnostics import DiagnosticCollector, SourceLocation, DiagnosticSeverity


def _count(dc, sev):
    return sum(1 for d in dc.diagnostics if d.severity == sev)


class DiagPass(Pass):
    name = "diag-pass"
    requires = {"parse_result"}
    produces = {"hir_units"}
    def run(self, ctx, input_data):
        dc = DiagnosticCollector()
        dc.note("N999", "diagnostic test")
        ctx.hir_units = ["dummy"]
        return PassResult.success(input_data, diagnostics=dc)


class SilentPass(Pass):
    name = "silent-pass"
    requires = {"hir_units"}
    produces = set()
    def run(self, ctx, input_data):
        return PassResult.success(input_data)


def test_pass_result_accepts_diagnostics():
    dc = DiagnosticCollector()
    dc.note("N001", "test note")
    r = PassResult.success(output="ok", diagnostics=dc)
    assert r.diagnostics is dc
    assert _count(dc, DiagnosticSeverity.NOTE) == 1


def test_pipeline_aggregates_diagnostics():
    ctx = PassContext()
    r = PassPipeline([DiagPass(), SilentPass()]).run(ctx, {"files": []})
    assert _count(r.diagnostics, DiagnosticSeverity.NOTE) == 1


def test_pipeline_aggregates_multiple():
    ctx = PassContext()
    r = PassPipeline([DiagPass(), DiagPass()]).run(ctx, {"files": []})
    assert _count(r.diagnostics, DiagnosticSeverity.NOTE) == 2


def test_pipeline_success_no_diagnostics():
    ctx = PassContext()
    r = PassPipeline([SilentPass(), SilentPass()]).run(ctx, {"files": []})
    assert _count(r.diagnostics, DiagnosticSeverity.NOTE) == 0
    assert _count(r.diagnostics, DiagnosticSeverity.ERROR) == 0


def test_pipeline_fail_fast():
    class FailPass(Pass):
        name = "fail-pass"
        requires = {"hir_units"}
        produces = set()
        def run(self, ctx, input_data):
            dc = DiagnosticCollector()
            dc.error("E999", "forced fail")
            return PassResult.failure(dc, partial_output=input_data)
    ctx = PassContext()
    pipeline = PassPipeline([DiagPass(), FailPass(), SilentPass()])
    r = pipeline.run(ctx, {"files": []})
    assert r.ok is False
    assert _count(r.diagnostics, DiagnosticSeverity.ERROR) == 1
    assert "silent-pass" not in pipeline._completed
