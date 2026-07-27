"""
BlockDataPass — extract BlockData DATA initialization information.

Populates ``ctx.blockdata_inits``: [{common_name, vars, inits}, ...]
Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
"""

from __future__ import annotations
from typing import Dict, List, Any

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import HirUnitKind, HirDeclaration, HirDataStmt, HirDataPair


class BlockDataPass(Pass):
    """Extract BlockData DATA initialization information."""

    name = "blockdata"
    description = "Extract BlockData DATA initialization info"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units"}
    produces: Set[str] = {"blockdata_inits"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        blockdata_inits = []

        for hu in ctx.hir_units:
            if hu.kind != HirUnitKind.BLOCK_DATA:
                continue
            common_name = ""
            common_vars = []
            data_inits: Dict[str, str] = {}

            for stmt in hu.body:
                if isinstance(stmt, HirDeclaration) and stmt.var_type == "COMMON":
                    common_name = stmt.common_name
                    for sym in stmt.variables:
                        vname = sym.name.lower()
                        vtype = sym.fortran_type or "INTEGER"
                        vdims = []
                        for d in sym.dimensions:
                            lo = d.lower if d.lower is not None else 1
                            ub = d.upper if d.upper is not None else 0
                            if d.dim_expr:
                                ub = 0
                            vdims.append([lo, ub])
                        common_vars.append((vname, vtype, vdims))
                elif isinstance(stmt, HirDataStmt):
                    self._collect_hir_data(stmt, data_inits)

            if data_inits and common_name:
                blockdata_inits.append({
                    "common_name": common_name,
                    "vars": common_vars,
                    "inits": data_inits,
                })

        ctx.blockdata_inits = blockdata_inits
        return PassResult.success(input_data)

    @staticmethod
    def _collect_hir_data(stmt: HirDataStmt, data_map: Dict[str, str]):
        """Extract DATA initializer pairs from a HIR DataStmt."""
        pairs = stmt.pairs
        if not pairs:
            return
        # If single target with multiple values, combine as array init
        if len(pairs) > 1 and all(p.target == pairs[0].target for p in pairs):
            tname = pairs[0].target.lower()
            all_vals = []
            for p in pairs:
                val = p.value
                if hasattr(val, 'value'):
                    all_vals.append(str(val.value))
                elif hasattr(val, 'lit_type') and val.lit_type:
                    all_vals.append(str(val.value))
            if all_vals:
                data_map[tname] = "{" + ", ".join(all_vals) + "}"
        else:
            for p in pairs:
                tname = p.target.lower()
                val = p.value
                if hasattr(val, 'value'):
                    data_map[tname] = str(val.value)
                elif hasattr(val, 'lit_type') and val.lit_type:
                    data_map[tname] = str(val.value)
