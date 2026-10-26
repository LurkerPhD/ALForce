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
from src.hir.nodes import (HirDim, HirInterfaceBlock, HirUnit,
                           HirUnitKind)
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
            self._scan_interfaces(hu, array_results, array_dims)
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
    def _scan_interfaces(hu: HirUnit, result: Set[str],
                         dims: Dict[str, List[HirDim]]) -> None:
        """Register the ARRAY results of interface BODIES in this unit.

        An interface body IS the procedure's declaration (F2018 15.4.3), so
        its FUNCTION result declaration states everything a call through that
        interface needs — including, here, that the result is an ARRAY.  Such
        a procedure has no ``HirUnit`` of its own, so ``_scan`` above cannot
        see it, and the consequence is not a wrong answer but a wrong ABI:
        the call site cast the address to a SCALAR-returning function and the
        callee wrote its array through the caller's FIRST ACTUAL
        (measured: gap_dg_mapping_1, SIGSEGV in ``butt_ugly``, reached
        through ``interface yoagly``).

        Only the RESULT entity is read (``proc_result_dims`` is keyed by every
        entity the body declares, and the head's dummy list tells the two
        apart: R1521 leaves the result OUT of it).  The dims are the
        converted ``HirDim`` form ``array_result_dims`` already holds, so the
        call site renders the extents against its own actuals through the
        same shared ``array_layout`` — ``complex(dp) :: ugly(3*n+2)`` binds
        the call's ``n``, not the callee's.

        No SHAPE is recorded beside them: the defining side's rendering is
        the callee-scope one, which names dummies the caller does not have.
        ``array_result_shapes`` exists to answer when that rendering happens
        to be caller-safe, and a missing entry just means every call site
        re-renders — the correct path for a specification expression (7.5.2).
        """
        for stmt in getattr(hu, 'body', None) or []:
            if not isinstance(stmt, HirInterfaceBlock):
                continue
            # The traversal itself lives in ``src/hir/iface_result_shape.py``:
            # DeclResolutionPass needs the same fact while rendering a
            # DIMENSION BOUND that calls the procedure, and it runs in an
            # earlier phase, so neither pass can read the other's output
            # (AGENTS.md §8 — one walk, every consumer imports it).
            from src.hir.iface_result_shape import (
                interface_result_dims as _iface_result_dims)
            for low, res_dims in _iface_result_dims([hu]).items():
                if not low or low in result:
                    continue
                result.add(low)
                dims[low] = list(res_dims)
        for child in getattr(hu, 'contains', None) or []:
            ArrayResultPass._scan_interfaces(child, result, dims)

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
