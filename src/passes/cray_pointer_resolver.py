"""
Cray pointer resolver pass.

Walks ctx.global_symbols and ctx._cray_pointer_map (populated by
SymbolCollectorPass) and writes is_cray_pointee / cray_pointer_name
onto each HirSymbol.

After this pass, lowering no longer needs ctx._cray_pointer_map.
"""

from __future__ import annotations
from typing import Dict

from src.passes.infrastructure import Pass, PassContext, PassResult


class CrayPointerResolverPass(Pass):
    """Resolve Cray pointer relationships onto HirSymbol nodes.

    Input:  ctx.hir_units (typed HIR nodes)
    Output: same (side effect: ctx.global_symbols updated)
    """

    name = "cray-pointer-resolver"
    description = "Write Cray pointee info onto HirSymbol nodes"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"_cray_pointer_map", "global_symbols"}
    produces: Set[str] = {"global_symbols", "cray_pointer_names"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        cray_map = ctx._cray_pointer_map
        if not cray_map:
            return PassResult.success(input_data)

        gs = ctx.global_symbols
        # The map is keyed by (unit, pointee) so that same-named pointees in
        # different program units annotate their OWN scope's symbol instead of
        # whichever scope happens to win the flat lookup.
        for (uname, pointee_name), ptr_name in cray_map.items():
            gs.set_current_unit(uname or None)
            sym = gs.lookup_current(pointee_name.lower())
            if sym is None:
                sym = gs.lookup_global(pointee_name.lower())
            if sym:
                sym.is_cray_pointee = True
                sym.cray_pointer_name = ptr_name.lower()
        gs.set_current_unit(None)

        # Also set storage_class for cray pointees
        for sym in gs.values():
            if sym.is_cray_pointee:
                sym.storage_class = "CRAY_POINTEE"
            elif sym.is_common:
                sym.storage_class = "COMMON"
            elif sym.is_parameter:
                sym.storage_class = "PARAM"
            elif not sym.storage_class:
                sym.storage_class = "LOCAL"

        # Pre-compute the set of pointer variable names that carry a pointee.
        # Lowering checks membership instead of scanning all symbols per
        # variable (O(n²) → O(1) lookups).
        ctx.cray_pointer_names = {
            sym.cray_pointer_name for sym in gs.values()
            if sym.is_cray_pointee and sym.cray_pointer_name
        }

        return PassResult.success(input_data)
