"""Tests for A06: explicit valid pass artifact publication, builder StageTokens, and AST purge."""

from __future__ import annotations

from alforce.diagnostics import DiagnosticCollector
from alforce.hir.guards import GuardArena
from alforce.hir.semantic_builder import DomainState, SemanticBuilder
from alforce.hir.semantic_values import CompilationID
from alforce.passes.infrastructure import Pass, PassContext, PassPipeline, PassResult
from alforce.passes.pipeline_def import _PHASE1_PASS_CLASSES, create_full_pipeline


class _GlobalFailPass(Pass):
    name = "global-fail"
    description = "Fails globally without publishing"
    requires = set()
    produces = {"art_a"}

    def run(self, ctx: PassContext, input_data: object) -> PassResult:
        dc = DiagnosticCollector()
        dc.error("E_ROOT", "root global failure")
        return PassResult.failure(dc, partial_output=input_data)


class _PartialFailPass(Pass):
    name = "partial-fail"
    description = "Fails locally on one file but publishes art_a for valid_files"
    requires = set()
    produces = {"art_a", "art_unused"}

    def run(self, ctx: PassContext, input_data: object) -> PassResult:
        dc = DiagnosticCollector()
        dc.error("E_PARTIAL", "local failure")
        return PassResult.failure(
            dc,
            partial_output=input_data,
            published_outputs={"art_a"},
            valid_files={"ok.f90", "other.f90"},
        )


class _WarnOnlyPass(Pass):
    name = "warn-only"
    description = "Succeeds with a warning"
    requires = set()
    produces = {"art_a"}

    def run(self, ctx: PassContext, input_data: object) -> PassResult:
        dc = DiagnosticCollector()
        dc.warning("W001", "non-fatal warning")
        return PassResult.success(input_data, diagnostics=dc, valid_files={"ok.f90"})


class _ConsumerPass(Pass):
    name = "consumer"
    description = "Consumes art_a and narrows valid_files"
    requires = {"art_a"}
    produces = {"art_b"}

    def __init__(self, *, valid_files: set[str] | None = None) -> None:
        self.ran = False
        self._valid_files = valid_files

    def run(self, ctx: PassContext, input_data: object) -> PassResult:
        self.ran = True
        return PassResult.success(input_data, valid_files=self._valid_files)


def test_global_failure_skips_downstream_without_spurious_dep_error() -> None:
    consumer = _ConsumerPass()
    pipe = PassPipeline([_GlobalFailPass(), consumer])
    res = pipe.run(PassContext(), {}, fail_fast=False)
    assert not res.ok
    assert not consumer.ran
    codes = [d.code for d in res.diagnostics.errors()]
    assert codes == ["E_ROOT"]


def test_partial_failure_publishes_explicit_outputs_and_intersects_valid_files() -> None:
    consumer = _ConsumerPass(valid_files={"ok.f90"})
    pipe = PassPipeline([_PartialFailPass(), consumer])
    res = pipe.run(PassContext(), {}, fail_fast=False)
    assert not res.ok
    assert consumer.ran
    assert res.valid_files == frozenset({"ok.f90"})

    consumer_empty = _ConsumerPass(valid_files=set())
    pipe2 = PassPipeline([_PartialFailPass(), consumer_empty])
    res2 = pipe2.run(PassContext(), {}, fail_fast=False)
    assert not res2.ok
    assert consumer_empty.ran
    assert res2.valid_files == frozenset()


def test_warnings_only_pass_succeeds_and_preserves_warnings() -> None:
    consumer = _ConsumerPass(valid_files={"ok.f90"})
    pipe = PassPipeline([_WarnOnlyPass(), consumer])
    res = pipe.run(PassContext(), {}, fail_fast=False)
    assert res.ok
    assert consumer.ran
    assert res.valid_files == frozenset({"ok.f90"})
    assert [d.code for d in res.diagnostics.warnings()] == ["W001"]


def test_empty_input_pipeline_completes_cleanly() -> None:
    ctx = PassContext()
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": []}, fail_fast=False)
    assert not res.ok
    assert res.valid_files == frozenset()
    assert all(d.code != "E060" for d in res.diagnostics.errors())


def test_debug_pass_filter_runs_with_unmet_deps(capsys) -> None:
    consumer = _ConsumerPass()
    pipe = PassPipeline([_GlobalFailPass(), consumer], pass_filter="consumer")
    res = pipe.run(PassContext(), {}, fail_fast=False)
    assert res.ok
    assert consumer.ran
    err = capsys.readouterr().err
    assert "pass-filter" in err


def test_purge_boundary_and_builder_issue_stage_token() -> None:
    pipeline = create_full_pipeline()
    assert pipeline.purge_ast_after_n_passes == len(_PHASE1_PASS_CLASSES)

    snap = GuardArena().snapshot()
    builder = SemanticBuilder(
        compilation_id=CompilationID(
            source_digest="0" * 16,
            abi_axis_key=(4, 4, "_", "gfortran"),
            external_domain_key="",
            semantic_digest="0" * 16,
        ),
        guard_domain=snap,
    )
    t1 = builder.issue_stage_token("scope-collect", "scope-collect")
    assert t1.stage_name == "scope-collect"
    assert t1.frozen_domains == ()

    t2 = builder.issue_stage_token("semantic-solve", "semantic-solve", ("entities", "references", "types", "values"))
    assert t2.frozen_domains == ("entities", "references", "types", "values")
    assert builder.domain_state("entities") is DomainState.FROZEN
    assert builder.domain_state("operations") is DomainState.OPEN

    t3 = builder.issue_stage_token("operation-plan", "operation-plan", ("operations",))
    assert t3.frozen_domains == ("entities", "references", "types", "values", "operations")
    assert len(builder.stage_tokens()) == 3
