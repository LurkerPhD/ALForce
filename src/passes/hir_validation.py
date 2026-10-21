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
from src.hir.params import collect_unit_param_decls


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
                          "external_module_use", "module_rename_map",
                          "struct_defs", "external_struct_defs"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        unit_params = collect_unit_param_decls(ctx.hir_units)
        # Derived-type names: a STRUCTURE CONSTRUCTOR spells the type's name
        # where a variable reference would otherwise be checked (F2018
        # 7.5.2).  ``ctx.struct_defs`` (converted modules) and
        # ``ctx.external_struct_defs`` (native ones) are the definition
        # authority.
        struct_names = set()
        for source in (ctx.struct_defs or {}, ctx.external_struct_defs or {}):
            for file_defs in source.values():
                for sd in file_defs:
                    if getattr(sd, 'name', ''):
                        struct_names.add(sd.name.lower())
        for d in validate_hir_units(
                ctx.hir_units or [],
                symbols=ctx.global_symbols,
                external_module_use=ctx.external_module_use,
                check_expr_types=True,
                unit_params=unit_params,
                module_rename_map=ctx.module_rename_map,
                struct_names=struct_names):
            dc.emit(d)
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)
