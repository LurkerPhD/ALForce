"""
ENTRY point expansion pass.

Fortran ENTRY statements create alternate entry points into a
subroutine.  This pass detects subroutines with ENTRY points and
splits them into multiple logical units — one for the main entry
and one for each ENTRY point.

The ENTRY metadata is read from ``ctx.hir_units`` (HIR), not from
the raw AST dict, because HIR already captures ``HirEntry`` nodes
during ``FortranASTToHIRPass``.
"""

from __future__ import annotations
from typing import Dict, List, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector
from src.hir.nodes import HirUnit, HirUnitKind


class EntryExpanderPass(Pass):
    """Detect and annotate ENTRY points in program units.

    Input:  ``ctx.hir_units`` (populated by FortranASTToHIRPass)
    Output: ``ctx.entry_info`` populated

    Stores in ``ctx.entry_info``::
        {(file_id, parent_name): [
            {"name": entry_name, "body_pos": int, "params": [...], "alt_returns": int}
        ]}
    """

    name = "entry-expander"
    description = "Detect and annotate ENTRY points for expansion"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units"}
    produces: Set[str] = {"entry_info"}

    def __init__(self) -> None:
        self._dc = DiagnosticCollector()

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()
        entry_info: Dict[tuple, List[dict]] = {}

        for hu in ctx.hir_units:
            self._scan_hir_unit(hu, entry_info)

        ctx.entry_info = entry_info
        if entry_info:
            total_entries = sum(len(v) for v in entry_info.values())
            self._dc.note("N002",
                f"Found {total_entries} ENTRY point(s) in {len(entry_info)} unit(s)")

        return PassResult.success(input_data, diagnostics=self._dc)

    def _scan_hir_unit(self, hu: HirUnit,
                       result: Dict[tuple, List[dict]]) -> None:
        """Scan a HIR unit for ENTRY points.

        Both SUBROUTINE and FUNCTION units can declare ENTRY points
        (FUNCTION ENTRYs are alternative value-returning entries).  Only
        processing SUBROUTINE meant a cross-file reference to a FUNCTION
        ENTRY name resolved as a local variable instead of a callable
        target (铁律 0: ``hu.entries`` is the authority for both kinds).
        """
        if hu.kind not in (HirUnitKind.SUBROUTINE, HirUnitKind.FUNCTION):
            # Recurse into modules and other containers
            for child in hu.contains:
                self._scan_hir_unit(child, result)
            return

        if not hu.entries:
            for child in hu.contains:
                self._scan_hir_unit(child, result)
            return

        key = (hu.file_id, hu.name)
        result[key] = []
        for entry in hu.entries:
            alt_returns = sum(1 for p in entry.params if p.is_alternate_return)
            result[key].append({
                "name": entry.name,
                "body_pos": entry.body_index,
                "params": [{"name": p.name, "type": "alt_return" if p.is_alternate_return else "var"}
                          for p in entry.params],
                "alt_returns": alt_returns,
            })

        # Recurse into CONTAINS
        for child in hu.contains:
            self._scan_hir_unit(child, result)
