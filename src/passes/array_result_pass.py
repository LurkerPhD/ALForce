"""
ArrayResultPass — Detect functions whose RESULT variable is an array.

Populates ``ctx.array_result_functions`` — a set of function names whose
result variable is an array — and ``ctx.array_result_shapes`` — the
defining-side ``CppArrayType`` (element type + extents + lower bounds) of
each such result.  Array-valued functions need hidden result parameters
(like CHARACTER*(*) returns) because C++ cannot return arrays by value;
the hidden parameter's shape is a compiler-specific ABI slot whose layout
is defined in the runtime (``f2c::array_result`` / ``f2c::result_data``).

Without an explicit RESULT clause the function name itself is the result
variable (Fortran standard), so the unit name is scanned as well.

Reads from ``ctx.hir_units`` and ``ctx.global_symbols`` — no raw dict AST access.
"""

from __future__ import annotations
from typing import Dict, List, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import HirDim, HirUnit, HirUnitKind
from src.cpp_ir.cpp_types import CppArrayType
from src.symbol_table import ScopedSymbolTable, unit_scope_key


class ArrayResultPass(Pass):
    """Detect functions with array-valued RESULT variables."""

    name = "array-result"
    description = "Detect functions whose RESULT variable is an array"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"global_symbols", "hir_units"}
    produces: Set[str] = {"array_result_functions", "array_result_shapes",
                          "array_result_dims"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        array_results: Set[str] = set()
        array_shapes: Dict[str, CppArrayType] = {}
        array_dims: Dict[str, List[HirDim]] = {}
        # Keep the scoped table object even when it holds no symbols — the
        # pass calls set_current_unit()/lookup_current() below, which a plain
        # dict (the old ``or {}`` fallback) would not provide.
        gs = ctx.global_symbols if ctx.global_symbols is not None else {}

        for hu in ctx.hir_units or []:
            gs.set_current_unit(hu.name.lower(),
                file_id=hu.file_id or "")
            self._scan(hu, array_results, array_shapes, array_dims, gs)
            for child in getattr(hu, 'contains', []):
                gs.set_current_unit(child.name.lower(),
                                    host_key=unit_scope_key(hu),
                                    file_id=hu.file_id or "")
                self._scan(child, array_results, array_shapes, array_dims, gs)
        gs.set_current_unit(None)

        ctx.array_result_functions = array_results
        ctx.array_result_shapes = array_shapes
        ctx.array_result_dims = array_dims
        return PassResult.success(input_data)

    @staticmethod
    def _scan(hu: HirUnit, result: Set[str], shapes: Dict[str, CppArrayType],
              dims: Dict[str, List[HirDim]],
              gs: ScopedSymbolTable) -> None:
        if hu.kind != HirUnitKind.FUNCTION:
            return
        if not hu.name:
            return
        result_name = (getattr(hu, 'result_name', '') or '').lower()
        if not result_name:
            # No RESULT clause: the function name itself is the result
            # variable (Fortran standard).
            result_name = hu.name.lower()
        rsym = gs.get(result_name)
        if rsym and rsym.is_array:
            result.add(hu.name.lower())
            if isinstance(rsym.cpp_type, CppArrayType):
                shapes[hu.name.lower()] = rsym.cpp_type
            # The result's DECLARED dimensions, in HIR.  The rendered
            # ``array_result_shapes`` entry is the DEFINING side's layout —
            # its extents may name the callee's own dummy parameters, which
            # do not exist at the call site.  A caller that must build the
            # result temp renders these dims against ITS own bindings
            # (``array_layout(name_resolver=...)``), so both forms come from
            # this one scan rather than one form re-deriving the other.
            if rsym.dimensions:
                dims[hu.name.lower()] = list(rsym.dimensions)
