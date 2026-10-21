"""
Cray pointer fixup pass (CppIR post-processing).

After lowering, scans CppIR function bodies for Cray pointer patterns
and applies fixups:

1. LOC-based pointers: p = f2c::loc(target) → p = reinterpret_cast<f2c_i8>(...)
2. Pointee view: scalar pointees use a dereference through the pointer at each
   use site; array pointees use f2c::arr<...> views with set_ptr calls.
3. Malloc-based pointers: inserts fixups redirecting the Cray pointer to the
   pointee's data address.

All CppIR body transformation lives in ``src/cpp_ir/transform.py``
``fixup_cray_pointers`` — this pass only builds the pointee→pointer map and
schedules the transform (audit B2).
"""

from __future__ import annotations
from typing import Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.transform import fixup_cray_pointers


class CrayPointerFixupPass(Pass):
    """Apply Cray pointer fixups to generated CppIR.

    Input:  ctx.hir_units (typed HIR nodes)
    Output: same (ctx._cpp_units modified in-place)
    """

    name = "cray-pointer-fixup"
    description = "Post-lowering Cray pointer body fixups"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"_cpp_units", "global_symbols"}
    produces: Set[str] = {"_cpp_units"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        cpp_units = ctx._cpp_units or []
        if not cpp_units:
            return PassResult.success(input_data)

        gs = ctx.global_symbols
        # Find all Cray pointee→pointer pairs, KEYED BY SCOPE.  EACH SCOPE,
        # not the merged view: the annotation is per scope (a module's
        # ``pointer (p, x)`` marks the module scope's ``x``), while the merged
        # view answers with whichever scope merged last — typically a
        # USE-imported copy that carries no annotation, so the pair vanished
        # and no fixup ran (measured: gap_dg_cray_pointers_5).
        #
        # The scope key is part of the entry, not just the pair's name: two
        # subroutines of one file may each declare ``dpte1`` with DIFFERENT
        # extents (``gap_dg_cray_pointers_2``'s ptr1 ``dpte1(n)`` vs ptr9
        # ``dpte1(nnn)``).  A name-keyed list applied every unit's pair to
        # every body, so ptr1 got ptr9's extents and 12 duplicate set_ptrs.
        cray_entries = [(key, name, sym.cray_pointer_name)
                        for key, name, sym in gs.items_each_scope_keyed()
                        if sym.is_cray_pointee and sym.cray_pointer_name]
        if not cray_entries:
            return PassResult.success(input_data)

        fixup_cray_pointers(cpp_units, gs, cray_entries)
        return PassResult.success(input_data)
