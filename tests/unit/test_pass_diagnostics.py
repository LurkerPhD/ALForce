"""Test: PassResult diagnostics wiring and PassPipeline aggregation."""
import pathlib
from alforce.passes.infrastructure import PassContext, PassPipeline, Pass, PassResult
from alforce.diagnostics import DiagnosticCollector, DiagnosticSeverity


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
    passes_dir = pathlib.Path(__file__).resolve().parents[2] / "src" / "alforce" / "passes"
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
    from alforce.passes.pipeline_def import create_full_pipeline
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


def test_pipeline_runs_emit_deterministic_cppir(tmp_path):
    """Two shared-pipeline runs must emit identical supported M2 output.

    The old fixture targeted LowerToCppIRPass's DO temporary counters. The
    canonical M2 pipeline now lowers a sealed BoundProgram through
    BoundLoweringPass, and DO constructs are outside its support contract.
    Exercise the current production path instead and compare both non-empty
    CppIR and emitted C++ across runs on the module-shared pass instances.
    """
    from alforce.passes.pipeline_def import create_full_pipeline
    from alforce.passes.infrastructure import PassContext
    from tests.unit._helpers import parse_file_entry
    source = tmp_path / "repeat.f90"
    source.write_text(
        "program repeat\n"
        "  implicit none\n"
        "  integer :: value\n"
        "  value = 7\n"
        "  print *, value\n"
        "end program repeat\n"
    )
    parsed = parse_file_entry(
        {"id": "repeat", "path": str(source), "flags": {}},
        [str(tmp_path)], "gfortran")
    assert parsed["status"] == "ok", parsed.get("errors")
    assert "source_program" in parsed
    parse_result = {"step": "parse", "files": [parsed]}

    def _run_once():
        ctx = PassContext.from_config({
            "int_width": 4, "real_width": 4, "name_suffix": "_",
            "fortran_compiler": "gfortran", "saveall": True,
        })
        res = create_full_pipeline().run(ctx, parse_result, fail_fast=False)
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        assert ctx._cpp_units, "the production pipeline must lower this fixture"
        assert ctx._emitted, "the production pipeline must emit this fixture"
        return repr(ctx._cpp_units), repr(ctx._emitted)

    first = _run_once()
    second = _run_once()  # shared module-level pass instances
    assert first == second, (
        "Two runs of the shared M2 pipeline must emit byte-identical CppIR "
        "and C++")


def test_emit_ignores_legacy_hir_units_and_uses_source_flag_ids_by_path():
    from types import SimpleNamespace

    from alforce.compile_commands import FileCompileFlags
    from alforce.cpp_ir.nodes import CppTranslationUnit
    from alforce.passes.emit_pass import EmitPass

    ctx = PassContext(
        fortran_compiler="gfortran",
        file_flags={
            "authoritative": FileCompileFlags(compiler="gfortran"),
            "legacy": FileCompileFlags(compiler="ifort"),
        },
        source_flag_ids_by_path={"mapped.f90": "authoritative"},
    )
    ctx.hir_units = [
        SimpleNamespace(source_file="mapped.f90", file_id="legacy"),
        SimpleNamespace(source_file="fallback.f90", file_id="legacy"),
        SimpleNamespace(source_file="", file_id="legacy"),
    ]
    ctx._cpp_units = [
        CppTranslationUnit(source_path="mapped.f90", header_name="mapped.h"),
        CppTranslationUnit(source_path="fallback.f90", header_name="fallback.h"),
    ]

    payload = {"files": []}
    result = EmitPass().run(ctx, payload)

    assert result.ok and result.output is payload
    assert set(ctx._emitted) == {"mapped.f90", "fallback.f90"}
    assert "#define F2C_COMPILER_GFORTRAN" in ctx._emitted["mapped.f90"]["cpp"]
    assert "#define F2C_COMPILER_GFORTRAN" in ctx._emitted["fallback.f90"]["cpp"]
    assert "#define F2C_COMPILER_IFORT" not in ctx._emitted["fallback.f90"]["cpp"]
    assert ctx.source_flag_ids_by_path == {"mapped.f90": "authoritative"}
