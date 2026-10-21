"""
Shared helpers for refreshing ModuleUsePass type snapshots.

ModuleUsePass (Phase 1) snapshots each module variable's type into
``ctx.module_vars`` / ``ctx.external_module_use`` BEFORE the Phase-2 type
resolution passes run.  A module variable whose kind selector / CHARACTER
length is a USE-imported symbol is therefore snapshotted with the placeholder
(default-width) element type.  Lowering reads those snapshots to emit module
globals and cross-file ``extern`` declarations, so they must be refreshed to
the resolved element type (array shape preserved).

Both KindResolutionPass and CharLenResolutionPass resolve a declaration's
``cpp_type`` after ModuleUsePass snapshotted it and share these helpers.
Keeping them here (instead of as a static method on one pass class) makes the
ctx-write visible to the static pass-metadata checker, which verifies each
pass's ``produces`` declaration against the ctx fields it actually touches.
"""

from __future__ import annotations
from typing import Optional

from src.passes.infrastructure import PassContext
from src.cpp_ir.cpp_types import CppArrayType, CppType


def apply_array_shape(existing: Optional[CppType], elem: CppType) -> Optional[CppType]:
    """Preserve an existing array shape while swapping in the new element type."""
    if not isinstance(existing, CppArrayType):
        return elem
    return CppArrayType(
        element_type=elem,
        extents=list(existing.extents),
        lower_bounds=list(existing.lower_bounds),
        is_c_array=existing.is_c_array,
        is_assumed_size=existing.is_assumed_size,
        is_assumed_shape=existing.is_assumed_shape,
        is_assumed_rank=existing.is_assumed_rank,
        view_base=existing.view_base,
    )


def sync_module_type_snapshots(ctx: PassContext, module_name: str,
                               var_name: str, new_scalar: CppType) -> None:
    """Refresh ModuleUsePass type snapshots for one resolved symbol.

    ``ctx.module_vars`` and ``ctx.external_module_use`` are produced by
    ModuleUsePass (Phase 1) before later type-resolution passes run, so a
    module variable whose kind selector / CHARACTER length is a USE-imported
    symbol is snapshotted with the placeholder element type.  Swap in the
    resolved scalar element type while preserving each snapshot's own array
    shape (assumed-shape flag, extents, lower bounds, ...) — that shape
    already reflects the module's own declaration and is not what
    kind/length resolution changes.

    Shared by KindResolutionPass and CharLenResolutionPass — both resolve a
    declaration's cpp_type AFTER ModuleUsePass snapshotted it, and both must
    refresh the snapshots lowering reads to emit module globals and
    cross-file ``extern`` declarations.
    """
    var_name = (var_name or "").lower()
    for entry in (ctx.module_vars or {}).get(module_name, []):
        if entry.get("name") == var_name:
            entry["cpp_type"] = apply_array_shape(
                entry.get("cpp_type"), new_scalar)
    for _key, info_map in (ctx.external_module_use or {}).items():
        for _local, info in info_map.items():
            if info.get("module") == module_name \
                    and info.get("name") == var_name:
                info["cpp_type"] = apply_array_shape(
                    info.get("cpp_type"), new_scalar)
