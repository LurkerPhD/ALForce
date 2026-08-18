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


class HIRPreLoweringValidationPass(HIRValidationPass):
    """Pre-lowering HIR gate — structural checks + H007 name resolution.

    Runs at the end of Phase 3 (pipeline position 29, audit C4) when the
    scoped symbol table and external-module map are populated, so it can
    additionally enforce that every variable reference in the HIR resolves
    (audit 3.5 H007) — the gate that lets lowering read symbol fields
    without "missing symbol → default" fallbacks.
    """

    name = "hir-pre-lowering-gate"
    description = "Validate HIR structure + resolve every variable reference before lowering"
    requires: Set[str] = {"hir_units", "global_symbols",
                          "external_module_use"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        for d in validate_hir_units(
                ctx.hir_units or [],
                symbols=ctx.global_symbols,
                external_module_use=ctx.external_module_use):
            dc.emit(d)
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)
