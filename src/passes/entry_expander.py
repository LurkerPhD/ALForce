"""
ENTRY point expansion pass.

Fortran ENTRY statements create alternate entry points into a
subroutine.  This pass detects subroutines with ENTRY points and
splits them into multiple logical units — one for the main entry
and one for each ENTRY point.

The actual expansion to C++ functions is done by the transformer;
this pass prepares the AST by annotating entry boundaries and
resolving parameter scopes.
"""

from __future__ import annotations
from typing import Dict, List, Any

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector, SourceLocation


class EntryExpanderPass(Pass):
    """Detect and annotate ENTRY points in program units.

    Input:  parse_result dict (from parse.json)
    Output: same parse_result dict (side effect: ctx.entry_info populated)

    Stores in ``ctx.entry_info``:
        {(file_id, parent_name): [
            {"name": entry_name, "body_pos": int, "params": [...], "alt_returns": int}
        ]}
    """

    name = "entry-expander"
    description = "Detect and annotate ENTRY points for expansion"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"parse_result"}
    produces: Set[str] = {"entry_info"}

    def __init__(self):
        self._dc = DiagnosticCollector()

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()
        entry_info: Dict[tuple, List[dict]] = {}
        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            file_id = finfo.get("id", "")
            units = finfo.get("units", [])
            for unit in units:
                self._scan_unit(unit, file_id, entry_info)

        ctx.entry_info = entry_info
        if entry_info:
            total_entries = sum(len(v) for v in entry_info.values())
            self._dc.note("N002",
                f"Found {total_entries} ENTRY point(s) in {len(entry_info)} unit(s)")

        return PassResult.success(input_data)

    def _scan_unit(self, unit: dict, file_id: str,
                    result: Dict[tuple, List[dict]]):
        """Scan a unit for ENTRY statements."""
        utype = unit.get("__type__", "")
        uname = unit.get("name", "")
        if utype != "Subroutine":
            return

        entries = unit.get("entries", [])
        if not entries:
            return

        key = (file_id, uname)
        result[key] = []
        for entry in entries:
            ename = entry.get("name", "")
            result[key].append({
                "name": ename,
                "body_pos": entry.get("body_pos", -1),
                "params": entry.get("params", []),
                "alt_returns": entry.get("alternate_returns", 0),
            })

        # Recurse into CONTAINS
        for child in unit.get("contains", []):
            self._scan_unit(child, file_id, result)
