"""WP2.5 Pass 4: compute association closure (identity closure in M2)."""

from __future__ import annotations

from src.hir.semantic_builder import SemanticBuilder, StageToken
from src.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)


class AssociationClosurePass(Pass):
    """Close host/USE/COMMON/EQUIVALENCE associations (trivial identity in M2)."""

    name = "association-closure"
    description = "Compute entity association closure for collected scopes"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "declarations_collected"}
    produces = {"associations_closed"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "association-closure missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        ctx.associations_closed = StageToken("association-closure", self.name, ())
        return PassResult.success(input_data, diagnostics=dc)
