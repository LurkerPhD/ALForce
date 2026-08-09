"""
CalleeSignaturePass — pre-compute callable target metadata for lowering.

Lowering currently traverses ``ctx.all_hir_units`` to find callee parameter
types and ENTRY point info.  This pass pre-computes those into context
fields so lowering can do simple dict lookups.

Populates::
    ctx.callee_signatures  — {name_lower: {"params": [...], "is_entry": bool,
                               "is_contained": bool, "kind": HirUnitKind}}
    ctx.entry_names         — Set[str] of all ENTRY point names (subroutines)
"""

from __future__ import annotations
from typing import Dict, List, Set, Any

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import HirUnitKind, HirParam


class CalleeSignaturePass(Pass):
    """Pre-compute callee signature data for lowering."""

    name = "callee-signature"
    description = "Pre-compute callee parameter types for lowering"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units"}
    produces: Set[str] = {"callee_signatures", "entry_names"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        callee_signatures: Dict[str, dict] = {}
        entry_names: Set[str] = set()

        for hu in ctx.hir_units:
            # Register the unit itself as a callable
            if hu.name:
                callee_signatures[hu.name.lower()] = {
                    "params": hu.params,
                    "is_entry": False,
                    "is_contained": False,
                    "kind": hu.kind,
                    "file_id": hu.file_id,
                    "return_type": hu.return_type,
                }

            # Register ENTRY points
            for entry in hu.entries:
                if entry.name:
                    ename = entry.name.lower()
                    callee_signatures[ename] = {
                        "params": entry.params,
                        "is_entry": True,
                        "is_contained": False,
                        "kind": HirUnitKind.SUBROUTINE
                        if hu.kind == HirUnitKind.SUBROUTINE
                        else HirUnitKind.FUNCTION,
                        "file_id": hu.file_id,
                        "return_type": hu.return_type,
                    }
                    if hu.kind == HirUnitKind.SUBROUTINE:
                        entry_names.add(ename)

            # Register contained procedures
            for child in getattr(hu, 'contains', []):
                if child.name:
                    callee_signatures[child.name.lower()] = {
                        "params": child.params,
                        "is_entry": False,
                        "is_contained": True,
                        "kind": child.kind,
                        "file_id": hu.file_id,
                        "return_type": child.return_type,
                    }

            # Recurse into CONTAINS for ENTRY/contained in modules
            self._scan_contains(hu, callee_signatures, entry_names)

        ctx.callee_signatures = callee_signatures
        ctx.entry_names = entry_names
        return PassResult.success(input_data)

    def _scan_contains(self, hu, callee_signatures: dict, entry_names: Set[str]) -> None:
        """Recurse into contained units to register their callables."""
        from src.hir.nodes import HirUnitKind
        for child in getattr(hu, 'contains', []):
            if child.name:
                callee_signatures[child.name.lower()] = {
                    "params": child.params,
                    "is_entry": False,
                    "is_contained": True,
                    "kind": child.kind,
                    "file_id": getattr(hu, 'file_id', ''),
                }
            for entry in child.entries:
                if entry.name:
                    ename = entry.name.lower()
                    callee_signatures[ename] = {
                        "params": entry.params,
                        "is_entry": True,
                        "is_contained": False,
                        "kind": HirUnitKind.SUBROUTINE,
                        "file_id": getattr(hu, 'file_id', ''),
                    }
                    entry_names.add(ename)
            self._scan_contains(child, callee_signatures, entry_names)
