"""
ArrayResultPass — Detect functions whose RESULT variable is an array.

Populates ``ctx.array_result_functions`` — a set of function names whose
result variable is an array.  These functions need hidden result pointer
parameters (like CHARACTER*(*) returns) because C++ cannot return arrays
by value.

Reads from ``ctx.hir_units`` and ``ctx.global_symbols`` — no raw dict AST access.
"""

from __future__ import annotations
from typing import Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import HirUnitKind


class ArrayResultPass(Pass):
    """Detect functions with array-valued RESULT variables."""

    name = "array-result"
    description = "Detect functions whose RESULT variable is an array"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"global_symbols", "hir_units"}
    produces: Set[str] = {"array_result_functions"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        array_results: Set[str] = set()
        # Keep the scoped table object even when it holds no symbols — the
        # pass calls set_current_unit()/lookup_current() below, which a plain
        # dict (the old ``or {}`` fallback) would not provide.
        gs = ctx.global_symbols if ctx.global_symbols is not None else {}

        for hu in ctx.hir_units or []:
            gs.set_current_unit(hu.name.lower())
            self._scan(hu, array_results, gs)
            for child in getattr(hu, 'contains', []):
                gs.set_current_unit(child.name.lower())
                self._scan(child, array_results, gs)
        gs.set_current_unit(None)

        ctx.array_result_functions = array_results
        return PassResult.success(input_data)

    @staticmethod
    def _scan(hu, result: Set[str], gs: dict) -> None:
        if hu.kind != HirUnitKind.FUNCTION:
            return
        if not hu.name:
            return
        result_name = getattr(hu, 'result_name', '').lower()
        if not result_name:
            return
        rsym = gs.get(result_name)
        if rsym and rsym.is_array:
            result.add(hu.name.lower())
