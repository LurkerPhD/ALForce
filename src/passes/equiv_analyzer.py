"""
EquivAnalyzerPass — collect EQUIVALENCE groups from all units.

Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
Populates ``ctx.equiv_groups``: {(file_id, unit_name): [group, ...]}
"""

from __future__ import annotations
from typing import Dict, List, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import HirEquivStmt, HirUnit


class EquivAnalyzerPass(Pass):
    """Scan all HIR units for EQUIVALENCE statements, collect group data."""

    name = "equiv-analyzer"
    description = "Collect EQUIVALENCE groups from all units"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units"}
    produces: Set[str] = {"equiv_groups"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        equiv_groups: Dict[tuple, List[list]] = {}

        for hu in ctx.hir_units:
            self._scan_hir_unit(hu, equiv_groups)

        ctx.equiv_groups = equiv_groups
        return PassResult.success(input_data)

    def _scan_hir_unit(self, hu: HirUnit, result: Dict[tuple, List[list]]) -> None:
        key = (hu.file_id, hu.name)
        groups: List[list] = []

        for stmt in hu.body:
            if isinstance(stmt, HirEquivStmt):
                for group in stmt.groups:
                    members = []
                    for m in group:
                        members.append({
                            "name": m.name,
                            "indices": m.indices,
                            "offset": m.offset,
                            "substr_start": m.substr_start,
                            "substr_end": m.substr_end,
                        })
                    if len(members) >= 2:
                        groups.append(members)

        if groups:
            result[key] = groups

        for child in getattr(hu, 'contains', []):
            self._scan_hir_unit(child, result)
