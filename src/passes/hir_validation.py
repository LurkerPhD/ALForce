"""
HIR validation pass.

Runs structural HIR checks (``src/hir/validation.py``) after
FortranASTToHIRPass.  Validation failures are fatal: invalid HIR stops
the pipeline, matching the CppIR validation contract.
"""

from __future__ import annotations
from typing import Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector
from src.hir.validation import validate_hir_units


class HIRValidationPass(Pass):
    """Validate HIR structural invariants before further analysis."""

    name = "hir-validate"
    description = "Validate HIR structural invariants (statement functions, Cray pointers)"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units"}
    produces: Set[str] = set()

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        for d in validate_hir_units(ctx.hir_units or []):
            dc.emit(d)
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)
