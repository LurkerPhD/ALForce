"""WP2.7 Pass 1: seal SemanticBuilder into immutable BoundProgram."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from alforce.hir.bound_program import validate_and_seal
from alforce.hir.f2cmod import write_f2cmod
from alforce.hir.semantic_builder import SemanticBuilder
from alforce.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)


class SemanticSealPass(Pass):
    """Seal SemanticBuilder and publish immutable ctx.bound_program."""

    name = "semantic-seal"
    description = "Validate semantic readiness and seal BoundProgram"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "export_ready"}
    produces = {"bound_program"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        try:
            builder: SemanticBuilder | None = ctx.semantic_builder
            if builder is None:
                ctx.bound_program = None
                dc.error("E060", "semantic-seal missing semantic_builder")
                return PassResult.failure(dc, partial_output=input_data)

            if builder.is_sealed:
                ctx.bound_program = None
                dc.error("E_PHASE", "SemanticBuilder was already sealed prematurely")
                return PassResult.failure(dc, partial_output=input_data)

            for err in builder.unsupported_constructs():
                dc.error("E_UNSUP", str(err))
            for conf in builder.conflicts():
                dc.error("E_CONFLICT", str(conf))
            for ub in builder.unbound_references():
                dc.error("E_UNBOUND", str(ub))
            if dc.has_errors:
                ctx.bound_program = None
                return PassResult.failure(dc, partial_output=input_data)

            ctx.bound_program = validate_and_seal(
                builder,
                fortran_compiler=str(getattr(ctx, "fortran_compiler", "gfortran") or "gfortran"),
            )
            if ctx.mod_out_dir and ctx._pending_f2cmods:
                mod_out = Path(ctx.mod_out_dir)
                mod_out.mkdir(parents=True, exist_ok=True)
                for mname, art in ctx._pending_f2cmods:
                    write_f2cmod(
                        mod_out / f"{mname}.f2cmod",
                        replace(art, artifact_stage="semantic_verified"),
                    )
            return PassResult.success(input_data, diagnostics=dc)
        finally:
            ctx._pending_f2cmods.clear()
            from alforce.passes.declaration_collect import _EVENT_INDEX_CACHE, _LINE_TOKENS_CACHE
            from alforce.passes.scope_collect import _LOGICAL_EVENT_INDEX_CACHE

            _EVENT_INDEX_CACHE.clear()
            _LINE_TOKENS_CACHE.clear()
            _LOGICAL_EVENT_INDEX_CACHE.clear()
