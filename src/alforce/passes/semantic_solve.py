"""WP2.6 Pass 1: solve PARAMETER SCCs, guarded types, and reference bindings."""

from __future__ import annotations

from alforce.hir.guards import GuardArena
from alforce.hir.semantic_builder import SemanticBuilder
from alforce.passes._solve_decls import solve_declarations_and_refs
from alforce.passes._solve_state import SemanticSolveState, _split_iface_ret_spec
from alforce.passes._solve_stmts import solve_statements_and_finalize
from alforce.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)

__all__ = ["SemanticSolvePass", "_split_iface_ret_spec"]


class SemanticSolvePass(Pass):
    """Solve parameter constants, guarded types, expression facts, and BoundReferences."""

    name = "semantic-solve"
    description = "Solve SCC-ordered parameters, guarded scalar types, and reference bindings"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "collection_ready"}
    produces = {"solved_program"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "semantic-solve missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        # Unsupported constructs and already-recorded unbound references are
        # reported here, but solving still runs: a refused construct in one
        # file must not prevent the declarations of its sibling files from
        # being solved (batch isolation).  The failing file is isolated by
        # SemanticSealPass from the builder's own record attribution.
        for err in builder.unsupported_constructs():
            dc.error("E_UNSUP", str(err))
        for ub in builder.unbound_references():
            dc.error("E_UNBOUND", str(ub))

        arena: GuardArena = builder.guard_arena()
        state = SemanticSolveState(
            dc=dc,
            builder=builder,
            arena=arena,
            int_w=int(ctx.int_width),
            real_w=int(ctx.real_width),
            fortran_compiler=str(getattr(ctx, "fortran_compiler", "gfortran") or "gfortran").strip().lower(),
        )
        solve_declarations_and_refs(state)
        solve_statements_and_finalize(state)

        ctx.solved_program = builder.issue_stage_token(
            "semantic-solve", self.name, ("entities", "references", "types", "values")
        )
        if dc.has_errors:
            return PassResult.failure(
                dc, partial_output=input_data, published_outputs=self.produces
            )
        return PassResult.success(input_data, diagnostics=dc)
