"""
EquivAnalyzerPass — collect EQUIVALENCE groups from all units.

Populates ``ctx.equiv_groups``: {(file_id, unit_name): [group, ...]}
"""

from __future__ import annotations
from typing import Dict, List

from src.passes.infrastructure import Pass, PassContext, PassResult


class EquivAnalyzerPass(Pass):
    """Scan all units for EQUIVALENCE statements, collect group data."""

    name = "equiv-analyzer"
    description = "Collect EQUIVALENCE groups from all units"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"parse_result"}
    produces: Set[str] = {"equiv_groups"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        equiv_groups: Dict[tuple, List[list]] = {}

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            file_id = finfo.get("id", "")
            for unit in finfo.get("units", []):
                self._scan_unit(unit, file_id, equiv_groups)

        ctx.equiv_groups = equiv_groups
        return PassResult.success(input_data)

    def _scan_unit(self, unit: dict, file_id: str,
                    result: Dict[tuple, List[list]]):
        uname = unit.get("name", "implied")
        key = (file_id, uname)
        groups: List[list] = []

        body = unit.get("body", [])
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Equivalence":
                for group in stmt.get("groups", []):
                    if len(group) >= 2:
                        groups.append(group)

        if groups:
            result[key] = groups

        for child in unit.get("contains", []):
            self._scan_unit(child, file_id, result)
