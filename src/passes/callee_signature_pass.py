"""
CalleeSignaturePass — pre-compute callable target metadata for lowering.

Lowering currently traverses ``ctx.all_hir_units`` to find callee parameter
types, ENTRY point info, and assumed-size details.  This pass pre-computes
all of that into context fields so lowering can do simple dict lookups.

Populates::
    ctx.callee_signatures  — {name_lower: {"params": [...], "is_entry": bool,
                               "is_contained": bool, "kind": HirUnitKind}}
    ctx.entry_names         — Set[str] of all ENTRY point names (subroutines)
    ctx.param_assumed_size  — {(unit_name, param_name): {"is_assumed_size": bool,
                               "extents": list}}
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
    produces: Set[str] = {"callee_signatures", "entry_names", "param_assumed_size"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        callee_signatures: Dict[str, dict] = {}
        entry_names: Set[str] = set()
        param_assumed_size: Dict[tuple, dict] = {}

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

            # Pre-compute assumed-size param info for this unit
            if hu.name:
                for hp in hu.params:
                    if hp.name:
                        from src.cpp_ir.cpp_types import CppArrayType
                        ptype = getattr(hp, 'cpp_type', None)
                        is_assumed = False
                        extents = []
                        lower_bounds = []
                        if isinstance(ptype, CppArrayType):
                            is_assumed = getattr(ptype, 'is_assumed_size', False)
                            extents = ptype.extents
                            lower_bounds = ptype.lower_bounds
                        param_assumed_size[(hu.name.lower(), hp.name.lower())] = {
                            "is_assumed_size": is_assumed,
                            "extents": extents,
                            "lower_bounds": lower_bounds,
                        }

            # Recurse into CONTAINS for ENTRY/contained in modules
            self._scan_contains(hu, callee_signatures, entry_names)

        ctx.callee_signatures = callee_signatures
        ctx.entry_names = entry_names
        ctx.param_assumed_size = param_assumed_size
        return PassResult.success(input_data)

    def _scan_contains(self, hu, callee_signatures: dict, entry_names: Set[str]):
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
