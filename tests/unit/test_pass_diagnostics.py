"""Test: PassResult diagnostics wiring and PassPipeline aggregation."""
import os
import pathlib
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


class SilentProducerPass(Pass):
    name = "silent-producer-pass"
    requires = {"parse_result"}
    produces = {"hir_units"}
    def run(self, ctx, input_data):
        ctx.hir_units = ["dummy"]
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
    r = PassPipeline([SilentProducerPass(), SilentPass(), SilentPass()]).run(
        ctx, {"files": []})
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


# ── Enforcement: regression prevention ──

def test_only_ast_to_hir_reads_input_data():
    """Guard: no Phase 2+ pass may read from input_data.

    The only pass allowed to access the raw AST dict is ast_to_hir.py
    (the AST→HIR bridge).  This test greps all pass source files for
    input_data access patterns and reports any violation.
    """
    passes_dir = pathlib.Path(__file__).resolve().parents[2] / "src" / "passes"
    violations = []
    for fpath in sorted(passes_dir.glob("*.py")):
        fname = fpath.name
        if fname == "ast_to_hir.py":
            continue  # the bridge — allowed
        text = fpath.read_text()
        if 'input_data.get("files"' in text or 'input_data["files"]' in text:
            violations.append(fname)
    assert not violations, (
        f"Phase 2+ passes must not read input_data (raw AST). "
        f"Violations: {violations}"
    )


def test_pipeline_def_has_purge_enabled():
    """Guard: create_full_pipeline must enable AST purge."""
    from src.passes.pipeline_def import create_full_pipeline
    pipeline = create_full_pipeline()
    assert pipeline.purge_ast_after_n_passes == 8, (
        "AST purge must be enabled (purge_ast_after_n_passes=8)"
    )
    assert pipeline.passes[7].name == "collection-validation", (
        "Phase 1 must have exactly 8 passes (indices 0-7)"
    )


def test_pipeline_purge_fires():
    """Guard: the AST must be purged (discarded) after the HIR bridge pass.

    ``purge_ast_after_n_passes=N`` makes the pipeline discard the pass-N-1
    output (the raw AST dict) so that every later pass receives ``None`` and
    MUST read ``ctx.hir_units`` instead.  Verifies the behavioral contract
    directly: the pass at the purge index produces data, and the next pass
    observes that data was discarded.
    """
    class ProducerPass(Pass):
        name = "producer"
        requires = {"parse_result"}
        produces = {"hir_units"}
        def run(self, ctx, input_data):
            ctx.hir_units = ["dummy"]
            return PassResult.success("AST-DATA")

    observed = {}

    class ObserverPass(Pass):
        name = "observer"
        requires = {"hir_units"}
        produces = set()
        def run(self, ctx, input_data):
            observed[self.name] = input_data
            return PassResult.success(input_data)

    # Two observers so we can assert the purge point (index 0) really discards.
    class ObserverA(ObserverPass):
        name = "observer-a"
    class ObserverB(ObserverPass):
        name = "observer-b"

    ctx = PassContext()
    # purge after the FIRST pass (index 0): ProducerPass's "AST-DATA" is
    # discarded; both observers must see None.
    pipeline = PassPipeline(
        [ProducerPass(), ObserverA(), ObserverB()],
        purge_ast_after_n_passes=1)
    pipeline.run(ctx, {"files": []})
    assert observed["observer-a"] is None, (
        "Pass after the purge index must receive None (AST discarded)")
    assert observed["observer-b"] is None, (
        "All passes after the purge index must receive None (AST discarded)")

    # Control: with purge disabled, the producer's data flows through.
    ctx2 = PassContext()
    pipeline2 = PassPipeline([ProducerPass(), ObserverA(), ObserverB()],
                             purge_ast_after_n_passes=0)
    pipeline2.run(ctx2, {"files": []})
    assert observed["observer-a"] == "AST-DATA", (
        "Without purge, the data must flow through unchanged")


def test_pipeline_runs_reset_lowering_temp_counters():
    """Two runs of the shared pipeline must emit byte-identical CppIR.

    ``create_full_pipeline()`` returns a module-level pass list whose
    ``LowerToCppIRPass`` instance is SHARED across calls (the _PHASE4_PASSES
    list is built at import).  Audit round 6 A1: the pass resets its
    synthesized-temp counter authority (_temp_do_trip_counter /
    _temp_char_ret_counter) at run() entry, but before the fix the STALE
    per-unit LowerContext cache from a prior run survived, so the first
    _invalidate_lctx() of the new run _harvest_lctx_counters() re-seeded the
    prior run's final counter values — two runs on one instance produced
    drifting _do_step_<n>/_f2c_desc_<n> suffixes, breaking 铁律 10
    determinism.  run() must clear the stale cache BEFORE resetting the
    counters so the new run's first harvest is a no-op.
    """
    from src.passes.pipeline_def import create_full_pipeline
    from src.passes.infrastructure import PassContext
    from src.steps.step3_parse import parse_file

    # Runtime-step counted DO (forces _do_step_<n>/_do_trip_<n>/_do_it_<n>).
    src_text = """      SUBROUTINE S(N)
      INTEGER N, I, K
      K = 2
      DO I = 1, N, K
        PRINT *, I
      END DO
      END
"""
    parse_result = {"step": "parse", "files": [parse_file(
        src_text, "a1.f", free_format=False)]}
    parse_result["files"][0]["id"] = "a1"

    def _run_once():
        ctx = PassContext.from_config({
            "int_width": 4, "real_width": 4, "name_suffix": "_",
            "fortran_compiler": "gfortran", "saveall": True,
        })
        res = create_full_pipeline().run(ctx, parse_result, fail_fast=False)
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        return repr(getattr(ctx, "_cpp_units", None))

    first = _run_once()
    second = _run_once()  # shared module-level LowerToCppIRPass instance
    assert first == second, (
        "Two runs of the shared pipeline must emit byte-identical CppIR — "
        "a stale LowerContext cache re-seeding the prior run's temp counters "
        "into the new run breaks 铁律 10 determinism (audit round 6 A1)")
