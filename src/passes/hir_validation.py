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
    """Pre-lowering HIR gate — structural checks + H007/H008 resolution.

    Runs at the end of Phase 3 (pipeline position 31, audit C4) when the
    scoped symbol table, external-module map and expression semantic types
    (ExprTypeResolutionPass) are populated, so it can additionally enforce
    that every variable reference resolves (H007) and every expression
    carries a semantic type (H008) — the gates that let lowering read
    symbol/expression fields without "missing → default" fallbacks (audit
    3.5).
    """

    name = "hir-pre-lowering-gate"
    description = "Validate HIR structure + resolve names (H007) and expression types (H008) before lowering"
    requires: Set[str] = {"hir_units", "global_symbols",
                          "external_module_use", "module_rename_map"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        unit_params = self._collect_unit_params(ctx)
        for d in validate_hir_units(
                ctx.hir_units or [],
                symbols=ctx.global_symbols,
                external_module_use=ctx.external_module_use,
                check_expr_types=True,
                unit_params=unit_params,
                module_rename_map=ctx.module_rename_map):
            dc.emit(d)
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)

    @staticmethod
    def _collect_unit_params(ctx) -> dict:
        """{unit_name_lower: {param_name_lower: True}} for H007 acceptance."""
        from src.hir.nodes import HirDeclaration
        result = {}
        for hu in ctx.hir_units or []:
            for scope_hu in ([hu] + list(getattr(hu, 'contains', []))):
                bucket = result.setdefault(scope_hu.name.lower(), {})
                for stmt in scope_hu.body:
                    if not isinstance(stmt, HirDeclaration):
                        continue
                    if stmt.var_type != "PARAMETER":
                        continue
                    for sym in stmt.variables:
                        if sym.name:
                            bucket[sym.name.lower()] = True
        return result
